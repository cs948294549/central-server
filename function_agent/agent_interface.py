"""
Agent 平台 MCP 工具定义与分发表

TeamLeader 容器把平台挂成 MCP server（写进它的 mcp-config.json），
通过工具调用来操作平台——它本身是一个 Claude 会话，没法自己发 HTTP，
只能靠工具。HTTP 调用由平台这边代劳。

工具设计原则：
- TeamLeader 不知道任何容器地址，只给 role，平台按 role 查 IP:PORT
- 获取信息优先 get_todo_result 读平台存的结果，不打扰 member
- 要追问就提交 type=query 的 todo，复用调度器管道，不另开链路

参考 function_mcp/mcp_interface.py 的写法：纯手写，不依赖 SDK。
"""
import logging

from function_agent import func_member, func_task, func_todo
from function_agent.func_scheduler import scheduler
from function_agent.func_event import event_hub, EV_PLAN_UPDATED
logger = logging.getLogger(__name__)


# ======================================================================
# 工具实现（MCP 层薄封装：补默认值、触发调度、推事件）
# ======================================================================
def tool_create_member(task_id, teamleader_session_id, role, responsibility, context=None):
    return func_member.create_member_session(
        task_id=task_id,
        teamleader_session_id=teamleader_session_id,
        role=role,
        responsibility=responsibility,
        context=context,
    )


def tool_submit_todos(task_id, teamleader_session_id, base_version, ops):
    """提交后立即触发调度，但不等执行 —— TeamLeader 调完这一轮就该结束"""
    result = func_todo.submit_todos(
        task_id=task_id,
        teamleader_session_id=teamleader_session_id,
        base_version=base_version,
        ops=ops,
    )

    event_hub.publish(task_id, EV_PLAN_UPDATED, {
        "version": result["version"],
        "added": result["added"],
        "updated": result["updated"],
        "cancelled": result["cancelled"],
        "todos": func_todo.list_todos(task_id),
    })

    # 取消正在执行的 todo：当前这一轮停不下来，只能排队等本轮结束再通知
    for todo_id in result["cancelled"]:
        _notify_cancel(task_id, todo_id)

    scheduler.submit(task_id)
    return result


def _notify_cancel(task_id, todo_id):
    """被取消的 todo 若正在执行，把取消通知放进待发队列"""
    todo = func_todo.get_todo(task_id, todo_id)
    if not todo:
        return
    sess = func_member.get_session(todo["assignee_session_id"])
    if not sess or not int(sess.get("busy", 0)):
        return
    if sess.get("current_todo_id") != todo_id:
        return
    scheduler.enqueue_message(
        sess["session_id"],
        f"【任务取消】{todo_id}（{todo.get('title') or ''}）已被取消，"
        f"请停止该任务的后续动作，不要再继续执行。",
        reason="todo_cancelled",
    )


def tool_get_todo_result(task_id, todo_id):
    return func_todo.get_todo_result(task_id, todo_id)


def tool_list_todos(task_id, status=None, todo_type=None):
    task = func_task.get_task(task_id)
    return {
        "version": task["todo_version"],
        "task_status": task["status"],
        "todos": func_todo.list_todos(task_id, status=status, todo_type=todo_type),
    }


def tool_get_task(task_id):
    task = func_task.get_task(task_id)
    # 任务描述和 todo 清单对 TeamLeader 有用，交互记录太长不给
    return {
        "task_id": task["task_id"],
        "description": task["description"],
        "status": task["status"],
        "todo_version": task["todo_version"],
        "todos": task["todos"],
        "members": [
            {"session_id": s["session_id"], "role": s["role"],
             "responsibility": s["responsibility"], "busy": s["busy"]}
            for s in task["sessions"] if s["session_role"] == "member"
        ],
    }


def tool_finish_task(task_id, teamleader_session_id, result, status="done"):
    return func_task.finish_task(
        task_id=task_id,
        teamleader_session_id=teamleader_session_id,
        result=result,
        status=status,
    )


def tool_request_input(task_id, teamleader_session_id, question):
    """TeamLeader 发现信息不足，向用户发起补充请求"""
    return func_task.request_input(
        task_id=task_id,
        teamleader_session_id=teamleader_session_id,
        question=question,
    )


# ======================================================================
# MCP 工具定义
# ======================================================================
AGENT_MCP_TOOLS_prompt = [
    {
        "name": "create_member",
        "description": "创建一个团队成员（member session）。按角色路由到对应的 Agent 容器，在其上新建一个会话并发送角色介绍作为首条消息，返回 session_id。拿到 session_id 后填到 todo 的 assignee_session_id 上，后续派发任务和追问都复用这个会话以保持上下文。只创建角色不下发具体任务，任务通过 submit_todos 提交后由平台按依赖顺序派发。同一角色只需创建一次，多条任务可以派给同一个成员。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "所属任务 ID"},
                "teamleader_session_id": {"type": "string", "description": "你自己的 session_id，平台据此校验身份"},
                "role": {"type": "string", "description": "成员角色，决定路由到哪个 Agent 容器，如 network / server / asset / knowledge"},
                "responsibility": {"type": "string", "description": "该成员的职责描述，写进首条消息"},
                "context": {"type": "string", "description": "任务背景（可选），让成员了解整体目标"}
            },
            "required": ["task_id", "teamleader_session_id", "role", "responsibility"]
        }
    },
    {
        "name": "submit_todos",
        "description": "提交或增量更新 todo-list。支持多次提交：第一批完成后可以根据结果再补一批，新 todo 可以依赖已完成的老 todo。串行/并行/汇聚全靠 deps 表达——deps 为空立即可派发，A 依赖 B 则 B 完成后 A 才派发，多个 todo 依赖同一个则并行。省略的 todo 不受影响，取消必须显式用 cancel 操作。提交后平台自动计算就绪集合并派发，本工具立即返回不等执行完成。注意：已派发（running）或已结束的 todo 不能用 update 改内容，需要重做请新增一条。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "所属任务 ID"},
                "teamleader_session_id": {"type": "string", "description": "你自己的 session_id，平台据此校验身份"},
                "base_version": {"type": "integer", "description": "基于哪个版本提交，首次提交填 0；与当前版本不一致会被拒绝，此时用 list_todos 查最新版本再重试"},
                "ops": {
                    "type": "array",
                    "description": "操作列表",
                    "items": {
                        "type": "object",
                        "properties": {
                            "op": {"type": "string", "description": "操作类型：add（新增）/ update（修改）/ cancel（取消）"},
                            "todo_id": {"type": "string", "description": "op 为 cancel 时必填"},
                            "todo": {
                                "type": "object",
                                "description": "op 为 add / update 时必填",
                                "properties": {
                                    "id": {"type": "string", "description": "todo 唯一标识，跨多次提交共用同一 id 空间，如 T1、T5"},
                                    "type": {"type": "string", "description": "action（执行任务，计入完成度）或 query（只向成员问话获取信息，不计入完成度），默认 action"},
                                    "title": {"type": "string", "description": "简短标题"},
                                    "content": {"type": "string", "description": "具体任务描述或问题内容"},
                                    "deps": {"type": "array", "description": "依赖的 todo id 列表，可引用已完成的老 id；为空表示立即可派发"},
                                    "assignee_session_id": {"type": "string", "description": "负责执行的成员 session_id，必须是本任务下创建过的"}
                                },
                                "required": ["id", "content", "assignee_session_id"]
                            }
                        },
                        "required": ["op"]
                    }
                }
            },
            "required": ["task_id", "teamleader_session_id", "base_version", "ops"]
        }
    },
    {
        "name": "get_todo_result",
        "description": "读取某个 todo 的执行结果。这是获取成员产出的首选方式——平台已存了每个 todo 的完整返回，直接读库不会打扰正在干活的成员。只有结果里缺少你需要的细节时，才提交 type=query 的 todo 去追问。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "所属任务 ID"},
                "todo_id": {"type": "string", "description": "要读取结果的 todo id"}
            },
            "required": ["task_id", "todo_id"]
        }
    },
    {
        "name": "list_todos",
        "description": "列出当前任务的 todo 清单与各自状态（pending / ready / running / done / failed / cancelled），同时返回当前版本号。用于了解整体进度、确认哪些已完成可以作为新 todo 的依赖、以及在提交冲突后获取正确的 base_version。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "所属任务 ID"},
                "status": {"type": "string", "description": "按状态过滤（可选）"},
                "todo_type": {"type": "string", "description": "按类型过滤：action / query（可选）"}
            },
            "required": ["task_id"]
        }
    },
    {
        "name": "get_task",
        "description": "读取任务详情，含原始任务描述、当前 todo-list 版本、所有成员会话及其忙闲状态。被平台唤醒后可以用它回顾全局。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "任务 ID"}
            },
            "required": ["task_id"]
        }
    },
    {
        "name": "finish_task",
        "description": "给出最终结论、结束任务。注意「全部 todo 完成」只是平台唤醒你的条件，不代表任务结束——你可能还要根据结果补充新的 todo。只有确认整体目标达成（或确认无法达成）时才调用这个工具，平台据此收尾并回收所有成员会话。调用后任务不可再修改。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "任务 ID"},
                "teamleader_session_id": {"type": "string", "description": "你自己的 session_id，平台据此校验身份"},
                "result": {"type": "string", "description": "最终汇总结论，会作为任务结果返回给调用方"},
                "status": {"type": "string", "description": "done（完成）或 failed（无法完成），默认 done"}
            },
            "required": ["task_id", "teamleader_session_id", "result"]
        }
    },
    {
        "name": "request_input",
        "description": "向用户请求补充信息。当你发现完成任务所需的关键信息缺失（如设备 IP 未提供、需要用户确认操作范围、变更工单需人工决策等），调用这个工具暂停任务执行并向用户提问。调用后任务进入 waiting_input 状态，平台会高亮提示用户，用户回复后你会被重新唤醒。在等待期间平台不会继续派发新任务。不要用这个工具问可以通过查询成员或读已有结果解决的问题——那些走 query 类 todo 解决。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "任务 ID"},
                "teamleader_session_id": {"type": "string", "description": "你自己的 session_id，平台据此校验身份"},
                "question": {"type": "string", "description": "要向用户提出的问题，说清楚缺少什么信息以及为什么需要它"}
            },
            "required": ["task_id", "teamleader_session_id", "question"]
        }
    }
]


# ======================================================================
# 工具名 → 实现函数
# ======================================================================
AGENT_MCP_TOOLS = {
    "create_member": tool_create_member,
    "submit_todos": tool_submit_todos,
    "get_todo_result": tool_get_todo_result,
    "list_todos": tool_list_todos,
    "get_task": tool_get_task,
    "finish_task": tool_finish_task,
    "request_input": tool_request_input,
}
