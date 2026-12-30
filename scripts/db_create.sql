-- Central-Server 数据库初始化脚本
-- 包含所有表结构定义和初始数据

-- 创建数据库
CREATE DATABASE IF NOT EXISTS netops DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

USE netops;

-- ============================================
-- 用户认证相关表
-- ============================================

-- 用户表
DROP TABLE IF EXISTS users;
CREATE TABLE users(
    username VARCHAR(40) COLLATE utf8_bin NOT NULL COMMENT '用户名',
    identify VARCHAR(64) COLLATE utf8_bin NOT NULL COMMENT '密码hash或API认证凭证',
    subname VARCHAR(40) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '中文名',
    phone VARCHAR(20) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '电话',
    mail VARCHAR(50) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '邮箱',
    rid VARCHAR(40) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '角色ID',
    update_time VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '最近更新时间',
    last_login VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '最近登陆时间',
    PRIMARY KEY(username),
    INDEX idx_rid (rid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户表';

-- 角色表
DROP TABLE IF EXISTS roles;
CREATE TABLE roles(
    rid VARCHAR(40) COLLATE utf8_bin NOT NULL COMMENT '角色ID',
    name VARCHAR(40) COLLATE utf8_bin NOT NULL COMMENT '角色名',
    descr VARCHAR(64) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '角色描述',
    PRIMARY KEY(rid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='角色表';

-- 角色页面权限关联表
DROP TABLE IF EXISTS role_pages;
CREATE TABLE role_pages(
    rid VARCHAR(40) COLLATE utf8_bin NOT NULL COMMENT '角色ID',
    page_id BIGINT COLLATE utf8_bin NOT NULL COMMENT '页面ID',
    privilege VARCHAR(1) COLLATE utf8_bin NOT NULL DEFAULT '0' COMMENT '页面权限 0=只读 1=读写',
    PRIMARY KEY(rid, page_id),
    INDEX idx_rid (rid),
    INDEX idx_page_id (page_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='角色页面权限表';

-- ============================================
-- 页面和权限管理表
-- ============================================

-- 页面表
DROP TABLE IF EXISTS pages;
CREATE TABLE pages(
    page_id BIGINT COLLATE utf8_bin NOT NULL AUTO_INCREMENT COMMENT '页面或目录ID',
    name VARCHAR(40) COLLATE utf8_bin NOT NULL COMMENT '页面名称',
    classify VARCHAR(40) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '页面分类',
    sort_num VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '同层排序',
    path VARCHAR(100) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '路径',
    p_type VARCHAR(1) COLLATE utf8_bin NOT NULL DEFAULT '0' COMMENT '类型 0=目录 1=路由',
    descr VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '页面描述',
    hide VARCHAR(1) COLLATE utf8_bin NOT NULL DEFAULT '0' COMMENT '是否隐藏 0=显示 1=隐藏',
    parent_id BIGINT COLLATE utf8_bin NOT NULL DEFAULT 0 COMMENT '父级ID',
    icon VARCHAR(40) COLLATE utf8_bin NOT NULL COMMENT '图标',
    PRIMARY KEY(page_id),
    INDEX idx_parent_id (parent_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='页面表';

-- 页面URI表
DROP TABLE IF EXISTS pages_uri;
CREATE TABLE pages_uri(
    uri_id BIGINT COLLATE utf8_bin NOT NULL AUTO_INCREMENT COMMENT '页面接口ID',
    page_id BIGINT COLLATE utf8_bin NOT NULL COMMENT '页面ID',
    uri VARCHAR(60) COLLATE utf8_bin NOT NULL COMMENT '接口地址',
    descr VARCHAR(64) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '接口描述',
    privilege VARCHAR(1) COLLATE utf8_bin NOT NULL DEFAULT '0' COMMENT '权限级别 0=只读 1=读写',
    PRIMARY KEY(uri_id),
    INDEX idx_page_id (page_id),
    INDEX idx_uri (uri)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='页面URI表';

-- ============================================
-- Syslog 日志管理表
-- ============================================

-- Syslog 黑名单表
DROP TABLE IF EXISTS syslog_black_list;
CREATE TABLE syslog_black_list(
    rule_id BIGINT COLLATE utf8_bin NOT NULL AUTO_INCREMENT COMMENT '规则ID',
    pattern VARCHAR(300) COLLATE utf8_bin NOT NULL COMMENT '规则正则表达式',
    descr VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '规则描述',
    update_time VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '最近更新时间',
    PRIMARY KEY(rule_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Syslog黑名单规则表';

-- Syslog 合并规则表
DROP TABLE IF EXISTS syslog_merge_list;
CREATE TABLE syslog_merge_list(
    rule_id BIGINT COLLATE utf8_bin NOT NULL AUTO_INCREMENT COMMENT '规则ID',
    group_name VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '分组名称',
    pattern VARCHAR(300) COLLATE utf8_bin NOT NULL COMMENT '规则正则表达式',
    descr VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '规则描述',
    update_time VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '最近更新时间',
    PRIMARY KEY(rule_id),
    INDEX idx_group_name (group_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Syslog合并规则表';

-- ============================================
-- 告警管理表
-- ============================================

-- 告警列表
DROP TABLE IF EXISTS alarm_list;
CREATE TABLE alarm_list(
    alarm_id BIGINT COLLATE utf8_bin NOT NULL AUTO_INCREMENT COMMENT '告警ID',
    ip VARCHAR(300) COLLATE utf8_bin NOT NULL COMMENT '设备IP',
    hostname VARCHAR(300) COLLATE utf8_bin NOT NULL COMMENT '设备名称',
    alarm_type VARCHAR(40) COLLATE utf8_bin NOT NULL COMMENT '告警分类：日志、指标、其他',
    group_label VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '分组标签hash',
    msg VARCHAR(500) COLLATE utf8_bin NOT NULL COMMENT '原始信息',
    group_name VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '分组名称',
    alarm_object VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '告警对象',
    keyword VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '关键字',
    status VARCHAR(1) COLLATE utf8_bin NOT NULL COMMENT '状态 0=待处理 1=已确认 2=已处理 3=忽略 4=屏蔽',
    create_time VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '创建时间',
    PRIMARY KEY(alarm_id),
    INDEX idx_ip (ip),
    INDEX idx_group_label (group_label),
    INDEX idx_status (status),
    INDEX idx_create_time (create_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='告警列表';

-- 告警处理日志
DROP TABLE IF EXISTS alarm_log;
CREATE TABLE alarm_log(
    log_id BIGINT COLLATE utf8_bin NOT NULL AUTO_INCREMENT COMMENT '记录ID',
    group_label VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '分组标签hash',
    handler VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '处理人',
    msg VARCHAR(300) COLLATE utf8_bin NOT NULL COMMENT '处理内容',
    create_time VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '创建时间',
    PRIMARY KEY(log_id),
    INDEX idx_group_label (group_label),
    INDEX idx_create_time (create_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='告警处理日志';


-- ipam网段管理
DROP TABLE IF EXISTS ipam_net;
CREATE TABLE ipam_net(
    ip varchar(128) COLLATE utf8_bin NOT NULL COMMENT '网络地址',
    mask varchar(4) COLLATE utf8_bin NOT NULL COMMENT '掩码',
    start_ip varchar(15) COLLATE utf8_bin NOT NULL COMMENT '开始IP',
    end_ip varchar(15) COLLATE utf8_bin NOT NULL COMMENT '结束IP',
    status varchar(2) COLLATE utf8_bin NOT NULL COMMENT '状态',
    location varchar(128) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '位置',
    isp varchar(20) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '运营商',
    role varchar(20) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '角色用途',
    label varchar(40) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '业务标签',
    comment varchar(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '描述',
    manage_user varchar(40) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '管理员',
    create_time varchar(15) COLLATE utf8_bin NULL COMMENT '创建时间',
    update_time varchar(15) COLLATE utf8_bin NULL COMMENT '更新时间',
    gateway varchar(20) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '网关',
    used_per varchar(10) COLLATE utf8_bin NOT NULL DEFAULT '0' COMMENT '使用率',
    primary key(ip, mask)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='IP网段分配';

-- ipam使用记录
DROP TABLE IF EXISTS ipam_ipaddr;
CREATE TABLE ipam_ipaddr(
    ip_deci varchar(20) COLLATE utf8_bin NOT NULL COMMENT 'IP地址整型',
    ip_addr varchar(128) COLLATE utf8_bin NOT NULL COMMENT 'IP地址字符串',
    collect_type varchar(10) COLLATE utf8_bin NOT NULL COMMENT '采集来源/arp/ip/人工',
    admin_status varchar(1) COLLATE utf8_bin NOT NULL DEFAULT '0' COMMENT '管理状态',
    comment varchar(300) COLLATE utf8_bin NOT NULL COMMENT '描述',
    update_time varchar(15) COLLATE utf8_bin NULL COMMENT '更新时间',
    primary key(ip_deci)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='网段内实际使用地址';
-- ipam文件夹
DROP TABLE IF EXISTS ipam_tree_folder;
CREATE TABLE ipam_tree_folder(
    id int NOT NULL AUTO_INCREMENT COMMENT '文件夹ID',
    name varchar(64) COLLATE utf8_bin NOT NULL COMMENT '文件夹名称',
    sort int NOT NULL DEFAULT 0 COMMENT '排序，越小越靠前',
    comment varchar(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '描述',
    create_time varchar(15) COLLATE utf8_bin NULL COMMENT '创建时间',
    update_time varchar(15) COLLATE utf8_bin NULL COMMENT '更新时间',
    primary key(id),
    unique key uk_name(name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='IP网段树文件夹';

-- 文件夹成员（一个网段只能属于一个文件夹，仅最外层网段生效）
DROP TABLE IF EXISTS ipam_tree_folder_member;
CREATE TABLE ipam_tree_folder_member(
    ip varchar(128) COLLATE utf8_bin NOT NULL COMMENT '网络地址，对应 ipam_net.ip',
    mask varchar(4) COLLATE utf8_bin NOT NULL COMMENT '掩码，对应 ipam_net.mask',
    folder_id int NOT NULL COMMENT '文件夹ID',
    update_time varchar(15) COLLATE utf8_bin NULL COMMENT '更新时间',
    primary key(ip, mask),
    key idx_folder(folder_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='IP网段树文件夹成员';

-- 网段登记请求表
-- 来源：tasks/sync_net_requests.py 把采集到的网关（CollectDB.getfulltextDeviceGates）
--       换算成网段，与 ipam_net 按 (网络地址, 前缀长度) 精确比对，缺失的网段落到本表等人工处理。
-- 说明：
--   1. 本表是采集结果的镜像而非台账：接口地址每半小时采一遍，网段还在就刷新
--      last_seen，网段消失（接口删了/地址换了）超过 stale_minutes 就删行。
--      所以 ignored 标记只对持续存在的网段有意义，这正是标记要表达的「这个网段
--      长期存在但不需要登记进 IPAM」。
--   2. uk_net 保证同一网段只有一条请求，重复采集走 upsert 只刷新采集类字段，
--      status / remark / handled_by 不动，人工忽略过的网段不会被重新置回 pending。
--   3. 网段被登记进 ipam_net 后请求直接删除，不留已处理记录。
--   4. 同一网段被多台设备持有时（VRRP 对、跨设备同网段）只留一条来源，
--      这些字段仅用于确认来源，不做完整来源清单。
--   5. 只收 IPv4，/31 /32 与保留地址段在任务里过滤，不入库。
--   6. 精确匹配口径：10.1.0.0/16 已登记时 10.1.1.0/24 仍会提请求。
DROP TABLE IF EXISTS ipam_net_request;
CREATE TABLE ipam_net_request(
    id BIGINT NOT NULL AUTO_INCREMENT COMMENT '请求ID',
    ip VARCHAR(128) COLLATE utf8_bin NOT NULL COMMENT '网络地址，口径同 ipam_net.ip',
    mask VARCHAR(4) COLLATE utf8_bin NOT NULL COMMENT '前缀长度，口径同 ipam_net.mask',
    gateway VARCHAR(128) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '接口IP，登记时写入 ipam_net.gateway',
    device_ip VARCHAR(64) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源设备IP',
    device_name VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源设备名',
    port_name VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源接口名',
    port_alias VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源接口描述',
    port_status VARCHAR(30) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '接口物理状态，口径同 ports.oper_statu',
    status VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT 'pending' COMMENT 'pending=待登记 ignored=已忽略 reclaim=待回收',
    remark VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '备注',
    handled_by VARCHAR(40) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '处理人',
    create_time VARCHAR(15) COLLATE utf8_bin NULL COMMENT '首次发现时间',
    update_time VARCHAR(15) COLLATE utf8_bin NULL COMMENT '状态变更时间',
    last_seen VARCHAR(15) COLLATE utf8_bin NULL COMMENT '最近一次采集到的时间',
    PRIMARY KEY(id),
    UNIQUE KEY uk_net(ip, mask),
    KEY idx_status(status),
    KEY idx_device_ip(device_ip)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='网段登记请求';

-- ============================================
-- 拓扑管理表
-- ============================================

-- 拓扑数据表
DROP TABLE IF EXISTS topology_data;
CREATE TABLE topology_data (
    topology_id INT AUTO_INCREMENT PRIMARY KEY COMMENT '拓扑ID',
    topology_name VARCHAR(100) NOT NULL COMMENT '拓扑名称',
    category_types JSON COMMENT '分类标签数组，如["按机房","IDC-A","核心网络"]',
    description TEXT COMMENT '描述',
    topology_json LONGTEXT NOT NULL COMMENT '拓扑JSON数据',
    created_by VARCHAR(50) COMMENT '创建人',
    created_at VARCHAR(20) COMMENT '创建时间',
    updated_by VARCHAR(50) COMMENT '最后修改人',
    updated_at VARCHAR(20) COMMENT '更新时间',
    version INT DEFAULT 1 COMMENT '版本号(乐观锁)',
    UNIQUE KEY uk_name (topology_name),
    INDEX idx_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拓扑数据表';

-- ============================================
-- 流量看板表
-- ============================================

-- 流量看板数据表
DROP TABLE IF EXISTS flow_data;
CREATE TABLE flow_data (
    flow_id INT AUTO_INCREMENT PRIMARY KEY COMMENT '看板ID',
    flow_name VARCHAR(100) NOT NULL COMMENT '看板名称',
    category_types JSON COMMENT '分类标签数组，如["按机房","IDC-A","核心网络"]',
    description TEXT COMMENT '描述',
    flow_json LONGTEXT NOT NULL COMMENT '面板配置',
    created_by VARCHAR(50) COMMENT '创建人',
    created_at VARCHAR(20) COMMENT '创建时间',
    updated_by VARCHAR(50) COMMENT '最后修改人',
    updated_at VARCHAR(20) COMMENT '更新时间',
    version INT DEFAULT 1 COMMENT '版本号(乐观锁)',
    UNIQUE KEY uk_name (flow_name),
    INDEX idx_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='流量看板数据表';

-- ============================================
-- 设备配置备份表
-- ============================================

-- 设备配置备份表
DROP TABLE IF EXISTS dev_config;
CREATE TABLE dev_config (
    log_id BIGINT NOT NULL AUTO_INCREMENT COMMENT '记录ID',
    ip VARCHAR(64) COLLATE utf8_bin NOT NULL COMMENT 'IP地址',
    sysname VARCHAR(300) COLLATE utf8_bin NULL COMMENT '设备名',
    dev_type VARCHAR(20) COLLATE utf8_bin NULL COMMENT '设备类型',
    detail LONGTEXT COLLATE utf8_bin NOT NULL COMMENT '配置内容',
    created_at VARCHAR(15) COLLATE utf8_bin NOT NULL COMMENT '创建时间(时间戳)',
    updated_at VARCHAR(15) COLLATE utf8_bin NOT NULL COMMENT '更新时间(时间戳)',
    change_id VARCHAR(50) COLLATE utf8_bin NULL COMMENT '变更单号',

    PRIMARY KEY (log_id),
    INDEX idx_ip (ip),
    INDEX idx_sysname (sysname),
    INDEX idx_change_id (change_id),
    INDEX idx_created_at (created_at),
    INDEX idx_updated_at (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8 COLLATE=utf8_bin COMMENT='设备配置备份表';

-- ============================================
-- 变更工单管理表
-- ============================================

-- 工单类型表
DROP TABLE IF EXISTS op_types;
CREATE TABLE op_types (
    pid BIGINT NOT NULL AUTO_INCREMENT COMMENT '类型ID',
    name VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '类型名称',
    op_group1 BIGINT COLLATE utf8_bin NULL COMMENT '审批组1',
    op_group2 BIGINT COLLATE utf8_bin NULL COMMENT '审批组2',
    op_group3 BIGINT COLLATE utf8_bin NULL COMMENT '审批组3',
    PRIMARY KEY (pid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8 COLLATE=utf8_bin COMMENT='工单类型配置表';

-- 审批分组表
DROP TABLE IF EXISTS op_groups;
CREATE TABLE op_groups (
    pid BIGINT NOT NULL AUTO_INCREMENT COMMENT '分组ID',
    name VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '分组名称',
    op_list TEXT COLLATE utf8_bin NULL COMMENT '成员列表(逗号分隔)',
    PRIMARY KEY (pid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8 COLLATE=utf8_bin COMMENT='审批分组表';

-- 工单列表表
DROP TABLE IF EXISTS op_lists;
CREATE TABLE op_lists (
    op_id BIGINT NOT NULL AUTO_INCREMENT COMMENT '工单ID',
    op_type BIGINT COLLATE utf8_bin NOT NULL COMMENT '工单类型ID',
    title VARCHAR(200) COLLATE utf8_bin NOT NULL COMMENT '工单标题',
    descrip TEXT COLLATE utf8_bin NULL COMMENT '工单描述',
    status VARCHAR(2) COLLATE utf8_bin NOT NULL DEFAULT '00' COMMENT '工单状态',
    username VARCHAR(40) COLLATE utf8_bin NOT NULL COMMENT '创建人',
    assigner VARCHAR(40) COLLATE utf8_bin NULL COMMENT '指定执行人',
    is_auto TINYINT NULL DEFAULT 0 COMMENT '是否自动执行',
    popo VARCHAR(100) COLLATE utf8_bin NULL COMMENT '通知群组',
    create_time VARCHAR(10) COLLATE utf8_bin NULL COMMENT '创建时间',
    update_time VARCHAR(10) COLLATE utf8_bin NULL COMMENT '更新时间',
    begin_time VARCHAR(10) COLLATE utf8_bin NULL COMMENT '变更开始时间',
    finish_time VARCHAR(10) COLLATE utf8_bin NULL COMMENT '变更结束时间',
    cur_group TEXT COLLATE utf8_bin NULL COMMENT '当前审批组成员列表',
    cur_user VARCHAR(40) COLLATE utf8_bin NULL COMMENT '当前处理人',
    step_name VARCHAR(50) COLLATE utf8_bin NULL COMMENT '当前步骤名称',
    step_id INT NULL COMMENT '当前步骤ID',
    node_info TEXT COLLATE utf8_bin NULL COMMENT '流程节点信息(JSON)',
    PRIMARY KEY (op_id),
    INDEX idx_status (status),
    INDEX idx_username (username),
    INDEX idx_create_time (create_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8 COLLATE=utf8_bin COMMENT='工单列表表';

-- 设备命令表
DROP TABLE IF EXISTS op_devs;
CREATE TABLE op_devs (
    pid BIGINT NOT NULL AUTO_INCREMENT COMMENT '记录ID',
    op_id BIGINT COLLATE utf8_bin NOT NULL COMMENT '工单ID',
    batch INT COLLATE utf8_bin NULL DEFAULT 1 COMMENT '批次号',
    ip VARCHAR(50) COLLATE utf8_bin NOT NULL COMMENT '设备IP',
    sysname VARCHAR(100) COLLATE utf8_bin NULL COMMENT '设备名称',
    model VARCHAR(100) COLLATE utf8_bin NULL COMMENT '设备型号',
    asset_no VARCHAR(200) COLLATE utf8_bin NULL COMMENT '资产编号',
    status VARCHAR(2) COLLATE utf8_bin NULL COMMENT '执行状态',
    cmd_exec TEXT COLLATE utf8_bin NULL COMMENT '执行命令',
    cmd_roll TEXT COLLATE utf8_bin NULL COMMENT '回滚命令',
    result TEXT COLLATE utf8_bin NULL COMMENT '执行结果',
    tag VARCHAR(50) COLLATE utf8_bin NULL COMMENT '标签',
    is_auto TINYINT NULL DEFAULT 0 COMMENT '是否自动执行',
    pre_check TEXT COLLATE utf8_bin NULL COMMENT '预检查结果',
    timestamp VARCHAR(10) COLLATE utf8_bin NULL COMMENT '时间戳',
    PRIMARY KEY (pid),
    INDEX idx_op_id (op_id),
    INDEX idx_batch (op_id, batch)
) ENGINE=InnoDB DEFAULT CHARSET=utf8 COLLATE=utf8_bin COMMENT='设备命令执行表';

-- 审批记录表
DROP TABLE IF EXISTS op_approve;
CREATE TABLE op_approve (
    pid BIGINT NOT NULL AUTO_INCREMENT COMMENT '记录ID',
    op_id BIGINT COLLATE utf8_bin NOT NULL COMMENT '工单ID',
    op_group BIGINT COLLATE utf8_bin NOT NULL COMMENT '审批分组ID',
    username VARCHAR(40) COLLATE utf8_bin NOT NULL COMMENT '审批人',
    status VARCHAR(2) COLLATE utf8_bin NULL COMMENT '审批状态',
    timestamp VARCHAR(10) COLLATE utf8_bin NULL COMMENT '审批时间',
    PRIMARY KEY (pid),
    INDEX idx_op_id (op_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8 COLLATE=utf8_bin COMMENT='审批记录表';

-- 操作日志表
DROP TABLE IF EXISTS op_logs;
CREATE TABLE op_logs (
    pid BIGINT NOT NULL AUTO_INCREMENT COMMENT '记录ID',
    op_id BIGINT COLLATE utf8_bin NOT NULL COMMENT '工单ID',
    tag VARCHAR(2) COLLATE utf8_bin NULL COMMENT '日志标签',
    msg LONGTEXT COLLATE utf8_bin NOT NULL COMMENT '日志内容',
    username VARCHAR(40) COLLATE utf8_bin NULL COMMENT '操作人',
    timestamp VARCHAR(10) COLLATE utf8_bin NULL COMMENT '操作时间',
    PRIMARY KEY (pid),
    INDEX idx_op_id (op_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8 COLLATE=utf8_bin COMMENT='操作日志表';

-- 通知群组表
DROP TABLE IF EXISTS op_notify;
CREATE TABLE op_notify (
    pid BIGINT NOT NULL AUTO_INCREMENT COMMENT '记录ID',
    name VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '群组名称',
    descrip VARCHAR(200) COLLATE utf8_bin NULL COMMENT '描述',
    target VARCHAR(100) COLLATE utf8_bin NOT NULL COMMENT '群组号',
    PRIMARY KEY (pid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8 COLLATE=utf8_bin COMMENT='通知群组表';

-- ============================================
-- 地址前缀列表管理相关表
-- 用途：策略管理 -> 地址前缀管理
-- ============================================

-- 标准规则表（规则制定）：定义和存储标准的地址前缀列表配置模板
DROP TABLE IF EXISTS prefix_list_standards;
CREATE TABLE prefix_list_standards (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '主键ID',
    name VARCHAR(64) NOT NULL COMMENT '前缀列表名称，如 pl_global',
    fingerprint CHAR(64) NOT NULL COMMENT '配置指纹（SHA256）',
    entries JSON NOT NULL COMMENT '标准配置内容，包含完整的entries列表',
    description TEXT COMMENT '规则说明',
    is_active TINYINT(1) DEFAULT 1 COMMENT '是否启用：1-启用，0-禁用',
    created_at VARCHAR(10) NOT NULL COMMENT '创建时间（10位时间戳）',
    updated_at VARCHAR(10) NOT NULL COMMENT '更新时间（10位时间戳）',
    created_by VARCHAR(64) COMMENT '创建人',

    UNIQUE KEY uk_name_fingerprint (name, fingerprint)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='地址前缀列表-标准规则表';

-- 设备实际配置表（规则记录）：存储从设备采集的实际地址前缀列表配置
DROP TABLE IF EXISTS prefix_list_records;
CREATE TABLE prefix_list_records (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '主键ID',
    device_ip VARCHAR(15) NOT NULL COMMENT '设备IP地址',
    device_name VARCHAR(128) NOT NULL COMMENT '设备名称/hostname',
    vendor VARCHAR(32) NOT NULL COMMENT '设备厂商：cisco_nx, cisco_ios, cisco_xr, h3c, huawei',
    pl_name VARCHAR(64) NOT NULL COMMENT '前缀列表名称',
    fingerprint CHAR(64) NOT NULL COMMENT '配置指纹（SHA256）',
    entries JSON NOT NULL COMMENT '实际配置内容',
    collected_at VARCHAR(10) NOT NULL COMMENT '采集时间（10位时间戳）',

    UNIQUE KEY uk_device_pl_collected (device_ip, pl_name, collected_at),
    INDEX idx_pl_name_fingerprint (pl_name, fingerprint),
    INDEX idx_device_ip (device_ip)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='地址前缀列表-设备实际配置表';

-- 策略配置问题处理记录表（通用）：前缀列表 / ACL / 地址组 / 端口组共用
-- 四类对象的问题都是「标准配置 vs 设备配置」的比对结果，字段结构一致，用 object_type 区分
DROP TABLE IF EXISTS policy_issue_records;
CREATE TABLE policy_issue_records (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',

    -- 问题所属对象类型：决定生成变更工单时走哪个分支
    -- 用字符类型而非 ENUM，后续新增对象类型不需要改表结构
    -- 已知取值：prefix_list, acl, addrgroup, portgroup
    object_type VARCHAR(32) NOT NULL DEFAULT 'prefix_list'
        COMMENT '问题所属对象类型',

    -- 标准规则信息
    standard_id BIGINT NOT NULL COMMENT '标准规则ID',
    standard_name VARCHAR(64) NOT NULL COMMENT '标准规则名称',

    -- 设备信息
    device_ip VARCHAR(15) NOT NULL COMMENT '设备IP',
    device_name VARCHAR(128) NOT NULL COMMENT '设备名称',
    device_vendor VARCHAR(32) NOT NULL COMMENT '设备厂商：cisco_nx, cisco_ios, cisco_xr, h3c, huawei',

    -- 问题类型
    issue_type ENUM('drifted', 'missing', 'dangling') NOT NULL DEFAULT 'drifted'
        COMMENT '问题类型：drifted=配置漂移, missing=缺失配置, dangling=引用了未定义的组',
    dangling_refs JSON DEFAULT NULL
        COMMENT '悬空引用明细：[{seq, position, group_name}]，position 取值 src/dst/src_port/dst_port，仅 ACL 类使用',

    -- 配置数据（JSON格式，用于对比展示）
    standard_entries JSON NOT NULL COMMENT '标准配置条目',
    device_entries JSON NOT NULL COMMENT '设备配置条目',

    -- 处理状态
    status ENUM('pending', 'processing', 'completed', 'ignored') NOT NULL DEFAULT 'pending'
        COMMENT '处理状态：pending=待处理, processing=处理中, completed=已完成, ignored=已忽略',

    -- 工单信息
    change_ticket_id VARCHAR(64) DEFAULT NULL COMMENT '变更工单ID',

    -- 操作信息
    created_by VARCHAR(64) DEFAULT NULL COMMENT '创建人',
    created_at VARCHAR(10) NOT NULL COMMENT '创建时间（10位时间戳）',
    processed_at VARCHAR(10) DEFAULT NULL COMMENT '处理完成时间（10位时间戳）',
    remark TEXT DEFAULT NULL COMMENT '备注信息',

    -- 索引
    INDEX idx_object_type (object_type),
    INDEX idx_standard_id (standard_id),
    INDEX idx_device_ip (device_ip),
    INDEX idx_status (status)

) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='策略配置问题处理记录表（通用）';

-- ============================================
-- ACL 管理相关表
-- 用途：策略管理 -> ACL 管理（ACL / 地址组 / 端口组）
-- 说明：三类对象各自独立采集，ACL 规则中以组名引用，采集时不展开
-- ============================================

-- ACL 设备实际配置表（规则记录）
DROP TABLE IF EXISTS acl_records;
CREATE TABLE acl_records (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '主键ID',
    device_ip VARCHAR(15) NOT NULL COMMENT '设备IP地址',
    device_name VARCHAR(128) NOT NULL COMMENT '设备名称/hostname',
    vendor VARCHAR(32) NOT NULL COMMENT '设备厂商：cisco_nx, cisco_ios, cisco_xr, h3c, huawei',
    acl_name VARCHAR(64) NOT NULL COMMENT 'ACL标识名：有名字用名字，纯编号时存编号字符串',
    acl_number INT DEFAULT NULL COMMENT 'ACL编号（仅编号定义时有值，命名ACL为NULL）',
    acl_type VARCHAR(16) NOT NULL DEFAULT 'ipv4' COMMENT '地址族：ipv4, ipv6',
    acl_kind VARCHAR(16) DEFAULT NULL COMMENT '类别：basic, advanced, l2, custom, named',
    rule_count INT NOT NULL DEFAULT 0 COMMENT '规则条数（冗余，列表页免解析JSON）',
    fingerprint CHAR(64) NOT NULL COMMENT '配置指纹（SHA256，组引用保留组名不展开）',
    entries JSON NOT NULL COMMENT '标准化规则内容，裸数组',
    collected_at VARCHAR(10) NOT NULL COMMENT '采集时间（10位时间戳）',

    -- acl_type 必须进唯一键：ip access-list 3999 与 ipv6 access-list 3999 是独立 ACL
    -- acl_number 不进唯一键，它由 acl_name 推导，不独立
    UNIQUE KEY uk_device_acl_collected (device_ip, acl_name, acl_type),
    INDEX idx_acl_number (acl_number, acl_type),
    INDEX idx_acl_fingerprint (acl_name, acl_type, fingerprint),
    INDEX idx_device_ip (device_ip)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='ACL-设备实际配置表';

-- 地址组设备实际配置表（规则记录）
DROP TABLE IF EXISTS addrgroup_records;
CREATE TABLE addrgroup_records (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '主键ID',
    device_ip VARCHAR(15) NOT NULL COMMENT '设备IP地址',
    device_name VARCHAR(128) NOT NULL COMMENT '设备名称/hostname',
    vendor VARCHAR(32) NOT NULL COMMENT '设备厂商：cisco_nx, cisco_ios, cisco_xr, h3c, huawei',
    group_name VARCHAR(64) NOT NULL COMMENT '地址组名称，如 og_ip_idcnet',
    fingerprint CHAR(64) NOT NULL COMMENT '配置指纹（SHA256）',
    entries JSON NOT NULL COMMENT '结构化条目，裸数组',
    collected_at VARCHAR(10) NOT NULL COMMENT '采集时间（10位时间戳）',

    UNIQUE KEY uk_device_group_collected (device_ip, group_name),
    INDEX idx_group_fingerprint (group_name, fingerprint),
    INDEX idx_device_ip (device_ip)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='地址组-设备实际配置表';

-- 端口组设备实际配置表（规则记录）
DROP TABLE IF EXISTS portgroup_records;
CREATE TABLE portgroup_records (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '主键ID',
    device_ip VARCHAR(15) NOT NULL COMMENT '设备IP地址',
    device_name VARCHAR(128) NOT NULL COMMENT '设备名称/hostname',
    vendor VARCHAR(32) NOT NULL COMMENT '设备厂商：cisco_nx, cisco_ios, cisco_xr, h3c, huawei',
    group_name VARCHAR(64) NOT NULL COMMENT '端口组名称，如 og_port_per',
    fingerprint CHAR(64) NOT NULL COMMENT '配置指纹（SHA256）',
    entries JSON NOT NULL COMMENT '结构化条目，裸数组',
    collected_at VARCHAR(10) NOT NULL COMMENT '采集时间（10位时间戳）',

    UNIQUE KEY uk_device_group_collected (device_ip, group_name),
    INDEX idx_group_fingerprint (group_name, fingerprint),
    INDEX idx_device_ip (device_ip)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='端口组-设备实际配置表';

-- ACL 标准规则表（规则制定）
DROP TABLE IF EXISTS acl_standards;
CREATE TABLE acl_standards (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '主键ID',
    name VARCHAR(64) NOT NULL COMMENT 'ACL标识名：有名字用名字，纯编号时存编号字符串',
    acl_number INT DEFAULT NULL COMMENT 'ACL编号（仅编号定义时有值，命名ACL为NULL）',
    acl_type VARCHAR(16) NOT NULL DEFAULT 'ipv4' COMMENT '地址族：ipv4, ipv6',
    acl_kind VARCHAR(16) DEFAULT NULL COMMENT '类别：basic, advanced, l2, custom, named',
    fingerprint CHAR(64) NOT NULL COMMENT '配置指纹（SHA256）',
    entries JSON NOT NULL COMMENT '标准配置内容，裸数组',
    description TEXT COMMENT '规则说明',
    is_active TINYINT(1) DEFAULT 1 COMMENT '是否启用：1-启用，0-禁用',
    created_at VARCHAR(10) NOT NULL COMMENT '创建时间（10位时间戳）',
    updated_at VARCHAR(10) NOT NULL COMMENT '更新时间（10位时间戳）',
    created_by VARCHAR(64) COMMENT '创建人',

    UNIQUE KEY uk_name_type_fingerprint (name, acl_type, fingerprint)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='ACL-标准规则表';

-- 地址组标准规则表（规则制定）
DROP TABLE IF EXISTS addrgroup_standards;
CREATE TABLE addrgroup_standards (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '主键ID',
    name VARCHAR(64) NOT NULL COMMENT '地址组名称',
    acl_type VARCHAR(16) NOT NULL DEFAULT 'ipv4' COMMENT '地址族：ipv4, ipv6',
    fingerprint CHAR(64) NOT NULL COMMENT '配置指纹（SHA256）',
    entries JSON NOT NULL COMMENT '标准配置内容，裸数组',
    description TEXT COMMENT '规则说明',
    is_active TINYINT(1) DEFAULT 1 COMMENT '是否启用：1-启用，0-禁用',
    created_at VARCHAR(10) NOT NULL COMMENT '创建时间（10位时间戳）',
    updated_at VARCHAR(10) NOT NULL COMMENT '更新时间（10位时间戳）',
    created_by VARCHAR(64) COMMENT '创建人',

    UNIQUE KEY uk_name_type_fingerprint (name, acl_type, fingerprint)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='地址组-标准规则表';

-- 端口组标准规则表（规则制定）
DROP TABLE IF EXISTS portgroup_standards;
CREATE TABLE portgroup_standards (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '主键ID',
    name VARCHAR(64) NOT NULL COMMENT '端口组名称',
    acl_type VARCHAR(16) NOT NULL DEFAULT 'ipv4' COMMENT '地址族：ipv4, ipv6',
    fingerprint CHAR(64) NOT NULL COMMENT '配置指纹（SHA256）',
    entries JSON NOT NULL COMMENT '标准配置内容，裸数组',
    description TEXT COMMENT '规则说明',
    is_active TINYINT(1) DEFAULT 1 COMMENT '是否启用：1-启用，0-禁用',
    created_at VARCHAR(10) NOT NULL COMMENT '创建时间（10位时间戳）',
    updated_at VARCHAR(10) NOT NULL COMMENT '更新时间（10位时间戳）',
    created_by VARCHAR(64) COMMENT '创建人',

    UNIQUE KEY uk_name_type_fingerprint (name, acl_type, fingerprint)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='端口组-标准规则表';

-- 示例数据说明：
-- 1. 规则制定：在 prefix_list_standards / acl_standards / addrgroup_standards / portgroup_standards
--    插入标准配置，系统生成 fingerprint
-- 2. 规则记录：定期采集设备配置，按 device_ip 先删后插，库中只保留最新一次
-- 3. 问题处理：比对标准与设备配置生成问题记录写入 policy_issue_records，进行流程跟踪和工单管理

-- ============================================
-- 业务架构模板表
-- ============================================

-- 业务架构模板主表
-- 存储模板的元信息，配置文本和参数定义按厂商拆分到 arch_template_config 表
DROP TABLE IF EXISTS arch_template;
CREATE TABLE arch_template (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  tid VARCHAR(64) NOT NULL COMMENT '模板 ID（UUID），业务主键',
  name VARCHAR(200) NOT NULL COMMENT '模板名称，如"400G-BGP 双归上联"',
  arch_type VARCHAR(100) NOT NULL DEFAULT '' COMMENT '架构类型标识：400g-bgp / 200g-ospf / cbs-ebgp',
  description TEXT COMMENT '用途与适用场景说明',
  tags JSON COMMENT '标签，如 ["rsw", "cbs", "ebgp"]',
  is_active TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用（0=停用，1=启用）',
  min_expand_unit INT UNSIGNED NOT NULL DEFAULT 1 COMMENT '最小扩张单元：每次扩容的最小设备台数，如双归为 2',
  created_by VARCHAR(100) NOT NULL DEFAULT '' COMMENT '创建人',
  updated_by VARCHAR(100) NOT NULL DEFAULT '' COMMENT '最后修改人',
  created_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间（Unix 时间戳）',
  updated_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '最后修改时间（Unix 时间戳）',
  PRIMARY KEY (id),
  UNIQUE KEY uk_tid (tid),
  KEY idx_name (name),
  KEY idx_arch_type (arch_type),
  KEY idx_active (is_active),
  KEY idx_updated_at (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='业务架构模板主表';

-- 业务架构模板配置表（按厂商分行存储）
-- 每个模板 × 每个厂商一行，只存该厂商自身（A 端）的配置文本与参数定义
-- 版本号按厂商独立管理，修改某个厂商的配置时该厂商的版本号 +1
DROP TABLE IF EXISTS arch_template_config;
CREATE TABLE arch_template_config (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  tid VARCHAR(64) NOT NULL COMMENT '模板 ID，关联 arch_template.tid',
  vendor VARCHAR(50) NOT NULL COMMENT '厂商代号：cisco_nx / cisco_ios / cisco_xr / h3c / huawei',
  version INT UNSIGNED NOT NULL DEFAULT 1 COMMENT '该厂商配置的版本号，每次修改自增',
  config_a MEDIUMTEXT COMMENT '配置文本（Jinja 格式）',
  params JSON NOT NULL COMMENT '该厂商的参数定义清单，数组格式',
  created_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间（Unix 时间戳）',
  updated_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '最后修改时间（Unix 时间戳）',
  PRIMARY KEY (id),
  UNIQUE KEY uk_tid_vendor (tid, vendor),
  KEY idx_tid (tid),
  KEY idx_vendor (vendor)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='业务架构模板配置表';

-- 配置模板版本快照表
-- 按 tid + vendor + version 存储每个厂商配置的历史版本
-- 每次修改某个厂商的配置时，插入一条快照记录
DROP TABLE IF EXISTS arch_template_snapshot;
CREATE TABLE arch_template_snapshot (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  tid VARCHAR(64) NOT NULL COMMENT '模板 ID',
  vendor VARCHAR(50) NOT NULL COMMENT '厂商代号',
  version INT UNSIGNED NOT NULL COMMENT '版本号',
  config_a MEDIUMTEXT COMMENT '配置文本快照',
  params JSON NOT NULL COMMENT '参数定义清单快照',
  updated_by VARCHAR(100) NOT NULL DEFAULT '' COMMENT '修改人',
  updated_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '修改时间（Unix 时间戳）',
  change_summary VARCHAR(500) COMMENT '变更摘要',
  PRIMARY KEY (id),
  UNIQUE KEY uk_tid_vendor_version (tid, vendor, version),
  KEY idx_tid (tid),
  KEY idx_tid_version (tid, version),
  KEY idx_updated_at (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='配置模板版本快照表';

-- ============================================
-- 意图规划表
-- 设计文档: docs/device_onboarding/intent_planning_requirements.md
-- ============================================

-- 意图定义主表
-- 在配置模板之上再封装一层：用户只填少量统一入参，由绑定在"模板 × 厂商"上的
-- 转换脚本把入参展开成各模板所需的参数，最终产出每台设备的意图并交给 Jinja 渲染。
DROP TABLE IF EXISTS intent;
CREATE TABLE intent (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  iid VARCHAR(64) NOT NULL COMMENT '意图 ID，业务主键',
  name VARCHAR(200) NOT NULL COMMENT '意图名称，如"rsw 上线"',
  arch_type VARCHAR(100) NOT NULL DEFAULT '' COMMENT '架构类型标识：mdu-rsw / mdu-csw',
  description TEXT COMMENT '用途与适用场景说明',
  tags JSON COMMENT '标签，如 ["rsw", "mdu"]',
  is_active TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用（0=停用，1=启用）',
  code MEDIUMTEXT NOT NULL COMMENT '意图级转换脚本（Python）：inputs 为平铺参数表，返回 {ip|tid|vendor: 模板参数}',
  code_version INT UNSIGNED NOT NULL DEFAULT 1 COMMENT '转换脚本版本号，脚本内容变化时自增',
  input_schema JSON NOT NULL COMMENT '统一入参清单，数组格式；key 与模板参数名无关',
  test_inputs JSON COMMENT '样例入参，供试运行与回归',
  created_by VARCHAR(100) NOT NULL DEFAULT '' COMMENT '创建人',
  updated_by VARCHAR(100) NOT NULL DEFAULT '' COMMENT '最后修改人',
  created_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间（Unix 时间戳）',
  updated_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '最后修改时间（Unix 时间戳）',
  PRIMARY KEY (id),
  UNIQUE KEY uk_iid (iid),
  KEY idx_name (name),
  KEY idx_arch_type (arch_type),
  KEY idx_active (is_active),
  KEY idx_updated_at (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='意图定义主表';

-- 意图模板绑定表：一行 = 一个意图 × 一个模板 × 一个厂商
-- 只声明这个意图产出配置时可用的模板/厂商组合，以及下发顺序与模式；
-- 转换脚本在意图主表上只有一段，运行结果按 "ip|tid|vendor" 索引匹配到这里。
-- 绑定由人工逐条添加，不按模板的厂商列表自动补齐：新增厂商需要完整适配。
DROP TABLE IF EXISTS intent_binding;
CREATE TABLE intent_binding (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  iid VARCHAR(64) NOT NULL COMMENT '所属意图，关联 intent.iid',
  tid VARCHAR(64) NOT NULL COMMENT '引用的配置模板，关联 arch_template.tid',
  vendor VARCHAR(50) NOT NULL COMMENT '厂商代号，须在该模板的厂商列表内',
  mode VARCHAR(10) NOT NULL DEFAULT 'create' COMMENT 'create=新建整份配置，modify=现网增量；只标注风险与顺序，不裁剪渲染结果',
  sort_order INT UNSIGNED NOT NULL DEFAULT 10 COMMENT '下发顺序，数字小的先下发；增量默认 10，新建默认 20',
  created_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间（Unix 时间戳）',
  updated_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '最后修改时间（Unix 时间戳）',
  PRIMARY KEY (id),
  UNIQUE KEY uk_iid_tid_vendor (iid, tid, vendor),
  KEY idx_iid (iid),
  KEY idx_tid (tid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='意图模板绑定表（模板/厂商清单）';

-- 转换脚本版本快照表
-- 意图级脚本内容有变化时插一条，仅供查看历史，不提供回滚。
-- 只改意图基础字段或绑定不产生新版本。
DROP TABLE IF EXISTS intent_snapshot;
CREATE TABLE intent_snapshot (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  iid VARCHAR(64) NOT NULL COMMENT '所属意图',
  version INT UNSIGNED NOT NULL COMMENT '版本号',
  code MEDIUMTEXT COMMENT '该版本的脚本全文',
  change_summary VARCHAR(500) COMMENT '变更摘要',
  updated_by VARCHAR(100) NOT NULL DEFAULT '' COMMENT '修改人',
  updated_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '修改时间（Unix 时间戳）',
  PRIMARY KEY (id),
  UNIQUE KEY uk_iid_version (iid, version),
  KEY idx_updated_at (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='转换脚本版本快照表';

-- ============================================
-- Wi-Fi 地图功能表结构
-- 设计文档: docs/wifi_map_design.md
-- 说明:
--   1. 只保存当前快照,不做历史趋势
--   2. 所有 SNMP 采集表都以 MAC 作为主键/索引
--   3. 不使用外键约束,级联删除由业务层控制(与现有表保持一致)
-- ============================================

-- ============================================
-- 1. AC 管理表
-- ============================================
DROP TABLE IF EXISTS wifi_ac;
CREATE TABLE wifi_ac (
    ac_id       INT AUTO_INCREMENT PRIMARY KEY COMMENT 'AC ID',
    ac_name     VARCHAR(64)  NOT NULL COMMENT 'AC名称',
    vendor      VARCHAR(32)  NOT NULL DEFAULT 'huawei' COMMENT '厂商: huawei/h3c/ruijie',
    mgmt_ip     VARCHAR(64)  NOT NULL COMMENT '管理IP',
    model       VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '设备型号,如 AC6508',
    community   VARCHAR(255) NOT NULL DEFAULT '' COMMENT 'SNMP Community(明文)',
    last_status VARCHAR(16)  NOT NULL DEFAULT 'unknown' COMMENT '最近采集状态: online/offline/unknown',
    UNIQUE KEY uk_ac_name (ac_name),
    UNIQUE KEY uk_mgmt_ip (mgmt_ip)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Wi-Fi AC管理表';

-- ============================================
-- 2. AP 表
-- 主键: ap_mac
-- 说明: lldp 信息需要 AP 支持,不支持时留空;lldp_port 的 OID 待补
-- ============================================
DROP TABLE IF EXISTS wifi_ap;
CREATE TABLE wifi_ap (
    ap_mac        VARCHAR(32)  NOT NULL COMMENT 'AP MAC,主键,统一小写冒号格式',
    ap_name       VARCHAR(128) NOT NULL DEFAULT '' COMMENT 'AP名称 1.3.6.1.4.1.2011.6.139.13.3.3.1.4',
    sn            VARCHAR(64)  NOT NULL DEFAULT '' COMMENT 'AP序列号 1.3.6.1.4.1.2011.6.139.13.3.3.1.2',
    ap_group      VARCHAR(128) NOT NULL DEFAULT '' COMMENT '分组 1.3.6.1.4.1.2011.6.139.13.3.3.1.5',
    online_status VARCHAR(16)  NOT NULL DEFAULT 'unknown' COMMENT '运行状态 1.3.6.1.4.1.2011.6.139.13.3.3.1.6: 8(normal)=online,其余=offline,未采集=unknown',
    ap_ip         VARCHAR(64)  NOT NULL DEFAULT '' COMMENT 'AP IP 1.3.6.1.4.1.2011.6.139.13.3.3.1.13',
    model         VARCHAR(64)  NOT NULL DEFAULT '' COMMENT 'AP型号 1.3.6.1.4.1.2011.6.139.13.3.3.1.3',
    sw_version    VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '软件版本 1.3.6.1.4.1.2011.6.139.13.3.3.1.7',
    client_count  INT          NOT NULL DEFAULT 0  COMMENT '用户数量 1.3.6.1.4.1.2011.6.139.13.3.3.1.44',
    lldp_name     VARCHAR(128) NOT NULL DEFAULT '' COMMENT '上级设备名 1.3.6.1.4.1.2011.6.139.13.3.6.1.8(需AP支持)',
    lldp_port     VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '上级端口(OID待补,需AP支持)',
    ac_id         INT          NOT NULL DEFAULT 0  COMMENT '所属AC ID',
    last_seen_at  VARCHAR(20)  NOT NULL DEFAULT '' COMMENT '最近采集时间',
    PRIMARY KEY (ap_mac),
    INDEX idx_ac_id (ac_id),
    INDEX idx_online_status (online_status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Wi-Fi AP表';

-- ============================================
-- 3. 射频表
-- 主键: (ap_mac, radio_id)
-- 说明: 只存开启的射频,关闭的射频不入库
--       band 不枚举,2.4G/5G/6G 及后续新频段按 OID 原值存
--       一个 AP 可能有多个射频,也可能只有部分开启
-- ============================================
DROP TABLE IF EXISTS wifi_radio;
CREATE TABLE wifi_radio (
    ap_mac            VARCHAR(32)  NOT NULL COMMENT '所属AP MAC',
    radio_id          INT          NOT NULL COMMENT '射频ID(索引第二部分)',
    wlan_type         VARCHAR(32)  NOT NULL DEFAULT '' COMMENT 'WLAN类型 1.3.6.1.4.1.2011.6.139.16.1.2.1.4',
    band              VARCHAR(16)  NOT NULL DEFAULT '' COMMENT '频段 1.3.6.1.4.1.2011.6.139.16.1.2.1.5',
    channel_status    VARCHAR(16)  NOT NULL DEFAULT 'down' COMMENT '信道状态 1.3.6.1.4.1.2011.6.139.16.1.2.1.6',
    channel           INT          DEFAULT NULL COMMENT '信道 1.3.6.1.4.1.2011.6.139.16.1.2.1.7',
    bandwidth         INT          DEFAULT NULL COMMENT '带宽MHz 1.3.6.1.4.1.2011.6.139.16.1.2.1.19',
    utilization       DECIMAL(5,2) DEFAULT NULL COMMENT '信道利用率% 1.3.6.1.4.1.2011.6.139.16.1.2.1.25',
    interference_rate DECIMAL(5,2) DEFAULT NULL COMMENT '干扰率% 1.3.6.1.4.1.2011.6.139.16.1.2.1.29',
    client_count      INT          NOT NULL DEFAULT 0  COMMENT '射频在线数量 1.3.6.1.4.1.2011.6.139.16.1.2.1.40',
    tx_power          INT          DEFAULT NULL COMMENT '功率dBm 1.3.6.1.4.1.2011.6.139.16.1.2.1.45',
    max_power         INT          DEFAULT NULL COMMENT '最大功率dBm 1.3.6.1.4.1.2011.6.139.16.1.2.1.46',
    ac_id             INT          NOT NULL DEFAULT 0 COMMENT '所属AC ID',
    PRIMARY KEY (ap_mac, radio_id),
    INDEX idx_ac_id (ac_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Wi-Fi射频表';

-- ============================================
-- 4. SSID 表
-- 主键: (ap_mac, radio_id, seq)
-- 说明: 同一 SSID 出现在多个射频下时各存一行
-- ============================================
DROP TABLE IF EXISTS wifi_ssid;
CREATE TABLE wifi_ssid (
    ap_mac       VARCHAR(32) NOT NULL COMMENT '所属AP MAC',
    radio_id     INT         NOT NULL COMMENT '所属射频ID',
    seq          INT         NOT NULL COMMENT '序号(索引第三部分)',
    ssid         VARCHAR(64) NOT NULL DEFAULT '' COMMENT 'SSID名称 1.3.6.1.4.1.2011.6.139.17.1.1.1.6',
    client_count INT         NOT NULL DEFAULT 0  COMMENT '在线数量 1.3.6.1.4.1.2011.6.139.17.1.1.1.9',
    ssid_status  VARCHAR(16) NOT NULL DEFAULT 'up' COMMENT 'SSID状态 1.3.6.1.4.1.2011.6.139.17.1.1.1.10: 1(normal)=up,其余=down',
    ac_id        INT         NOT NULL DEFAULT 0 COMMENT '所属AC ID',
    PRIMARY KEY (ap_mac, radio_id, seq),
    INDEX idx_ssid (ssid),
    INDEX idx_ac_id (ac_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Wi-Fi SSID表';

-- ============================================
-- 5. 终端表
-- 主键: client_mac
-- 说明: 只存在线终端的关联关系
--       信号强度和上下行速率随终端快照一起采集入库,不做实时查询
-- ============================================
DROP TABLE IF EXISTS wifi_client;
CREATE TABLE wifi_client (
    client_mac VARCHAR(32)  NOT NULL COMMENT '终端MAC,主键,统一小写冒号格式',
    username   VARCHAR(128) NOT NULL DEFAULT '' COMMENT '用户名 1.3.6.1.4.1.2011.6.139.18.1.2.1.2',
    ap_mac     VARCHAR(32)  NOT NULL DEFAULT '' COMMENT '所属AP MAC 1.3.6.1.4.1.2011.6.139.18.1.2.1.3',
    ap_name    VARCHAR(128) NOT NULL DEFAULT '' COMMENT '所属AP名称 1.3.6.1.4.1.2011.6.139.18.1.2.1.4',
    radio_id   INT          DEFAULT NULL COMMENT '所在射频ID 1.3.6.1.4.1.2011.6.139.18.1.2.1.6',
    band       VARCHAR(16)  NOT NULL DEFAULT '' COMMENT '用户频段 1.3.6.1.4.1.2011.6.139.18.1.2.1.7',
    channel    INT          DEFAULT NULL COMMENT '用户信道 1.3.6.1.4.1.2011.6.139.18.1.2.1.9',
    ssid       VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '所在SSID 1.3.6.1.4.1.2011.6.139.18.1.2.1.18',
    status     VARCHAR(16)  NOT NULL DEFAULT '' COMMENT '终端状态 1.3.6.1.4.1.2011.6.139.18.1.2.1.19: 3(normal)=online,其余=offline',
    vlan_id    INT          DEFAULT NULL COMMENT '用户VLAN 1.3.6.1.4.1.2011.6.139.18.1.2.1.24',
    ip         VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '用户IP 1.3.6.1.4.1.2011.6.139.18.1.2.1.25',
    up_rate    BIGINT       DEFAULT NULL COMMENT '用户速率收(上行bps) 1.3.6.1.4.1.2011.6.139.18.1.2.1.35',
    down_rate  BIGINT       DEFAULT NULL COMMENT '用户速率发(下行bps) 1.3.6.1.4.1.2011.6.139.18.1.2.1.38',
    rssi       INT          DEFAULT NULL COMMENT '用户信号强度dBm 1.3.6.1.4.1.2011.6.139.18.1.2.1.42',
    ac_id      INT          NOT NULL DEFAULT 0 COMMENT '所属AC ID',
    PRIMARY KEY (client_mac),
    INDEX idx_ap_mac (ap_mac),
    INDEX idx_ssid (ssid),
    INDEX idx_ac_id (ac_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Wi-Fi终端表(当前快照)';

-- ============================================
-- 6. 地图表
-- 说明: 一图一楼层,底图以 base64 存库(服务端无文件存储)
--       列表查询禁止带出 image_base64,图片单独走接口
--       上传限制 2MB,需保证 max_allowed_packet >= 8M
-- ============================================
DROP TABLE IF EXISTS wifi_map;
CREATE TABLE wifi_map (
    map_id       INT AUTO_INCREMENT PRIMARY KEY COMMENT '地图ID',
    map_name     VARCHAR(100) NOT NULL COMMENT '地图名称',
    building     VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '所属建筑',
    sort_num     INT          NOT NULL DEFAULT 0  COMMENT '同建筑内楼层排序,小的在前',
    image_base64 LONGTEXT     NOT NULL COMMENT '底图base64,不含data URI前缀',
    image_width  INT          NOT NULL DEFAULT 0  COMMENT '底图原始宽(px),展示页按宽高比定行高',
    image_height INT          NOT NULL DEFAULT 0  COMMENT '底图原始高(px)',
    version      INT          NOT NULL DEFAULT 1  COMMENT '版本号(乐观锁)',
    UNIQUE KEY uk_map_name (map_name),
    INDEX idx_building (building, sort_num)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Wi-Fi地图表';

-- ============================================
-- 7. 地图-AP 摆放表
-- 主键: (map_id, ap_mac)
-- 说明: 位置只存在这里,AP 表不存位置,同一 AP 可出现在多张地图
--       坐标用比例值(0~1),与底图分辨率解耦
-- ============================================
DROP TABLE IF EXISTS wifi_map_ap;
CREATE TABLE wifi_map_ap (
    map_id       INT          NOT NULL COMMENT '地图ID',
    ap_mac       VARCHAR(32)  NOT NULL COMMENT 'AP MAC',
    x_ratio      DECIMAL(9,6) NOT NULL DEFAULT 0 COMMENT '横坐标比例(0~1),相对底图宽度',
    y_ratio      DECIMAL(9,6) NOT NULL DEFAULT 0 COMMENT '纵坐标比例(0~1),相对底图高度',
    display_name VARCHAR(128) NOT NULL DEFAULT '' COMMENT '地图显示名,为空时取AP名称',
    PRIMARY KEY (map_id, ap_mac),
    INDEX idx_ap_mac (ap_mac)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Wi-Fi地图AP摆放表';

-- ============================================
-- 8. 专线台账
-- 说明: 各类专线共用一张表, line_type 区分
--       1=IDC自有物理专线 2=云专线 3=企业带宽专线 4=IDC专线 5=家庭宽带
--       Z 端/路径/路由图/成本 仅物理专线使用, 条件校验在应用层
--       图片以 base64 存库, 列表接口禁止 SELECT *(a_images/z_images/route_map)
-- ============================================
DROP TABLE IF EXISTS dedicated_line;
CREATE TABLE dedicated_line (
    id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    line_name     VARCHAR(128) NOT NULL COMMENT '专线名称',
    line_type     TINYINT UNSIGNED NOT NULL COMMENT '1=IDC自有物理专线 2=云专线 3=企业带宽专线 4=IDC专线 5=家庭宽带',
    is_use        TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '状态:0=使用中 1=废弃',
    provider      VARCHAR(64)  DEFAULT NULL COMMENT '供应商(运营商/云厂商)',
    circuit_code  VARCHAR(64)  DEFAULT NULL COMMENT '线路编码(电路号/订单号)',
    bandwidth_mbps INT         DEFAULT NULL COMMENT '带宽(Mbps)',

    a_end         VARCHAR(255) DEFAULT NULL COMMENT 'A端位置:机房-机柜-设备-端口',
    a_odf         VARCHAR(255) DEFAULT NULL COMMENT 'A端接入光交/外缆',
    a_patch_cable VARCHAR(128) DEFAULT NULL COMMENT 'A端引接缆',
    a_images      LONGTEXT     DEFAULT NULL COMMENT 'A端图片(JSON数组,元素为base64或data URI)',

    z_end         VARCHAR(255) DEFAULT NULL COMMENT 'Z端位置:机房-机柜-设备-端口',
    z_odf         VARCHAR(255) DEFAULT NULL COMMENT 'Z端接入光交/外缆',
    z_patch_cable VARCHAR(128) DEFAULT NULL COMMENT 'Z端引接缆',
    z_images      LONGTEXT     DEFAULT NULL COMMENT 'Z端图片(JSON数组,元素为base64或data URI)',

    line_path     TEXT         DEFAULT NULL COMMENT '路径(途经点描述)',
    distance      VARCHAR(64)  DEFAULT NULL COMMENT '距离(自由文本,如3.5km)',
    route_map     LONGTEXT     DEFAULT NULL COMMENT '路由图(base64或data URI)',
    cost          DECIMAL(12,2) DEFAULT NULL COMMENT '成本(元/月)',
    remark        TEXT         DEFAULT NULL COMMENT '描述(自由文本)',

    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    INDEX idx_type (line_type),
    INDEX idx_provider (provider),
    INDEX idx_circuit_code (circuit_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='专线台账';

-- ============================================
-- 9. 专线互联组表(含A/Z两端接口)
-- 说明: 一条专线 → N 个互联组, 一组就是一纤芯/一通道
--       has_z_end=0 仅填 A 端, 1 时 Z 端必填
--       状态/流量不落库, 按 device_ip + port_name/port_id 实时查询
-- ============================================
DROP TABLE IF EXISTS dedicated_line_link;
CREATE TABLE dedicated_line_link (
    id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    line_id       BIGINT UNSIGNED NOT NULL COMMENT '所属专线 dedicated_line.id',
    link_name     VARCHAR(64) NOT NULL COMMENT '纤芯/通道名称,如 芯1、主用',

    a_device_ip   VARCHAR(45)  DEFAULT NULL COMMENT 'A端交换机管理IP',
    a_device_name VARCHAR(128) DEFAULT NULL COMMENT 'A端交换机名称(CMDB sysname)',
    a_port_name   VARCHAR(64)  DEFAULT NULL COMMENT 'A端端口名',
    a_port_id     INT UNSIGNED DEFAULT NULL COMMENT 'A端ifIndex',
    a_port_desc   VARCHAR(255) DEFAULT NULL COMMENT 'A端端口描述',

    z_device_ip   VARCHAR(45)  DEFAULT NULL COMMENT 'Z端交换机管理IP',
    z_device_name VARCHAR(128) DEFAULT NULL COMMENT 'Z端交换机名称',
    z_port_name   VARCHAR(64)  DEFAULT NULL COMMENT 'Z端端口名',
    z_port_id     INT UNSIGNED DEFAULT NULL COMMENT 'Z端ifIndex',
    z_port_desc   VARCHAR(255) DEFAULT NULL COMMENT 'Z端端口描述',

    has_z_end     TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '1=双向(有Z端) 0=单向(仅A端)',
    remark        TEXT         DEFAULT NULL COMMENT '描述(自由文本)',

    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_line_link (line_id, link_name),
    INDEX idx_line (line_id),
    INDEX idx_a_port (a_device_ip, a_port_name),
    INDEX idx_z_port (z_device_ip, z_port_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='专线互联组(含A/Z两端接口)';

-- ============================================
-- L3 路由信息表（BGP / OSPF / route-policy）
-- 采集入口：function_policy/func_router.py collect_and_update_router
-- 说明：
--   l3_router       设备与路由进程，每台设备一行；routers 为 JSON 数组
--   l3_router_peer  控制平面邻接，每行一条（BGP 邻居 / OSPF 启用接口）
--   l3_policy       route-map 条目，按 ip + policy_name + seq 唯一
--   attrs / routers 只存采集到的键，缺键即未知，不写 null / 0 占位
-- ============================================
DROP TABLE IF EXISTS l3_router;
CREATE TABLE l3_router (
    device_ip   VARCHAR(45)  NOT NULL COMMENT '设备管理IP',
    sysname     VARCHAR(128) NOT NULL DEFAULT '' COMMENT '设备名',
    vendor      VARCHAR(40)  NOT NULL DEFAULT '' COMMENT '厂商',
    routers     JSON         NOT NULL COMMENT 'BGP/OSPF 进程数组',
    PRIMARY KEY (device_ip)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='L3 设备与路由进程';

DROP TABLE IF EXISTS l3_router_peer;
CREATE TABLE l3_router_peer (
    session_id  VARCHAR(255) NOT NULL COMMENT '会话唯一键',
    ip          VARCHAR(45)  NOT NULL COMMENT '本端设备管理IP',
    sysname     VARCHAR(128) NOT NULL DEFAULT '' COMMENT '本端设备名',
    local_ip    VARCHAR(45)  DEFAULT NULL COMMENT '本端地址',
    local_if    VARCHAR(128) DEFAULT NULL COMMENT '本端接口',
    peer_addr   VARCHAR(45)  DEFAULT NULL COMMENT 'BGP 对端地址',
    net_addr    VARCHAR(64)  DEFAULT NULL COMMENT 'OSPF 接口网段（配对键）',
    proto       VARCHAR(16)  DEFAULT NULL COMMENT 'ibgp/ebgp/ospf',
    admin_down  TINYINT      NOT NULL DEFAULT 0 COMMENT '是否 admin down',
    attrs       JSON         DEFAULT NULL COMMENT '协议属性',
    src_log_id  BIGINT       DEFAULT NULL COMMENT '来源配置 log_id',
    PRIMARY KEY (session_id),
    INDEX idx_ip (ip),
    INDEX idx_peer_addr (peer_addr),
    INDEX idx_net_addr (net_addr)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='L3 控制平面邻接';

DROP TABLE IF EXISTS l3_policy;
CREATE TABLE l3_policy (
    id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    ip           VARCHAR(45)  NOT NULL COMMENT '设备管理IP',
    sysname      VARCHAR(128) NOT NULL DEFAULT '' COMMENT '设备名',
    policy_name  VARCHAR(128) NOT NULL COMMENT 'route-map 名称',
    seq          INT          DEFAULT NULL COMMENT '条目序号',
    action       VARCHAR(16)  DEFAULT NULL COMMENT 'permit/deny',
    unresolved   TINYINT      NOT NULL DEFAULT 0 COMMENT '是否存在未展开引用',
    attrs        JSON         DEFAULT NULL COMMENT 'match/set 属性',
    src_log_id   BIGINT       DEFAULT NULL COMMENT '来源配置 log_id',
    PRIMARY KEY (id),
    UNIQUE KEY uk_ip_policy_seq (ip, policy_name, seq),
    INDEX idx_ip (ip)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='L3 route-map 条目';

-- ============================================
-- Agent 管理平台表
-- 设计文档: projects/claude_agent/docs/AGENT_SCHEDULING.md
-- 代码位置: central-server/function_agent/, central-server/tables/AgentDB.py
-- 共 6 张表:
--   agent_endpoints      角色路由表, role -> IP:PORT
--   agent_tasks          任务表
--   agent_sessions       会话登记表, session 才是任务, 容器是常驻的
--   agent_todos          todo 当前状态表
--   agent_todo_versions  todo 提交快照表
--   agent_interactions   交互记录表
-- 字段按"现在就有代码会读写它"筛过, 没有预留字段
-- ============================================
-- ------------------------------------------------------------
-- 1. agent_endpoints: 角色路由表
--    平台维护的 role -> IP:PORT 映射, 所有对容器的调用都按它路由
--    teamleader 也是一条普通记录, 建任务时按 role='teamleader' 查地址
-- ------------------------------------------------------------
DROP TABLE IF EXISTS agent_endpoints;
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
DROP TABLE IF EXISTS agent_tasks;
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
DROP TABLE IF EXISTS agent_sessions;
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
DROP TABLE IF EXISTS agent_todos;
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
DROP TABLE IF EXISTS agent_todo_versions;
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
DROP TABLE IF EXISTS agent_interactions;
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


-- ------------------------------------------------------------
-- 7. route_path_record: 路由路径查询记录表
--    每次 path_detect 查询都落一条记录，nodes/links 存图结构 JSON
-- ------------------------------------------------------------
DROP TABLE IF EXISTS route_path_record;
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


-- ============================================
-- 机房管理相关表
-- ============================================

-- ============================================
-- 机房
-- ============================================
DROP TABLE IF EXISTS idc_room;
CREATE TABLE idc_room (
  room_id        BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '机房ID',
  room_code      VARCHAR(32)  NOT NULL COMMENT '机房编码，如 DC07',
  room_name      VARCHAR(128) NOT NULL COMMENT '机房名称',
  location       VARCHAR(255) DEFAULT NULL COMMENT '地址/位置',
  provider       VARCHAR(128) DEFAULT NULL COMMENT '服务商/运营商',
  remark         TEXT DEFAULT NULL COMMENT '备注',
  created_at     VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间(10位时间戳)',
  updated_at     VARCHAR(10) NOT NULL DEFAULT '' COMMENT '更新时间(10位时间戳)',
  PRIMARY KEY (room_id),
  UNIQUE KEY uk_room_code (room_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='机房';

-- ============================================
-- 机房模块
-- ============================================
DROP TABLE IF EXISTS idc_module;
CREATE TABLE idc_module (
  module_id      BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '模块ID',
  room_id        BIGINT UNSIGNED NOT NULL COMMENT '所属机房 idc_room.room_id',
  module_code    VARCHAR(32)  NOT NULL COMMENT '模块编码，如 2F-4D，机房内唯一',
  module_name    VARCHAR(128) NOT NULL COMMENT '模块名称',
  physical_room  VARCHAR(128) DEFAULT NULL COMMENT '所在物理房间/区域(含楼层)',
  grid_cols      SMALLINT UNSIGNED NOT NULL DEFAULT 20 COMMENT '布局网格列数',
  grid_rows      SMALLINT UNSIGNED NOT NULL DEFAULT 10 COMMENT '布局网格行数',
  row_axis       TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '排方向 0=横向(按网格行) 1=纵向(按网格列)',
  layout_version INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '布局乐观锁版本',
  remark         TEXT DEFAULT NULL COMMENT '备注',
  created_at     VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间(10位时间戳)',
  updated_at     VARCHAR(10) NOT NULL DEFAULT '' COMMENT '更新时间(10位时间戳)',
  PRIMARY KEY (module_id),
  UNIQUE KEY uk_room_module_code (room_id, module_code),
  KEY idx_room (room_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='机房模块';

-- ============================================
-- 机柜
-- ============================================
DROP TABLE IF EXISTS idc_cabinet;
CREATE TABLE idc_cabinet (
  cabinet_id   BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '机柜ID',
  module_id    BIGINT UNSIGNED NOT NULL COMMENT '所属模块 idc_module.module_id',
  cabinet_no   VARCHAR(64)  NOT NULL COMMENT '机柜编号，模块内唯一',
  cabinet_name VARCHAR(128) DEFAULT NULL COMMENT '机柜名称',
  description  VARCHAR(255) DEFAULT NULL COMMENT '描述信息，平面图展示用',
  u_height     SMALLINT UNSIGNED NOT NULL DEFAULT 42 COMMENT '总U数，常见 42/47/48',
  rated_power_w INT UNSIGNED NOT NULL DEFAULT 5000 COMMENT '额定功率(W)',
  grid_x       SMALLINT UNSIGNED DEFAULT NULL COMMENT '模块布局列坐标，0 起；NULL=未摆放',
  grid_y       SMALLINT UNSIGNED DEFAULT NULL COMMENT '模块布局行坐标，0 起；NULL=未摆放',
  orientation  TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '正面朝向 0=上 1=右 2=下 3=左',
  status       TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '状态 0=停用 1=启用 2=预留 3=外部机柜',
  remark       TEXT DEFAULT NULL COMMENT '备注',
  created_at   VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间(10位时间戳)',
  updated_at   VARCHAR(10) NOT NULL DEFAULT '' COMMENT '更新时间(10位时间戳)',
  PRIMARY KEY (cabinet_id),
  UNIQUE KEY uk_module_cabinet (module_id, cabinet_no),
  KEY idx_module (module_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='机柜';

-- ============================================
-- 设备型号
-- ============================================
DROP TABLE IF EXISTS idc_device_model;
CREATE TABLE idc_device_model (
  model_id    BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '型号ID',
  model_name  VARCHAR(64) NOT NULL COMMENT '型号名称，如 服务器-2U',
  device_type VARCHAR(32) NOT NULL COMMENT '设备类型，可变长字符串，如 switch/router/server/transport',
  rack_style  VARCHAR(32) NOT NULL DEFAULT 'server' COMMENT '机柜内样式，前端可选样式类型',
  u_size      SMALLINT UNSIGNED NOT NULL COMMENT '占用U数',
  rated_power_w INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '单台设备额定功率(W)',
  created_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间(10位时间戳)',
  updated_at VARCHAR(10) NOT NULL DEFAULT '' COMMENT '更新时间(10位时间戳)',
  PRIMARY KEY (model_id),
  UNIQUE KEY uk_model_name (model_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备型号(占用U数)';

-- ============================================
-- 设备台账
-- ============================================
DROP TABLE IF EXISTS idc_device;
CREATE TABLE idc_device (
  device_id   BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '设备ID',
  device_name VARCHAR(128) NOT NULL COMMENT '设备名/sysname',
  status      TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '状态 0=空闲 1=预上架 2=上架 3=预下架',
  sn          VARCHAR(128) NOT NULL COMMENT '序列号，必填且全局唯一',
  oob_mgmt_ip    VARCHAR(45) DEFAULT NULL COMMENT '带外管理IP',
  inband_mgmt_ip VARCHAR(45) DEFAULT NULL COMMENT '带内管理IP',
  asset_no    VARCHAR(64)  DEFAULT NULL COMMENT '资产编号(CMDB)',
  is_company_asset TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '是否公司资产 1=是 0=否（如运营商提供的传输设备）',
  model_id    BIGINT UNSIGNED NOT NULL COMMENT '设备型号 idc_device_model.model_id',
  room_id     BIGINT UNSIGNED DEFAULT NULL COMMENT '所在机房，在架时写入',
  module_id   BIGINT UNSIGNED DEFAULT NULL COMMENT '所在模块，在架时写入',
  cabinet_id  BIGINT UNSIGNED DEFAULT NULL COMMENT '所在机柜，NULL=未上架',
  start_u     SMALLINT UNSIGNED DEFAULT NULL COMMENT '起始U位(底部)',
  end_u       SMALLINT UNSIGNED DEFAULT NULL COMMENT '结束U位(顶部)=start_u+u_size-1',
  remark      TEXT DEFAULT NULL COMMENT '备注',
  created_at  VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间(10位时间戳)',
  updated_at  VARCHAR(10) NOT NULL DEFAULT '' COMMENT '更新时间(10位时间戳)',
  PRIMARY KEY (device_id),
  UNIQUE KEY uk_sn (sn),
  KEY idx_cabinet_u (cabinet_id, start_u, end_u),
  KEY idx_module (module_id),
  KEY idx_model (model_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备台账(含上架位置)';

-- ============================================
-- 布线线缆
-- ============================================
DROP TABLE IF EXISTS idc_cable;
CREATE TABLE idc_cable (
  cable_id     BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '线缆ID',
  cable_no     VARCHAR(64)  DEFAULT NULL COMMENT '线缆编号/标签，选填（一般仅专线填写），非空时全局唯一',
  cable_type   VARCHAR(16)  NOT NULL COMMENT '线缆类型 fiber/copper/power/other',
  status       TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '状态 1=预布放 2=已布放 3=预拆除',
  a_end_type   VARCHAR(16)  NOT NULL DEFAULT 'device' COMMENT 'A端类型 device/odf/other',
  a_device_sn  VARCHAR(128) DEFAULT NULL COMMENT 'A端设备 idc_device.sn',
  a_port_name  VARCHAR(64)  DEFAULT NULL COMMENT 'A端端口名/芯号',
  a_location   VARCHAR(255) DEFAULT NULL COMMENT 'A端配线架/位置',
  b_end_type   VARCHAR(16)  NOT NULL DEFAULT 'device' COMMENT 'B端类型 device/odf/other',
  b_device_sn  VARCHAR(128) DEFAULT NULL COMMENT 'B端设备 idc_device.sn',
  b_port_name  VARCHAR(64)  DEFAULT NULL COMMENT 'B端端口名/芯号',
  b_location   VARCHAR(255) DEFAULT NULL COMMENT 'B端配线架/位置',
  length_m     DECIMAL(8,1) DEFAULT NULL COMMENT '长度(米)',
  route_text   VARCHAR(255) DEFAULT NULL COMMENT '走线路径',
  operation_desc VARCHAR(500) DEFAULT NULL COMMENT '操作描述，给机房的部署说明',
  remark       TEXT DEFAULT NULL COMMENT '备注',
  created_at   VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间(10位时间戳)',
  updated_at   VARCHAR(10) NOT NULL DEFAULT '' COMMENT '更新时间(10位时间戳)',
  PRIMARY KEY (cable_id),
  UNIQUE KEY uk_cable_no (cable_no),
  KEY idx_a_device (a_device_sn),
  KEY idx_b_device (b_device_sn),
  KEY idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='布线线缆';

-- ============================================
-- 待录入设备
-- ============================================
DROP TABLE IF EXISTS idc_device_request;
CREATE TABLE idc_device_request (
  request_id     BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '待录入记录ID',
  sn             VARCHAR(128) NOT NULL COMMENT '设备SN',
  device_name    VARCHAR(128) DEFAULT NULL COMMENT '设备名',
  vendor         VARCHAR(128) DEFAULT NULL COMMENT '厂商',
  model_name     VARCHAR(128) DEFAULT NULL COMMENT '型号',
  oob_mgmt_ip    VARCHAR(45)  DEFAULT NULL COMMENT '带外管理IP',
  inband_mgmt_ip VARCHAR(45)  DEFAULT NULL COMMENT '带内管理IP',
  asset_no       VARCHAR(64)  DEFAULT NULL COMMENT '资产编号',
  source         VARCHAR(16)  NOT NULL DEFAULT 'cmdb+online' COMMENT '来源 cmdb/online/cmdb+online',
  status         VARCHAR(16)  NOT NULL DEFAULT 'pending' COMMENT 'pending=待录入 ignored=已忽略',
  remark         TEXT DEFAULT NULL COMMENT '备注',
  handled_by     VARCHAR(64)  DEFAULT NULL COMMENT '处理人',
  first_seen     VARCHAR(10) NOT NULL DEFAULT '' COMMENT '首次发现时间(10位时间戳)',
  last_seen      VARCHAR(10) NOT NULL DEFAULT '' COMMENT '最近扫描时间(10位时间戳)',
  PRIMARY KEY (request_id),
  KEY idx_sn (sn),
  KEY idx_status (status),
  KEY idx_source (source)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='待录入设备';

-- ============================================
-- 内置设备型号
-- ============================================
INSERT INTO idc_device_model (model_name, device_type, rack_style, u_size, rated_power_w) VALUES
('服务器-1U', 'server', 'server', 1, 350),
('服务器-2U', 'server', 'server', 2, 550),
('服务器-4U', 'server', 'server', 4, 900),
('服务器-2U-高密度', 'server', 'server-dense', 2, 750),
('存储设备-4U', 'server', 'storage', 4, 1200),
('交换机-1U', '网络设备', 'switch', 1, 150),
('交换机-2U', '网络设备', 'switch', 2, 300),
('交换机-3U', '网络设备', 'switch', 3, 450),
('交换机-4U', '网络设备', 'switch', 4, 600),
('交换机-2U-光口', '网络设备', 'switch-fiber', 2, 350),
('路由器-1U', '网络设备', 'router', 1, 300),
('防火墙-1U', '网络设备', 'firewall', 1, 250),
('传输设备-1U', '网络设备', 'transport', 1, 200),
('传输设备-2U', '网络设备', 'transport', 2, 400);


-- ============================================
-- 数据库初始化完成
-- ============================================
