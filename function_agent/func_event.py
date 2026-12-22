"""
事件总线

调用方通过 SSE 订阅任务进度：GET /agent/tasks/{id}/events

实现要点：
1. 每个 task 一个 TaskEventBus，内部是环形缓冲 + 订阅者队列集合
2. seq 是任务内自增，断线重连带 Last-Event-ID（或 ?after_seq=）补发
3. 发布时「写缓冲」和「扇出」必须在同一把锁里；
   订阅时「取快照」和「注册」也必须在同一把锁里 ——
   否则两步之间产生的事件会丢失或重复
4. 事件不落库。里程碑事件本来就是 agent_tasks/agent_todos 当前状态的衍生物，
   补不上时发 resync 让客户端重新拉全量，与「转发≠存储」的原则一致
"""
import logging
import queue
import threading
import time
from collections import deque

logger = logging.getLogger(__name__)

# 事件类型
EV_TASK_CREATED = "task_created"
EV_PLAN_READY = "plan_ready"
EV_TODO_DISPATCHED = "todo_dispatched"
EV_TODO_DONE = "todo_done"
EV_TODO_FAILED = "todo_failed"
EV_PLAN_UPDATED = "plan_updated"
EV_LEADER_MESSAGE = "leader_message"
EV_TASK_DONE = "task_done"
EV_RESYNC = "resync"
EV_INPUT_REQUIRED = "input_required"   # TeamLeader 请求用户补充信息

# 每个任务保留的事件数。一个任务几十条 todo、每条最多 3 个事件，百条量级够用
BUFFER_SIZE = 500
# 单个订阅者的队列上限，超了说明客户端消费不过来，直接踢掉让它重连
SUBSCRIBER_QUEUE_SIZE = 1000
# 任务结束后总线保留时长（秒），让晚连上来的客户端还能拿到 task_done
RETAIN_AFTER_FINISH = 600


class TaskEventBus:
    """单个任务的事件总线"""

    def __init__(self, task_id, maxlen=BUFFER_SIZE):
        self.task_id = task_id
        self.buf = deque(maxlen=maxlen)
        self.next_seq = 1
        self.subscribers = set()
        self.lock = threading.Lock()
        self.finished_at = None

    def publish(self, event, data):
        """写缓冲 + 扇出给所有订阅者，两件事在同一把锁内完成"""
        with self.lock:
            item = {
                "seq": self.next_seq,
                "event": event,
                "data": data,
                "ts": int(time.time()),
            }
            self.next_seq += 1
            self.buf.append(item)

            dead = []
            for q in self.subscribers:
                try:
                    q.put_nowait(item)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.subscribers.discard(q)
                logger.warning(f"订阅者队列满，已断开 task={self.task_id}")

            if event == EV_TASK_DONE:
                self.finished_at = item["ts"]

    def subscribe(self, after_seq=0):
        """
        注册订阅者

        取快照和注册必须原子：先取后注册会丢中间事件，先注册后取会重复。

        Returns:
            (queue, backlog, need_resync)
        """
        q = queue.Queue(maxsize=SUBSCRIBER_QUEUE_SIZE)
        with self.lock:
            backlog = [e for e in self.buf if e["seq"] > after_seq]
            # seq 倒退 → 平台重启过，内存里的 seq 从 1 重新开始
            resync = after_seq >= self.next_seq
            # 要补的事件已被环形缓冲挤掉 → 中间有空洞
            gap = bool(self.buf) and self.buf[0]["seq"] > after_seq + 1
            self.subscribers.add(q)
        return q, backlog, (resync or gap)

    def unsubscribe(self, q):
        with self.lock:
            self.subscribers.discard(q)

    def subscriber_count(self):
        with self.lock:
            return len(self.subscribers)

    def expired(self, now=None):
        """任务结束且超过保留期、且没有订阅者时可回收"""
        if self.finished_at is None:
            return False
        now = now or int(time.time())
        return (now - self.finished_at) > RETAIN_AFTER_FINISH and not self.subscribers


class EventHub:
    """所有任务的事件总线集合"""

    def __init__(self):
        self.buses = {}
        self.lock = threading.Lock()

    def get(self, task_id):
        """取或建某任务的总线"""
        with self.lock:
            bus = self.buses.get(task_id)
            if bus is None:
                bus = TaskEventBus(task_id)
                self.buses[task_id] = bus
            return bus

    def publish(self, task_id, event, data):
        self.get(task_id).publish(event, data)

    def cleanup(self):
        """清理已结束且无人订阅的总线，由调度线程定期调用"""
        now = int(time.time())
        with self.lock:
            expired = [tid for tid, bus in self.buses.items() if bus.expired(now)]
            for tid in expired:
                self.buses.pop(tid, None)
        if expired:
            logger.info(f"清理事件总线 {len(expired)} 个")
        return len(expired)

    def stats(self):
        with self.lock:
            return {
                "buses": len(self.buses),
                "subscribers": sum(b.subscriber_count() for b in self.buses.values()),
            }


# 全局单例。平台单实例部署，进程内共享
event_hub = EventHub()


def render_sse(item):
    """
    事件渲染成 SSE 帧

    id 字段是 SSE 协议原生的，浏览器 EventSource 会自动记住最后一条，
    断线重连时放进 Last-Event-ID 请求头，所以前端不用写补发逻辑。
    """
    import json
    return (
        f"id: {item['seq']}\n"
        f"event: {item['event']}\n"
        f"data: {json.dumps(item['data'], ensure_ascii=False)}\n\n"
    )
