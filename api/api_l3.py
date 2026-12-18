"""
L3 路由原始数据接口

只提供 l3_router / l3_router_peer / l3_policy 三张表的原始数据，
节点聚合、边折叠、分层布局全部交给前端处理（见 chen_vue test2.vue）。

历史的 /domains、/topology、/rules 组装接口已下线，
对应的 function_policy/func_l3_topology.py 不再被 API 引用。
"""
from flask import Blueprint
from api.api_response import APIResponse
from function_policy.func_router import get_router_data
import logging

logger = logging.getLogger(__name__)

l3_bp = Blueprint('l3', __name__, url_prefix='/l3')


@l3_bp.route('/routers', methods=['GET'])
def list_routers():
    """全量 L3 原始数据：schema / devices / l3_router / l3_router_peer / l3_policy"""
    try:
        return APIResponse.success(data=get_router_data(), message="查询成功")
    except Exception as e:
        logger.error(f"查询 L3 原始数据异常: {e}")
        return APIResponse.server_error(message=f"接口异常: {str(e)}")


@l3_bp.route('/routers/<ip>', methods=['GET'])
def router_detail(ip):
    """单设备 L3 原始数据：schema / device / counts / 三张表"""
    try:
        data = get_router_data(ip)
        if data is None:
            return APIResponse.error(message=f"设备 {ip} 没有 L3 采集数据")
        return APIResponse.success(data=data, message="查询成功")
    except Exception as e:
        logger.error(f"查询设备 {ip} L3 原始数据异常: {e}")
        return APIResponse.server_error(message=f"接口异常: {str(e)}")
