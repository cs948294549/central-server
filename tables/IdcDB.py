from daos.database import mysqldb_netops
from utils.utils import waf
import time
import logging

logger = logging.getLogger(__name__)


def _now():
    """10 位秒级时间戳字符串"""
    return str(int(time.time()))


def _fmt(value):
    """datetime / Decimal 转成可 JSON 序列化的值，None 保持 None"""
    if value is None:
        return None
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if hasattr(value, "as_tuple"):  # Decimal
        return float(value)
    return value


def _row_to_dict(cursor, row):
    columns = [col[0] for col in cursor.description]
    return {columns[i]: _fmt(row[i]) for i in range(len(columns))}


class IdcDB(mysqldb_netops):
    """机房管理数据库操作类，覆盖 idc_room / idc_module / idc_cabinet /
    idc_device_model / idc_device / idc_cable / idc_device_request"""

    # ==================== 通用 ====================

    def _device_dict(self, row):
        item = _row_to_dict(self.cursor, row)
        device_type = item.get("device_type") or "other"
        item["device_type"] = device_type
        item["rack_style"] = item.get("rack_style") or device_type
        item["model_name"] = item.get("model_name") or ""
        item["u_size"] = item.get("u_size") or 0
        item["rated_power_w"] = item.get("rated_power_w") or 0
        item["cabinet_no"] = item.get("cabinet_no") or ""
        item["cabinet_name"] = item.get("cabinet_name") or ""
        item["module_code"] = item.get("module_code") or ""
        item["module_name"] = item.get("module_name") or ""
        item["room_code"] = item.get("room_code") or ""
        item["room_name"] = item.get("room_name") or ""
        item["warranty_status"] = "unknown"
        item["placed"] = bool(item.get("cabinet_id"))
        return item

    DEVICE_SELECT = """
        SELECT d.device_id, d.device_name, d.status, d.sn, d.oob_mgmt_ip, d.inband_mgmt_ip,
               d.asset_no, d.is_company_asset, d.model_id,
               d.room_id, d.module_id, d.cabinet_id, d.start_u, d.end_u, d.remark,
               d.created_at, d.updated_at,
               dm.model_name, dm.device_type, dm.rack_style, dm.u_size,
               COALESCE(dm.rated_power_w, 0) AS rated_power_w,
               c.cabinet_no, c.cabinet_name,
               m.module_code, m.module_name,
               r.room_code, r.room_name
        FROM idc_device d
        LEFT JOIN idc_device_model dm ON dm.model_id = d.model_id
        LEFT JOIN idc_cabinet c ON c.cabinet_id = d.cabinet_id
        LEFT JOIN idc_module m ON m.module_id = c.module_id
        LEFT JOIN idc_room r ON r.room_id = m.room_id
    """

    def _fetch_device_map_by_sn(self, sns):
        """按 sn 集合批量查设备（含型号/机柜/模块/机房），返回 {sn: dict}"""
        sns = [str(s).strip() for s in sns if s]
        if not sns:
            return {}
        placeholders = ",".join(["%s"] * len(sns))
        sql = self.DEVICE_SELECT + " WHERE d.sn IN (" + placeholders + ")"
        self.cursor.execute(sql, tuple(sns))
        result = {}
        for row in self.cursor.fetchall():
            item = self._device_dict(row)
            result[item["sn"]] = item
        return result

    def _attach_u_conflicts(self, devices):
        """
        给设备字典列表附加 U 位冲突信息：
        u_conflict=True / conflict_devices=[同机柜中 U 区间重叠的其他设备]
        按机柜查全量已上架设备，分页列表里也能发现冲突
        """
        cabinet_ids = sorted({d.get("cabinet_id") for d in (devices or [])
                              if d.get("cabinet_id") and d.get("start_u") is not None})
        by_cabinet = {}
        if cabinet_ids:
            placeholders = ",".join(["%s"] * len(cabinet_ids))
            self.cursor.execute(
                """SELECT device_id, device_name, sn, cabinet_id, start_u, end_u
                   FROM idc_device WHERE cabinet_id IN (""" + placeholders + """)
                   AND start_u IS NOT NULL""", tuple(cabinet_ids))
            for row in self.cursor.fetchall():
                by_cabinet.setdefault(row[3], []).append(row)

        for item in devices or []:
            item["u_conflict"] = False
            item["conflict_devices"] = []
            if not item.get("cabinet_id") or item.get("start_u") is None:
                continue
            start_u = int(item["start_u"])
            end_u = int(item["end_u"] if item.get("end_u") is not None else start_u)
            conflicts = []
            for dev_id, device_name, sn, _cab_id, o_start, o_end in by_cabinet.get(item["cabinet_id"], []):
                if dev_id == item.get("device_id"):
                    continue
                o_end = int(o_end if o_end is not None else o_start)
                if int(o_start) <= end_u and o_end >= start_u:
                    conflicts.append({
                        "device_id": dev_id,
                        "device_name": device_name or "",
                        "sn": sn or "",
                        "start_u": int(o_start),
                        "end_u": o_end,
                    })
            item["u_conflict"] = bool(conflicts)
            item["conflict_devices"] = conflicts
        return devices

    # ==================== 机房 ====================

    ROOM_LIST_SQL = """
        SELECT r.room_id, r.room_code, r.room_name, r.location, r.provider, r.remark,
               r.created_at, r.updated_at,
               (SELECT COUNT(*) FROM idc_module m WHERE m.room_id = r.room_id) AS module_count,
               (SELECT COUNT(*) FROM idc_cabinet c INNER JOIN idc_module m ON m.module_id = c.module_id
                 WHERE m.room_id = r.room_id) AS cabinet_count,
               (SELECT COUNT(*) FROM idc_device d WHERE d.room_id = r.room_id) AS device_count,
               (SELECT COALESCE(SUM(c.u_height), 0) FROM idc_cabinet c INNER JOIN idc_module m ON m.module_id = c.module_id
                 WHERE m.room_id = r.room_id) AS total_u,
               (SELECT COALESCE(SUM(d.end_u - d.start_u + 1), 0) FROM idc_device d
                 WHERE d.room_id = r.room_id AND d.start_u IS NOT NULL AND d.end_u IS NOT NULL) AS used_u
        FROM idc_room r
    """

    def _room_dict(self, row):
        item = _row_to_dict(self.cursor, row)
        total_u = item.get("total_u") or 0
        used_u = item.get("used_u") or 0
        item["total_u"] = total_u
        item["used_u"] = used_u
        item["free_u"] = max(0, total_u - used_u)
        item["usage_rate"] = int(round(used_u * 100.0 / total_u)) if total_u else 0
        return item

    def get_room_list(self):
        try:
            self.cursor.execute(self.ROOM_LIST_SQL + " ORDER BY r.room_code ASC")
            return [self._room_dict(row) for row in self.cursor.fetchall()]
        except Exception as err:
            logger.error("======IdcDB get_room_list error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_room_by_id(self, room_id):
        try:
            self.cursor.execute(self.ROOM_LIST_SQL + " WHERE r.room_id = %s", (room_id,))
            row = self.cursor.fetchone()
            return self._room_dict(row) if row else None
        except Exception as err:
            logger.error("======IdcDB get_room_by_id error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_room_by_code(self, room_code, exclude_id=None):
        try:
            sql = "SELECT room_id, room_code FROM idc_room WHERE room_code = %s"
            params = [room_code]
            if exclude_id:
                sql += " AND room_id <> %s"
                params.append(exclude_id)
            self.cursor.execute(sql, tuple(params))
            row = self.cursor.fetchone()
            return {"room_id": row[0], "room_code": row[1]} if row else None
        except Exception as err:
            logger.error("======IdcDB get_room_by_code error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def add_room(self, data):
        try:
            data = waf(data)
            sql = """INSERT INTO idc_room (room_code, room_name, location, provider, remark, created_at, updated_at)
                     VALUES (%s, %s, %s, %s, %s, %s, %s)"""
            now = _now()
            self.cursor.execute(sql, (
                data.get("room_code", ""),
                data.get("room_name", ""),
                data.get("location") or "",
                data.get("provider") or "",
                data.get("remark") or "",
                now,
                now
            ))
            self.conn.commit()
            return self.cursor.lastrowid
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB add_room error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_room(self, data):
        try:
            data = waf(data)
            sql = """UPDATE idc_room SET room_code=%s, room_name=%s, location=%s, provider=%s, remark=%s,
                     updated_at=%s WHERE room_id=%s"""
            self.cursor.execute(sql, (
                data.get("room_code", ""),
                data.get("room_name", ""),
                data.get("location") or "",
                data.get("provider") or "",
                data.get("remark") or "",
                _now(),
                data.get("room_id")
            ))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB update_room error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def count_room_devices(self, room_id):
        try:
            sql = """SELECT COUNT(*) FROM idc_device d
                     INNER JOIN idc_module m ON m.module_id = d.module_id
                     WHERE m.room_id = %s"""
            self.cursor.execute(sql, (room_id,))
            return self.cursor.fetchone()[0]
        except Exception as err:
            logger.error("======IdcDB count_room_devices error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_room(self, room_id):
        try:
            self.cursor.execute("SELECT room_id FROM idc_room WHERE room_id=%s", (room_id,))
            if not self.cursor.fetchone():
                return "not_found"
            self.cursor.execute(
                "DELETE c FROM idc_cabinet c INNER JOIN idc_module m ON m.module_id=c.module_id WHERE m.room_id=%s",
                (room_id,)
            )
            self.cursor.execute("DELETE FROM idc_module WHERE room_id=%s", (room_id,))
            self.cursor.execute("DELETE FROM idc_room WHERE room_id=%s", (room_id,))
            self.conn.commit()
            return "success"
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB delete_room error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 模块 ====================

    MODULE_LIST_SQL = """
        SELECT m.module_id, m.room_id, m.module_code, m.module_name, m.physical_room,
               m.grid_cols, m.grid_rows, m.row_axis, m.layout_version, m.remark,
               m.created_at, m.updated_at,
               r.room_code, r.room_name,
               (SELECT COUNT(*) FROM idc_cabinet c WHERE c.module_id = m.module_id) AS cabinet_count,
               (SELECT COUNT(*) FROM idc_device d WHERE d.module_id = m.module_id) AS device_count,
               (SELECT COALESCE(SUM(c.u_height), 0) FROM idc_cabinet c WHERE c.module_id = m.module_id) AS total_u,
               (SELECT COALESCE(SUM(d.end_u - d.start_u + 1), 0) FROM idc_device d
                 WHERE d.module_id = m.module_id AND d.start_u IS NOT NULL AND d.end_u IS NOT NULL) AS used_u,
               (SELECT COALESCE(SUM(c.rated_power_w), 0) FROM idc_cabinet c WHERE c.module_id = m.module_id) AS total_power_w,
               (SELECT COALESCE(SUM(dm.rated_power_w), 0) FROM idc_device d
                 LEFT JOIN idc_device_model dm ON dm.model_id = d.model_id
                 WHERE d.module_id = m.module_id) AS used_power_w
        FROM idc_module m
        LEFT JOIN idc_room r ON r.room_id = m.room_id
    """

    def _module_dict(self, row):
        item = _row_to_dict(self.cursor, row)
        total_u = item.get("total_u") or 0
        used_u = item.get("used_u") or 0
        item["room_code"] = item.get("room_code") or ""
        item["room_name"] = item.get("room_name") or ""
        item["total_u"] = total_u
        item["used_u"] = used_u
        item["free_u"] = max(0, total_u - used_u)
        item["usage_rate"] = int(round(used_u * 100.0 / total_u)) if total_u else 0
        item["total_power_w"] = item.get("total_power_w") or 0
        item["used_power_w"] = item.get("used_power_w") or 0
        return item

    def get_module_list(self, room_id=None):
        try:
            sql = self.MODULE_LIST_SQL
            params = []
            if room_id:
                sql += " WHERE m.room_id = %s"
                params.append(room_id)
            sql += " ORDER BY m.module_code ASC"
            self.cursor.execute(sql, tuple(params))
            return [self._module_dict(row) for row in self.cursor.fetchall()]
        except Exception as err:
            logger.error("======IdcDB get_module_list error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_module_by_id(self, module_id):
        try:
            self.cursor.execute(self.MODULE_LIST_SQL + " WHERE m.module_id = %s", (module_id,))
            row = self.cursor.fetchone()
            return self._module_dict(row) if row else None
        except Exception as err:
            logger.error("======IdcDB get_module_by_id error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_module_by_code(self, room_id, module_code, exclude_id=None):
        try:
            sql = "SELECT module_id, module_code FROM idc_module WHERE room_id=%s AND module_code=%s"
            params = [room_id, module_code]
            if exclude_id:
                sql += " AND module_id <> %s"
                params.append(exclude_id)
            self.cursor.execute(sql, tuple(params))
            row = self.cursor.fetchone()
            return {"module_id": row[0], "module_code": row[1]} if row else None
        except Exception as err:
            logger.error("======IdcDB get_module_by_code error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def add_module(self, data):
        try:
            data = waf(data)
            sql = """INSERT INTO idc_module
                     (room_id, module_code, module_name, physical_room, grid_cols, grid_rows, row_axis,
                      layout_version, remark, created_at, updated_at)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s, %s, %s)"""
            now = _now()
            self.cursor.execute(sql, (
                data.get("room_id"),
                data.get("module_code", ""),
                data.get("module_name", ""),
                data.get("physical_room") or "",
                data.get("grid_cols", 20),
                data.get("grid_rows", 10),
                data.get("row_axis", 0),
                data.get("remark") or "",
                now,
                now
            ))
            self.conn.commit()
            return self.cursor.lastrowid
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB add_module error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_module(self, data):
        try:
            data = waf(data)
            sql = """UPDATE idc_module
                     SET room_id=%s, module_code=%s, module_name=%s, physical_room=%s,
                         grid_cols=%s, grid_rows=%s, row_axis=%s, remark=%s,
                         layout_version = layout_version + 1, updated_at=%s
                     WHERE module_id=%s"""
            self.cursor.execute(sql, (
                data.get("room_id"),
                data.get("module_code", ""),
                data.get("module_name", ""),
                data.get("physical_room") or "",
                data.get("grid_cols", 20),
                data.get("grid_rows", 10),
                data.get("row_axis", 0),
                data.get("remark") or "",
                _now(),
                data.get("module_id")
            ))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB update_module error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def count_module_devices(self, module_id):
        try:
            self.cursor.execute("SELECT COUNT(*) FROM idc_device WHERE module_id=%s", (module_id,))
            return self.cursor.fetchone()[0]
        except Exception as err:
            logger.error("======IdcDB count_module_devices error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_module(self, module_id):
        try:
            self.cursor.execute("SELECT module_id FROM idc_module WHERE module_id=%s", (module_id,))
            if not self.cursor.fetchone():
                return "not_found"
            self.cursor.execute("DELETE FROM idc_cabinet WHERE module_id=%s", (module_id,))
            self.cursor.execute("DELETE FROM idc_module WHERE module_id=%s", (module_id,))
            self.conn.commit()
            return "success"
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB delete_module error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def bump_layout_version(self, module_id):
        try:
            self.cursor.execute(
                "UPDATE idc_module SET layout_version = layout_version + 1, updated_at=%s WHERE module_id=%s",
                (_now(), module_id)
            )
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB bump_layout_version error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def save_layout(self, module_id, expected_version, items):
        """保存模块布局（乐观锁 + 批量更新机柜位置/朝向 + 版本+1）"""
        try:
            self.cursor.execute("SELECT layout_version FROM idc_module WHERE module_id=%s FOR UPDATE", (module_id,))
            row = self.cursor.fetchone()
            if not row:
                return "not_found"
            if int(row[0]) != int(expected_version):
                return "conflict"
            for item in items:
                self.cursor.execute(
                    """UPDATE idc_cabinet SET grid_x=%s, grid_y=%s, orientation=%s
                       WHERE cabinet_id=%s AND module_id=%s""",
                    (item.get("grid_x"), item.get("grid_y"), item.get("orientation", 0),
                     item.get("cabinet_id"), module_id)
                )
            self.cursor.execute(
                "UPDATE idc_module SET layout_version = layout_version + 1, updated_at=%s WHERE module_id=%s",
                (_now(), module_id)
            )
            self.cursor.execute("SELECT layout_version FROM idc_module WHERE module_id=%s", (module_id,))
            version = self.cursor.fetchone()[0]
            self.conn.commit()
            return version
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB save_layout error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 机柜 ====================

    CABINET_LIST_SQL = """
        SELECT c.cabinet_id, c.module_id, c.cabinet_no, c.cabinet_name, c.description,
               c.u_height, c.rated_power_w, c.grid_x, c.grid_y, c.orientation, c.status,
               c.remark, c.created_at, c.updated_at,
               m.module_code, m.module_name, m.room_id,
               r.room_code, r.room_name,
               (SELECT COUNT(*) FROM idc_device d WHERE d.cabinet_id = c.cabinet_id) AS device_count,
               (SELECT COALESCE(SUM(d.end_u - d.start_u + 1), 0) FROM idc_device d
                 WHERE d.cabinet_id = c.cabinet_id AND d.start_u IS NOT NULL AND d.end_u IS NOT NULL) AS used_u,
               (SELECT COALESCE(SUM(dm.rated_power_w), 0) FROM idc_device d
                 LEFT JOIN idc_device_model dm ON dm.model_id = d.model_id
                 WHERE d.cabinet_id = c.cabinet_id) AS used_power_w
        FROM idc_cabinet c
        LEFT JOIN idc_module m ON m.module_id = c.module_id
        LEFT JOIN idc_room r ON r.room_id = m.room_id
    """

    def _cabinet_dict(self, row):
        item = _row_to_dict(self.cursor, row)
        u_height = item.get("u_height") or 0
        used_u = item.get("used_u") or 0
        rated_power = item.get("rated_power_w") or 0
        used_power = item.get("used_power_w") or 0
        item["room_code"] = item.get("room_code") or ""
        item["room_name"] = item.get("room_name") or ""
        item["module_code"] = item.get("module_code") or ""
        item["module_name"] = item.get("module_name") or ""
        item["device_count"] = item.get("device_count") or 0
        item["used_u"] = used_u
        item["free_u"] = max(0, u_height - used_u)
        item["usage_rate"] = int(round(used_u * 100.0 / u_height)) if u_height else 0
        item["used_power_w"] = used_power
        item["power_rate"] = int(round(used_power * 100.0 / rated_power)) if rated_power else 0
        item["power_over"] = bool(rated_power > 0 and used_power > rated_power)
        return item

    def get_cabinet_list(self, module_id=None, room_id=None):
        try:
            sql = self.CABINET_LIST_SQL
            where = []
            params = []
            if module_id:
                where.append("c.module_id = %s")
                params.append(module_id)
            if room_id:
                where.append("m.room_id = %s")
                params.append(room_id)
            if where:
                sql += " WHERE " + " AND ".join(where)
            sql += " ORDER BY c.cabinet_id ASC"
            self.cursor.execute(sql, tuple(params))
            return [self._cabinet_dict(row) for row in self.cursor.fetchall()]
        except Exception as err:
            logger.error("======IdcDB get_cabinet_list error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_cabinet_by_id(self, cabinet_id):
        try:
            self.cursor.execute(self.CABINET_LIST_SQL + " WHERE c.cabinet_id = %s", (cabinet_id,))
            row = self.cursor.fetchone()
            return self._cabinet_dict(row) if row else None
        except Exception as err:
            logger.error("======IdcDB get_cabinet_by_id error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_cabinet_by_no(self, module_id, cabinet_no, exclude_id=None):
        try:
            sql = "SELECT cabinet_id, cabinet_no FROM idc_cabinet WHERE module_id=%s AND cabinet_no=%s"
            params = [module_id, cabinet_no]
            if exclude_id:
                sql += " AND cabinet_id <> %s"
                params.append(exclude_id)
            self.cursor.execute(sql, tuple(params))
            row = self.cursor.fetchone()
            return {"cabinet_id": row[0], "cabinet_no": row[1]} if row else None
        except Exception as err:
            logger.error("======IdcDB get_cabinet_by_no error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_cabinet_by_grid(self, module_id, grid_x, grid_y, exclude_id=None):
        try:
            sql = "SELECT cabinet_id, cabinet_no FROM idc_cabinet WHERE module_id=%s AND grid_x=%s AND grid_y=%s"
            params = [module_id, grid_x, grid_y]
            if exclude_id:
                sql += " AND cabinet_id <> %s"
                params.append(exclude_id)
            self.cursor.execute(sql, tuple(params))
            row = self.cursor.fetchone()
            return {"cabinet_id": row[0], "cabinet_no": row[1]} if row else None
        except Exception as err:
            logger.error("======IdcDB get_cabinet_by_grid error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def add_cabinet(self, data):
        try:
            data = waf(data)
            sql = """INSERT INTO idc_cabinet
                     (module_id, cabinet_no, cabinet_name, description, u_height, rated_power_w,
                      grid_x, grid_y, orientation, status, remark, created_at, updated_at)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""
            now = _now()
            self.cursor.execute(sql, (
                data.get("module_id"), data.get("cabinet_no", ""), data.get("cabinet_name") or "",
                data.get("description") or "", data.get("u_height", 42), data.get("rated_power_w", 5000),
                data.get("grid_x"), data.get("grid_y"), data.get("orientation", 0),
                data.get("status", 1), data.get("remark") or "", now, now
            ))
            self.conn.commit()
            return self.cursor.lastrowid
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB add_cabinet error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_cabinet(self, data, bump_layout=False):
        try:
            data = waf(data)
            sql = """UPDATE idc_cabinet
                     SET module_id=%s, cabinet_no=%s, cabinet_name=%s, description=%s,
                         u_height=%s, rated_power_w=%s, grid_x=%s, grid_y=%s,
                         orientation=%s, status=%s, remark=%s, updated_at=%s
                     WHERE cabinet_id=%s"""
            self.cursor.execute(sql, (
                data.get("module_id"), data.get("cabinet_no", ""), data.get("cabinet_name") or "",
                data.get("description") or "", data.get("u_height", 42), data.get("rated_power_w", 5000),
                data.get("grid_x"), data.get("grid_y"), data.get("orientation", 0),
                data.get("status", 1), data.get("remark") or "", _now(), data.get("cabinet_id")
            ))
            if bump_layout and data.get("module_id"):
                self.cursor.execute(
                    "UPDATE idc_module SET layout_version = layout_version + 1, updated_at=%s WHERE module_id=%s",
                    (_now(), data.get("module_id"))
                )
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB update_cabinet error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_cabinet(self, cabinet_id, bump_layout=False):
        try:
            self.cursor.execute("SELECT module_id FROM idc_cabinet WHERE cabinet_id=%s", (cabinet_id,))
            row = self.cursor.fetchone()
            if not row:
                return "not_found"
            module_id = row[0]
            self.cursor.execute("DELETE FROM idc_cabinet WHERE cabinet_id=%s", (cabinet_id,))
            if bump_layout and module_id:
                self.cursor.execute(
                    "UPDATE idc_module SET layout_version = layout_version + 1, updated_at=%s WHERE module_id=%s",
                    (_now(), module_id)
                )
            self.conn.commit()
            return "success"
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB delete_cabinet error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def count_cabinet_devices(self, cabinet_id):
        try:
            self.cursor.execute("SELECT COUNT(*) FROM idc_device WHERE cabinet_id=%s", (cabinet_id,))
            return self.cursor.fetchone()[0]
        except Exception as err:
            logger.error("======IdcDB count_cabinet_devices error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_cabinet_devices(self, cabinet_id):
        try:
            sql = self.DEVICE_SELECT + " WHERE d.cabinet_id = %s ORDER BY d.start_u DESC"
            self.cursor.execute(sql, (cabinet_id,))
            return self._attach_u_conflicts([self._device_dict(row) for row in self.cursor.fetchall()])
        except Exception as err:
            logger.error("======IdcDB get_cabinet_devices error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_devices_by_module(self, module_id):
        try:
            sql = self.DEVICE_SELECT + " WHERE d.module_id = %s ORDER BY d.cabinet_id ASC, d.start_u DESC"
            self.cursor.execute(sql, (module_id,))
            return self._attach_u_conflicts([self._device_dict(row) for row in self.cursor.fetchall()])
        except Exception as err:
            logger.error("======IdcDB get_devices_by_module error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_device_by_cabinet_u(self, cabinet_id, start_u, end_u, exclude_device_id=None):
        """查询与 [start_u, end_u] 区间冲突的设备"""
        try:
            sql = """SELECT device_id, device_name, start_u, end_u FROM idc_device
                     WHERE cabinet_id=%s AND start_u <= %s AND end_u >= %s"""
            params = [cabinet_id, end_u, start_u]
            if exclude_device_id:
                sql += " AND device_id <> %s"
                params.append(exclude_device_id)
            sql += " LIMIT 1"
            self.cursor.execute(sql, tuple(params))
            row = self.cursor.fetchone()
            if not row:
                return None
            return {"device_id": row[0], "device_name": row[1], "start_u": row[2], "end_u": row[3]}
        except Exception as err:
            logger.error("======IdcDB get_device_by_cabinet_u error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 设备 ====================

    def _build_device_filters(self, filters, include_status=True, include_keyword=True):
        where = []
        params = []
        if include_keyword and filters.get("keyword"):
            kw = "%" + str(filters["keyword"]).strip() + "%"
            where.append("(d.device_name LIKE %s OR d.sn LIKE %s OR d.oob_mgmt_ip LIKE %s OR d.inband_mgmt_ip LIKE %s OR dm.model_name LIKE %s)")
            params.extend([kw, kw, kw, kw, kw])
        if filters.get("room_id"):
            where.append("d.room_id = %s")
            params.append(int(filters["room_id"]))
        if filters.get("module_id"):
            where.append("d.module_id = %s")
            params.append(int(filters["module_id"]))
        if filters.get("cabinet_id"):
            where.append("d.cabinet_id = %s")
            params.append(int(filters["cabinet_id"]))
        if filters.get("device_type"):
            where.append("dm.device_type = %s")
            params.append(filters["device_type"])
        if filters.get("model_id"):
            where.append("d.model_id = %s")
            params.append(int(filters["model_id"]))
        elif filters.get("model_name"):
            where.append("dm.model_name = %s")
            params.append(str(filters["model_name"]).strip())
        if include_status and filters.get("status") not in (None, ""):
            where.append("d.status = %s")
            params.append(int(filters["status"]))
        placed = filters.get("placed")
        if placed in ("placed", True, "true", "1"):
            where.append("d.cabinet_id IS NOT NULL")
        elif placed in ("unplaced", False, "false", "0"):
            where.append("d.cabinet_id IS NULL")
        return where, params

    def get_device_list(self, filters):
        """查询设备列表。不传 page/page_size 时返回全部；传了才分页（设备台账数据量大）"""
        try:
            filters = waf(filters or {})
            where, params = self._build_device_filters(filters)
            where_sql = (" WHERE " + " AND ".join(where)) if where else ""
            count_sql = """SELECT COUNT(*) FROM idc_device d
                           LEFT JOIN idc_device_model dm ON dm.model_id = d.model_id""" + where_sql
            self.cursor.execute(count_sql, tuple(params))
            total = self.cursor.fetchone()[0]
            sql = self.DEVICE_SELECT + where_sql + " ORDER BY d.device_id ASC"
            if filters.get("page") not in (None, "") or filters.get("page_size") not in (None, ""):
                page = int(filters.get("page") or 1)
                page_size = int(filters.get("page_size") or 20)
                offset = (page - 1) * page_size
                sql += " LIMIT %s OFFSET %s"
                self.cursor.execute(sql, tuple(params + [page_size, offset]))
                rows = [self._device_dict(row) for row in self.cursor.fetchall()]
                rows = self._attach_u_conflicts(rows)
                return {"list": rows, "total": total, "page": page, "page_size": page_size}
            self.cursor.execute(sql, tuple(params))
            rows = [self._device_dict(row) for row in self.cursor.fetchall()]
            rows = self._attach_u_conflicts(rows)
            return {"list": rows, "total": total}
        except Exception as err:
            logger.error("======IdcDB get_device_list error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_device_summary(self, filters):
        try:
            filters = waf(filters or {})
            where, params = self._build_device_filters(filters, include_status=False, include_keyword=False)
            where_sql = (" WHERE " + " AND ".join(where)) if where else ""
            sql = """SELECT d.status, COUNT(*) FROM idc_device d
                     LEFT JOIN idc_device_model dm ON dm.model_id = d.model_id""" + where_sql + " GROUP BY d.status"
            self.cursor.execute(sql, tuple(params))
            summary = {"total": 0, "idle": 0, "pre_rack": 0, "racked": 0, "pre_unrack": 0}
            for status, count in self.cursor.fetchall():
                summary["total"] += count
                if status == 0:
                    summary["idle"] = count
                elif status == 1:
                    summary["pre_rack"] = count
                elif status == 2:
                    summary["racked"] = count
                elif status == 3:
                    summary["pre_unrack"] = count
            return summary
        except Exception as err:
            logger.error("======IdcDB get_device_summary error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_device_by_id(self, device_id):
        try:
            self.cursor.execute(self.DEVICE_SELECT + " WHERE d.device_id = %s", (device_id,))
            row = self.cursor.fetchone()
            if not row:
                return None
            return self._attach_u_conflicts([self._device_dict(row)])[0]
        except Exception as err:
            logger.error("======IdcDB get_device_by_id error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_device_by_sn(self, sn, exclude_id=None):
        try:
            sql = "SELECT device_id, sn, device_name FROM idc_device WHERE sn=%s"
            params = [sn]
            if exclude_id:
                sql += " AND device_id <> %s"
                params.append(exclude_id)
            self.cursor.execute(sql, tuple(params))
            row = self.cursor.fetchone()
            return {"device_id": row[0], "sn": row[1], "device_name": row[2]} if row else None
        except Exception as err:
            logger.error("======IdcDB get_device_by_sn error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def add_device(self, data):
        try:
            data = waf(data)
            sql = """INSERT INTO idc_device
                     (device_name, status, sn, oob_mgmt_ip, inband_mgmt_ip, asset_no, is_company_asset,
                      model_id, room_id, module_id, cabinet_id, start_u, end_u, remark, created_at, updated_at)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""
            now = _now()
            self.cursor.execute(sql, (
                data.get("device_name", ""), data.get("status", 0), data.get("sn", ""),
                data.get("oob_mgmt_ip") or "", data.get("inband_mgmt_ip") or "",
                data.get("asset_no") or "", data.get("is_company_asset", 1),
                data.get("model_id"), data.get("room_id"), data.get("module_id"),
                data.get("cabinet_id"), data.get("start_u"), data.get("end_u"),
                data.get("remark") or "", now, now
            ))
            self.conn.commit()
            return self.cursor.lastrowid
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB add_device error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_device(self, data):
        try:
            data = waf(data)
            sql = """UPDATE idc_device
                     SET device_name=%s, sn=%s, oob_mgmt_ip=%s, inband_mgmt_ip=%s,
                         asset_no=%s, is_company_asset=%s, model_id=%s, end_u=%s, remark=%s, updated_at=%s
                     WHERE device_id=%s"""
            self.cursor.execute(sql, (
                data.get("device_name", ""), data.get("sn", ""),
                data.get("oob_mgmt_ip") or "", data.get("inband_mgmt_ip") or "",
                data.get("asset_no") or "", data.get("is_company_asset", 1),
                data.get("model_id"), data.get("end_u"), data.get("remark") or "",
                _now(), data.get("device_id")
            ))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB update_device error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_device(self, device_id):
        try:
            self.cursor.execute("DELETE FROM idc_device WHERE device_id=%s", (device_id,))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB delete_device error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_devices_by_type(self, device_type):
        """按型号类型批量删除设备台账（如 server），返回删除条数，失败返回 "failed" """
        try:
            self.cursor.execute(
                """DELETE d FROM idc_device d
                   JOIN idc_device_model m ON d.model_id = m.model_id
                   WHERE m.device_type = %s""", (device_type,))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB delete_devices_by_type error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def place_device(self, device_id, room_id, module_id, cabinet_id, start_u, end_u, status):
        try:
            sql = """UPDATE idc_device
                     SET room_id=%s, module_id=%s, cabinet_id=%s, start_u=%s, end_u=%s, status=%s, updated_at=%s
                     WHERE device_id=%s"""
            self.cursor.execute(sql, (room_id, module_id, cabinet_id, start_u, end_u, status, _now(), device_id))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB place_device error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def unplace_device(self, device_id, status=0):
        try:
            sql = """UPDATE idc_device
                     SET room_id=NULL, module_id=NULL, cabinet_id=NULL, start_u=NULL, end_u=NULL,
                         status=%s, updated_at=%s
                     WHERE device_id=%s"""
            self.cursor.execute(sql, (status, _now(), device_id))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB unplace_device error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def set_device_status(self, device_id, status):
        try:
            self.cursor.execute(
                "UPDATE idc_device SET status=%s, updated_at=%s WHERE device_id=%s",
                (status, _now(), device_id)
            )
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB set_device_status error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def count_devices_by_model(self, model_id):
        try:
            self.cursor.execute("SELECT COUNT(*) FROM idc_device WHERE model_id=%s", (model_id,))
            return self.cursor.fetchone()[0]
        except Exception as err:
            logger.error("======IdcDB count_devices_by_model error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def count_device_cables(self, sn):
        try:
            self.cursor.execute(
                "SELECT COUNT(*) FROM idc_cable WHERE a_device_sn=%s OR b_device_sn=%s", (sn, sn)
            )
            return self.cursor.fetchone()[0]
        except Exception as err:
            logger.error("======IdcDB count_device_cables error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 待录入设备 ====================

    def get_request_list(self, filters):
        try:
            filters = waf(filters or {})
            where = []
            params = []
            if filters.get("status"):
                where.append("status = %s")
                params.append(filters["status"])
            if filters.get("source"):
                where.append("source = %s")
                params.append(filters["source"])
            if filters.get("keyword"):
                kw = "%" + str(filters["keyword"]).strip() + "%"
                where.append("(sn LIKE %s OR device_name LIKE %s OR vendor LIKE %s OR model_name LIKE %s OR "
                             "oob_mgmt_ip LIKE %s OR inband_mgmt_ip LIKE %s OR asset_no LIKE %s OR remark LIKE %s)")
                params.extend([kw] * 8)
            sql = """SELECT request_id, sn, device_name, vendor, model_name, oob_mgmt_ip, inband_mgmt_ip,
                            asset_no, source, status, remark, handled_by, first_seen, last_seen
                     FROM idc_device_request"""
            if where:
                sql += " WHERE " + " AND ".join(where)
            sql += " ORDER BY request_id DESC"
            self.cursor.execute(sql, tuple(params))
            return [_row_to_dict(self.cursor, row) for row in self.cursor.fetchall()]
        except Exception as err:
            logger.error("======IdcDB get_request_list error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_request_by_id(self, request_id):
        try:
            sql = """SELECT request_id, sn, device_name, vendor, model_name, oob_mgmt_ip, inband_mgmt_ip,
                            asset_no, source, status, remark, handled_by, first_seen, last_seen
                     FROM idc_device_request WHERE request_id=%s"""
            self.cursor.execute(sql, (request_id,))
            row = self.cursor.fetchone()
            return _row_to_dict(self.cursor, row) if row else None
        except Exception as err:
            logger.error("======IdcDB get_request_by_id error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_requests(self, ids, status=None, remark=None, handled_by=None):
        try:
            ids = [int(i) for i in ids if i]
            if not ids:
                return 0
            sets = []
            params = []
            if status is not None:
                sets.append("status=%s")
                params.append(status)
            if remark is not None:
                sets.append("remark=%s")
                params.append(waf({"remark": remark})["remark"])
            if handled_by is not None:
                sets.append("handled_by=%s")
                params.append(handled_by)
            if not sets:
                return 0
            placeholders = ",".join(["%s"] * len(ids))
            sql = "UPDATE idc_device_request SET " + ", ".join(sets) + " WHERE request_id IN (" + placeholders + ")"
            self.cursor.execute(sql, tuple(params + ids))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB update_requests error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_request(self, request_id):
        try:
            self.cursor.execute("DELETE FROM idc_device_request WHERE request_id=%s", (request_id,))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB delete_request error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 设备台账同步（sabase 等定时任务用） ====================

    def get_device_sn_index(self):
        """台账 SN 索引 {sn: {device_id, device_name}}，失败返回 "failed" """
        try:
            self.cursor.execute(
                "SELECT device_id, sn, device_name FROM idc_device WHERE sn IS NOT NULL AND sn <> ''")
            index = {}
            for row in self.cursor.fetchall():
                sn = str(row[1]).strip()
                if sn:
                    index[sn] = {"device_id": row[0], "device_name": row[2]}
            return index
        except Exception as err:
            logger.error("======IdcDB get_device_sn_index error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_server_model_id(self, model_name, u_size, create=False):
        """
        按型号名取服务器型号 id，没有时 create=True 则以该型号名新建（device_type=server,
        rack_style=server, u_size=u_size）
        :return: model_id，未命中且不新建返回 None，失败返回 "failed"
        """
        try:
            self.cursor.execute(
                "SELECT model_id FROM idc_device_model WHERE model_name=%s", (model_name,))
            row = self.cursor.fetchone()
            if row:
                return row[0]
            if not create:
                return None
            now = _now()
            self.cursor.execute(
                """INSERT INTO idc_device_model
                   (model_name, device_type, rack_style, u_size, rated_power_w, created_at, updated_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (model_name, "server", "server", u_size, 0, now, now))
            self.conn.commit()
            return self.cursor.lastrowid
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB get_server_model_id error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def upsert_devices_batch(self, items):
        """
        批量新增/刷新设备台账（含上架位置），整批一条多值 INSERT ... ON DUPLICATE KEY UPDATE，
        避免 executemany 逐行往返

        - 新增：device_id 传 None（自增），status 按 item.status（2=上架 0=空闲）
        - 已有：device_id 传原值，按主键命中；device_name / created_at 不覆盖
        - sn 唯一键也参与判重，device_id 为 None 但 sn 已存在时同样走更新
        """
        try:
            now = _now()
            placeholder = "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            values = []
            for it in items:
                values.extend((
                    it.get("device_id"), it.get("device_name") or it["sn"], it.get("status", 0),
                    it["sn"], it.get("oob_mgmt_ip") or "", it.get("inband_mgmt_ip") or "",
                    it.get("asset_no") or "", it.get("is_company_asset", 1),
                    it.get("model_id"), it.get("room_id"), it.get("module_id"),
                    it.get("cabinet_id"), it.get("start_u"), it.get("end_u"),
                    it.get("remark") or "", now, now,
                ))
            sql = """INSERT INTO idc_device
                     (device_id, device_name, status, sn, oob_mgmt_ip, inband_mgmt_ip, asset_no,
                      is_company_asset, model_id, room_id, module_id, cabinet_id, start_u, end_u,
                      remark, created_at, updated_at)
                     VALUES """ + ", ".join([placeholder] * len(items)) + """
                     ON DUPLICATE KEY UPDATE
                         status=VALUES(status), oob_mgmt_ip=VALUES(oob_mgmt_ip),
                         inband_mgmt_ip=VALUES(inband_mgmt_ip), asset_no=VALUES(asset_no),
                         is_company_asset=VALUES(is_company_asset), model_id=VALUES(model_id),
                         room_id=VALUES(room_id), module_id=VALUES(module_id),
                         cabinet_id=VALUES(cabinet_id), start_u=VALUES(start_u),
                         end_u=VALUES(end_u), remark=VALUES(remark), updated_at=VALUES(updated_at)"""
            self.cursor.execute(sql, tuple(values))
            self.conn.commit()
            return len(items)
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB upsert_devices_batch error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_cabinet_device_occupancy(self):
        """
        台账中已上架设备（start_u 非空）的机柜占用，
        返回 {cabinet_id: [(start_u, end_u, device_id, sn)]}，失败返回 "failed"
        """
        try:
            self.cursor.execute(
                """SELECT cabinet_id, start_u, end_u, device_id, sn FROM idc_device
                   WHERE cabinet_id IS NOT NULL AND start_u IS NOT NULL""")
            occ = {}
            for cab_id, start_u, end_u, device_id, sn in self.cursor.fetchall():
                occ.setdefault(cab_id, []).append((start_u, end_u or start_u, device_id, sn))
            return occ
        except Exception as err:
            logger.error("======IdcDB get_cabinet_device_occupancy error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_or_create_network_model(self, model_name, rack_style="switch", u_size=1):
        """
        按型号名取网络设备型号 id，没有则以 device_type=网络设备 新建
        :return: (model_id, created) 或 ("failed", False)
        """
        try:
            self.cursor.execute(
                "SELECT model_id FROM idc_device_model WHERE model_name=%s", (model_name,))
            row = self.cursor.fetchone()
            if row:
                return row[0], False
            now = _now()
            self.cursor.execute(
                """INSERT INTO idc_device_model
                   (model_name, device_type, rack_style, u_size, rated_power_w, created_at, updated_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (model_name, "网络设备", rack_style, u_size, 0, now, now))
            self.conn.commit()
            return self.cursor.lastrowid, True
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB get_or_create_network_model error========\n%s", str(err))
            return "failed", False
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 待录入设备同步（Ocean 网络设备等定时任务用） ====================

    def get_request_sn_index(self):
        """待录入记录 SN 索引 {sn: {request_id, status}}；同 SN 多条时取 request_id 最新的一条"""
        try:
            self.cursor.execute(
                "SELECT request_id, sn, status FROM idc_device_request ORDER BY request_id ASC")
            index = {}
            for row in self.cursor.fetchall():
                sn = str(row[1] or "").strip()
                if sn:
                    index[sn] = {"request_id": row[0], "status": row[2]}
            return index
        except Exception as err:
            logger.error("======IdcDB get_request_sn_index error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def insert_requests_batch(self, items):
        """批量新增待录入记录，整批一条多值 INSERT，status=pending，first_seen/last_seen=now"""
        try:
            if not items:
                return 0
            now = _now()
            placeholder = "(%s, %s, %s, %s, %s, %s, %s, %s, 'pending', %s, %s, %s)"
            values = []
            for it in items:
                values.extend((
                    it["sn"], it.get("device_name") or "", it.get("vendor") or "",
                    it.get("model_name") or "", it.get("oob_mgmt_ip") or "",
                    it.get("inband_mgmt_ip") or "", it.get("asset_no") or "",
                    it.get("source") or "cmdb", it.get("remark") or "", now, now,
                ))
            sql = """INSERT INTO idc_device_request
                     (sn, device_name, vendor, model_name, oob_mgmt_ip, inband_mgmt_ip, asset_no,
                      source, status, remark, first_seen, last_seen)
                     VALUES """ + ", ".join([placeholder] * len(items))
            self.cursor.execute(sql, tuple(values))
            self.conn.commit()
            return len(items)
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB insert_requests_batch error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_requests_scan_batch(self, items):
        """
        批量刷新已有待录入记录的扫描字段与 remark/last_seen，status / source / first_seen 不动

        整批一条 UPDATE ... JOIN 临时 VALUES 行，避免 executemany 逐行往返
        """
        try:
            if not items:
                return 0
            now = _now()
            rows = []
            for it in items:
                rows.append((
                    it["request_id"], it.get("device_name") or "", it.get("vendor") or "",
                    it.get("model_name") or "", it.get("oob_mgmt_ip") or "",
                    it.get("inband_mgmt_ip") or "", it.get("asset_no") or "",
                    it.get("remark") or "", now,
                ))
            columns = """(request_id, device_name, vendor, model_name, oob_mgmt_ip, inband_mgmt_ip,
                          asset_no, remark, last_seen)"""
            placeholder = "ROW(%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            values = [v for row in rows for v in row]
            sql = "UPDATE idc_device_request AS r JOIN (VALUES " + \
                  ", ".join([placeholder] * len(rows)) + \
                  ") AS v " + columns + " ON r.request_id = v.request_id SET " + \
                  "r.device_name=v.device_name, r.vendor=v.vendor, r.model_name=v.model_name, " + \
                  "r.oob_mgmt_ip=v.oob_mgmt_ip, r.inband_mgmt_ip=v.inband_mgmt_ip, " + \
                  "r.asset_no=v.asset_no, r.remark=v.remark, r.last_seen=v.last_seen"
            self.cursor.execute(sql, tuple(values))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB update_requests_scan_batch error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_requests_by_ids(self, ids):
        """按 request_id 批量删除待录入记录，返回删除条数，失败返回 "failed" """
        try:
            ids = [int(i) for i in ids if i]
            if not ids:
                return 0
            placeholders = ",".join(["%s"] * len(ids))
            self.cursor.execute(
                "DELETE FROM idc_device_request WHERE request_id IN (" + placeholders + ")",
                tuple(ids))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB delete_requests_by_ids error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 布线 ====================

    CABLE_SELECT = """
        SELECT c.cable_id, c.cable_no, c.cable_type, c.status,
               c.a_end_type, c.a_device_sn, c.a_port_name, c.a_location,
               c.b_end_type, c.b_device_sn, c.b_port_name, c.b_location,
               c.length_m, c.route_text, c.operation_desc, c.remark,
               c.created_at, c.updated_at
        FROM idc_cable c
        LEFT JOIN idc_device ad ON ad.sn = c.a_device_sn
        LEFT JOIN idc_device_model adm ON adm.model_id = ad.model_id
        LEFT JOIN idc_cabinet ac ON ac.cabinet_id = ad.cabinet_id
        LEFT JOIN idc_device bd ON bd.sn = c.b_device_sn
        LEFT JOIN idc_device_model bdm ON bdm.model_id = bd.model_id
        LEFT JOIN idc_cabinet bc ON bc.cabinet_id = bd.cabinet_id
    """

    def _cable_dict(self, row, device_map):
        item = _row_to_dict(self.cursor, row)
        item["a_device"] = device_map.get(item.get("a_device_sn"))
        item["b_device"] = device_map.get(item.get("b_device_sn"))
        return item

    def get_cable_list(self, filters):
        try:
            filters = waf(filters or {})
            where = []
            params = []
            if filters.get("keyword"):
                kw = "%" + str(filters["keyword"]).strip() + "%"
                fields = [
                    "c.cable_no", "c.operation_desc", "c.remark", "c.a_port_name", "c.b_port_name",
                    "c.a_location", "c.b_location", "c.route_text",
                    "ad.device_name", "ad.sn", "adm.model_name", "ac.cabinet_no",
                    "bd.device_name", "bd.sn", "bdm.model_name", "bc.cabinet_no"
                ]
                where.append("(" + " OR ".join([f + " LIKE %s" for f in fields]) + ")")
                params.extend([kw] * len(fields))
            if filters.get("device_sn"):
                v = str(filters["device_sn"]).strip()
                where.append("(c.a_device_sn = %s OR c.b_device_sn = %s)")
                params.extend([v, v])
            if filters.get("room_id"):
                v = int(filters["room_id"])
                where.append("(ad.room_id = %s OR bd.room_id = %s)")
                params.extend([v, v])
            if filters.get("module_id"):
                v = int(filters["module_id"])
                where.append("(ad.module_id = %s OR bd.module_id = %s)")
                params.extend([v, v])
            if filters.get("cabinet_id"):
                v = int(filters["cabinet_id"])
                where.append("(ad.cabinet_id = %s OR bd.cabinet_id = %s)")
                params.extend([v, v])
            if filters.get("cable_type"):
                where.append("c.cable_type = %s")
                params.append(filters["cable_type"])
            if filters.get("status") not in (None, ""):
                where.append("c.status = %s")
                params.append(int(filters["status"]))
            sql = self.CABLE_SELECT
            if where:
                sql += " WHERE " + " AND ".join(where)
            sql += " ORDER BY c.cable_id ASC"
            self.cursor.execute(sql, tuple(params))
            rows = self.cursor.fetchall()
            cable_items = [_row_to_dict(self.cursor, row) for row in rows]
            device_sns = set()
            for item in cable_items:
                if item.get("a_device_sn"):
                    device_sns.add(item["a_device_sn"])
                if item.get("b_device_sn"):
                    device_sns.add(item["b_device_sn"])
            device_map = self._fetch_device_map_by_sn(device_sns)
            for item in cable_items:
                item["a_device"] = device_map.get(item.get("a_device_sn"))
                item["b_device"] = device_map.get(item.get("b_device_sn"))
            return cable_items
        except Exception as err:
            logger.error("======IdcDB get_cable_list error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_cable_by_id(self, cable_id):
        try:
            self.cursor.execute(self.CABLE_SELECT + " WHERE c.cable_id=%s", (cable_id,))
            row = self.cursor.fetchone()
            if not row:
                return None
            item = _row_to_dict(self.cursor, row)
            sns = [item.get("a_device_sn"), item.get("b_device_sn")]
            device_map = self._fetch_device_map_by_sn(sns)
            item["a_device"] = device_map.get(item.get("a_device_sn"))
            item["b_device"] = device_map.get(item.get("b_device_sn"))
            return item
        except Exception as err:
            logger.error("======IdcDB get_cable_by_id error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_cable_by_no(self, cable_no, exclude_id=None):
        try:
            sql = "SELECT cable_id, cable_no FROM idc_cable WHERE cable_no=%s"
            params = [cable_no]
            if exclude_id:
                sql += " AND cable_id <> %s"
                params.append(exclude_id)
            self.cursor.execute(sql, tuple(params))
            row = self.cursor.fetchone()
            return {"cable_id": row[0], "cable_no": row[1]} if row else None
        except Exception as err:
            logger.error("======IdcDB get_cable_by_no error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def add_cable(self, data):
        try:
            data = waf(data)
            sql = """INSERT INTO idc_cable
                     (cable_no, cable_type, status, a_end_type, a_device_sn, a_port_name, a_location,
                      b_end_type, b_device_sn, b_port_name, b_location, length_m, route_text,
                      operation_desc, remark, created_at, updated_at)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""
            now = _now()
            self.cursor.execute(sql, (
                data.get("cable_no"), data.get("cable_type"), data.get("status", 1),
                data.get("a_end_type", "device"), data.get("a_device_sn"), data.get("a_port_name") or "",
                data.get("a_location") or "", data.get("b_end_type", "device"), data.get("b_device_sn"),
                data.get("b_port_name") or "", data.get("b_location") or "", data.get("length_m"),
                data.get("route_text") or "", data.get("operation_desc") or "", data.get("remark") or "",
                now, now
            ))
            self.conn.commit()
            return self.cursor.lastrowid
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB add_cable error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_cable(self, data):
        try:
            data = waf(data)
            sql = """UPDATE idc_cable
                     SET cable_no=%s, cable_type=%s, a_end_type=%s, a_device_sn=%s, a_port_name=%s, a_location=%s,
                         b_end_type=%s, b_device_sn=%s, b_port_name=%s, b_location=%s,
                         length_m=%s, route_text=%s, operation_desc=%s, remark=%s, updated_at=%s
                     WHERE cable_id=%s"""
            self.cursor.execute(sql, (
                data.get("cable_no"), data.get("cable_type"), data.get("a_end_type", "device"),
                data.get("a_device_sn"), data.get("a_port_name") or "", data.get("a_location") or "",
                data.get("b_end_type", "device"), data.get("b_device_sn"), data.get("b_port_name") or "",
                data.get("b_location") or "", data.get("length_m"), data.get("route_text") or "",
                data.get("operation_desc") or "", data.get("remark") or "", _now(), data.get("cable_id")
            ))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB update_cable error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_cable(self, cable_id):
        try:
            self.cursor.execute("DELETE FROM idc_cable WHERE cable_id=%s", (cable_id,))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB delete_cable error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def transition_cable(self, cable_id, from_status, to_status):
        try:
            self.cursor.execute("SELECT status FROM idc_cable WHERE cable_id=%s", (cable_id,))
            row = self.cursor.fetchone()
            if not row:
                return "not_found"
            if int(row[0]) != int(from_status):
                return "invalid"
            self.cursor.execute(
                "UPDATE idc_cable SET status=%s, updated_at=%s WHERE cable_id=%s",
                (to_status, _now(), cable_id)
            )
            self.conn.commit()
            return "success"
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB transition_cable error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def confirm_remove_cable(self, cable_id):
        try:
            self.cursor.execute("SELECT status FROM idc_cable WHERE cable_id=%s", (cable_id,))
            row = self.cursor.fetchone()
            if not row:
                return "not_found"
            if int(row[0]) != 3:
                return "invalid"
            self.cursor.execute("DELETE FROM idc_cable WHERE cable_id=%s", (cable_id,))
            self.conn.commit()
            return "success"
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB confirm_remove_cable error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 设备型号 ====================

    def get_model_list(self):
        try:
            sql = """SELECT m.model_id, m.model_name, m.device_type, m.rack_style, m.u_size,
                            m.rated_power_w, m.created_at, m.updated_at,
                            (SELECT COUNT(*) FROM idc_device d WHERE d.model_id = m.model_id) AS ref_count
                     FROM idc_device_model m ORDER BY m.model_id ASC"""
            self.cursor.execute(sql)
            return [_row_to_dict(self.cursor, row) for row in self.cursor.fetchall()]
        except Exception as err:
            logger.error("======IdcDB get_model_list error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_model_by_id(self, model_id):
        try:
            sql = """SELECT m.model_id, m.model_name, m.device_type, m.rack_style, m.u_size,
                            m.rated_power_w, m.created_at, m.updated_at,
                            (SELECT COUNT(*) FROM idc_device d WHERE d.model_id = m.model_id) AS ref_count
                     FROM idc_device_model m WHERE m.model_id=%s"""
            self.cursor.execute(sql, (model_id,))
            row = self.cursor.fetchone()
            return _row_to_dict(self.cursor, row) if row else None
        except Exception as err:
            logger.error("======IdcDB get_model_by_id error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_model_by_name(self, model_name, exclude_id=None):
        try:
            sql = "SELECT model_id, model_name FROM idc_device_model WHERE model_name=%s"
            params = [model_name]
            if exclude_id:
                sql += " AND model_id <> %s"
                params.append(exclude_id)
            self.cursor.execute(sql, tuple(params))
            row = self.cursor.fetchone()
            return {"model_id": row[0], "model_name": row[1]} if row else None
        except Exception as err:
            logger.error("======IdcDB get_model_by_name error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def add_model(self, data):
        try:
            data = waf(data)
            sql = """INSERT INTO idc_device_model
                     (model_name, device_type, rack_style, u_size, rated_power_w, created_at, updated_at)
                     VALUES (%s, %s, %s, %s, %s, %s, %s)"""
            now = _now()
            self.cursor.execute(sql, (
                data.get("model_name", ""), data.get("device_type", ""),
                data.get("rack_style") or data.get("device_type") or "other",
                data.get("u_size", 1), data.get("rated_power_w", 0), now, now
            ))
            self.conn.commit()
            return self.cursor.lastrowid
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB add_model error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def update_model(self, data):
        try:
            data = waf(data)
            sql = """UPDATE idc_device_model
                     SET model_name=%s, device_type=%s, rack_style=%s, u_size=%s, rated_power_w=%s, updated_at=%s
                     WHERE model_id=%s"""
            self.cursor.execute(sql, (
                data.get("model_name", ""), data.get("device_type", ""),
                data.get("rack_style") or data.get("device_type") or "other",
                data.get("u_size", 1), data.get("rated_power_w", 0), _now(), data.get("model_id")
            ))
            # 型号 U 数变更时同步已上架设备的结束 U 位（end_u = start_u + u_size - 1），
            # 与型号修改同事务，避免型号和设备占用范围不一致
            self.cursor.execute(
                """UPDATE idc_device
                   SET end_u = start_u + %s - 1
                   WHERE model_id = %s AND start_u IS NOT NULL""",
                (data.get("u_size", 1), data.get("model_id"))
            )
            affected = self.cursor.rowcount
            self.conn.commit()
            return affected
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB update_model error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_model_layout_issues(self, model_id):
        """
        检查型号已上架设备在新 U 数下是否越界或与同机柜设备冲突
        :return: {"overflow": [device...], "conflict": [device...]}，失败返回 "failed"
        """
        try:
            self.cursor.execute(
                """SELECT d.device_id, d.device_name, d.sn, d.cabinet_id, d.start_u, d.end_u, c.u_height
                   FROM idc_device d LEFT JOIN idc_cabinet c ON c.cabinet_id = d.cabinet_id
                   WHERE d.model_id = %s AND d.cabinet_id IS NOT NULL AND d.start_u IS NOT NULL""",
                (model_id,))
            targets = self.cursor.fetchall()
            issues = {"overflow": [], "conflict": []}
            if not targets:
                return issues

            cabinet_ids = sorted({row[3] for row in targets})
            placeholders = ",".join(["%s"] * len(cabinet_ids))
            self.cursor.execute(
                """SELECT device_id, device_name, sn, cabinet_id, start_u, end_u
                   FROM idc_device WHERE cabinet_id IN (""" + placeholders + """)
                   AND start_u IS NOT NULL""", tuple(cabinet_ids))
            by_cabinet = {}
            for row in self.cursor.fetchall():
                by_cabinet.setdefault(row[3], []).append(row)

            for device_id, device_name, sn, cabinet_id, start_u, end_u, u_height in targets:
                start_u = int(start_u)
                end_u = int(end_u if end_u is not None else start_u)
                desc = {"device_id": device_id, "device_name": device_name or "", "sn": sn or "",
                        "start_u": start_u, "end_u": end_u}
                if u_height and end_u > int(u_height):
                    issues["overflow"].append(desc)
                for o_id, o_name, o_sn, _cab, o_start, o_end in by_cabinet.get(cabinet_id, []):
                    if o_id == device_id:
                        continue
                    o_end = int(o_end if o_end is not None else o_start)
                    if int(o_start) <= end_u and o_end >= start_u:
                        issues["conflict"].append(desc)
                        break
            return issues
        except Exception as err:
            logger.error("======IdcDB get_model_layout_issues error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_model(self, model_id):
        try:
            self.cursor.execute("DELETE FROM idc_device_model WHERE model_id=%s", (model_id,))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as err:
            self.conn.rollback()
            logger.error("======IdcDB delete_model error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()
