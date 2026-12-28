import logging

from daos.database import mysqldb_sabase

logger = logging.getLogger(__name__)


class SabaseDB(mysqldb_sabase):
    """SABase 库读取，目前只读 servers 表（服务器基本信息与 U 位）"""

    def get_model_configs(self):
        """
        取 server_model_config 的型号实际 U 数
        :return: {model_name(小写): {"name": 原样型号名, "u_height": 实际U数}}，失败返回 "failed"
        """
        try:
            self.cursor.execute("SELECT model_name, u_height FROM server_model_config")
            configs = {}
            for row in self.cursor.fetchall():
                name = str(row.get("model_name") or "").strip()
                u_height = row.get("u_height")
                if name and u_height:
                    configs[name.lower()] = {"name": name, "u_height": int(u_height)}
            return configs
        except Exception as err:
            logger.error("======SabaseDB get_model_configs error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()

    def get_servers(self):
        """取 servers 全表，返回 dict 列表，失败返回 "failed"

        用 SELECT * 而不是列清单：sabase 运维侧会加字段，这里只取需要的列，
        具体字段映射放在任务里按需读取，避免表结构变更导致查询整体报错
        """
        try:
            self.cursor.execute("SELECT * FROM servers")
            return list(self.cursor.fetchall())
        except Exception as err:
            logger.error("======SabaseDB get_servers error========\n%s", str(err))
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()
