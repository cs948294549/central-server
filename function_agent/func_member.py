"""
Member session 管理

核心概念：一个 agent 是一个常驻容器（服务），session 才是任务。
同一个 Agent 容器通过不同 session_id 承载多个任务的上下文，互不干扰。

创建 member 必须走平台，不让 TeamLeader 直连 Agent 容器：
- TeamLeader 不该知道各容器地址，平台按 role 查 IP:PORT 路由
- 创建 session 本身是要落库的 Interaction，session↔task↔role 的登记、
  并发上限、角色白名单、鉴权都在平台这一层统一做
"""
import logging

from tables.AgentDB import AgentDB
from function_agent import func_agent_client

logger = logging.getLogger(__name__)

ROLE_TEAMLEADER = "teamleader"
ROLE_MEMBER = "member"

# 创建 session 的超时：只是让容器建会话并确认角色，不该很慢
CREATE_SESSION_TIMEOUT = 300


def resolve_role_endpoint(role):
    """
    按角色查容器地址

    Returns:
        endpoint 记录 dict，角色不存在或已停用时抛 ValueError
    """
    db = AgentDB()
    ep = db.get_endpoint(role)
    if not ep:
        available = [e["role"] for e in db.get_endpoints(enable_only=True)]
        raise ValueError(
            f"角色 {role} 未在 agent_endpoints 中登记，可用角色：{', '.join(available) or '无'}"
        )
    if not int(ep.get("enable", 0)):
        raise ValueError(f"角色 {role} 已停用")
    return ep


def verify_teamleader(task_id, teamleader_session_id):
    """
    校验调用方确实是该 task 的 TeamLeader

    容器级凭证无法区分是哪个 session 在调，所以每个写操作都要校验这个。
    """
    if not teamleader_session_id:
        raise ValueError("缺少 teamleader_session_id")
    db = AgentDB()
    sess = db.get_session(teamleader_session_id)
    if not sess:
        raise ValueError("teamleader_session_id 不存在")
    if sess["task_id"] != task_id:
        raise ValueError("teamleader_session_id 不属于该任务")
    if sess["session_role"] != ROLE_TEAMLEADER:
        raise ValueError("该会话不是 TeamLeader，无权执行此操作")
    return sess


def verify_assignee(task_id, session_id):
    """校验 assignee_session_id 属于同一 task 且未回收"""
    db = AgentDB()
    sess = db.get_session(session_id)
    if not sess:
        raise ValueError(f"会话 {session_id} 不存在")
    if sess["task_id"] != task_id:
        raise ValueError(f"会话 {session_id} 不属于该任务")
    if sess.get("closed_at"):
        raise ValueError(f"会话 {session_id} 已回收")
    return sess


def create_teamleader_session(task_id, description, trace_id):
    """
    为任务创建 TeamLeader session

    不带 session_id 调 /agent/chat 即新建会话，从响应头拿 session_id。
    首条消息要把 task_id 和 session_id 告诉它 —— 后续调平台 MCP 工具都要带。

    这里有个先有鸡还是先有蛋的问题：首条消息里要带 session_id，
    但 session_id 要等容器返回才知道。解决办法是发两条：
    第一条建会话，拿到 id 后第二条把 id 和任务内容告诉它。
    """
    ep = resolve_role_endpoint(ROLE_TEAMLEADER)
    db = AgentDB()

    # 第一条：建会话
    first = func_agent_client.chat(
        endpoint=ep["endpoint"],
        message="准备接收任务，请回复「就绪」。",
        trace_id=trace_id,
        auth_token=ep.get("auth_token"),
        timeout=CREATE_SESSION_TIMEOUT,
    )
    if first["status"] != "done" or not first["session_id"]:
        raise RuntimeError(f"创建 TeamLeader 会话失败: {first.get('error') or '未返回 session_id'}")

    session_id = first["session_id"]
    db.add_session(
        session_id=session_id,
        task_id=task_id,
        role=ROLE_TEAMLEADER,
        endpoint=ep["endpoint"],
        session_role=ROLE_TEAMLEADER,
        responsibility="拆解任务、组建团队、汇总结论",
    )
    db.set_task_teamleader(task_id, session_id)

    db.add_interaction(
        task_id, "platform", f"teamleader:{session_id}", "command",
        f"创建 TeamLeader 会话 @ {ep['endpoint']}", trace_id=trace_id,
    )
    return session_id, ep


def dispatch_task_to_teamleader(task_id, description, session_id, endpoint, trace_id,
                                timeout=1800):
    """
    把任务描述发给 TeamLeader，等它拆解

    这一轮结束时 TeamLeader 通常已经调过 create_member 和 submit_todos 了
    （MCP 工具调用发生在它这一轮对话内部）。
    """
    db = AgentDB()
    # 把平台登记的角色和描述告诉 TeamLeader，它才知道该建哪些成员、每个能干什么
    member_roles = db.get_endpoints(enable_only=True)
    message = func_agent_client.build_task_message(
        task_id, description, session_id, member_roles=member_roles
    )

    db.add_interaction(task_id, "platform", f"teamleader:{session_id}", "command",
                       message, trace_id=trace_id)

    result = func_agent_client.chat(
        endpoint=endpoint["endpoint"],
        message=message,
        trace_id=trace_id,
        session_id=session_id,
        auth_token=endpoint.get("auth_token"),
        timeout=timeout,
    )

    db.add_interaction(
        task_id, f"teamleader:{session_id}", "platform",
        "result" if result["status"] == "done" else "error",
        result["text"] or result.get("error", ""), trace_id=trace_id,
    )
    return result


def create_member_session(task_id, teamleader_session_id, role, responsibility,
                          context=None):
    """
    创建 member session（供 TeamLeader 通过 MCP 工具调用）

    绑定靠「平台发 id、TeamLeader 回填 id」：
    平台返回 session_id，TeamLeader 把它填到 todo 的 assignee_session_id 上。

    Returns:
        {"session_id", "role", "label"}
    """
    verify_teamleader(task_id, teamleader_session_id)

    db = AgentDB()
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"任务 {task_id} 不存在")
    if task["status"] in ("done", "failed"):
        raise ValueError(f"任务已结束（{task['status']}），不能再创建成员")

    ep = resolve_role_endpoint(role)
    trace_id = task["trace_id"]

    intro = func_agent_client.build_member_intro(task_id, ep["label"], responsibility, context)
    result = func_agent_client.chat(
        endpoint=ep["endpoint"],
        message=intro,
        trace_id=trace_id,
        auth_token=ep.get("auth_token"),
        timeout=CREATE_SESSION_TIMEOUT,
    )
    if result["status"] != "done" or not result["session_id"]:
        raise RuntimeError(f"创建 {role} 会话失败: {result.get('error') or '未返回 session_id'}")

    session_id = result["session_id"]
    db.add_session(
        session_id=session_id,
        task_id=task_id,
        role=role,
        endpoint=ep["endpoint"],
        session_role=ROLE_MEMBER,
        responsibility=responsibility,
    )
    db.add_interaction(task_id, "platform", f"member:{session_id}", "command",
                       intro, trace_id=trace_id)

    logger.info(f"[{trace_id}] 创建成员 {role} session={session_id} task={task_id}")
    return {"session_id": session_id, "role": role, "label": ep["label"]}


def get_session(session_id):
    return AgentDB().get_session(session_id)


def list_task_sessions(task_id, role=None):
    return AgentDB().list_sessions(task_id=task_id, role=role)


def close_task_sessions(task_id):
    """
    任务结束后回收该任务下的所有 session

    回收的是 session 不是容器，容器常驻。
    平台这边只是把记录标 closed，容器侧的 session 会按 SESSION_TIMEOUT 自然过期。
    """
    return AgentDB().close_sessions(task_id)
