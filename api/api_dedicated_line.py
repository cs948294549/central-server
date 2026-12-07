from flask import Blueprint, request, g
from api.api_response import APIResponse
from function_collector.func_dedicated_line import (
    add_dedicated_line,
    update_dedicated_line,
    delete_dedicated_line,
    get_dedicated_line_list,
    get_dedicated_line_detail,
    get_link_port_state,
)
import logging

logger = logging.getLogger(__name__)

# 创建蓝图
dedicated_line_bp = Blueprint('dedicated_line', __name__, url_prefix='/dedicated_line')


def _respond(result, success_message=None):
    """把 function 层的 {status, data, message} 转成统一响应"""
    if not isinstance(result, dict):
        return APIResponse.error(message="处理失败")
    status = result.get("status")
    if status == "success":
        return APIResponse.success(data=result.get("data"), message=success_message or result.get("message") or "成功")
    if status == "not_found":
        return APIResponse.not_found_error(message=result.get("message") or "资源不存在")
    if status == "failed":
        if result.get("data") is None and "缺失参数" in str(result.get("message")):
            return APIResponse.param_error(message=result.get("message"))
        return APIResponse.error(message=result.get("message") or "操作失败")
    return APIResponse.error(message="处理失败")


@dedicated_line_bp.route('/list', methods=['POST'])
def list_lines():
    """查询专线列表（不分页，不含图片内容）"""
    try:
        data = request.json or {}
        logger.info(f"{str(g.user)}查询专线列表，条件{data}")
        return _respond(get_dedicated_line_list(data))
    except Exception as e:
        logger.error(f"查询专线列表异常: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@dedicated_line_bp.route('/detail', methods=['POST'])
def detail_line():
    """查询专线详情（含图片与互联组）"""
    try:
        data = request.json or {}
        logger.info(f"{str(g.user)}查询专线详情，条件{data}")
        return _respond(get_dedicated_line_detail(data))
    except Exception as e:
        logger.error(f"查询专线详情异常: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@dedicated_line_bp.route('/add', methods=['POST'])
def add_line():
    """新增专线"""
    try:
        data = request.json or {}
        logger.info(f"{str(g.user)}新增专线，名称{data.get('line_name')}，类型{data.get('line_type')}")
        return _respond(add_dedicated_line(data), success_message="新增成功")
    except Exception as e:
        logger.error(f"新增专线异常: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@dedicated_line_bp.route('/update', methods=['POST'])
def update_line():
    """更新专线"""
    try:
        data = request.json or {}
        logger.info(f"{str(g.user)}更新专线，id={data.get('id')}，名称{data.get('line_name')}")
        return _respond(update_dedicated_line(data), success_message="更新成功")
    except Exception as e:
        logger.error(f"更新专线异常: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@dedicated_line_bp.route('/delete', methods=['POST'])
def delete_line():
    """删除专线"""
    try:
        data = request.json or {}
        logger.info(f"{str(g.user)}删除专线，id={data.get('id')}")
        return _respond(delete_dedicated_line(data), success_message="删除成功")
    except Exception as e:
        logger.error(f"删除专线异常: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))


@dedicated_line_bp.route('/port_state', methods=['POST'])
def port_state():
    """查询互联组两端实时端口状态（取自 ports 表，不落专线表）"""
    try:
        data = request.json or {}
        logger.info(f"{str(g.user)}查询专线端口状态，互联组数{len(data.get('links') or [])}")
        return _respond(get_link_port_state(data))
    except Exception as e:
        logger.error(f"查询专线端口状态异常: {e}")
        return APIResponse.server_error(message="接口异常，异常原因:{}".format(str(e)))
