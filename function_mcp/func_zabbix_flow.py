"""
MCP 封装：Zabbix 端口 in/out 流量查询。

底层复用 function_collector.func_zabbix.query_port_traffic，
这里只做三件事：
1. 时间参数统一用北京时间字符串（与 query_flow_traffic 保持一致），转成秒级时间戳；
2. 把原始采样点裁成 Top 峰值 + 均值，避免几十上百个点把工具返回撑爆；
3. 按 in/out 两个方向给出 峰值 / 均值 / 折算字节数。
"""
import json
from datetime import datetime, timedelta, timezone

from function_collector.func_zabbix import query_port_traffic, query_item

SHANGHAI = timezone(timedelta(hours=8))

DEFAULT_LAST_MINUTES = 60
DEFAULT_TOP_N = 10


def local_ts(value, field_name):
    """北京时间字符串 / 时间戳 -> 秒级时间戳。不传返回 None。

    支持 "2026-12-09 04:00"、"2026-12-09T04:00:00"，也兼容直接传秒级时间戳。
    """
    if value in (None, ""):
        return None
    text = str(value).strip()
    if text.isdigit():  # 秒级时间戳
        return int(text)
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=SHANGHAI)
    return int(dt.timestamp())


def to_local(ts):
    """秒级时间戳 -> 北京时间字符串，仅用于展示。"""
    return datetime.fromtimestamp(ts, SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")


def format_points(points):
    """原始采样点 -> 可展示列表（时间、值、history/trend）。"""
    return [
        {"time": to_local(p["clock"]), "value": round(p["value"], 1), "type": p.get("type")}
        for p in points
    ]


def summarize(points, top_n):
    """把采样点裁成汇总信息：峰值、均值、Top N 峰值点。"""
    if not points:
        return {"count": 0, "max_bps": 0, "avg_bps": 0, "max_time": None, "top": []}
    values = [p["value"] for p in points]
    peak = max(points, key=lambda p: p["value"])
    top = sorted(points, key=lambda p: p["value"], reverse=True)[:top_n]
    return {
        "count": len(points),
        "max_bps": round(max(values), 1),
        "avg_bps": round(sum(values) / len(values), 1),
        "max_time": to_local(peak["clock"]),
        "top": [
            {
                "time": to_local(p["clock"]),
                "bps": round(p["value"], 1),
                "mbps": round(p["value"] / 1e6, 1),
                "type": p.get("type"),
            }
            for p in top
        ],
    }


def summarize_item(points, top_n):
    """单监控项采样点汇总：峰值、均值、Top N 峰值点（值单位以监控项为准）。"""
    if not points:
        return {"count": 0, "max": 0, "avg": 0, "max_time": None, "top": []}
    values = [p["value"] for p in points]
    peak = max(points, key=lambda p: p["value"])
    top = sorted(points, key=lambda p: p["value"], reverse=True)[:top_n]
    return {
        "count": len(points),
        "max": round(max(values), 1),
        "avg": round(sum(values) / len(values), 1),
        "max_time": to_local(peak["clock"]),
        "top": [
            {
                "time": to_local(p["clock"]),
                "value": round(p["value"], 1),
                "type": p.get("type"),
            }
            for p in top
        ],
    }


def _resolve_window(last_minutes, start_time, end_time):
    """解析查询时间窗，返回 (ts_from, ts_till)。"""
    ts_from = local_ts(start_time, "start_time")
    ts_till = local_ts(end_time, "end_time")
    if ts_from is None:
        minutes = last_minutes or DEFAULT_LAST_MINUTES
        ts_till = ts_till or int(datetime.now(timezone.utc).timestamp())
        ts_from = ts_till - minutes * 60
    elif ts_till is None:
        ts_till = int(datetime.now(timezone.utc).timestamp())
    return ts_from, ts_till


def query_zabbix_port_traffic(host, port_id=None, item_key=None, last_minutes=None,
                              start_time=None, end_time=None, top_n=None, raw=False):
    """
    查询某台设备某个端口在指定时间段的 in/out 流量（数据来自 Zabbix SNMP 计数）；
    或者传 item_key 查询该设备上的任意单个监控项（如自定义监控项 current_bps.eth1_47）。

    :param host: 设备名（Zabbix 中的 host），可通过 search_device_list 或 get_zabbix_host 确认
    :param port_id: 接口索引，如 436231168（Zabbix 监控项 net.if.in[<port_id>] 里的编号），与 item_key 二选一
    :param item_key: 监控项 key，如 current_bps.eth1_47，按 key 精确匹配，与 port_id 二选一
    :param last_minutes: 查最近 N 分钟，默认 60；传了 start_time 时忽略
    :param start_time: 起始时间，北京时间，如 2026-12-09 04:00
    :param end_time: 结束时间，北京时间，格式同 start_time；不传默认当前
    :param top_n: 返回前 N 个峰值点，默认 10
    :param raw: 为 True 时额外返回该时间段内全部原始采样点（points 字段），默认 False 只返回摘要
    :return: JSON 文本
    """
    try:
        if not host:
            raise ValueError("缺失参数 host（设备名）")
        has_port = port_id not in (None, "")
        has_item = item_key not in (None, "")
        if has_port and has_item:
            raise ValueError("port_id 和 item_key 只能传一个")
        if not has_port and not has_item:
            raise ValueError("缺失参数 port_id（接口索引）或 item_key（监控项 key）")

        if top_n is None:
            top_n = DEFAULT_TOP_N

        ts_from, ts_till = _resolve_window(last_minutes, start_time, end_time)

        if has_item:
            raw_resp = query_item(host=host, item_key=item_key,
                                  start_time=ts_from, end_time=ts_till)
            series = summarize_item(raw_resp["points"], top_n)
            series["itemid"] = raw_resp["itemid"]
            if raw:
                series["points"] = format_points(raw_resp["points"])
            data = {
                "host": raw_resp["host"],
                "item_key": raw_resp["item_key"],
                "start_time": to_local(raw_resp["start_time"]),
                "end_time": to_local(raw_resp["end_time"]),
                "window_minutes": round((raw_resp["end_time"] - raw_resp["start_time"]) / 60, 1),
                "series": series,
            }
            return json.dumps({"code": 0, "msg": "查询成功", "data": data}, ensure_ascii=False)

        raw_resp = query_port_traffic(host=host, port_id=port_id,
                                      start_time=ts_from, end_time=ts_till)
    except ValueError as e:
        return json.dumps({"code": -1, "msg": str(e), "data": None}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"code": -1, "msg": f"查询端口流量失败: {type(e).__name__}: {e}",
                           "data": None}, ensure_ascii=False)

    data = {
        "host": raw_resp["host"],
        "port_id": raw_resp["port_id"],
        "start_time": to_local(raw_resp["start_time"]),
        "end_time": to_local(raw_resp["end_time"]),
        "window_minutes": round((raw_resp["end_time"] - raw_resp["start_time"]) / 60, 1),
    }
    for direction in ("in", "out"):
        block = raw_resp["net_if_{}".format(direction)]
        summary = summarize(block["points"], top_n)
        summary["itemid"] = block["itemid"]
        # 用均值折算整个时间段的字节数，便于和 esflow 的字节数对照
        summary["total_bytes_est"] = int(summary["avg_bps"] * (raw_resp["end_time"] - raw_resp["start_time"]) / 8)
        if raw:
            summary["points"] = format_points(block["points"])
        data["net_if_{}".format(direction)] = summary

    return json.dumps({"code": 0, "msg": "查询成功", "data": data}, ensure_ascii=False)

if __name__ == '__main__':
    # print(query_zabbix_port_traffic(host="rsw1_mdu1_prod_dc07_m01", port_id="369098752"))
    print(query_zabbix_port_traffic(host="dc07-95th-quota", item_key="current_bps.eth1_47"))