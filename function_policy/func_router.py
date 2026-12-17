"""
L3 路由信息采集：BGP / OSPF / route-policy

产出与 docs/l3_topology_design.md 一致的三张表（暂存 JSON，字段定稿后入库）：
    l3_router   设备与路由进程，每台设备一行（device_ip / sysname / vendor / routers）。
                routers 为 JSON 数组，每个 BGP/OSPF 进程一项，字段按协议特性放置：
                bgp 用 asn，ospf 用 process_id + area，两者共有 router_id /
                networks / redistribute
    l3_router_peer  控制平面邻接，每行一条（BGP 邻居 / OSPF 启用接口）。
                BGP 有 peer_addr；OSPF 配置里没有对端地址，用接口网段 net_addr
                作为跨设备配对的键
    l3_policy   route-map 条目（policy_name / seq / action / unresolved / attrs）

当前只做「解析」阶段的本端事实：BGP 的 local_ip / local_if 按 update-source
或网段反查本机接口，查不到时按设计留空、session_id 的接口段用 unknown；
remote_ip、OSPF 对端配对、对端 group_key 等组装字段不在这里产出。

route-map 只记规则与引用的 prefix-list / ACL 名，不展开前缀（展开由
parse_prefix_lists / parse_access_lists 负责）。未配置的 attrs 键不写入，
缺键即未知，不写 null / 0 占位。

数据先按「一设备一文件」暂存到 data/l3_router/<ip>.json，前端验证展示效果
后再定最终数据库字段，通过 get_router_data() 读取。
"""
import ipaddress
import json
import logging
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

_project_root = Path(__file__).resolve().parent.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

from tables.CollectDB import CollectDB
from function_collector.func_config import get_latest_config_by_ip
from lib_config import get_parser

logger = logging.getLogger(__name__)

# 暂定 schema 版本：前端定稿字段后递增
SCHEMA = "l3_router_v1"

# 解析的 section 与对应的表
PARSER_SECTIONS = ["bgp", "ospf", "route_policy"]
TABLES = [
    "l3_router",
    "l3_router_peer",
    "l3_policy",
]

DATA_DIR = _project_root / "data" / "l3_router"

TASK_CONFIG = {
    "enabled": True,
    "max_workers": 10,
    "timeout": 120,
}


def _file_path(ip):
    return DATA_DIR / ("{}.json".format(ip.replace(":", "_")))


def _write_file(path, payload):
    """临时文件 + os.replace，避免并发读时读到半个 JSON"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _derive_domain(sysname):
    """从 sysname 提取路由域键（cbs1_dc09_m01 → dc09）"""
    m = re.search(r'(?:^|_)(dc\d+)(?:_|$)', sysname or "", re.IGNORECASE)
    if m:
        return m.group(1).lower()
    return "unknown"


def _pick_bgp_process(bgp):
    """取默认实例（无 vrf）的 ASN / router-id，l3_router_peer 判断 ibgp/ebgp、比对 ospf_rid 用"""
    for proc in bgp or []:
        if not proc.get("vrf"):
            return proc
    return (bgp or [None])[0]


def _build_l3_router(device_ctx, bgp, ospf, sysname, vendor):
    """设备与路由进程，每台设备一行；BGP/OSPF 进程按协议特性放进 routers"""
    routers = []

    for proc in bgp or []:
        item = {"type": "bgp"}
        if proc.get("vrf"):
            item["vrf"] = proc["vrf"]
        if proc.get("local_asn") is not None:
            item["asn"] = proc["local_asn"]
        if proc.get("router_id"):
            item["router_id"] = proc["router_id"]
        item["networks"] = list(proc.get("networks") or [])
        item["redistribute"] = [dict(x) for x in (proc.get("redistribute") or [])]
        routers.append(item)

    for proc in ospf or []:
        item = {"type": "ospf"}
        if proc.get("vrf"):
            item["vrf"] = proc["vrf"]
        if proc.get("process_id") is not None:
            item["process_id"] = str(proc["process_id"])
        if proc.get("router_id"):
            item["router_id"] = proc["router_id"]

        # parser 把 area 挂在 network 语句和接口上，进程层汇总去重
        areas = []
        for net in proc.get("networks") or []:
            if net.get("area") is not None and net["area"] not in areas:
                areas.append(net["area"])
        for iface in proc.get("interfaces") or []:
            if iface.get("area") is not None and iface["area"] not in areas:
                areas.append(iface["area"])
        if areas:
            item["area"] = sorted(areas, key=str)

        item["networks"] = [dict(n) for n in (proc.get("networks") or [])]
        item["redistribute"] = [dict(x) for x in (proc.get("redistribute") or [])]
        if proc.get("passive_interfaces"):
            item["passive_interfaces"] = list(proc["passive_interfaces"])
        routers.append(item)

    return {
        "device_ip": device_ctx["ip"],
        "sysname": sysname,
        "vendor": vendor,
        "routers": routers,
    }


def _collect_interfaces(config_tree):
    """扫 config_tree 里所有接口的 IPv4 地址，供 BGP 邻居反查 local_ip / local_if"""
    interfaces = []
    if not config_tree:
        return interfaces

    for node in config_tree:
        header = re.match(r'^interface\s+(?P<name>\S+)', node['content'].strip(), re.IGNORECASE)
        if not header:
            continue
        if_name = header.group('name')
        for child in node['child']:
            line = child['content'].strip()
            m = re.match(
                r'^ip\s+address\s+(?P<ip>\d+\.\d+\.\d+\.\d+)'
                r'(?:\s+(?P<mask>\d+\.\d+\.\d+\.\d+)|/(?P<len>\d+))\s*'
                r'(?P<rest>.*)$',
                line, re.IGNORECASE
            )
            if not m:
                continue
            rest = (m.group('rest') or "").lower()
            if 'secondary' in rest or 'ipv6' in line.lower():
                continue
            try:
                addr = ipaddress.ip_address(m.group('ip'))
                if m.group('len'):
                    network = ipaddress.ip_network(
                        "{}/{}".format(addr, m.group('len')), strict=False
                    )
                else:
                    network = ipaddress.ip_network(
                        "{}/{}".format(addr, m.group('mask')), strict=False
                    )
            except ValueError:
                continue
            interfaces.append({
                "if_name": if_name,
                "local_ip": str(addr),
                "network": network,
            })
    return interfaces


def _resolve_local(peer_addr, update_source, interfaces):
    """返回 (local_ip, local_if)：优先 update-source，其次按 neighbor 地址所在网段反查"""
    if update_source:
        for iface in interfaces:
            if iface["if_name"].lower() == update_source.lower():
                return iface["local_ip"], iface["if_name"]
        # update-source 指向的接口没有地址，保留接口名，地址留空
        return None, update_source

    try:
        peer = ipaddress.ip_address(peer_addr)
    except ValueError:
        return None, None
    for iface in interfaces:
        if peer in iface["network"]:
            return iface["local_ip"], iface["if_name"]
    return None, None


def _ospf_net_addr(iface):
    """OSPF 没有对端地址，用接口所在网段做配对键；subnet 缺失时按 local_ip/prefix 推"""
    subnet = iface.get("subnet")
    if subnet:
        try:
            return str(ipaddress.ip_network(subnet, strict=False))
        except ValueError:
            return subnet
    local_ip = iface.get("local_ip")
    prefix = iface.get("local_prefix")
    if local_ip and prefix is not None:
        try:
            return str(ipaddress.ip_interface("{}/{}".format(local_ip, prefix)).network)
        except ValueError:
            return None
    return None


def _build_l3_router_peer(device_ctx, bgp, ospf, domain, sysname, interfaces):
    """控制平面邻接：BGP 邻居 + OSPF 启用接口，均为本端事实"""
    ip = device_ctx["ip"]
    rows = []

    # BGP router-id 在 l3_router 的 bgp 进程里；OSPF router-id 与之不同时进 attrs.ospf_rid
    bgp_proc = _pick_bgp_process(bgp)
    bgp_rid = bgp_proc.get("router_id") if bgp_proc else None

    for proc in bgp or []:
        local_asn = proc.get("local_asn")
        for nei in proc.get("neighbors", []) or []:
            peer_addr = nei.get("peer_addr")
            if not peer_addr:
                continue

            local_ip, local_if = _resolve_local(
                peer_addr, nei.get("update_source"), interfaces
            )

            row = {
                "session_id": "{}:{}:{}:{}".format(domain, ip, local_if or "unknown", peer_addr),
                "ip": ip,
                "sysname": sysname,
            }
            if local_ip:
                row["local_ip"] = local_ip
            if local_if:
                row["local_if"] = local_if
            row["peer_addr"] = peer_addr

            remote_asn = nei.get("remote_asn")
            if remote_asn is not None:
                row["proto"] = "ibgp" if remote_asn == local_asn else "ebgp"
            row["admin_down"] = 1 if nei.get("admin_down") else 0

            attrs = {}
            if local_asn is not None:
                attrs["local_asn"] = local_asn
            if remote_asn is not None:
                attrs["remote_asn"] = remote_asn
            if proc.get("vrf"):
                attrs["vrf"] = proc["vrf"]
            for key in ("bfd", "next_hop_self"):
                if nei.get(key):
                    attrs[key] = True
            for key in ("policy_in", "policy_out", "update_source",
                        "timers", "local_as", "ebgp_multihop"):
                if nei.get(key) is not None:
                    attrs[key] = nei[key]
            if nei.get("description"):
                attrs["neighbor_desc"] = nei["description"]
            if attrs:
                row["attrs"] = attrs

            if device_ctx.get("src_log_id"):
                row["src_log_id"] = device_ctx["src_log_id"]
            rows.append(row)

    for proc in ospf or []:
        ospf_rid = proc.get("router_id")
        for iface in proc.get("interfaces", []) or []:
            local_if = iface.get("local_if")
            local_ip = iface.get("local_ip")

            row = {
                "session_id": "{}:{}:{}:ospf".format(domain, ip, local_if or "unknown"),
                "ip": ip,
                "sysname": sysname,
            }
            if local_ip:
                row["local_ip"] = local_ip
            if local_if:
                row["local_if"] = local_if
            row["proto"] = "ospf"
            row["admin_down"] = 0
            # 组装阶段按 (net_addr, area) 找对端，OSPF 行没有 peer_addr
            net_addr = _ospf_net_addr(iface)
            if net_addr:
                row["net_addr"] = net_addr

            attrs = {}
            if iface.get("area") is not None:
                attrs["area"] = iface["area"]
            # 0 是合法 cost，采到就写
            if iface.get("cost") is not None:
                attrs["cost"] = iface["cost"]
            if iface.get("bfd"):
                attrs["bfd"] = True
            if ospf_rid and ospf_rid != bgp_rid:
                attrs["ospf_rid"] = ospf_rid
            if attrs:
                row["attrs"] = attrs

            if device_ctx.get("src_log_id"):
                row["src_log_id"] = device_ctx["src_log_id"]
            rows.append(row)

    return rows


def _build_l3_policy(device_ctx, route_policy, sysname):
    """route-map 条目；不展开 prefix-list，只记引用的名字"""
    rows = []
    for entry in route_policy or []:
        row = dict(entry)
        row["ip"] = device_ctx["ip"]
        row["sysname"] = sysname
        if device_ctx.get("src_log_id"):
            row["src_log_id"] = device_ctx["src_log_id"]
        rows.append(row)
    return rows


def _build_rows(device_ctx, sysname, vendor, bgp, ospf, route_policy, config_tree):
    """把解析结果摊平成 l3_router / l3_router_peer / l3_policy 三张表"""
    domain = _derive_domain(sysname)
    interfaces = _collect_interfaces(config_tree)

    return {
        "l3_router": [_build_l3_router(device_ctx, bgp, ospf, sysname, vendor)],
        "l3_router_peer": _build_l3_router_peer(
            device_ctx, bgp, ospf, domain, sysname, interfaces
        ),
        "l3_policy": _build_l3_policy(device_ctx, route_policy, sysname),
    }


def collect_and_update_router(ip):
    """
    采集单台设备的 BGP / OSPF / route-policy，写入 data/l3_router/<ip>.json

    Returns:
        {"success": bool, "message": str, "data": {"device": {...}, "counts": {...}}}
    """
    try:
        all_devices = CollectDB().getDeviceList({"host": ip})
    except Exception as err:
        logger.error("[%s] 查询设备信息失败: %s", ip, err)
        return {"success": False, "message": "查询设备信息失败: {}".format(err)}

    if not all_devices:
        # 设备已不在台账里，清掉历史 JSON 避免前端读到过期数据
        path = _file_path(ip)
        if path.exists():
            path.unlink()
        return {"success": False, "message": "设备 {} 不在设备台账中".format(ip)}

    device_info = all_devices[0]
    vendor = device_info.get("vendor") or ""
    sysname = device_info.get("sysname") or ""

    try:
        config_data = get_latest_config_by_ip(ip)
    except Exception as err:
        logger.error("[%s] 获取配置失败: %s", ip, err)
        return {"success": False, "message": "获取配置失败: {}".format(err)}

    cfg = (config_data or {}).get("detail")
    if not cfg:
        return {"success": False, "message": "设备 {} 无最新配置备份".format(ip)}

    try:
        parser = get_parser(vendor, cfg)
    except Exception as err:
        logger.error("[%s] 解析器初始化失败(vendor=%s): %s", ip, vendor, err)
        return {"success": False, "message": "解析器初始化失败: {}".format(err)}

    missing = [s for s in PARSER_SECTIONS if s not in parser.available_sections]
    if missing:
        return {
            "success": False,
            "message": "设备 {} 的厂商 {} 暂不支持解析: {}".format(
                ip, vendor or "未知", ", ".join(missing)
            ),
        }

    try:
        result = parser.parse(sections=PARSER_SECTIONS)
    except Exception as err:
        logger.error("[%s] 配置解析失败: %s", ip, err)
        return {"success": False, "message": "配置解析失败: {}".format(err)}

    if not parser.config_tree:
        # 解析失败时保留历史文件，避免前端数据被清空
        return {"success": False, "message": "设备 {} 配置解析失败，保留历史记录".format(ip)}

    device_ctx = {
        "ip": ip,
        "src_log_id": (config_data or {}).get("log_id"),
    }

    tables = _build_rows(
        device_ctx,
        sysname,
        vendor,
        getattr(result, "bgp", None),
        getattr(result, "ospf", None),
        getattr(result, "route_policy", None),
        parser.config_tree,
    )

    device_meta = {
        "ip": ip,
        "sysname": sysname,
        "vendor": vendor,
        "sys_type": device_info.get("sys_type") or "",
        "config_time": (config_data or {}).get("created_at"),
        "collect_time": int(time.time()),
    }

    payload = {
        "schema": SCHEMA,
        "device": device_meta,
        "counts": {name: len(rows) for name, rows in tables.items()},
    }
    payload.update(tables)

    path = _file_path(ip)
    try:
        _write_file(path, payload)
    except Exception as err:
        logger.error("[%s] 写入 JSON 失败: %s", ip, err)
        return {"success": False, "message": "写入 JSON 失败: {}".format(err)}

    logger.info("[%s] 采集完成: %s", ip, payload["counts"])
    return {
        "success": True,
        "message": "采集完成",
        "data": {"device": device_meta, "counts": payload["counts"]},
    }


def get_router_data(ip=None):
    """
    读取暂存数据，供 API / 前端调用

    Args:
        ip: 设备 IP；为空时汇总 data/l3_router 下所有设备文件

    Returns:
        单设备: 该设备的 JSON 内容（schema / device / counts / 三张表），不存在返回 None
        全量:   {"schema", "devices": [...], 三张表拼接后的行列表}
    """
    if ip:
        path = _file_path(ip)
        if not path.exists():
            return None
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    merged = {"schema": SCHEMA, "devices": []}
    for table in TABLES:
        merged[table] = []

    if not DATA_DIR.exists():
        return merged

    for path in sorted(DATA_DIR.glob("*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as err:
            logger.error("读取 %s 失败: %s", path, err)
            continue
        if data.get("device"):
            merged["devices"].append(data["device"])
        for table in TABLES:
            merged[table].extend(data.get(table) or [])
    return merged


def get_device_list(filter_ips=None):
    """全量设备列表（非屏蔽），可按 IP 过滤；缺失的 IP 打告警"""
    try:
        devices = CollectDB().get_device_list()
    except Exception as err:
        logger.error("获取设备列表失败: %s", err)
        return []

    if not filter_ips:
        return devices

    by_ip = {d.get("ip"): d for d in devices}
    selected = []
    for ip in filter_ips:
        if ip in by_ip:
            selected.append(by_ip[ip])
        else:
            logger.warning("设备 %s 不在设备列表中，跳过", ip)
    return selected


def collect_device_router(device):
    """线程池任务包装：统一返回 {ip, sysname, status, message, data}"""
    ip = device.get("ip")
    result = collect_and_update_router(ip)
    return {
        "ip": ip,
        "sysname": device.get("sysname") or "",
        "status": "success" if result["success"] else "failed",
        "message": result["message"],
        "data": result.get("data"),
    }


def run(filter_ips=None):
    """并发采集 BGP / OSPF / route-policy，结果暂存到 data/l3_router/"""
    if not TASK_CONFIG["enabled"]:
        logger.warning("l3 router 采集任务已禁用")
        return {"total": 0, "success": 0, "failed": 0, "details": []}

    devices = get_device_list(filter_ips)
    if not devices:
        logger.warning("没有可采集的设备")
        return {"total": 0, "success": 0, "failed": 0, "details": []}

    logger.info("开始采集 L3 路由信息，共 %d 台设备", len(devices))
    start = time.time()
    details = []

    with ThreadPoolExecutor(max_workers=TASK_CONFIG["max_workers"]) as executor:
        futures = {executor.submit(collect_device_router, d): d for d in devices}
        for future in as_completed(futures):
            device = futures[future]
            try:
                item = future.result(timeout=TASK_CONFIG["timeout"])
            except Exception as err:
                item = {
                    "ip": device.get("ip"),
                    "sysname": device.get("sysname") or "",
                    "status": "failed",
                    "message": "采集超时或异常: {}".format(err),
                    "data": None,
                }
            details.append(item)
            if item["status"] == "success":
                logger.info("[%s] %s %s", item["ip"], item["status"], item["data"]["counts"])
            else:
                logger.error("[%s] %s %s", item["ip"], item["status"], item["message"])

    success = sum(1 for d in details if d["status"] == "success")
    failed = len(details) - success
    logger.info(
        "L3 路由采集结束：总计 %d，成功 %d，失败 %d，耗时 %.1fs，输出目录 %s",
        len(details), success, failed, time.time() - start, DATA_DIR,
    )
    return {
        "total": len(details),
        "success": success,
        "failed": failed,
        "details": details,
    }


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    run()
    # run(filter_ips=["172.21.32.3"])
