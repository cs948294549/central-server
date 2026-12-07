from daos.database import mysqldb_netops
from utils.utils import waf
import json
import logging

logger = logging.getLogger(__name__)

'''
-- 专线台账与互联组，建表语句见 scripts/db_create.sql
CREATE TABLE dedicated_line (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    line_name VARCHAR(128) NOT NULL COMMENT '专线名称',
    line_type TINYINT UNSIGNED NOT NULL COMMENT '1=IDC自有物理专线 2=云专线 3=企业带宽专线',
    provider VARCHAR(64) DEFAULT NULL COMMENT '供应商(运营商/云厂商)',
    circuit_code VARCHAR(64) DEFAULT NULL COMMENT '线路编码(电路号/订单号)',
    bandwidth_mbps INT DEFAULT NULL COMMENT '带宽(Mbps)',
    a_end VARCHAR(255) COMMENT 'A端位置:机房-机柜-设备-端口',
    a_odf VARCHAR(255) COMMENT 'A端接入光交/外缆',
    a_patch_cable VARCHAR(128) COMMENT 'A端引接缆',
    a_images LONGTEXT COMMENT 'A端图片(JSON数组)',
    z_end VARCHAR(255) COMMENT 'Z端位置',
    z_odf VARCHAR(255) COMMENT 'Z端接入光交/外缆',
    z_patch_cable VARCHAR(128) COMMENT 'Z端引接缆',
    z_images LONGTEXT COMMENT 'Z端图片(JSON数组)',
    line_path TEXT COMMENT '路径',
    distance VARCHAR(64) COMMENT '距离(自由文本)',
    route_map LONGTEXT COMMENT '路由图(base64)',
    cost DECIMAL(12,2) COMMENT '成本(元/月)',
    remark TEXT COMMENT '描述(自由文本)',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id)
);

CREATE TABLE dedicated_line_link (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    line_id BIGINT UNSIGNED NOT NULL,
    link_name VARCHAR(64) NOT NULL,
    a_device_ip VARCHAR(45), a_device_name VARCHAR(128), a_port_name VARCHAR(64),
    a_port_id INT UNSIGNED, a_port_desc VARCHAR(255),
    z_device_ip VARCHAR(45), z_device_name VARCHAR(128), z_port_name VARCHAR(64),
    z_port_id INT UNSIGNED, z_port_desc VARCHAR(255),
    has_z_end TINYINT UNSIGNED NOT NULL DEFAULT 1,
    remark TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_line_link (line_id, link_name)
);
'''

# 图片列只在大字段接口（详情）里返回，列表禁止 SELECT *
LINE_COLUMNS = [
    "line_name", "line_type", "provider", "circuit_code", "bandwidth_mbps",
    "a_end", "a_odf", "a_patch_cable", "a_images",
    "z_end", "z_odf", "z_patch_cable", "z_images",
    "line_path", "distance", "route_map", "cost", "remark",
]

LINK_COLUMNS = [
    "link_name", "has_z_end", "remark",
    "a_device_ip", "a_device_name", "a_port_name", "a_port_id", "a_port_desc",
    "z_device_ip", "z_device_name", "z_port_name", "z_port_id", "z_port_desc",
]


def _fmt(value):
    """datetime/Decimal 转成可 JSON 序列化的值"""
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if hasattr(value, "as_tuple"):  # Decimal
        return float(value)
    return value


def _dump_images(value):
    """图片数组序列化成 JSON 字符串落 LONGTEXT"""
    if value is None or value == "":
        return None
    if isinstance(value, (list, tuple)):
        return json.dumps(list(value), ensure_ascii=False)
    if isinstance(value, str):
        return value
    return None


def _load_images(value):
    """LONGTEXT 图片列还原为数组"""
    if not value:
        return []
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value)
    except (ValueError, TypeError):
        return []
    return parsed if isinstance(parsed, list) else []


class DedicatedLineDB(mysqldb_netops):
    """专线台账数据库操作类"""

    # ==================== 查询 ====================

    def get_line_list(self, query):
        """查询专线列表，不分页，不含图片大字段"""
        try:
            query = waf(query)
            conditions = []
            params = []

            if query.get("line_name"):
                conditions.append("l.line_name LIKE %s")
                params.append("%" + str(query["line_name"]) + "%")
            if query.get("provider"):
                conditions.append("l.provider LIKE %s")
                params.append("%" + str(query["provider"]) + "%")
            if query.get("circuit_code"):
                conditions.append("l.circuit_code LIKE %s")
                params.append("%" + str(query["circuit_code"]) + "%")
            if query.get("line_type") not in (None, ""):
                conditions.append("l.line_type = %s")
                params.append(int(query["line_type"]))

            # 设备/IP、端口：按互联组反查，命中任一 A 端或 Z 端即可
            if query.get("device"):
                like = "%" + str(query["device"]) + "%"
                conditions.append(
                    "EXISTS (SELECT 1 FROM dedicated_line_link k WHERE k.line_id = l.id "
                    "AND (k.a_device_ip LIKE %s OR k.a_device_name LIKE %s "
                    "OR k.z_device_ip LIKE %s OR k.z_device_name LIKE %s))"
                )
                params.extend([like, like, like, like])
            if query.get("port"):
                like = "%" + str(query["port"]) + "%"
                conditions.append(
                    "EXISTS (SELECT 1 FROM dedicated_line_link k WHERE k.line_id = l.id "
                    "AND (k.a_port_name LIKE %s OR k.a_port_desc LIKE %s "
                    "OR k.z_port_name LIKE %s OR k.z_port_desc LIKE %s))"
                )
                params.extend([like, like, like, like])

            where = ""
            if conditions:
                where = " WHERE " + " AND ".join(conditions)

            sql = """SELECT l.id, l.line_name, l.line_type, l.provider, l.circuit_code, l.bandwidth_mbps,
                     l.a_end, l.a_odf, l.a_patch_cable, l.z_end, l.z_odf, l.z_patch_cable,
                     l.line_path, l.distance, l.cost, l.remark, l.created_at, l.updated_at
                     FROM dedicated_line l""" + where + " ORDER BY l.id DESC"
            proper = ["id", "line_name", "line_type", "provider", "circuit_code", "bandwidth_mbps",
                      "a_end", "a_odf", "a_patch_cable", "z_end", "z_odf", "z_patch_cable",
                      "line_path", "distance", "cost", "remark", "created_at", "updated_at"]

            self.cursor.execute(sql, params)
            result1 = self.cursor.fetchall()

            results = []
            for row in result1:
                item = {}
                for num in range(len(proper)):
                    item[proper[num]] = _fmt(row[num])
                item["links"] = []
                results.append(item)

            # 列表里需要展示互联组数量/单端数量，一次性把互联组取回来（不含图片）
            if results:
                ids = [item["id"] for item in results]
                placeholders = ",".join(["%s"] * len(ids))
                self.cursor.execute(
                    "SELECT line_id, " + ", ".join(LINK_COLUMNS) +
                    " FROM dedicated_line_link WHERE line_id IN (" + placeholders + ") ORDER BY id",
                    ids
                )
                link_rows = self.cursor.fetchall()
                link_map = {item["id"]: item["links"] for item in results}
                for row in link_rows:
                    line_id = row[0]
                    link = {}
                    for num in range(len(LINK_COLUMNS)):
                        link[LINK_COLUMNS[num]] = _fmt(row[num + 1])
                    link_map.setdefault(line_id, []).append(link)

            return results
        except Exception as err:
            logger.error("======DedicatedLineDB get_line_list error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_line_detail(self, line_id):
        """查询单条专线详情，含图片列与互联组"""
        try:
            sql = "SELECT id, " + ", ".join(LINE_COLUMNS) + \
                  ", created_at, updated_at FROM dedicated_line WHERE id = %s"
            self.cursor.execute(sql, (line_id,))
            row = self.cursor.fetchone()
            if not row:
                return None

            proper = ["id"] + LINE_COLUMNS + ["created_at", "updated_at"]
            detail = {}
            for num in range(len(proper)):
                detail[proper[num]] = _fmt(row[num])

            detail["a_images"] = _load_images(detail["a_images"])
            detail["z_images"] = _load_images(detail["z_images"])
            detail["links"] = self._get_links(line_id)
            return detail
        except Exception as err:
            logger.error("======DedicatedLineDB get_line_detail error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def _get_links(self, line_id):
        """查询专线下的互联组"""
        self.cursor.execute(
            "SELECT id, " + ", ".join(LINK_COLUMNS) +
            " FROM dedicated_line_link WHERE line_id = %s ORDER BY id",
            (line_id,)
        )
        proper = ["id"] + LINK_COLUMNS
        links = []
        for row in self.cursor.fetchall():
            link = {}
            for num in range(len(proper)):
                link[proper[num]] = _fmt(row[num])
            links.append(link)
        return links

    def get_lines_by_ids(self, line_ids):
        """按 id 批量查询专线，返回 {id: row}，供反查端口归属使用"""
        if not line_ids:
            return {}
        placeholders = ",".join(["%s"] * len(line_ids))
        self.cursor.execute(
            "SELECT id, line_name, line_type, provider, circuit_code FROM dedicated_line WHERE id IN (" +
            placeholders + ")", line_ids
        )
        proper = ["id", "line_name", "line_type", "provider", "circuit_code"]
        return {row[0]: {proper[n]: _fmt(row[n]) for n in range(len(proper))} for row in self.cursor.fetchall()}

    # ==================== 写入 ====================

    def add_line(self, data):
        """新增专线及其互联组，单事务提交"""
        try:
            data = waf(data)
            values = [data.get("line_name"), data.get("line_type"), data.get("provider"),
                      data.get("circuit_code"), data.get("bandwidth_mbps"),
                      data.get("a_end"), data.get("a_odf"), data.get("a_patch_cable"),
                      _dump_images(data.get("a_images")),
                      data.get("z_end"), data.get("z_odf"), data.get("z_patch_cable"),
                      _dump_images(data.get("z_images")),
                      data.get("line_path"), data.get("distance"), data.get("route_map"),
                      data.get("cost"), data.get("remark")]

            sql = "INSERT INTO dedicated_line (" + ", ".join(LINE_COLUMNS) + ") VALUES (" + \
                  ", ".join(["%s"] * len(LINE_COLUMNS)) + ")"
            self.cursor.execute(sql, values)
            line_id = self.cursor.lastrowid

            for link in data.get("links") or []:
                self._insert_link(line_id, link)

            self.conn.commit()
            return line_id
        except Exception as err:
            self.conn.rollback()
            logger.error("======DedicatedLineDB add_line error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_line(self, data):
        """更新专线：主表整行更新，互联组按 id 增删改，单事务提交"""
        try:
            data = waf(data)
            line_id = data.get("id")
            values = [data.get("line_name"), data.get("line_type"), data.get("provider"),
                      data.get("circuit_code"), data.get("bandwidth_mbps"),
                      data.get("a_end"), data.get("a_odf"), data.get("a_patch_cable"),
                      _dump_images(data.get("a_images")),
                      data.get("z_end"), data.get("z_odf"), data.get("z_patch_cable"),
                      _dump_images(data.get("z_images")),
                      data.get("line_path"), data.get("distance"), data.get("route_map"),
                      data.get("cost"), data.get("remark"), line_id]

            sql = "UPDATE dedicated_line SET " + \
                  ", ".join([col + " = %s" for col in LINE_COLUMNS]) + " WHERE id = %s"
            self.cursor.execute(sql, values)
            if self.cursor.rowcount == 0:
                # 内容未变化时 rowcount 也是 0，需回查确认行是否存在
                self.cursor.execute("SELECT id FROM dedicated_line WHERE id = %s", (line_id,))
                if not self.cursor.fetchone():
                    self.conn.rollback()
                    return "not_found"

            keep_ids = []
            for link in data.get("links") or []:
                link_id = link.get("id")
                if link_id:
                    self._update_link(link_id, line_id, link)
                    keep_ids.append(int(link_id))
                else:
                    keep_ids.append(self._insert_link(line_id, link))

            # 删除本次未提交的互联组
            self.cursor.execute("SELECT id FROM dedicated_line_link WHERE line_id = %s", (line_id,))
            removed = [row[0] for row in self.cursor.fetchall() if row[0] not in keep_ids]
            if removed:
                self.cursor.execute(
                    "DELETE FROM dedicated_line_link WHERE id IN (" +
                    ",".join(["%s"] * len(removed)) + ")", removed
                )

            self.conn.commit()
            return "success"
        except Exception as err:
            self.conn.rollback()
            logger.error("======DedicatedLineDB update_line error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_line(self, line_id):
        """删除专线及其互联组"""
        try:
            self.cursor.execute("DELETE FROM dedicated_line WHERE id = %s", (line_id,))
            if self.cursor.rowcount == 0:
                self.conn.rollback()
                return "not_found"
            self.cursor.execute("DELETE FROM dedicated_line_link WHERE line_id = %s", (line_id,))
            self.conn.commit()
            return "success"
        except Exception as err:
            self.conn.rollback()
            logger.error("======DedicatedLineDB delete_line error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def _insert_link(self, line_id, link):
        """插入一个互联组，返回自增 id"""
        values = [line_id] + [_link_value(link, col) for col in LINK_COLUMNS]
        sql = "INSERT INTO dedicated_line_link (line_id, " + ", ".join(LINK_COLUMNS) + ") VALUES (" + \
              ", ".join(["%s"] * (len(LINK_COLUMNS) + 1)) + ")"
        self.cursor.execute(sql, values)
        return self.cursor.lastrowid

    def _update_link(self, link_id, line_id, link):
        """更新单个互联组，限定所属专线防止越权改到别人的行"""
        values = [_link_value(link, col) for col in LINK_COLUMNS] + [link_id, line_id]
        sql = "UPDATE dedicated_line_link SET " + \
              ", ".join([col + " = %s" for col in LINK_COLUMNS]) + " WHERE id = %s AND line_id = %s"
        self.cursor.execute(sql, values)

    # ==================== 端口状态（实时数据不落专线表，来自采集的 ports 表） ====================

    def get_ports(self, items):
        """
        按 (ip, port_id) 优先、退回 (ip, if_name) 批量查询端口采集状态
        items: [{"ip": ..., "port_id": ..., "if_name": ...}, ...]
        返回 [{"ip","port_id","if_name","oper_statu","admin_statu","speed","alias","timestamp"}, ...]
        """
        if not items:
            return []
        try:
            conditions = []
            params = []
            for item in items:
                ip = item.get("ip")
                if not ip:
                    continue
                if item.get("port_id") not in (None, ""):
                    conditions.append("(ip = %s AND port_id = %s)")
                    params.extend([ip, item["port_id"]])
                elif item.get("if_name"):
                    conditions.append("(ip = %s AND if_name = %s)")
                    params.extend([ip, item["if_name"]])
            if not conditions:
                return []

            sql = """SELECT ip, port_id, if_name, speed, admin_statu, oper_statu, alias, timestamp
                     FROM ports WHERE """ + " OR ".join(conditions)
            proper = ["ip", "port_id", "if_name", "speed", "admin_statu", "oper_statu", "alias", "timestamp"]
            self.cursor.execute(sql, params)
            results = []
            for row in self.cursor.fetchall():
                results.append({proper[n]: _fmt(row[n]) for n in range(len(proper))})
            return results
        except Exception as err:
            logger.error("======DedicatedLineDB get_ports error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()


def _link_value(link, col):
    value = link.get(col)
    if col in ("has_z_end",):
        return int(value or 0)
    if col in ("a_port_id", "z_port_id"):
        return int(value) if value not in (None, "") else None
    return value if value not in (None, "") else None
