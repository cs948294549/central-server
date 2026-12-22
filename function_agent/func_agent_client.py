"""
Agent 容器客户端

平台与各 Agent 容器（claude_agent 服务）之间唯一的通信方式：
POST http://<ip>:<port>/agent/chat，SSE 流式返回。

容器侧只有 /agent/chat 一个接口，不加新接口：
- 不带 session_id → 新建 session（用于创建 member，首条消息是角色介绍）
- 带 session_id   → resume 该 session（用于派发 todo、追问）

平台是这次调用的发起方，持有 SSE 流，收到 done 即视为本轮结束，
累积文本就是结果，因此不需要 member 再回调平台。
"""
import json
import logging

import requests

logger = logging.getLogger(__name__)

# SSE 事件类型（与 claude_agent 的 server.js 对齐）
EVENT_TEXT = "text"
EVENT_TOOL_USE = "tool_use"
EVENT_DONE = "done"
EVENT_ERROR = "error"

# query 类 todo 的前缀：约束 member 本轮只回答不执行
QUERY_PREFIX = "[QUERY-ONLY] 本轮仅回答以下问题，不要执行任何操作、不要修改任何配置。\n\n"


def chat(endpoint, message, trace_id, session_id=None, auth_token=None,
         timeout=1800, on_text=None):
    """
    调用 Agent 容器的 /agent/chat，阻塞直到本轮结束

    Args:
        endpoint: 容器地址，如 http://10.1.2.3:3001
        message: 发给 Claude 的消息
        trace_id: 链路标识，容器侧必填
        session_id: 为空则新建 session，否则 resume
        auth_token: 容器 AGENT_AUTH_TOKEN 非空时需要
        timeout: 整轮超时（秒）。超时会断连，触发容器侧 killSession。
                 因为平台对同一 session 严格串行（一次只发一条、持一条流），
                 所以杀掉的必然是本条流对应的进程，不会误伤。
        on_text: 可选回调，收到文本片段时调用，用于实时转发

    Returns:
        {"session_id", "text", "tools", "status": "done"|"error", "error"}
    """
    url = endpoint.rstrip("/") + "/agent/chat"
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"

    body = {"message": message, "trace_id": trace_id}
    if session_id:
        body["session_id"] = session_id

    result = {
        "session_id": session_id,
        "text": "",
        "tools": [],
        "status": "error",
        "error": "",
    }

    try:
        # timeout=(connect, read)：连接超时 30 秒，read 设 None 表示无限等待。
        # SSE 流式读取期间 Claude CLI 加载 MCP / 执行工具时可能长时间无输出，
        # 不能在 socket 层设 read 超时，否则无输出就会被误断。
        # 整轮超时由调度器看门狗负责（dispatcher 层的 timeout 参数只用于 requests
        # 连接阶段，真正的执行超时靠看门狗断连触发 killSession）。
        resp = requests.post(url, json=body, headers=headers, stream=True,
                             timeout=(30, None))
    except requests.Timeout:
        result["error"] = f"连接容器超时（{timeout}秒）"
        return result
    except Exception as e:
        result["error"] = f"连接容器失败: {str(e)}"
        return result

    if resp.status_code != 200:
        result["error"] = f"容器返回 {resp.status_code}: {resp.text[:200]}"
        resp.close()
        return result

    # 新建 session 时从响应头拿 session_id
    result["session_id"] = resp.headers.get("X-Session-Id") or session_id

    chunks = []
    done_result = None
    try:
        for event, data in _iter_sse(resp):
            if event == EVENT_TEXT:
                piece = data.get("content", "")
                chunks.append(piece)
                if on_text:
                    try:
                        on_text(piece)
                    except Exception as e:
                        logger.warning(f"on_text 回调异常: {str(e)}")
            elif event == EVENT_TOOL_USE:
                name = data.get("name")
                if name:
                    result["tools"].append(name)
            elif event == EVENT_DONE:
                result["status"] = "done"
                # 容器在 done 事件里带最终答复（CLI 的 result 字段）。
                # text 事件里混着工具调用之间的过程叙述，不能作为结果使用。
                if isinstance(data.get("result"), str):
                    done_result = data["result"]
                break
            elif event == EVENT_ERROR:
                result["status"] = "error"
                result["error"] = data.get("message", "容器返回未知错误")
                break
    except requests.Timeout:
        result["error"] = f"执行超时（{timeout}秒）"
    except Exception as e:
        result["error"] = f"读取响应流失败: {str(e)}"
    finally:
        resp.close()

    # 优先用最终答复；拿不到（比如老版本容器）退回到累积的文本
    result["text"] = done_result if done_result is not None else "".join(chunks)

    # 流被对端关掉但没收到 done：按失败处理，但保留已拿到的文本
    if result["status"] != "done" and not result["error"]:
        result["error"] = "连接中断，未收到完成事件"

    return result


def _iter_sse(resp):
    """
    逐事件解析 SSE

    服务端格式固定为 "event: <name>\\ndata: <json>\\n\\n"，
    这里按空行切事件，容忍注释行（心跳 ": ..."）。
    """
    event_name = None
    data_lines = []

    for raw in resp.iter_lines(decode_unicode=True):
        if raw is None:
            continue
        line = raw.rstrip("\r")

        if line == "":
            if event_name and data_lines:
                payload = "\n".join(data_lines)
                try:
                    yield event_name, json.loads(payload)
                except ValueError:
                    logger.warning(f"SSE data 解析失败: {payload[:200]}")
            event_name, data_lines = None, []
            continue

        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())


def health(endpoint, auth_token=None, timeout=5):
    """探测容器 /health"""
    url = endpoint.rstrip("/") + "/health"
    headers = {}
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
        if resp.status_code == 200:
            data = resp.json()
            return {
                "ok": True,
                "activeSessions": data.get("activeSessions", 0),
                "activeProcesses": data.get("activeProcesses", 0),
            }
        return {"ok": False, "error": f"HTTP {resp.status_code}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ----------------------------------------------------------------------
# 消息模板
# ----------------------------------------------------------------------
def build_task_message(task_id, description, teamleader_session_id, member_roles=None):
    """
    发给 TeamLeader 的首条消息：交代任务、身份、可用角色、工作方式

    task_id 和 session_id 必须告诉它，因为每次调平台 MCP 工具都要带这两个参数。
    member_roles 是启用中的角色列表 [{role, label, description}]，
    不从工具描述里猜——由平台从 agent_endpoints 读出来告诉它。
    """
    role_lines = []
    for r in (member_roles or []):
        # teamleader 自己不用告诉它
        if r.get("role") == "teamleader":
            continue
        desc = r.get("description") or ""
        role_lines.append(
            f"- {r['role']}（{r.get('label', '')}）" + (f"：{desc}" if desc else "")
        )
    roles_block = (
        "【可用成员角色】\n" + "\n".join(role_lines) + "\n"
        "（以上是平台已登记的角色，create_member 的 role 只能从这里面选，"
        "没有合适的就不要硬凑）\n\n"
    ) if role_lines else ""

    return (
        f"你是本次任务的 TeamLeader，负责拆解任务、组建团队、汇总结论。\n\n"
        f"【任务ID】{task_id}\n"
        f"【你的会话ID】{teamleader_session_id}\n"
        f"（调用平台工具时这两个值都要带上，平台据此校验身份）\n\n"
        f"【任务内容】\n{description}\n\n"
        f"{roles_block}"
        f"【工作方式】\n"
        f"1. 先想清楚这个任务要分几步，每步归哪个角色做\n"
        f"2. 用 create_member 创建需要的团队成员，拿到各自的 session_id\n"
        f"3. 用 submit_todos 提交 todo-list（首次 base_version=0），"
        f"用 deps 表达先后顺序——无依赖的会立刻派发，有依赖的等上游完成\n"
        f"4. 之后平台会按依赖顺序自动派发，完成后唤醒你\n"
        f"5. 被唤醒时可以用 get_todo_result 读结果、补充新的 todo，"
        f"或者用 finish_task 给出最终结论\n\n"
        f"注意：你不需要自己去执行具体工作，也不要直接联系成员——"
        f"所有派发都由平台完成。现在开始拆解。"
    )


def build_member_intro(task_id, role, responsibility, context=None):
    """
    创建 member session 的首条消息

    只做角色设定，不含具体 todo —— todo 在就绪时才派发。
    """
    parts = [
        f"你是本次任务中的「{role}」，职责是：{responsibility}",
        f"\n【任务ID】{task_id}",
    ]
    if context:
        parts.append(f"\n【任务背景】\n{context}")
    parts.append(
        "\n接下来你要处理与上述职责相关的工作，稍后会通过本会话推送具体任务。\n"
        "每条任务都会带上任务编号和依赖项的产出，请基于这些信息执行，"
        "完成后把结果说清楚——你的回复会作为该任务的结果交给 TeamLeader。\n"
        "现在请确认你的角色，不需要做任何其他操作。"
    )
    return "".join(parts)


def build_todo_message(todo, version, dep_results=None):
    """
    派发 todo 的消息

    依赖产出必须带上，否则下游 member 拿不到上游信息
    （如网络 agent 需要资产 agent 登记的设备清单）。
    """
    parts = [
        f"【任务】{todo.get('title') or todo['todo_id']}",
        f"【编号】{todo['todo_id']}（v{version}）",
        f"\n【内容】\n{todo['content']}",
    ]

    if dep_results:
        parts.append("\n\n【依赖项产出】")
        for dep_id, dep in dep_results.items():
            title = dep.get("title") or dep_id
            parts.append(f"\n--- {dep_id} {title} ---\n{dep.get('result') or '(无输出)'}")

    body = "".join(parts)
    if todo.get("todo_type") == "query":
        return QUERY_PREFIX + body
    return body


def build_wake_message(event, task_id, payload):
    """
    唤醒 TeamLeader 的消息，固定三段：事件 / 数据 / 可用动作

    event: query_result | all_done | todo_failed
    """
    actions = (
        "\n\n【可用动作】\n"
        "- 读取某条结果：get_todo_result\n"
        "- 查看全部进度：list_todos\n"
        "- 补充或调整任务：submit_todos（base_version 填当前版本）\n"
        "- 给出最终结论、结束任务：finish_task"
    )
    return f"【事件】{event}\n【任务ID】{task_id}\n\n【数据】\n{payload}{actions}"


def build_user_message(message):
    """用户中途追加的消息，标明来源让 TeamLeader 知道这是人说的话"""
    return (
        f"【来自发起人的消息】\n{message}\n\n"
        f"请判断是否需要调整 todo-list（submit_todos）或直接回复。"
    )
