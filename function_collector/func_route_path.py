import re
import time
import queue
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict

from lib_ssh.sshClient import run_ssh_command
from tables.CollectDB import CollectDB
from tables.RoutePathDB import RoutePathDB
from utils.ipaddr import ip2decimalism

logger = logging.getLogger(__name__)

# BFS 最大跳数，防止环路拓扑下无限扩展
MAX_HOP = 32
# cisco-xr 递归展开下一跳的最大深度
XR_RECURSION_DEPTH = 8
# 同层设备并发查询线程数
DEVICE_WORKERS = 8

# 各厂商接口配置 / 路由查询命令模板
IF_CMD_TEMPLATE = {
    "h3c": "dis cu int {if_name}",
    "huawei": "dis cu int {if_name}",
    "cisco_xr": "show run int {if_name}",
    "cisco_nx": "show run int {if_name}",
    "cisco_ios": "show run int {if_name}",
    "arista": "show run int {if_name}",
}

ROUTE_GLOBAL_CMD_TEMPLATE = {
    "h3c": "dis fib {dst}",
    "huawei": "dis ip routing-table {dst}",
    "cisco_xr": "show ip route {dst}",
    "cisco_nx": "show ip route {dst}",
    "cisco_ios": "show ip route {dst}",
    "arista": "show ip route {dst}",
}

ROUTE_VRF_CMD_TEMPLATE = {
    "h3c": "dis fib vpn-instance {vrf} {dst}",
    "huawei": "dis ip routing-table vpn-instance {vrf} {dst}",
    "cisco_xr": "show ip route vrf {vrf} {dst}",
    "cisco_nx": "show ip route vrf {vrf} {dst}",
    "cisco_ios": "show ip route vrf {vrf} {dst}",
    "arista": "show ip route vrf {vrf} {dst}",
}

# 从接口配置中提取 vpn-instance / vrf 的正则
IF_VRF_REGEX = {
    "h3c": re.compile(r"ip\s+binding\s+vpn-instance\s+(\S+)"),
    "huawei": re.compile(r"ip\s+binding\s+vpn-instance\s+(\S+)"),
    "cisco_xr": re.compile(r"^\s*vrf\s+(\S+)", re.MULTILINE),
    "cisco_nx": re.compile(r"^\s*vrf\s+member\s+(\S+)", re.MULTILINE),
    "cisco_ios": re.compile(r"^\s*vrf\s+forwarding\s+(\S+)", re.MULTILINE),
    "arista": re.compile(r"^\s*vrf\s+(?:forwarding\s+)?(\S+)", re.MULTILINE),
}

REG_H3C_FIB = re.compile(r"^([\d./]+)\s+([\d.]+)\s+\S+\s+(\S+)\s+(\S+)?\s*$")
REG_IP = re.compile(r"(?:\d+\.){3}\d+")
REG_CISCO_XR_VIA = re.compile(r"((?:\d+\.){3}\d+),\s+from\s+(?:(?:\d+\.){3}\d+)")
REG_CISCO_VIA = re.compile(r"via\s+((?:\d+\.){3}\d+)(?:,\s*([A-Za-z][\w./:-]+))?")


def _is_ipv4(ip):
    """校验字符串是否为合法 IPv4 地址"""
    if not isinstance(ip, str):
        return False
    parts = ip.strip().split(".")
    if len(parts) != 4:
        return False
    for p in parts:
        if not p.isdigit() or len(p) > 3:
            return False
        if int(p) > 255:
            return False
    return True


def _run_cmds(ip, vendor, cmds):
    """
    在设备上批量执行命令（单次 SSH 会话）
    :return: 与 cmds 等长的输出列表，失败项为 None
    """
    if len(cmds) == 0:
        return []
    respond = run_ssh_command(host=ip, commands=cmds, vendor=vendor)
    if respond.get("status") != "success":
        logger.warning("设备{}执行命令{}失败: {}".format(ip, cmds, respond.get("msg", "")))
        return [None] * len(cmds)
    values = list(respond.get("data", {}).values())
    outputs = []
    for idx in range(len(cmds)):
        value = values[idx] if idx < len(values) else None
        if value is None or (isinstance(value, str) and value.startswith("failed")):
            outputs.append(None)
        else:
            outputs.append(value)
    return outputs


def _get_src_gates(src):
    """查询源 IP 所在网段的网关接口（对应参考实现 getRGate，gate 参数按 startip/endip 网段匹配）"""
    db = CollectDB()
    gate_list = db.getfulltextDeviceGates({
        "gate": src,
        "port_status": "1",
        "unlimit": "1",
    })
    if gate_list == "failed":
        logger.error("查询源IP{}网关信息失败".format(src))
        return []
    return gate_list


def _get_devices_info(ips, device_cache):
    """批量查询设备信息（一次 SQL），结果写入 device_cache"""
    missing = [ip for ip in dict.fromkeys(ips) if ip not in device_cache]
    if len(missing) == 0:
        return
    for ip in missing:
        device_cache[ip] = None
    valid_ips = [ip for ip in missing if _is_ipv4(ip)]
    if len(valid_ips) == 0:
        return
    db = CollectDB()
    dev_list = db.getDeviceList({"ip": "^({})$".format("|".join(valid_ips))})
    if dev_list == "failed" or not dev_list:
        return
    for dev in dev_list:
        device_cache[dev["ip"]] = dev


def _get_gates_by_nexthops(next_hops, gate_cache, gate_lock):
    """批量查询下一跳归属设备（一次 SQL），结果写入 gate_cache"""
    with gate_lock:
        missing = [nh for nh in dict.fromkeys(next_hops) if nh not in gate_cache and _is_ipv4(nh)]
        if len(missing) == 0:
            return
        for nh in missing:
            gate_cache[nh] = []
        db = CollectDB()
        gate_list = db.getfulltextDeviceGates({
            "gatereg": "^({})$".format("|".join(missing)),
            "port_status": "1",
            "unlimit": "1",
        })
        if gate_list == "failed" or not gate_list:
            return
        for row in gate_list:
            gateway = row.get("gateway")
            if gateway in gate_cache:
                gate_cache[gateway].append(row)


def _get_egress_by_gate(ip, next_hops, egress_cache):
    """
    用本设备 gates 记录的网段（startip <= 下一跳 <= endip）匹配下一跳，得到出接口
    :param egress_cache: {(ip, next_hop): if_name} 缓存
    :return: {next_hop: if_name}
    """
    result = {}
    for nh in next_hops:
        cache_key = (ip, nh)
        if cache_key in egress_cache:
            if egress_cache[cache_key]:
                result[nh] = egress_cache[cache_key]
            continue
        # 注意：getfulltextDeviceGates 每次执行后都会关闭连接，不能复用 CollectDB 实例
        rows = CollectDB().getfulltextDeviceGates({
            "ip": "^{}$".format(ip),
            "gate": nh,
            "unlimit": "1",
        })
        if rows == "failed":
            rows = []
        if_name = ""
        for row in rows:
            if row.get("if_name"):
                if_name = row["if_name"]
                break
        egress_cache[cache_key] = if_name
        if if_name:
            result[nh] = if_name
    return result


def _parse_interface_vrf(vendor, interface_info):
    """从接口配置中解析绑定的 vrf / vpn-instance，未绑定返回空字符串"""
    reg = IF_VRF_REGEX.get(vendor)
    if not reg:
        return ""
    result = reg.findall(interface_info)
    return result[0] if len(result) > 0 else ""


def _route_cmd(vendor, vrf, dst):
    if vrf:
        return ROUTE_VRF_CMD_TEMPLATE[vendor].format(vrf=vrf, dst=dst)
    return ROUTE_GLOBAL_CMD_TEMPLATE[vendor].format(dst=dst)


def _parse_next_hops(vendor, route_info, vrf):
    """解析路由回显得到下一跳列表及出接口映射 {next_hop: egress_if}"""
    next_hops = []
    egress_map = {}
    if vendor == "h3c":
        vpn_next_hops = []
        for line in route_info.split("\n"):
            reg_ret = REG_H3C_FIB.findall(line)
            if len(reg_ret) == 0:
                continue
            next_hop = reg_ret[0][1]
            if not vrf:
                if next_hop not in next_hops:
                    next_hops.append(next_hop)
            else:
                # VPN 实例下第三列为数字时视为递归下一跳，需要再展开
                if str(reg_ret[0][2]).isnumeric():
                    if next_hop not in vpn_next_hops:
                        vpn_next_hops.append(next_hop)
                else:
                    if next_hop not in next_hops:
                        next_hops.append(next_hop)
        if vpn_next_hops:
            next_hops.extend(vpn_next_hops)
        return next_hops, vpn_next_hops, egress_map

    if vendor == "huawei":
        for line in route_info.split("\n"):
            fields = line.split()
            if len(fields) > 2 and REG_IP.fullmatch(fields[-2]):
                if fields[-2] not in next_hops:
                    next_hops.append(fields[-2])
                iface = fields[-1]
                if iface and not REG_IP.fullmatch(iface) and re.search(r"[A-Za-z]", iface):
                    egress_map.setdefault(fields[-2], iface)
        return next_hops, [], egress_map

    if vendor == "cisco_xr":
        for hop in REG_CISCO_XR_VIA.findall(route_info):
            if hop not in next_hops:
                next_hops.append(hop)
        return next_hops, [], egress_map

    # cisco_nx / cisco_ios / arista
    for hop, iface in REG_CISCO_VIA.findall(route_info):
        if hop not in next_hops:
            next_hops.append(hop)
        if iface:
            egress_map.setdefault(hop, iface)
    return next_hops, [], egress_map


def _resolve_h3c_vpn_recursive(ip, next_hops, vpn_next_hops):
    """h3c VPN 实例下的递归下一跳展开（一次 SSH 会话批量查询）"""
    if len(vpn_next_hops) == 0:
        return next_hops
    cmds = [ROUTE_GLOBAL_CMD_TEMPLATE["h3c"].format(dst=nn) for nn in vpn_next_hops]
    outputs = _run_cmds(ip, "h3c", cmds)
    for route_info in outputs:
        if route_info is None:
            continue
        for line in route_info.split("\n"):
            reg_ret = REG_H3C_FIB.findall(line)
            if len(reg_ret) > 0 and reg_ret[0][1] not in next_hops:
                next_hops.append(reg_ret[0][1])
    return next_hops


def _resolve_xr_recursive(ip, vrf, dst, route_info, gate_cache, gate_lock):
    """cisco-xr 递归展开不在设备表内的下一跳，逐层批量查询"""
    pending = _parse_next_hops("cisco_xr", route_info, vrf)[0]
    next_hops = []
    egress_map = {}
    visited = set(pending)
    depth = 0
    while pending and depth < XR_RECURSION_DEPTH:
        depth += 1
        _get_gates_by_nexthops(pending, gate_cache, gate_lock)
        unresolved = []
        for hop in pending:
            with gate_lock:
                owned = len(gate_cache.get(hop, [])) > 0
            if owned:
                if hop not in next_hops:
                    next_hops.append(hop)
            else:
                unresolved.append(hop)
        if len(unresolved) == 0:
            break
        cmds = [ROUTE_GLOBAL_CMD_TEMPLATE["cisco_xr"].format(dst=hop) for hop in unresolved]
        outputs = _run_cmds(ip, "cisco_xr", cmds)
        pending = []
        for out in outputs:
            if out is None:
                continue
            for hop in REG_CISCO_XR_VIA.findall(out):
                if hop not in visited:
                    visited.add(hop)
                    pending.append(hop)
    return next_hops, egress_map


def _process_device(ip, nodes, dst, device_cache, interface_vrf_cache, route_cache, gate_cache, gate_lock):
    """
    处理同一设备上的若干节点（同层内同一设备合并查询）
    :param nodes: [(node_index, item), ...]，item = {"dev": dev, "vrf": inherited_vrf}
    :return: {node_index: (next_hops, vrf_info)}
    """
    results = {}
    device_info = device_cache.get(ip)
    if not device_info:
        logger.warning("设备{}不在设备列表中，跳过路由查询".format(ip))
        for idx, _ in nodes:
            results[idx] = ([], "", {})
        return results
    vendor = (device_info.get("vendor") or "").lower()
    if vendor not in IF_CMD_TEMPLATE:
        logger.warning("设备{}厂商[{}]不支持路由查询".format(ip, vendor))
        for idx, _ in nodes:
            results[idx] = ([], "", {})
        return results

    # 1. 批量查询本设备尚未缓存的接口配置，解析各自 vrf
    need_if_names = []
    for _, item in nodes:
        if_name = item["dev"]["if_name"]
        if (ip, if_name) not in interface_vrf_cache and if_name not in need_if_names:
            need_if_names.append(if_name)
    if need_if_names:
        cmds = [IF_CMD_TEMPLATE[vendor].format(if_name=if_name) for if_name in need_if_names]
        outputs = _run_cmds(ip, vendor, cmds)
        for if_name, interface_info in zip(need_if_names, outputs):
            if interface_info is None:
                interface_vrf_cache[(ip, if_name)] = None
            else:
                interface_vrf_cache[(ip, if_name)] = _parse_interface_vrf(vendor, interface_info)

    # 2. 计算每个节点实际使用的 vrf，同设备同 vrf 只查一次路由
    node_vrf = {}
    need_vrfs = []
    for idx, item in nodes:
        if_name = item["dev"]["if_name"]
        interface_vrf = interface_vrf_cache.get((ip, if_name))
        if interface_vrf is None:
            node_vrf[idx] = None
            continue
        if vendor == "cisco_xr":
            effective_vrf = interface_vrf or item.get("vrf", "")
        else:
            effective_vrf = interface_vrf
        node_vrf[idx] = effective_vrf
        if (ip, effective_vrf) not in route_cache and effective_vrf not in need_vrfs:
            need_vrfs.append(effective_vrf)

    if need_vrfs:
        cmds = [_route_cmd(vendor, vrf, dst) for vrf in need_vrfs]
        outputs = _run_cmds(ip, vendor, cmds)
        for vrf, route_info in zip(need_vrfs, outputs):
            if route_info is None:
                route_cache[(ip, vrf)] = ([], vrf, {})
                continue
            if vendor == "cisco_xr":
                next_hops, egress_map = _resolve_xr_recursive(ip, vrf, dst, route_info, gate_cache, gate_lock)
            else:
                next_hops, vpn_next_hops, egress_map = _parse_next_hops(vendor, route_info, vrf)
                if vendor == "h3c" and vpn_next_hops:
                    next_hops = _resolve_h3c_vpn_recursive(ip, next_hops, vpn_next_hops)
            route_cache[(ip, vrf)] = (next_hops, vrf, egress_map)

    for idx, _ in nodes:
        effective_vrf = node_vrf.get(idx)
        if effective_vrf is None:
            results[idx] = ([], "", {})
        else:
            cached_next_hops, cached_vrf, cached_egress = route_cache.get((ip, effective_vrf), ([], "", {}))
            results[idx] = (list(cached_next_hops), cached_vrf, dict(cached_egress))
    return results


def _save_record(src, dst, result, operator=""):
    """保存查询记录，失败不影响查询结果返回"""
    try:
        RoutePathDB().add_record(src, dst, result, operator)
    except Exception as e:
        logger.error("保存路由路径查询记录异常: {}".format(e))


def _path_detect_impl(src, dst, operator="", progress_cb=None):
    """
    从源设备到目标 IP 逐跳追踪路由路径（参考 snmpcollector/func/searchRoute_ex.py 的 pathDetect）

    :param src: 源 IP（按 gates 网段匹配定位起始网关）
    :param dst: 目标 IP
    :param operator: 查询人（写入查询记录）
    :param progress_cb: 进度回调 progress_cb(new_nodes, new_links, hop)，每层完成后调用
    :return: 图结构
        {"nodes": [{ip, sysname, hop}], "links": [{source, source_if, target, target_if, nexthop, hop}]}
    """
    src = str(src).strip()
    dst = str(dst).strip()
    if not _is_ipv4(src) or not _is_ipv4(dst):
        logger.warning("path_detect 参数非法: src={}, dst={}".format(src, dst))
        _save_record(src, dst, {"nodes": [], "links": []}, operator)
        return {"nodes": [], "links": []}

    device_cache = {}
    interface_vrf_cache = {}
    route_cache = {}
    gate_cache = {}
    egress_cache = {}
    gate_lock = threading.Lock()

    src_gates = _get_src_gates(src)
    if len(src_gates) == 0:
        _save_record(src, dst, {"nodes": [], "links": []}, operator)
        return {"nodes": [], "links": []}

    level = []
    searched_list = set()
    # 图结构：nodes 以设备为节点（按设备 IP 去重，hop 取最小）
    #         links 以「源设备+源接口 -> 目标设备+目标接口」为一条链路，同一链路多次发现时 hop 取最小
    nodes = {}
    links = {}

    def _add_node(ip, sysname, hop):
        """返回 True 表示节点为新增或 hop 变小"""
        if ip not in nodes:
            nodes[ip] = {"ip": ip, "sysname": sysname or "", "hop": hop}
            return True
        if hop < nodes[ip]["hop"]:
            nodes[ip]["hop"] = hop
            return True
        return False

    def _add_link(source, source_if, target, target_if, nexthop, hop):
        """返回 True 表示链路为新增或 hop 变小"""
        key = (source, source_if, target, target_if)
        if key not in links:
            links[key] = {
                "source": source,
                "source_if": source_if or "",
                "target": target,
                "target_if": target_if or "",
                "nexthop": nexthop,
                "hop": hop,
            }
            return True
        if hop < links[key]["hop"]:
            links[key]["hop"] = hop
            return True
        return False

    init_nodes = []
    for gate in src_gates:
        dev = {
            "ip": gate["ip"],
            "if_name": gate["if_name"],
            "gateway": gate["gateway"],
            "sysname": gate["sysname"],
            "hop": 1,
        }
        key = (dev["ip"], dev["if_name"])
        if key in searched_list:
            continue
        searched_list.add(key)
        if _add_node(dev["ip"], dev["sysname"], 1):
            init_nodes.append(dict(nodes[dev["ip"]]))
        level.append({"dev": dev, "vrf": ""})
    if progress_cb and init_nodes:
        progress_cb(init_nodes, [], 1)

    with ThreadPoolExecutor(max_workers=DEVICE_WORKERS) as executor:
        while len(level) > 0:
            # 1. 批量查询本层设备信息
            _get_devices_info([item["dev"]["ip"] for item in level], device_cache)

            # 2. 按设备聚合，同设备多接口/多冗余链路只处理一次
            device_groups = OrderedDict()
            for idx, item in enumerate(level):
                device_groups.setdefault(item["dev"]["ip"], []).append((idx, item))

            futures = {}
            for ip, nodes_in_group in device_groups.items():
                futures[ip] = executor.submit(
                    _process_device, ip, nodes_in_group, dst, device_cache, interface_vrf_cache,
                    route_cache, gate_cache, gate_lock
                )
            node_results = {}
            for ip, future in futures.items():
                node_results.update(future.result())

            # 3. 批量查询本层所有下一跳的归属设备
            all_next_hops = []
            for idx in range(len(level)):
                next_hops, _, _ = node_results.get(idx, ([], "", {}))
                all_next_hops.extend(next_hops)
            _get_gates_by_nexthops(all_next_hops, gate_cache, gate_lock)

            # 3.5 路由回显未给出出接口时，用本设备 gates 网段匹配下一跳所属接口
            egress_by_idx = {}
            missing_by_device = {}
            for idx, item in enumerate(level):
                next_hops, _, egress_map = node_results.get(idx, ([], "", {}))
                egress_by_idx[idx] = dict(egress_map)
                missing = [nh for nh in next_hops if nh != "127.0.0.1" and nh not in egress_by_idx[idx]]
                if missing:
                    missing_by_device.setdefault(item["dev"]["ip"], set()).update(missing)
            gate_egress_by_device = {}
            for dev_ip, nhs in missing_by_device.items():
                gate_egress_by_device[dev_ip] = _get_egress_by_gate(dev_ip, list(nhs), egress_cache)
            for idx, item in enumerate(level):
                for nh, iface in gate_egress_by_device.get(item["dev"]["ip"], {}).items():
                    egress_by_idx[idx].setdefault(nh, iface)

            # 4. 组装图结构并生成下一层
            next_level = []
            progress_nodes = []
            progress_links = []
            progress_hop = 0
            for idx, item in enumerate(level):
                gate_switch = item["dev"]
                vrf_info = item.get("vrf", "")

                next_hops, _, _ = node_results.get(idx, ([], "", {}))
                if "127.0.0.1" in next_hops:
                    next_hops.pop(next_hops.index("127.0.0.1"))
                next_hop_num = gate_switch["hop"] + 1
                progress_hop = max(progress_hop, next_hop_num)
                egress_map = egress_by_idx.get(idx, {})

                for next_hop in next_hops:
                    # 出接口：优先路由回显，其次 gates 网段匹配，最后回退到进入本设备的接口
                    egress_if = egress_map.get(next_hop) or gate_switch["if_name"]
                    with gate_lock:
                        devs_info = list(gate_cache.get(next_hop, []))
                    if len(devs_info) == 0:
                        # 下一跳未归属到已知设备，作为无 sysname 的节点挂链路
                        if _add_node(next_hop, "", next_hop_num):
                            progress_nodes.append(dict(nodes[next_hop]))
                        link_key = (gate_switch["ip"], egress_if, next_hop, "")
                        if _add_link(gate_switch["ip"], egress_if, next_hop, "", next_hop, next_hop_num):
                            progress_links.append(dict(links[link_key]))
                        continue
                    for j in devs_info:
                        if _add_node(j["ip"], j["sysname"], next_hop_num):
                            progress_nodes.append(dict(nodes[j["ip"]]))
                        link_key = (gate_switch["ip"], egress_if, j["ip"], j["if_name"])
                        if _add_link(gate_switch["ip"], egress_if, j["ip"], j["if_name"],
                                     next_hop, next_hop_num):
                            progress_links.append(dict(links[link_key]))
                        if next_hop_num > MAX_HOP:
                            continue
                        key = (j["ip"], j["if_name"])
                        if key in searched_list:
                            continue
                        searched_list.add(key)
                        dev = {
                            "ip": j["ip"],
                            "if_name": j["if_name"],
                            "gateway": j["gateway"],
                            "sysname": j["sysname"],
                            "hop": next_hop_num,
                        }
                        next_level.append({"dev": dev, "vrf": vrf_info})

            if progress_cb and (progress_nodes or progress_links):
                progress_cb(progress_nodes, progress_links, progress_hop)
            level = next_level

    node_list = sorted(nodes.values(), key=lambda x: (x["hop"], x["ip"]))
    link_list = sorted(links.values(), key=lambda x: (x["hop"], x["source"], x["source_if"], x["target"], x["target_if"]))
    result = {"nodes": node_list, "links": link_list}
    _save_record(src, dst, result, operator)
    return result


# 进程内进行中的查询：{(src, dst): {"event", "start", "result"}}
_inflight = {}
_inflight_lock = threading.Lock()
INFLIGHT_TIMEOUT = 60


def path_detect(src, dst, operator=""):
    """
    查询入口：同一 (src, dst) 的并发请求只真正执行一次，其余请求等待并共享结果
    仅真正执行的请求会写入 route_path_record
    """
    src = str(src).strip()
    dst = str(dst).strip()
    key = (src, dst)

    with _inflight_lock:
        entry = _inflight.get(key)
        # 超过 INFLIGHT_TIMEOUT 的残留任务视为失效，允许重新发起
        if entry is not None and time.time() - entry["start"] > INFLIGHT_TIMEOUT:
            entry = None
        if entry is None:
            entry = {
                "event": threading.Event(),
                "start": time.time(),
                "result": None,
            }
            _inflight[key] = entry
            is_owner = True
        else:
            is_owner = False

    if not is_owner:
        logger.info("路由路径查询{}已在进行中，等待共享结果".format(key))
        finished = entry["event"].wait(timeout=INFLIGHT_TIMEOUT)
        if not finished or entry["result"] is None:
            logger.warning("路由路径查询{}等待超时或失败".format(key))
            return {"nodes": [], "links": []}
        result = entry["result"]
        return {"nodes": list(result.get("nodes", [])), "links": list(result.get("links", []))}

    try:
        result = _path_detect_impl(src, dst, operator)
        entry["result"] = result
        return result
    finally:
        with _inflight_lock:
            if _inflight.get(key) is entry:
                _inflight.pop(key, None)
        entry["event"].set()


def path_detect_stream(src, dst, operator=""):
    """
    流式查询入口：逐层返回新增节点/链路，最后返回全量结果
    产出事件 dict：
      {"type": "start", "src", "dst"}
      {"type": "progress", "hop", "nodes": [...新增/更新节点...], "links": [...新增/更新链路...]}
      {"type": "done", "nodes": [...全量...], "links": [...全量...]}
      {"type": "error", "message": "..."}
    与 path_detect 共用 _inflight 去重：相同 (src, dst) 已在查询中时等待共享结果
    """
    src = str(src).strip()
    dst = str(dst).strip()
    key = (src, dst)

    if not _is_ipv4(src) or not _is_ipv4(dst):
        logger.warning("path_detect_stream 参数非法: src={}, dst={}".format(src, dst))
        _save_record(src, dst, {"nodes": [], "links": []}, operator)
        yield {"type": "start", "src": src, "dst": dst}
        yield {"type": "done", "nodes": [], "links": []}
        return

    with _inflight_lock:
        entry = _inflight.get(key)
        if entry is not None and time.time() - entry["start"] > INFLIGHT_TIMEOUT:
            entry = None
        if entry is None:
            entry = {
                "event": threading.Event(),
                "start": time.time(),
                "result": None,
            }
            _inflight[key] = entry
            is_owner = True
        else:
            is_owner = False

    yield {"type": "start", "src": src, "dst": dst}

    if not is_owner:
        logger.info("路由路径流式查询{}已在进行中，等待共享结果".format(key))
        yield {"type": "waiting", "message": "该查询正在进行中，等待结果"}
        finished = entry["event"].wait(timeout=INFLIGHT_TIMEOUT)
        if not finished or entry["result"] is None:
            yield {"type": "error", "message": "查询等待超时或失败"}
            return
        result = entry["result"]
        yield {"type": "done", "nodes": result.get("nodes", []), "links": result.get("links", [])}
        return

    event_queue = queue.Queue()

    def _progress_cb(new_nodes, new_links, hop):
        event_queue.put({
            "type": "progress",
            "hop": hop,
            "nodes": new_nodes,
            "links": new_links,
        })

    def _worker():
        try:
            result = _path_detect_impl(src, dst, operator, progress_cb=_progress_cb)
            entry["result"] = result
            event_queue.put({"type": "done", "nodes": result.get("nodes", []), "links": result.get("links", [])})
        except Exception as e:
            logger.error("路由路径流式查询异常: {}".format(e))
            event_queue.put({"type": "error", "message": str(e)})
        finally:
            with _inflight_lock:
                if _inflight.get(key) is entry:
                    _inflight.pop(key, None)
            entry["event"].set()

    threading.Thread(target=_worker, daemon=True).start()

    while True:
        try:
            event = event_queue.get(timeout=15)
        except queue.Empty:
            yield {"type": "heartbeat"}
            continue
        yield event
        if event.get("type") in ("done", "error"):
            break
