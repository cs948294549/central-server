"""
todo-list 管理

平台是 todo-list 的唯一真相源。todo-list 不是一次定稿——
第一批完成后 TeamLeader 可能根据结果再补一批，也可能改/取消未完成的，
所以提交接口是多次、增量的（ops: add / update / cancel）。

平台里没有「批次」这个实体，只有一个 task 下的一张 todo 表：
- todo id 跨多次提交共用同一个 id 空间，新 todo 可以依赖老 todo
- 每次提交 version + 1，保留快照历史，当前状态以最新版为准
- 老 todo 的 running/done/failed 状态不被后续提交影响

串行/并行/汇聚全靠 depends_on 的 DAG 表达，不单独设字段。
"""
import logging

from tables.AgentDB import AgentDB
from function_agent import func_member

logger = logging.getLogger(__name__)

TODO_PENDING = "pending"
TODO_READY = "ready"
TODO_RUNNING = "running"
TODO_DONE = "done"
TODO_FAILED = "failed"
TODO_CANCELLED = "cancelled"

TODO_TYPE_ACTION = "action"
TODO_TYPE_QUERY = "query"

OP_ADD = "add"
OP_UPDATE = "update"
OP_CANCEL = "cancel"

# 未完成状态：这些 todo 还会继续推进
UNFINISHED = (TODO_PENDING, TODO_READY, TODO_RUNNING)


def submit_todos(task_id, teamleader_session_id, base_version, ops):
    """
    提交 / 增量更新 todo-list（供 TeamLeader 通过 MCP 工具调用）

    增量语义：省略的 todo 不受影响，取消必须显式 cancel，
    避免 TeamLeader 漏写导致误删。

    Returns:
        {"version", "added", "updated", "cancelled", "ready"}
    """
    func_member.verify_teamleader(task_id, teamleader_session_id)

    db = AgentDB()
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"任务 {task_id} 不存在")
    if task["status"] in ("done", "failed"):
        raise ValueError(f"任务已结束（{task['status']}），不能再提交 todo")

    if not ops:
        raise ValueError("ops 不能为空")

    current_version = int(task["todo_version"])
    if int(base_version) != current_version:
        raise ValueError(
            f"版本冲突：当前版本为 {current_version}，你提交的 base_version 是 {base_version}。"
            f"请先用 list_todos 查看最新状态再重试"
        )

    existing = {t["todo_id"]: t for t in db.list_todos(task_id)}
    added, updated, cancelled = _validate_ops(task_id, ops, existing, db)

    # 乐观锁：并发提交时第二个会失败
    new_version = current_version + 1
    if not db.bump_todo_version(task_id, current_version):
        raise ValueError("版本冲突：另一次提交刚刚完成，请重新读取状态后再提交")

    for todo in added:
        db.add_todo(task_id, todo, new_version)
    for todo in updated:
        db.update_todo(task_id, todo)
    for todo_id in cancelled:
        db.cancel_todo(task_id, todo_id)

    snapshot = db.list_todos(task_id)
    db.add_todo_version(task_id, new_version, ops, snapshot, teamleader_session_id)
    db.add_interaction(
        task_id, f"teamleader:{teamleader_session_id}", "platform", "command",
        f"提交 todo-list v{new_version}：新增 {len(added)}，修改 {len(updated)}，取消 {len(cancelled)}",
        trace_id=task["trace_id"],
    )

    ready = [t["todo_id"] for t in calc_ready_todos(task_id)]
    logger.info(
        f"[{task['trace_id']}] todo-list v{new_version} task={task_id} "
        f"+{len(added)} ~{len(updated)} -{len(cancelled)} ready={ready}"
    )

    return {
        "version": new_version,
        "added": [t["id"] for t in added],
        "updated": [t["id"] for t in updated],
        "cancelled": cancelled,
        "ready": ready,
        "message": f"已提交 v{new_version}，{len(ready)} 条任务进入派发队列",
    }


def _validate_ops(task_id, ops, existing, db):
    """
    校验并拆分 ops

    校验项：
    - op 合法、必填字段齐全
    - add 的 id 不能与已有冲突
    - update / cancel 的 id 必须存在
    - assignee_session_id 必须属于同一 task
    - deps 引用的 todo 必须存在（可以是已完成的老 id）
    - 依赖图无环
    """
    added, updated, cancelled = [], [], []
    seen_ids = set()

    for idx, op_item in enumerate(ops):
        op = op_item.get("op")
        if op not in (OP_ADD, OP_UPDATE, OP_CANCEL):
            raise ValueError(f"ops[{idx}] 的 op 非法：{op}")

        if op == OP_CANCEL:
            todo_id = op_item.get("todo_id")
            if not todo_id:
                raise ValueError(f"ops[{idx}] cancel 操作缺少 todo_id")
            if todo_id not in existing:
                raise ValueError(f"ops[{idx}] 要取消的 {todo_id} 不存在")
            cancelled.append(todo_id)
            continue

        todo = op_item.get("todo") or {}
        todo_id = todo.get("id")
        if not todo_id:
            raise ValueError(f"ops[{idx}] 缺少 todo.id")
        if todo_id in seen_ids:
            raise ValueError(f"ops 中 {todo_id} 重复出现")
        seen_ids.add(todo_id)

        if op == OP_ADD:
            if todo_id in existing:
                raise ValueError(f"ops[{idx}] 新增的 {todo_id} 已存在，修改请用 update")
            if not todo.get("content"):
                raise ValueError(f"ops[{idx}] {todo_id} 缺少 content")
            if not todo.get("assignee_session_id"):
                raise ValueError(f"ops[{idx}] {todo_id} 缺少 assignee_session_id")
            func_member.verify_assignee(task_id, todo["assignee_session_id"])
            if todo.get("type") and todo["type"] not in (TODO_TYPE_ACTION, TODO_TYPE_QUERY):
                raise ValueError(f"ops[{idx}] {todo_id} 的 type 非法：{todo['type']}")
            added.append(todo)
        else:
            old = existing.get(todo_id)
            if not old:
                raise ValueError(f"ops[{idx}] 要修改的 {todo_id} 不存在，新增请用 add")
            if old["status"] not in (TODO_PENDING, TODO_READY):
                raise ValueError(
                    f"ops[{idx}] {todo_id} 当前状态为 {old['status']}，"
                    f"已派发或已结束的任务不能修改内容；需要重做请新增一条"
                )
            if todo.get("assignee_session_id"):
                func_member.verify_assignee(task_id, todo["assignee_session_id"])
            updated.append(todo)

    # 依赖校验：以「提交后的状态」为准
    merged = {tid: {"deps": t["deps"] or []} for tid, t in existing.items()}
    for todo in added:
        merged[todo["id"]] = {"deps": todo.get("deps") or []}
    for todo in updated:
        if "deps" in todo:
            merged[todo["id"]] = {"deps": todo.get("deps") or []}
    for todo_id in cancelled:
        merged.pop(todo_id, None)

    for todo_id, node in merged.items():
        for dep in node["deps"]:
            if dep not in merged:
                raise ValueError(f"{todo_id} 依赖的 {dep} 不存在或已被取消")

    cycle = _find_cycle(merged)
    if cycle:
        raise ValueError(f"依赖关系成环：{' → '.join(cycle)}")

    return added, updated, cancelled


def _find_cycle(nodes):
    """
    DFS 找环，返回环上的节点路径；无环返回 None

    nodes: {todo_id: {"deps": [...]}}
    """
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {tid: WHITE for tid in nodes}

    def dfs(tid, path):
        color[tid] = GRAY
        path.append(tid)
        for dep in nodes[tid]["deps"]:
            if dep not in color:
                continue
            if color[dep] == GRAY:
                return path[path.index(dep):] + [dep]
            if color[dep] == WHITE:
                found = dfs(dep, path)
                if found:
                    return found
        path.pop()
        color[tid] = BLACK
        return None

    for tid in nodes:
        if color[tid] == WHITE:
            found = dfs(tid, [])
            if found:
                return found
    return None


def calc_ready_todos(task_id):
    """
    计算 ready 集合

    ready 条件：status=pending 且所有 deps 对应 todo 都已 done。
    依赖项为 failed/cancelled 时下游永远不 ready（阻塞），这是预期行为。
    """
    db = AgentDB()
    todos = db.list_todos(task_id)
    status_map = {t["todo_id"]: t["status"] for t in todos}

    ready = []
    for todo in todos:
        if todo["status"] != TODO_PENDING:
            continue
        deps = todo["deps"] or []
        if all(status_map.get(d) == TODO_DONE for d in deps):
            ready.append(todo)
    return ready


def collect_dep_results(task_id, todo):
    """
    收集某 todo 的依赖项产出

    派发下游时必须带上上游结果，否则 member 拿不到上游信息。
    """
    deps = todo.get("deps") or []
    if not deps:
        return {}

    db = AgentDB()
    results = {}
    for dep_id in deps:
        dep = db.get_todo(task_id, dep_id)
        if dep:
            results[dep_id] = {"title": dep.get("title"), "result": dep.get("result")}
    return results


def get_todo(task_id, todo_id):
    return AgentDB().get_todo(task_id, todo_id)


def get_todo_result(task_id, todo_id):
    """
    读取 todo 执行结果（供 TeamLeader 通过 MCP 工具调用）

    这是 TeamLeader 获取信息的主路径：平台已存了每个 todo 的完整返回，
    直接读库不打扰 member。只有结果里缺细节时才提交 type=query 的 todo 追问。
    """
    todo = AgentDB().get_todo(task_id, todo_id)
    if not todo:
        raise ValueError(f"todo {todo_id} 不存在")
    return {
        "todo_id": todo["todo_id"],
        "title": todo.get("title"),
        "status": todo["status"],
        "result": todo.get("result") or "",
        "error": todo.get("error") or "",
    }


def list_todos(task_id, status=None, todo_type=None):
    todos = AgentDB().list_todos(task_id, status=status, todo_type=todo_type)
    return [
        {
            "todo_id": t["todo_id"],
            "type": t["todo_type"],
            "title": t.get("title"),
            "content": t["content"],
            "deps": t["deps"] or [],
            "assignee_session_id": t["assignee_session_id"],
            "status": t["status"],
            "created_version": t["created_version"],
        }
        for t in todos
    ]


def summarize_todos(task_id):
    """生成 todo 状态汇总文本，用于唤醒消息的数据段"""
    todos = AgentDB().list_todos(task_id)
    if not todos:
        return "（当前没有任何 todo）"

    marks = {
        TODO_DONE: "✓ 已完成",
        TODO_FAILED: "✗ 失败",
        TODO_RUNNING: "… 执行中",
        TODO_CANCELLED: "— 已取消",
        TODO_PENDING: "○ 待执行",
        TODO_READY: "○ 待派发",
    }
    lines = []
    for t in todos:
        tag = "[问询]" if t["todo_type"] == TODO_TYPE_QUERY else ""
        title = t.get("title") or t["content"][:30]
        line = f"{t['todo_id']} {tag}{title} —— {marks.get(t['status'], t['status'])}"
        if t["status"] == TODO_FAILED and t.get("error"):
            line += f"（{t['error']}）"
        lines.append(line)
    return "\n".join(lines)


def find_blocked_by(task_id, failed_todo_id):
    """
    找出因某条 todo 失败而被阻塞的下游

    直接和间接依赖都算，用于 todo_failed 唤醒消息。
    """
    todos = AgentDB().list_todos(task_id)
    blocked, frontier = set(), {failed_todo_id}

    while frontier:
        nxt = set()
        for todo in todos:
            if todo["todo_id"] in blocked or todo["status"] not in UNFINISHED:
                continue
            if set(todo["deps"] or []) & frontier:
                blocked.add(todo["todo_id"])
                nxt.add(todo["todo_id"])
        frontier = nxt

    return sorted(blocked)


def all_actions_finished(task_id):
    """
    所有 action 类 todo 都已终结（done/failed/cancelled）

    query 类不计入完成度判定 —— 它只是借调度器这条管道走一趟。
    """
    todos = AgentDB().list_todos(task_id, todo_type=TODO_TYPE_ACTION)
    if not todos:
        return False
    return all(t["status"] not in UNFINISHED for t in todos)


def has_unfinished(task_id):
    """还有未终结的 todo（含 query）"""
    todos = AgentDB().list_todos(task_id)
    return any(t["status"] in UNFINISHED for t in todos)
