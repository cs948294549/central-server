"""
Agent 管理平台数据读写

对应 6 张表，建表脚本见 scripts/db_create.sql（Agent 管理平台表一节）：
  agent_endpoints      角色路由表
  agent_tasks          任务表
  agent_sessions       会话登记表
  agent_todos          todo 当前状态表
  agent_todo_versions  todo 提交快照表
  agent_interactions   交互记录表

设计文档：projects/claude_agent/docs/AGENT_SCHEDULING.md
"""
import json
import logging
import time

from daos.database import mysqldb_netops

logger = logging.getLogger(__name__)


def _now():
    """10 位时间戳字符串，与表里的 VARCHAR(10) 对齐"""
    return str(int(time.time()))


def _loads(value, default=None):
    """JSON 列反序列化，脏数据不让它炸整个查询"""
    if not value:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        logger.warning(f"JSON 解析失败: {str(value)[:100]}")
        return default


def _dumps(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


class AgentDB(mysqldb_netops):
    """Agent 平台数据读写"""

    # ------------------------------------------------------------------
    # 通用
    # ------------------------------------------------------------------
    def _rows(self, sql, params=None):
        self.ping()
        self.cursor.execute(sql, params or ())
        cols = [c[0] for c in self.cursor.description]
        return [dict(zip(cols, row)) for row in self.cursor.fetchall()]

    def _row(self, sql, params=None):
        rows = self._rows(sql, params)
        return rows[0] if rows else None

    def _exec(self, sql, params=None):
        """执行写操作，返回影响行数；失败回滚并抛出"""
        self.ping()
        try:
            affected = self.cursor.execute(sql, params or ())
            self.conn.commit()
            return affected
        except Exception:
            self.conn.rollback()
            raise

    # ==================================================================
    # agent_endpoints
    # ==================================================================
    ENDPOINT_COLUMNS = [
        "id", "role", "label", "description", "endpoint", "auth_token",
        "max_concurrent", "todo_timeout", "enable",
        "created_at", "updated_at",
    ]

    def get_endpoints(self, enable_only=False):
        sql = f"SELECT {','.join(self.ENDPOINT_COLUMNS)} FROM agent_endpoints"
        if enable_only:
            sql += " WHERE enable=1"
        sql += " ORDER BY role"
        return self._rows(sql)

    def get_endpoint(self, role):
        """按角色查容器地址；停用的角色也能查到，由调用方判断 enable"""
        return self._row(
            f"SELECT {','.join(self.ENDPOINT_COLUMNS)} FROM agent_endpoints WHERE role=%s",
            (role,),
        )

    def add_endpoint(self, data):
        return self._exec(
            "INSERT INTO agent_endpoints"
            " (role, label, description, endpoint, auth_token, max_concurrent, todo_timeout, enable, created_at)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                data["role"], data["label"], data.get("description") or None,
                data["endpoint"],
                data.get("auth_token") or None,
                int(data.get("max_concurrent", 5)),
                int(data.get("todo_timeout", 1800)),
                1 if data.get("enable", True) else 0,
                _now(),
            ),
        )

    def update_endpoint(self, role, data):
        fields, params = [], []
        for key in ("label", "description", "endpoint", "auth_token",
                    "max_concurrent", "todo_timeout", "enable"):
            if key not in data:
                continue
            fields.append(f"{key}=%s")
            if key == "enable":
                params.append(1 if data[key] else 0)
            elif key in ("max_concurrent", "todo_timeout"):
                params.append(int(data[key]))
            else:
                params.append(data[key] or None)
        if not fields:
            return 0
        fields.append("updated_at=%s")
        params.extend([_now(), role])
        return self._exec(
            f"UPDATE agent_endpoints SET {','.join(fields)} WHERE role=%s", tuple(params)
        )

    def delete_endpoint(self, role):
        return self._exec("DELETE FROM agent_endpoints WHERE role=%s", (role,))

    # ==================================================================
    # agent_tasks
    # ==================================================================
    TASK_COLUMNS = [
        "id", "task_id", "description", "trace_id", "teamleader_session_id",
        "todo_version", "status", "result", "created_by",
        "created_at", "updated_at", "finished_at",
    ]

    def add_task(self, task_id, description, trace_id, created_by=None):
        return self._exec(
            "INSERT INTO agent_tasks (task_id, description, trace_id, created_by, created_at)"
            " VALUES (%s,%s,%s,%s,%s)",
            (task_id, description, trace_id, created_by, _now()),
        )

    def get_task(self, task_id):
        return self._row(
            f"SELECT {','.join(self.TASK_COLUMNS)} FROM agent_tasks WHERE task_id=%s",
            (task_id,),
        )

    def list_tasks(self, status=None, limit=50):
        sql = f"SELECT {','.join(self.TASK_COLUMNS)} FROM agent_tasks"
        params = []
        if status:
            sql += " WHERE status=%s"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT %s"
        params.append(int(limit))
        return self._rows(sql, tuple(params))

    def set_task_teamleader(self, task_id, session_id):
        return self._exec(
            "UPDATE agent_tasks SET teamleader_session_id=%s, status='running', updated_at=%s"
            " WHERE task_id=%s",
            (session_id, _now(), task_id),
        )

    def update_task_status(self, task_id, status, result=None):
        now = _now()
        if status in ("done", "failed"):
            return self._exec(
                "UPDATE agent_tasks SET status=%s, result=%s, updated_at=%s, finished_at=%s"
                " WHERE task_id=%s",
                (status, result, now, now, task_id),
            )
        return self._exec(
            "UPDATE agent_tasks SET status=%s, updated_at=%s WHERE task_id=%s",
            (status, now, task_id),
        )

    def bump_todo_version(self, task_id, base_version):
        """
        版本号 +1，带乐观锁

        WHERE 带上 todo_version=base_version，并发提交时第二个会影响 0 行，
        调用方据此拒绝，避免两次提交都基于同一个旧版本。
        """
        affected = self._exec(
            "UPDATE agent_tasks SET todo_version=todo_version+1, updated_at=%s"
            " WHERE task_id=%s AND todo_version=%s",
            (_now(), task_id, int(base_version)),
        )
        return affected > 0

    # ==================================================================
    # agent_sessions
    # ==================================================================
    SESSION_COLUMNS = [
        "id", "session_id", "task_id", "role", "session_role", "endpoint",
        "responsibility", "busy", "current_todo_id",
        "created_at", "last_active_at", "closed_at",
    ]

    def add_session(self, session_id, task_id, role, endpoint,
                    session_role="member", responsibility=None):
        now = _now()
        return self._exec(
            "INSERT INTO agent_sessions"
            " (session_id, task_id, role, session_role, endpoint, responsibility,"
            "  created_at, last_active_at)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (session_id, task_id, role, session_role, endpoint, responsibility, now, now),
        )

    def get_session(self, session_id):
        return self._row(
            f"SELECT {','.join(self.SESSION_COLUMNS)} FROM agent_sessions WHERE session_id=%s",
            (session_id,),
        )

    def list_sessions(self, task_id=None, role=None, active_only=False):
        sql = f"SELECT {','.join(self.SESSION_COLUMNS)} FROM agent_sessions WHERE 1=1"
        params = []
        if task_id:
            sql += " AND task_id=%s"
            params.append(task_id)
        if role:
            sql += " AND role=%s"
            params.append(role)
        if active_only:
            sql += " AND closed_at IS NULL"
        sql += " ORDER BY id"
        return self._rows(sql, tuple(params))

    def set_session_busy(self, session_id, busy, todo_id=None):
        """
        标记忙闲

        置忙时带乐观锁（AND busy=0），防止两个调度循环同时把一条消息
        发给同一个 session —— 容器侧同 session 并发会把上下文写乱。
        """
        now = _now()
        if busy:
            affected = self._exec(
                "UPDATE agent_sessions SET busy=1, current_todo_id=%s, last_active_at=%s"
                " WHERE session_id=%s AND busy=0",
                (todo_id, now, session_id),
            )
            return affected > 0
        self._exec(
            "UPDATE agent_sessions SET busy=0, current_todo_id=NULL, last_active_at=%s"
            " WHERE session_id=%s",
            (now, session_id),
        )
        return True

    def close_sessions(self, task_id):
        return self._exec(
            "UPDATE agent_sessions SET closed_at=%s, busy=0, current_todo_id=NULL"
            " WHERE task_id=%s AND closed_at IS NULL",
            (_now(), task_id),
        )

    def reset_all_busy(self):
        """平台重启时清理残留的 busy 标记（内存里的流已经没了）"""
        return self._exec(
            "UPDATE agent_sessions SET busy=0, current_todo_id=NULL WHERE busy=1"
        )

    # ==================================================================
    # agent_todos
    # ==================================================================
    TODO_COLUMNS = [
        "id", "task_id", "todo_id", "todo_type", "title", "content", "deps",
        "assignee_session_id", "status", "result", "error", "created_version",
        "created_at", "dispatched_at", "finished_at",
    ]

    def _todo_row(self, row):
        if row:
            row["deps"] = _loads(row.get("deps"), [])
        return row

    def add_todo(self, task_id, todo, version):
        return self._exec(
            "INSERT INTO agent_todos"
            " (task_id, todo_id, todo_type, title, content, deps, assignee_session_id,"
            "  created_version, created_at)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                task_id, todo["id"], todo.get("type", "action"),
                todo.get("title"), todo["content"],
                _dumps(todo.get("deps") or []),
                todo["assignee_session_id"], int(version), _now(),
            ),
        )

    def update_todo(self, task_id, todo):
        """
        修改 todo 内容

        只改未开始的（status='pending'）。已派发或已完成的不能改内容，
        否则会出现"结果对应的是哪版内容"说不清的问题。
        """
        fields, params = [], []
        mapping = {
            "title": "title", "content": "content",
            "assignee_session_id": "assignee_session_id", "type": "todo_type",
        }
        for key, col in mapping.items():
            if key in todo:
                fields.append(f"{col}=%s")
                params.append(todo[key])
        if "deps" in todo:
            fields.append("deps=%s")
            params.append(_dumps(todo["deps"] or []))
        if not fields:
            return 0
        params.extend([task_id, todo["id"]])
        return self._exec(
            f"UPDATE agent_todos SET {','.join(fields)}"
            " WHERE task_id=%s AND todo_id=%s AND status='pending'",
            tuple(params),
        )

    def get_todo(self, task_id, todo_id):
        return self._todo_row(self._row(
            f"SELECT {','.join(self.TODO_COLUMNS)} FROM agent_todos"
            " WHERE task_id=%s AND todo_id=%s",
            (task_id, todo_id),
        ))

    def list_todos(self, task_id, status=None, todo_type=None):
        sql = f"SELECT {','.join(self.TODO_COLUMNS)} FROM agent_todos WHERE task_id=%s"
        params = [task_id]
        if status:
            sql += " AND status=%s"
            params.append(status)
        if todo_type:
            sql += " AND todo_type=%s"
            params.append(todo_type)
        sql += " ORDER BY id"
        return [self._todo_row(r) for r in self._rows(sql, tuple(params))]

    def update_todo_status(self, task_id, todo_id, status, result=None, error=None):
        now = _now()
        if status == "running":
            return self._exec(
                "UPDATE agent_todos SET status='running', dispatched_at=%s"
                " WHERE task_id=%s AND todo_id=%s",
                (now, task_id, todo_id),
            )
        if status in ("done", "failed"):
            return self._exec(
                "UPDATE agent_todos SET status=%s, result=%s, error=%s, finished_at=%s"
                " WHERE task_id=%s AND todo_id=%s",
                (status, result, error, now, task_id, todo_id),
            )
        return self._exec(
            "UPDATE agent_todos SET status=%s WHERE task_id=%s AND todo_id=%s",
            (status, task_id, todo_id),
        )

    def cancel_todo(self, task_id, todo_id):
        """只取消未完成的；已 done 的不动"""
        return self._exec(
            "UPDATE agent_todos SET status='cancelled', finished_at=%s"
            " WHERE task_id=%s AND todo_id=%s AND status IN ('pending','ready','running')",
            (_now(), task_id, todo_id),
        )

    def claim_todo(self, task_id, todo_id):
        """
        抢占式派发：把 pending 改成 running，带乐观锁

        返回 True 表示抢到了，False 表示已被别的线程抢走。
        调度线程只有一条，但看门狗和重启恢复也会动状态，加锁更保险。
        """
        affected = self._exec(
            "UPDATE agent_todos SET status='running', dispatched_at=%s"
            " WHERE task_id=%s AND todo_id=%s AND status IN ('pending','ready')",
            (_now(), task_id, todo_id),
        )
        return affected > 0

    def list_running_todos(self):
        """看门狗扫超时、重启恢复用：跨任务取所有 running"""
        return [self._todo_row(r) for r in self._rows(
            f"SELECT {','.join(self.TODO_COLUMNS)} FROM agent_todos WHERE status='running'"
        )]

    # ==================================================================
    # agent_todo_versions
    # ==================================================================
    def add_todo_version(self, task_id, version, ops, snapshot, submitted_by):
        return self._exec(
            "INSERT INTO agent_todo_versions (task_id, version, ops, snapshot, submitted_by, created_at)"
            " VALUES (%s,%s,%s,%s,%s,%s)",
            (task_id, int(version), _dumps(ops), _dumps(snapshot), submitted_by, _now()),
        )

    def list_todo_versions(self, task_id):
        rows = self._rows(
            "SELECT id, task_id, version, ops, snapshot, submitted_by, created_at"
            " FROM agent_todo_versions WHERE task_id=%s ORDER BY version",
            (task_id,),
        )
        for row in rows:
            row["ops"] = _loads(row.get("ops"), [])
            row["snapshot"] = _loads(row.get("snapshot"), [])
        return rows

    # ==================================================================
    # agent_interactions
    # ==================================================================
    def add_interaction(self, task_id, from_party, to_party, content_type,
                        payload, trace_id=None, todo_id=None):
        """
        记录交互

        落库失败不该影响主流程（任务还得继续跑），所以这里吞异常只记日志。
        """
        try:
            return self._exec(
                "INSERT INTO agent_interactions"
                " (task_id, trace_id, todo_id, from_party, to_party, content_type, payload, created_at)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (task_id, trace_id, todo_id, from_party, to_party,
                 content_type, payload or "", _now()),
            )
        except Exception as e:
            logger.error(f"交互记录落库失败 task={task_id}: {str(e)}")
            return 0

    def list_interactions(self, task_id, todo_id=None, limit=500):
        sql = (
            "SELECT id, task_id, trace_id, todo_id, from_party, to_party,"
            " content_type, payload, created_at FROM agent_interactions WHERE task_id=%s"
        )
        params = [task_id]
        if todo_id:
            sql += " AND todo_id=%s"
            params.append(todo_id)
        sql += " ORDER BY id LIMIT %s"
        params.append(int(limit))
        return self._rows(sql, tuple(params))
