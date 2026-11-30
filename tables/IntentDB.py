from daos.database import mysqldb_netops
from utils.utils import waf
import json
import time
import logging

logger = logging.getLogger(__name__)

'''
意图规划数据库操作
对应表：intent（意图主表，含统一入参）
       + intent_binding（模板 × 厂商 × 转换脚本，一行一个绑定）
       + intent_binding_snapshot（脚本版本快照，只查看不回滚）
建表见 scripts/intent.sql

SQL 一律参数化，连接在 finally 中关闭，每个实例只能调用一次方法。
'''


def _loads(value, default):
    """JSON 列可能是字符串（低版本驱动）也可能已是对象，统一成 Python 值"""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return default
    return value if value is not None else default


class IntentDB(mysqldb_netops):
    """意图规划数据库操作类"""

    # ==================== 意图主表 ====================

    def getIntentList(self, data):
        """
        获取意图列表（不含脚本全文，只带每个绑定的模板与厂商）
        :param data: {keyword, arch_type, is_active, tid, page, page_size}
        :return: {list: [...], total: int} 或 "failed"
        """
        try:
            data = waf(data)
            keyword = data.get("keyword", "").strip()
            arch_type = data.get("arch_type", "").strip()
            is_active = data.get("is_active")
            tid = data.get("tid", "").strip()
            page = int(data.get("page", 1))
            page_size = int(data.get("page_size", 20))
            offset = (page - 1) * page_size

            # JOIN 的占位符排在 WHERE 之前，tid 参数必须先入列
            join_params = []
            tid_join = ""
            if tid:
                tid_join = "INNER JOIN intent_binding b ON i.iid = b.iid AND b.tid = %s"
                join_params.append(tid)

            where_parts = []
            where_params = []
            if keyword:
                where_parts.append("(i.name LIKE %s OR i.arch_type LIKE %s OR i.description LIKE %s)")
                like_kw = "%{}%".format(keyword)
                where_params.extend([like_kw, like_kw, like_kw])
            if arch_type:
                where_parts.append("i.arch_type = %s")
                where_params.append(arch_type)
            if is_active not in (None, ""):
                where_parts.append("i.is_active = %s")
                where_params.append(int(is_active))

            where_clause = " AND ".join(where_parts) if where_parts else "1=1"
            params = join_params + where_params

            count_sql = '''SELECT COUNT(DISTINCT i.iid) FROM intent i
                           {} WHERE {}'''.format(tid_join, where_clause)
            self.cursor.execute(count_sql, tuple(params))
            total = self.cursor.fetchone()[0]

            fields = ["id", "iid", "name", "arch_type", "description", "tags",
                      "is_active", "unit_size", "created_by", "updated_by",
                      "created_at", "updated_at"]
            list_sql = '''SELECT DISTINCT i.id, i.iid, i.name, i.arch_type, i.description, i.tags,
                                 i.is_active, i.unit_size, i.created_by, i.updated_by,
                                 i.created_at, i.updated_at
                          FROM intent i
                          {} WHERE {}
                          ORDER BY i.updated_at DESC
                          LIMIT %s OFFSET %s'''.format(tid_join, where_clause)
            self.cursor.execute(list_sql, tuple(params + [page_size, offset]))

            result_list = []
            for row in self.cursor.fetchall():
                item = dict(zip(fields, row))
                item["tags"] = _loads(item["tags"], [])
                item["bindings"] = []
                item["input_count"] = 0
                result_list.append(item)

            if result_list:
                iids = [item["iid"] for item in result_list]
                holders = ", ".join(["%s"] * len(iids))

                # 绑定概要：列表页只要模板、厂商、模式、顺序、版本，不要脚本全文
                self.cursor.execute(
                    '''SELECT iid, tid, vendor, mode, sort_order, version
                       FROM intent_binding WHERE iid IN ({})
                       ORDER BY sort_order, tid, vendor'''.format(holders),
                    tuple(iids))
                binding_map = {}
                for iid, b_tid, vendor, mode, sort_order, version in self.cursor.fetchall():
                    binding_map.setdefault(iid, []).append({
                        "tid": b_tid, "vendor": vendor, "mode": mode,
                        "order": sort_order, "version": version
                    })

                # 入参数量单独取，避免把 input_schema 全文带进列表
                self.cursor.execute(
                    "SELECT iid, input_schema FROM intent WHERE iid IN ({})".format(holders),
                    tuple(iids))
                count_map = {}
                for iid, schema in self.cursor.fetchall():
                    count_map[iid] = len(_loads(schema, []) or [])

                for item in result_list:
                    item["bindings"] = binding_map.get(item["iid"], [])
                    item["input_count"] = count_map.get(item["iid"], 0)

            return {"list": result_list, "total": total}

        except Exception as err:
            logger.error("======IntentDB getIntentList error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def getIntentDetail(self, data):
        """
        获取意图详情（主表 + 全部绑定，含脚本）
        :param data: {iid}
        :return: {..., bindings: [...]} 或 "failed"
        """
        try:
            data = waf(data)
            if not data.get("iid"):
                logger.error("IntentDB getIntentDetail 参数不足: iid")
                return "failed"

            detail = self._fetchDetail(data["iid"])
            return detail if detail else "failed"

        except Exception as err:
            logger.error("======IntentDB getIntentDetail error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def _fetchDetail(self, iid):
        """
        查意图详情（内部方法，不关连接，供 detail / duplicate 复用）
        :return: 字典 或 None
        """
        fields = ["id", "iid", "name", "arch_type", "description", "tags", "is_active",
                  "unit_size", "input_schema", "test_inputs",
                  "created_by", "updated_by", "created_at", "updated_at"]
        self.cursor.execute(
            '''SELECT id, iid, name, arch_type, description, tags, is_active,
                      unit_size, input_schema, test_inputs,
                      created_by, updated_by, created_at, updated_at
               FROM intent WHERE iid = %s''', (iid,))
        row = self.cursor.fetchone()
        if not row:
            return None

        detail = dict(zip(fields, row))
        detail["tags"] = _loads(detail["tags"], [])
        detail["input_schema"] = _loads(detail["input_schema"], [])
        detail["test_inputs"] = _loads(detail["test_inputs"], [])
        detail["bindings"] = self._fetchBindings(iid)
        return detail

    def _fetchBindings(self, iid):
        """查某意图的全部绑定（内部方法，不关连接）"""
        b_fields = ["id", "tid", "vendor", "mode", "order", "code",
                    "version", "created_at", "updated_at"]
        self.cursor.execute(
            '''SELECT id, tid, vendor, mode, sort_order, code,
                      version, created_at, updated_at
               FROM intent_binding WHERE iid = %s
               ORDER BY sort_order, tid, vendor''', (iid,))
        bindings = []
        for b_row in self.cursor.fetchall():
            item = dict(zip(b_fields, b_row))
            item["code"] = item["code"] or ""
            bindings.append(item)
        return bindings

    def saveIntent(self, data):
        """
        新建或更新意图（按 iid upsert），主表与绑定在同一事务内完成。

        绑定按 (tid, vendor) 对账：
            - 新增的插入，version 从 1 开始
            - 内容（code / mode / sort_order）有变化的更新并 version + 1，同时写快照
            - 内容没变的只刷新 updated_at，不升版本、不写快照
            - 提交里不再出现的绑定删除（快照保留）

        :param data: {iid, name, arch_type, description, tags, is_active, unit_size,
                      input_schema, test_inputs, updated_by, change_summary,
                      bindings: [{tid, vendor, mode, order, code}]}
        :return: {iid, bindings: [...], created: bool} 或 "failed"
        """
        try:
            data = waf(data)
            if not data.get("iid") or not data.get("name"):
                logger.error("IntentDB saveIntent 参数不足: iid, name")
                return "failed"

            iid = data["iid"]
            timestamp = str(int(time.time()))
            who = data.get("updated_by", "")

            self.cursor.execute("SELECT iid FROM intent WHERE iid = %s", (iid,))
            exists = self.cursor.fetchone() is not None

            tags_json = json.dumps(data.get("tags", []), ensure_ascii=False)
            schema_json = json.dumps(data.get("input_schema", []), ensure_ascii=False)
            tests_json = json.dumps(data.get("test_inputs", []), ensure_ascii=False)

            if exists:
                self.cursor.execute(
                    '''UPDATE intent SET name = %s, arch_type = %s, description = %s,
                              tags = %s, is_active = %s, unit_size = %s,
                              input_schema = %s, test_inputs = %s,
                              updated_by = %s, updated_at = %s
                       WHERE iid = %s''',
                    (data["name"], data.get("arch_type", ""), data.get("description", ""),
                     tags_json, int(data.get("is_active", 1)), int(data.get("unit_size", 1)),
                     schema_json, tests_json, who, timestamp, iid))
            else:
                self.cursor.execute(
                    '''INSERT INTO intent
                       (iid, name, arch_type, description, tags, is_active, unit_size,
                        input_schema, test_inputs, created_by, updated_by, created_at, updated_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)''',
                    (iid, data["name"], data.get("arch_type", ""), data.get("description", ""),
                     tags_json, int(data.get("is_active", 1)), int(data.get("unit_size", 1)),
                     schema_json, tests_json, who, who, timestamp, timestamp))

            self._syncBindings(iid, data.get("bindings") or [], who, timestamp,
                               data.get("change_summary", ""))

            self.conn.commit()
            return {"iid": iid, "created": not exists, "bindings": self._fetchBindings(iid)}

        except Exception as err:
            self.conn.rollback()
            logger.error("======IntentDB saveIntent error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def _syncBindings(self, iid, bindings, who, timestamp, change_summary=""):
        """
        绑定对账（内部方法，不提交不关连接，异常向上冒泡由调用方回滚）
        """
        self.cursor.execute(
            "SELECT tid, vendor, mode, sort_order, code, version FROM intent_binding WHERE iid = %s",
            (iid,))
        current = {}
        for tid, vendor, mode, sort_order, code, version in self.cursor.fetchall():
            current[(tid, vendor)] = {
                "mode": mode, "sort_order": sort_order,
                "code": code or "", "version": version
            }

        submitted = set()
        for b in bindings:
            tid = (b.get("tid") or "").strip()
            vendor = (b.get("vendor") or "").strip()
            if not tid or not vendor:
                raise ValueError("绑定缺少 tid 或 vendor")

            key = (tid, vendor)
            if key in submitted:
                raise ValueError("绑定重复：{} / {}".format(tid, vendor))
            submitted.add(key)

            code = b.get("code") or ""
            mode = b.get("mode") or "create"
            # 前端字段名是 order，落库列名是 sort_order
            sort_order = int(b.get("order", b.get("sort_order", 10)) or 10)
            old = current.get(key)

            if not old:
                self.cursor.execute(
                    '''INSERT INTO intent_binding
                       (iid, tid, vendor, mode, sort_order, code, version, created_at, updated_at)
                       VALUES (%s, %s, %s, %s, %s, %s, 1, %s, %s)''',
                    (iid, tid, vendor, mode, sort_order, code, timestamp, timestamp))
                self._saveSnapshot(iid, tid, vendor, 1, code, mode, sort_order,
                                   change_summary or "新建绑定", who, timestamp)
                continue

            changed = (old["code"] != code or old["mode"] != mode
                       or int(old["sort_order"]) != sort_order)
            if not changed:
                self.cursor.execute(
                    "UPDATE intent_binding SET updated_at = %s WHERE iid = %s AND tid = %s AND vendor = %s",
                    (timestamp, iid, tid, vendor))
                continue

            version = int(old["version"]) + 1
            self.cursor.execute(
                '''UPDATE intent_binding
                   SET mode = %s, sort_order = %s, code = %s, version = %s, updated_at = %s
                   WHERE iid = %s AND tid = %s AND vendor = %s''',
                (mode, sort_order, code, version, timestamp, iid, tid, vendor))
            self._saveSnapshot(iid, tid, vendor, version, code, mode, sort_order,
                               change_summary or "修改脚本", who, timestamp)

        # 提交里不再出现的绑定删除；快照留着，历史不丢
        for (tid, vendor) in current.keys():
            if (tid, vendor) not in submitted:
                self.cursor.execute(
                    "DELETE FROM intent_binding WHERE iid = %s AND tid = %s AND vendor = %s",
                    (iid, tid, vendor))

    def deleteIntent(self, data):
        """
        删除意图（软删除，设 is_active = 0；绑定与快照保留）
        :param data: {iid, updated_by?}
        :return: "success" 或 "failed"
        """
        try:
            data = waf(data)
            if not data.get("iid"):
                logger.error("IntentDB deleteIntent 参数不足: iid")
                return "failed"

            timestamp = str(int(time.time()))
            self.cursor.execute(
                "UPDATE intent SET is_active = 0, updated_by = %s, updated_at = %s WHERE iid = %s",
                (data.get("updated_by", ""), timestamp, data["iid"]))
            self.conn.commit()
            return "success"

        except Exception as err:
            self.conn.rollback()
            logger.error("======IntentDB deleteIntent error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def duplicateIntent(self, data):
        """
        复制意图（读源意图 + 以新 iid 写入，同一连接内完成）
        绑定一起复制，脚本版本重置为 1，不复制历史快照
        :param data: {iid（源意图）, new_iid, created_by?}
        :return: {iid: new_iid} 或 "failed"
        """
        try:
            data = waf(data)
            if not data.get("iid") or not data.get("new_iid"):
                logger.error("IntentDB duplicateIntent 参数不足: iid, new_iid")
                return "failed"

            source = self._fetchDetail(data["iid"])
            if not source:
                logger.error("IntentDB duplicateIntent 源意图不存在: {}".format(data["iid"]))
                return "failed"

            new_iid = data["new_iid"]
            who = data.get("created_by", "")
            timestamp = str(int(time.time()))

            self.cursor.execute(
                '''INSERT INTO intent
                   (iid, name, arch_type, description, tags, is_active, unit_size,
                    input_schema, test_inputs, created_by, updated_by, created_at, updated_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)''',
                (new_iid, source["name"] + "_copy", source["arch_type"],
                 source["description"] or "",
                 json.dumps(source["tags"], ensure_ascii=False),
                 int(source["is_active"]), int(source["unit_size"]),
                 json.dumps(source["input_schema"], ensure_ascii=False),
                 json.dumps(source["test_inputs"], ensure_ascii=False),
                 who, who, timestamp, timestamp))

            for b in source["bindings"]:
                self.cursor.execute(
                    '''INSERT INTO intent_binding
                       (iid, tid, vendor, mode, sort_order, code, version, created_at, updated_at)
                       VALUES (%s, %s, %s, %s, %s, %s, 1, %s, %s)''',
                    (new_iid, b["tid"], b["vendor"], b["mode"], int(b["order"]),
                     b["code"], timestamp, timestamp))
                self._saveSnapshot(new_iid, b["tid"], b["vendor"], 1, b["code"],
                                   b["mode"], int(b["order"]),
                                   "复制自 {}".format(data["iid"]), who, timestamp)

            self.conn.commit()
            return {"iid": new_iid}

        except Exception as err:
            self.conn.rollback()
            logger.error("======IntentDB duplicateIntent error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    # ==================== 版本快照 ====================

    def _saveSnapshot(self, iid, tid, vendor, version, code, mode, sort_order,
                      change_summary, who, timestamp):
        """写入脚本快照（内部方法，不提交不关连接）"""
        self.cursor.execute(
            '''INSERT INTO intent_binding_snapshot
               (iid, tid, vendor, version, code, mode, sort_order,
                change_summary, updated_by, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)''',
            (iid, tid, vendor, version, code, mode, sort_order,
             change_summary, who, timestamp))

    def getSnapshotList(self, data):
        """
        某条绑定的脚本版本列表（版本倒序，不含脚本全文）
        :param data: {iid, tid, vendor}
        :return: [...] 或 "failed"
        """
        try:
            data = waf(data)
            if not data.get("iid") or not data.get("tid") or not data.get("vendor"):
                logger.error("IntentDB getSnapshotList 参数不足: iid, tid, vendor")
                return "failed"

            fields = ["iid", "tid", "vendor", "version", "mode", "sort_order",
                      "change_summary", "updated_by", "updated_at"]
            self.cursor.execute(
                '''SELECT iid, tid, vendor, version, mode, sort_order,
                          change_summary, updated_by, updated_at
                   FROM intent_binding_snapshot
                   WHERE iid = %s AND tid = %s AND vendor = %s
                   ORDER BY version DESC''',
                (data["iid"], data["tid"], data["vendor"]))

            return [dict(zip(fields, row)) for row in self.cursor.fetchall()]

        except Exception as err:
            logger.error("======IntentDB getSnapshotList error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def getSnapshot(self, data):
        """
        指定版本的脚本快照详情
        :param data: {iid, tid, vendor, version}
        :return: {...} 或 "failed"
        """
        try:
            data = waf(data)
            if (not data.get("iid") or not data.get("tid")
                    or not data.get("vendor") or data.get("version") is None):
                logger.error("IntentDB getSnapshot 参数不足: iid, tid, vendor, version")
                return "failed"

            fields = ["iid", "tid", "vendor", "version", "code", "mode", "sort_order",
                      "change_summary", "updated_by", "updated_at"]
            self.cursor.execute(
                '''SELECT iid, tid, vendor, version, code, mode, sort_order,
                          change_summary, updated_by, updated_at
                   FROM intent_binding_snapshot
                   WHERE iid = %s AND tid = %s AND vendor = %s AND version = %s''',
                (data["iid"], data["tid"], data["vendor"], int(data["version"])))

            row = self.cursor.fetchone()
            if not row:
                return "failed"

            item = dict(zip(fields, row))
            item["code"] = item["code"] or ""
            return item

        except Exception as err:
            logger.error("======IntentDB getSnapshot error========\n{}".format(str(err)))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()
