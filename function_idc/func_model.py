"""设备型号 function 层：引用数校验、U 数变更保护，调用 IdcDB"""
import logging

from tables.IdcDB import IdcDB
from function_idc.common import ok, fail, not_found, conflict, to_int, clean_str

logger = logging.getLogger(__name__)


def get_model_list(data=None):
    try:
        db = IdcDB()
        result = db.get_model_list()
        if result == "failed":
            return fail("查询型号列表失败", 500)
        return ok(result)
    except Exception as err:
        logger.error("get_model_list error: %s", err)
        return fail("查询型号列表失败", 500)


def save_model(data):
    data = dict(data or {})
    model_id = to_int(data.get("model_id"))
    name = clean_str(data.get("model_name"))
    device_type = clean_str(data.get("device_type"))
    if not name:
        return fail("型号名称不能为空")
    if not device_type:
        return fail("设备类型不能为空")
    rack_style = clean_str(data.get("rack_style")) or device_type or "other"
    u_size = to_int(data.get("u_size"))
    if u_size is None or u_size < 1 or u_size > 20:
        return fail("占用 U 数需在 1~20 之间")
    rated_power = data.get("rated_power_w")
    if rated_power in (None, ""):
        rated_power = 0
    else:
        rated_power = to_int(rated_power)
    if rated_power is None or rated_power < 0 or rated_power > 100000:
        return fail("额定功率需在 0~100000W 之间")
    try:
        db = IdcDB()
        editing = None
        if model_id:
            editing = db.get_model_by_id(model_id)
            if editing == "failed":
                return fail("查询型号失败", 500)
            if not editing:
                return not_found("型号不存在")
        dup = db.get_model_by_name(name, exclude_id=model_id)
        if dup == "failed":
            return fail("校验型号名称失败", 500)
        if dup:
            return conflict("型号名称 %s 已存在" % name)
        payload = {
            "model_id": model_id,
            "model_name": name,
            "device_type": device_type,
            "rack_style": rack_style,
            "u_size": u_size,
            "rated_power_w": rated_power
        }
        if editing:
            ref = db.count_devices_by_model(model_id)
            if ref == "failed":
                return fail("校验型号引用数失败", 500)
            if ref > 0 and u_size != int(editing.get("u_size") or 0):
                return fail("该型号已被 %d 台设备引用，不能修改占用 U 数" % ref)
            res = db.update_model(payload)
            if res == "failed":
                return fail("保存型号失败", 500)
            return ok(db.get_model_by_id(model_id), "保存成功")
        new_id = db.add_model(payload)
        if new_id == "failed":
            return fail("保存型号失败", 500)
        return ok(db.get_model_by_id(new_id), "保存成功")
    except Exception as err:
        logger.error("save_model error: %s", err)
        return fail("保存型号失败", 500)


def delete_model(data):
    model_id = to_int((data or {}).get("model_id"))
    if not model_id:
        return fail("型号 id 不合法")
    try:
        db = IdcDB()
        model = db.get_model_by_id(model_id)
        if model == "failed":
            return fail("查询型号失败", 500)
        if not model:
            return not_found("型号不存在")
        ref = db.count_devices_by_model(model_id)
        if ref == "failed":
            return fail("校验型号引用数失败", 500)
        if ref > 0:
            return fail("该型号已被 %d 台设备引用，无法删除" % ref)
        db.delete_model(model_id)
        return ok(True, "删除成功")
    except Exception as err:
        logger.error("delete_model error: %s", err)
        return fail("删除型号失败", 500)
