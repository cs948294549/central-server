import pymysql
from config.config import Config

mysql_cfg = Config.mysql_config
sabase_cfg = Config.sabase_config

class mysqldb_sabase:
    """SABase 服务器位置库（只读用途为主）"""
    def __init__(self):
        self.conn = pymysql.connect(host=sabase_cfg["db_host"], user=sabase_cfg["db_user"],
                                    password=sabase_cfg["db_token"],
                                    port=sabase_cfg["db_port"],
                                    database=sabase_cfg["db_name"], charset="utf8mb4")
        self.cursor = self.conn.cursor(pymysql.cursors.DictCursor)

    def ping(self):
        self.conn.ping(reconnect=True)
        self.cursor = self.conn.cursor(pymysql.cursors.DictCursor)

class mysqldb_netops:
    def __init__(self):
        self.conn = pymysql.connect(host=mysql_cfg["db_host"], user=mysql_cfg["db_user"],
                                    password=mysql_cfg["db_token"],
                                    port=mysql_cfg["db_port"],
                                    database=mysql_cfg["db_name"], charset="utf8")
        self.cursor = self.conn.cursor()

    def ping(self):
        self.conn.ping(reconnect=True)
        self.cursor = self.conn.cursor()


