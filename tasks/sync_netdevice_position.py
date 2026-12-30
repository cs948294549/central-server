"""
CMDB（Ocean）网络设备待录入同步定时任务

功能：参考 tasks/recon_device_inventory.py 的 Ocean 入口（GET /v1/assetNetDevices），
拉取网络设备列表，按 SN 与 netops 设备台账 idc_device 比对，没有匹配的设备写入
待录入设备表 idc_device_request，等人工在页面审核后录入台账。

说明：
- 只按 SN 与 netops 的 idc_device 比对（忽略大小写）：台账没有的一律写入
  idc_device_request，不做状态过滤、机柜匹配、自动上架等预处理
- 台账已有的跳过并清理其历史待录入记录
- 待录入表已有同 SN 记录：刷新基本信息、remark、last_seen，status / source /
  first_seen / handled_by 不动，人工忽略过的设备不会被下一轮同步重新置回 pending
- 新建记录：source=cmdb，status=pending
- 字段映射：
  sn            <- sn
  device_name   <- deviceName（"#" 视为空）
  model_name    <- modelName
  inband_mgmt_ip<- manageIp（Ocean 只有管理 IP，放在带内管理 IP）
  asset_no      <- assetNumber
  vendor        <- manufacturer（Ocean 里是编码不是名称，非字符串时留空）
  oob_mgmt_ip   <- 留空（Ocean 没有带外 IP 字段）
  remark        <- idc_name / rack_name / u_position(unitNumber) / status /
                   operation_status / loopback0_ip / model_type
- Ocean 全量记录都参与比对（含 Offline / 入库 / 待报废等），状态写在 remark 里，
  是否忽略由人工在页面决定

使用方式：
1. 作为定时任务：在 config/task_config.yaml 中配置 cron
2. 单独运行：python3 tasks/sync_netdevice_position.py [--dry-run]
"""
import argparse
import logging
import sys
from pathlib import Path

import requests

# 将项目根目录添加到 Python 路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from config.config import Config
from tables.IdcDB import IdcDB

logger = logging.getLogger(__name__)


# 任务配置
TASK_CONFIG = {
    "enabled": True,          # 是否启用任务
    "batch_size": 200,        # 批量写入大小
    "ocean_page_size": 100,   # Ocean 分页大小
    "ocean_max_pages": 500,   # 分页上限，防止接口异常导致死循环
    "http_timeout": 30,       # HTTP 请求超时（秒）
    "source": "cmdb",         # idc_device_request.source 标记
}

# Ocean 接口地址（与 recon_device_inventory.py 保持一致）
OCEAN_API_BASE = "http://api-o2.vdian.net/v1"

# remark 中写入的 Ocean 位置与状态字段及顺序
REMARK_FIELDS = (
    ("idc_name", "idcName"),
    ("rack_name", "rackName"),
    ("u_position", "unitNumber"),
    ("status", "status"),
    ("operation_status", "operationStatus"),
    ("loopback0_ip", "loopback0Ip"),
    ("model_type", "modelType"),
)


def _text(value):
    """统一转成去空白的字符串，None 转空串；Ocean 用 "#" 表示占位空值"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    text = str(value).strip()
    return "" if text == "#" else text


def build_remark(item):
    """remark 文案：key=value 空格分隔"""
    parts = []
    for name, field in REMARK_FIELDS:
        value = item.get(field)
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        parts.append(f"{name}={_text(value)}")
    return " ".join(parts)


def parse_device(item):
    """
    把一条 Ocean assetNetDevices 记录转成待录入设备项
    :return: dict，SN 为空返回 None
    """
    sn = _text(item.get("sn"))
    if not sn:
        return None
    manufacturer = item.get("manufacturer")
    vendor = manufacturer.strip() if isinstance(manufacturer, str) else ""
    return {
        "sn": sn,
        "device_name": _text(item.get("deviceName")),
        "vendor": vendor,
        "model_name": _text(item.get("modelName")),
        "oob_mgmt_ip": "",
        "inband_mgmt_ip": _text(item.get("manageIp")),
        "asset_no": _text(item.get("assetNumber")),
        "source": TASK_CONFIG["source"],
        "status": _text(item.get("status")),
        "operation_status": _text(item.get("operationStatus")),
        "model_type": _text(item.get("modelType")),
        "idc_name": _text(item.get("idcName")),
        "rack_name": _text(item.get("rackName")),
        "remark": build_remark(item),
    }


def collect_devices(device_data):
    """
    把 Ocean 全量记录按 SN 去重，同 SN 多条时优先留 正常/Online 的那条
    :return: (items 列表, 无 SN 无效条数)
    """
    best = {}  # sn upper -> (active, device)
    invalid = 0
    for item in device_data:
        device = parse_device(item)
        if not device:
            invalid += 1
            continue
        active = device["status"] == "Online" or device["operation_status"] == "正常"
        key = device["sn"].upper()
        exist = best.get(key)
        if exist is None or (not exist[0] and active):
            best[key] = (active, device)
    return [entry[1] for entry in best.values()], invalid


def fetch_ocean_devices():
    """
    分页拉取 Ocean 网络设备全量列表（参考 recon_device_inventory.collect_ocean_devices）
    :return: 记录列表，失败返回 None
    """
    url = "{}/assetNetDevices".format(OCEAN_API_BASE)
    page_size = TASK_CONFIG["ocean_page_size"]
    max_pages = TASK_CONFIG["ocean_max_pages"]

    records = []
    seen_ids = set()
    for page_number in range(1, max_pages + 1):
        try:
            resp = requests.get(
                url,
                params={
                    "access-token": Config.cmdb_access_token,
                    "pageSize": page_size,
                    "pageNumber": page_number,
                },
                timeout=TASK_CONFIG["http_timeout"],
            )
            result = resp.json()
        except Exception as e:
            logger.error(f"Ocean 接口请求失败 page={page_number}: {e}")
            return None

        if not result.get("status", {}).get("success"):
            logger.error(f"Ocean 接口返回失败 page={page_number}: {result.get('status')}")
            return None

        data = result.get("data") or {}
        items = data.get("list") or []
        total_pages = data.get("totalPages") or 0
        for item in items:
            key = str(item.get("id", ""))
            if key and key in seen_ids:
                continue
            seen_ids.add(key)
            records.append(item)

        if len(items) < page_size or page_number >= total_pages:
            break

    logger.info(f"Ocean 网络设备拉取完成：共 {len(records)} 条")
    return records


def list_split(items, n):
    """将列表分割成每n个元素一组"""
    return [items[i:i + n] for i in range(0, len(items), n)]


def sync(device_data, dry_run=False):
    """
    把 Ocean 网络设备按 SN 比对台账，未匹配的写入待录入设备表

    :param device_data: fetch_ocean_devices 返回的原始记录列表
    :param dry_run: 只比对不写库
    :return: 执行结果 dict
    """
    result = {
        "total": 0,       # 有效网络设备数（去重后）
        "invalid": 0,     # SN 为空被跳过的条数
        "existed": 0,     # 台账已有（无需待录入）的设备数
        "inserted": 0,    # 新增待录入记录数
        "updated": 0,     # 刷新已有待录入记录数
        "removed": 0,     # 台账已有、清理掉的历史待录入记录数
        "failed": 0,      # 失败批次数
    }

    if not isinstance(device_data, list) or not device_data:
        logger.warning("没有 Ocean 网络设备数据，跳过同步")
        return result

    devices, invalid = collect_devices(device_data)
    result["total"] = len(devices)
    result["invalid"] = invalid
    logger.info(f"从 {len(device_data)} 条 Ocean 记录中解析出 {len(devices)} 台网络设备"
                + (f"，SN 为空跳过 {invalid} 条" if invalid else ""))
    if not devices:
        return result

    device_index = IdcDB().get_device_sn_index()
    if device_index == "failed":
        logger.error("读取设备台账 SN 失败，中止同步")
        result["failed"] = 1
        return result
    device_sns = {str(sn).strip().upper() for sn in device_index.keys()}

    request_index_raw = IdcDB().get_request_sn_index()
    if request_index_raw == "failed":
        logger.error("读取待录入设备失败，中止同步")
        result["failed"] = 1
        return result
    request_index = {str(sn).strip().upper(): info for sn, info in request_index_raw.items()}

    to_insert = []
    to_update = []
    to_remove = []
    for device in devices:
        key = device["sn"].upper()
        if key in device_sns:
            result["existed"] += 1
            req = request_index.get(key)
            if req:
                to_remove.append(req["request_id"])
            continue
        req = request_index.get(key)
        if req:
            item = dict(device)
            item["request_id"] = req["request_id"]
            to_update.append(item)
        else:
            to_insert.append(device)

    logger.info(f"比对完成：台账已有 {result['existed']}（清理历史请求 {len(to_remove)}），"
                f"新增 {len(to_insert)}，刷新 {len(to_update)}")

    if dry_run:
        for item in to_insert:
            logger.info(f"[dry-run] 待新增: {item['sn']} {item['device_name']} | {item['remark']}")
        for item in to_update:
            logger.info(f"[dry-run] 待刷新: {item['sn']} {item['device_name']} | {item['remark']}")
        if to_remove:
            logger.info(f"[dry-run] 待删除台账已有设备的历史待录入记录: {len(to_remove)} 条")
        return result

    # 新增
    for i, batch in enumerate(list_split(to_insert, TASK_CONFIG["batch_size"]), 1):
        try:
            rows = IdcDB().insert_requests_batch(batch)
            if rows == "failed":
                result["failed"] += 1
                logger.error(f"新增批次 {i}: 写入待录入记录失败")
            else:
                result["inserted"] += len(batch)
                logger.info(f"新增批次 {i}: 写入待录入记录 {len(batch)} 条")
        except Exception as e:
            result["failed"] += 1
            logger.error(f"新增批次 {i}: 写入待录入记录异常 - {e}")

    # 刷新已有记录
    for i, batch in enumerate(list_split(to_update, TASK_CONFIG["batch_size"]), 1):
        try:
            rows = IdcDB().update_requests_scan_batch(batch)
            if rows == "failed":
                result["failed"] += 1
                logger.error(f"刷新批次 {i}: 刷新待录入记录失败")
            else:
                result["updated"] += len(batch)
                logger.info(f"刷新批次 {i}: 刷新待录入记录 {len(batch)} 条")
        except Exception as e:
            result["failed"] += 1
            logger.error(f"刷新批次 {i}: 刷新待录入记录异常 - {e}")

    # 台账已有 SN 的历史待录入记录直接删掉
    if to_remove:
        try:
            removed = IdcDB().delete_requests_by_ids(to_remove)
            if removed == "failed":
                logger.error("删除台账已有设备的历史待录入记录失败")
            elif removed:
                result["removed"] = removed
                logger.info(f"设备已在台账，删除历史待录入记录 {removed} 条")
        except Exception as e:
            logger.error(f"删除历史待录入记录异常: {e}")

    logger.info("Ocean 网络设备待录入同步完成 - "
                f"有效: {result['total']}, 台账已有: {result['existed']}, "
                f"新增: {result['inserted']}, 刷新: {result['updated']}, "
                f"删除历史: {result['removed']}, 失败批次: {result['failed']}")
    return result


def run(dry_run=False):
    """
    主执行函数 - 拉 Ocean 网络设备全量列表后按 SN 与台账比对，
    台账没有的写入待录入设备表
    """
    if not TASK_CONFIG["enabled"]:
        logger.info("Ocean 网络设备待录入同步任务已禁用")
        return

    logger.info("开始执行 Ocean 网络设备待录入同步任务" + ("（dry-run，不写库）" if dry_run else ""))

    device_data = fetch_ocean_devices()
    if device_data is None:
        logger.error("读取 Ocean 网络设备列表失败")
        raise RuntimeError("读取 Ocean 网络设备列表失败")

    return sync(device_data, dry_run=dry_run)


def main():
    parser = argparse.ArgumentParser(description="拉取 Ocean 网络设备，按 SN 比对台账，未匹配写入待录入设备表")
    parser.add_argument("--dry-run", action="store_true", help="只比对不写库")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler('logs/sync_cmdb_device_requests.log')
        ]
    )

    logger.info("=" * 60)
    logger.info("手动触发 Ocean 网络设备待录入同步任务")
    logger.info("=" * 60)

    try:
        run(dry_run=args.dry_run)
        logger.info("=" * 60)
        logger.info("任务执行成功")
        logger.info("=" * 60)
    except KeyboardInterrupt:
        logger.info("\n任务被用户中断")
        sys.exit(0)
    except Exception as e:
        logger.error(f"任务执行失败: {e}", exc_info=True)
        logger.info("=" * 60)
        sys.exit(1)


if __name__ == "__main__":
    main()
