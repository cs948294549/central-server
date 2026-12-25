from flask import Blueprint, request, g
from api.api_response import APIResponse
from function_idc import (
    get_room_list, get_room_detail, save_room, delete_room,
    get_module_list, get_module_detail, save_module, delete_module,
    get_module_layout, save_module_layout, get_module_overview,
    get_cabinet_list, get_cabinet_detail, save_cabinet, delete_cabinet, get_cabinet_free_u,
    get_device_list, get_device_summary, get_device_detail, save_device,
    place_device, unplace_device, delete_device,
    plan_rack, confirm_rack, cancel_rack, plan_unrack, cancel_unrack, confirm_unrack,
    get_device_request_list, update_device_request, approve_device_request,
    get_cable_list, get_cable_summary, get_cable_detail, save_cable, delete_cable,
    confirm_deploy, plan_remove, cancel_remove, confirm_remove,
    get_model_list, save_model, delete_model,
)
import logging

logger = logging.getLogger(__name__)

idc_bp = Blueprint('idc', __name__, url_prefix='/idc')


def _respond(result, success_message=None):
    if not isinstance(result, dict):
        return APIResponse.error(message="处理失败")
    status = result.get("status")
    if status == "success":
        return APIResponse.success(
            data=result.get("data"),
            message=success_message or result.get("message") or "成功"
        )
    if status == "not_found":
        return APIResponse.not_found_error(message=result.get("message") or "资源不存在")
    if status == "conflict":
        return APIResponse.error(message=result.get("message") or "数据冲突", code=409)
    return APIResponse.error(message=result.get("message") or "操作失败", code=result.get("code") or 400)


def _run(func, data=None, success_message=None, label=""):
    try:
        result = func(data or {})
        return _respond(result, success_message)
    except Exception as e:
        logger.error("%s异常: %s", label or "idc 接口", e)
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


def _user_name():
    try:
        if hasattr(g, "user") and isinstance(g.user, dict):
            return g.user.get("username", "")
    except Exception:
        pass
    return ""


# ==================== 机房 ====================

@idc_bp.route('/room/list', methods=['POST'])
def room_list():
    return _run(get_room_list, request.json or {}, label="查询机房列表")


@idc_bp.route('/room/detail', methods=['POST'])
def room_detail():
    return _run(get_room_detail, request.json or {}, label="查询机房详情")


@idc_bp.route('/room/save', methods=['POST'])
def room_save():
    return _run(save_room, request.json or {}, success_message="保存成功", label="保存机房")


@idc_bp.route('/room/delete', methods=['POST'])
def room_delete():
    return _run(delete_room, request.json or {}, success_message="删除成功", label="删除机房")


# ==================== 模块 ====================

@idc_bp.route('/module/list', methods=['POST'])
def module_list():
    return _run(get_module_list, request.json or {}, label="查询模块列表")


@idc_bp.route('/module/detail', methods=['POST'])
def module_detail():
    return _run(get_module_detail, request.json or {}, label="查询模块详情")


@idc_bp.route('/module/save', methods=['POST'])
def module_save():
    return _run(save_module, request.json or {}, success_message="保存成功", label="保存模块")


@idc_bp.route('/module/delete', methods=['POST'])
def module_delete():
    return _run(delete_module, request.json or {}, success_message="删除成功", label="删除模块")


@idc_bp.route('/module/layout', methods=['POST'])
def module_layout():
    return _run(get_module_layout, request.json or {}, label="查询模块布局")


@idc_bp.route('/module/layout/save', methods=['POST'])
def module_layout_save():
    return _run(save_module_layout, request.json or {}, success_message="布局已保存", label="保存模块布局")


@idc_bp.route('/module/overview', methods=['POST'])
def module_overview():
    return _run(get_module_overview, request.json or {}, label="查询模块总览")


# ==================== 机柜 ====================

@idc_bp.route('/cabinet/list', methods=['POST'])
def cabinet_list():
    return _run(get_cabinet_list, request.json or {}, label="查询机柜列表")


@idc_bp.route('/cabinet/detail', methods=['POST'])
def cabinet_detail():
    return _run(get_cabinet_detail, request.json or {}, label="查询机柜详情")


@idc_bp.route('/cabinet/save', methods=['POST'])
def cabinet_save():
    return _run(save_cabinet, request.json or {}, success_message="保存成功", label="保存机柜")


@idc_bp.route('/cabinet/delete', methods=['POST'])
def cabinet_delete():
    return _run(delete_cabinet, request.json or {}, success_message="删除成功", label="删除机柜")


@idc_bp.route('/cabinet/free_u', methods=['POST'])
def cabinet_free_u():
    return _run(get_cabinet_free_u, request.json or {}, label="查询机柜空闲 U 位")


# ==================== 设备 ====================

@idc_bp.route('/device/list', methods=['POST'])
def device_list():
    return _run(get_device_list, request.json or {}, label="查询设备列表")


@idc_bp.route('/device/summary', methods=['POST'])
def device_summary():
    return _run(get_device_summary, request.json or {}, label="查询设备汇总")


@idc_bp.route('/device/detail', methods=['POST'])
def device_detail():
    return _run(get_device_detail, request.json or {}, label="查询设备详情")


@idc_bp.route('/device/save', methods=['POST'])
def device_save():
    return _run(save_device, request.json or {}, success_message="保存成功", label="保存设备")


@idc_bp.route('/device/place', methods=['POST'])
def device_place():
    return _run(place_device, request.json or {}, success_message="上架成功", label="设备上架")


@idc_bp.route('/device/unplace', methods=['POST'])
def device_unplace():
    return _run(unplace_device, request.json or {}, success_message="下架成功", label="设备下架")


@idc_bp.route('/device/delete', methods=['POST'])
def device_delete():
    return _run(delete_device, request.json or {}, success_message="删除成功", label="删除设备")


@idc_bp.route('/device/plan_rack', methods=['POST'])
def device_plan_rack():
    return _run(plan_rack, request.json or {}, success_message="已标记为预上架", label="预上架")


@idc_bp.route('/device/confirm_rack', methods=['POST'])
def device_confirm_rack():
    return _run(confirm_rack, request.json or {}, success_message="已确认上架", label="确认上架")


@idc_bp.route('/device/cancel_rack', methods=['POST'])
def device_cancel_rack():
    return _run(cancel_rack, request.json or {}, success_message="已取消预上架", label="取消预上架")


@idc_bp.route('/device/plan_unrack', methods=['POST'])
def device_plan_unrack():
    return _run(plan_unrack, request.json or {}, success_message="已标记为预下架", label="预下架")


@idc_bp.route('/device/cancel_unrack', methods=['POST'])
def device_cancel_unrack():
    return _run(cancel_unrack, request.json or {}, success_message="已取消预下架", label="取消预下架")


@idc_bp.route('/device/confirm_unrack', methods=['POST'])
def device_confirm_unrack():
    return _run(confirm_unrack, request.json or {}, success_message="已确认下架", label="确认下架")


@idc_bp.route('/device/request/list', methods=['POST'])
def device_request_list():
    return _run(get_device_request_list, request.json or {}, label="查询待录入设备")


@idc_bp.route('/device/request/update', methods=['POST'])
def device_request_update():
    data = request.json or {}
    if not data.get("handled_by"):
        data["handled_by"] = _user_name()
    return _run(update_device_request, data, success_message="更新成功", label="更新待录入设备")


@idc_bp.route('/device/request/approve', methods=['POST'])
def device_request_approve():
    return _run(approve_device_request, request.json or {}, success_message="录入完成", label="录入待录入设备")


# ==================== 布线 ====================

@idc_bp.route('/cable/list', methods=['POST'])
def cable_list():
    return _run(get_cable_list, request.json or {}, label="查询线缆列表")


@idc_bp.route('/cable/summary', methods=['POST'])
def cable_summary():
    return _run(get_cable_summary, request.json or {}, label="查询线缆汇总")


@idc_bp.route('/cable/detail', methods=['POST'])
def cable_detail():
    return _run(get_cable_detail, request.json or {}, label="查询线缆详情")


@idc_bp.route('/cable/save', methods=['POST'])
def cable_save():
    return _run(save_cable, request.json or {}, success_message="保存成功", label="保存线缆")


@idc_bp.route('/cable/delete', methods=['POST'])
def cable_delete():
    return _run(delete_cable, request.json or {}, success_message="删除成功", label="删除线缆")


@idc_bp.route('/cable/confirm_deploy', methods=['POST'])
def cable_confirm_deploy():
    return _run(confirm_deploy, request.json or {}, success_message="已确认布放", label="确认布放")


@idc_bp.route('/cable/plan_remove', methods=['POST'])
def cable_plan_remove():
    return _run(plan_remove, request.json or {}, success_message="已标记为预拆除", label="预拆除")


@idc_bp.route('/cable/confirm_remove', methods=['POST'])
def cable_confirm_remove():
    return _run(confirm_remove, request.json or {}, success_message="已确认拆除", label="确认拆除")


@idc_bp.route('/cable/cancel_remove', methods=['POST'])
def cable_cancel_remove():
    return _run(cancel_remove, request.json or {}, success_message="已取消预拆除", label="取消预拆除")


# ==================== 设备型号 ====================

@idc_bp.route('/model/list', methods=['POST'])
def model_list():
    return _run(get_model_list, request.json or {}, label="查询型号列表")


@idc_bp.route('/model/save', methods=['POST'])
def model_save():
    return _run(save_model, request.json or {}, success_message="保存成功", label="保存型号")


@idc_bp.route('/model/delete', methods=['POST'])
def model_delete():
    return _run(delete_model, request.json or {}, success_message="删除成功", label="删除型号")
