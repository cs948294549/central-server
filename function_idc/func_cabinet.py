"""机柜 function 层：布局位置、U 位占用校验，调用 IdcDB"""
import logging

from tables.IdcDB import IdcDB
from function_idc.common import (
    ok, fail, not_found, conflict, to_int, clean_str,
    calc_free_ranges, calc_valid_starts
)

logger = logging.getLogger(__name__)


def _validate_grid(db, mod, x, y, exclude_cabinet_id=None):
    if x is None and y is None:
        return None
    if x is None or y is None:
        return "布局坐标必须同时填写或同时为空"
    if x < 0 or y < 0:
        return "布局坐标不合法"
    cols = mod.get("grid_cols", 20)
    rows = mod.get("grid_rows", 10)
    if x >= cols or y >= rows:
        return "位置超出模块网格（%d × %d）" % (cols, rows)
    occupied = db.get_cabinet_by_grid(mod["module_id"], x, y, exclude_id=exclude_cabinet_id)
    if occupied == "failed":
        return "校验机柜位置失败"
    if occupied:
        return "该位置已有摆放在此的机柜 %s" % occupied["cabinet_no"]
    return None


def get_cabinet_list(data=None):
    data = data or {}
    module_id = to_int(data.get("module_id"))
    room_id = to_int(data.get("room_id"))
    try:
        db = IdcDB()
        result = db.get_cabinet_list(module_id=module_id, room_id=room_id)
        if result == "failed":
            return fail("查询机柜列表失败", 500)
        return ok(result)
    except Exception as err:
        logger.error("get_cabinet_list error: %s", err)
        return fail("查询机柜列表失败", 500)


def get_cabinet_detail(data):
    cabinet_id = to_int((data or {}).get("cabinet_id"))
    if not cabinet_id:
        return fail("机柜 id 不合法")
    try:
        db = IdcDB()
        cab = db.get_cabinet_by_id(cabinet_id)
        if cab == "failed":
            return fail("查询机柜失败", 500)
        if not cab:
            return not_found("机柜不存在")
        devices = db.get_cabinet_devices(cabinet_id)
        if devices == "failed":
            return fail("查询机柜设备失败", 500)
        free_ranges = calc_free_ranges(devices, cab.get("u_height", 0))
        return ok({
            "cabinet": cab,
            "devices": devices,
            "free_ranges": free_ranges
        })
    except Exception as err:
        logger.error("get_cabinet_detail error: %s", err)
        return fail("查询机柜详情失败", 500)


def save_cabinet(data):
    data = dict(data or {})
    cabinet_id = to_int(data.get("cabinet_id"))
    module_id = to_int(data.get("module_id"))
    no = clean_str(data.get("cabinet_no"))
    if not module_id:
        return fail("所属模块不存在")
    if not no:
        return fail("机柜编号不能为空")
    u_height = to_int(data.get("u_height")) if data.get("u_height") not in (None, "") else 42
    if u_height is None or u_height < 1 or u_height > 60:
        return fail("总 U 数需在 1~60 之间")
    status = data.get("status")
    status = 1 if status in (None, "") else to_int(status)
    if status not in (0, 1, 2, 3):
        return fail("机柜状态不合法")
    orientation = to_int(data.get("orientation")) if data.get("orientation") not in (None, "") else 0
    if orientation not in (0, 1, 2, 3):
        return fail("朝向不合法")
    x = None if data.get("grid_x") in (None, "") else to_int(data.get("grid_x"))
    y = None if data.get("grid_y") in (None, "") else to_int(data.get("grid_y"))
    try:
        db = IdcDB()
        mod = db.get_module_by_id(module_id)
        if mod == "failed":
            return fail("查询模块失败", 500)
        if not mod:
            return fail("所属模块不存在")
        editing = None
        if cabinet_id:
            editing = db.get_cabinet_by_id(cabinet_id)
            if editing == "failed":
                return fail("查询机柜失败", 500)
            if not editing:
                return not_found("机柜不存在")
        dup = db.get_cabinet_by_no(module_id, no, exclude_id=cabinet_id)
        if dup == "failed":
            return fail("校验机柜编号失败", 500)
        if dup:
            return conflict("模块内已存在机柜编号 %s" % no)
        rated_power = data.get("rated_power_w")
        if rated_power in (None, ""):
            rated_power = editing.get("rated_power_w", 5000) if editing else 5000
        else:
            rated_power = to_int(rated_power)
        if rated_power is None or rated_power < 0 or rated_power > 100000:
            return fail("额定功率需在 0~100000W 之间")
        grid_err = _validate_grid(db, mod, x, y, exclude_cabinet_id=cabinet_id)
        if grid_err:
            return fail(grid_err)
        if editing:
            devices = db.get_cabinet_devices(cabinet_id)
            if devices == "failed":
                return fail("查询机柜设备失败", 500)
            max_end = max([d.get("end_u") or 0 for d in devices] or [0])
            if u_height < max_end:
                return fail("机柜内设备占用到 U%d，总 U 数不能小于 %d" % (max_end, max_end))
        payload = {
            "cabinet_id": cabinet_id,
            "module_id": module_id,
            "cabinet_no": no,
            "cabinet_name": data.get("cabinet_name") or "",
            "description": data.get("description") or "",
            "u_height": u_height,
            "rated_power_w": rated_power,
            "grid_x": x,
            "grid_y": y,
            "orientation": orientation,
            "status": status,
            "remark": data.get("remark") or ""
        }
        if editing:
            pos_changed = (editing.get("grid_x") != x or editing.get("grid_y") != y
                           or editing.get("orientation") != orientation)
            res = db.update_cabinet(payload, bump_layout=pos_changed)
            if res == "failed":
                return fail("保存机柜失败", 500)
            return ok(db.get_cabinet_by_id(cabinet_id), "保存成功")
        new_id = db.add_cabinet(payload)
        if new_id == "failed":
            return fail("保存机柜失败", 500)
        db.bump_layout_version(module_id)
        return ok(db.get_cabinet_by_id(new_id), "保存成功")
    except Exception as err:
        logger.error("save_cabinet error: %s", err)
        return fail("保存机柜失败", 500)


def delete_cabinet(data):
    cabinet_id = to_int((data or {}).get("cabinet_id"))
    if not cabinet_id:
        return fail("机柜 id 不合法")
    try:
        db = IdcDB()
        cab = db.get_cabinet_by_id(cabinet_id)
        if cab == "failed":
            return fail("查询机柜失败", 500)
        if not cab:
            return not_found("机柜不存在")
        count = db.count_cabinet_devices(cabinet_id)
        if count == "failed":
            return fail("校验机柜设备失败", 500)
        if count > 0:
            return fail("机柜内还有 %d 台在架设备，请先下架" % count)
        res = db.delete_cabinet(cabinet_id, bump_layout=True)
        if res == "failed":
            return fail("删除机柜失败", 500)
        return ok(True, "删除成功")
    except Exception as err:
        logger.error("delete_cabinet error: %s", err)
        return fail("删除机柜失败", 500)


def get_cabinet_free_u(data):
    data = data or {}
    cabinet_id = to_int(data.get("cabinet_id"))
    if not cabinet_id:
        return fail("机柜 id 不合法")
    u_size = to_int(data.get("u_size")) or 0
    exclude_id = to_int(data.get("exclude_device_id"))
    try:
        db = IdcDB()
        cab = db.get_cabinet_by_id(cabinet_id)
        if cab == "failed":
            return fail("查询机柜失败", 500)
        if not cab:
            return not_found("机柜不存在")
        devices = db.get_cabinet_devices(cabinet_id)
        if devices == "failed":
            return fail("查询机柜设备失败", 500)
        result = {
            "free_ranges": calc_free_ranges(devices, cab.get("u_height", 0), exclude_id)
        }
        if u_size > 0:
            result["valid_starts"] = calc_valid_starts(devices, cab.get("u_height", 0), u_size, exclude_id)
        return ok(result)
    except Exception as err:
        logger.error("get_cabinet_free_u error: %s", err)
        return fail("查询空闲 U 位失败", 500)
