import re
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict

from lib_ssh.sshClient import run_ssh_command
from tables.CollectDB import CollectDB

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
REG_CISCO_VIA = re.compile(r"via\s+((?:\d+\.){3}\d+),")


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
    """解析路由回显得到下一跳列表"""
    next_hops = []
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
        return next_hops, vpn_next_hops

    if vendor == "huawei":
        for line in route_info.split("\n"):
            fields = line.split()
            if len(fields) > 2 and REG_IP.fullmatch(fields[-2]):
                if fields[-2] not in next_hops:
                    next_hops.append(fields[-2])
        return next_hops, []

    if vendor == "cisco_xr":
        for hop in REG_CISCO_XR_VIA.findall(route_info):
            if hop not in next_hops:
                next_hops.append(hop)
        return next_hops, []

    # cisco_nx / cisco_ios / arista
    for hop in REG_CISCO_VIA.findall(route_info):
        if hop not in next_hops:
            next_hops.append(hop)
    return next_hops, []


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
    return next_hops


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
            results[idx] = ([], "")
        return results
    vendor = (device_info.get("vendor") or "").lower()
    if vendor not in IF_CMD_TEMPLATE:
        logger.warning("设备{}厂商[{}]不支持路由查询".format(ip, vendor))
        for idx, _ in nodes:
            results[idx] = ([], "")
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
                route_cache[(ip, vrf)] = ([], vrf)
                continue
            if vendor == "cisco_xr":
                next_hops = _resolve_xr_recursive(ip, vrf, dst, route_info, gate_cache, gate_lock)
            else:
                next_hops, vpn_next_hops = _parse_next_hops(vendor, route_info, vrf)
                if vendor == "h3c" and vpn_next_hops:
                    next_hops = _resolve_h3c_vpn_recursive(ip, next_hops, vpn_next_hops)
            route_cache[(ip, vrf)] = (next_hops, vrf)

    for idx, _ in nodes:
        effective_vrf = node_vrf.get(idx)
        if effective_vrf is None:
            results[idx] = ([], "")
        else:
            cached_next_hops, cached_vrf = route_cache.get((ip, effective_vrf), ([], ""))
            results[idx] = (list(cached_next_hops), cached_vrf)
    return results


def path_detect(src, dst):
    """
    从源设备到目标 IP 逐跳追踪路由路径（参考 snmpcollector/func/searchRoute_ex.py 的 pathDetect）

    :param src: 源 IP（按 gates 网段匹配定位起始网关）
    :param dst: 目标 IP
    :return: 每跳信息列表
        [{ip, gateway, if_name, sysname, hop, nexthops, netxhopdev}, ...]
        其中 gateway 为本跳设备 IP，ip 为进入本跳时所使用的上一跳网关 IP
    """
    src = str(src).strip()
    dst = str(dst).strip()
    if not _is_ipv4(src) or not _is_ipv4(dst):
        logger.warning("path_detect 参数非法: src={}, dst={}".format(src, dst))
        return []

    device_cache = {}
    interface_vrf_cache = {}
    route_cache = {}
    gate_cache = {}
    gate_lock = threading.Lock()

    src_gates = _get_src_gates(src)
    if len(src_gates) == 0:
        return []

    level = []
    searched_list = set()
    # 图结构：nodes 以设备为节点（按设备 IP 去重，hop 取最小）
    #         links 以「源设备+源接口 -> 目标设备+目标接口」为一条链路，同一链路多次发现时 hop 取最小
    nodes = {}
    links = {}

    def _add_node(ip, sysname, hop):
        if ip not in nodes:
            nodes[ip] = {"ip": ip, "sysname": sysname or "", "hop": hop}
        elif hop < nodes[ip]["hop"]:
            nodes[ip]["hop"] = hop

    def _add_link(source, source_if, target, target_if, nexthop, hop):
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
        elif hop < links[key]["hop"]:
            links[key]["hop"] = hop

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
        _add_node(dev["ip"], dev["sysname"], 1)
        level.append({"dev": dev, "vrf": ""})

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
                next_hops, _ = node_results.get(idx, ([], ""))
                all_next_hops.extend(next_hops)
            _get_gates_by_nexthops(all_next_hops, gate_cache, gate_lock)

            # 4. 组装图结构并生成下一层
            next_level = []
            for idx, item in enumerate(level):
                gate_switch = item["dev"]
                vrf_info = item.get("vrf", "")

                next_hops, _ = node_results.get(idx, ([], ""))
                if "127.0.0.1" in next_hops:
                    next_hops.pop(next_hops.index("127.0.0.1"))
                next_hop_num = gate_switch["hop"] + 1

                for next_hop in next_hops:
                    with gate_lock:
                        devs_info = list(gate_cache.get(next_hop, []))
                    if len(devs_info) == 0:
                        # 下一跳未归属到已知设备，作为无 sysname 的节点挂链路
                        _add_node(next_hop, "", next_hop_num)
                        _add_link(gate_switch["ip"], gate_switch["if_name"], next_hop, "", next_hop, next_hop_num)
                        continue
                    for j in devs_info:
                        _add_node(j["ip"], j["sysname"], next_hop_num)
                        _add_link(gate_switch["ip"], gate_switch["if_name"], j["ip"], j["if_name"],
                                  next_hop, next_hop_num)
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

            level = next_level

    node_list = sorted(nodes.values(), key=lambda x: (x["hop"], x["ip"]))
    link_list = sorted(links.values(), key=lambda x: (x["hop"], x["source"], x["source_if"], x["target"], x["target_if"]))
    return {"nodes": node_list, "links": link_list}
