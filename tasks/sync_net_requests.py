"""
网段登记请求同步定时任务

功能：把采集到的网关换算成网段，与 IPAM 网段表(ipam_net)精确比对，
缺失的网段写入请求表(ipam_net_request)，等人工在页面上审核登记。

说明：
- 数据源是 CollectDB.getfulltextDeviceGates，它在 gates 的基础上 join 了
  ports / devices，能一并拿到设备名、接口名、接口描述、接口状态，便于人工确认来源
- 请求表是采集结果的镜像而非台账：网段还在就刷新 last_seen，gates 里已经没有
  的网段（接口删了/地址换了）请求直接删除，忽略标记也一起删。
  因此 ignored 只对持续存在的网段有意义，这正是标记要表达的意思
- 比对口径是「网络地址 + 前缀长度」精确匹配：10.1.0.0/16 已登记时
  10.1.1.0/24 仍会提请求，父网段包含关系不做判定
- 同一网段被多台设备持有时（VRRP 对、跨设备同网段）只留一条来源，
  优先取接口 up 的那条，这些字段仅用于确认来源，不做完整来源清单
- 重复采集走 upsert，只刷新采集类字段与 last_seen，status / remark 不动，
  所以人工忽略过的网段不会被下一轮采集重新置回 pending
- 网段已经在 ipam_net 里的，接口 up 的删除对应请求（人工从别处登记的情况）；
  接口 down 的可能是废弃地址需要回收，不删请求而是写入/刷新为「待回收(reclaim)」，
  等人工在页面上确认后回收（删除 ipam_net 记录）
- 只处理 IPv4，IPv6 在 gates_ipv6 另一张表，本任务不碰

使用方式：
1. 作为定时任务：在 config/task_config.yaml 中配置 cron
2. 单独运行：python3 tasks/sync_net_requests.py [--dry-run]
"""
import argparse
import logging
import sys
from pathlib import Path

# 将项目根目录添加到 Python 路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from tables.CollectDB import CollectDB
from tables.IpamDB import IpamDB
from utils.ipaddr import (decimalism2ip, getstartend, ip2decimalism,
                          length2netmask, netmask2length)

logger = logging.getLogger(__name__)


# 任务配置
TASK_CONFIG = {
    "enabled": True,        # 是否启用任务
    "batch_size": 200,      # 批量写入大小
    # 接口地址每半小时采一遍，一轮没采到就说明网段不在了；
    # 留一轮余量设 45 分钟，避免采集偶发延迟把还在的网段误删
    "stale_minutes": 45,
}

# 前缀长度下限：/31 是设备互联点对点、/32 是环回，登记成网段没有意义
MIN_PREFIX_LEN = 31

# 跳过的保留地址段：本地环回、链路本地、本网络、组播，属于采集噪音
SKIP_PREFIXES = [
    ("127.0.0.0", 8),      # 本地环回
    ("169.254.0.0", 16),   # 链路本地
    ("0.0.0.0", 8),        # 本网络
    ("224.0.0.0", 4),      # 组播
]

# ports.oper_statu 为 1 表示接口 up，同一网段多来源时优先取 up 的那条
PORT_STATUS_UP = "1"
# ports.oper_statu 为 2 表示接口 down；网段已登记但接口 down 视为待回收
PORT_STATUS_DOWN = "2"


def _parse_skip_prefixes(prefixes):
    """把跳过名单预解析成 (网络地址整型, 掩码整型) 对，避免每条网关重复换算"""
    parsed = []
    for net, prefix_len in prefixes:
        mask_int = (0xFFFFFFFF << (32 - prefix_len)) & 0xFFFFFFFF
        parsed.append((ip2decimalism(net) & mask_int, mask_int))
    return parsed


_SKIP_PREFIXES = _parse_skip_prefixes(SKIP_PREFIXES)


def is_skipped(start_int, prefix_len):
    """
    判断网段是否属于不登记的范围
    :param start_int: 网络地址整型
    :param prefix_len: 前缀长度
    :return: True 表示跳过
    """
    if prefix_len >= MIN_PREFIX_LEN:
        return True
    return any(start_int & mask_int == net_int for net_int, mask_int in _SKIP_PREFIXES)


def list_split(items, n):
    """将列表分割成每n个元素一组"""
    return [items[i:i + n] for i in range(0, len(items), n)]


def parse_gate_item(item):
    """
    把一条网关采集记录换算成网段

    gates.mask 正常是点分十进制子网掩码，但 mask 列是 varchar、各厂商采集模块
    各自写入，兼容一下已经是前缀长度的形式（如 "24"），否则 netmask2length("24")
    会按位数数出 2 来，算出个 /2 的网段

    网络地址由 gateway + mask 现算，不取 gates.startip：那一列是采集侧算好写进去的，
    和 mask 不一致时（采集模块取错 OID 之类）会静悄悄算出个错网段，现算至少与 mask 自洽
    :param item: {ip, gateway, if_name, mask, startip, endip, oper_statu, port_id, sysname, alias}
    :return: 网段项 dict，无法换算或命中跳过名单返回 None
    """
    gateway = (item.get("gateway") or "").strip()
    netmask = str(item.get("mask") or "").strip()
    device_ip = (item.get("ip") or "").strip()
    if not gateway or not netmask or not device_ip:
        return None

    try:
        if "." in netmask:
            prefix_len = netmask2length(netmask)
        else:
            prefix_len = int(netmask)

        if not 0 <= prefix_len <= 32:
            logger.warning(f"网关 {gateway} 掩码取值异常（设备 {device_ip}）: {item.get('mask')}")
            return None

        start_int, _ = getstartend(gateway, length2netmask(prefix_len))
    except Exception as e:
        logger.warning(f"网关 {gateway}/{item.get('mask')}（设备 {device_ip}）换算网段失败: {e}")
        return None

    if is_skipped(start_int, prefix_len):
        return None

    return {
        "ip": decimalism2ip(start_int),
        "mask": str(prefix_len),
        "gateway": gateway,
        "device_ip": device_ip,
        "device_name": item.get("sysname") or "",
        "port_name": item.get("if_name") or "",
        "port_alias": item.get("alias") or "",
        "port_status": str(item.get("oper_statu") or ""),
        "start_int": start_int,
    }


def collect_gate_nets(gate_data):
    """
    把网关采集数据聚合成待比对的网段，按 (ip, mask) 去重
    :param gate_data: getfulltextDeviceGates 返回的列表
    :return: 网段列表
    """
    collected = {}
    for item in gate_data:
        net = parse_gate_item(item)
        if not net:
            continue

        key = (net["ip"], net["mask"])
        exist = collected.get(key)
        if exist is None:
            collected[key] = net
            continue

        # 同一网段多台设备持有时优先留接口 up 的那条，便于人工确认来源
        if exist["port_status"] != PORT_STATUS_UP and net["port_status"] == PORT_STATUS_UP:
            collected[key] = net

    return list(collected.values())


def load_ipam_nets():
    """
    读 ipam_net 建已登记网段索引
    :return: {(网络地址, 前缀长度)} 集合，查询失败返回 "failed"
    """
    nets = IpamDB().get_network_list({})
    if nets == "failed":
        return "failed"

    indexed = set()
    for item in nets:
        ip = (item.get("ip") or "").strip()
        mask = (item.get("mask") or "").strip()
        if ip and mask:
            indexed.add((ip, mask))

    logger.info(f"已登记网段索引建立完成，共 {len(indexed)} 条")
    return indexed


def sync(gate_data, dry_run=False):
    """
    比对网关网段与 IPAM，缺失的写入请求表

    网关数据从外部传入，便于单测与手工复核时直接喂数据
    :param gate_data: getfulltextDeviceGates 返回的列表
    :param dry_run: 只比对不写库
    :return: 执行结果 dict
    """
    result = {
        "total": 0,       # 换算出的网段数
        "missing": 0,     # 缺失、需要登记的网段数
        "existed": 0,     # 已在 ipam_net 且接口 up 的网段数
        "reclaim": 0,     # 已在 ipam_net 但接口 down、待回收的网段数
        "written": 0,     # 实际写入请求表的条数
        "reclaim_written": 0,  # 实际写入待回收请求的条数
        "closed": 0,      # 网段已登记而被删掉的历史请求数
        "cleaned": 0,     # 网段已消失而被清理的请求数
        "failed": 0,      # 写入失败的批次数
    }

    if not isinstance(gate_data, list) or not gate_data:
        logger.warning("没有网关数据，跳过网段登记请求同步")
        return result

    # 1. 换算并聚合网段
    gate_nets = collect_gate_nets(gate_data)
    result["total"] = len(gate_nets)
    logger.info(f"从 {len(gate_data)} 条网关记录中换算出 {len(gate_nets)} 个网段")

    if not gate_nets:
        return result

    # 2. 与 ipam_net 精确比对
    ipam_nets = load_ipam_nets()
    if ipam_nets == "failed":
        logger.error("读取 IPAM 网段表失败，中止网段登记请求同步")
        result["failed"] = 1
        return result

    missing = []
    existed_nets = []
    reclaim_nets = []
    for net in gate_nets:
        key = (net["ip"], net["mask"])
        if key in ipam_nets:
            if net["port_status"] == PORT_STATUS_DOWN:
                reclaim_nets.append(net)
            else:
                existed_nets.append({"ip": net["ip"], "mask": net["mask"]})
        else:
            missing.append(net)

    result["missing"] = len(missing)
    result["existed"] = len(existed_nets)
    result["reclaim"] = len(reclaim_nets)
    logger.info(f"比对完成：已登记 {len(existed_nets)} 个，待回收 {len(reclaim_nets)} 个，"
                f"缺失 {len(missing)} 个")

    valid_nets = {(net["ip"], net["mask"]) for net in gate_nets}

    if dry_run:
        for net in missing:
            logger.info(f"[dry-run] 待提请求: {net['ip']}/{net['mask']} "
                        f"(网关 {net['gateway']} / {net['device_name'] or net['device_ip']} "
                        f"/ {net['port_name']})")
        for net in reclaim_nets:
            logger.info(f"[dry-run] 待回收: {net['ip']}/{net['mask']} "
                        f"(网关 {net['gateway']} / {net['device_name'] or net['device_ip']} "
                        f"/ {net['port_name']})")
        absent = IpamDB().get_net_request_absent(valid_nets)
        if absent == "failed":
            logger.error("[dry-run] 查询待清理请求失败")
        else:
            for item in absent:
                logger.info(f"[dry-run] 待清理: {item['ip']}/{item['mask']} (状态 {item['status']})")
            if absent:
                logger.info(f"[dry-run] 共 {len(absent)} 条请求在 gates 中已不存在，正式执行时会删除")
        return result

    # 3. 分批写入请求表
    for i, batch in enumerate(list_split(missing, TASK_CONFIG["batch_size"]), 1):
        try:
            db_ipam = IpamDB()
            if db_ipam.upsert_net_request_batch(batch) == "success":
                result["written"] += len(batch)
                logger.info(f"批次 {i}: 写入网段登记请求 {len(batch)} 条")
            else:
                result["failed"] += 1
                logger.error(f"批次 {i}: 写入网段登记请求失败")
        except Exception as e:
            result["failed"] += 1
            logger.error(f"批次 {i}: 写入网段登记请求异常 - {e}")

    # 3.1 已登记但接口 down 的，写入待回收请求
    for i, batch in enumerate(list_split(reclaim_nets, TASK_CONFIG["batch_size"]), 1):
        try:
            db_ipam = IpamDB()
            if db_ipam.upsert_net_request_batch(batch, status=IpamDB.STATUS_RECLAIM) == "success":
                result["reclaim_written"] += len(batch)
                logger.info(f"批次 {i}: 写入待回收请求 {len(batch)} 条")
            else:
                result["failed"] += 1
                logger.error(f"批次 {i}: 写入待回收请求失败")
        except Exception as e:
            result["failed"] += 1
            logger.error(f"批次 {i}: 写入待回收请求异常 - {e}")

    # 4. 网段已在 ipam_net 且接口 up 的，历史请求直接删掉（含之前提过的待回收请求）
    if existed_nets:
        try:
            closed = IpamDB().delete_net_request_by_net(existed_nets)
            if closed == "failed":
                logger.error("删除已登记网段的请求失败")
            elif closed:
                result["closed"] = closed
                logger.info(f"网段已登记，删除 {closed} 条历史请求")
        except Exception as e:
            logger.error(f"删除已登记网段的请求异常: {e}")

    # 5. 清理 gates 里已不存在的请求（接口删了、地址换了）
    # 放在写入之后：本轮采到的网段集合作为白名单，不在集合里的 ignored 请求直接删除，
    # 不依赖 last_seen 过期窗口；pending / reclaim 不删，网段在 ipam 里可能还有记录，
    # 删了会丢失待登记/待回收的提醒
    try:
        cleaned = IpamDB().delete_net_request_absent(valid_nets)
        if cleaned == "failed":
            logger.error("清理已消失的网段请求失败")
        elif cleaned:
            result["cleaned"] = cleaned
            logger.info(f"网段已消失，清理 {cleaned} 条请求")
    except Exception as e:
        logger.error(f"清理已消失的网段请求异常: {e}")

    logger.info("网段登记请求同步完成 - "
                f"网段总数: {result['total']}, 缺失: {result['missing']}, "
                f"写入: {result['written']}, 待回收: {result['reclaim']}, "
                f"待回收写入: {result['reclaim_written']}, 已登记删除: {result['closed']}, "
                f"消失清理: {result['cleaned']}, 失败批次: {result['failed']}")
    return result


def run(dry_run=False):
    """
    主执行函数 - 读全量网关数据后比对

    执行流程：
    1. 读网关采集数据（含设备名、接口名、接口描述、接口状态）
    2. 换算成网段并按 (网络地址, 前缀长度) 聚合
    3. 与 ipam_net 精确比对，缺失的写入请求表
    4. 关闭已登记网段的历史请求、清理过期请求
    """
    if not TASK_CONFIG["enabled"]:
        logger.info("网段登记请求同步任务已禁用")
        return

    logger.info("开始执行网段登记请求同步任务" + ("（dry-run，不写库）" if dry_run else ""))

    # unlimit 关掉接口默认的 limit 5，取全量网关
    gate_data = CollectDB().getfulltextDeviceGates({"unlimit": "1"})
    if gate_data == "failed":
        logger.error("读取网关信息失败")
        raise RuntimeError("读取网关信息失败")

    return sync(gate_data, dry_run=dry_run)


def main():
    parser = argparse.ArgumentParser(description="采集网关与IPAM比对，生成网段登记请求")
    parser.add_argument("--dry-run", action="store_true", help="只比对不写库")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler('logs/sync_net_requests.log')
        ]
    )

    logger.info("=" * 60)
    logger.info("手动触发网段登记请求同步任务")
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
