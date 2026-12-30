"""
SABase 服务器信息同步定时任务

功能：调用 SABase 对外接口（GET /operations/api/v1/servers，需要 servers:read），
分页拉取服务器基本信息与 U 位位置，按 SN 直接同步到 netops 库的设备台账 idc_device。

说明：
- 数据来源为 SABase 接口，不直连 SABase 库；IdcDB 只读写 netops.idc_device /
  idc_cabinet / idc_device_model
- 机柜映射：netops 的 idc_cabinet.cabinet_no 与接口返回的 rack_name 对齐，
  直接用 rack_name 精确匹配 cabinet_no 生成 {rack_name: netops 机柜} 字典
  - 没命中的 rack_name 会在日志里打印，在 netops 补建机柜
    （cabinet_no 填 SABase 的 rack_name）即可自动命中
- U 数（u_height）：接口返回的 servers.u_height 存在记错的情况，可在
  U_HEIGHT_OVERRIDE_BY_SN / U_HEIGHT_OVERRIDE_BY_MODEL 手工覆盖
- 写入规则（以 SN 比对 idc_device）：
  - 台账没有：新增设备（device_name 取 SN，is_company_asset=1，型号按 u_height 取
    "服务器-{n}U"，没有则新建）
  - 台账已有：刷新基本信息、位置、型号、remark，device_name 保留人工维护的值
  - 位置：机柜映射命中且 u_position > 0 时置 2=上架 并写入机房/模块/机柜/
    start_u=u_position、end_u=u_position+u_height-1；未命中或无 U 位时 0=空闲，位置清空
  - 仓库 / 库房类模块（module_code 含 CK 或模块名含 仓库 / 库房）：不上架、不挂机柜，
    只绑定机房模块（room_id / module_id），start_u / end_u 为空
- remark 固定写入：idc_name / rack_name / is_active / u_position / u_height
- 接口只返回授权范围内启用且有 OS IP 的服务器，是否在用看 remark 的 is_active

使用方式：
1. 作为定时任务：在 config/task_config.yaml 中配置 cron
2. 单独运行：python3 tasks/sync_sabase_position.py [--dry-run]
"""
import argparse
import logging
import sys
from collections import defaultdict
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
    "enabled": True,      # 是否启用任务
    "batch_size": 500,    # 批量写入大小
    "page_size": 500,     # SABase 接口分页大小（接口上限 500）
    "max_pages": 500,     # 分页上限，防止接口异常导致死循环
    "http_timeout": 60,   # HTTP 请求超时（秒）
}

# SABase 接口地址
SABASE_API_BASE = "https://sabase.vdian.net/operations/api/v1"

# remark 中固定写入的位置字段及顺序
REMARK_FIELDS = ("idc_name", "rack_name", "is_active", "u_position", "u_height")

# 设备实际 U 数优先级：SN 修正 > 型号修正（本字典）> 接口返回的 u_height
# 接口返回的 servers.u_height 存在记错的情况，可在下面字典里按 SN 或型号手工覆盖
U_HEIGHT_OVERRIDE_BY_SN = {
}
U_HEIGHT_OVERRIDE_BY_MODEL = {
}

# 设备状态：2=上架，0=空闲
DEVICE_STATUS_MOUNTED = 2
DEVICE_STATUS_IDLE = 0


def _text(value):
    """统一转成去空白的字符串，None 转空串"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value).strip()


def _to_int(value, default=None):
    """转整数，空串/None/非法值返回 default"""
    if value is None or value == "":
        return default
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _is_active(item):
    """is_active 为真（1/True/'1'/'true'）时返回 True"""
    value = item.get("is_active")
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in ("1", "true", "yes", "y")


def _remark_value(item, field):
    """remark 取值：布尔转 1/0，浮点整数 1.0 转 1，避免文案里出现 True/1.0"""
    value = item.get(field)
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return _text(value)


def build_remark(item, u_height=None):
    """remark 文案：idc_name=... rack_name=... is_active=... u_position=... u_height=...
    u_height 传修正后的值，避免 remark 里仍是 sa_info 的错误高度"""
    parts = []
    for field in REMARK_FIELDS:
        if field == "u_height" and u_height is not None:
            parts.append(f"{field}={u_height}")
        else:
            parts.append(f"{field}={_remark_value(item, field)}")
    return " ".join(parts)


def resolve_u_height(item, sn, model_name):
    """
    取设备占用 U 数：SN 修正 > 型号修正 > 接口返回的 u_height，
    都没有或非法值回落 1
    """
    for override in (U_HEIGHT_OVERRIDE_BY_SN.get(sn),
                     U_HEIGHT_OVERRIDE_BY_MODEL.get(model_name)):
        if override and override > 0:
            return int(override)
    u_height = _to_int(item.get("u_height"), 1)
    return u_height if u_height and u_height > 0 else 1


def fetch_sabase_servers():
    """
    分页拉取 SABase 授权范围内的服务器资产列表（GET /servers，需要 servers:read）
    :return: 记录列表，失败返回 None
    """
    token = getattr(Config, "sabase_token", "")
    if not token:
        logger.error("未配置 Config.sabase_token，无法调用 SABase 接口")
        return None

    url = "{}/servers".format(SABASE_API_BASE)
    page_size = TASK_CONFIG["page_size"]
    max_pages = TASK_CONFIG["max_pages"]
    headers = {"Authorization": "Bearer {}".format(token)}

    records = []
    seen_ids = set()
    page = 1
    while page <= max_pages:
        try:
            resp = requests.get(
                url,
                headers=headers,
                params={"page": page, "limit": page_size},
                timeout=TASK_CONFIG["http_timeout"],
            )
        except Exception as e:
            logger.error(f"SABase 接口请求失败 page={page}: {e}")
            return None

        if resp.status_code == 401:
            logger.error("SABase 接口返回 401：Token 无效、已停用、已过期或被吊销")
            return None
        if resp.status_code == 403:
            logger.error(f"SABase 接口返回 403：{resp.text[:200]}")
            return None
        if resp.status_code != 200:
            logger.error(f"SABase 接口返回 HTTP {resp.status_code}: {resp.text[:200]}")
            return None

        try:
            result = resp.json()
        except ValueError:
            logger.error(f"SABase 接口返回非 JSON 响应 page={page}: {resp.text[:200]}")
            return None

        if result.get("status") != "success":
            logger.error(f"SABase 接口返回失败 page={page}: {result.get('message', result)}")
            return None

        items = result.get("data") or []
        for item in items:
            key = str(item.get("id", ""))
            if key and key in seen_ids:
                continue
            seen_ids.add(key)
            records.append(item)

        meta = result.get("meta") or {}
        if not meta.get("has_next") or not items:
            break
        page += 1

    logger.info(f"SABase 服务器资产拉取完成：共 {len(records)} 条")
    return records


def parse_server(item):
    """
    把一条 SABase /servers 记录转成同步用的设备项
    :return: dict，SN 为空返回 None
    """
    sn = _text(item.get("serial_number"))
    if not sn:
        return None
    raw_model_name = _text(item.get("model_name"))
    u_height = resolve_u_height(item, sn, raw_model_name)
    model_name = raw_model_name or ("服务器-%dU" % u_height)
    return {
        "sn": sn,
        "device_name": sn,  # sa_info 没有 sysname，先用 SN 占位
        "oob_mgmt_ip": _text(item.get("oob_ip")),
        "inband_mgmt_ip": _text(item.get("os_ip")),
        "asset_no": _text(item.get("asset_number")),
        "model_name": model_name,
        "vendor": _text(item.get("vendor")),
        "idc_name": _text(item.get("idc_name")),
        "rack_name": _text(item.get("rack_name")),
        "u_position": _to_int(item.get("u_position"), 0),
        "u_height": u_height,
        "is_active": _is_active(item),
        "remark": build_remark(item, u_height),
    }


def collect_servers(server_data):
    """
    把 servers 全量数据按 SN 去重，同 SN 多条时优先留 is_active 的那条
    :return: (items 列表, 无效条数)
    """
    best = {}  # sn -> (active, server)
    invalid = 0
    for item in server_data:
        server = parse_server(item)
        if not server:
            invalid += 1
            continue
        active = server["is_active"]
        exist = best.get(server["sn"])
        if exist is None or (not exist[0] and active):
            best[server["sn"]] = (active, server)
    return [entry[1] for entry in best.values()], invalid


# ==================== 机柜映射 ====================

# SABase rack_name -> netops 机柜编号（cabinet_no）的人工别名映射
# 命名无法对齐、又不方便改名的机柜写在这里，方便排查时一眼看到
RACK_NAME_ALIASES = {
    # DC05 仓库：netops 里 cabinet_no=CK.DC05，cabinet_name 随 Ocean 叫 "仓库(3A1-K02)"
    "DC05-腾讯云-顺义机房-仓库": "CK.DC05",
}


def build_rack_mapping(cabinets, servers):
    """
    生成 sa_info rack_name -> netops 机柜 的转换字典

    匹配顺序：
    1. RACK_NAME_ALIASES 人工别名映射到 cabinet_no
    2. netops 的 idc_cabinet.cabinet_no 与 sa_info 的 rack_name 精确匹配（如
       "E017.2F-4D.DC07"、"R10-1-101.DC19"）
    3. 未命中时再按 cabinet_name 匹配一次，兼容新建机柜时把 rack_name 填在名称、编号另起的写法

    :param cabinets: IdcDB.get_cabinet_list 返回的 netops 机柜列表
    :param servers: collect_servers 解析出的服务器列表
    :return: (rack_to_cabinet {rack_name: cabinet}, unmatched [rack_name])
    """
    by_no = defaultdict(list)
    by_name = defaultdict(list)
    for cabinet in cabinets:
        by_no[str(cabinet.get("cabinet_no") or "").strip().upper()].append(cabinet)
        by_name[str(cabinet.get("cabinet_name") or "").strip().upper()].append(cabinet)
    aliases = {str(k).strip().upper(): str(v).strip().upper()
               for k, v in RACK_NAME_ALIASES.items()}

    rack_to_cabinet = {}
    unmatched = set()
    for server in servers:
        rack_name = server["rack_name"]
        if not rack_name or rack_name in rack_to_cabinet:
            continue
        key = rack_name.strip().upper()
        alias_no = aliases.get(key)
        if alias_no:
            hits = by_no.get(alias_no, [])
        else:
            hits = by_no.get(key, [])
        if len(hits) != 1:
            hits = by_name.get(key, [])
        if len(hits) == 1:
            rack_to_cabinet[rack_name] = hits[0]
        else:
            unmatched.add(rack_name)
    return rack_to_cabinet, sorted(unmatched)


def is_warehouse_module(module_code, module_name=""):
    """仓库 / 库房类模块：编码含 CK 或名称含 仓库 / 库房"""
    return "CK" in str(module_code or "").upper() or "仓库" in str(module_name or "") \
        or "库房" in str(module_name or "")


def resolve_placement(server, rack_to_cabinet):
    """
    计算设备的机柜与 U 位
    仓库 / 库房类模块的设备不上架、不挂机柜，只绑定机房模块
    :return: (placement dict 或 None, 未上架原因)
    """
    cabinet = rack_to_cabinet.get(server["rack_name"])
    if not cabinet:
        return None, "rack_unmatched"
    if is_warehouse_module(cabinet.get("module_code"), cabinet.get("module_name")):
        return {
            "status": DEVICE_STATUS_IDLE,
            "room_id": cabinet["room_id"],
            "module_id": cabinet["module_id"],
            "cabinet_id": None,
            "start_u": None,
            "end_u": None,
            "warehouse": True,
        }, ""
    start_u = server["u_position"]
    if not start_u or start_u < 1:
        return None, "no_position"
    end_u = start_u + server["u_height"] - 1
    cabinet_u_height = _to_int(cabinet.get("u_height"), 0) or 0
    if cabinet_u_height and end_u > cabinet_u_height:
        return None, "out_of_range"
    return {
        "status": DEVICE_STATUS_MOUNTED,
        "room_id": cabinet["room_id"],
        "module_id": cabinet["module_id"],
        "cabinet_id": cabinet["cabinet_id"],
        "start_u": start_u,
        "end_u": end_u,
    }, ""


def list_split(items, n):
    """将列表分割成每n个元素一组"""
    return [items[i:i + n] for i in range(0, len(items), n)]


def sync(server_data, dry_run=False):
    """
    把 SABase 服务器数据同步到 netops idc_device

    :param server_data: fetch_sabase_servers 返回的 dict 列表
    :param dry_run: 只比对不写库
    :return: 执行结果 dict
    """
    result = {
        "total": 0,        # servers 解析出的有效服务器数（按 SN 去重后）
        "invalid": 0,      # SN 为空被跳过的条数
        "inserted": 0,     # 新增设备数
        "updated": 0,      # 刷新设备数
        "placed": 0,       # 上架设备数
        "warehouse": 0,    # 库房设备数（不上架，只绑定机房模块）
        "unplaced": 0,     # 未上架设备数
        "deleted": 0,      # 同步前删除的服务器类型历史设备数
        "failed": 0,       # 写入失败的批次数
    }

    if not isinstance(server_data, list) or not server_data:
        logger.warning("没有 SABase 服务器数据，跳过同步")
        return result

    servers, invalid = collect_servers(server_data)
    result["total"] = len(servers)
    result["invalid"] = invalid
    logger.info(f"从 {len(server_data)} 条 servers 记录中解析出 {len(servers)} 台服务器"
                + (f"，SN 为空跳过 {invalid} 条" if invalid else ""))
    if not servers:
        return result

    # 0. 同步前删除台账中所有服务器类型的历史设备（device_type=server），
    #    避免接口不再返回的旧记录残留在台账里；网络设备不受影响
    if not dry_run:
        deleted = IdcDB().delete_devices_by_type("server")
        if deleted == "failed":
            logger.error("删除服务器类型历史设备失败，中止同步")
            result["failed"] = 1
            return result
        result["deleted"] = deleted
        logger.info(f"同步前已删除服务器类型历史设备 {deleted} 条")
    else:
        logger.info("[dry-run] 同步前将删除台账中所有 device_type=server 的设备")

    # 1. 读取 netops 机柜，生成 netops 机柜 -> sa_info 机柜位置 的转换字典
    cabinets = IdcDB().get_cabinet_list()
    if cabinets == "failed":
        logger.error("读取 netops 机柜列表失败，中止同步")
        result["failed"] = 1
        return result

    rack_to_cabinet, unmatched = build_rack_mapping(cabinets, servers)
    logger.info(f"机柜映射完成：sa_info 机柜命中 {len(rack_to_cabinet)} 个，"
                f"未命中机柜 {len(unmatched)} 个")
    if unmatched:
        rack_counts = defaultdict(int)
        for s in servers:
            if s["rack_name"] in unmatched or not s["rack_name"]:
                rack_counts[s["rack_name"]] += 1
        for rack_name in unmatched:
            logger.warning(f"sa_info 机柜未命中 netops 机柜（{rack_counts.get(rack_name, 0)} 台）: {rack_name}")
        logger.warning("以上机柜需在 netops 补建机柜（cabinet_no 填 sa_info 的 rack_name）")

    # 2. 计算每台设备的型号与位置
    device_index = IdcDB().get_device_sn_index()
    if device_index == "failed":
        logger.error("读取设备台账失败，中止同步")
        result["failed"] = 1
        return result

    model_cache = {}
    to_insert = []
    to_update = []
    unplaced_reason = defaultdict(int)
    warehouse_count = 0
    for server in servers:
        model_name = server["model_name"]
        u_height = server["u_height"]
        model_id = model_cache.get(model_name)
        if model_id is None and not dry_run:
            # 配置表型号已在上一步同步进 idc_device_model，这里直接命中；
            # servers 里有但配置表没有的型号，按 servers 的 u_height 现场新建
            model_id = IdcDB().get_server_model_id(model_name, u_height, create=True)
            if model_id == "failed":
                logger.error(f"获取/新建服务器型号 {model_name} 失败，中止同步")
                result["failed"] = 1
                return result
            model_cache[model_name] = model_id

        item = {
            "sn": server["sn"],
            "device_name": server["device_name"],
            "oob_mgmt_ip": server["oob_mgmt_ip"],
            "inband_mgmt_ip": server["inband_mgmt_ip"],
            "asset_no": server["asset_no"],
            "is_company_asset": 1,
            "model_id": model_id,
            "remark": server["remark"],
            "status": DEVICE_STATUS_IDLE,
            "room_id": None,
            "module_id": None,
            "cabinet_id": None,
            "start_u": None,
            "end_u": None,
        }
        placement, reason = resolve_placement(server, rack_to_cabinet)
        if placement:
            is_warehouse = placement.pop("warehouse", False)
            item.update(placement)
            if is_warehouse:
                warehouse_count += 1
        else:
            unplaced_reason[reason] += 1

        exist = device_index.get(server["sn"])
        if exist:
            item["device_id"] = exist["device_id"]
            # 已有设备不改 device_name，顶掉时要带上原值，否则 NOT NULL 写入空串
            item["device_name"] = exist.get("device_name") or server["device_name"]
            to_update.append(item)
        else:
            item["device_id"] = None
            to_insert.append(item)

    result["placed"] = len(servers) - sum(unplaced_reason.values()) - warehouse_count
    result["warehouse"] = warehouse_count
    result["unplaced"] = sum(unplaced_reason.values())
    logger.info(f"比对完成：新增 {len(to_insert)}，刷新 {len(to_update)}，"
                f"上架 {result['placed']}，库房 {result['warehouse']}，未上架 {result['unplaced']}"
                + (f"（原因: {dict(unplaced_reason)}）" if unplaced_reason else ""))

    if dry_run:
        for item in to_insert:
            logger.info(f"[dry-run] 待新增: {item['sn']} status={item['status']} "
                        f"cabinet_id={item['cabinet_id']} U{item['start_u']}-{item['end_u']} | {item['remark']}")
        for item in to_update:
            logger.info(f"[dry-run] 待刷新: {item['sn']} status={item['status']} "
                        f"cabinet_id={item['cabinet_id']} U{item['start_u']}-{item['end_u']} | {item['remark']}")
        return result

    # 3. 写入设备台账：新增与刷新各切成 batch_size 一批，每批一条多值 upsert 语句
    for label, items, counter in (("新增", to_insert, "inserted"), ("刷新", to_update, "updated")):
        for i, batch in enumerate(list_split(items, TASK_CONFIG["batch_size"]), 1):
            try:
                rows = IdcDB().upsert_devices_batch(batch)
                if rows == "failed":
                    result["failed"] += 1
                    logger.error(f"{label}批次 {i}: 写入设备失败")
                else:
                    result[counter] += len(batch)
                    logger.info(f"{label}批次 {i}: 写入设备 {len(batch)} 条")
            except Exception as e:
                result["failed"] += 1
                logger.error(f"{label}批次 {i}: 写入设备异常 - {e}")

    logger.info("SABase 服务器位置同步完成 - "
                f"有效: {result['total']}, 删除历史: {result['deleted']}, "
                f"新增: {result['inserted']}, 刷新: {result['updated']}, "
                f"上架: {result['placed']}, 库房: {result['warehouse']}, "
                f"未上架: {result['unplaced']}, 失败批次: {result['failed']}")
    return result


def run(dry_run=False):
    """
    主执行函数 - 读 SABase servers 全表后同步到 netops 设备台账

    执行流程：
    1. 调用 SABase /servers 接口拉取授权范围内的服务器（基本信息 + U 位位置）
    2. 读 netops 机柜，生成 netops 机柜 -> SABase 机柜位置 的转换字典
    3. 按 SN 与 netops idc_device 比对并写入
    """
    if not TASK_CONFIG["enabled"]:
        logger.info("SABase 服务器位置同步任务已禁用")
        return

    logger.info("开始执行 SABase 服务器位置同步任务" + ("（dry-run，不写库）" if dry_run else ""))

    server_data = fetch_sabase_servers()
    if server_data is None:
        logger.error("读取 SABase 服务器资产列表失败")
        raise RuntimeError("读取 SABase 服务器资产列表失败")

    return sync(server_data, dry_run=dry_run)


def main():
    parser = argparse.ArgumentParser(description="同步 SABase servers 基本信息与 U 位到设备台账")
    parser.add_argument("--dry-run", action="store_true", help="只比对不写库")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler('logs/sync_sabase_position.log')
        ]
    )

    logger.info("=" * 60)
    logger.info("手动触发 SABase 服务器位置同步任务")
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
