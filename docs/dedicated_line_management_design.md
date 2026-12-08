# 专线管理功能设计

> 状态：草案
> 日期：2026-12-07

## 1. 背景与需求

需要为网络运维平台增加专线台账管理功能，覆盖五类线路：

| 类型 | 归属 | 可记录范围 |
|---|---|---|
| IDC 自有物理专线 | 自有 | A 端、Z 端两端信息 + 物理路由信息 |
| 云专线 | 运营商 | 仅本端（A 端）信息 |
| 企业带宽专线 | 运营商 | 仅本端（A 端）信息 |
| IDC专线 | 自有 | IDC 出口线路，仅本端（A 端）信息 |
| 家庭宽带 | 运营商 | 主要用于下载流量，仅本端（A 端）信息 |

原始字段清单：

**物理专线**

专线名称、供应商、线路编码、A 端、A 端接入光交/外缆、引接缆、A 端图片、
Z 端、Z 端接入光交/外缆、Z 端引接缆、Z 端图片、路径、距离、路由图、成本

> 注意：一条物理专线缆内可能通过复用时跑多根光纤（例如 4 根），每根光纤各自构成一组独立的 A↔Z 互联。因此专线与"互联组"是 1:N，一组互联内同时包含 A 端和 Z 端的接口。

**云专线**

专线名称、供应商、线路编码、A 端、A 端接入光交/外缆、引接缆、A 端图片

**企业带宽专线**

专线名称、供应商、线路编码、A 端、A 端接入光交/外缆、引接缆、A 端图片

**IDC专线**

专线名称、供应商、线路编码、A 端、A 端接入光交/外缆、引接缆、A 端图片

**家庭宽带**

专线名称、供应商、线路编码、A 端、A 端接入光交/外缆、引接缆、A 端图片

## 2. 设计目标

- 尽可能精简，只保留必要字段；
- 各类专线共用一套接口和页面，避免为每种类型各写一套 CRUD；
- 运营商专线只维护本端信息，不允许出现无意义的 Z 端空数据歧义。

## 3. 方案选型

各类专线的差异只有两点：**有没有 Z 端**、**有没有物理路由信息**；其余（名称、供应商、编码、A 端四件套）完全一致。

考虑过两种方案：

1. **一张表 + `line_type` 区分**（采用）
   - 建表一张、接口一套、前端按类型显隐字段；
   - Z 端与物理路由字段允许为空，由应用层按类型校验必填/禁止填。
2. 三张表分别建
   - 字段重复多、接口重复多、后续新增类型还要再建表，不符合"精简"目标。

结论：**单表 + 类型字段**，用应用层做条件校验。

## 4. 字段设计

| 字段 | 类型 | 说明 | 适用类型 |
|---|---|---|---|
| id | BIGINT UNSIGNED | 主键 | 全部 |
| line_name | VARCHAR(128) NOT NULL | 专线名称 | 全部 |
| line_type | TINYINT | 1=IDC自有物理专线 2=云专线 3=企业带宽专线 4=IDC专线 5=家庭宽带 | 全部 |
| provider | VARCHAR(64) | 供应商（运营商 / 云厂商） | 全部 |
| circuit_code | VARCHAR(64) | 线路编码（运营商电路号或订单号） | 全部 |
| bandwidth_mbps | INT | 带宽（Mbps） | 全部 |
| a_end | VARCHAR(255) | A 端位置：机房-机柜-设备-端口 | 全部 |
| a_odf | VARCHAR(255) | A 端接入光交 / 外缆 | 全部 |
| a_patch_cable | VARCHAR(128) | A 端引接缆 | 全部 |
| a_images | LONGTEXT | A 端图片（JSON 数组，元素为 base64 / data URI） | 全部 |
| z_end | VARCHAR(255) | Z 端位置 | 物理专线 |
| z_odf | VARCHAR(255) | Z 端接入光交 / 外缆 | 物理专线 |
| z_patch_cable | VARCHAR(128) | Z 端引接缆 | 物理专线 |
| z_images | LONGTEXT | Z 端图片（JSON 数组） | 物理专线 |
| line_path | TEXT | 路径（途经点文字描述，可能较长） | 物理专线 |
| distance | VARCHAR(64) | 距离（自由文本，如"3.5km"） | 物理专线 |
| route_map | LONGTEXT | 路由图（base64 / data URI） | 物理专线 |
| cost | DECIMAL(12,2) | 成本（元/月） | 物理专线 |
| remark | TEXT | 描述（自由文本，用于补充说明） | 全部 |
| created_at / updated_at | DATETIME | 审计用 | 全部 |

## 5. DDL

```sql
CREATE TABLE dedicated_line (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
  line_name     VARCHAR(128) NOT NULL COMMENT '专线名称',
  line_type     TINYINT UNSIGNED NOT NULL COMMENT '1=IDC自有物理专线 2=云专线 3=企业带宽专线 4=IDC专线 5=家庭宽带',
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
  route_map     LONGTEXT      DEFAULT NULL COMMENT '路由图(base64或data URI)',
  cost          DECIMAL(12,2) DEFAULT NULL COMMENT '成本(元/月)',
  remark        TEXT         DEFAULT NULL COMMENT '描述(自由文本)',

  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_type (line_type),
  KEY idx_provider (provider),
  KEY idx_circuit_code (circuit_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='专线台账';
```

### 关键取舍

- **`circuit_code` 不加唯一索引**：IDC 自有专线可能没有编码，运营商编码跨供应商时可能重复。若业务确认"供应商 + 编码"唯一，再改唯一索引。
- **Z 端字段不加 DDL 约束**：条件必填（物理专线必须填 Z 端与路由信息，云专线 / 企业带宽专线不得填）放在应用层校验。
- **`distance` 用 `VARCHAR(64)` 存自由文本**：现场记录的可能是"3.5km""约 800 米""同楼"这类无法统一单位的描述，不做数值化，也不参与计算和排序。
- **`line_path` 用 `TEXT`**：路径可能描述多个途经点、机房和跳接，长度不可控。
- **`route_map` 改为 base64 直存**：与 A/Z 端图片一致，统一走图片列，不再依赖文件服务。

## 6. 互联组子表：专线 → 互联组（内含 A/Z 两端接口）

### 为什么需要中间层

一条物理专线的缆内可能通过复用跑多根纤芯（例如 4 根），每根纤芯各自构成一组独立的 A↔Z 互联。如果接口直接挂在专线上，只靠 `line_end` 区分 A/Z，就只知道"这条线有 8 个端口"，却不知道**哪 4 个 A 端端口分别对应哪 4 个 Z 端端口**，互联关系丢失。

### 表结构

一条专线对应 N 个互联组，每个互联组就是一根纤芯/一条通道，组内直接存放 A 端和 Z 端接口：

| 表 | 层级 | 关系 |
|---|---|---|
| `dedicated_line` | 专线台账 | 1 |
| `dedicated_line_link` | 互联组（一根纤芯/一条通道） | 1 条专线 : N 个互联组 |

| 字段 | 类型 | 说明 |
|---|---|---|
| id | BIGINT UNSIGNED | 主键 |
| line_id | BIGINT UNSIGNED | 所属专线 `dedicated_line.id` |
| link_name | VARCHAR(64) | 纤芯/通道名称，如 `芯1`、`主用` |
| a_device_ip | VARCHAR(45) | A 端交换机管理 IP |
| a_device_name | VARCHAR(128) | A 端交换机名称（CMDB sysname 快照） |
| a_port_name | VARCHAR(64) | A 端端口名 |
| a_port_id | INT UNSIGNED | A 端 ifIndex |
| a_port_desc | VARCHAR(255) | A 端端口描述 |
| z_device_ip | VARCHAR(45) | Z 端交换机管理 IP |
| z_device_name | VARCHAR(128) | Z 端交换机名称 |
| z_port_name | VARCHAR(64) | Z 端端口名 |
| z_port_id | INT UNSIGNED | Z 端 ifIndex |
| z_port_desc | VARCHAR(255) | Z 端端口描述 |
| has_z_end | TINYINT | 1=双向（有 Z 端） 0=单向（仅 A 端） |
| remark | TEXT | 描述（自由文本，如该纤芯的用途、临时占用等） |
| created_at / updated_at | DATETIME | 审计用 |

```sql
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
  KEY idx_line (line_id),
  KEY idx_a_port (a_device_ip, a_port_name),
  KEY idx_z_port (z_device_ip, z_port_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='专线互联组(含A/Z两端接口)';
```

### 两种数据形态

| 形态 | `has_z_end` | Z 端字段 | 典型场景 |
|---|---|---|---|
| 双向 | 1 | 必填 | IDC 自有物理专线，A↔Z 两端都是自有设备 |
| 单向 | 0 | 全部为空 | 云专线、企业带宽专线、IDC专线、家庭宽带（只看得到本端） |

- **单向记录只填 A 端**：`z_*` 五个字段留空，`has_z_end = 0` 作为查询和校验的依据，前端隐藏 Z 端输入项；
- **一组互联只有一个 A 端和一个 Z 端**：聚合、主备这类"一端多口"如果复用同一根纤芯，按业务上通常视为多组互联分别建行；确实需要在同一组内挂多个端口时，再拆出接口明细子表，本设计不预先引入。

### 查询示例

```sql
-- 某条专线的全部互联组（双向/单向都返回）
SELECT id, link_name, has_z_end,
       a_device_name, a_port_name, a_port_desc,
       z_device_name, z_port_name, z_port_desc
FROM dedicated_line_link
WHERE line_id = ?
ORDER BY id;
```

```sql
-- 只列出有对端的互联组
SELECT link_name, a_port_name, z_port_name
FROM dedicated_line_link
WHERE line_id = ? AND has_z_end = 1
ORDER BY id;
```

```sql
-- 按端口反查：这个端口属于哪条专线、哪组互联
SELECT l.line_name, k.link_name, k.has_z_end
FROM dedicated_line_link k
JOIN dedicated_line l ON l.id = k.line_id
WHERE (k.a_device_ip = ? AND k.a_port_name = ?)
   OR (k.z_device_ip = ? AND k.z_port_name = ?);
```

### 关键取舍

- **合并成一行而不是继续拆 `port` 表**：绝大多数场景一根纤芯就是 A 端一个口、Z 端一个口，两端放在同一行里配对关系最直观，查询不用 join；代价是同一组内无法再挂"多口聚合"，需要时再按第 7 节拆表。
- **`has_z_end` 显式标记**：不能只看 `z_port_name IS NULL` 判断单向——运维补录时可能出现只填了 Z 端设备名、端口还没填的情况，显式标记可以区分"单向设计"和"数据不完整"。
- **`link_name` 而不是 `fiber_no`**：物理专线可以用 `芯1`、`芯2`，云专线/企业带宽专线/IDC专线可以用 `主用`、`备用`，一个字段覆盖两种语义。
- **状态与流量不落库**：`ifOperStatus`、收发光、流量都是实时数据，存下来立刻过期。查询时用 `device_ip` + `port_name`（或 `port_id`）通过 SNMP / Zabbix 现取。
- **`port_id`（ifIndex）记但不作为稳定主键**：便于直接按 `ifOperStatus.<ifIndex>` 查询，设备重启或端口重编后可能失效，需能回退到按 `port_name` 重新解析。
- **`device_name` / `port_desc` 是快照**：以 `device_ip` 为准，展示时不用再查 CMDB，也不随设备实时同步。

### 可选扩展

- 每根纤芯在光交上的具体端子（A 端 ODF 位置、Z 端 ODF 位置）与线缆层级的 `a_odf` / `z_odf` 不同，如现场需要精确到端子，可在 `dedicated_line_link` 上加 `a_odf_pos` / `z_odf_pos`；
- 若后续要记录每纤芯的衰减、熔接点等测试数据，再挂独立的测试记录表，不放进 `link` 主表。

## 7. 图片存储方案

初版按 URL 存储，后调整为 **base64 直存数据库**（避免文件服务/URL 管理的额外复杂度）。

### 调整内容

- `a_images` / `z_images` 由 `JSON` 改为 `LONGTEXT`；
- 内容为 JSON 数组，元素是 base64 字符串或 `data:image/jpeg;base64,...` 形式的 data URI。

### 使用注意事项

- **列表接口禁止 `SELECT *`**：base64 单行可能数 MB，列表页一次返回 20 行即几十 MB。列表只查业务字段，图片在详情接口单独取，或在 SQL 里显式列出字段避开图片列。
- **前端上传前压缩**：base64 比原图膨胀约 33%，建议现场照片压到单张 200–500KB 并限制长边像素。
- **`max_allowed_packet`**：MySQL 8 默认一般够用；若一次提交多张原图，需确认该参数。
- 图片继续增多、需要单张管理时，拆出子表：
  `dedicated_line_image(line_id, end, sort, content LONGTEXT)`，可支持单张懒加载，也避免更新业务行时重写整列图片。

## 8. 暂未纳入、后续可扩展

- `bandwidth_mbps` 带宽（Mbps）：已纳入字段，三类专线通用；
- `status`（在用 / 退租）：如需退租统计、状态看板；
- 计费周期（月付 / 年付）：`cost` 目前约定为元/月。
