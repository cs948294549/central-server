from flask import Blueprint, request, g
from api.api_response import APIResponse
from function_poap import (
    render_template,
    extract_params,
    get_intent_list,
    get_intent_detail,
    save_intent,
    delete_intent,
    get_intent_snapshot_list,
    get_intent_snapshot_detail,
    run_intent,
    test_script,
)

# 创建蓝图
poap_bp = Blueprint('poap', __name__, url_prefix='/poap')


def _operator():
    """当前操作人，取不到时留空"""
    return g.user.get("username", "") if hasattr(g, "user") else ""


# ==================== 配置模板 ====================

@poap_bp.route('/template/params', methods=['POST'])
def getTemplateParams():
    """
    从配置模板里提取参数清单
    入参：{"source": "模板文本"} 或 {"configs": {"厂商": "模板文本"}}
    """
    try:
        data = request.json or {}
        source = data.get('source')
        configs = data.get('configs')

        if source is None and not configs:
            return APIResponse.param_error(message="缺少 source 或 configs")

        if source is not None:
            return APIResponse.success(data=extract_params(source), message="提取成功")

        result = {
            vendor: extract_params(text or "")
            for vendor, text in (configs or {}).items()
        }
        return APIResponse.success(data=result, message="提取成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@poap_bp.route('/template/render', methods=['POST'])
def renderTemplate():
    """
    渲染配置模板
    入参：{"source": "模板文本", "context": {参数}, "strict": true}
    strict 为 false 时缺失参数渲染成 <<未填:名字>>，供页面预览
    """
    try:
        data = request.json or {}
        source = data.get('source')
        if source is None:
            return APIResponse.param_error(message="缺少 source")

        context = data.get('context') or {}
        if not isinstance(context, dict):
            return APIResponse.param_error(message="context 必须是对象")

        strict = data.get('strict', True)
        result = render_template(source, context, strict=bool(strict))
        if result["ok"]:
            return APIResponse.success(data=result, message="渲染成功")
        return APIResponse.success(data=result, message="渲染失败，详见 errors")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


# ==================== 意图规划 ====================

@poap_bp.route('/intent/list', methods=['GET'])
def getIntentList():
    """
    获取意图列表（不含脚本全文）
    Query Params:
        keyword: str (可选，模糊搜索名称/架构类型/说明)
        arch_type: str (可选)
        is_active: int (可选，0/1)
        tid: str (可选，只返回引用了该模板的意图)
        page: int (可选，默认 1)
        page_size: int (可选，默认 20)
    """
    try:
        data = {
            "keyword": request.args.get("keyword", ""),
            "arch_type": request.args.get("arch_type", ""),
            "tid": request.args.get("tid", ""),
            "page": request.args.get("page", 1),
            "page_size": request.args.get("page_size", 20),
        }
        is_active = request.args.get("is_active")
        if is_active is not None:
            data["is_active"] = int(is_active)

        result = get_intent_list(data)
        if not result["success"]:
            return APIResponse.error(message=result["message"])
        return APIResponse.success(data=result["data"], message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@poap_bp.route('/intent/detail', methods=['GET'])
def getIntentDetail():
    """
    获取意图详情（含绑定清单与转换脚本）
    Query Params:
        iid: str
    """
    try:
        iid = request.args.get("iid")
        if not iid:
            return APIResponse.param_error(message="缺少参数 iid")

        result = get_intent_detail({"iid": iid})
        if not result["success"]:
            return APIResponse.error(message=result["message"])
        return APIResponse.success(data=result["data"], message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@poap_bp.route('/intent/save', methods=['POST'])
def saveIntent():
    """
    新建或更新意图（按 iid upsert）
    Body: {
        iid: str,
        name: str,
        arch_type: str (可选),
        description: str (可选),
        tags: list (可选),
        is_active: int (可选，默认 1),
        code: str (意图级转换脚本，inputs 为平铺参数表，返回 {ip|tid|vendor: 模板参数}),
        input_schema: list (统一入参清单),
        test_inputs: list (可选，样例入参),
        change_summary: str (可选，写入脚本快照的变更摘要),
        bindings: [
            {tid: str, vendor: str, mode: str, order: int}
        ]
    }
    脚本内容有变化时升版本并写快照；提交里不再出现的绑定会被删除。
    """
    try:
        data = request.json or {}
        if not data.get("iid") or not data.get("name"):
            return APIResponse.param_error(message="缺少必要参数：iid, name")

        data["updated_by"] = _operator()
        result = save_intent(data)
        if not result["success"]:
            return APIResponse.error(message=result["message"], data=result.get("data"))
        return APIResponse.success(data=result["data"], message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@poap_bp.route('/intent/delete', methods=['POST'])
def deleteIntent():
    """
    删除意图（软删除，绑定与快照保留）
    Body: {iid: str}
    """
    try:
        data = request.json or {}
        if not data.get("iid"):
            return APIResponse.param_error(message="缺少参数 iid")

        data["updated_by"] = _operator()
        result = delete_intent(data)
        if not result["success"]:
            return APIResponse.error(message=result["message"])
        return APIResponse.success(message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@poap_bp.route('/intent/run', methods=['POST'])
def runIntent():
    """
    运行意图：平铺入参 -> 执行一次转换脚本 -> 按 "ip|tid|vendor" 索引生成设备意图

    Body: {
        iid: str,                 已保存的意图
        def: {...},               可选，编辑页试运行时传未保存的定义（优先于 iid）
        inputs: {平铺参数表}
    }
    返回 {devices, logs, align, elapsed_ms}。脚本在独立子进程中执行，带超时与内存上限。
    """
    try:
        data = request.json or {}
        if not data.get("iid") and not data.get("def"):
            return APIResponse.param_error(message="缺少参数 iid 或 def")
        if not data.get("inputs"):
            return APIResponse.param_error(message="缺少参数 inputs")

        result = run_intent(data)
        if not result["success"]:
            return APIResponse.error(message=result["message"])
        return APIResponse.success(data=result["data"], message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@poap_bp.route('/intent/snapshot/list', methods=['GET'])
def getIntentSnapshotList():
    """
    意图转换脚本的版本列表（版本倒序，不含脚本全文）
    Query Params:
        iid: str
    """
    try:
        iid = request.args.get("iid")
        if not iid:
            return APIResponse.param_error(message="缺少参数 iid")

        result = get_intent_snapshot_list({"iid": iid})
        if not result["success"]:
            return APIResponse.error(message=result["message"])
        return APIResponse.success(data=result["data"], message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@poap_bp.route('/intent/snapshot/detail', methods=['GET'])
def getIntentSnapshotDetail():
    """
    指定版本的脚本快照（只查看，不提供回滚）
    Query Params:
        iid: str
        version: int
    """
    try:
        iid = request.args.get("iid")
        version = request.args.get("version")
        if not iid or not version:
            return APIResponse.param_error(message="缺少参数 iid 或 version")

        result = get_intent_snapshot_detail({"iid": iid, "version": int(version)})
        if not result["success"]:
            return APIResponse.error(message=result["message"])
        return APIResponse.success(data=result["data"], message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@poap_bp.route('/intent/test', methods=['POST'])
def testScript():
    """
    单独测试意图的转换脚本：给定平铺 inputs 直接执行，不需要意图已保存

    Body: {
        code: str,              脚本全文（编辑框里的当前内容）
        inputs: dict,           平铺参数表
        bindings: [{tid, vendor}] (可选)，提供后按绑定做索引校验与参数对齐
    }
    返回 {ok, params, entries, elapsed_ms}；失败时 ok=false 并带 kind / lineno / message。
    """
    try:
        data = request.json or {}
        if not data.get("code"):
            return APIResponse.param_error(message="缺少参数 code")
        if not isinstance(data.get("inputs"), dict):
            return APIResponse.param_error(message="inputs 必须是 JSON 对象")

        result = test_script(data)
        if not result["success"]:
            return APIResponse.error(message=result["message"], data=result.get("data"))
        return APIResponse.success(data=result["data"], message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))
