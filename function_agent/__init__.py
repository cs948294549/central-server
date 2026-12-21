"""
Agent 管理平台功能模块

对外暴露两类能力：
1. HTTP API（api/api_agent.py）：调用方提交任务、订阅事件流、查询状态
2. MCP 工具（agent_interface.py）：TeamLeader 容器通过 MCP 调平台，
   创建 member session、提交 todo-list、读取 todo 结果

设计文档见 projects/claude_agent/docs/AGENT_SCHEDULING.md
"""

from function_agent.func_task import (
    create_task,
    bootstrap_task,
    get_task,
    list_tasks,
    wake_teamleader,
    send_user_message,
    finish_task,
    list_interactions,
)
from function_agent.func_member import (
    create_member_session,
    create_teamleader_session,
    get_session,
    list_task_sessions,
    close_task_sessions,
    resolve_role_endpoint,
    verify_teamleader,
    verify_assignee,
)
from function_agent.func_todo import (
    submit_todos,
    get_todo,
    get_todo_result,
    list_todos,
    calc_ready_todos,
    collect_dep_results,
    summarize_todos,
)
from function_agent.func_scheduler import scheduler
from function_agent.func_event import event_hub

__all__ = [
    'create_task',
    'bootstrap_task',
    'get_task',
    'list_tasks',
    'wake_teamleader',
    'send_user_message',
    'finish_task',
    'list_interactions',
    'create_member_session',
    'create_teamleader_session',
    'get_session',
    'list_task_sessions',
    'close_task_sessions',
    'resolve_role_endpoint',
    'verify_teamleader',
    'verify_assignee',
    'submit_todos',
    'get_todo',
    'get_todo_result',
    'list_todos',
    'calc_ready_todos',
    'collect_dep_results',
    'summarize_todos',
    'scheduler',
    'event_hub',
]
