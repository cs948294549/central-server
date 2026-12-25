"""机房 / 模块 function 层：参数校验、业务规则，调用 IdcDB"""
import logging

from tables.IdcDB import IdcDB
from function_idc.common import ok, fail, not_found, conflict, to_int, clean_str

logger = logging.getLogger(__name__)


# ==================== 机房 ====================

def get_room_list(data=None):
    try:
        db = IdcDB()
        result = db.get_room_list()
        if result == "failed":
            return fail("查询机房列表失败", 500)
        return ok(result)
    except Exception as err:
        logger.error("get_room_list error: %s", err)
        return fail("查询机房列表失败", 500)


def get_room_detail(data):
    room_id = to_int((data or {}).get("room_id"))
    if not room_id:
        return fail("机房 id 不合法")
    try:
        db = IdcDB()
        room = db.get_room_by_id(room_id)
        if room == "failed":
            return fail("查询机房失败", 500)
        if not room:
            return not_found("机房不存在")
        return ok(room)
    except Exception as err:
        logger.error("get_room_detail error: %s", err)
        return fail("查询机房失败", 500)


def save_room(data):
    data = dict(data or {})
    room_id = to_int(data.get("room_id"))
    room_code = clean_str(data.get("room_code"))
    room_name = clean_str(data.get("room_name"))
    if not room_code:
        return fail("机房编码不能为空")
    if not room_name:
        return fail("机房名称不能为空")
    try:
        db = IdcDB()
        if room_id:
            editing = db.get_room_by_id(room_id)
            if editing == "failed":
                return fail("查询机房失败", 500)
            if not editing:
                return not_found("机房不存在")
        dup = db.get_room_by_code(room_code, exclude_id=room_id)
        if dup == "failed":
            return fail("校验机房编码失败", 500)
        if dup:
            return conflict("已存在机房编码 %s" % room_code)
        payload = {
            "room_id": room_id,
            "room_code": room_code,
            "room_name": room_name,
            "location": data.get("location") or "",
            "provider": data.get("provider") or "",
            "remark": data.get("remark") or ""
        }
        if room_id:
            res = db.update_room(payload)
            if res == "failed":
                return fail("保存机房失败", 500)
            return ok(db.get_room_by_id(room_id), "保存成功")
        new_id = db.add_room(payload)
        if new_id == "failed":
            return fail("保存机房失败", 500)
        return ok(db.get_room_by_id(new_id), "保存成功")
    except Exception as err:
        logger.error("save_room error: %s", err)
        return fail("保存机房失败", 500)


def delete_room(data):
    room_id = to_int((data or {}).get("room_id"))
    if not room_id:
        return fail("机房 id 不合法")
    try:
        db = IdcDB()
        room = db.get_room_by_id(room_id)
        if room == "failed":
            return fail("查询机房失败", 500)
        if not room:
            return not_found("机房不存在")
        count = db.count_room_devices(room_id)
        if count == "failed":
            return fail("校验机房设备失败", 500)
        if count > 0:
            return fail("机房内还有 %d 台在架设备，请先下架" % count)
        res = db.delete_room(room_id)
        if res == "failed":
            return fail("删除机房失败", 500)
        return ok(True, "删除成功")
    except Exception as err:
        logger.error("delete_room error: %s", err)
        return fail("删除机房失败", 500)


# ==================== 模块 ====================

def get_module_list(data=None):
    room_id = to_int((data or {}).get("room_id"))
    try:
        db = IdcDB()
        result = db.get_module_list(room_id=room_id)
        if result == "failed":
            return fail("查询模块列表失败", 500)
        return ok(result)
    except Exception as err:
        logger.error("get_module_list error: %s", err)
        return fail("查询模块列表失败", 500)


def get_module_detail(data):
    module_id = to_int((data or {}).get("module_id"))
    if not module_id:
        return fail("模块 id 不合法")
    try:
        db = IdcDB()
        mod = db.get_module_by_id(module_id)
        if mod == "failed":
            return fail("查询模块失败", 500)
        if not mod:
            return not_found("模块不存在")
        return ok(mod)
    except Exception as err:
        logger.error("get_module_detail error: %s", err)
        return fail("查询模块失败", 500)


def save_module(data):
    data = dict(data or {})
    module_id = to_int(data.get("module_id"))
    room_id = to_int(data.get("room_id"))
    code = clean_str(data.get("module_code"))
    name = clean_str(data.get("module_name"))
    cols = to_int(data.get("grid_cols"))
    rows = to_int(data.get("grid_rows"))
    if not room_id:
        return fail("所属机房不存在")
    if not code:
        return fail("模块编码不能为空")
    if not name:
        return fail("模块名称不能为空")
    if cols is None or cols < 5 or cols > 100:
        return fail("布局列数需在 5~100 之间")
    if rows is None or rows < 5 or rows > 100:
        return fail("布局行数需在 5~100 之间")
    try:
        db = IdcDB()
        room = db.get_room_by_id(room_id)
        if room == "failed":
            return fail("查询机房失败", 500)
        if not room:
            return fail("所属机房不存在")
        editing = None
        if module_id:
            editing = db.get_module_by_id(module_id)
            if editing == "failed":
                return fail("查询模块失败", 500)
            if not editing:
                return not_found("模块不存在")
        dup = db.get_module_by_code(room_id, code, exclude_id=module_id)
        if dup == "failed":
            return fail("校验模块编码失败", 500)
        if dup:
            return conflict("机房内已存在模块编码 %s" % code)
        if editing:
            cabinets = db.get_cabinet_list(module_id=module_id)
            if cabinets == "failed":
                return fail("查询模块机柜失败", 500)
            for cab in cabinets:
                if cab.get("grid_x") is not None and (cab["grid_x"] >= cols or cab["grid_y"] >= rows):
                    return fail("第 %d 列 / 第 %d 行有已摆放机柜，请先移走" % (cab["grid_x"] + 1, cab["grid_y"] + 1))
        row_axis = data.get("row_axis")
        if row_axis in (None, ""):
            row_axis = editing.get("row_axis", 0) if editing else 0
        else:
            row_axis = to_int(row_axis)
        if row_axis not in (0, 1):
            return fail("排方向不合法")
        payload = {
            "module_id": module_id,
            "room_id": room_id,
            "module_code": code,
            "module_name": name,
            "physical_room": data.get("physical_room") or "",
            "grid_cols": cols,
            "grid_rows": rows,
            "row_axis": row_axis,
            "remark": data.get("remark") or ""
        }
        if module_id:
            res = db.update_module(payload)
            if res == "failed":
                return fail("保存模块失败", 500)
            return ok(db.get_module_by_id(module_id), "保存成功")
        new_id = db.add_module(payload)
        if new_id == "failed":
            return fail("保存模块失败", 500)
        return ok(db.get_module_by_id(new_id), "保存成功")
    except Exception as err:
        logger.error("save_module error: %s", err)
        return fail("保存模块失败", 500)


def delete_module(data):
    module_id = to_int((data or {}).get("module_id"))
    if not module_id:
        return fail("模块 id 不合法")
    try:
        db = IdcDB()
        mod = db.get_module_by_id(module_id)
        if mod == "failed":
            return fail("查询模块失败", 500)
        if not mod:
            return not_found("模块不存在")
        count = db.count_module_devices(module_id)
        if count == "failed":
            return fail("校验模块设备失败", 500)
        if count > 0:
            return fail("模块内还有 %d 台在架设备，请先下架" % count)
        res = db.delete_module(module_id)
        if res == "failed":
            return fail("删除模块失败", 500)
        return ok(True, "删除成功")
    except Exception as err:
        logger.error("delete_module error: %s", err)
        return fail("删除模块失败", 500)


def get_module_layout(data):
    module_id = to_int((data or {}).get("module_id"))
    if not module_id:
        return fail("模块 id 不合法")
    try:
        db = IdcDB()
        mod = db.get_module_by_id(module_id)
        if mod == "failed":
            return fail("查询模块失败", 500)
        if not mod:
            return not_found("模块不存在")
        cabinets = db.get_cabinet_list(module_id=module_id)
        if cabinets == "failed":
            return fail("查询机柜失败", 500)
        room = db.get_room_by_id(mod.get("room_id")) if mod.get("room_id") else None
        if room == "failed":
            room = None
        return ok({
            "module": mod,
            "room": room,
            "layout_version": mod.get("layout_version", 0),
            "grid_cols": mod.get("grid_cols", 20),
            "grid_rows": mod.get("grid_rows", 10),
            "cabinets": cabinets
        })
    except Exception as err:
        logger.error("get_module_layout error: %s", err)
        return fail("查询模块布局失败", 500)


def save_module_layout(data):
    data = dict(data or {})
    module_id = to_int(data.get("module_id"))
    layout_version = to_int(data.get("layout_version"))
    items = data.get("cabinets") or []
    if not module_id:
        return fail("模块 id 不合法")
    if layout_version is None:
        return fail("缺少布局版本 layout_version")
    if not isinstance(items, list):
        return fail("机柜布局数据格式错误")
    try:
        db = IdcDB()
        mod = db.get_module_by_id(module_id)
        if mod == "failed":
            return fail("查询模块失败", 500)
        if not mod:
            return not_found("模块不存在")
        cabinets = db.get_cabinet_list(module_id=module_id)
        if cabinets == "failed":
            return fail("查询机柜失败", 500)
        cab_map = {c["cabinet_id"]: c for c in cabinets}
        cols = mod.get("grid_cols", 20)
        rows = mod.get("grid_rows", 10)
        proposed = {}
        payload_ids = []
        normalized = []
        for item in items:
            cab_id = to_int(item.get("cabinet_id"))
            if not cab_id or cab_id not in cab_map:
                return fail("机柜不存在或不属于当前模块")
            payload_ids.append(cab_id)
            raw_x = item.get("grid_x")
            raw_y = item.get("grid_y")
            x = None if raw_x in (None, "") else to_int(raw_x)
            y = None if raw_y in (None, "") else to_int(raw_y)
            if x is None and y is None:
                normalized.append({
                    "cabinet_id": cab_id,
                    "grid_x": None,
                    "grid_y": None,
                    "orientation": cab_map[cab_id].get("orientation", 0)
                })
                continue
            if x is None or y is None:
                return fail("布局坐标必须同时填写或同时为空")
            if x < 0 or y < 0:
                return fail("布局坐标不合法")
            if x >= cols or y >= rows:
                return fail("位置超出模块网格（%d × %d）" % (cols, rows))
            key = "%d_%d" % (x, y)
            if key in proposed:
                return fail("位置（第 %d 列，第 %d 行）重复" % (x + 1, y + 1))
            proposed[key] = cab_id
            orientation = item.get("orientation")
            orientation = cab_map[cab_id].get("orientation", 0) if orientation in (None, "") else to_int(orientation)
            normalized.append({
                "cabinet_id": cab_id,
                "grid_x": x,
                "grid_y": y,
                "orientation": orientation
            })
        for cab in cabinets:
            if cab["cabinet_id"] in payload_ids:
                continue
            if cab.get("grid_x") is None or cab.get("grid_y") is None:
                continue
            key = "%d_%d" % (cab["grid_x"], cab["grid_y"])
            if key in proposed:
                return fail("位置（第 %d 列，第 %d 行）已被机柜 %s 占用" % (
                    cab["grid_x"] + 1, cab["grid_y"] + 1, cab["cabinet_no"]))
        result = db.save_layout(module_id, layout_version, normalized)
        if result == "not_found":
            return not_found("模块不存在")
        if result == "conflict":
            return conflict("模块布局已被他人修改，请刷新")
        if result == "failed":
            return fail("保存布局失败", 500)
        return ok({"layout_version": result}, "布局已保存")
    except Exception as err:
        logger.error("save_module_layout error: %s", err)
        return fail("保存布局失败", 500)


def get_module_overview(data):
    module_id = to_int((data or {}).get("module_id"))
    if not module_id:
        return fail("模块 id 不合法")
    try:
        db = IdcDB()
        mod = db.get_module_by_id(module_id)
        if mod == "failed":
            return fail("查询模块失败", 500)
        if not mod:
            return not_found("模块不存在")
        cabinets = db.get_cabinet_list(module_id=module_id)
        if cabinets == "failed":
            return fail("查询机柜失败", 500)
        devices = db.get_devices_by_module(module_id)
        if devices == "failed":
            return fail("查询设备失败", 500)
        dev_map = {}
        for dev in devices:
            if dev.get("cabinet_id"):
                dev_map.setdefault(dev["cabinet_id"], []).append(dev)
        for cab_devs in dev_map.values():
            cab_devs.sort(key=lambda d: d.get("start_u") or 0, reverse=True)
        placed = []
        for cab in cabinets:
            if cab.get("grid_x") is None or cab.get("grid_y") is None:
                continue
            item = dict(cab)
            item["devices"] = dev_map.get(cab["cabinet_id"], [])
            placed.append(item)
        vertical = int(mod.get("row_axis") or 0) == 1
        row_key = "grid_x" if vertical else "grid_y"
        sort_key = "grid_y" if vertical else "grid_x"
        row_map = {}
        for cab in placed:
            row_map.setdefault(cab[row_key], []).append(cab)
        rows = []
        for key in sorted(row_map.keys()):
            row_map[key].sort(key=lambda c: c.get(sort_key) or 0)
            rows.append({
                "row_no": key + 1,
                "grid_y": None if vertical else key,
                "grid_x": key if vertical else None,
                "cabinets": row_map[key]
            })
        room = db.get_room_by_id(mod.get("room_id")) if mod.get("room_id") else None
        if room == "failed":
            room = None
        return ok({
            "module": mod,
            "room": room,
            "row_axis": int(mod.get("row_axis") or 0),
            "rows": rows,
            "unplaced_count": len(cabinets) - len(placed)
        })
    except Exception as err:
        logger.error("get_module_overview error: %s", err)
        return fail("查询模块总览失败", 500)
