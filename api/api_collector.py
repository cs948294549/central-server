from flask import Blueprint, request, g, Response, stream_with_context
from api.api_response import APIResponse
import logging
import json
from function_collector.func_search import func_fulltext, get_deviceslist, get_ex_portinfo, get_lldp_list, get_port_info
from function_collector.func_search import getfulltextDeviceGates_v4, getfulltextDeviceGates_v6, get_arp_list
from function_collector.func_search import get_mac_table_by_tor, get_device_sns, get_device_summary
from function_collector.func_zabbix import query_port_traffic
from function_collector.func_route_path import path_detect, path_detect_stream
from tables.RoutePathDB import RoutePathDB
from function_mcp.func_cmdb import transIP
from lib_snmp.snmpAgent import snmpget, snmpwalk
from config.config import Config

COMMON_COMMUNITY = Config.snmp_community

# 配置日志
logger = logging.getLogger(__name__)

# 创建蓝图
collector_bp = Blueprint('collector', __name__, url_prefix='/collector')


@collector_bp.route('/getfullsearch',methods=['POST'])
def getfullsearch():
    try:
        query = request.json
        logger.info(f"{str(g.user)}搜索设备，条件{query}")
        if "query" in query.keys():
            respond = func_fulltext(query["query"])
            return APIResponse.success(data=respond, message="查询成功")
        else:
            return APIResponse.error(message="缺失参数 query")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@collector_bp.route('/snmp_get',methods=['POST'])
def snmp_get():
    try:
        data = request.json
        ip = data.get('ip')
        community = data.get('community', COMMON_COMMUNITY)
        oid = data.get('oid')
        coding = data.get('coding', 'utf-8')
        ret = snmpget(ip=ip, community=community, oid=oid, coding=coding)
        return APIResponse.success(data=ret, message="查询成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))

@collector_bp.route('/snmp_walk',methods=['POST'])
def snmp_walk():
    try:
        data = request.json
        ip = data.get('ip')
        community = data.get('community', COMMON_COMMUNITY)
        oid = data.get('oid')
        coding = data.get('coding', 'utf-8')
        ret = snmpwalk(ip=ip, community=community, oids=oid, coding=coding)
        return APIResponse.success(data=ret, message="查询成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@collector_bp.route('/getdeviceslist',methods=['GET','POST'])
def getdeviceslist():
    try:
        if request.method == 'GET':
            dev_list = get_deviceslist({})
            return APIResponse.success(data=dev_list, message="查询成功")
        else:
            data = request.json
            dev_list = get_deviceslist(data)
            return APIResponse.success(data=dev_list, message="查询成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))

@collector_bp.route('/getports_ex',methods=['POST'])
def getExPortInfo():
    try:
        data = request.json
        ip = data.get('ip')
        respond = get_ex_portinfo(ip=ip)
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))

@collector_bp.route('/getportinfo',methods=['POST'])
def getportinfo():
    try:
        data = request.json
        respond = get_port_info(data)
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))

@collector_bp.route('/getlldps',methods=['POST'])
def getlldps():
    try:
        data = request.json
        respond = get_lldp_list(data)
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@collector_bp.route('/gates_v4',methods=['POST'])
def gates_v4():
    try:
        data = request.json
        respond = getfulltextDeviceGates_v4(data)
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))

@collector_bp.route('/gates_v6',methods=['POST'])
def gates_v6():
    try:
        data = request.json
        respond = getfulltextDeviceGates_v6(data)
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))

@collector_bp.route('/trans_ip',methods=['POST'])
def trans_ip():
    """输入一段文本（如 BGP / traceroute 回显），返回每一行第一个 IP 补上归属描述的文本"""
    try:
        data = request.json or {}
        ip_text = data.get('ip_text')
        search_type = data.get('search_type') or 'all'
        if not isinstance(ip_text, str) or not ip_text.strip():
            return APIResponse.error(message="缺失参数 ip_text")
        if search_type not in ('switch', 'server', 'all'):
            search_type = 'all'

        logger.info(f"{str(g.user)}调用 transIp 翻译，{len(ip_text.splitlines())} 行，search_type={search_type}")
        respond = transIP(ip_text=ip_text, search_type=search_type)
        return APIResponse.success(data=respond, message="翻译完成")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@collector_bp.route('/getarp_list',methods=['POST'])
def getarp_list():
    try:
        data = request.json
        respond = get_arp_list(data)
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))

@collector_bp.route('/get_torarp',methods=['POST'])
def getTorARP_info():
    try:
        data = request.json
        query = {}
        for k in ("switch_ip", "sysname"):
            if data.get(k):
                query[k] = data.get(k)
        if query:
            respond = get_mac_table_by_tor(query)
            return APIResponse.success(data=respond, message="查询成功")
        else:
            return APIResponse.error(data={}, message="缺少接入交换机IP或设备名")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@collector_bp.route('/getdevice_sn',methods=['POST'])
def getdevice_sn():
    try:
        data = request.json
        respond = get_device_sns(data)
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@collector_bp.route('/port_traffic',methods=['POST'])
def port_traffic():
    """
    查询设备端口某个时间段的流量（数据来自 Zabbix）
    请求体：
    {
      "host": "pcs1_dc07_m01.vdian.net",   # 设备名，必填
      "port_id": "436207616",              # Zabbix 监控项里的接口索引，必填
      "start_time": 1794195800,           # 开始时间戳（秒），默认结束时间往前 1 小时
      "end_time": 1794199400              # 结束时间戳（秒），默认当前
    }
    """
    try:
        data = request.json or {}
        logger.info(f"{str(g.user)}查询端口流量，条件{data}")
        respond = query_port_traffic(
            host=data.get("host"),
            port_id=data.get("port_id"),
            start_time=data.get("start_time"),
            end_time=data.get("end_time"),
        )
        return APIResponse.success(data=respond, message="查询成功")
    except ValueError as e:
        return APIResponse.param_error(message=str(e))
    except Exception as e:
        logger.error(f"查询端口流量失败: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@collector_bp.route('/device_summary',methods=['POST'])
def device_summary():
    """
    设备统计汇总
    通过 iplist 筛选 admin_status <> '1' 的设备，left join devices 获取采集时间
    采集时间距当前时间小于 30 分钟认为在线
    返回：{
      "total": 总设备数,
      "online": 在线设备数,
      "offline": 离线设备数,
      "vendors": [{"name": "Cisco", "count": 500, "type": "primary"}, ...]
    }
    """
    try:
        logger.info(f"{str(g.user)}查询设备统计汇总")
        respond = get_device_summary()
        if respond == "failed":
            return APIResponse.error(message="查询失败")
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        logger.error(f"设备统计汇总失败: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))

@collector_bp.route('/route_path', methods=['POST'])
def route_path():
    """
    逐跳路由路径查询
    请求：{"src": "源IP", "dst": "目标IP", "mode": "full" | "stream"}
    - mode=full（默认）：等待全量结果返回 JSON
      {"nodes": [{ip, sysname, hop}], "links": [{source, source_if, target, target_if, nexthop, hop}]}
    - mode=stream：SSE 流式返回（text/event-stream），事件：
      event: start    data: {"type":"start","src","dst"}
      event: waiting  data: {"type":"waiting","message"}        该查询已在执行中，等待共享结果
      event: progress data: {"type":"progress","hop","nodes":[...新增],"links":[...新增]}
      event: done     data: {"type":"done","nodes":[...全量],"links":[...全量]}
      event: error    data: {"type":"error","message"}
      空闲时以 ": heartbeat" 注释保活
    """
    try:
        data = request.json or {}
        if "src" not in data.keys() or "dst" not in data.keys():
            return APIResponse.error(message="缺失参数 src/dst")
        mode = data.get("mode", "full")
        operator = g.user.get("username", "") if isinstance(g.user, dict) else str(g.user)
        logger.info(f"{operator}查询路由路径，源{data['src']} 目标{data['dst']} 模式{mode}")

        if mode == "stream":
            src = data["src"]
            dst = data["dst"]

            def event_stream():
                try:
                    for event in path_detect_stream(src=src, dst=dst, operator=operator):
                        if event.get("type") == "heartbeat":
                            yield ": heartbeat\n\n"
                        else:
                            yield "event: {}\ndata: {}\n\n".format(
                                event.get("type", "message"),
                                json.dumps(event, ensure_ascii=False)
                            )
                except GeneratorExit:
                    pass
                except Exception as e:
                    logger.error(f"路由路径流式查询异常: {e}")
                    yield "event: error\ndata: {}\n\n".format(
                        json.dumps({"type": "error", "message": str(e)}, ensure_ascii=False)
                    )

            return Response(stream_with_context(event_stream()), mimetype="text/event-stream", headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            })

        respond = path_detect(src=data["src"], dst=data["dst"], operator=operator)
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        logger.error(f"查询路由路径失败: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@collector_bp.route('/route_path_records', methods=['POST'])
def route_path_records():
    """
    路由路径查询记录列表
    请求：{src?, dst?, operator?, start_time?, end_time?, page=1, page_size=20}
    返回：{"list": [{id, src, dst, node_count, link_count, operator, created_at}], "total": n}
    """
    try:
        data = request.json or {}
        respond = RoutePathDB().get_records(data)
        if respond == "failed":
            return APIResponse.error(message="查询失败")
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        logger.error(f"查询路由路径记录失败: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@collector_bp.route('/route_path_record_detail', methods=['POST'])
def route_path_record_detail():
    """
    路由路径查询记录详情
    请求：{"id": 记录ID}
    返回：记录详情，nodes/links 已解析为数组
    """
    try:
        data = request.json or {}
        record_id = data.get("id")
        if record_id is None or str(record_id).strip() == "":
            return APIResponse.error(message="缺失参数 id")
        respond = RoutePathDB().get_record(int(record_id))
        if respond == "failed":
            return APIResponse.error(message="查询失败")
        if respond is None:
            return APIResponse.error(message="记录不存在")
        return APIResponse.success(data=respond, message="查询成功")
    except Exception as e:
        logger.error(f"查询路由路径记录详情失败: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@collector_bp.route('/route_path_record_delete', methods=['POST'])
def route_path_record_delete():
    """
    删除路由路径查询记录
    请求：{"ids": [1, 2]} 或 {"id": 1}
    返回：{"deleted": 删除行数}
    """
    try:
        data = request.json or {}
        ids = data.get("ids")
        if ids is None and data.get("id") is not None:
            ids = [data.get("id")]
        if not ids:
            return APIResponse.error(message="缺失参数 ids")
        respond = RoutePathDB().delete_records(ids)
        if respond == "failed":
            return APIResponse.error(message="删除失败")
        logger.info(f"{str(g.user)}删除路由路径查询记录{ids}，删除{respond}条")
        return APIResponse.success(data={"deleted": respond}, message="删除成功")
    except Exception as e:
        logger.error(f"删除路由路径记录失败: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))
