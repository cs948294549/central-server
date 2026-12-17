-- L3 路由信息表（BGP / OSPF / route-policy）
-- 采集入口：function_policy/func_router.py collect_and_update_router
-- 组装展示：function_policy/func_l3_topology.py（查询期按规则加工，不改原始数据）
--
-- 说明：
--   l3_router       设备与路由进程，每台设备一行；routers 为 JSON 数组
--   l3_router_peer  控制平面邻接，每行一条（BGP 邻居 / OSPF 启用接口）
--   l3_policy       route-map 条目，按 ip + policy_name + seq 唯一
--   attrs / routers 只存采集到的键，缺键即未知，不写 null / 0 占位

USE netops;

-- ============================================
-- 设备与路由进程
-- ============================================
CREATE TABLE IF NOT EXISTS l3_router (
    device_ip   VARCHAR(45)  NOT NULL COMMENT '设备管理IP',
    sysname     VARCHAR(128) NOT NULL DEFAULT '' COMMENT '设备名',
    vendor      VARCHAR(40)  NOT NULL DEFAULT '' COMMENT '厂商',
    routers     JSON         NOT NULL COMMENT 'BGP/OSPF 进程数组',
    PRIMARY KEY (device_ip)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='L3 设备与路由进程';

-- ============================================
-- 控制平面邻接（BGP 邻居 / OSPF 启用接口）
-- ============================================
CREATE TABLE IF NOT EXISTS l3_router_peer (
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

-- ============================================
-- route-map 条目
-- ============================================
CREATE TABLE IF NOT EXISTS l3_policy (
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


TRUNCATE TABLE l3_router;
TRUNCATE TABLE l3_router_peer;
TRUNCATE TABLE l3_policy;