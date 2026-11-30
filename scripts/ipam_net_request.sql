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
CREATE TABLE IF NOT EXISTS ipam_net_request(
    id BIGINT NOT NULL AUTO_INCREMENT COMMENT '请求ID',
    ip VARCHAR(128) COLLATE utf8_bin NOT NULL COMMENT '网络地址，口径同 ipam_net.ip',
    mask VARCHAR(4) COLLATE utf8_bin NOT NULL COMMENT '前缀长度，口径同 ipam_net.mask',
    gateway VARCHAR(128) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '接口IP，登记时写入 ipam_net.gateway',
    device_ip VARCHAR(64) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源设备IP',
    device_name VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源设备名',
    port_name VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源接口名',
    port_alias VARCHAR(300) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '来源接口描述',
    port_status VARCHAR(30) COLLATE utf8_bin NOT NULL DEFAULT '' COMMENT '接口物理状态，口径同 ports.oper_statu',
    status VARCHAR(10) COLLATE utf8_bin NOT NULL DEFAULT 'pending' COMMENT 'pending=待登记 ignored=已忽略',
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
