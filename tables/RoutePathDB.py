from daos.database import mysqldb_netops
from utils.utils import waf
import time
import json
import logging

logger = logging.getLogger(__name__)

'''
-- 路由路径查询记录表
CREATE TABLE route_path_record (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',
    src VARCHAR(64) NOT NULL COMMENT '源IP',
    dst VARCHAR(64) NOT NULL COMMENT '目标IP',
    nodes LONGTEXT NULL COMMENT '节点JSON: [{ip, sysname, hop}]',
    links LONGTEXT NULL COMMENT '链路JSON: [{source, source_if, target, target_if, nexthop, hop}]',
    node_count INT NOT NULL DEFAULT 0 COMMENT '节点数量',
    link_count INT NOT NULL DEFAULT 0 COMMENT '链路数量',
    operator VARCHAR(100) DEFAULT NULL COMMENT '查询人',
    created_at VARCHAR(10) NOT NULL COMMENT '查询时间(10位时间戳)',
    INDEX idx_src_dst (src, dst),
    INDEX idx_created_at (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='路由路径查询记录表';
'''


class RoutePathDB(mysqldb_netops):
    """路由路径查询记录数据库操作类"""

    def add_record(self, src, dst, result, operator=""):
        """
        保存一次路由路径查询记录
        :param src: 源IP
        :param dst: 目标IP
        :param result: path_detect 返回的 {nodes, links}
        :param operator: 查询人
        :return: "success" 或 "failed"
        """
        try:
            nodes = result.get("nodes", []) if isinstance(result, dict) else []
            links = result.get("links", []) if isinstance(result, dict) else []
            sql = '''INSERT INTO route_path_record
                     (src, dst, nodes, links, node_count, link_count, operator, created_at)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, %s)'''
            params = (
                src,
                dst,
                json.dumps(nodes, ensure_ascii=False),
                json.dumps(links, ensure_ascii=False),
                len(nodes),
                len(links),
                operator,
                str(int(time.time()))
            )
            self.cursor.execute(sql, params)
            self.conn.commit()
            return "success"
        except Exception as e:
            self.conn.rollback()
            logger.error(f"保存路由路径查询记录失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_records(self, searchKey):
        """
        查询记录列表（分页，不含 nodes/links 大字段）
        :param searchKey: {src, dst, operator, start_time, end_time, page, page_size}
        :return: {"list": [...], "total": n} 或 "failed"
        """
        try:
            searchKey = waf(searchKey) if isinstance(searchKey, dict) else {}
            conditions = []
            params = []
            if searchKey.get("src"):
                conditions.append("src = %s")
                params.append(searchKey["src"])
            if searchKey.get("dst"):
                conditions.append("dst = %s")
                params.append(searchKey["dst"])
            if searchKey.get("operator"):
                conditions.append("operator LIKE %s")
                params.append("%{}%".format(searchKey["operator"]))
            if searchKey.get("start_time"):
                conditions.append("created_at >= %s")
                params.append(str(searchKey["start_time"]))
            if searchKey.get("end_time"):
                conditions.append("created_at <= %s")
                params.append(str(searchKey["end_time"]))
            where = (" WHERE " + " AND ".join(conditions)) if conditions else ""

            try:
                page = max(int(searchKey.get("page", 1)), 1)
                page_size = min(max(int(searchKey.get("page_size", 20)), 1), 200)
            except (ValueError, TypeError):
                page = 1
                page_size = 20

            count_sql = "SELECT COUNT(*) FROM route_path_record" + where
            self.cursor.execute(count_sql, tuple(params))
            total = self.cursor.fetchone()[0]

            sql = ("SELECT id, src, dst, node_count, link_count, operator, created_at "
                   "FROM route_path_record" + where +
                   " ORDER BY id DESC LIMIT %s OFFSET %s")
            self.cursor.execute(sql, tuple(params + [page_size, (page - 1) * page_size]))
            rows = self.cursor.fetchall()
            proper = ["id", "src", "dst", "node_count", "link_count", "operator", "created_at"]
            result = []
            for row in rows:
                item = {}
                for idx in range(len(proper)):
                    item[proper[idx]] = row[idx] if row[idx] is not None else ""
                result.append(item)
            return {"list": result, "total": total}
        except Exception as e:
            logger.error(f"查询路由路径记录失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_record(self, record_id):
        """按 ID 查询单条记录详情（含 nodes/links）"""
        try:
            sql = ("SELECT id, src, dst, nodes, links, node_count, link_count, operator, created_at "
                   "FROM route_path_record WHERE id = %s")
            self.cursor.execute(sql, (record_id,))
            row = self.cursor.fetchone()
            if not row:
                return None
            proper = ["id", "src", "dst", "nodes", "links", "node_count", "link_count", "operator", "created_at"]
            item = {}
            for idx in range(len(proper)):
                item[proper[idx]] = row[idx] if row[idx] is not None else ""
            for key in ["nodes", "links"]:
                try:
                    item[key] = json.loads(item[key]) if item[key] else []
                except Exception:
                    item[key] = []
            return item
        except Exception as e:
            logger.error(f"查询路由路径记录详情失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def delete_records(self, ids):
        """
        批量删除记录
        :param ids: ID 列表
        :return: 删除行数 或 "failed"
        """
        try:
            ids = [int(i) for i in ids]
            if len(ids) == 0:
                return 0
            placeholders = ",".join(["%s"] * len(ids))
            sql = "DELETE FROM route_path_record WHERE id IN ({})".format(placeholders)
            self.cursor.execute(sql, tuple(ids))
            self.conn.commit()
            return self.cursor.rowcount
        except Exception as e:
            self.conn.rollback()
            logger.error(f"删除路由路径记录失败: {e}")
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()
