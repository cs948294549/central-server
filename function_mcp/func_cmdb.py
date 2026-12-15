import json
import re

import requests
from config.config import Config
from function_collector.func_search import func_fulltext, get_deviceslist, getfulltextDeviceGates_v4
from function_collector.func_dedicated_line import (
    get_dedicated_line_list as query_line_list,
    get_dedicated_line_detail as query_line_detail
)

ip_reg = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$")

def location_device(search_key):
    """
    通过设备名、SN、IP等信息快速搜索设备
    返回设备列表、ARP列表、LLDP信息、mac地址表、接口地址表等相关信息
    :param search_key: 搜索关键字（可模糊匹配）
    :return:
    """
    try:
        # 直接调用内部方法，不通过 HTTP
        result = func_fulltext(searchKeys=search_key)

        # 返回 JSON 格式的结果
        if isinstance(result, (dict, list)):
            return json.dumps(result, ensure_ascii=False)
        else:
            return json.dumps({
                "code": 0,
                "msg": "查询成功",
                "data": result
            }, ensure_ascii=False)
    except Exception as e:
        return json.dumps({
            "code": -1,
            "msg": "搜索失败: " + str(e),
            "data": []
        }, ensure_ascii=False)

def search_device_list(sysname, sysdesc_reg=None):
    try:
        # 直接调用内部方法，不通过 HTTP
        if sysdesc_reg:
            result = get_deviceslist({"sysname": sysname, "sysdesc_reg": sysdesc_reg})
        else:
            result = get_deviceslist({"sysname": sysname})

        # 返回 JSON 格式的结果
        if isinstance(result, (dict, list)):
            return json.dumps(result, ensure_ascii=False)
        else:
            return json.dumps({
                "code": 0,
                "msg": "查询成功",
                "data": result
            }, ensure_ascii=False)
    except Exception as e:
        return json.dumps({
            "code": -1,
            "msg": "搜索失败: " + str(e),
            "data": []
        }, ensure_ascii=False)

def query_cloud_bill(cloud_provider, month, tag_key="24H 网络带宽", tag_value="24H 网络带宽", include_details=False):
    """
    查询云平台账单
    :param cloud_provider: 云平台标识 (tencent/volcano)
    :param month: 账单月份 yyyy-MM
    :param tag_key: 标签键（可选，用于筛选）
    :param tag_value: 标签值（可选，用于筛选）
    :param include_details: 是否包含明细账单（默认False，节省返回内容）
    :return: 格式化的文本报告
    """
    try:
        if cloud_provider.lower() == "tencent":
            from function_clouds.tencent_bill import analyze_tencent_bill, format_tencent_report
            result = analyze_tencent_bill(
                month=month,
                tag_key=tag_key if tag_key else "",
                tag_value=tag_value if tag_value else "",
                include_details=include_details
            )
            return format_tencent_report(result)
        elif cloud_provider.lower() == "volcano":
            from function_clouds.volcano_bill import analyze_volcano_bill, format_volcano_report
            result = analyze_volcano_bill(
                month=month,
                tag_key=tag_key or "",
                tag_value=tag_value or "",
                include_details=include_details
            )
            return format_volcano_report(result)
        else:
            return f"❌ 不支持的云平台: {cloud_provider}\n当前支持: tencent（腾讯云）, volcano（火山云）"
    except Exception as e:
        return f"❌ 查询云账单失败: {str(e)}"


def searchServer(search_ip):
    if ip_reg.match(search_ip):
        try:
            url_server = "http://api-o2.vdian.net/v1/" + "servers"
            params_server = {
                "access-token": Config.cmdb_access_token,
                "pageNumber": 1,
                "pageSize": 20,
                "ip": search_ip
            }
            result_server = requests.get(url=url_server, params=params_server)
            server_info = {"ip": search_ip}
            _info_server = result_server.json().get("data",{}).get("list",[])[0]
            server_info["hostname"] = _info_server.get("hostname")
            server_info["groupName"] = _info_server.get("groupName")
            _groupName = server_info["groupName"]

            url_group = "http://api-o2.vdian.net/v1/" + "groups"
            params_group = {
                "access-token": Config.cmdb_access_token,
                "pageNumber": 1,
                "pageSize": 20,
                "name": _groupName
            }
            result_group = requests.get(url=url_group, params=params_group)
            _info_group = result_group.json().get("data",{}).get("list",[])[0]
            server_info["productId"] = _info_group.get("productId")
            _product_id = server_info["productId"]

            url_product = "http://api-o2.vdian.net/v1/" + "products"
            params_product = {
                "access-token": Config.cmdb_access_token,
                "pageNumber": 1,
                "pageSize": 20,
                "showAppUser": True,
                "id": _product_id
            }
            result_product = requests.get(url=url_product, params=params_product)
            _info_product = result_product.json().get("data", {}).get("list", [])[0]
            server_info["prd_name"] = _info_product["name"]
            server_info["prd_desc"] = _info_product["description"]
            server_info["devUserList"] = ",".join([str(_i["cn"])for _i in _info_product["devUserList"][0:3]])
            return server_info
        except Exception as e:
            print(str(e))
            return ""
    else:
        return ""

def searchSwitch(search_ip):
    if ip_reg.match(search_ip):
        info = getfulltextDeviceGates_v4({"gatereg": "^{}$".format(search_ip)})
        return info
    else:
        return ""


def transIP(ip_text, search_type="switch"):
    """
    给文本里每一行的 IP 补上 CMDB 描述，格式：IP(描述)

    逐行处理，每行只取第一个匹配到的 IP，描述取不到时该行原样保留。

    :param ip_text: 原始文本，如 traceroute 输出
    :return: 处理后的文本
    """
    out_lines = []
    for line in ip_text.splitlines():
        match = re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", line)
        if not match:
            out_lines.append(line)
            continue

        if search_type == "all":
            # all：先按交换机查，查不到再按服务器查
            ip = match.group()
            desc = _ip_desc(ip, "switch") or _ip_desc(ip, "server")
        else:
            desc = _ip_desc(match.group(), search_type)
        if not desc:
            out_lines.append(line)
            continue

        # 只在该行第一个 IP 后面插入描述，其余内容原样保留
        end = match.end()
        out_lines.append(line[:end] + "({})".format(desc) + line[end:])

    return "\n".join(out_lines)


def _ip_desc(search_ip, search_type="switch"):
    """查一个 IP 的描述：先按服务器查（产品描述 + 分组名），查不到再按交换机查。"""
    if search_type == "switch":
        switch_info = searchSwitch(search_ip=search_ip)
        if switch_info:
            switch_info = switch_info[0] if isinstance(switch_info, list) else switch_info
            return switch_info.get("sysname")
    else:
        server_info = searchServer(search_ip=search_ip)
        if isinstance(server_info, dict) and server_info:
            return server_info.get("prd_name") + "[{}]{}".format(server_info.get("devUserList"), server_info.get("prd_desc"))
    return ""


def _json_result(data, msg="查询成功"):
    """统一返回结构，与 func_cmdb 其它方法保持一致"""
    return json.dumps({"code": 0, "msg": msg, "data": data}, ensure_ascii=False)


LINE_TYPE_NAMES = {1: "IDC自有物理专线", 2: "云专线", 3: "企业带宽专线", 4: "IDC专线",
                   5: "家庭宽带"}

# 详情只透出可读字段；a_images/z_images/route_map 等 base64 大字段不在白名单内
LINE_DETAIL_FIELDS = [
    "id", "line_name", "line_type", "provider", "circuit_code", "bandwidth_mbps",
    "cost", "distance", "a_end", "a_odf", "a_patch_cable",
    "z_end", "z_odf", "z_patch_cable", "line_path", "remark",
    "created_at", "updated_at",
]


def _brief_links(links):
    """互联组压缩成可读的一行：设备+IP、端口、描述"""
    result = []
    for link in links or []:
        result.append({
            "link_name": link.get("link_name") or "",
            "has_z_end": link.get("has_z_end"),
            "a_side": "{} {}".format(link.get("a_device_name") or "", link.get("a_device_ip") or "").strip(),
            "a_port": link.get("a_port_name") or "",
            "a_port_desc": link.get("a_port_desc") or "",
            "z_side": "{} {}".format(link.get("z_device_name") or "", link.get("z_device_ip") or "").strip(),
            "z_port": link.get("z_port_name") or "",
            "z_port_desc": link.get("z_port_desc") or "",
            "remark": link.get("remark") or "",
        })
    return result


def _line_brief(line):
    """列表项：补上类型名称，去掉空值字段，保留互联组概要"""
    item = dict(line)
    try:
        item["line_type_name"] = LINE_TYPE_NAMES.get(int(item.get("line_type")), "")
    except (TypeError, ValueError):
        item["line_type_name"] = ""
    links = _brief_links(item.pop("links", None))
    item["links"] = links
    item["link_count"] = len(links)
    item["single_end_count"] = len([l for l in links if l["has_z_end"] != 1])
    return {k: v for k, v in item.items() if v not in (None, "")}


def search_dedicated_line(circuit_code=None, line_name=None):
    """
    查询专线列表（对应 /api/dedicated_line/list）

    只支持两种搜索条件：
    :param circuit_code: 线路编码（运营商电路号/订单号），模糊匹配
    :param line_name: 专线名称，模糊匹配
    :return: JSON 字符串
    """
    query = {}
    if circuit_code and str(circuit_code).strip():
        query["circuit_code"] = str(circuit_code).strip()
    if line_name and str(line_name).strip():
        query["line_name"] = str(line_name).strip()

    try:
        result = query_line_list(query)
        if not isinstance(result, dict) or result.get("status") != "success":
            return json.dumps({
                "code": -1,
                "msg": (result or {}).get("message") or "查询失败",
                "data": []
            }, ensure_ascii=False)
        lines = [_line_brief(line) for line in result.get("data") or []]
        return _json_result(lines, "查询成功，共 {} 条".format(len(lines)))
    except Exception as e:
        return json.dumps({"code": -1, "msg": "查询专线列表失败: " + str(e), "data": []},
                          ensure_ascii=False)


def get_dedicated_line_detail(circuit_code=None, line_name=None):
    """
    查询专线详情（对应 /api/dedicated_line/detail），含两端信息、路径与互联组

    按线路编码优先、专线名称次之定位；命中多条时返回候选列表，不猜。
    只返回可读字段，图片（a_images/z_images）与路由图（route_map）等 base64 大字段直接丢弃。
    :param circuit_code: 线路编码，精确匹配
    :param line_name: 专线名称，模糊匹配
    :return: JSON 字符串
    """
    keyword = str(circuit_code or "").strip()
    name = str(line_name or "").strip()
    if not keyword and not name:
        return json.dumps({"code": -1, "msg": "请提供线路编码或专线名称", "data": None},
                          ensure_ascii=False)

    try:
        # 不传 is_use，按台账默认只查使用中的专线
        query = {"circuit_code": keyword} if keyword else {"line_name": name}
        listing = query_line_list(query)
        if not isinstance(listing, dict) or listing.get("status") != "success":
            return json.dumps({
                "code": -1,
                "msg": (listing or {}).get("message") or "查询失败",
                "data": None
            }, ensure_ascii=False)

        rows = listing.get("data") or []
        if keyword:
            exact = [r for r in rows if str(r.get("circuit_code") or "") == keyword]
            rows = exact or rows

        if not rows:
            return json.dumps({"code": 0, "msg": "未找到匹配的专线", "data": None},
                              ensure_ascii=False)

        if len(rows) > 1:
            return json.dumps({
                "code": 0,
                "msg": "命中 {} 条专线，请用线路编码精确指定".format(len(rows)),
                "data": [_line_brief(r) for r in rows]
            }, ensure_ascii=False)

        detail = query_line_detail({"id": rows[0]["id"]})
        if not isinstance(detail, dict) or detail.get("status") != "success":
            return json.dumps({
                "code": -1,
                "msg": (detail or {}).get("message") or "查询详情失败",
                "data": None
            }, ensure_ascii=False)

        # 白名单取字段：图片/路由图等大字段天然不会被带出
        data = detail.get("data") or {}
        item = {key: data.get(key) for key in LINE_DETAIL_FIELDS}
        try:
            item["line_type_name"] = LINE_TYPE_NAMES.get(int(item.get("line_type")), "")
        except (TypeError, ValueError):
            item["line_type_name"] = ""
        item["links"] = _brief_links(data.get("links") or [])
        item = {k: v for k, v in item.items() if v not in (None, "")}
        return _json_result(item)
    except Exception as e:
        return json.dumps({"code": -1, "msg": "查询专线详情失败: " + str(e), "data": None},
                          ensure_ascii=False)


if __name__ == '__main__':
    pass
    # print(query_cloud_bill("tencent", "2026-09"))
    # 10.33.128.153
    # searchServer(search_ip="172.20.200.69")
    # searchSwitch(search_ip="172.20.200.69")
    # searchServer(search_ip="10.33.128.153")
    # aa = _ip_desc("10.33.128.153")
    # print(aa)
    # searchSwitch(search_ip="172.20.200.69")

  #   demo = """[出方向] 按源 IP Top 5
  # IP                              流量             字节数            包数     flows       占比
  # ---------------------------------------------------------------------------------
  # 10.35.195.143                4.1GB   4,426,040,000     2,850,000       285   14.29%
  # 10.35.5.223                  3.4GB   3,629,700,000     1,260,000       126   11.72%
  # 10.34.228.68                 3.2GB   3,424,890,000     1,170,000       117   11.06%
  # 10.33.146.126                3.0GB   3,207,160,000     1,940,000       194   10.35%
  # 10.33.18.23                  2.1GB   2,229,620,000       770,000        77    7.20%"""
  #
  #   print(transIP(demo, search_type="server"))
    ip_str='''
10.1.1.9/32, ubest/mbest: 2/0
    *via 172.21.48.149, [20/0], 3y33w, bgp-4200091010, external, tag 4200090011
    *via 172.21.48.157, [20/0], 3y33w, bgp-4200091010, external, tag 4200090011
    *via 172.21.40.13, [20/0], 3y28w, bgp-4200090011, external, tag 4200090000
    *via 172.21.40.29, [20/0], 3y28w, bgp-4200090011, external, tag 4200090000
     *via 172.21.40.6, [20/0], 3y33w, bgp-4200090000, external, tag 4200090101
    *via 172.21.40.10, [20/0], 3y33w, bgp-4200090000, external, tag 4200090101
    *via 10.143.16.2, [20/0], 26w3d, bgp-4200090101, external, tag 4200090151
    *via 10.143.16.18, [20/0], 26w3d, bgp-4200090101, external, tag 4200090151
'''
    print(transIP(ip_str, search_type="switch"))



