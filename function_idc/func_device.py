"""设备台账 / 待录入设备 function 层：状态流转、U 位校验，调用 IdcDB"""
import logging

from tables.IdcDB import IdcDB
from function_idc.common import ok, fail, not_found, conflict, to_int, clean_str

logger = logging.getLogger(__name__)


def get_device_list(data=None):
    data = data or {}
    try:
        db = IdcDB()
        result = db.get_device_list(data)
        if result == "failed":
            return fail("查询设备列表失败", 500)
        return ok(result)
    except Exception as err:
        logger.error("get_device_list error: %s", err)
        return fail("查询设备列表失败", 500)


def get_device_summary(data=None):
    try:
        db = IdcDB()
        result = db.get_device_summary(data or {})
        if result == "failed":
            return fail("查询设备汇总失败", 500)
        return ok(result)
    except Exception as err:
        logger.error("get_device_summary error: %s", err)
        return fail("查询设备汇总失败", 500)


def get_device_detail(data):
    device_id = to_int((data or {}).get("device_id"))
    if not device_id:
        return fail("设备 id 不合法")
    try:
        db = IdcDB()
        dev = db.get_device_by_id(device_id)
        if dev == "failed":
            return fail("查询设备失败", 500)
        if not dev:
            return not_found("设备不存在")
        return ok(dev)
    except Exception as err:
        logger.error("get_device_detail error: %s", err)
        return fail("查询设备失败", 500)


def save_device(data):
    data = dict(data or {})
    device_id = to_int(data.get("device_id"))
    device_name = clean_str(data.get("device_name"))
    sn = clean_str(data.get("sn"))
    model_id = to_int(data.get("model_id"))
    if not device_name:
        return fail("设备名不能为空")
    if not sn:
        return fail("设备 SN 不能为空")
    if not model_id:
        return fail("请选择设备型号")
    try:
        db = IdcDB()
        editing = None
        if device_id:
            editing = db.get_device_by_id(device_id)
            if editing == "failed":
                return fail("查询设备失败", 500)
            if not editing:
                return not_found("设备不存在")
        model = db.get_model_by_id(model_id)
        if model == "failed":
            return fail("查询设备型号失败", 500)
        if not model:
            return fail("请选择设备型号")
        dup = db.get_device_by_sn(sn, exclude_id=device_id)
        if dup == "failed":
            return fail("校验设备 SN 失败", 500)
        if dup:
            return conflict("已存在 SN 为 %s 的设备" % sn)
        end_u = editing.get("end_u") if editing else None
        if editing and editing.get("cabinet_id") and int(model_id) != int(editing.get("model_id") or 0):
            cab = db.get_cabinet_by_id(editing["cabinet_id"])
            if cab == "failed":
                return fail("查询机柜失败", 500)
            new_end = int(editing.get("start_u") or 0) + int(model.get("u_size") or 0) - 1
            if new_end > int(cab.get("u_height") or 0):
                return fail("起始 U%d + %dU 超出机柜总 U 数 %dU" % (
                    int(editing.get("start_u") or 0), int(model.get("u_size") or 0), int(cab.get("u_height") or 0)))
            conflict_dev = db.get_device_by_cabinet_u(
                editing["cabinet_id"], editing.get("start_u"), new_end, exclude_device_id=device_id
            )
            if conflict_dev == "failed":
                return fail("校验 U 位冲突失败", 500)
            if conflict_dev:
                return conflict("U%d-U%d 已被设备 %s 占用" % (
                    conflict_dev["start_u"], conflict_dev["end_u"], conflict_dev["device_name"]))
            end_u = new_end
        company_raw = data.get("is_company_asset")
        if company_raw in (None, ""):
            is_company_asset = 1
        else:
            is_company_asset = 1 if to_int(company_raw) else 0
        payload = {
            "device_id": device_id,
            "device_name": device_name,
            "sn": sn,
            "oob_mgmt_ip": data.get("oob_mgmt_ip") or "",
            "inband_mgmt_ip": data.get("inband_mgmt_ip") or "",
            "asset_no": data.get("asset_no") or "",
            "is_company_asset": is_company_asset,
            "model_id": model_id,
            "end_u": end_u,
            "remark": data.get("remark") or ""
        }
        if editing:
            res = db.update_device(payload)
            if res == "failed":
                return fail("保存设备失败", 500)
            return ok(db.get_device_by_id(device_id), "保存成功")
        payload.update({"status": 0, "room_id": None, "module_id": None,
                        "cabinet_id": None, "start_u": None})
        new_id = db.add_device(payload)
        if new_id == "failed":
            return fail("保存设备失败", 500)
        return ok(db.get_device_by_id(new_id), "保存成功")
    except Exception as err:
        logger.error("save_device error: %s", err)
        return fail("保存设备失败", 500)


def _place_or_plan(data, target_status, allowed_status=None, action_label="上架"):
    data = dict(data or {})
    device_id = to_int(data.get("device_id"))
    cabinet_id = to_int(data.get("cabinet_id"))
    if not device_id:
        return fail("设备 id 不合法")
    if not cabinet_id:
        return fail("机柜 id 不合法")
    start_u = to_int(data.get("start_u"))
    if start_u is None or start_u < 1:
        return fail("起始 U 位不合法")
    try:
        db = IdcDB()
        dev = db.get_device_by_id(device_id)
        if dev == "failed":
            return fail("查询设备失败", 500)
        if not dev:
            return not_found("设备不存在")
        if allowed_status is not None and int(dev.get("status") or 0) != allowed_status:
            return fail("只有空闲设备可以预上架")
        cab = db.get_cabinet_by_id(cabinet_id)
        if cab == "failed":
            return fail("查询机柜失败", 500)
        if not cab:
            return not_found("机柜不存在")
        if int(cab.get("status") or 0) != 1:
            return fail("机柜状态不是启用，不能%s设备" % action_label)
        model = db.get_model_by_id(dev.get("model_id"))
        if model == "failed":
            return fail("查询设备型号失败", 500)
        if not model:
            return fail("设备型号不存在")
        end_u = start_u + int(model.get("u_size") or 0) - 1
        if end_u > int(cab.get("u_height") or 0):
            return fail("起始 U%d + %dU 超出机柜总 U 数 %dU" % (
                start_u, int(model.get("u_size") or 0), int(cab.get("u_height") or 0)))
        conflict_dev = db.get_device_by_cabinet_u(cabinet_id, start_u, end_u, exclude_device_id=device_id)
        if conflict_dev == "failed":
            return fail("校验 U 位冲突失败", 500)
        if conflict_dev:
            return conflict("U%d-U%d 已被设备 %s 占用" % (
                conflict_dev["start_u"], conflict_dev["end_u"], conflict_dev["device_name"]))
        db.place_device(
            device_id, cab.get("room_id"), cab.get("module_id"), cabinet_id,
            start_u, end_u, target_status
        )
        return ok(db.get_device_by_id(device_id), "操作成功")
    except Exception as err:
        logger.error("place device error: %s", err)
        return fail("%s失败" % action_label, 500)


def place_device(data):
    return _place_or_plan(data, 2, allowed_status=None, action_label="上架")


def plan_rack(data):
    return _place_or_plan(data, 1, allowed_status=0, action_label="预上架")


def _get_device_or_error(db, device_id):
    if not device_id:
        return None, fail("设备 id 不合法")
    dev = db.get_device_by_id(device_id)
    if dev == "failed":
        return None, fail("查询设备失败", 500)
    if not dev:
        return None, not_found("设备不存在")
    return dev, None


def unplace_device(data):
    device_id = to_int((data or {}).get("device_id"))
    try:
        db = IdcDB()
        dev, err = _get_device_or_error(db, device_id)
        if err:
            return err
        if not dev.get("cabinet_id"):
            return fail("设备未上架")
        db.unplace_device(device_id, 0)
        return ok(db.get_device_by_id(device_id), "下架成功")
    except Exception as err:
        logger.error("unplace_device error: %s", err)
        return fail("下架失败", 500)


def confirm_rack(data):
    device_id = to_int((data or {}).get("device_id"))
    try:
        db = IdcDB()
        dev, err = _get_device_or_error(db, device_id)
        if err:
            return err
        if int(dev.get("status") or 0) != 1:
            return fail("只有预上架设备可以确认上架")
        db.set_device_status(device_id, 2)
        return ok(db.get_device_by_id(device_id), "已确认上架")
    except Exception as err:
        logger.error("confirm_rack error: %s", err)
        return fail("确认上架失败", 500)


def cancel_rack(data):
    device_id = to_int((data or {}).get("device_id"))
    try:
        db = IdcDB()
        dev, err = _get_device_or_error(db, device_id)
        if err:
            return err
        if int(dev.get("status") or 0) != 1:
            return fail("只有预上架设备可以取消预上架")
        db.unplace_device(device_id, 0)
        return ok(db.get_device_by_id(device_id), "已取消预上架")
    except Exception as err:
        logger.error("cancel_rack error: %s", err)
        return fail("取消预上架失败", 500)


def plan_unrack(data):
    device_id = to_int((data or {}).get("device_id"))
    try:
        db = IdcDB()
        dev, err = _get_device_or_error(db, device_id)
        if err:
            return err
        if int(dev.get("status") or 0) != 2:
            return fail("只有上架设备可以预下架")
        db.set_device_status(device_id, 3)
        return ok(db.get_device_by_id(device_id), "已标记为预下架")
    except Exception as err:
        logger.error("plan_unrack error: %s", err)
        return fail("预下架失败", 500)


def cancel_unrack(data):
    device_id = to_int((data or {}).get("device_id"))
    try:
        db = IdcDB()
        dev, err = _get_device_or_error(db, device_id)
        if err:
            return err
        if int(dev.get("status") or 0) != 3:
            return fail("只有预下架设备可以取消预下架")
        db.set_device_status(device_id, 2)
        return ok(db.get_device_by_id(device_id), "已取消预下架")
    except Exception as err:
        logger.error("cancel_unrack error: %s", err)
        return fail("取消预下架失败", 500)


def confirm_unrack(data):
    device_id = to_int((data or {}).get("device_id"))
    try:
        db = IdcDB()
        dev, err = _get_device_or_error(db, device_id)
        if err:
            return err
        if int(dev.get("status") or 0) != 3:
            return fail("只有预下架设备可以确认下架")
        db.unplace_device(device_id, 0)
        return ok(db.get_device_by_id(device_id), "已确认下架")
    except Exception as err:
        logger.error("confirm_unrack error: %s", err)
        return fail("确认下架失败", 500)


def delete_device(data):
    device_id = to_int((data or {}).get("device_id"))
    try:
        db = IdcDB()
        dev, err = _get_device_or_error(db, device_id)
        if err:
            return err
        if dev.get("cabinet_id"):
            return fail("设备在架，请先下架后再删除")
        cable_count = db.count_device_cables(device_id)
        if cable_count == "failed":
            return fail("校验设备线缆失败", 500)
        if cable_count > 0:
            return fail("该设备关联 %d 条线缆，请先删除或调整线缆" % cable_count)
        db.delete_device(device_id)
        return ok(True, "删除成功")
    except Exception as err:
        logger.error("delete_device error: %s", err)
        return fail("删除设备失败", 500)


# ==================== 待录入设备 ====================

def get_device_request_list(data=None):
    try:
        db = IdcDB()
        result = db.get_request_list(data or {})
        if result == "failed":
            return fail("查询待录入设备失败", 500)
        return ok(result)
    except Exception as err:
        logger.error("get_device_request_list error: %s", err)
        return fail("查询待录入设备失败", 500)


def update_device_request(data):
    data = dict(data or {})
    ids = data.get("ids") or []
    if not isinstance(ids, list):
        return fail("ids 必须为数组")
    status = data.get("status")
    if status not in (None, "", "pending", "ignored"):
        return fail("待录入状态不合法")
    remark = data.get("remark") if "remark" in data else None
    handled_by = data.get("handled_by") if "handled_by" in data else None
    try:
        db = IdcDB()
        res = db.update_requests(ids, status=status or None, remark=remark, handled_by=handled_by)
        if res == "failed":
            return fail("更新待录入设备失败", 500)
        return ok(True, "更新成功")
    except Exception as err:
        logger.error("update_device_request error: %s", err)
        return fail("更新待录入设备失败", 500)


def approve_device_request(data):
    data = dict(data or {})
    items = data.get("items")
    if not items:
        ids = data.get("ids") or []
        items = [{"request_id": i} for i in ids]
    if not isinstance(items, list) or not items:
        return fail("请选择要录入的待录入设备")
    model_id = to_int(data.get("model_id"))
    if not model_id:
        return fail("请选择设备型号")
    remark = data.get("remark")
    try:
        db = IdcDB()
        model = db.get_model_by_id(model_id)
        if model == "failed":
            return fail("查询设备型号失败", 500)
        if not model:
            return fail("请选择设备型号")
        success = 0
        failed_items = []
        for item in items:
            req_id = to_int(item.get("request_id"))
            req = db.get_request_by_id(req_id) if req_id else None
            if not req or req == "failed":
                failed_items.append({"sn": item.get("request_id"), "reason": "待录入记录不存在"})
                continue
            dup = db.get_device_by_sn(req.get("sn"))
            if dup == "failed":
                failed_items.append({"sn": req.get("sn"), "reason": "校验设备 SN 失败"})
                continue
            if dup:
                failed_items.append({"sn": req.get("sn"), "reason": "台账中已存在相同 SN 的设备"})
                continue
            dev_data = {
                "device_name": req.get("device_name") or req.get("sn"),
                "sn": req.get("sn"),
                "oob_mgmt_ip": item.get("oob_mgmt_ip") if "oob_mgmt_ip" in item else (req.get("oob_mgmt_ip") or ""),
                "inband_mgmt_ip": item.get("inband_mgmt_ip") if "inband_mgmt_ip" in item else (req.get("inband_mgmt_ip") or ""),
                "asset_no": item.get("asset_no") if "asset_no" in item else (req.get("asset_no") or ""),
                "is_company_asset": 1,
                "model_id": model_id,
                "status": 0,
                "remark": remark or req.get("remark") or ""
            }
            new_id = db.add_device(dev_data)
            if new_id == "failed":
                failed_items.append({"sn": req.get("sn"), "reason": "录入失败"})
                continue
            db.delete_request(req_id)
            success += 1
        return ok({"success_count": success, "failed_items": failed_items}, "录入完成")
    except Exception as err:
        logger.error("approve_device_request error: %s", err)
        return fail("录入待录入设备失败", 500)
