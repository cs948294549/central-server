"""
设备自动化上线（POAP）相关功能模块

当前提供两层能力：
    配置模板
        - Jinja 渲染（语法限制为 {{ 参数 }} / {% for %} / {% if %}）
        - 从模板里提取参数清单，供前端生成填写表单
    意图规划（在模板之上再封装一层）
        - 统一入参 + 按"模板 × 厂商"绑定的转换脚本
        - 脚本在独立子进程里执行，产出每台设备的模板参数
"""

from function_poap.jinja_template import (
    render_template,
    extract_params,
    validate_template,
    find_missing,
)
from function_poap.jinja_filters import ALLOWED_FILTERS, ALLOWED_TESTS
from function_poap.func_arch_template import (
    get_template_list,
    get_template_detail,
    create_template,
    update_template,
    delete_template,
    duplicate_template,
    get_snapshot_list,
    get_snapshot_detail,
)
from function_poap.func_intent import (
    get_intent_list,
    get_intent_detail,
    save_intent,
    delete_intent,
    duplicate_intent,
    run_intent,
    get_snapshot_list as get_intent_snapshot_list,
    get_snapshot_detail as get_intent_snapshot_detail,
    test_script,
)
from function_poap.intent_runner import run_script, validate_script, IntentScriptError

__all__ = [
    'render_template',
    'extract_params',
    'validate_template',
    'find_missing',
    'ALLOWED_FILTERS',
    'ALLOWED_TESTS',
    'get_template_list',
    'get_template_detail',
    'create_template',
    'update_template',
    'delete_template',
    'duplicate_template',
    'get_snapshot_list',
    'get_snapshot_detail',
    'get_intent_list',
    'get_intent_detail',
    'save_intent',
    'delete_intent',
    'duplicate_intent',
    'run_intent',
    'get_intent_snapshot_list',
    'get_intent_snapshot_detail',
    'test_script',
    'run_script',
    'validate_script',
    'IntentScriptError',
]
