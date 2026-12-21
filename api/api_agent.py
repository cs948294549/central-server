"""
Agent 管理平台 API 入口

三类端点：
1. 角色路由管理（/agent/endpoints/*）：维护 role → IP:PORT 映射
2. 任务管理（/agent/tasks/*）：提交任务、订阅事件流、查询状态、追加消息
3. MCP 端点（/agent/mcp）：供 TeamLeader 容器挂载

MCP 协议实现参考 api/api_mcp.py，同样纯手写不依赖 SDK。

设计文档见 projects/claude_agent/docs/AGENT_SCHEDULING.md
"""
import json
import logging
import queue
import uuid
from functools import wraps

from flask import Blueprint, request, jsonify, g, Response, stream_with_context

from api.api_response import APIResponse
from function_system.user_manage import verify_access_token
from tables.AgentDB import AgentDB
from tables.UsersDB import UsersDB
from function_agent import func_task, func_todo, func_member, func_agent_client
from function_agent.agent_interface import AGENT_MCP_TOOLS, AGENT_MCP_TOOLS_prompt
from function_agent.func_event import event_hub, render_sse, EV_RESYNC
from function_agent.func_scheduler import scheduler, SIG_BOOTSTRAP

logger = logging.getLogger(__name__)

agent_bp = Blueprint('agent', __name__, url_prefix='/agent')

# SSE 心跳间隔（秒），防止反代掐掉空闲连接
SSE_HEARTBEAT = 15


# ======================================================================
# 容器调平台的认证
# ======================================================================
def agent_auth_required(f):
    """
    TeamLeader / Member 容器调平台 MCP 时的认证

    复用 users 表的 Bearer <key>:<secret>，与 api_mcp.py 的 mcp_auth_required 一致。
    容器的 mcp-config.json 里写死 header。

    容器级凭证无法区分是哪个 session 在调，越权防护靠参数校验
    （teamleader_session_id 必须属于该 task），见 func_member.verify_teamleader。
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return APIResponse.error("未提供认证信息", 401)

        token = auth_header.split("Bearer ", 1)[-1].strip()
        if ":" not in token:
            return APIResponse.error("认证格式错误", 401)

        api_key, api_secret = token.split(":", 1)
        if not api_key or not api_secret:
            return APIResponse.error("未提供认证信息", 401)

        try:
            user_infos = UsersDB().getUser({"username": api_key})
        except Exception as e:
            logger.error(f"Agent MCP 认证异常: {str(e)}")
            return APIResponse.error("认证失败", 401)

        if len(user_infos) != 1 or user_infos[0]["identify"] != api_secret:
            logger.warning(f"Agent MCP 认证失败: key={api_key}")
            return APIResponse.error("认证失败", 401)

        g.agent_user = user_infos[0]["username"]
        return f(*args, **kwargs)
    return decorated


def _current_user():
    user = getattr(g, "user", None)
    return user.get("username") if user else None


# ======================================================================
# 角色路由管理
# ======================================================================
@agent_bp.route('/endpoints/list', methods=['POST'])
def list_endpoints():
    """角色路由表，带可选探活"""
    try:
        data = request.get_json(silent=True) or {}
        rows = AgentDB().get_endpoints()

        if data.get("check_health"):
            for row in rows:
                row["health"] = func_agent_client.health(
                    row["endpoint"], row.get("auth_token")
                )

        # token 不回传给前端，只标记有没有配
        for row in rows:
            row["has_token"] = bool(row.pop("auth_token", None))

        return APIResponse.success(data=rows)
    except Exception as e:
        logger.error(f"获取角色路由失败: {str(e)}")
        return APIResponse.server_error(message=f"获取角色路由失败: {str(e)}")


@agent_bp.route('/endpoints/add', methods=['POST'])
def add_endpoint():
    try:
        data = request.get_json()
        if not data:
            return APIResponse.param_error(message="请求体不能为空")
        for field in ("role", "label", "endpoint"):
            if not data.get(field):
                return APIResponse.param_error(message=f"{field} 不能为空")

        if AgentDB().get_endpoint(data["role"]):
            return APIResponse.param_error(message=f"角色 {data['role']} 已存在")

        AgentDB().add_endpoint(data)
        return APIResponse.success(message="添加成功")
    except Exception as e:
        logger.error(f"添加角色路由失败: {str(e)}")
        return APIResponse.server_error(message=f"添加失败: {str(e)}")


@agent_bp.route('/endpoints/update', methods=['POST'])
def update_endpoint():
    try:
        data = request.get_json()
        if not data or not data.get("role"):
            return APIResponse.param_error(message="role 不能为空")

        # 前端不回传 token 时不要把已有的覆盖成空
        if "auth_token" in data and data["auth_token"] == "":
            data.pop("auth_token")

        AgentDB().update_endpoint(data["role"], data)
        return APIResponse.success(message="更新成功")
    except Exception as e:
        logger.error(f"更新角色路由失败: {str(e)}")
        return APIResponse.server_error(message=f"更新失败: {str(e)}")


@agent_bp.route('/endpoints/delete', methods=['POST'])
def delete_endpoint():
    try:
        data = request.get_json()
        if not data or not data.get("role"):
            return APIResponse.param_error(message="role 不能为空")

        sessions = AgentDB().list_sessions(role=data["role"], active_only=True)
        if sessions:
            return APIResponse.param_error(
                message=f"该角色还有 {len(sessions)} 个活跃会话，请先等任务结束"
            )

        AgentDB().delete_endpoint(data["role"])
        return APIResponse.success(message="删除成功")
    except Exception as e:
        logger.error(f"删除角色路由失败: {str(e)}")
        return APIResponse.server_error(message=f"删除失败: {str(e)}")


@agent_bp.route('/endpoints/health', methods=['POST'])
def check_endpoint_health():
    """单个角色探活"""
    try:
        data = request.get_json()
        if not data or not data.get("role"):
            return APIResponse.param_error(message="role 不能为空")

        ep = AgentDB().get_endpoint(data["role"])
        if not ep:
            return APIResponse.not_found_error(message="角色不存在")

        result = func_agent_client.health(ep["endpoint"], ep.get("auth_token"))
        return APIResponse.success(data=result)
    except Exception as e:
        logger.error(f"探活失败: {str(e)}")
        return APIResponse.server_error(message=f"探活失败: {str(e)}")


# ======================================================================
# 任务管理
# ======================================================================
@agent_bp.route('/tasks/create', methods=['POST'])
def create_task():
    """
    提交任务

    落库后立即返回 task_id，不等 TeamLeader 拆解 ——
    拆解由调度线程异步跑，调用方马上就能订阅事件流看进度。
    """
    try:
        data = request.get_json()
        if not data:
            return APIResponse.param_error(message="请求体不能为空")

        description = (data.get("description") or "").strip()
        if not description:
            return APIResponse.param_error(message="description 不能为空")

        trace_id = (data.get("trace_id") or "").strip() or f"agent-{uuid.uuid4().hex[:12]}"

        if not AgentDB().get_endpoint(func_member.ROLE_TEAMLEADER):
            return APIResponse.param_error(
                message="尚未配置 teamleader 角色，请先在角色路由表中添加"
            )

        result = func_task.create_task(description, trace_id, _current_user())
        scheduler.submit(result["task_id"], SIG_BOOTSTRAP)
        return APIResponse.success(data=result, message="任务已提交，正在拆解")
    except Exception as e:
        logger.error(f"创建任务失败: {str(e)}", exc_info=True)
        return APIResponse.server_error(message=f"创建任务失败: {str(e)}")


@agent_bp.route('/tasks/list', methods=['POST'])
def list_tasks():
    try:
        data = request.get_json(silent=True) or {}
        rows = func_task.list_tasks(
            status=data.get("status"),
            limit=int(data.get("limit", 50)),
        )
        return APIResponse.success(data=rows)
    except Exception as e:
        logger.error(f"获取任务列表失败: {str(e)}")
        return APIResponse.server_error(message=f"获取任务列表失败: {str(e)}")


@agent_bp.route('/tasks/detail', methods=['POST'])
def task_detail():
    """任务详情：含 todo 列表、成员会话状态"""
    try:
        data = request.get_json()
        if not data or not data.get("task_id"):
            return APIResponse.param_error(message="task_id 不能为空")
        return APIResponse.success(data=func_task.get_task(data["task_id"]))
    except ValueError as e:
        return APIResponse.not_found_error(message=str(e))
    except Exception as e:
        logger.error(f"获取任务详情失败: {str(e)}")
        return APIResponse.server_error(message=f"获取任务详情失败: {str(e)}")


@agent_bp.route('/tasks/todos', methods=['POST'])
def task_todos():
    try:
        data = request.get_json()
        if not data or not data.get("task_id"):
            return APIResponse.param_error(message="task_id 不能为空")
        return APIResponse.success(data=func_todo.list_todos(
            data["task_id"], status=data.get("status"), todo_type=data.get("todo_type")
        ))
    except Exception as e:
        logger.error(f"获取 todo 列表失败: {str(e)}")
        return APIResponse.server_error(message=f"获取 todo 列表失败: {str(e)}")


@agent_bp.route('/tasks/todo_detail', methods=['POST'])
def todo_detail():
    """单条 todo 详情，含完整执行结果"""
    try:
        data = request.get_json()
        if not data or not data.get("task_id") or not data.get("todo_id"):
            return APIResponse.param_error(message="task_id 和 todo_id 不能为空")

        todo = func_todo.get_todo(data["task_id"], data["todo_id"])
        if not todo:
            return APIResponse.not_found_error(message="todo 不存在")
        return APIResponse.success(data=todo)
    except Exception as e:
        logger.error(f"获取 todo 详情失败: {str(e)}")
        return APIResponse.server_error(message=f"获取 todo 详情失败: {str(e)}")


@agent_bp.route('/tasks/interactions', methods=['POST'])
def task_interactions():
    """
    交互记录

    平台记录「交互」不记录「执行过程」：
    存的是平台↔TeamLeader、平台↔Member 之间的指令与结果，
    不存 Member 内部的推理过程和工具调用明细。
    """
    try:
        data = request.get_json()
        if not data or not data.get("task_id"):
            return APIResponse.param_error(message="task_id 不能为空")

        rows = func_task.list_interactions(
            data["task_id"],
            todo_id=data.get("todo_id"),
            limit=int(data.get("limit", 500)),
        )
        return APIResponse.success(data=rows)
    except Exception as e:
        logger.error(f"获取交互记录失败: {str(e)}")
        return APIResponse.server_error(message=f"获取交互记录失败: {str(e)}")


@agent_bp.route('/tasks/sessions', methods=['POST'])
def task_sessions():
    try:
        data = request.get_json(silent=True) or {}
        rows = AgentDB().list_sessions(
            task_id=data.get("task_id"), role=data.get("role")
        )
        return APIResponse.success(data=rows)
    except Exception as e:
        logger.error(f"获取会话列表失败: {str(e)}")
        return APIResponse.server_error(message=f"获取会话列表失败: {str(e)}")


@agent_bp.route('/tasks/versions', methods=['POST'])
def task_versions():
    """todo-list 的历次提交快照"""
    try:
        data = request.get_json()
        if not data or not data.get("task_id"):
            return APIResponse.param_error(message="task_id 不能为空")
        return APIResponse.success(data=AgentDB().list_todo_versions(data["task_id"]))
    except Exception as e:
        logger.error(f"获取版本历史失败: {str(e)}")
        return APIResponse.server_error(message=f"获取版本历史失败: {str(e)}")


@agent_bp.route('/tasks/message', methods=['POST'])
def task_message():
    """
    中途追加消息给 TeamLeader

    对话对象是 TeamLeader 不是 member —— 用户该对话的是「项目经理」。
    注意：已派发的 todo 停不下来，TeamLeader 只能把它标 cancel 阻止后续动作。
    """
    try:
        data = request.get_json()
        if not data or not data.get("task_id"):
            return APIResponse.param_error(message="task_id 不能为空")

        message = (data.get("message") or "").strip()
        if not message:
            return APIResponse.param_error(message="message 不能为空")

        result = func_task.send_user_message(data["task_id"], message, _current_user())
        scheduler.submit(data["task_id"])
        return APIResponse.success(data=result)
    except ValueError as e:
        return APIResponse.param_error(message=str(e))
    except Exception as e:
        logger.error(f"追加消息失败: {str(e)}", exc_info=True)
        return APIResponse.server_error(message=f"追加消息失败: {str(e)}")


@agent_bp.route('/tasks/events', methods=['GET'])
def task_events():
    """
    事件流（SSE）

    认证走 query 参数：EventSource 是浏览器原生 API，不支持自定义请求头，
    所以 JWT 只能放 URL 上。该路由已在 core/app.py 的 excluded_routes 里排除主认证。

    断线重连：浏览器 EventSource 自动带 Last-Event-ID 头，
    非浏览器客户端可用 ?after_seq=<n>。

    补不上时（断太久事件被挤掉、或平台重启 seq 归零）先发一条 resync，
    客户端收到后重新拉全量状态即可 —— 里程碑事件本来就是
    agent_tasks/agent_todos 当前状态的衍生物，不需要落库。
    """
    token = request.args.get("token", "")
    if not token:
        return APIResponse.error("未提供认证信息", 401)
    try:
        if not verify_access_token(token):
            return APIResponse.error("无效的认证信息", 401)
    except Exception as e:
        logger.warning(f"事件流认证失败: {str(e)}")
        return APIResponse.error("认证失败", 401)

    task_id = request.args.get("task_id")
    if not task_id:
        return APIResponse.param_error(message="task_id 不能为空")

    try:
        after_seq = int(request.headers.get("Last-Event-ID")
                        or request.args.get("after_seq") or 0)
    except ValueError:
        after_seq = 0

    bus = event_hub.get(task_id)
    q, backlog, need_resync = bus.subscribe(after_seq)

    @stream_with_context
    def stream():
        try:
            if need_resync:
                yield (
                    f"event: {EV_RESYNC}\n"
                    f"data: {json.dumps({'reason': '事件已过期或平台重启，请重新拉取任务状态'}, ensure_ascii=False)}\n\n"
                )
            for item in backlog:
                yield render_sse(item)

            while True:
                try:
                    item = q.get(timeout=SSE_HEARTBEAT)
                    yield render_sse(item)
                except queue.Empty:
                    yield ": heartbeat\n\n"
        except GeneratorExit:
            pass
        finally:
            bus.unsubscribe(q)

    return Response(stream(), mimetype="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",   # 让 nginx 不要缓冲 SSE
    })


@agent_bp.route('/stats', methods=['GET'])
def scheduler_stats():
    """调度器运行状态，排查用"""
    try:
        return APIResponse.success(data=scheduler.stats())
    except Exception as e:
        return APIResponse.server_error(message=str(e))


# ======================================================================
# MCP 端点（供 TeamLeader 容器）
# ======================================================================
@agent_bp.route('/mcp', methods=['GET', 'POST'])
@agent_auth_required
def agent_mcp_endpoint():
    """
    MCP 协议端点

    TeamLeader 容器把它写进 mcp-config.json：
        {"mcpServers": {"agent_platform": {
            "type": "http",
            "url": "http://<平台IP>:<端口>/api/agent/mcp",
            "headers": {"Authorization": "Bearer <key>:<secret>"}
        }}}
    """
    if request.method == "POST":
        try:
            req_data = request.get_json(force=True)
        except Exception as e:
            logger.error(f"Agent MCP 请求解析失败: {str(e)}")
            return jsonify({"error": "Invalid JSON"}), 400
        return jsonify(handle_agent_mcp_request(req_data))

    return jsonify({
        "service": "Agent Platform MCP Server",
        "version": "1.0.0",
        "status": "running"
    })


def handle_agent_mcp_request(req):
    """MCP 协议处理，结构同 api/api_mcp.py"""
    method = req.get("method")
    req_id = req.get("id")
    logger.info(f"Agent MCP 请求: method={method}, id={req_id}")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}, "prompts": {}, "resources": {}},
                "serverInfo": {"name": "agent-platform-mcp", "version": "1.0.0"}
            }
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": AGENT_MCP_TOOLS_prompt}}

    if method == "tools/call":
        func_params = req.get("params", {})
        func_name = func_params.get("name", "")

        if func_name not in AGENT_MCP_TOOLS:
            logger.warning(f"Agent MCP 工具未找到: {func_name}")
            return {
                "jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32601, "message": "Tool not found"}
            }

        try:
            result = AGENT_MCP_TOOLS[func_name](**func_params.get("arguments", {}))
            return {
                "jsonrpc": "2.0", "id": req_id,
                "result": {"content": [
                    {"type": "text", "text": json.dumps(result, ensure_ascii=False)}
                ]}
            }
        except ValueError as e:
            # 参数/校验错误：作为工具结果返回，让 TeamLeader 看到原因后自己纠正，
            # 而不是抛 JSON-RPC error 让它只看到一句 Internal error
            logger.warning(f"Agent MCP 工具参数错误: {func_name}: {str(e)}")
            return {
                "jsonrpc": "2.0", "id": req_id,
                "result": {"content": [
                    {"type": "text", "text": json.dumps(
                        {"error": str(e)}, ensure_ascii=False)}
                ], "isError": True}
            }
        except Exception as e:
            logger.error(f"Agent MCP 工具调用失败: {func_name}: {str(e)}", exc_info=True)
            return {
                "jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32603, "message": f"Internal error: {str(e)}"}
            }

    logger.warning(f"Agent MCP 方法未找到: {method}")
    return {
        "jsonrpc": "2.0", "id": req_id,
        "error": {"code": -32601, "message": "Method not found"}
    }


@agent_bp.route('/mcp/tools', methods=['GET'])
@agent_auth_required
def list_mcp_tools():
    return APIResponse.success(
        data={"tools": AGENT_MCP_TOOLS_prompt},
        message="Agent 平台 MCP 工具列表"
    )


__all__ = ['agent_bp']
