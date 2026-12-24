import re
import logging
from collections import deque

from lib_ssh.sshClient import run_ssh_command
from tables.CollectDB import CollectDB

logger = logging.getLogger(__name__)

# BFS 最大跳数，防止环路拓扑下无限扩展
MAX_HOP = 32
# cisco-xr 递归展开下一跳的最大深度
XR_RECURSION_DEPTH = 8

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


def _run_cmd(ip, vendor, cmd):
    """在设备上执行单条命令，失败返回 None"""
    respond = run_ssh_command(host=ip, commands=[cmd], vendor=vendor)
    if respond.get("status") != "success":
        logger.warning("设备{}执行命令[{}]失败: {}".format(ip, cmd, respond.get("msg", "")))
        return None
    return "\n".join(respond.get("data", {}).values())


def _get_device_info(ip, cache):
    """从 devices 表读取设备信息，带本次调用内缓存"""
    if ip in cache:
        return cache[ip]
    db = CollectDB()
    dev_list = db.getDeviceList({"host": ip})
    info = dev_list[0] if dev_list and dev_list != "failed" else None
    cache[ip] = info
    return info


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


def _get_gate_by_next_hop(next_hop):
    """按下一跳 IP 反查归属设备接口（对应参考实现 getGate）"""
    db = CollectDB()
    gate_list = db.getfulltextDeviceGates({
        "gatereg": "^{}$".format(next_hop),
        "port_status": "1",
        "unlimit": "1",
    })
    if gate_list == "failed":
        return []
    return gate_list


def _parse_interface_vrf(vendor, interface_info):
    """从接口配置中解析绑定的 vrf / vpn-instance，未绑定返回空字符串"""
    reg = IF_VRF_REGEX.get(vendor)
    if not reg:
        return ""
    result = reg.findall(interface_info)
    return result[0] if len(result) > 0 else ""


def _search_routes(dev_info, dst, vrf="", device_cache=None):
    """
    查询指定设备到达 dst 的下一跳
    :param dev_info: {ip, if_name, gateway, sysname, hop}
    :param dst: 目标 IP
    :param vrf: 上游继承的 vrf / vpn-instance
    :return: (next_hops, vrf_info)
    """
    ip = dev_info["ip"]
    if_name = dev_info["if_name"]
    device_info = _get_device_info(ip, device_cache)
    if not device_info:
        logger.warning("设备{}不在设备列表中，跳过路由查询".format(ip))
        return [], ""
    vendor = (device_info.get("vendor") or "").lower()
    if vendor not in IF_CMD_TEMPLATE:
        logger.warning("设备{}厂商[{}]不支持路由查询".format(ip, vendor))
        return [], ""

    interface_info = _run_cmd(ip, vendor, IF_CMD_TEMPLATE[vendor].format(if_name=if_name))
    if interface_info is None:
        return [], ""

    interface_vrf = _parse_interface_vrf(vendor, interface_info)

    if vendor in ["h3c", "huawei"]:
        return _search_routes_h3c_huawei(ip, vendor, dst, interface_vrf)
    elif vendor == "cisco_xr":
        return _search_routes_cisco_xr(ip, dst, interface_vrf, vrf)
    else:
        # cisco_nx / cisco_ios / arista
        return _search_routes_cisco(ip, vendor, dst, interface_vrf)


def _search_routes_h3c_huawei(ip, vendor, dst, interface_vrf):
    """h3c / huawei 路由查询"""
    if interface_vrf:
        cmd = ROUTE_VRF_CMD_TEMPLATE[vendor].format(vrf=interface_vrf, dst=dst)
    else:
        cmd = ROUTE_GLOBAL_CMD_TEMPLATE[vendor].format(dst=dst)
    route_info = _run_cmd(ip, vendor, cmd)
    if route_info is None:
        return [], ""

    next_hops = []
    if vendor == "h3c":
        vpn_next_hops = []
        for line in route_info.split("\n"):
            reg_ret = REG_H3C_FIB.findall(line)
            if len(reg_ret) == 0:
                continue
            next_hop = reg_ret[0][1]
            if not interface_vrf:
                if next_hop not in next_hops:
                    next_hops.append(next_hop)
            else:
                # VPN 实例下第三列为数字时视为递归下一跳，需要再展开一次
                if str(reg_ret[0][2]).isnumeric():
                    if next_hop not in vpn_next_hops:
                        vpn_next_hops.append(next_hop)
                else:
                    if next_hop not in next_hops:
                        next_hops.append(next_hop)
        if interface_vrf and len(vpn_next_hops) > 0:
            for nn in vpn_next_hops:
                route_info = _run_cmd(ip, vendor, ROUTE_GLOBAL_CMD_TEMPLATE[vendor].format(dst=nn))
                if route_info is None:
                    continue
                for line in route_info.split("\n"):
                    reg_ret = REG_H3C_FIB.findall(line)
                    if len(reg_ret) > 0 and reg_ret[0][1] not in next_hops:
                        next_hops.append(reg_ret[0][1])
    else:
        for line in route_info.split("\n"):
            fields = line.split()
            if len(fields) > 2 and REG_IP.fullmatch(fields[-2]):
                if fields[-2] not in next_hops:
                    next_hops.append(fields[-2])

    return next_hops, interface_vrf


def _search_routes_cisco_xr(ip, dst, interface_vrf, inherited_vrf):
    """cisco-xr 路由查询，对不在设备表内的下一跳递归展开"""
    if interface_vrf or inherited_vrf:
        vrf_instance = interface_vrf or inherited_vrf
        cmd = ROUTE_VRF_CMD_TEMPLATE["cisco_xr"].format(vrf=vrf_instance, dst=dst)
    else:
        vrf_instance = ""
        cmd = ROUTE_GLOBAL_CMD_TEMPLATE["cisco_xr"].format(dst=dst)

    route_info = _run_cmd(ip, "cisco_xr", cmd)
    if route_info is None:
        return [], ""

    pending = []
    for hop in REG_CISCO_XR_VIA.findall(route_info):
        if hop not in pending:
            pending.append(hop)

    next_hops = []
    visited = set(pending)
    depth = 0
    while len(pending) > 0 and depth <= XR_RECURSION_DEPTH:
        depth += 1
        current = pending.pop()
        if len(_get_gate_by_next_hop(current)) > 0:
            if current not in next_hops:
                next_hops.append(current)
            continue
        ret_route = _run_cmd(ip, "cisco_xr", ROUTE_GLOBAL_CMD_TEMPLATE["cisco_xr"].format(dst=current))
        if ret_route is None:
            continue
        for hop in REG_CISCO_XR_VIA.findall(ret_route):
            if hop not in visited:
                visited.add(hop)
                pending.append(hop)

    return next_hops, vrf_instance


def _search_routes_cisco(ip, vendor, dst, interface_vrf):
    """cisco_nx / cisco_ios / arista 路由查询"""
    if interface_vrf:
        cmd = ROUTE_VRF_CMD_TEMPLATE[vendor].format(vrf=interface_vrf, dst=dst)
    else:
        cmd = ROUTE_GLOBAL_CMD_TEMPLATE[vendor].format(dst=dst)
    route_info = _run_cmd(ip, vendor, cmd)
    if route_info is None:
        return [], ""

    next_hops = []
    for hop in REG_CISCO_VIA.findall(route_info):
        if hop not in next_hops:
            next_hops.append(hop)
    return next_hops, interface_vrf


def path_detect(src, dst):
    """
    从源设备到目标 IP 逐跳追踪路由路径（参考 snmpcollector/func/searchRoute_ex.py 的 pathDetect）

    :param src: 源设备管理 IP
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
    gate_cache = {}

    src_gates = _get_src_gates(src)
    if len(src_gates) == 0:
        return []

    queue = deque()
    searched_list = set()
    for gate in src_gates:
        dev = {
            "ip": gate["ip"],
            "if_name": gate["if_name"],
            "gateway": gate["gateway"],
            "sysname": gate["sysname"],
            "hop": 1,
        }
        # 同一设备不同接口都要保留，按 (ip, if_name) 判重
        key = (dev["ip"], dev["if_name"])
        if key in searched_list:
            continue
        searched_list.add(key)
        queue.append({"dev": dev, "vrf": ""})

    final_respond = []
    while len(queue) > 0:
        stack_info = queue.popleft()
        gate_switch = stack_info["dev"]
        vrf_check = stack_info["vrf"]

        ret = gate_switch.copy()
        ret["gateway"], ret["ip"] = ret["ip"], ret["gateway"]

        next_hops, vrf_info = _search_routes(dev_info=gate_switch, dst=dst, vrf=vrf_check,
                                             device_cache=device_cache)
        if "127.0.0.1" in next_hops:
            next_hops.pop(next_hops.index("127.0.0.1"))
        ret["nexthops"] = next_hops

        next_hop_devs = {}
        for next_hop in next_hops:
            if next_hop not in gate_cache:
                gate_cache[next_hop] = _get_gate_by_next_hop(next_hop)
            devs_info = gate_cache[next_hop]
            for j in devs_info:
                if j["ip"] in next_hop_devs.keys():
                    if next_hop not in next_hop_devs[j["ip"]]:
                        next_hop_devs[j["ip"]].append(next_hop)
                else:
                    next_hop_devs[j["ip"]] = [next_hop]

                next_hop_num = gate_switch["hop"] + 1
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
                queue.append({"dev": dev, "vrf": vrf_info})
        ret["netxhopdev"] = next_hop_devs

        final_respond.append(ret)

    return final_respond
