-- ============================================================
-- Agent 管理平台建表脚本
--
-- 设计文档: projects/claude_agent/docs/AGENT_SCHEDULING.md
-- 代码位置: central-server/function_agent/, central-server/tables/AgentDB.py
--
-- 共 6 张表:
--   agent_endpoints      角色路由表, role -> IP:PORT
--   agent_tasks          任务表
--   agent_sessions       会话登记表, session 才是任务, 容器是常驻的
--   agent_todos          todo 当前状态表
--   agent_todo_versions  todo 提交快照表
--   agent_interactions   交互记录表
--
-- 字段按"现在就有代码会读写它"筛过, 没有预留字段
-- ============================================================


-- ------------------------------------------------------------
-- 1. agent_endpoints: 角色路由表
--    平台维护的 role -> IP:PORT 映射, 所有对容器的调用都按它路由
--    teamleader 也是一条普通记录, 建任务时按 role='teamleader' 查地址
-- ------------------------------------------------------------
CREATE TABLE agent_endpoints (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',

    role VARCHAR(32) NOT NULL COMMENT '角色标识: teamleader/network/server/asset/knowledge',
    label VARCHAR(64) NOT NULL COMMENT '角色中文名, 前端展示用',
    description TEXT DEFAULT NULL COMMENT '该角色能干什么, 写进发给 TeamLeader 的角色清单, 由它据此决定拆解和分派',
    endpoint VARCHAR(128) NOT NULL COMMENT '容器地址, 如 http://10.1.2.3:3001',
    auth_token VARCHAR(255) DEFAULT NULL COMMENT '容器 AGENT_AUTH_TOKEN, 为空表示容器未开认证',

    max_concurrent INT NOT NULL DEFAULT 5 COMMENT '该角色同时可执行的 todo 数上限',
    todo_timeout INT NOT NULL DEFAULT 1800 COMMENT '单 todo 超时(秒), 覆盖全局默认',
    enable TINYINT NOT NULL DEFAULT 1 COMMENT '是否启用: 1=启用, 0=停用(容器维护时用, 不再派发新 todo)',

    created_at VARCHAR(10) NOT NULL COMMENT '创建时间(10位时间戳)',
    updated_at VARCHAR(10) DEFAULT NULL COMMENT '更新时间(10位时间戳)',

    UNIQUE KEY uk_role (role),
    INDEX idx_enable (enable)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Agent 容器角色路由表';


-- ------------------------------------------------------------
-- 2. agent_tasks: 任务表
--    一个 Task = 调用方提交的一次顶层任务, 对应一个 TeamLeader session
--    注意: "全部 todo done" 只是唤醒 TeamLeader 的条件, 不等于任务结束
--    任务真正结束要 TeamLeader 显式调 finish_task
-- ------------------------------------------------------------
CREATE TABLE agent_tasks (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',

    task_id VARCHAR(64) NOT NULL COMMENT '任务ID(对外标识, UUID)',
    description TEXT NOT NULL COMMENT '调用方提交的任务描述',
    trace_id VARCHAR(64) NOT NULL COMMENT '链路标识, 串联全流程日志',

    teamleader_session_id VARCHAR(64) DEFAULT NULL COMMENT 'TeamLeader 会话ID, 创建后回填',
    todo_version INT NOT NULL DEFAULT 0 COMMENT '当前 todo-list 版本号, 与 submit_todos 的 base_version 比对做并发保护',

    status ENUM('pending','running','done','failed') NOT NULL DEFAULT 'pending' COMMENT '任务状态',
    result MEDIUMTEXT DEFAULT NULL COMMENT 'TeamLeader 给出的最终结论(失败原因也写这里)',

    created_by VARCHAR(64) DEFAULT NULL COMMENT '提交人',
    created_at VARCHAR(10) NOT NULL COMMENT '创建时间(10位时间戳)',
    updated_at VARCHAR(10) DEFAULT NULL COMMENT '更新时间(10位时间戳)',
    finished_at VARCHAR(10) DEFAULT NULL COMMENT '结束时间(10位时间戳)',

    UNIQUE KEY uk_task_id (task_id),
    INDEX idx_status (status),
    INDEX idx_trace_id (trace_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Agent 任务表';


-- ------------------------------------------------------------
-- 3. agent_sessions: 会话登记表
--    核心概念: 一个 agent 是常驻容器, session 才是任务
--    同一容器通过不同 session_id 承载多个任务的上下文, 互不干扰
-- ------------------------------------------------------------
CREATE TABLE agent_sessions (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',

    session_id VARCHAR(64) NOT NULL COMMENT '容器返回的 X-Session-Id',
    task_id VARCHAR(64) NOT NULL COMMENT '所属任务ID',
    role VARCHAR(32) NOT NULL COMMENT '角色标识',
    session_role ENUM('teamleader','member') NOT NULL DEFAULT 'member' COMMENT '会话身份: teamleader 还是 member',
    endpoint VARCHAR(128) NOT NULL COMMENT '创建时所用的容器地址(快照, 防路由表变更把已有 session 指到别处)',
    responsibility TEXT DEFAULT NULL COMMENT '创建时下发的职责描述',

    busy TINYINT NOT NULL DEFAULT 0 COMMENT '是否正在执行: 1=忙, 0=闲。平台侧串行靠它',
    current_todo_id VARCHAR(64) DEFAULT NULL COMMENT '当前正在执行的 todo id',

    created_at VARCHAR(10) NOT NULL COMMENT '创建时间(10位时间戳)',
    last_active_at VARCHAR(10) DEFAULT NULL COMMENT '最后活跃时间(10位时间戳)',
    closed_at VARCHAR(10) DEFAULT NULL COMMENT '回收时间(10位时间戳), 非空即已回收',

    UNIQUE KEY uk_session_id (session_id),
    INDEX idx_task_id (task_id),
    INDEX idx_task_role (task_id, role)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Agent 会话登记表';


-- ------------------------------------------------------------
-- 4. agent_todos: todo 当前状态表
--    只存当前状态, 一个 task 下 todo_id 唯一
--    多次提交只增行或改行, 不产生"批次"概念
--    串行/并行/汇聚全靠 deps 的 DAG 表达, 不单独设字段
-- ------------------------------------------------------------
CREATE TABLE agent_todos (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',

    task_id VARCHAR(64) NOT NULL COMMENT '所属任务ID',
    todo_id VARCHAR(64) NOT NULL COMMENT 'todo 标识, 任务内唯一, 由 TeamLeader 自己起, 如 T1/T5',

    todo_type ENUM('action','query') NOT NULL DEFAULT 'action' COMMENT '类型: action=执行任务(计入完成度), query=只问话(不计入)',
    title VARCHAR(255) DEFAULT NULL COMMENT '简短标题, 唤醒消息与列表展示用',
    content TEXT NOT NULL COMMENT '任务描述或问题内容, 派发消息的主体',
    deps JSON DEFAULT NULL COMMENT '依赖的 todo_id 列表, 如 ["T2","T3"]; 空表示立即可派发',

    assignee_session_id VARCHAR(64) NOT NULL COMMENT '负责执行的会话ID',

    status ENUM('pending','ready','running','done','failed','cancelled') NOT NULL DEFAULT 'pending' COMMENT 'todo 状态',
    result MEDIUMTEXT DEFAULT NULL COMMENT '执行结果(member 返回的累积文本), 也是下游依赖产出的来源',
    error TEXT DEFAULT NULL COMMENT '失败原因, 写进 todo_failed 唤醒消息',

    created_version INT NOT NULL COMMENT '由哪个版本的提交创建, 用于区分 v1/v2 批次',

    created_at VARCHAR(10) NOT NULL COMMENT '创建时间(10位时间戳)',
    dispatched_at VARCHAR(10) DEFAULT NULL COMMENT '派发时间(10位时间戳), 看门狗算超时的基准',
    finished_at VARCHAR(10) DEFAULT NULL COMMENT '结束时间(10位时间戳)',

    UNIQUE KEY uk_task_todo (task_id, todo_id),
    INDEX idx_task_status (task_id, status),
    INDEX idx_assignee (assignee_session_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Agent todo 当前状态表';


-- ------------------------------------------------------------
-- 5. agent_todo_versions: todo 提交快照表
--    ops 回答"这次改了什么", snapshot 回答"改完长什么样"
--    排错时两个都要
-- ------------------------------------------------------------
CREATE TABLE agent_todo_versions (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',

    task_id VARCHAR(64) NOT NULL COMMENT '所属任务ID',
    version INT NOT NULL COMMENT '版本号, 每次提交 +1',

    ops JSON NOT NULL COMMENT '本次提交的操作列表(add/update/cancel 原文)',
    snapshot JSON NOT NULL COMMENT '提交后的完整 todo 列表快照',
    submitted_by VARCHAR(64) NOT NULL COMMENT '提交者 session_id(TeamLeader)',

    created_at VARCHAR(10) NOT NULL COMMENT '提交时间(10位时间戳)',

    UNIQUE KEY uk_task_version (task_id, version),
    INDEX idx_task_id (task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Agent todo 提交快照表';


-- ------------------------------------------------------------
-- 6. agent_interactions: 交互记录表
--    存: 平台<->TeamLeader, 平台<->Member 的指令与结果, 状态变更, 错误
--    不存: Member 内部的推理过程, 工具调用明细, Claude transcript
--          那是容器内部的事, 靠 --resume 维持
-- ------------------------------------------------------------
CREATE TABLE agent_interactions (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',

    task_id VARCHAR(64) NOT NULL COMMENT '所属任务ID',
    trace_id VARCHAR(64) DEFAULT NULL COMMENT '链路标识, 与容器日志对齐',
    todo_id VARCHAR(64) DEFAULT NULL COMMENT '关联的 todo(创建 member/唤醒时为空)',

    from_party VARCHAR(80) NOT NULL COMMENT '发起方: platform / teamleader:<sid> / member:<sid> / user:<name>',
    to_party VARCHAR(80) NOT NULL COMMENT '接收方: 同上',
    content_type ENUM('command','result','notify','error') NOT NULL COMMENT '类型: command=指令, result=结果, notify=通知, error=错误',

    payload MEDIUMTEXT NOT NULL COMMENT '消息内容',
    created_at VARCHAR(10) NOT NULL COMMENT '发生时间(10位时间戳)',

    INDEX idx_task_id (task_id),
    INDEX idx_task_todo (task_id, todo_id),
    INDEX idx_trace_id (trace_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Agent 交互记录表';


-- ============================================================
-- 初始化数据示例(按实际容器地址修改后执行)
--
-- teamleader 这条是必须的, 没有它无法建任务
-- ============================================================
-- INSERT INTO agent_endpoints (role, label, endpoint, max_concurrent, todo_timeout, enable, created_at) VALUES
-- ('teamleader', '团队负责人', 'http://127.0.0.1:3001', 5, 1800, 1, UNIX_TIMESTAMP()),
-- ('network',    '网络agent',  'http://127.0.0.1:3002', 5, 1800, 1, UNIX_TIMESTAMP()),
-- ('server',     '服务器agent', 'http://127.0.0.1:3003', 5, 1800, 1, UNIX_TIMESTAMP()),
-- ('asset',      '资产agent',  'http://127.0.0.1:3004', 5, 1800, 1, UNIX_TIMESTAMP()),
-- ('knowledge',  '知识库agent', 'http://127.0.0.1:3005', 5, 1800, 1, UNIX_TIMESTAMP());
