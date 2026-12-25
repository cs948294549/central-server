"""机房管理 function 层公共返回与计算工具"""


def ok(data=None, message="成功"):
    return {"status": "success", "data": data, "message": message}


def fail(message, code=400):
    return {"status": "failed", "code": code, "message": message}


def not_found(message="资源不存在"):
    return {"status": "not_found", "code": 404, "message": message}


def conflict(message):
    return {"status": "conflict", "code": 409, "message": message}


def to_int(value):
    try:
        if value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def clean_str(value):
    return str(value or "").strip()


def occupied_intervals(devices, exclude_device_id=None):
    result = []
    for dev in devices or []:
        if exclude_device_id and dev.get("device_id") == exclude_device_id:
            continue
        if dev.get("start_u") is None or dev.get("end_u") is None:
            continue
        result.append({
            "device_id": dev.get("device_id"),
            "device_name": dev.get("device_name") or "",
            "start_u": int(dev["start_u"]),
            "end_u": int(dev["end_u"])
        })
    return result


def calc_free_ranges(devices, u_height, exclude_device_id=None):
    occupied = sorted(occupied_intervals(devices, exclude_device_id), key=lambda x: x["start_u"])
    ranges = []
    cursor = 1
    for it in occupied:
        if it["start_u"] > cursor:
            ranges.append({"start_u": cursor, "end_u": it["start_u"] - 1})
        cursor = max(cursor, it["end_u"] + 1)
    if cursor <= u_height:
        ranges.append({"start_u": cursor, "end_u": u_height})
    return ranges


def calc_valid_starts(devices, u_height, u_size, exclude_device_id=None):
    occupied = occupied_intervals(devices, exclude_device_id)
    starts = []
    for start in range(1, u_height - u_size + 2):
        end = start + u_size - 1
        if not any(it["start_u"] <= end and it["end_u"] >= start for it in occupied):
            starts.append(start)
    return starts
