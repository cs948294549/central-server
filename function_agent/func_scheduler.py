"""
调度器

平台做最终调度，TeamLeader 只提交 todo-list 不直接派发，
这样状态只在平台一处，避免两边各自维护「谁做到哪了」。

线程模型：
    调度线程（单条）  从 signal_queue 取 task_id → 重算 ready → 提交线程池
    工作线程池        每条 todo 一个线程：拼消息 → POST /agent/chat → 阻塞读 SSE
    看门狗线程（单条）每 30 秒扫一次 running 且超时的 todo → 断连 → 标 failed

调度线程只做决策不做 IO，所以单条够用；真正阻塞的 SSE 读取都在工作线程里。

关于「取消」：容器侧只有 /agent/chat，消息发出去就收不回。
现有唯一能终止进程的路径是断连（触发 killSession）或空闲超时，
所以变更/取消是「下一轮生效」而非即时打断。
"""
import logging
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from tables.AgentDB import AgentDB
from function_agent import func_agent_client, func_task, func_todo
from function_agent.func_event import (
    event_hub, EV_PLAN_READY, EV_TODO_DISPATCHED, EV_TODO_DONE, EV_TODO_FAILED,
)

logger = logging.getLogger(__name__)

# 全局并发上限：同时在跑的 todo 数
DEFAULT_MAX_CONCURRENT = 10
# 单 todo 超时兜底（秒），agent_endpoints.todo_timeout 可按 role 覆盖
DEFAULT_TODO_TIMEOUT = 1800
# 看门狗扫描间隔（秒）
WATCHDOG_INTERVAL = 30

# 信号类型
SIG_BOOTSTRAP = "bootstrap"   # 新任务：建 TeamLeader 会话、下发任务描述
SIG_SCHEDULE = "schedule"     # 重算 ready 并派发


class AgentScheduler:
    """Agent 平台调度器，随 main.py 启动"""

    def __init__(self, max_concurrent=DEFAULT_MAX_CONCURRENT):
        self.max_concurrent = max_concurrent
        self.signal_queue = queue.Queue()
        self.executor = ThreadPoolExecutor(max_workers=max_concurrent,
                                           thread_name_prefix="agent-worker")
        self.running = False
        self._threads = []

        # todo_id → 已派发的工作信息，看门狗判超时用
        self.inflight = {}
        self.inflight_lock = threading.Lock()

        # session_id → [待发消息]，本轮结束后再发（变更/取消通知走这里）
        self.pending_messages = {}
        self.pending_lock = threading.Lock()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def start(self):
        if self.running:
            return
        self.running = True
        self.recover()

        for target, name in ((self._scheduler_loop, "agent-scheduler"),
                             (self._watchdog_loop, "agent-watchdog")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)

        logger.info(f"Agent 调度器已启动，并发上限 {self.max_concurrent}")

    def stop(self):
        self.running = False
        self.signal_queue.put(None)
        self.executor.shutdown(wait=False)
        logger.info("Agent 调度器已停止")

    def recover(self):
        """
        平台重启恢复

        重启前标记为 running 的 todo，平台已经丢了那条 SSE 流，
        不知道 member 是否还在跑。标 failed 让 TeamLeader 先查实际状态再决定，
        不自动重新派发 —— 配置类操作重复下发有副作用。
        """
        db = AgentDB()
        db.reset_all_busy()

        running = db.list_running_todos()
        if not running:
            return

        affected_tasks = set()
        for todo in running:
            db.update_todo_status(
                todo["task_id"], todo["todo_id"], func_todo.TODO_FAILED,
                error="平台重启，连接丢失，实际执行状态未知",
            )
            affected_tasks.add(todo["task_id"])

        logger.warning(f"平台重启：{len(running)} 条 running todo 标记为失败")
        for task_id in affected_tasks:
            self.submit(task_id)

    # ------------------------------------------------------------------
    # 信号入口
    # ------------------------------------------------------------------
    def submit(self, task_id, signal=SIG_SCHEDULE):
        """投调度信号。HTTP/MCP 请求调完立即返回，真正的派发在后台"""
        self.signal_queue.put((signal, task_id))

    # ------------------------------------------------------------------
    # 调度线程
    # ------------------------------------------------------------------
    def _scheduler_loop(self):
        last_cleanup = time.time()
        while self.running:
            try:
                item = self.signal_queue.get(timeout=5)
            except queue.Empty:
                if time.time() - last_cleanup > 300:
                    event_hub.cleanup()
                    last_cleanup = time.time()
                continue

            if item is None:
                break

            signal, task_id = item
            try:
                if signal == SIG_BOOTSTRAP:
                    # 拆解是长阻塞操作，丢给工作线程，别卡住调度线程
                    self.executor.submit(self._bootstrap, task_id)
                else:
                    self._schedule(task_id)
            except Exception as e:
                logger.error(f"调度任务 {task_id} 异常: {str(e)}", exc_info=True)

    def _bootstrap(self, task_id):
        """建 TeamLeader 会话 + 下发任务描述，完成后触发首轮调度"""
        try:
            ok = func_task.bootstrap_task(task_id)
        except Exception as e:
            logger.error(f"任务 {task_id} 启动异常: {str(e)}", exc_info=True)
            return

        if not ok:
            return

        db = AgentDB()
        task = db.get_task(task_id)
        event_hub.publish(task_id, EV_PLAN_READY, {
            "version": task["todo_version"],
            "todos": func_todo.list_todos(task_id),
        })
        self.submit(task_id)

    def _schedule(self, task_id):
        """重算 ready 并派发"""
        db = AgentDB()
        task = db.get_task(task_id)
        if not task or task["status"] in (
            func_task.TASK_DONE, func_task.TASK_FAILED, func_task.TASK_WAITING_INPUT
        ):
            return

        ready = func_todo.calc_ready_todos(task_id)
        role_running = self._role_running_count()

        for todo in ready:
            if self._inflight_count() >= self.max_concurrent:
                logger.info(f"全局并发已满，{todo['todo_id']} 等待下一轮")
                break

            sess = db.get_session(todo["assignee_session_id"])
            if not sess or sess.get("closed_at"):
                db.update_todo_status(task_id, todo["todo_id"], func_todo.TODO_FAILED,
                                      error="负责执行的会话不存在或已回收")
                self._on_finished(task_id, todo["todo_id"], func_todo.TODO_FAILED)
                continue

            ep = db.get_endpoint(sess["role"])
            if not ep or not int(ep.get("enable", 0)):
                logger.info(f"角色 {sess['role']} 已停用，{todo['todo_id']} 暂不派发")
                continue

            limit = int(ep.get("max_concurrent", 5))
            if role_running.get(sess["role"], 0) >= limit:
                logger.info(f"角色 {sess['role']} 并发已满（{limit}），{todo['todo_id']} 等待")
                continue

            # 同一 session 严格串行：置忙带乐观锁，抢不到就是别人在跑
            if not db.set_session_busy(sess["session_id"], True, todo["todo_id"]):
                continue

            if not db.claim_todo(task_id, todo["todo_id"]):
                db.set_session_busy(sess["session_id"], False)
                continue

            role_running[sess["role"]] = role_running.get(sess["role"], 0) + 1
            self._dispatch(task, todo, sess, ep)

    def _dispatch(self, task, todo, sess, endpoint):
        """提交到工作线程池执行"""
        task_id = task["task_id"]
        todo_id = todo["todo_id"]
        timeout = int(endpoint.get("todo_timeout") or DEFAULT_TODO_TIMEOUT)

        with self.inflight_lock:
            self.inflight[(task_id, todo_id)] = {
                "session_id": sess["session_id"],
                "started_at": time.time(),
                "timeout": timeout,
                "role": sess["role"],
            }

        event_hub.publish(task_id, EV_TODO_DISPATCHED, {
            "todo_id": todo_id,
            "title": todo.get("title"),
            "role": sess["role"],
            "type": todo["todo_type"],
        })

        self.executor.submit(self._run_todo, task, todo, sess, endpoint, timeout)

    def _run_todo(self, task, todo, sess, endpoint, timeout):
        """
        工作线程：发消息、阻塞等 SSE 结束

        平台持有这条流，收到 done 即本轮结束，不需要 member 回调。
        """
        task_id = task["task_id"]
        todo_id = todo["todo_id"]
        trace_id = task["trace_id"]
        db = AgentDB()

        try:
            dep_results = func_todo.collect_dep_results(task_id, todo)
            message = func_agent_client.build_todo_message(
                todo, task["todo_version"], dep_results
            )
            db.add_interaction(task_id, "platform", f"member:{sess['session_id']}",
                               "command", message, trace_id=trace_id, todo_id=todo_id)

            logger.info(f"[{trace_id}] 派发 {todo_id} → {sess['role']} session={sess['session_id']}")

            result = func_agent_client.chat(
                endpoint=endpoint["endpoint"],
                message=message,
                trace_id=trace_id,
                session_id=sess["session_id"],
                auth_token=endpoint.get("auth_token"),
                timeout=timeout,
            )

            if result["status"] == "done":
                db.update_todo_status(task_id, todo_id, func_todo.TODO_DONE,
                                      result=result["text"])
                db.add_interaction(task_id, f"member:{sess['session_id']}", "platform",
                                   "result", result["text"], trace_id=trace_id, todo_id=todo_id)
                status = func_todo.TODO_DONE
            else:
                error = result.get("error") or "未知错误"
                db.update_todo_status(task_id, todo_id, func_todo.TODO_FAILED,
                                      result=result.get("text"), error=error)
                db.add_interaction(task_id, f"member:{sess['session_id']}", "platform",
                                   "error", error, trace_id=trace_id, todo_id=todo_id)
                status = func_todo.TODO_FAILED

        except Exception as e:
            logger.error(f"[{trace_id}] 执行 {todo_id} 异常: {str(e)}", exc_info=True)
            db.update_todo_status(task_id, todo_id, func_todo.TODO_FAILED,
                                  error=f"平台执行异常: {str(e)}")
            status = func_todo.TODO_FAILED

        finally:
            with self.inflight_lock:
                self.inflight.pop((task_id, todo_id), None)
            db.set_session_busy(sess["session_id"], False)
            self._drain_pending(sess, endpoint, trace_id)

        self._on_finished(task_id, todo_id, status)

    def _on_finished(self, task_id, todo_id, status):
        """
        todo 结束后的处理：推事件 → 判断是否唤醒 TeamLeader → 重新调度

        唤醒条件：
        - query 类完成 → query_result
        - 失败 → todo_failed（下游永不 ready，要 TeamLeader 重新决策）
        - 所有 action 终结且无在跑 → all_done
        """
        db = AgentDB()
        todo = db.get_todo(task_id, todo_id)
        if not todo:
            return

        if status == func_todo.TODO_DONE:
            event_hub.publish(task_id, EV_TODO_DONE, {
                "todo_id": todo_id,
                "title": todo.get("title"),
                "type": todo["todo_type"],
                "result": todo.get("result") or "",
            })
        else:
            event_hub.publish(task_id, EV_TODO_FAILED, {
                "todo_id": todo_id,
                "title": todo.get("title"),
                "error": todo.get("error") or "",
                "blocked": func_todo.find_blocked_by(task_id, todo_id),
            })

        # 唤醒是长阻塞操作，丢给线程池，别卡住调用方
        wake = self._decide_wake(task_id, todo, status)
        if wake:
            self.executor.submit(self._wake_and_reschedule, task_id, wake[0], wake[1])
        else:
            self.submit(task_id)

    def _decide_wake(self, task_id, todo, status):
        """判断是否该唤醒 TeamLeader，返回 (event, payload) 或 None"""
        if status == func_todo.TODO_FAILED:
            blocked = func_todo.find_blocked_by(task_id, todo["todo_id"])
            payload = (
                f"任务 {todo['todo_id']}（{todo.get('title') or ''}）执行失败。\n"
                f"失败原因：{todo.get('error') or '未知'}\n"
                f"任务内容：{todo['content'][:200]}\n"
            )
            if blocked:
                payload += f"受影响、无法继续的下游任务：{', '.join(blocked)}\n"
            payload += (
                "\n平台不会自动重试。请先确认实际状态（必要时提交 query 类任务去问），"
                "再决定重做、改方案还是放弃。"
            )
            return func_task.WAKE_TODO_FAILED, payload

        if todo["todo_type"] == func_todo.TODO_TYPE_QUERY:
            payload = (
                f"问询 {todo['todo_id']} 已有回复。\n\n"
                f"【问题】{todo['content'][:200]}\n\n"
                f"【回答】\n{todo.get('result') or '(无回复)'}"
            )
            return func_task.WAKE_QUERY_RESULT, payload

        # action 完成：还有活就继续跑，全终结了才唤醒
        if func_todo.has_unfinished(task_id):
            return None
        if func_todo.all_actions_finished(task_id):
            payload = (
                f"当前所有任务均已结束。\n\n{func_todo.summarize_todos(task_id)}\n\n"
                f"如果整体目标已达成，请调用 finish_task 给出结论；"
                f"如果还需要补充工作，继续提交 todo。"
            )
            return func_task.WAKE_ALL_DONE, payload
        return None

    def _wake_and_reschedule(self, task_id, event, payload):
        """唤醒 TeamLeader，它可能提交新 todo，所以之后要再调度一轮"""
        try:
            func_task.wake_teamleader(task_id, event, payload)
        except Exception as e:
            logger.error(f"唤醒 TeamLeader 失败 task={task_id}: {str(e)}", exc_info=True)
        finally:
            self.submit(task_id)

    # ------------------------------------------------------------------
    # 看门狗
    # ------------------------------------------------------------------
    def _watchdog_loop(self):
        """
        扫超时的 todo 和长时间 waiting_input 的任务

        todo 超时靠 requests timeout 自然触发，这里只做兜底告警。
        waiting_input 超时：用户超过 TASK_WAITING_INPUT_TIMEOUT 秒没回复，
        直接标 failed，避免任务永久挂着。
        """
        while self.running:
            time.sleep(WATCHDOG_INTERVAL)
            now = time.time()

            # --- todo 超时兜底告警 ---
            with self.inflight_lock:
                stale = [
                    (key, info) for key, info in self.inflight.items()
                    if now - info["started_at"] > info["timeout"] + WATCHDOG_INTERVAL * 2
                ]
            for (task_id, todo_id), info in stale:
                logger.warning(
                    f"todo {todo_id}(task={task_id}) 已运行 "
                    f"{int(now - info['started_at'])} 秒，超过超时 {info['timeout']} 秒仍未返回"
                )

            # --- waiting_input 超时 ---
            try:
                db = AgentDB()
                waiting = db.list_tasks(status=func_task.TASK_WAITING_INPUT, limit=100)
                for task in waiting:
                    created_at = int(task.get("created_at") or 0)
                    # 用 updated_at 更准确，没有就退到 created_at
                    updated_at = int(task.get("updated_at") or created_at)
                    if now - updated_at > func_task.TASK_WAITING_INPUT_TIMEOUT:
                        logger.warning(
                            f"任务 {task['task_id']} waiting_input 超时"
                            f"（已等待 {int(now - updated_at)} 秒），标记为 failed"
                        )
                        func_task._fail_task(
                            task["task_id"],
                            f"等待用户输入超时（超过 "
                            f"{func_task.TASK_WAITING_INPUT_TIMEOUT // 3600} 小时无回复）"
                        )
            except Exception as e:
                logger.error(f"看门狗检查 waiting_input 超时异常: {str(e)}", exc_info=True)

    # ------------------------------------------------------------------
    # 待发队列
    # ------------------------------------------------------------------
    def enqueue_message(self, session_id, message, reason):
        """
        把消息放进待发队列

        用于 todo 变更/取消通知：当前这一轮停不下来，
        等该 member 本轮结束（收到 done/error）后再作为新消息发出。
        """
        with self.pending_lock:
            self.pending_messages.setdefault(session_id, []).append(
                {"message": message, "reason": reason}
            )

    def _drain_pending(self, sess, endpoint, trace_id):
        """本轮结束后把该 session 的待发消息发出去"""
        with self.pending_lock:
            items = self.pending_messages.pop(sess["session_id"], [])
        if not items:
            return

        db = AgentDB()
        for item in items:
            try:
                func_agent_client.chat(
                    endpoint=endpoint["endpoint"],
                    message=item["message"],
                    trace_id=trace_id,
                    session_id=sess["session_id"],
                    auth_token=endpoint.get("auth_token"),
                    timeout=300,
                )
                db.add_interaction(sess["task_id"], "platform", f"member:{sess['session_id']}",
                                   "notify", item["message"], trace_id=trace_id)
            except Exception as e:
                logger.error(f"待发消息发送失败 session={sess['session_id']}: {str(e)}")

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------
    def _inflight_count(self):
        with self.inflight_lock:
            return len(self.inflight)

    def _role_running_count(self):
        with self.inflight_lock:
            counts = {}
            for info in self.inflight.values():
                counts[info["role"]] = counts.get(info["role"], 0) + 1
            return counts

    def stats(self):
        with self.inflight_lock:
            inflight = len(self.inflight)
        with self.pending_lock:
            pending = sum(len(v) for v in self.pending_messages.values())
        return {
            "running": self.running,
            "inflight": inflight,
            "pending_messages": pending,
            "queue_size": self.signal_queue.qsize(),
            "max_concurrent": self.max_concurrent,
            **event_hub.stats(),
        }


# 全局单例，由 main.py 启动
scheduler = AgentScheduler()
