-- 意图规划：意图定义主表
-- 在配置模板之上再封装一层：用户只填少量统一入参，由绑定在"模板 × 厂商"上的
-- 转换脚本把入参展开成各模板所需的参数，最终产出每台设备的意图并交给 Jinja 渲染。
-- 设计说明见 docs/device_onboarding/intent_planning_requirements.md
CREATE TABLE IF NOT EXISTS `intent` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `iid` VARCHAR(64) NOT NULL COMMENT '意图 ID，业务主键',
  `name` VARCHAR(200) NOT NULL COMMENT '意图名称，如"rsw 上线"',
  `arch_type` VARCHAR(100) NOT NULL DEFAULT '' COMMENT '架构类型标识：mdu-rsw / mdu-csw',
  `description` TEXT COMMENT '用途与适用场景说明',
  `tags` JSON COMMENT '标签，如 ["rsw", "mdu"]',
  `is_active` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用（0=停用，1=启用）',
  `unit_size` INT UNSIGNED NOT NULL DEFAULT 1 COMMENT '一个单元的设备台数，如 rsw 成对上线为 2',
  `input_schema` JSON NOT NULL COMMENT '统一入参清单，数组格式；key 与模板参数名无关',
  `test_inputs` JSON COMMENT '样例入参，供试运行与回归',
  `created_by` VARCHAR(100) NOT NULL DEFAULT '' COMMENT '创建人',
  `updated_by` VARCHAR(100) NOT NULL DEFAULT '' COMMENT '最后修改人',
  `created_at` VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间（Unix 时间戳）',
  `updated_at` VARCHAR(10) NOT NULL DEFAULT '' COMMENT '最后修改时间（Unix 时间戳）',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_iid` (`iid`),
  KEY `idx_name` (`name`),
  KEY `idx_arch_type` (`arch_type`),
  KEY `idx_active` (`is_active`),
  KEY `idx_updated_at` (`updated_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='意图定义主表';


-- 意图模板绑定表：一行 = 一个意图 × 一个模板 × 一个厂商 × 一段转换脚本
-- 绑定由人工逐条添加，不按模板的厂商列表自动补齐：新增厂商需要把全部参数
-- 按该厂商重新适配，脚本没写好之前不应该产出配置。
-- 运行时按设备行的 (tid, vendor) 精确匹配，匹配不到直接报错，不做兜底。
CREATE TABLE IF NOT EXISTS `intent_binding` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `iid` VARCHAR(64) NOT NULL COMMENT '所属意图，关联 intent.iid',
  `tid` VARCHAR(64) NOT NULL COMMENT '引用的配置模板，关联 arch_template.tid',
  `vendor` VARCHAR(50) NOT NULL COMMENT '厂商代号，须在该模板的厂商列表内',
  `mode` VARCHAR(10) NOT NULL DEFAULT 'create' COMMENT 'create=新建整份配置，modify=现网增量；只标注风险与顺序，不裁剪渲染结果',
  `sort_order` INT UNSIGNED NOT NULL DEFAULT 10 COMMENT '下发顺序，数字小的先下发；增量默认 10，新建默认 20',
  `code` MEDIUMTEXT NOT NULL COMMENT '该模板该厂商专属的转换脚本（Python）',
  `version` INT UNSIGNED NOT NULL DEFAULT 1 COMMENT '该行脚本的版本号，内容变化时自增',
  `created_at` VARCHAR(10) NOT NULL DEFAULT '' COMMENT '创建时间（Unix 时间戳）',
  `updated_at` VARCHAR(10) NOT NULL DEFAULT '' COMMENT '最后修改时间（Unix 时间戳）',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_iid_tid_vendor` (`iid`, `tid`, `vendor`),
  KEY `idx_iid` (`iid`),
  KEY `idx_tid` (`tid`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='意图模板绑定表（含转换脚本）';


-- 转换脚本版本快照表
-- 绑定内容（code / mode / sort_order）有变化时插一条，仅供查看历史，不提供回滚。
-- 只改意图基础字段不产生新版本。
CREATE TABLE IF NOT EXISTS `intent_binding_snapshot` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `iid` VARCHAR(64) NOT NULL COMMENT '所属意图',
  `tid` VARCHAR(64) NOT NULL COMMENT '模板 ID',
  `vendor` VARCHAR(50) NOT NULL COMMENT '厂商代号',
  `version` INT UNSIGNED NOT NULL COMMENT '版本号',
  `code` MEDIUMTEXT COMMENT '该版本的脚本全文',
  `mode` VARCHAR(10) NOT NULL DEFAULT 'create' COMMENT '该版本的模式',
  `sort_order` INT UNSIGNED NOT NULL DEFAULT 10 COMMENT '该版本的下发顺序',
  `change_summary` VARCHAR(500) COMMENT '变更摘要',
  `updated_by` VARCHAR(100) NOT NULL DEFAULT '' COMMENT '修改人',
  `updated_at` VARCHAR(10) NOT NULL DEFAULT '' COMMENT '修改时间（Unix 时间戳）',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_iid_tid_vendor_version` (`iid`, `tid`, `vendor`, `version`),
  KEY `idx_binding` (`iid`, `tid`, `vendor`),
  KEY `idx_updated_at` (`updated_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='转换脚本版本快照表';
