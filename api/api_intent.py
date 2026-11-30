from flask import Blueprint, request, g
from api.api_response import APIResponse
from function_poap import (
    get_intent_list,
    get_intent_detail,
    save_intent,
    delete_intent,
    duplicate_intent,
    get_intent_snapshot_list,
    get_intent_snapshot_detail,
    run_intent,
    test_script,
)

# 创建蓝图
intent_bp = Blueprint('intent', __name__, url_prefix='/intent')


def _operator():
    """当前操作人，取不到时留空"""
    return g.user.get("username", "") if hasattr(g, "user") else ""


@intent_bp.route('/list', methods=['GET'])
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


@intent_bp.route('/detail', methods=['GET'])
def getIntentDetail():
    """
    获取意图详情（含全部绑定与转换脚本）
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


@intent_bp.route('/save', methods=['POST'])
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
        unit_size: int (可选，默认 1，一个单元的设备台数),
        input_schema: list (统一入参清单),
        test_inputs: list (可选，样例入参),
        change_summary: str (可选，写入脚本快照的变更摘要),
        bindings: [
            {tid: str, vendor: str, mode: str, order: int, code: str}
        ]
    }
    内容有变化的绑定会升版本并写快照；提交里不再出现的绑定会被删除。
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


@intent_bp.route('/delete', methods=['POST'])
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


@intent_bp.route('/duplicate', methods=['POST'])
def duplicateIntent():
    """
    复制意图（绑定一起复制，脚本版本重置为 1）
    Body: {iid: str（源意图）, new_iid: str}
    """
    try:
        data = request.json or {}
        if not data.get("iid") or not data.get("new_iid"):
            return APIResponse.param_error(message="缺少必要参数：iid, new_iid")

        data["created_by"] = _operator()
        result = duplicate_intent(data)
        if not result["success"]:
            return APIResponse.error(message=result["message"])
        return APIResponse.success(data=result["data"], message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@intent_bp.route('/run', methods=['POST'])
def runIntent():
    """
    运行意图：统一入参 -> 按 (tid, vendor) 选中脚本逐台执行 -> 设备意图

    Body: {
        iid: str,                 已保存的意图
        def: {...},               可选，编辑页试运行时传未保存的定义（优先于 iid）
        inputs: {
            批次级字段...,
            units: [{_unit_name, 单元级字段..., devices: [{_hostname, _sn, _member_id, tid, vendor}]}]
        }
    }
    返回 {devices, logs, align}。脚本在独立子进程中执行，带超时与内存上限。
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


@intent_bp.route('/snapshot/list', methods=['GET'])
def getSnapshotList():
    """
    某条绑定的脚本版本列表（版本倒序，不含脚本全文）
    Query Params:
        iid: str
        tid: str
        vendor: str
    """
    try:
        iid = request.args.get("iid")
        tid = request.args.get("tid")
        vendor = request.args.get("vendor")
        if not iid or not tid or not vendor:
            return APIResponse.param_error(message="缺少参数 iid、tid 或 vendor")

        result = get_intent_snapshot_list({"iid": iid, "tid": tid, "vendor": vendor})
        if not result["success"]:
            return APIResponse.error(message=result["message"])
        return APIResponse.success(data=result["data"], message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@intent_bp.route('/snapshot/detail', methods=['GET'])
def getSnapshotDetail():
    """
    指定版本的脚本快照（只查看，不提供回滚）
    Query Params:
        iid: str
        tid: str
        vendor: str
        version: int
    """
    try:
        iid = request.args.get("iid")
        tid = request.args.get("tid")
        vendor = request.args.get("vendor")
        version = request.args.get("version")
        if not iid or not tid or not vendor or not version:
            return APIResponse.param_error(message="缺少参数 iid、tid、vendor 或 version")

        result = get_intent_snapshot_detail({
            "iid": iid, "tid": tid, "vendor": vendor, "version": int(version)
        })
        if not result["success"]:
            return APIResponse.error(message=result["message"])
        return APIResponse.success(data=result["data"], message=result["message"])

    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@intent_bp.route('/test', methods=['POST'])
def testScript():
    """
    单独测试一段转换脚本：给定 inputs 直接执行，不需要意图已保存

    Body: {
        code: str,             脚本全文（编辑框里的当前内容）
        inputs: dict,          该设备的完整 inputs
        tid: str (可选),       提供后顺带做参数对齐
        vendor: str (可选)
    }
    返回 {ok, params, align, elapsed_ms}；失败时 ok=false 并带 kind / lineno / message。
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
