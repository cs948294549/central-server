# central-server 后端开发手册

面向新加入的 AI / 开发者的精简开发说明。

## 1. 技术栈

- Python 3 + Flask + PyMySQL（MySQL）
- 入口：`main.py`，创建 Flask 应用在 `core/app.py` 的 `create_app()`
- 统一响应：`api/api_response.py` 的 `APIResponse`，格式 `{code, message, timestamp, data}`
- 路由统一 POST JSON，认证与 URL 权限在 `core/app.py` 的 `before_request` 中处理，用户信息在 `g.user`

## 2. 目录结构

```
main.py                 # 启动入口：调度器、WebSocket、Syslog、数据采集、Flask
core/
├── app.py              # Flask 应用创建、蓝图注册、认证/权限中间件
├── logger.py           # 日志
└── scheduler.py        # 定时任务调度
api/                    # 路由层：只做参数读取、调用 function、返回 APIResponse
├── api_response.py     # 统一响应封装
└── api_<模块>.py       # 每个业务模块一个蓝图，在 core/app.py 注册
function_<模块>/         # 业务层：参数校验、业务规则、调用 table 方法
tables/                 # 数据层：直接操作数据库，每个模块一个 XxxDB.py
daos/
└── database.py         # mysqldb_netops：PyMySQL 连接封装
config/                 # 配置
scripts/
├── db_create.sql       # 全量建表与初始化数据
├── db_page.sql         # 页面与接口权限初始化
└── *.sql / *.py        # 临时/专项脚本
tasks/                  # 定时任务
services/               # 常驻服务
utils/                  # 公共工具（waf、装饰器等）
lib_*/                  # 协议/设备相关库
```

## 3. 强制分层约定

```
api/api_xxx.py  →  function_xxx/func_xxx.py  →  tables/XxxDB.py  →  MySQL
```

- **api 层**：只能调用 function 层函数，不能直接 import table 或操作数据库。
- **function 层**：负责参数校验、业务规则、状态流转、调用 table 方法；不直接写 SQL。
- **table 层**：继承 `daos.database.mysqldb_netops`，直接执行 SQL，返回查询结果或状态字符串/字典。
- 新增模块按此三层建文件，不要跨层调用。

## 4. 数据库使用注意事项（重要）

`mysqldb_netops` 在 `__init__` 中创建连接和游标，**每个 table 方法执行完必须在 `finally` 中关闭游标和连接**：

```python
from daos.database import mysqldb_netops
from utils.utils import waf

class XxxDB(mysqldb_netops):
    def get_list(self, query):
        try:
            query = waf(query)
            self.cursor.execute("SELECT ... WHERE a=%s", (query.get("a"),))
            return self.cursor.fetchall()
        except Exception as err:
            logger.error("... error: %s", err)
            return "failed"
        finally:
            self.cursor.close()
            self.conn.close()
```

- **一个实例只调用一次方法**：方法结束连接已关闭，不能复用同一个 `db` 实例继续调用第二个方法；function 层需要多次查询时，每次新建 `XxxDB()` 或在一个 table 方法里完成。
- 写操作记得 `self.conn.commit()`，异常时 `self.conn.rollback()`。
- 需要事务/乐观锁的操作（如批量布局保存）放在同一个 table 方法内完成，用 `SELECT ... FOR UPDATE` + commit/rollback。
- SQL 一律参数化 `%s`，不要拼接用户输入。
- 时间字段项目约定为 `VARCHAR(10)` 存 10 位秒级时间戳字符串，不使用 `DATETIME`。
- 查询结果里的 `datetime` / `Decimal` 需转成可 JSON 序列化的值（参考 `tables/IdcDB.py` 的 `_fmt`）。

## 5. 新增功能流程

1. **建表**：先写 `scripts/<模块>_create.sql` 并执行，确认无误后合并到 `scripts/db_create.sql`；时间字段用 `VARCHAR(10)`。
2. **table 层**：新增 `tables/XxxDB.py`，继承 `mysqldb_netops`，实现查询/新增/更新/删除方法，方法内 `try/except/finally` 关闭连接。
3. **function 层**：新增 `function_<模块>/func_xxx.py`，做参数校验、业务判断，调用 table 方法；统一返回：
   - 成功：`{"status": "success", "data": ..., "message": "..."}`
   - 失败：`{"status": "failed", "code": 400, "message": "..."}`
   - 不存在：`{"status": "not_found", "code": 404, "message": "..."}`
   - 冲突：`{"status": "conflict", "code": 409, "message": "..."}`
   - 可在 `function_<模块>/__init__.py` 统一导出函数。
4. **api 层**：新增 `api/api_<模块>.py`，创建 Blueprint（如 `url_prefix='/idc'`），路由中读取 `request.json`、调用 function、用 `APIResponse` 返回；不要直接操作 DB。
5. **注册蓝图**：在 `core/app.py` 中 import 并 `app.register_blueprint(xxx_bp)`。
6. **权限**：新页面和接口需要在数据库 `pages` / `pages_uri` 中配置（初始化脚本参考 `scripts/db_page.sql`）；读接口 `privilege='0'`，写接口 `privilege='1'`。
7. **校验**：改完运行 `python3 -m py_compile <文件>` 做语法检查；不要本地启动服务或连库验证，由用户自行测试。
8. **回复**：中文说明改了哪些文件、接口路径、表结构、需要用户执行的 SQL 或配置。

## 6. 约定与注意

- 接口参数和返回字段统一 snake_case，前端字段与后端保持一致。
- 列表查询默认不分页，数据量大的表（如设备台账）才按 `page` / `page_size` 分页。
- API 异常用 `APIResponse.server_error(message="接口异常，异常原因:...")` 兜底。
- 使用 `g.user` 时注意排除路由（登录、健康检查等），见 `core/app.py`。
- 公共返回/计算工具可放 `function_<模块>/common.py`，避免重复。
- 不要替用户执行 git commit、部署或启动服务；只做代码修改与语法校验。
- 改动后确认：api 未直接碰 DB、function 未写 SQL、table 方法已关闭连接、蓝图已注册、SQL 与字段一致。
