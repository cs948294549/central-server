from flask import Blueprint, request

from api.api_response import APIResponse
from function_policy.func_l3_topology import get_domains, get_domain_topology, get_domains_topology
from function_policy.func_router import get_router_data
import logging

logger = logging.getLogger(__name__)

# 前端 baseURL 为 /api，经代理后实际访问 /api/l3/domains
l3_bp = Blueprint('l3', __name__, url_prefix='/l3')


@l3_bp.route('/domains', methods=['GET'])
def list_domains():
    """路由域列表：设备数 / 节点数 / 会话数 / metric / 时间戳"""
    try:
        return APIResponse.success(data=get_domains(), message="查询成功")
    except Exception as e:
        logger.error(f"查询 L3 域列表异常: {e}")
        return APIResponse.server_error(message=f"接口异常: {str(e)}")


@l3_bp.route('/topology', methods=['GET'])
def multi_domain_topology():
    """多域合并拓扑：?keys=dc07,dc09，跨域对端还原成目标域真实节点"""
    try:
        keys = [k.strip() for k in (request.args.get('keys') or '').split(',') if k.strip()]
        if not keys:
            return APIResponse.error(message="缺少 keys 参数")
        data = get_domains_topology(keys)
        if data is None:
            return APIResponse.error(message="所选域不存在或没有采集数据")
        return APIResponse.success(data=data, message="查询成功")
    except Exception as e:
        logger.error(f"查询 L3 多域拓扑异常: {e}")
        return APIResponse.server_error(message=f"接口异常: {str(e)}")


@l3_bp.route('/domains/<key>', methods=['GET'])
def domain_topology(key):
    """单域拓扑：domain / layers / nodes / sessions"""
    try:
        data = get_domain_topology(key)
        if data is None:
            return APIResponse.error(message=f"域 {key} 不存在或没有采集数据")
        return APIResponse.success(data=data, message="查询成功")
    except Exception as e:
        logger.error(f"查询 L3 域 {key} 拓扑异常: {e}")
        return APIResponse.server_error(message=f"接口异常: {str(e)}")


@l3_bp.route('/routers', methods=['GET'])
def list_routers():
    """全量 L3 原始数据：devices / l3_router / l3_router_peer / l3_policy"""
    try:
        return APIResponse.success(data=get_router_data(), message="查询成功")
    except Exception as e:
        logger.error(f"查询 L3 原始数据异常: {e}")
        return APIResponse.server_error(message=f"接口异常: {str(e)}")


@l3_bp.route('/routers/<ip>', methods=['GET'])
def router_detail(ip):
    """单设备 L3 原始数据"""
    try:
        data = get_router_data(ip)
        if data is None:
            return APIResponse.error(message=f"设备 {ip} 没有 L3 采集数据")
        return APIResponse.success(data=data, message="查询成功")
    except Exception as e:
        logger.error(f"查询设备 {ip} L3 原始数据异常: {e}")
        return APIResponse.server_error(message=f"接口异常: {str(e)}")
