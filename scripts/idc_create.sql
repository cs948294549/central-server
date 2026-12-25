-- 机房管理建表脚本
-- 使用方式：在 netops 库执行本文件；确认无误后再合并到 scripts/db_create.sql
-- 共 7 张表：idc_room / idc_module / idc_cabinet / idc_device_model / idc_device / idc_cable / idc_device_request

USE netops;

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
  a_device_id  BIGINT UNSIGNED DEFAULT NULL COMMENT 'A端设备 idc_device.device_id',
  a_port_name  VARCHAR(64)  DEFAULT NULL COMMENT 'A端端口名/芯号',
  a_location   VARCHAR(255) DEFAULT NULL COMMENT 'A端配线架/位置',
  b_end_type   VARCHAR(16)  NOT NULL DEFAULT 'device' COMMENT 'B端类型 device/odf/other',
  b_device_id  BIGINT UNSIGNED DEFAULT NULL COMMENT 'B端设备 idc_device.device_id',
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
  KEY idx_a_device (a_device_id),
  KEY idx_b_device (b_device_id),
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
('交换机-1U', 'switch', 'switch', 1, 150),
('交换机-2U', 'switch', 'switch', 2, 300),
('交换机-3U', 'switch', 'switch', 3, 450),
('交换机-4U', 'switch', 'switch', 4, 600),
('交换机-2U-光口', 'switch', 'switch-fiber', 2, 350),
('路由器-1U', 'router', 'router', 1, 300),
('防火墙-1U', 'firewall', 'firewall', 1, 250),
('传输设备-1U', 'transport', 'transport', 1, 200),
('传输设备-2U', 'transport', 'transport', 2, 400);
