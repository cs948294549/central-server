"""设备型号 function 层：引用数校验、U 数变更保护，调用 IdcDB"""
import logging

from tables.IdcDB import IdcDB
from function_idc.common import ok, fail, not_found, conflict, to_int, clean_str

logger = logging.getLogger(__name__)


def get_model_list(data=None):
    try:
        result = IdcDB().get_model_list()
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
        editing = None
        if model_id:
            editing = IdcDB().get_model_by_id(model_id)
            if editing == "failed":
                return fail("查询型号失败", 500)
            if not editing:
                return not_found("型号不存在")
        dup = IdcDB().get_model_by_name(name, exclude_id=model_id)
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
            old_u_size = int(editing.get("u_size") or 0)
            res = IdcDB().update_model(payload)
            if res == "failed":
                return fail("保存型号失败", 500)
            model = IdcDB().get_model_by_id(model_id)
            if u_size != old_u_size:
                # U 数变更会同步已上架设备的 end_u，检查是否造成越界/冲突，仅提示不拦截
                issues = IdcDB().get_model_layout_issues(model_id)
                if issues != "failed":
                    tips = []
                    if issues["overflow"]:
                        tips.append("%d 台设备超出机柜总 U 数" % len(issues["overflow"]))
                    if issues["conflict"]:
                        tips.append("%d 台设备与其他设备 U 位冲突" % len(issues["conflict"]))
                    if tips:
                        model["layout_warning"] = "U 数已同步到已上架设备，但" + "，".join(tips) + "，请到机柜视图调整位置"
            return ok(model, "保存成功")
        new_id = IdcDB().add_model(payload)
        if new_id == "failed":
            return fail("保存型号失败", 500)
        return ok(IdcDB().get_model_by_id(new_id), "保存成功")
    except Exception as err:
        logger.error("save_model error: %s", err)
        return fail("保存型号失败", 500)


def delete_model(data):
    model_id = to_int((data or {}).get("model_id"))
    if not model_id:
        return fail("型号 id 不合法")
    try:
        model = IdcDB().get_model_by_id(model_id)
        if model == "failed":
            return fail("查询型号失败", 500)
        if not model:
            return not_found("型号不存在")
        ref = IdcDB().count_devices_by_model(model_id)
        if ref == "failed":
            return fail("校验型号引用数失败", 500)
        if ref > 0:
            return fail("该型号已被 %d 台设备引用，无法删除" % ref)
        IdcDB().delete_model(model_id)
        return ok(True, "删除成功")
    except Exception as err:
        logger.error("delete_model error: %s", err)
        return fail("删除型号失败", 500)
