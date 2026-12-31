from daos.database import mysqldb_netops
from utils.utils import waf
from utils.ipaddr import ip2decimalism, decimalism2ip, length2netmask, getstartend
import time
import logging

logger = logging.getLogger(__name__)

'''
-- IPAM 网络地址管理表
CREATE TABLE ipam_net(
    ip VARCHAR(128) COLLATE utf8_bin NOT NULL COMMENT '网络地址',
    mask VARCHAR(4) COLLATE utf8_bin NOT NULL COMMENT '掩码',
    start_ip VARCHAR(15) COLLATE utf8_bin NOT NULL COMMENT '开始IP',
    end_ip VARCHAR(15) COLLATE utf8_bin NOT NULL COMMENT '结束IP',
    status VARCHAR(2) COLLATE utf8_bin NOT NULL COMMENT '状态',
    location VARCHAR(128) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '位置',
    isp VARCHAR(20) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '运营商',
    role VARCHAR(20) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '角色用途',
    label VARCHAR(40) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '业务标签',
    comment VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '描述',
    manage_user VARCHAR(40) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '管理员',
    create_time VARCHAR(15) COLLATE utf8_bin NULL COMMENT '创建时间',
    update_time VARCHAR(15) COLLATE utf8_bin NULL COMMENT '更新时间',
    gateway VARCHAR(20) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '网关',
    used_per VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT '0' COMMENT '使用率',
    PRIMARY KEY(ip, mask)
);

-- IPAM IP地址管理表
CREATE TABLE ipam_ipaddr(
    ip_deci VARCHAR(20) COLLATE utf8_bin NOT NULL COMMENT 'IP地址整型',
    ip_addr VARCHAR(128) COLLATE utf8_bin NOT NULL COMMENT 'IP地址字符串',
    collect_type VARCHAR(10) COLLATE utf8_bin NOT NULL COMMENT '采集来源/arp/ip/人工',
    admin_status VARCHAR(1) COLLATE utf8_bin NOT NULL DEFAULT '0' COMMENT '管理状态',
    comment VARCHAR(300) COLLATE utf8_bin NOT NULL COMMENT '描述',
    update_time VARCHAR(15) COLLATE utf8_bin NULL COMMENT '更新时间',
    PRIMARY KEY(ip_deci)
);

-- 网段登记请求表（建表语句见 scripts/db_create.sql）
CREATE TABLE ipam_net_request(
    id BIGINT NOT NULL AUTO_INCREMENT COMMENT '请求ID',
    ip VARCHAR(128) COLLATE utf8_bin NOT NULL COMMENT '网络地址，口径同 ipam_net.ip',
    mask VARCHAR(4) COLLATE utf8_bin NOT NULL COMMENT '前缀长度，口径同 ipam_net.mask',
    gateway VARCHAR(128) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '接口IP',
    device_ip VARCHAR(64) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源设备IP',
    device_name VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源设备名',
    port_name VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源接口名',
    port_alias VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源接口描述',
    port_status VARCHAR(30) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '接口物理状态',
    status VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT 'pending' COMMENT 'pending=待登记 ignored=已忽略 reclaim=待回收',
    remark VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '备注',
    handled_by VARCHAR(40) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '处理人',
    create_time VARCHAR(15) COLLATE utf8_bin NULL COMMENT '首次发现时间',
    update_time VARCHAR(15) COLLATE utf8_bin NULL COMMENT '状态变更时间',
    last_seen VARCHAR(15) COLLATE utf8_bin NULL COMMENT '最近一次采集到的时间',
    PRIMARY KEY(id),
    UNIQUE KEY uk_net(ip, mask),
    KEY idx_status(status),
    KEY idx_device_ip(device_ip)
);
'''


class IpamDB(mysqldb_netops):
    """IPAM 数据库操作类"""

    # ==================== 网络地址管理 ====================

    def add_network_item(self, data):
        """添加网络地址记录"""
        try:
            data = waf(data)

            # 规范化输入：去掉 IP 和 mask 的前后空格
            data["ip"] = (data.get("ip") or "").strip()
            data["mask"] = (data.get("mask") or "").strip()

            # 计算起始和结束IP（仅对IPv4）
            if ":" not in data["ip"]:
                start_ip, end_ip = getstartend(data["ip"], length2netmask(int(data["mask"])))
                data["start_ip"] = str(start_ip)
                data["end_ip"] = str(end_ip)
                data["ip"] = decimalism2ip(start_ip)
            else:
                data["start_ip"] = "0"
                data["end_ip"] = "0"

            timestamp = str(int(time.time()))
            sql = '''INSERT INTO ipam_net
                     (ip, mask, start_ip, end_ip, status, location, isp, role, label,
                      comment, manage_user, create_time, update_time, gateway, used_per)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)'''
            params = (
                data["ip"],
                data["mask"],
                data["start_ip"],
                data["end_ip"],
                data.get("status", "1"),
                data.get("location", ""),
                data.get("isp", ""),
                data.get("role", ""),
                data.get("label", ""),
                data.get("comment", ""),
                data.get("manage_user", ""),
                timestamp,
                timestamp,
                data.get("gateway", ""),
                data.get("used_per", "0")
            )
            self.cursor.execute(sql, params)
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"添加网络地址记录失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def add_network_batch(self, data_list):
        """批量添加网络地址记录（带事务支持，全部成功或全部失败）"""
        try:
            if not isinstance(data_list, list) or len(data_list) == 0:
                return {
                    "status": "failed",
                    "message": "数据列表为空或格式错误",
                    "success_count": 0,
                    "failed_count": 0,
                    "failed_items": []
                }

            timestamp = str(int(time.time()))
            sql = '''INSERT INTO ipam_net
                     (ip, mask, start_ip, end_ip, status, location, isp, role, label,
                      comment, manage_user, create_time, update_time, gateway, used_per)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)'''

            params_list = []
            failed_items = []

            # 预处理所有数据
            for item in data_list:
                try:
                    data = waf(item)

                    # 验证必需字段
                    if "ip" not in data or "mask" not in data:
                        failed_items.append({
                            "ip": data.get("ip", "未知"),
                            "mask": data.get("mask", "未知"),
                            "error": "缺少必需字段: ip 或 mask"
                        })
                        continue

                    # 计算起始和结束IP（仅对IPv4）
                    if ":" not in data["ip"]:
                        start_ip, end_ip = getstartend(data["ip"], length2netmask(int(data["mask"])))
                        data["start_ip"] = str(start_ip)
                        data["end_ip"] = str(end_ip)
                        data["ip"] = decimalism2ip(start_ip)
                    else:
                        data["start_ip"] = "0"
                        data["end_ip"] = "0"

                    params = (
                        data["ip"],
                        data["mask"],
                        data["start_ip"],
                        data["end_ip"],
                        data.get("status", "1"),
                        data.get("location", ""),
                        data.get("isp", ""),
                        data.get("role", ""),
                        data.get("label", ""),
                        data.get("comment", ""),
                        data.get("manage_user", ""),
                        timestamp,
                        timestamp,
                        data.get("gateway", ""),
                        data.get("used_per", "0")
                    )
                    params_list.append(params)

                except Exception as e:
                    failed_items.append({
                        "ip": item.get("ip", "未知"),
                        "mask": item.get("mask", "未知"),
                        "error": f"数据预处理失败: {str(e)}"
                    })
                    logger.error(f"批量添加网段预处理失败: {item.get('ip')}/{item.get('mask')}, 错误: {str(e)}")

            # 如果有预处理失败的，直接返回失败
            if len(failed_items) > 0:
                logger.error(f"批量添加网络地址预处理失败，共 {len(failed_items)} 条数据有误")
                return {
                    "status": "failed",
                    "message": f"数据验证失败，共 {len(failed_items)} 条数据有误",
                    "success_count": 0,
                    "failed_count": len(failed_items),
                    "failed_items": failed_items
                }

            # 批量执行插入（事务）
            if len(params_list) > 0:
                self.cursor.executemany(sql, params_list)
                self.conn.commit()
                success_count = len(params_list)
                logger.info(f"批量添加网络地址成功: {success_count} 个")

                return {
                    "status": "success",
                    "message": f"批量添加成功，共 {success_count} 个网段",
                    "success_count": success_count,
                    "failed_count": 0,
                    "failed_items": []
                }
            else:
                return {
                    "status": "failed",
                    "message": "没有有效的数据可以插入",
                    "success_count": 0,
                    "failed_count": len(data_list),
                    "failed_items": []
                }

        except Exception as e:
            self.conn.rollback()
            logger.error(f"批量添加网络地址异常: {e}")
            return {
                "status": "failed",
                "message": f"批量添加失败: {str(e)}",
                "success_count": 0,
                "failed_count": len(data_list) if isinstance(data_list, list) else 0,
                "failed_items": []
            }
        finally:
            self.cursor.close()
            self.conn.close()

    def update_network_item(self, data):
        """更新网络地址记录"""
        try:
            data = waf(data)
            if "ip" not in data or "mask" not in data:
                return "failed"

            fields = []
            params = []
            timestamp = str(int(time.time()))

            fields.append("update_time = %s")
            params.append(timestamp)

            update_keys = ["status", "location", "isp", "role", "label", "comment",
                          "manage_user", "gateway", "used_per"]
            for key in update_keys:
                if key in data:
                    fields.append(f"{key} = %s")
                    params.append(data[key])

            if len(fields) == 1:
                return "failed"

            params.extend([data["ip"], data["mask"]])
            sql = f"UPDATE ipam_net SET {', '.join(fields)} WHERE ip = %s AND mask = %s"
            self.cursor.execute(sql, params)
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"更新网络地址记录失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_network_item(self, data):
        """删除网络地址记录"""
        try:
            data = waf(data)
            if "ip" not in data or "mask" not in data:
                return "failed"

            sql = "DELETE FROM ipam_net WHERE ip = %s AND mask = %s"
            self.cursor.execute(sql, (data["ip"], data["mask"]))
            # 同步清理文件夹归属
            sql = "DELETE FROM ipam_tree_folder_member WHERE ip = %s AND mask = %s"
            self.cursor.execute(sql, (data["ip"], data["mask"]))
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"删除网络地址记录失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_network_list(self, data):
        """查询网络地址记录"""
        try:
            data = waf(data)
            conditions = []
            params = []

            # 精确匹配
            if "ip" in data:
                conditions.append("ip = %s")
                params.append(data["ip"])
            if "mask" in data:
                conditions.append("mask = %s")
                params.append(data["mask"])
            if "status" in data:
                conditions.append("status = %s")
                params.append(data["status"])

            # 模糊匹配
            search_keys = ["location", "isp", "role", "label", "comment", "manage_user"]
            for key in search_keys:
                if key in data:
                    conditions.append(f"{key} REGEXP %s")
                    params.append(data[key])

            # IP范围查询
            if "ip_range" in data:
                ip_deci = str(ip2decimalism(data["ip_range"]))
                conditions.append("start_ip <= %s AND end_ip >= %s")
                params.extend([ip_deci, ip_deci])

            sql = """SELECT ip, mask, start_ip, end_ip, status, location, isp, role, label,
                     comment, manage_user, create_time, update_time, gateway, used_per
                     FROM ipam_net"""
            if conditions:
                sql += " WHERE " + " AND ".join(conditions)

            proper = ["ip", "mask", "start_ip", "end_ip", "status", "location", "isp", "role", "label",
                     "comment", "manage_user", "create_time", "update_time", "gateway", "used_per"]
            self.cursor.execute(sql, params)
            result1 = self.cursor.fetchall()
            results = []

            if len(result1) > 0:
                for i in result1:
                    result = {}
                    for num in range(len(proper)):
                        if proper[num] == "used_per":
                            # used_per 字段如果为空则默认为 "0"
                            result[proper[num]] = i[num] if i[num] else "0"
                        else:
                            result[proper[num]] = i[num] if i[num] != None else ""
                    results.append(result)

            return results
        except Exception as err:
            logger.error("======IpamDB get_network_list error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 网段树文件夹 ====================

    def get_folder_list(self):
        """查询文件夹列表"""
        try:
            sql = """SELECT id, name, sort, comment, create_time, update_time
                     FROM ipam_tree_folder ORDER BY sort, id"""
            proper = ["id", "name", "sort", "comment", "create_time", "update_time"]
            self.cursor.execute(sql)
            results = []
            for i in self.cursor.fetchall():
                result = {}
                for num in range(len(proper)):
                    result[proper[num]] = i[num] if i[num] != None else ""
                results.append(result)
            return results
        except Exception as err:
            logger.error("======IpamDB get_folder_list error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def add_folder(self, data):
        """新增文件夹"""
        try:
            data = waf(data)
            timestamp = str(int(time.time()))
            sql = '''INSERT INTO ipam_tree_folder (name, sort, comment, create_time, update_time)
                     VALUES (%s, %s, %s, %s, %s)'''
            self.cursor.execute(sql, (
                data["name"],
                int(data.get("sort") or 0),
                data.get("comment", ""),
                timestamp,
                timestamp
            ))
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"新增网段文件夹失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_folder(self, data):
        """修改文件夹（名称/排序/描述）"""
        try:
            data = waf(data)
            fields = ["update_time = %s"]
            params = [str(int(time.time()))]
            if "name" in data:
                fields.append("name = %s")
                params.append(data["name"])
            if "sort" in data:
                fields.append("sort = %s")
                params.append(int(data["sort"] or 0))
            if "comment" in data:
                fields.append("comment = %s")
                params.append(data["comment"])

            if len(fields) == 1:
                return "failed"

            params.append(int(data["id"]))
            sql = f"UPDATE ipam_tree_folder SET {', '.join(fields)} WHERE id = %s"
            self.cursor.execute(sql, params)
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"修改网段文件夹失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_folder(self, data):
        """删除文件夹及其成员记录，网段本身不动"""
        try:
            folder_id = int(data["id"])
            self.cursor.execute("DELETE FROM ipam_tree_folder_member WHERE folder_id = %s", (folder_id,))
            self.cursor.execute("DELETE FROM ipam_tree_folder WHERE id = %s", (folder_id,))
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"删除网段文件夹失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_folder_member_list(self):
        """查询全部文件夹成员"""
        try:
            sql = "SELECT ip, mask, folder_id FROM ipam_tree_folder_member"
            self.cursor.execute(sql)
            return [{"ip": i[0], "mask": i[1], "folder_id": i[2]} for i in self.cursor.fetchall()]
        except Exception as err:
            logger.error("======IpamDB get_folder_member_list error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def move_folder_member(self, folder_id, nets):
        """批量移入文件夹；folder_id 为空表示移出"""
        try:
            # 去空格：(ip, mask) 要和 ipam_net 里的规范化值严格一致，否则树按
            # ip_mask 匹配不到成员记录，网段会落回「未分组」
            nets = [{"ip": str(n["ip"]).strip(), "mask": str(n["mask"]).strip()} for n in nets]

            if folder_id in (None, ""):
                sql = "DELETE FROM ipam_tree_folder_member WHERE ip = %s AND mask = %s"
                params_list = [(n["ip"], n["mask"]) for n in nets]
            else:
                timestamp = str(int(time.time()))
                sql = '''INSERT INTO ipam_tree_folder_member (ip, mask, folder_id, update_time)
                         VALUES (%s, %s, %s, %s)
                         ON DUPLICATE KEY UPDATE
                         folder_id = VALUES(folder_id),
                         update_time = VALUES(update_time)'''
                params_list = [(n["ip"], n["mask"], int(folder_id), timestamp) for n in nets]

            self.cursor.executemany(sql, params_list)
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"网段移入/移出文件夹失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== IP地址管理 ====================

    def add_ipaddr_batch(self, data_list):
        """批量添加IP地址记录"""
        try:
            timestamp = str(int(time.time()))
            sql = '''INSERT INTO ipam_ipaddr (ip_deci, ip_addr, collect_type, comment, update_time)
                     VALUES (%s, %s, %s, %s, %s)
                     ON DUPLICATE KEY UPDATE
                     collect_type = VALUES(collect_type),
                     comment = VALUES(comment),
                     update_time = VALUES(update_time)'''

            params_list = []
            for item in data_list:
                params_list.append((
                    str(item["ip_deci"]),
                    item["ip_addr"],
                    item.get("collect_type", ""),
                    item.get("comment", ""),
                    timestamp
                ))

            self.cursor.executemany(sql, params_list)
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"批量添加IP地址记录失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_ipaddr_list(self, data):
        """查询IP地址记录"""
        try:
            data = waf(data)
            conditions = []
            params = []

            if "ip_addr" in data:
                conditions.append("ip_addr = %s")
                params.append(data["ip_addr"])
            if "ip_deci" in data:
                conditions.append("ip_deci = %s")
                params.append(str(data["ip_deci"]))
            if "collect_type" in data:
                conditions.append("collect_type REGEXP %s")
                params.append(data["collect_type"])
            # ip_deci 列是 varchar（注释写"整型"但类型不是），参数必须传 int：
            # 两边都是字符串时 MySQL 按字典序比，位数不同就比错——查 1.1.1.0/24
            # (16843008~16843263) 会带出 10.10.10.1 (168430081)，因为逐位比到
            # 第 6 位 '0'<'2' 就判定小于上界。参数传 int 时 MySQL 会把列转成数值再比。
            if "start_ip" in data:
                conditions.append("ip_deci >= %s")
                params.append(int(data["start_ip"]))
            if "end_ip" in data:
                conditions.append("ip_deci <= %s")
                params.append(int(data["end_ip"]))

            sql = """SELECT ip_deci, ip_addr, collect_type, admin_status, comment, update_time
                     FROM ipam_ipaddr"""
            if conditions:
                sql += " WHERE " + " AND ".join(conditions)

            proper = ["ip_deci", "ip_addr", "collect_type", "admin_status", "comment", "update_time"]
            self.cursor.execute(sql, params)
            result1 = self.cursor.fetchall()
            results = []

            if len(result1) > 0:
                for i in result1:
                    result = {}
                    for num in range(len(proper)):
                        result[proper[num]] = i[num] if i[num] != None else ""
                    results.append(result)

            return results
        except Exception as err:
            logger.error("======IpamDB get_ipaddr_list error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_ipaddr_item(self, data):
        """删除IP地址记录"""
        try:
            data = waf(data)
            if "ip_deci" not in data:
                return "failed"

            sql = "DELETE FROM ipam_ipaddr WHERE ip_deci = %s"
            self.cursor.execute(sql, (str(data["ip_deci"]),))
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"删除IP地址记录失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_ipaddr_expired(self, days=7):
        """删除超过指定天数未更新的自动采集IP地址记录，返回删除条数"""
        try:
            cutoff = str(int(time.time()) - days * 86400)
            # 只清理自动采集数据(gateway/arp)，保留人工录入记录
            # update_time 为 10 位秒级时间戳字符串，空值的历史记录一并清理
            sql = """DELETE FROM ipam_ipaddr
                     WHERE collect_type IN ('gateway', 'arp')
                       AND (update_time IS NULL
                            OR update_time = ''
                            OR update_time < %s)"""
            self.cursor.execute(sql, (cutoff,))
            deleted = self.cursor.rowcount
            self.conn.commit()
            return deleted
        except Exception as e:
            self.conn.rollback()
            logger.error(f"清理过期IP地址记录失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 网段登记请求 ====================

    # 请求表字段顺序，查询与解码共用
    REQUEST_FIELDS = ["id", "ip", "mask", "gateway", "device_ip", "device_name",
                      "port_name", "port_alias", "port_status", "status", "remark",
                      "handled_by", "create_time", "update_time", "last_seen"]

    # 允许的状态取值，库层做一次兜底校验
    # 网段登记进 ipam_net 后请求直接删除，所以不需要「已登记」这类终态
    # reclaim=待回收：网段已登记进 ipam_net，但采集到持有它的接口是 down，
    # 人工确认后回收（删除 ipam_net 记录），回收完请求转为 ignored 留在表里，
    # 避免下一轮采集因为网段缺失又把它当 pending 重新提出来
    REQUEST_STATUS = ("pending", "ignored", "reclaim")

    STATUS_PENDING = "pending"
    STATUS_IGNORED = "ignored"
    STATUS_RECLAIM = "reclaim"

    def upsert_net_request_batch(self, data_list, status=None):
        """
        批量写入网段登记请求（采集侧调用）

        已存在的网段只刷新采集类字段与 last_seen，status / remark / handled_by 不动：
        人工忽略过的网段不会被下一轮采集重新置回 pending。
        status 传 reclaim 时强制置为待回收；传 pending/None 时保持原有人工状态，
        但把 reclaim 回退为 pending（ipam_net 记录已删、网段重新变成缺失的情况）
        """
        try:
            if not data_list:
                return "success"

            if status is not None and status not in (self.STATUS_PENDING, self.STATUS_RECLAIM):
                logger.error(f"网段登记请求批量写入状态取值非法: {status}")
                return "failed"

            if status == self.STATUS_RECLAIM:
                # 人工已忽略的保持 ignored，不被待回收覆盖
                status_update = "status = IF(status = 'ignored', 'ignored', VALUES(status))"
            else:
                status_update = "status = IF(status = 'reclaim', 'pending', status)"

            timestamp = str(int(time.time()))
            sql = f'''INSERT INTO ipam_net_request
                     (ip, mask, gateway, device_ip, device_name, port_name, port_alias,
                      port_status, status, create_time, update_time, last_seen)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                     ON DUPLICATE KEY UPDATE
                     gateway = VALUES(gateway),
                     device_ip = VALUES(device_ip),
                     device_name = VALUES(device_name),
                     port_name = VALUES(port_name),
                     port_alias = VALUES(port_alias),
                     port_status = VALUES(port_status),
                     last_seen = VALUES(last_seen),
                     {status_update}'''

            params_list = []
            for item in data_list:
                params_list.append((
                    item["ip"],
                    str(item["mask"]),
                    item.get("gateway", ""),
                    item.get("device_ip", ""),
                    item.get("device_name", ""),
                    item.get("port_name", ""),
                    item.get("port_alias", ""),
                    item.get("port_status", ""),
                    status or self.STATUS_PENDING,
                    timestamp,
                    timestamp,
                    timestamp
                ))

            self.cursor.executemany(sql, params_list)
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"批量写入网段登记请求失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_net_request_list(self, data):
        """
        查询网段登记请求
        :param data: {id, status, ip, device, mask, port_status}，ip/device 为模糊匹配

        port_status 传 "none" 查接口状态为空的记录：getfulltextDeviceGates 里
        ports 是 left join，网关对应的端口行缺失时这个字段就是空的
        """
        try:
            data = waf(data)
            conditions = []
            params = []

            if data.get("id"):
                conditions.append("id = %s")
                params.append(int(data["id"]))
            if data.get("status"):
                conditions.append("status = %s")
                params.append(data["status"])
            if data.get("port_status"):
                if data["port_status"] == "none":
                    conditions.append("(port_status IS NULL OR port_status = '')")
                else:
                    conditions.append("port_status = %s")
                    params.append(str(data["port_status"]))
            if data.get("mask"):
                conditions.append("mask = %s")
                params.append(str(data["mask"]))
            if data.get("ip"):
                conditions.append("ip LIKE %s")
                params.append("%" + str(data["ip"]) + "%")
            if data.get("device"):
                conditions.append("(device_ip LIKE %s OR device_name LIKE %s)")
                keyword = "%" + str(data["device"]) + "%"
                params.extend([keyword, keyword])

            sql = "SELECT " + ", ".join(self.REQUEST_FIELDS) + " FROM ipam_net_request"
            if conditions:
                sql += " WHERE " + " AND ".join(conditions)
            # 待处理的排在前面，同状态按网段地址排序，便于按地址段连续审核
            sql += " ORDER BY FIELD(status, 'reclaim', 'pending', 'ignored'), INET_ATON(ip), CAST(mask AS UNSIGNED)"

            self.cursor.execute(sql, params)
            results = []
            for row in self.cursor.fetchall():
                item = {}
                for num in range(len(self.REQUEST_FIELDS)):
                    item[self.REQUEST_FIELDS[num]] = row[num] if row[num] is not None else ""
                results.append(item)
            return results
        except Exception as err:
            logger.error("======IpamDB get_net_request_list error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_net_request(self, data):
        """
        按 ids 批量更新请求的状态 / 备注 / 处理人
        :param data: {ids: [1,2], status, remark, handled_by}
        :return: 影响行数，失败返回 "failed"
        """
        try:
            data = waf(data)
            ids = [int(i) for i in data.get("ids") or []]
            if not ids:
                return "failed"

            fields = ["update_time = %s"]
            params = [str(int(time.time()))]

            if "status" in data:
                if data["status"] not in self.REQUEST_STATUS:
                    logger.error(f"网段登记请求状态取值非法: {data['status']}")
                    return "failed"
                fields.append("status = %s")
                params.append(data["status"])
            if "remark" in data:
                fields.append("remark = %s")
                params.append(data["remark"])
            if "handled_by" in data:
                fields.append("handled_by = %s")
                params.append(data["handled_by"])

            if len(fields) == 1:
                return "failed"

            placeholders = ", ".join(["%s"] * len(ids))
            sql = (f"UPDATE ipam_net_request SET {', '.join(fields)} "
                   f"WHERE id IN ({placeholders})")
            params.extend(ids)
            self.cursor.execute(sql, params)
            affected = self.cursor.rowcount
            self.conn.commit()
            return affected
        except Exception as e:
            self.conn.rollback()
            logger.error(f"更新网段登记请求失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_net_request_by_net(self, nets):
        """
        按网段删除请求（网段已登记进 ipam_net 时调用）

        人工在页面上登记、或从别处直接新增网段，请求都没有存在的意义了，直接删；
        包括 ignored 的那些——网段已经在台账里，忽略标记也没用了
        :param nets: [{"ip": "10.1.1.0", "mask": "24"}, ...]
        :return: 删除条数，失败返回 "failed"
        """
        try:
            if not nets:
                return 0

            # 请求表数据量小，先查全表在内存里匹配 ID，再分批 IN 删除；
            # 逐条 executemany 会按条往返数据库，几百条就要几十秒
            target = {(str(n["ip"]), str(n["mask"])) for n in nets}
            self.cursor.execute("SELECT id, ip, mask FROM ipam_net_request")
            ids = [row[0] for row in self.cursor.fetchall()
                   if (row[1], str(row[2])) in target]
            if not ids:
                return 0

            deleted = 0
            for chunk in [ids[i:i + 500] for i in range(0, len(ids), 500)]:
                placeholders = ", ".join(["%s"] * len(chunk))
                self.cursor.execute(
                    f"DELETE FROM ipam_net_request WHERE id IN ({placeholders})", chunk)
                deleted += self.cursor.rowcount
            self.conn.commit()
            return deleted
        except Exception as e:
            self.conn.rollback()
            logger.error(f"按网段删除登记请求失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_net_request_absent(self, valid_nets):
        """
        查询本轮采集结果中已不存在、且已忽略的请求（gates 里没有这个网段了）

        只清理 ignored：pending / reclaim 的网段在 ipam 里还可能有记录，
        直接删掉请求会丢失待处理/待回收的提醒
        :param valid_nets: 本轮采集到的网段集合 {(ip, mask), ...}
        :return: [{id, ip, mask, status}, ...]，失败返回 "failed"
        """
        try:
            self.cursor.execute("SELECT id, ip, mask, status FROM ipam_net_request WHERE status = 'ignored'")
            return [{"id": row[0], "ip": row[1], "mask": str(row[2]), "status": row[3]}
                    for row in self.cursor.fetchall()
                    if (row[1], str(row[2])) not in valid_nets]
        except Exception as e:
            logger.error(f"查询采集已不存在的网段请求失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_net_request_absent(self, valid_nets):
        """
        删除本轮采集结果中已不存在、且已忽略的请求（gates 里没有这个网段了）

        只清理 ignored：pending / reclaim 的网段在 ipam 里还可能有记录，
        直接删掉请求会丢失待处理/待回收的提醒
        :param valid_nets: 本轮采集到的网段集合 {(ip, mask), ...}
        :return: 删除条数，失败返回 "failed"
        """
        try:
            self.cursor.execute("SELECT id, ip, mask FROM ipam_net_request WHERE status = 'ignored'")
            stale_ids = [row[0] for row in self.cursor.fetchall()
                         if (row[1], str(row[2])) not in valid_nets]
            if not stale_ids:
                return 0

            deleted = 0
            for chunk in [stale_ids[i:i + 500] for i in range(0, len(stale_ids), 500)]:
                placeholders = ", ".join(["%s"] * len(chunk))
                self.cursor.execute(
                    f"DELETE FROM ipam_net_request WHERE id IN ({placeholders})", chunk)
                deleted += self.cursor.rowcount
            self.conn.commit()
            return deleted
        except Exception as e:
            self.conn.rollback()
            logger.error(f"删除采集已不存在的网段请求失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_net_request_stale(self, stale_minutes=30):
        """
        清理网段已消失的请求（接口删了、地址换了）

        接口地址每半小时采一遍，一轮没采到就说明网段不在了，默认按 30 分钟算过期。
        ignored 一并清理：本表是采集结果的镜像不是台账，网段都没了，
        忽略标记也不用留——下次真又出现时重新提请求、重新标就行
        :param stale_minutes: 超过多少分钟未被采集刷新则删除
        :return: 删除条数，失败返回 "failed"
        """
        try:
            cutoff = str(int(time.time()) - stale_minutes * 60)
            # last_seen 为 10 位秒级时间戳字符串，空值的历史记录一并清理
            sql = """DELETE FROM ipam_net_request
                     WHERE last_seen IS NULL OR last_seen = '' OR last_seen < %s"""
            self.cursor.execute(sql, (cutoff,))
            deleted = self.cursor.rowcount
            self.conn.commit()
            return deleted
        except Exception as e:
            self.conn.rollback()
            logger.error(f"清理已消失的网段请求失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def reclaim_net_requests(self, ids, handled_by=""):
        """
        回收：删除 ipam_net 中对应网段的登记记录（含网段树文件夹归属）

        请求本身不删而是转为 ignored 并留在表里：接口地址还在设备上（只是 down），
        下一轮采集仍会采到这个网段，删掉请求会因为 ipam_net 里已经没有它而
        重新提成 pending；转 ignored 后不会再被提出来，网段后续真的弃用了
        也会随 stale 清理自然消失
        :param ids: 请求 ID 列表
        :param handled_by: 处理人
        :return: {"success_count", "failed_count", "failed_items"}
        """
        result = {"success_count": 0, "failed_count": 0, "failed_items": []}
        try:
            ids = [int(i) for i in ids]
            if not ids:
                return result

            placeholders = ", ".join(["%s"] * len(ids))
            self.cursor.execute(
                f"SELECT id, ip, mask, status, remark FROM ipam_net_request WHERE id IN ({placeholders})",
                ids)
            rows = {str(row[0]): {"id": row[0], "ip": row[1], "mask": row[2],
                                  "status": row[3], "remark": row[4] or ""}
                    for row in self.cursor.fetchall()}
            timestamp = str(int(time.time()))

            for request_id in ids:
                item = rows.get(str(request_id))
                if item is None:
                    result["failed_items"].append({"id": request_id, "reason": "请求记录不存在"})
                    continue
                if item["status"] != self.STATUS_RECLAIM:
                    result["failed_items"].append({
                        "id": request_id, "net": f"{item['ip']}/{item['mask']}",
                        "reason": "仅待回收的网段可以回收"})
                    continue

                self.cursor.execute("DELETE FROM ipam_net WHERE ip = %s AND mask = %s",
                                    (item["ip"], str(item["mask"])))
                self.cursor.execute(
                    "DELETE FROM ipam_tree_folder_member WHERE ip = %s AND mask = %s",
                    (item["ip"], str(item["mask"])))

                remark = item["remark"]
                if "已回收" not in remark:
                    remark = (remark + " 已回收").strip()[:300]
                self.cursor.execute(
                    """UPDATE ipam_net_request
                       SET status = %s, remark = %s, handled_by = %s, update_time = %s
                       WHERE id = %s""",
                    (self.STATUS_IGNORED, remark, handled_by, timestamp, item["id"]))
                result["success_count"] += 1

            self.conn.commit()
            result["failed_count"] = len(result["failed_items"])
            return result
        except Exception as e:
            self.conn.rollback()
            logger.error(f"回收网段失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()
