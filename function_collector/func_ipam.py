from tables.IpamDB import IpamDB
from utils.utils import decorator_checkparams
from utils.ipaddr import ip2decimalism, decimalism2ip, getstartend, length2netmask
from bisect import bisect_left, bisect_right
import logging

logger = logging.getLogger(__name__)

# ==================== 网络地址管理 ====================

@decorator_checkparams(key_array=["ip", "mask", "status", "location", "isp", "role", "label", "comment", "manage_user"])
def add_network_address(data):
    """添加网络地址"""
    db = IpamDB()
    result = db.add_network_item(data)
    return result


def batch_add_network_address(data_list):
    """批量添加网络地址"""
    if not isinstance(data_list, list):
        logger.error("批量添加网络地址失败：数据格式错误，需要列表")
        return {
            "status": "failed",
            "message": "数据格式错误",
            "success_count": 0,
            "failed_count": 0,
            "failed_items": []
        }

    if len(data_list) == 0:
        logger.warning("批量添加网络地址：数据列表为空")
        return {
            "status": "failed",
            "message": "数据列表为空",
            "success_count": 0,
            "failed_count": 0,
            "failed_items": []
        }

    db = IpamDB()
    result = db.add_network_batch(data_list)
    return result


@decorator_checkparams(key_array=["ip", "mask"])
def update_network_address(data):
    """更新网络地址"""
    db = IpamDB()
    result = db.update_network_item(data)
    return result


@decorator_checkparams(key_array=["ip", "mask"])
def delete_network_address(data):
    """删除网络地址"""
    db = IpamDB()
    result = db.delete_network_item(data)
    return result


@decorator_checkparams(key_array=[])
def get_network_address_list(data):
    """查询网络地址列表"""
    db = IpamDB()
    result = db.get_network_list(data)
    return result


@decorator_checkparams(key_array=[])
def get_network_address_tree(data):
    """获取网络地址树形结构"""
    db = IpamDB()
    result = db.get_network_list(data)

    if result == "failed":
        return "failed"

    # 一次性查询所有已使用的IP地址
    db_ipaddr = IpamDB()
    all_used_ips = db_ipaddr.get_ipaddr_list({})

    # 排序成有序列表，用二分查找统计区间内已使用IP数量，避免对每个网段全量扫描
    used_ip_sorted = []
    if all_used_ips != "failed" and isinstance(all_used_ips, list):
        used_ip_sorted = sorted(set(int(ip["ip_deci"]) for ip in all_used_ips if ip.get("ip_deci")))

    logger.info(f"共查询到 {len(used_ip_sorted)} 个已使用的IP地址")

    # 构建树形结构
    tree_data = sorted(result, key=lambda x: (ip2decimalism(x["ip"]), int(x["mask"])))

    tree = []
    for item in tree_data:
        new_item = item.copy()
        new_item["id"] = item["ip"] + "_" + item["mask"]
        new_item["start"] = item["start_ip"]
        new_item["end"] = item["end_ip"]
        new_item["children"] = []

        # 计算使用率：统计该网段范围内有多少已使用的IP
        start_ip = int(item["start_ip"])
        end_ip = int(item["end_ip"])
        total_ips = end_ip - start_ip - 1  # 排除网络地址和广播地址

        if total_ips > 0:
            # 统计该范围内已使用的IP数量（排除网络地址start_ip和广播地址end_ip）
            used_count = bisect_left(used_ip_sorted, end_ip) - bisect_right(used_ip_sorted, start_ip)
            used_per = round((used_count / total_ips) * 100, 2)
            new_item["used_per"] = str(used_per)
            new_item["used_count"] = used_count
            new_item["total_ips"] = total_ips
            logger.debug(f"网段 {item['ip']}/{item['mask']}: 总IP={total_ips}, 已使用={used_count}, 使用率={used_per}%")
        else:
            new_item["used_per"] = "0"
            new_item["used_count"] = 0
            new_item["total_ips"] = 0

        tree_stack = [tree]

        while len(tree_stack) > 0:
            child_array = tree_stack.pop()
            is_child = False

            for node in child_array:
                if int(node["start"]) <= int(new_item["start"]) and int(new_item["end"]) <= int(node["end"]):
                    if "children" not in node:
                        node["children"] = []
                    tree_stack.append(node["children"])
                    is_child = True
                    break

            if is_child is False:
                child_array.append(new_item)

    _fill_gaps(tree, used_ip_sorted)

    return _merge_folders(tree)


def _range_to_cidrs(start, end):
    """
    把一段十进制IP范围 [start, end]（含两端）拆成数量最少的标准CIDR网段
    标准 range-to-CIDR 算法：每一步取「起始地址对齐边界」与「剩余长度」中较小的块
    """
    cidrs = []
    while start <= end:
        # 起始地址末尾连续0的个数决定了它最多能对齐到多大的块
        if start == 0:
            max_size = 32
        else:
            max_size = (start & -start).bit_length() - 1
        # 剩余长度能容纳的最大块
        while (1 << max_size) > end - start + 1:
            max_size -= 1
        mask_len = 32 - max_size
        cidrs.append((start, start + (1 << max_size) - 1, mask_len))
        start += (1 << max_size)
    return cidrs


def _make_gap_node(start, end, mask_len, used_ip_sorted):
    """构造一个空闲网段占位节点，字段结构与正常网段节点保持一致，方便前端复用展示逻辑"""
    total_ips = end - start - 1
    used_count = 0
    if total_ips > 0:
        used_count = bisect_left(used_ip_sorted, end) - bisect_right(used_ip_sorted, start)
    used_per = str(round((used_count / total_ips) * 100, 2)) if total_ips > 0 else "0"

    ip_str = decimalism2ip(start)
    return {
        "id": "__gap_%s_%s" % (start, end),
        "is_gap": True,
        "ip": ip_str,
        "mask": str(mask_len),
        "start_ip": str(start),
        "end_ip": str(end),
        "start": str(start),
        "end": str(end),
        "status": "",
        "location": "",
        "isp": "",
        "role": "空闲",
        "label": "",
        "comment": "",
        "manage_user": "",
        "gateway": "",
        "used_per": used_per,
        "used_count": used_count,
        "total_ips": max(total_ips, 0),
        "children": [],
    }


def _fill_gaps(nodes, used_ip_sorted, parent_start=None, parent_end=None):
    """
    在同一层级的兄弟节点之间/首尾补齐空闲网段占位，递归处理子节点
    nodes 必须已按 start 升序排列（建树时 tree_data 已排过序，这里不再重排）
    parent_start/parent_end 为空表示顶层（无共同父节点），顶层间隙不补
    """
    for node in nodes:
        if node.get("children"):
            _fill_gaps(node["children"], used_ip_sorted, int(node["start"]), int(node["end"]))

    if parent_start is None or not nodes:
        return

    gaps = []
    cursor = parent_start
    for node in nodes:
        node_start = int(node["start"])
        if node_start > cursor:
            gaps.append((cursor, node_start - 1))
        cursor = max(cursor, int(node["end"]) + 1)
    if cursor <= parent_end:
        gaps.append((cursor, parent_end))

    gap_nodes = []
    for gap_start, gap_end in gaps:
        for start, end, mask_len in _range_to_cidrs(gap_start, gap_end):
            gap_nodes.append((start, _make_gap_node(start, end, mask_len, used_ip_sorted)))

    if not gap_nodes:
        return

    nodes.extend(node for _, node in gap_nodes)
    nodes.sort(key=lambda n: int(n["start"]))


def _merge_folders(tree):
    """把最外层节点按自定义文件夹归组，仅用于展示"""
    folders = IpamDB().get_folder_list()
    if folders == "failed" or not folders:
        return tree
    members = IpamDB().get_folder_member_list()
    if members == "failed":
        return tree

    # 成员表里的历史脏数据可能带前后空格（如 mask='24 '），拼 key 前统一去空格，
    # 保证和树节点 id（ip_mask，来自 ipam_net 的规范化值）对得上
    member_map = {}
    for m in members:
        key = str(m["ip"]).strip() + "_" + str(m["mask"]).strip()
        member_map[key] = int(m["folder_id"])
    groups = {}
    for f in folders:  # 已按 sort, id 排序
        groups[int(f["id"])] = {
            "id": "__folder_%s" % f["id"],
            "is_group": True,
            "folder_id": f["id"],
            "ip": f["name"],
            "mask": "",
            "sort": f["sort"],
            "comment": f["comment"],
            "children": [],
        }

    others = []
    for node in tree:
        fid = member_map.get(node["id"])
        if fid in groups:
            groups[fid]["children"].append(node)
        else:
            others.append(node)

    for g in groups.values():
        g["role"] = "%d 个网段" % len(g["children"])
        g["used_count"] = sum(c.get("used_count", 0) for c in g["children"])
        g["total_ips"] = sum(c.get("total_ips", 0) for c in g["children"])
        g["used_per"] = str(round(g["used_count"] / g["total_ips"] * 100, 2)) if g["total_ips"] > 0 else "0"
    return list(groups.values()) + others


# ==================== 网段树文件夹 ====================

def get_tree_folder_list(data):
    """查询文件夹列表"""
    db = IpamDB()
    result = db.get_folder_list()
    return result


@decorator_checkparams(key_array=["name"])
def add_tree_folder(data):
    """新增文件夹"""
    if not str(data["name"]).strip():
        return "failed"
    db = IpamDB()
    result = db.add_folder(data)
    return result


@decorator_checkparams(key_array=["id"])
def update_tree_folder(data):
    """修改文件夹"""
    if "name" in data and not str(data["name"]).strip():
        return "failed"
    db = IpamDB()
    result = db.update_folder(data)
    return result


@decorator_checkparams(key_array=["id"])
def delete_tree_folder(data):
    """删除文件夹（网段本身不动）"""
    db = IpamDB()
    result = db.delete_folder(data)
    return result


@decorator_checkparams(key_array=["folder_id", "nets"])
def move_tree_folder_member(data):
    """网段批量移入文件夹，folder_id 为空表示移出"""
    nets = data["nets"]
    if not isinstance(nets, list) or len(nets) == 0:
        return "failed"

    # 统一去空格：文件夹成员表的 (ip, mask) 必须与 ipam_net 里的规范化值一致，
    # 否则 _merge_folders 用 ip_mask 拼 key 匹配不上树节点，网段会显示在文件夹外
    normalized = []
    for n in nets:
        if not isinstance(n, dict):
            return "failed"
        ip = str(n.get("ip") or "").strip()
        mask = str(n.get("mask") or "").strip()
        if not ip or not mask:
            return "failed"
        normalized.append({"ip": ip, "mask": mask})

    db = IpamDB()
    result = db.move_folder_member(data["folder_id"], normalized)
    return result


# ==================== IP地址管理 ====================

@decorator_checkparams(key_array=[])
def get_ipam_address_list(data):
    """查询IP地址列表"""
    db = IpamDB()
    result = db.get_ipaddr_list(data)
    return result


def batch_add_ipam_address(data_list):
    """批量添加IP地址"""
    if not isinstance(data_list, list):
        return "failed"

    db = IpamDB()
    result = db.add_ipaddr_batch(data_list)
    return result


@decorator_checkparams(key_array=["ip_deci"])
def delete_ipam_address(data):
    """删除IP地址"""
    db = IpamDB()
    result = db.delete_ipaddr_item(data)
    return result


# ==================== 网段登记请求 ====================

# 人工可以标的状态：忽略 / 取消忽略
MANUAL_REQUEST_STATUS = ("pending", "ignored")

# 登记时允许人工套用的 ipam_net 字段
APPROVE_FIELDS = ["status", "location", "isp", "role", "label", "comment", "manage_user"]


@decorator_checkparams(key_array=[])
def get_net_request_list(data):
    """查询网段登记请求列表"""
    db = IpamDB()
    result = db.get_net_request_list(data)
    return result


def update_net_request(data):
    """
    批量标记请求（忽略 / 取消忽略 / 改备注）

    不套 decorator_checkparams：那个装饰器缺参时返回 dict，会跟正常返回的
    影响行数混在一起，调用方不好判断，这里自己校验、统一返回 "failed"
    """
    ids = data.get("ids")
    if not isinstance(ids, list) or len(ids) == 0:
        return "failed"

    if "status" in data and data["status"] not in MANUAL_REQUEST_STATUS:
        logger.error(f"网段登记请求状态取值非法: {data['status']}")
        return "failed"

    db = IpamDB()
    result = db.update_net_request(data)
    return result


def _default_comment(request_item):
    """用采集来源拼一条描述，便于事后追溯这条网段是怎么进来的，不超过300字符"""
    parts = []
    device = request_item.get("device_name") or request_item.get("device_ip")
    if device:
        parts.append(device)
    if request_item.get("port_name"):
        parts.append(request_item["port_name"])
    if request_item.get("port_alias"):
        parts.append(request_item["port_alias"])

    comment = "采集登记: " + " ".join(parts) if parts else "采集登记"
    return comment[:300]


def _build_net_data(request_item, extra, handled_by):
    """把一条请求拼成 ipam_net 的写入数据，extra 里人工填了的字段优先"""
    net_data = {
        "ip": request_item["ip"],
        "mask": request_item["mask"],
        "gateway": request_item.get("gateway", ""),
        "status": "1",
        "location": "",
        "isp": "",
        "role": "",
        "label": "",
        "comment": _default_comment(request_item),
        "manage_user": handled_by,
    }
    for key in APPROVE_FIELDS:
        if extra.get(key) not in (None, ""):
            net_data[key] = extra[key]
    return net_data


def approve_net_requests(data):
    """
    批量登记：把请求的网段写进 ipam_net，成功的请求随即删除

    请求表是采集结果的镜像，网段进了台账请求就没有意义了，所以是删不是标状态；
    删失败也不要紧，下一轮同步会比对出网段已登记再删一次。
    逐条写而不是批量事务：某个网段写失败（如已被人工录入过）不该拖累其它网段
    :param data: {ids: [1,2], handled_by, status/location/isp/role/label/comment/manage_user}
    """
    ids = data.get("ids")
    if not isinstance(ids, list) or len(ids) == 0:
        return {"status": "failed", "message": "ids参数必须是非空列表",
                "success_count": 0, "failed_count": 0, "failed_items": []}

    handled_by = data.get("handled_by", "")
    requests = IpamDB().get_net_request_list({})
    if requests == "failed":
        return {"status": "failed", "message": "查询请求记录失败",
                "success_count": 0, "failed_count": len(ids), "failed_items": []}

    request_map = {str(item["id"]): item for item in requests}
    approved_nets = []
    failed_items = []

    for request_id in ids:
        request_item = request_map.get(str(request_id))
        if request_item is None:
            failed_items.append({"id": request_id, "reason": "请求记录不存在"})
            continue

        net_desc = f"{request_item['ip']}/{request_item['mask']}"
        if request_item.get("status") == IpamDB.STATUS_RECLAIM:
            failed_items.append({"id": request_id, "net": net_desc,
                                 "reason": "网段已在IPAM中且接口down，请走回收"})
            continue
        try:
            ret = IpamDB().add_network_item(_build_net_data(request_item, data, handled_by))
        except Exception as e:
            logger.error(f"登记网段 {net_desc} 异常: {e}")
            failed_items.append({"id": request_id, "net": net_desc, "reason": str(e)})
            continue

        if ret == "success":
            approved_nets.append({"ip": request_item["ip"], "mask": request_item["mask"]})
        else:
            failed_items.append({"id": request_id, "net": net_desc,
                                 "reason": "写入网段表失败，可能该网段已存在"})

    if approved_nets:
        if IpamDB().delete_net_request_by_net(approved_nets) == "failed":
            # 网段已经进台账了，请求没删掉不影响正确性，下一轮同步会补上
            logger.error(f"网段已登记，但清理 {len(approved_nets)} 条请求失败")

    message = f"登记成功 {len(approved_nets)} 个网段"
    if failed_items:
        message += f"，失败 {len(failed_items)} 个"

    return {
        "status": "success" if approved_nets else "failed",
        "message": message,
        "success_count": len(approved_nets),
        "failed_count": len(failed_items),
        "failed_items": failed_items,
    }


def reclaim_net_requests(data):
    """
    批量回收：删除 ipam_net 中待回收网段的登记记录

    只处理 status=reclaim 的请求（接口 down 且 IPAM 里还登记着的网段），
    回收成功后请求转为 ignored 留在表里，避免下一轮采集重新提成 pending
    :param data: {ids: [1,2], handled_by}
    """
    ids = data.get("ids")
    if not isinstance(ids, list) or len(ids) == 0:
        return {"status": "failed", "message": "ids参数必须是非空列表",
                "success_count": 0, "failed_count": 0, "failed_items": []}

    result = IpamDB().reclaim_net_requests(ids, data.get("handled_by", ""))
    if result == "failed":
        return {"status": "failed", "message": "回收失败",
                "success_count": 0, "failed_count": len(ids), "failed_items": []}

    message = f"回收成功 {result['success_count']} 个网段"
    if result["failed_count"]:
        message += f"，失败 {result['failed_count']} 个"

    return {
        "status": "success" if result["success_count"] else "failed",
        "message": message,
        "success_count": result["success_count"],
        "failed_count": result["failed_count"],
        "failed_items": result["failed_items"],
    }


if __name__ == '__main__':
    import time
    t1 = time.time()
    aa = get_network_address_tree({})
    print(aa)
    print(time.time() - t1)