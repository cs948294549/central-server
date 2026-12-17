import json
import logging

from daos.database import mysqldb_netops

logger = logging.getLogger(__name__)

'''
L3 路由信息表操作
对应表：l3_router, l3_router_peer, l3_policy
建表脚本：scripts/db_l3_router.sql
'''


class L3RouterDB(mysqldb_netops):
    """L3 路由数据读写"""

    def _fetch_rows(self, sql, params=None):
        self.cursor.execute(sql, params or ())
        cols = [c[0] for c in self.cursor.description]
        return [dict(zip(cols, row)) for row in self.cursor.fetchall()]

    def get_router_data(self, ip=None):
        """
        读取三张表，返回与旧 JSON 结构一致的数据

        Args:
            ip: 设备 IP；为空时返回全量

        Returns:
            单设备: {"schema", "device", "counts", 三张表}，无数据返回 None
            全量:   {"schema", "devices", 三张表}
            失败:   "failed"
        """
        try:
            if ip:
                routers = self._fetch_rows(
                    "SELECT device_ip, sysname, vendor, routers FROM l3_router WHERE device_ip=%s",
                    (ip,),
                )
                if not routers:
                    return None
            else:
                routers = self._fetch_rows(
                    "SELECT device_ip, sysname, vendor, routers FROM l3_router ORDER BY device_ip"
                )

            where = " WHERE ip=%s" if ip else ""
            params = (ip,) if ip else ()
            peers = self._fetch_rows(
                "SELECT session_id, ip, sysname, local_ip, local_if, peer_addr, net_addr,"
                " proto, admin_down, attrs, src_log_id FROM l3_router_peer" + where +
                " ORDER BY ip, session_id",
                params,
            )
            policies = self._fetch_rows(
                "SELECT ip, sysname, policy_name, seq, action, unresolved, attrs, src_log_id"
                " FROM l3_policy" + where + " ORDER BY ip, policy_name, seq",
                params,
            )

            for row in routers:
                row["routers"] = json.loads(row["routers"]) if row.get("routers") else []
            for row in peers:
                row["attrs"] = json.loads(row["attrs"]) if row.get("attrs") else {}
                if not row["attrs"]:
                    row.pop("attrs")
            for row in policies:
                row["attrs"] = json.loads(row["attrs"]) if row.get("attrs") else {}
                if not row["attrs"]:
                    row.pop("attrs")

            tables = {
                "l3_router": routers,
                "l3_router_peer": peers,
                "l3_policy": policies,
            }
            devices = [
                {"ip": r["device_ip"], "sysname": r.get("sysname") or "",
                 "vendor": r.get("vendor") or ""}
                for r in routers
            ]

            if ip:
                device = devices[0]
                payload = {
                    "schema": "l3_router_v1",
                    "device": device,
                    "counts": {name: len(rows) for name, rows in tables.items()},
                }
                payload.update(tables)
                return payload

            payload = {"schema": "l3_router_v1", "devices": devices}
            payload.update(tables)
            return payload

        except Exception as err:
            logger.error("======L3RouterDB get_router_data error========\n%s", err)
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def replace_device(self, ip, tables):
        """
        整台设备替换写入：先删该 IP 的三张表旧数据，再插入本次解析结果

        Args:
            ip: 设备管理 IP
            tables: {"l3_router": [...], "l3_router_peer": [...], "l3_policy": [...]}

        Returns:
            True 或 "failed"
        """
        try:
            self.cursor.execute("DELETE FROM l3_router WHERE device_ip=%s", (ip,))
            self.cursor.execute("DELETE FROM l3_router_peer WHERE ip=%s", (ip,))
            self.cursor.execute("DELETE FROM l3_policy WHERE ip=%s", (ip,))

            router_rows = tables.get("l3_router") or []
            if router_rows:
                self.cursor.executemany(
                    "INSERT INTO l3_router (device_ip, sysname, vendor, routers)"
                    " VALUES (%s, %s, %s, %s)",
                    [
                        (
                            r.get("device_ip"),
                            r.get("sysname") or "",
                            r.get("vendor") or "",
                            json.dumps(r.get("routers") or [], ensure_ascii=False),
                        )
                        for r in router_rows
                    ],
                )

            peer_rows = tables.get("l3_router_peer") or []
            if peer_rows:
                self.cursor.executemany(
                    "INSERT INTO l3_router_peer (session_id, ip, sysname, local_ip, local_if,"
                    " peer_addr, net_addr, proto, admin_down, attrs, src_log_id)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    [
                        (
                            r.get("session_id"),
                            r.get("ip"),
                            r.get("sysname") or "",
                            r.get("local_ip"),
                            r.get("local_if"),
                            r.get("peer_addr"),
                            r.get("net_addr"),
                            r.get("proto"),
                            r.get("admin_down", 0),
                            json.dumps(r["attrs"], ensure_ascii=False) if r.get("attrs") else None,
                            r.get("src_log_id"),
                        )
                        for r in peer_rows
                    ],
                )

            policy_rows = tables.get("l3_policy") or []
            if policy_rows:
                self.cursor.executemany(
                    "INSERT INTO l3_policy (ip, sysname, policy_name, seq, action,"
                    " unresolved, attrs, src_log_id)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    [
                        (
                            r.get("ip"),
                            r.get("sysname") or "",
                            r.get("policy_name"),
                            r.get("seq"),
                            r.get("action"),
                            r.get("unresolved", 0),
                            json.dumps(r["attrs"], ensure_ascii=False) if r.get("attrs") else None,
                            r.get("src_log_id"),
                        )
                        for r in policy_rows
                    ],
                )

            self.conn.commit()
            return True

        except Exception as err:
            logger.error("======L3RouterDB replace_device error========\n%s", err)
            self.conn.rollback()
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_device(self, ip):
        """删除某台设备的三张表数据，返回 True 或 "failed" """
        try:
            self.cursor.execute("DELETE FROM l3_router WHERE device_ip=%s", (ip,))
            self.cursor.execute("DELETE FROM l3_router_peer WHERE ip=%s", (ip,))
            self.cursor.execute("DELETE FROM l3_policy WHERE ip=%s", (ip,))
            self.conn.commit()
            return True
        except Exception as err:
            logger.error("======L3RouterDB delete_device error========\n%s", err)
            self.conn.rollback()
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()
