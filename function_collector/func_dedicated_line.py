from tables.DedicatedLineDB import DedicatedLineDB
from utils.utils import decorator_checkparams
import ipaddress
import logging

logger = logging.getLogger(__name__)

LINE_TYPE_PHYSICAL = 1
LINE_TYPE_CLOUD = 2
LINE_TYPE_BANDWIDTH = 3
VALID_LINE_TYPES = (LINE_TYPE_PHYSICAL, LINE_TYPE_CLOUD, LINE_TYPE_BANDWIDTH)

# 只有物理专线维护 Z 端与路由信息，其余类型强制清空，避免留下无意义的空数据歧义
Z_END_FIELDS = ["z_end", "z_odf", "z_patch_cable", "z_images"]
ROUTE_FIELDS = ["line_path", "distance", "route_map"]


def _fail(message):
    return {"status": "failed", "data": None, "message": message}


def _normalize_line(data):
    """类型条件字段归一：运营商专线清空 Z 端和路由信息"""
    try:
        line_type = int(data.get("line_type"))
    except (TypeError, ValueError):
        return "专线类型不合法"
    data["line_type"] = line_type
    if line_type not in VALID_LINE_TYPES:
        return "专线类型不合法"

    if line_type != LINE_TYPE_PHYSICAL:
        for key in Z_END_FIELDS + ROUTE_FIELDS:
            data[key] = [] if key.endswith("_images") else ""

    for key in ("a_images", "z_images"):
        if not isinstance(data.get(key), (list, tuple)):
            data[key] = []
    for key in ("bandwidth_mbps", "cost"):
        if data.get(key) in ("", None):
            data[key] = None
    return ""


def _normalize_links(data):
    """校验并归一互联组，返回错误信息，空串表示通过"""
    links = data.get("links")
    if links in (None, ""):
        data["links"] = []
        return ""
    if not isinstance(links, list):
        return "互联组数据格式错误"

    names = set()
    normalized = []
    for idx, link in enumerate(links, start=1):
        if not isinstance(link, dict):
            return "第 {} 个互联组数据格式错误".format(idx)
        link_name = str(link.get("link_name") or "").strip()
        if not link_name:
            return "第 {} 个互联组缺少名称".format(idx)
        if link_name in names:
            return "互联组名称重复：{}".format(link_name)
        names.add(link_name)

        a_ip = str(link.get("a_device_ip") or "").strip()
        a_port = str(link.get("a_port_name") or "").strip()
        if not a_ip or not a_port:
            return "互联组 {} 的 A 端设备 IP 和端口名必填".format(link_name)

        has_z_end = 1 if link.get("has_z_end") in (1, "1", True, "true") else 0
        z_ip = str(link.get("z_device_ip") or "").strip()
        z_port = str(link.get("z_port_name") or "").strip()
        if has_z_end and (not z_ip or not z_port):
            return "互联组 {} 选择了含 Z 端，Z 端设备 IP 和端口名必填".format(link_name)
        if not has_z_end:
            for key in ("z_device_ip", "z_device_name", "z_port_name", "z_port_desc"):
                link[key] = ""
            link["z_port_id"] = None

        for key in ("a_device_ip", "z_device_ip"):
            ip = link.get(key)
            if ip:
                try:
                    ipaddress.ip_address(str(ip))
                except ValueError:
                    return "互联组 {} 的 {} 不是合法 IP".format(link_name, key)

        for key in ("a_port_id", "z_port_id"):
            value = link.get(key)
            if value in (None, ""):
                link[key] = None
            else:
                try:
                    link[key] = int(value)
                except (TypeError, ValueError):
                    return "互联组 {} 的 {} 必须为整数".format(link_name, key)

        item = {"link_name": link_name, "has_z_end": has_z_end,
                "remark": link.get("remark") or ""}
        for key in ("a_device_ip", "a_device_name", "a_port_name", "a_port_desc",
                    "z_device_ip", "z_device_name", "z_port_name", "z_port_desc"):
            item[key] = link.get(key) or ""
        item["a_port_id"] = link["a_port_id"]
        item["z_port_id"] = link["z_port_id"]
        if link.get("id"):
            try:
                item["id"] = int(link["id"])
            except (TypeError, ValueError):
                pass
        normalized.append(item)

    data["links"] = normalized
    return ""


@decorator_checkparams(key_array=["line_name", "line_type"])
def add_dedicated_line(data):
    """新增专线"""
    data = dict(data)
    err = _normalize_line(data)
    if not err:
        err = _normalize_links(data)
    if err:
        return _fail(err)
    db = DedicatedLineDB()
    line_id = db.add_line(data)
    if line_id == "failed":
        return {"status": "failed", "data": None, "message": "新增失败"}
    return {"status": "success", "data": {"id": line_id}, "message": "新增成功"}


@decorator_checkparams(key_array=["id", "line_name", "line_type"])
def update_dedicated_line(data):
    """更新专线"""
    data = dict(data)
    try:
        data["id"] = int(data["id"])
    except (TypeError, ValueError):
        return _fail("专线 id 不合法")
    err = _normalize_line(data)
    if not err:
        err = _normalize_links(data)
    if err:
        return _fail(err)
    db = DedicatedLineDB()
    result = db.update_line(data)
    if result == "not_found":
        return {"status": "not_found", "data": None, "message": "专线不存在"}
    if result != "success":
        return {"status": "failed", "data": None, "message": "更新失败"}
    return {"status": "success", "data": None, "message": "更新成功"}


@decorator_checkparams(key_array=["id"])
def delete_dedicated_line(data):
    """删除专线"""
    try:
        line_id = int(data["id"])
    except (TypeError, ValueError):
        return _fail("专线 id 不合法")
    db = DedicatedLineDB()
    result = db.delete_line(line_id)
    if result == "not_found":
        return {"status": "not_found", "data": None, "message": "专线不存在"}
    if result != "success":
        return {"status": "failed", "data": None, "message": "删除失败"}
    return {"status": "success", "data": None, "message": "删除成功"}


@decorator_checkparams(key_array=[])
def get_dedicated_line_list(data):
    """查询专线列表（不分页，不含图片内容）"""
    db = DedicatedLineDB()
    result = db.get_line_list(data or {})
    if result == "failed":
        return {"status": "failed", "data": None, "message": "查询失败"}
    return {"status": "success", "data": result, "message": "查询成功"}


@decorator_checkparams(key_array=["id"])
def get_dedicated_line_detail(data):
    """查询专线详情（含图片与互联组）"""
    try:
        line_id = int(data["id"])
    except (TypeError, ValueError):
        return _fail("专线 id 不合法")
    db = DedicatedLineDB()
    result = db.get_line_detail(line_id)
    if result == "failed":
        return {"status": "failed", "data": None, "message": "查询失败"}
    if result is None:
        return {"status": "not_found", "data": None, "message": "专线不存在"}
    return {"status": "success", "data": result, "message": "查询成功"}


def _port_state(port):
    if not port:
        return None
    return {
        "ip": port.get("ip"),
        "port_id": port.get("port_id"),
        "if_name": port.get("if_name"),
        "speed": port.get("speed"),
        "admin_statu": port.get("admin_statu"),
        "oper_statu": port.get("oper_statu"),
        # ports.oper_statu == "1" 表示 up
        "is_up": str(port.get("oper_statu")) == "1",
        "alias": port.get("alias"),
        "timestamp": port.get("timestamp"),
    }


def get_link_port_state(data):
    """
    查询互联组两端的实时端口状态。
    请求体：{"links": [{"id", "a_device_ip", "a_port_name", "a_port_id",
                        "has_z_end", "z_device_ip", "z_port_name", "z_port_id"}, ...]}
    状态取自采集的 ports 表，不落专线表。
    """
    links = data.get("links")
    if not isinstance(links, list) or not links:
        return _fail("缺少参数 links")

    items = []
    for link in links:
        if not isinstance(link, dict):
            continue
        for end in ("a", "z"):
            ip = link.get(end + "_device_ip")
            if not ip:
                continue
            items.append({
                "ip": ip,
                "port_id": link.get(end + "_port_id"),
                "if_name": link.get(end + "_port_name"),
            })

    db = DedicatedLineDB()
    ports = db.get_ports(items)
    if ports == "failed":
        return {"status": "failed", "data": None, "message": "端口状态查询失败"}

    # 优先按 (ip, port_id) 匹配，采集数据里 ifIndex 更稳定
    by_id = {(p["ip"], str(p["port_id"])): p for p in ports}
    by_name = {(p["ip"], p["if_name"]): p for p in ports}

    def find(ip, port_id, if_name):
        if not ip:
            return None
        if port_id not in (None, ""):
            hit = by_id.get((ip, str(port_id)))
            if hit:
                return hit
        return by_name.get((ip, if_name or ""))

    results = []
    for link in links:
        if not isinstance(link, dict):
            continue
        a_port = find(link.get("a_device_ip"), link.get("a_port_id"), link.get("a_port_name"))
        has_z_end = 1 if link.get("has_z_end") in (1, "1", True, "true") else 0
        z_port = find(link.get("z_device_ip"), link.get("z_port_id"), link.get("z_port_name")) if has_z_end else None
        results.append({
            "id": link.get("id"),
            "a": _port_state(a_port),
            "z": _port_state(z_port),
            "has_z_end": has_z_end,
        })
    return {"status": "success", "data": results, "message": "查询成功"}
