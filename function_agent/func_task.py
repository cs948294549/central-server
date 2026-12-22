"""
任务（Task）管理

一个 Task = 调用方提交的一次顶层任务，对应一个 TeamLeader session。
任务生命周期：pending → running → done / failed

注意：「全部 todo done」只是触发唤醒 TeamLeader 的条件，不等于任务结束。
TeamLeader 拿到结果后可能继续提交新 todo，任务真正结束要它明确调 finish_task，
平台据此才收尾、回收 session。
"""
import logging
import time
import uuid

from tables.AgentDB import AgentDB
from function_agent import func_agent_client, func_member, func_todo
from function_agent.func_event import (
    event_hub, EV_TASK_CREATED, EV_TASK_DONE, EV_LEADER_MESSAGE, EV_INPUT_REQUIRED,
)

logger = logging.getLogger(__name__)

TASK_PENDING = "pending"
TASK_RUNNING = "running"
TASK_WAITING_INPUT = "waiting_input"
TASK_DONE = "done"
TASK_FAILED = "failed"

# 唤醒事件
WAKE_QUERY_RESULT = "query_result"
WAKE_ALL_DONE = "all_done"
WAKE_TODO_FAILED = "todo_failed"

# TeamLeader 单轮对话超时：它要拆解任务、调多次 MCP 工具，给足时间
TEAMLEADER_TIMEOUT = 1800

# 唤醒 TeamLeader 的重试参数：最多 3 次，失败后间隔 60 秒再试
WAKE_MAX_RETRIES = 3
WAKE_RETRY_INTERVAL = 60

# waiting_input 状态的超时（秒）：用户一直没回复就把任务标失败，避免永久挂着
TASK_WAITING_INPUT_TIMEOUT = 86400


def create_task(description, trace_id, created_by=None):
    """
    接收调用方提交的任务

    只落库并返回 task_id，不等 TeamLeader 拆解 —— 拆解由调度线程异步跑，
    调用方马上拿到句柄就能订阅事件流。

    Returns:
        {"task_id", "status", "trace_id"}
    """
    task_id = uuid.uuid4().hex
    AgentDB().add_task(task_id, description, trace_id, created_by)

    event_hub.publish(task_id, EV_TASK_CREATED, {
        "task_id": task_id,
        "description": description,
    })

    logger.info(f"[{trace_id}] 创建任务 {task_id}")
    return {"task_id": task_id, "status": TASK_PENDING, "trace_id": trace_id}


def bootstrap_task(task_id):
    """
    启动任务：建 TeamLeader session → 发任务描述 → 等它拆解

    由调度线程调用。TeamLeader 在这一轮里会调 create_member 和 submit_todos，
    这轮结束时 todo-list 通常已经落库了。
    """
    db = AgentDB()
    task = db.get_task(task_id)
    if not task:
        logger.error(f"任务 {task_id} 不存在，无法启动")
        return False

    trace_id = task["trace_id"]
    try:
        session_id, endpoint = func_member.create_teamleader_session(
            task_id, task["description"], trace_id
        )
    except Exception as e:
        logger.error(f"[{trace_id}] 创建 TeamLeader 会话失败: {str(e)}")
        _fail_task(task_id, f"创建 TeamLeader 会话失败: {str(e)}")
        return False

    try:
        result = func_member.dispatch_task_to_teamleader(
            task_id, task["description"], session_id, endpoint, trace_id,
            timeout=TEAMLEADER_TIMEOUT,
        )
    except Exception as e:
        logger.error(f"[{trace_id}] 任务下发 TeamLeader 失败: {str(e)}")
        _fail_task(task_id, f"任务下发失败: {str(e)}")
        return False

    if result["status"] != "done":
        _fail_task(task_id, f"TeamLeader 拆解失败: {result.get('error')}")
        return False

    # 拆解完但一条 todo 都没提交：
    # - 若 task 已进入 waiting_input，说明 TeamLeader 调了 request_input，属于合法路径
    # - 否则视为拆解失败
    if not db.list_todos(task_id):
        task = db.get_task(task_id)
        if task and task["status"] == TASK_WAITING_INPUT:
            logger.info(f"[{trace_id}] TeamLeader 调用 request_input，等待用户输入")
            return True
        _fail_task(task_id, "TeamLeader 未提交任何 todo，任务无法推进")
        return False

    return True


def _fail_task(task_id, reason):
    db = AgentDB()
    db.update_task_status(task_id, TASK_FAILED, reason)
    db.close_sessions(task_id)
    event_hub.publish(task_id, EV_TASK_DONE, {"status": TASK_FAILED, "result": reason})
    logger.error(f"任务 {task_id} 失败: {reason}")


def get_task(task_id):
    """任务详情，含 todo 列表与成员会话"""
    db = AgentDB()
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"任务 {task_id} 不存在")

    return {
        "task_id": task["task_id"],
        "description": task["description"],
        "trace_id": task["trace_id"],
        "teamleader_session_id": task.get("teamleader_session_id"),
        "todo_version": task["todo_version"],
        "status": task["status"],
        "result": task.get("result") or "",
        "created_by": task.get("created_by"),
        "created_at": task["created_at"],
        "finished_at": task.get("finished_at"),
        "todos": func_todo.list_todos(task_id),
        "sessions": [
            {
                "session_id": s["session_id"],
                "role": s["role"],
                "session_role": s["session_role"],
                "responsibility": s.get("responsibility"),
                "busy": int(s.get("busy", 0)),
                "current_todo_id": s.get("current_todo_id"),
                "closed": bool(s.get("closed_at")),
            }
            for s in db.list_sessions(task_id=task_id)
        ],
    }


def list_tasks(status=None, limit=50):
    rows = AgentDB().list_tasks(status=status, limit=limit)
    return [
        {
            "task_id": r["task_id"],
            "description": r["description"],
            "trace_id": r["trace_id"],
            "todo_version": r["todo_version"],
            "status": r["status"],
            "created_by": r.get("created_by"),
            "created_at": r["created_at"],
            "finished_at": r.get("finished_at"),
        }
        for r in rows
    ]


def wake_teamleader(task_id, event, payload):
    """
    唤醒 TeamLeader

    统一入口：平台 resume TeamLeader session，消息里说明本次是什么事件
    （query_result / all_done / todo_failed），并带上相关数据。

    TeamLeader 的回复可能是继续提交新 todo，也可能是调 finish_task 收尾。

    重试策略：最多 3 次（含首次），每次失败等待 WAKE_RETRY_INTERVAL 秒再试。
    以下情况不重试：任务已结束、会话已回收。
    """
    db = AgentDB()
    task = db.get_task(task_id)
    if not task or not task.get("teamleader_session_id"):
        logger.warning(f"任务 {task_id} 没有 TeamLeader 会话，无法唤醒")
        return None
    if task["status"] in (TASK_DONE, TASK_FAILED):
        return None

    session_id = task["teamleader_session_id"]
    sess = db.get_session(session_id)
    if not sess:
        logger.error(f"TeamLeader 会话 {session_id} 记录缺失")
        return None

    trace_id = task["trace_id"]
    message = func_agent_client.build_wake_message(event, task_id, payload)

    db.add_interaction(task_id, "platform", f"teamleader:{session_id}", "notify",
                       message, trace_id=trace_id)

    for attempt in range(1, WAKE_MAX_RETRIES + 1):
        # 每次重试前重新拉任务状态，避免任务在等待期间已结束
        if attempt > 1:
            task = db.get_task(task_id)
            if not task or task["status"] in (TASK_DONE, TASK_FAILED):
                logger.info(f"[{trace_id}] 唤醒重试前任务已结束，取消重试")
                return None
            sess = db.get_session(session_id)
            if not sess or sess.get("closed_at"):
                logger.warning(f"[{trace_id}] TeamLeader 会话已回收，取消重试")
                return None

        result = func_agent_client.chat(
            endpoint=sess["endpoint"],
            message=message,
            trace_id=trace_id,
            session_id=session_id,
            auth_token=_endpoint_token(sess["role"]),
            timeout=TEAMLEADER_TIMEOUT,
        )

        if result["status"] == "done":
            db.add_interaction(
                task_id, f"teamleader:{session_id}", "platform",
                "result", result["text"] or "", trace_id=trace_id,
            )
            return result

        # 失败：记录并判断是否还有重试机会
        logger.warning(
            f"[{trace_id}] 唤醒 TeamLeader 失败（第 {attempt}/{WAKE_MAX_RETRIES} 次）"
            f" event={event}: {result.get('error')}"
        )
        db.add_interaction(
            task_id, f"teamleader:{session_id}", "platform",
            "error",
            f"唤醒失败（第 {attempt} 次）: {result.get('error') or '未知错误'}",
            trace_id=trace_id,
        )

        if attempt < WAKE_MAX_RETRIES:
            logger.info(f"[{trace_id}] {WAKE_RETRY_INTERVAL} 秒后进行第 {attempt + 1} 次唤醒重试")
            time.sleep(WAKE_RETRY_INTERVAL)

    # 三次均失败：标记任务失败，不再挂着
    logger.error(
        f"[{trace_id}] 唤醒 TeamLeader 已重试 {WAKE_MAX_RETRIES} 次均失败，"
        f"任务 {task_id} 标记为 failed"
    )
    _fail_task(task_id, f"唤醒 TeamLeader 失败（已重试 {WAKE_MAX_RETRIES} 次）：{result.get('error')}")
    return None


def request_input(task_id, teamleader_session_id, question):
    """
    TeamLeader 通过 MCP 工具发起「需要补充信息」请求

    调用后：
    - task 状态置为 waiting_input，调度器不会再派发新 todo
    - 推 input_required 事件，前端高亮提示用户
    - TeamLeader 本轮对话结束，等用户通过 send_user_message 回复后再被唤醒

    超时保护：看门狗在 TASK_WAITING_INPUT_TIMEOUT 秒后把任务标 failed。
    """
    func_member.verify_teamleader(task_id, teamleader_session_id)

    db = AgentDB()
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"任务 {task_id} 不存在")
    if task["status"] in (TASK_DONE, TASK_FAILED):
        raise ValueError(f"任务已结束（{task['status']}），无法请求补充")

    db.update_task_status(task_id, TASK_WAITING_INPUT)
    db.add_interaction(
        task_id, f"teamleader:{teamleader_session_id}", "platform",
        "notify", f"[等待用户输入] {question}", trace_id=task["trace_id"],
    )
    event_hub.publish(task_id, EV_INPUT_REQUIRED, {
        "question": question,
        "waiting_since": int(time.time()),
    })
    logger.info(f"[{task['trace_id']}] 任务 {task_id} 等待用户输入: {question[:100]}")
    return {"status": "waiting_input", "question": question}


def send_user_message_async(task_id, message, created_by=None):
    """
    用户中途追加消息给 TeamLeader（异步版本）

    前置校验后立即返回，唤醒 TeamLeader 在后台线程执行，
    TeamLeader 的回复通过 SSE leader_message 事件推送到前端。
    """
    import threading

    db = AgentDB()
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"任务 {task_id} 不存在")
    if task["status"] in (TASK_DONE, TASK_FAILED):
        raise ValueError(f"任务已结束（{task['status']}），无法追加消息")
    if not task.get("teamleader_session_id"):
        raise ValueError("TeamLeader 会话尚未就绪，请稍后再试")

    def _wake():
        try:
            send_user_message(task_id, message, created_by)
            from function_agent.func_scheduler import scheduler
            scheduler.submit(task_id)
        except Exception as e:
            logger.error(f"异步唤醒 TeamLeader 失败 task={task_id}: {str(e)}", exc_info=True)

    threading.Thread(target=_wake, name=f"wake-{task_id[:8]}", daemon=True).start()
    return {"status": "queued", "message": "消息已投递，TeamLeader 回复将通过事件流推送"}


def send_user_message(task_id, message, created_by=None):
    """
    用户中途追加消息给 TeamLeader（同步，供内部调用）

    对话对象是 TeamLeader 不是 member —— 用户该对话的是「项目经理」。
    想让某个成员做什么，由 TeamLeader 翻译成 todo。

    如果 task 处于 waiting_input 状态，收到用户回复后先恢复为 running。
    """
    db = AgentDB()
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"任务 {task_id} 不存在")
    if task["status"] in (TASK_DONE, TASK_FAILED):
        raise ValueError(f"任务已结束（{task['status']}），无法追加消息")
    if not task.get("teamleader_session_id"):
        raise ValueError("TeamLeader 会话尚未就绪，请稍后再试")

    # 用户回复时恢复 running，让调度器能继续工作
    was_waiting = task["status"] == TASK_WAITING_INPUT
    if was_waiting:
        db.update_task_status(task_id, TASK_RUNNING)

    session_id = task["teamleader_session_id"]
    sess = db.get_session(session_id)
    trace_id = task["trace_id"]
    payload = func_agent_client.build_user_message(message)

    db.add_interaction(task_id, f"user:{created_by or 'unknown'}",
                       f"teamleader:{session_id}", "command", message, trace_id=trace_id)

    result = func_agent_client.chat(
        endpoint=sess["endpoint"],
        message=payload,
        trace_id=trace_id,
        session_id=session_id,
        auth_token=_endpoint_token(sess["role"]),
        timeout=TEAMLEADER_TIMEOUT,
    )

    reply = result["text"] if result["status"] == "done" else (result.get("error") or "")
    db.add_interaction(task_id, f"teamleader:{session_id}", "platform",
                       "result" if result["status"] == "done" else "error",
                       reply, trace_id=trace_id)

    event_hub.publish(task_id, EV_LEADER_MESSAGE, {"message": reply})
    return {"status": result["status"], "reply": reply}


def finish_task(task_id, teamleader_session_id, result, status=TASK_DONE):
    """
    任务收尾（供 TeamLeader 通过 MCP 工具调用）

    「全部 todo 完成」只是唤醒条件，任务真正结束要 TeamLeader 显式调这个。
    """
    func_member.verify_teamleader(task_id, teamleader_session_id)

    if status not in (TASK_DONE, TASK_FAILED):
        raise ValueError(f"status 只能是 done 或 failed，收到：{status}")

    db = AgentDB()
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"任务 {task_id} 不存在")
    if task["status"] in (TASK_DONE, TASK_FAILED):
        return {"task_id": task_id, "status": task["status"], "message": "任务已结束，无需重复操作"}

    db.update_task_status(task_id, status, result)
    db.close_sessions(task_id)
    db.add_interaction(task_id, f"teamleader:{teamleader_session_id}", "platform",
                       "result", result, trace_id=task["trace_id"])

    event_hub.publish(task_id, EV_TASK_DONE, {"status": status, "result": result})
    logger.info(f"[{task['trace_id']}] 任务 {task_id} 结束，状态 {status}")

    return {"task_id": task_id, "status": status, "message": "任务已结束，成员会话已回收"}


def list_interactions(task_id, todo_id=None, limit=500):
    return AgentDB().list_interactions(task_id, todo_id=todo_id, limit=limit)


def _endpoint_token(role):
    """取某角色容器的认证 token；角色记录被删了也不该让流程炸掉"""
    try:
        ep = AgentDB().get_endpoint(role)
        return ep.get("auth_token") if ep else None
    except Exception:
        return None
