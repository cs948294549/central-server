"""布线管理 function 层：线缆端点校验、状态流转，调用 IdcDB"""
import logging

from tables.IdcDB import IdcDB
from function_idc.common import ok, fail, not_found, conflict, to_int, clean_str

logger = logging.getLogger(__name__)

CABLE_TYPES = ("fiber", "copper", "power", "other")
END_TYPES = ("device", "odf", "other")


def get_cable_list(data=None):
    try:
        db = IdcDB()
        result = db.get_cable_list(data or {})
        if result == "failed":
            return fail("查询线缆列表失败", 500)
        return ok(result)
    except Exception as err:
        logger.error("get_cable_list error: %s", err)
        return fail("查询线缆列表失败", 500)


def get_cable_summary(data=None):
    data = dict(data or {})
    data.pop("status", None)
    try:
        db = IdcDB()
        cables = db.get_cable_list(data)
        if cables == "failed":
            return fail("查询线缆汇总失败", 500)
        summary = {"total": len(cables), "pre_deploy": 0, "deployed": 0, "pre_remove": 0}
        for c in cables:
            status = int(c.get("status") or 0)
            if status == 1:
                summary["pre_deploy"] += 1
            elif status == 2:
                summary["deployed"] += 1
            elif status == 3:
                summary["pre_remove"] += 1
        return ok(summary)
    except Exception as err:
        logger.error("get_cable_summary error: %s", err)
        return fail("查询线缆汇总失败", 500)


def get_cable_detail(data):
    cable_id = to_int((data or {}).get("cable_id"))
    if not cable_id:
        return fail("线缆 id 不合法")
    try:
        db = IdcDB()
        cable = db.get_cable_by_id(cable_id)
        if cable == "failed":
            return fail("查询线缆失败", 500)
        if not cable:
            return not_found("线缆不存在")
        return ok(cable)
    except Exception as err:
        logger.error("get_cable_detail error: %s", err)
        return fail("查询线缆失败", 500)


def _normalize_endpoint(db, data, prefix, label):
    end_type = data.get(prefix + "_end_type") or "device"
    if end_type not in END_TYPES:
        return None, "%s类型不合法" % label
    port = clean_str(data.get(prefix + "_port_name"))
    location = clean_str(data.get(prefix + "_location"))
    device_id = None
    if end_type == "device":
        device_id = to_int(data.get(prefix + "_device_id"))
        if not device_id:
            return None, "%s设备不存在" % label
        dev = db.get_device_by_id(device_id)
        if dev == "failed":
            return None, "查询%s设备失败" % label
        if not dev:
            return None, "%s设备不存在" % label
        if not port:
            return None, "%s需填写设备端口名" % label
    else:
        if not location:
            return None, "%s需填写位置/配线架信息" % label
    return {
        "end_type": end_type,
        "device_id": device_id,
        "port_name": port,
        "location": location
    }, None


def _same_endpoint(a, b):
    return (a["end_type"] == b["end_type"] and a["device_id"] == b["device_id"]
            and a["port_name"] == b["port_name"] and a["location"] == b["location"])


def save_cable(data):
    data = dict(data or {})
    cable_id = to_int(data.get("cable_id"))
    cable_no = clean_str(data.get("cable_no")) or None
    cable_type = clean_str(data.get("cable_type"))
    if cable_type not in CABLE_TYPES:
        return fail("请选择线缆类型")
    try:
        db = IdcDB()
        editing = None
        if cable_id:
            editing = db.get_cable_by_id(cable_id)
            if editing == "failed":
                return fail("查询线缆失败", 500)
            if not editing:
                return not_found("线缆不存在")
        if cable_no:
            dup = db.get_cable_by_no(cable_no, exclude_id=cable_id)
            if dup == "failed":
                return fail("校验线缆编号失败", 500)
            if dup:
                return conflict("线缆编号 %s 已存在" % cable_no)
        a, err = _normalize_endpoint(db, data, "a", "A端")
        if err:
            return fail(err)
        b, err = _normalize_endpoint(db, data, "b", "B端")
        if err:
            return fail(err)
        if _same_endpoint(a, b):
            return fail("A端与B端不能相同")
        length_m = None
        if data.get("length_m") not in (None, ""):
            try:
                length_m = float(data.get("length_m"))
            except (TypeError, ValueError):
                return fail("长度必须是非负数字")
            if length_m < 0:
                return fail("长度必须是非负数字")
        payload = {
            "cable_id": cable_id,
            "cable_no": cable_no,
            "cable_type": cable_type,
            "a_end_type": a["end_type"],
            "a_device_id": a["device_id"],
            "a_port_name": a["port_name"],
            "a_location": a["location"],
            "b_end_type": b["end_type"],
            "b_device_id": b["device_id"],
            "b_port_name": b["port_name"],
            "b_location": b["location"],
            "length_m": length_m,
            "route_text": data.get("route_text") or "",
            "operation_desc": clean_str(data.get("operation_desc")),
            "remark": data.get("remark") or ""
        }
        if editing:
            res = db.update_cable(payload)
            if res == "failed":
                return fail("保存线缆失败", 500)
            return ok(db.get_cable_by_id(cable_id), "保存成功")
        status = data.get("status")
        status = 1 if status in (None, "") else to_int(status)
        if status not in (1, 2, 3):
            return fail("线缆状态不合法")
        payload["status"] = status
        new_id = db.add_cable(payload)
        if new_id == "failed":
            return fail("保存线缆失败", 500)
        return ok(db.get_cable_by_id(new_id), "保存成功")
    except Exception as err:
        logger.error("save_cable error: %s", err)
        return fail("保存线缆失败", 500)


def delete_cable(data):
    cable_id = to_int((data or {}).get("cable_id"))
    if not cable_id:
        return fail("线缆 id 不合法")
    try:
        db = IdcDB()
        cable = db.get_cable_by_id(cable_id)
        if cable == "failed":
            return fail("查询线缆失败", 500)
        if not cable:
            return not_found("线缆不存在")
        if int(cable.get("status") or 0) in (2, 3):
            return fail("线缆已布放或待拆除，请先预拆除并确认拆除")
        db.delete_cable(cable_id)
        return ok(True, "删除成功")
    except Exception as err:
        logger.error("delete_cable error: %s", err)
        return fail("删除线缆失败", 500)


def _transition(data, from_status, to_status):
    cable_id = to_int((data or {}).get("cable_id"))
    if not cable_id:
        return fail("线缆 id 不合法")
    try:
        db = IdcDB()
        res = db.transition_cable(cable_id, from_status, to_status)
        if res == "not_found":
            return not_found("线缆不存在")
        if res == "invalid":
            return fail("当前线缆状态不允许该操作")
        if res == "failed":
            return fail("操作失败", 500)
        return ok(db.get_cable_by_id(cable_id), "操作成功")
    except Exception as err:
        logger.error("cable transition error: %s", err)
        return fail("操作失败", 500)


def confirm_deploy(data):
    return _transition(data, 1, 2)


def plan_remove(data):
    return _transition(data, 2, 3)


def cancel_remove(data):
    return _transition(data, 3, 2)


def confirm_remove(data):
    cable_id = to_int((data or {}).get("cable_id"))
    if not cable_id:
        return fail("线缆 id 不合法")
    try:
        db = IdcDB()
        res = db.confirm_remove_cable(cable_id)
        if res == "not_found":
            return not_found("线缆不存在")
        if res == "invalid":
            return fail("当前线缆状态不允许该操作")
        if res == "failed":
            return fail("确认拆除失败", 500)
        return ok(True, "已确认拆除")
    except Exception as err:
        logger.error("confirm_remove error: %s", err)
        return fail("确认拆除失败", 500)
