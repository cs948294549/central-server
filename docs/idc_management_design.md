# 机房管理功能设计

## 文档信息

- 创建时间: 2026-12-23
- 状态: 设计中（未开发）
- 版本: v1.24
- 修订: v1.24 机房总览增加「布局俯视图 / 按排展示」切换，默认显示模块网格俯视图；v1.23 待录入设备批量录入时，型号统一选择，带外管理 IP / 带内管理 IP / 资产编号按每台设备单独填写（预填扫描值）；v1.22 设备台账增加「待录入设备」页签：后端定时扫描 CMDB 与线上数据按 SN 比对生成待录入记录，前端查询列表、忽略/备注、选择型号等信息后批量录入设备台账；v1.21 `idc_device` 增加 `status` 设备状态（0=空闲 1=预上架 2=上架 3=预下架），设备台账增加状态汇总、筛选与状态流转操作；v1.20 `idc_module` 增加 `row_axis`（排方向：0=横向按网格行，1=纵向按网格列），按排查看按模块排方向分组；v1.19 `idc_cabinet` 增加 `rated_power_w` 额定功率，`idc_device_model` 增加 `rated_power_w` 单台设备额定功率；机柜统计已用功率、负载率与超电标记；v1.18 新增 P7「布线管理」与 `idc_cable` 表、`/idc/cable/*` 接口，设备抽屉接入关联线缆；v1.17 `idc_device_model` 增加 `rack_style`（机柜内样式，前端可选：服务器 / 高密度服务器 / 存储 / 交换机电口 / 交换机光口 / 路由器 / 防火墙 / 传输设备 / 其他），用于 U 位面板渲染；v1.16 精简 `idc_device` 索引，只保留 `PRIMARY KEY (device_id)`、`uk_sn`、`idx_cabinet_u`、`idx_module`、`idx_model`，去掉 `idx_room / idx_oob_mgmt_ip / idx_inband_mgmt_ip / idx_asset_no / idx_device_name`；v1.15 新增 5.4 查询与性能：先分页设备再按主键 join 小表、避免 N+1、维度表缓存；v1.14 `idc_device` 去掉 `model_name / u_size` 快照字段，只保留 `model_id` 引用型号（名称、类型、U 数从型号表读取）；型号被设备引用时禁止修改 `u_size`；v1.13 `device_type VARCHAR(32)` 移到 `idc_device_model`，设备通过型号引用带出设备类型与占用 U 数，`idc_device` 不再存 `device_type`；v1.12 `idc_device.mgmt_ip` 拆为 `oob_mgmt_ip`（带外管理 IP）和 `inband_mgmt_ip`（带内管理 IP）；v1.11 `idc_device.sn` 改为必填 `NOT NULL` 并加唯一键 `uk_sn`；v1.10 `idc_device.category` 改为 `device_type VARCHAR(32)` 可变长字符串，用于区分 switch / router / server 等；v1.9 `idc_device_model` 精简为 `model_id + model_name + u_size`，去掉 `category / is_active / sort_num / remark`；设备类型 `category` 改为 `idc_device` 自身字段；v1.8 `idc_cabinet` 唯一键改为 `(module_id, cabinet_no)`（机柜编号模块内唯一），仍不建位置唯一键；v1.7 去掉 `uk_module_pos`（格子占用改由应用层校验）；机柜状态新增 `3=外部机柜`；v1.6 主键统一改为业务名：`room_id` / `module_id` / `cabinet_id` / `model_id` / `device_id`；v1.5 `idc_room` 去掉 `uk_room_name`，机房名称允许重名，仅 `room_code` 唯一；v1.4 模块唯一键只保留 `(room_id, module_code)`，去掉 `uk_room_module_name`，模块名称允许同机房重名；v1.3 去掉 `idc_module.floor`，模块位置统一用 `physical_room` 表示；v1.2 新增机房模块 `idc_module`：一个机房下多个模块、分布在不同物理房间，布局与按排查看按模块维护；`idc_room` 去掉楼层/网格/布局版本字段，`idc_cabinet` 改挂 `module_id`，`idc_device` 增加 `module_id`；v1.1 新增 P6「机房总览（按排查看）」与 `/idc/room/overview`；机柜状态改为 启用 / 预留 / 停用；v1.0 初版
- 界面草图: [`idc_management_ui.drawio`](./idc_management_ui.drawio)（机房列表 / 机房模块管理 / 模块布局 / 机柜 U 位 / 设备型号管理 / 设备台账 / 机房总览-按排查看）

在 central-server 中增加机房物理位置管理：先建机房，在机房下建模块（模块分布在不同物理房间），按模块画布局，再往布局里摆机柜，最后把设备放进机柜并记录 U 位。设备按型号区分占用高度（服务器 1U/2U/4U、交换机 1U~4U、传输设备等），型号可在页面新增。后端沿用 Flask + MySQL，前端沿用 chen_vue 的 Vue 2 + Element UI。

---

## 一、背景与目标

现状与问题：

- 意图规划已经能把参数转换成配置内容，但参数里的机房、机柜、U 位等物理位置信息没有统一来源，只能靠人工填写，容易写错、写重。
- 设备台账（CMDB）里只有机房名、机柜名两个文本字段（`idcEname` / `rackName`），没有机柜内 U 位，也没有机房布局。
- 机柜里哪些 U 位被占、哪些设备上下相邻，目前没有地方记录。

目标：

1. 维护机房台账、机房模块（分布在不同物理房间）与模块布局（网格平面）；
2. 在模块布局里摆放机柜，记录机柜编号、总 U 数、朝向；
3. 维护设备型号（类型 + 占用 U 数），支持新增；
4. 把设备放到机柜的具体 U 位，自动校验越界与重叠，支持移动、下架；
5. 为后续意图规划的参数选择提供机房 / 机柜 / 空闲 U 位查询接口。

**不在本期范围：** 3D 机房展示、供电/温湿度/功耗监控、端口连线与走线、设备上下架历史流水、CMDB 双向同步、机柜门禁/锁、设备 SNMP 实时状态（只展示台账字段）。

---

## 二、页面与路由

| 编号 | 页面 | 路由 | 菜单 | 作用 |
|---|---|---|---|---|
| P1 | 机房列表 | `/idc/room` | 显示 | 机房的新增 / 编辑 / 删除，管理机房下的模块 |
| P2 | 模块布局 | `/idc/room-layout` | 隐藏 | 按模块的网格画布上摆放机柜，编辑机柜信息 |
| P3 | 机柜 U 位 | `/idc/cabinet` | 隐藏 | 机柜 U 位视图，设备上架 / 移动 / 下架 |
| P4 | 设备型号管理 | `/idc/device-model` | 显示 | 维护设备型号（类型、占用 U 数） |
| P5 | 设备台账 | `/idc/device` | 显示 | 全部设备的搜索、筛选与位置查看 |
| P6 | 机房总览（按排查看） | `/idc/room-view` | 显示 | 按模块切换，按排并排展示机柜正面 U 位与设备，支持筛选、缩放、上架选位 |
| P7 | 布线管理 | `/idc/cabling` | 显示 | 维护设备端口 / 配线架之间的线缆，支持预布放、确认布放、预拆除、确认拆除 |

菜单挂在新目录「机房管理」下（`pages` 表新建目录 + 7 条页面记录，P2/P3 为隐藏路由，`hide = 1`）。权限沿用 `pages` / `pages_uri`，接口路径统一 `/idc/*`。

---

## 三、核心概念与规则

### 3.1 机房、模块与布局

- **机房（`idc_room`）**：DC 级台账，如 `DC07 博兴机房`。字段为编码、名称、地址、服务商、备注；机房本身不承载布局。
- **模块（`idc_module`）**：一个机房下有多个模块，模块分布在不同物理房间。字段为所属机房、模块编码（机房内唯一，如 `2F-4D`）、模块名称、所在房间（`physical_room`，包含楼层信息，如 `2F-4D 机房`）、布局网格、排方向（`row_axis`，0=横向按网格行，1=纵向按网格列）、`layout_version`、备注。
- **平面图按模块做**：每个模块对应一张**网格布局** `grid_cols × grid_rows`（列 × 行），默认 `20 × 10`，可在模块编辑里调整（建议范围 5~100）。
- 网格只表示相对位置，不对应真实尺寸；一个机柜占 **1 个格子**，用 `(grid_x, grid_y)` 定位，`0` 起算：`grid_x` 是列（从左往右），`grid_y` 是行（从上往下）。
- 机柜可以已创建但**未摆放**（`grid_x / grid_y` 为 `NULL`），放在布局页右侧「未摆放」列表里，拖到网格上即摆放。
- 同一模块同一格子只能放一个机柜；机柜有朝向 `orientation`（0 上 / 1 右 / 2 下 / 3 左），仅用于布局展示正面的方向。
- 按排查看以模块为单位：`grid_y` 相同的机柜属于同一排。

### 3.2 机柜与 U 位

- 机柜字段：所属模块（`module_id`）、机柜编号（`cabinet_no`，**模块内唯一**）、名称（可选）、描述（`description`，可选，用于平面图展示）、总 U 数（`u_height`，默认 42，下拉常用 42 / 47 / 48，也可自定义 1~60）、额定功率（`rated_power_w`，单位 W，默认 5000）、朝向、状态（启用 / 预留 / 停用 / 外部机柜）、备注。
- 状态取值：`1=启用`（可上架设备）、`2=预留`（不可上架新设备，已有设备保留）、`0=停用`（不可上架新设备，已有设备保留）、`3=外部机柜`（仅作平面图占位展示，不可上架新设备，已有设备保留）。
- U 位编号约定：**U1 在最底部，向上递增到 U`u_height`**（与机柜正面丝印一致）。界面从上往下显示 U42 → U1。
- 设备占用连续 U 位：`[start_u, end_u]`，其中 `end_u = start_u + u_size - 1`，`u_size` 来自设备型号。
- 机柜编号沿用 IDC 规范（如 `MDU1A.N3.net.DC07`），由人工录入，不做格式强校验，只校验模块内不重复。

### 3.3 设备型号

- `idc_device_model` 字段为：`model_id`、`model_name`（型号名称，全局唯一）、`device_type`、`rack_style`（机柜内样式，前端可选）、`u_size`（占用 U 数，1~20）、`rated_power_w`（单台设备额定功率，单位 W）、`created_at`、`updated_at`。
- 型号可以按业务建得更细（例如 `服务器-1U`、`服务器-2U`、`服务器-4U`、`交换机-1U`~`交换机-4U`、`传输设备-1U` 等），设备通过 `model_id` 引用型号并带出占用 U 数。
- 设备类型 `device_type`（可变长字符串，如 `switch`、`router`、`server`、`firewall`、`transport` 等）是**型号的字段**，放在 `idc_device_model` 里；设备通过 `model_id` 引用型号带出设备类型与占用 U 数，用于台账筛选和 U 位视图着色。
- 内置型号（初始化脚本写入，可在页面继续新增）：

| 型号名称 | 占用 U 数 |
|---|---|
| 服务器-1U / 服务器-2U / 服务器-4U | 1 / 2 / 4 |
| 交换机-1U / 交换机-2U / 交换机-3U / 交换机-4U | 1 / 2 / 3 / 4 |
| 传输设备-1U / 传输设备-2U | 1 / 2 |

- 新增型号：填型号名称、`device_type`、机柜内样式 `rack_style`、占用 U 数（1~20）、额定功率 `rated_power_w`（W）；`rack_style` 前端提供多种面板样式可选（服务器 / 高密度服务器 / 存储 / 交换机电口 / 交换机光口 / 路由器 / 防火墙 / 传输设备 / 其他）。型号被设备引用后不能删除；型号名称、`device_type` 可直接修改并立即生效；`u_size` 在被设备引用时禁止修改（需先调整引用设备），保证已上架设备的 `start_u / end_u` 不失效。

### 3.4 设备与上架

- 设备台账字段：设备名（sysname）、状态 `status`（0=空闲 1=预上架 2=上架 3=预下架）、SN（必填，全局唯一）、带外管理 IP（`oob_mgmt_ip`）、带内管理 IP（`inband_mgmt_ip`）、资产编号（CMDB，可选）、是否公司资产 `is_company_asset`（1=是 0=否，非公司设备如运营商提供的传输设备）、型号 `model_id`（引用 `idc_device_model`）、备注；位置字段为机房、模块、机柜、起始 U 位、结束 U 位。设备类型与占用 U 数通过 `model_id` 关联型号表读取，不在设备表冗余。
- 设备状态 `status`：`0=空闲`（无位置）、`1=预上架`（填写规划位置，未实际安装）、`2=上架`（填写实际位置）、`3=预下架`（保留实际位置，计划拆除）。
  - 空闲：位置字段全空；
  - 预上架 / 上架 / 预下架：`room_id`、`module_id`、`cabinet_id`、`start_u`、`end_u` 均有值。
- 状态流转：空闲 → 预上架 → 上架；上架 → 预下架 → 空闲；支持取消预上架（预上架→空闲）、取消预下架（预下架→上架）；同时保留空闲直接上架、上架直接下架的快捷操作。占用校验将 `上架 + 预上架 + 预下架` 都视为占用 U 位。
- 一台设备同一时刻只能在一个机柜的一个 U 位区间内；移动位置就是改 `cabinet_id / start_u`（跨模块时同时更新 `room_id / module_id`），不做历史记录。
- 上架 / 移动校验（服务端在事务内完成，先 `SELECT ... FOR UPDATE` 锁机柜行）：
  1. 机柜存在且状态为启用（预留 / 停用机柜不允许新增上架，已有设备保留展示）；
  2. `start_u >= 1` 且 `end_u = start_u + 型号.u_size - 1 <= u_height`；
  3. 同机柜内其它设备占用区间 `[start_u, end_u]` 不得与本设备新区间相交（移动时排除自己）；
  4. 校验通过后写入 `room_id`、`module_id`（取机柜所属模块及其机房）、`cabinet_id`、`start_u`、`end_u`。
- 设备上的 `end_u` 落库（`start_u + 型号 u_size - 1`），用于快速判断占用区间；设备类型、型号名称、U 数均从型号表读取，不在 `idc_device` 存快照。型号被设备引用后禁止修改 `u_size`，避免已上架设备区间失效。
- 下架：清空 `room_id / module_id / cabinet_id / start_u / end_u`，设备回到未上架状态，不删除设备。

### 3.5 删除规则

- 删除机柜：机柜内有在架设备时拒绝，提示先下架或移走设备。
- 删除模块：模块内有在架设备时拒绝；无在架设备的模块（可含空机柜）二次确认后级联删除机柜。
- 删除机房：任一下属模块有在架设备时拒绝；无在架设备时二次确认后级联删除其下模块与机柜。
- 删除设备：在架设备拒绝删除，需先下架。
- 删除型号：被任意设备引用时拒绝，提示先调整引用设备。
- 删除机房 / 模块 / 机柜 / 型号均为物理删除，不做软删除（与专线管理一致）。

---

## 四、页面设计

### 4.1 机房列表（P1）

顶部「+ 新建机房」，表格列：

机房编码、机房名称、位置 / 地址、服务商、模块数、机柜数、设备数、U 位使用率（已用 U / 总 U，带进度条）、操作（模块 / 编辑 / 删除）。

新建 / 编辑机房弹窗字段：

| 字段 | 必填 | 说明 |
|---|---|---|
| 机房编码 `room_code` | 是 | 如 `DC07`，全局唯一 |
| 机房名称 `room_name` | 是 | 可重名，仅用于展示 |
| 位置 / 地址 `location` | 否 | 自由文本 |
| 服务商 `provider` | 否 | 自由文本 |
| 备注 `remark` | 否 | 自由文本 |

**模块管理**：点机房的「模块」打开该机房的模块列表（抽屉或独立区域），表格列：

模块编码、模块名称、所在房间、布局（列 × 行）、排方向（横向 / 纵向）、机柜数、设备数、U 位使用率、操作（布局 / 按排查看 / 编辑 / 删除）。

新增 / 编辑模块弹窗字段：

| 字段 | 必填 | 说明 |
|---|---|---|
| 模块编码 `module_code` | 是 | 如 `2F-4D`，同一机房内唯一 |
| 模块名称 `module_name` | 是 | 如 `2F-4D 模块` |
| 所在房间 `physical_room` | 否 | 模块所在物理房间 / 区域，含楼层信息，如 `2F-4D 机房` |
| 布局列数 `grid_cols` | 是 | 默认 20 |
| 布局行数 `grid_rows` | 是 | 默认 10 |
| 排方向 `row_axis` | 是 | 0=横向（按网格行分组），1=纵向（按网格列分组），默认 0 |
| 备注 `remark` | 否 | 自由文本 |

- 缩小布局行列时，如果已有摆放的机柜超出新范围，保存报错并提示「第 x 列 / 第 y 行有已摆放机柜，请先移走」。
- 点模块的「布局」进入 P2，点「按排查看」进入 P6；点「设备数」可跳到 P5 并按机房 / 模块过滤。

### 4.2 模块布局（P2）

页面结构：左侧为网格画布，右侧为机柜列表与选中机柜信息，顶部工具栏；画布与机柜都属于当前选中的**模块**。

**工具栏**：当前模块切换下拉（按机房分组，显示 `机房 / 模块编码`）、添加机柜、保存布局、缩放（0.5x~2x）、图例（正常 / 使用率 > 80% / 已满 / 停用 / 未摆放）、「按排查看」按钮（跳转 P6）。

**网格画布**：

- 每格固定尺寸（如 64×52px），格内放机柜块：显示机柜编号 + 描述（单行截断，超出省略号，格内放不下时省略）+ 底部一条 U 使用率进度条 + 朝向小三角；悬停显示完整 tooltip（编号、名称、描述、总 U、已用 U、设备数、状态）。
- 颜色：正常绿、使用率 > 80% 橙、已满红、停用灰、未摆放虚线灰。
- 从右侧「未摆放」列表拖拽机柜到空格子完成摆放；已摆放机柜可拖到另一空格子移动，拖出网格回到未摆放列表。
- 单击机柜选中并在右侧显示详情；双击或点「查看 U 位」进入 P3。
- 「保存布局」批量提交当前模块所有机柜的 `(grid_x, grid_y)`，带模块的 `layout_version` 乐观锁，冲突提示「模块布局已被他人修改，请刷新」。未保存时顶部显示「有未保存的修改」。

**右侧面板**：

- 机柜列表分「已摆放」「未摆放」两组，支持搜索编号；
- 选中机柜详情：机柜编号、所属模块（机房 / 模块）、名称、描述、总 U 数、已用 U / 空余 U、设备数、功率（已用 / 额定 / 负载率，超电时红字提示）、朝向、状态，操作「查看 U 位」「编辑」「删除」；
- 添加 / 编辑机柜弹窗字段：机柜编号（必填，模块内唯一）、名称、描述（如「核心交换机柜」「MDU1A 服务器柜」，建议 20 字以内，平面图展示用）、总 U 数（下拉 42 / 47 / 48 + 自定义）、朝向（上 / 右 / 下 / 左）、状态（启用 / 预留 / 停用 / 外部机柜）、备注。
- 修改总 U 数时，若新值小于该机柜内设备的最大 `end_u`，拒绝保存并提示占用到 U 几。

### 4.3 机柜 U 位（P3）

页面结构：左侧为机柜 U 位视图，右侧为机柜信息 + 上架面板 + 设备列表。

**U 位视图**：

- 竖向机柜，从上到下依次 U`u_height` → U1；左侧刻度列标 U 号，每行固定高度（如 15px）。
- 已占用 U 位渲染为设备块，高度 = `u_size` 行：显示设备名 + 型号（空间够时第二行显示 SN / 带外管理 IP），颜色按 `device_type` 映射：交换机绿、路由器青、服务器蓝、防火墙橙、传输设备紫、未知类型灰；悬停显示完整信息。
- 空闲 U 位白底，鼠标悬停高亮；点击某个空 U 位打开上架弹窗并预填起始 U 位。
- 顶部摘要：机柜编号、所属机房 / 模块、总 U 数、已用 U、空余 U、设备数、额定功率、已用功率、功率负载率（超电时标记）、空闲区间列表（如 `U1-U6、U11-U18`）。

**上架 / 调整弹窗**（从空 U 位点击、拖拽设备块、或「上架设备」按钮打开）：

- 选择设备：下拉选择未上架设备（可按名称 / SN / IP 搜索），或先到 P5 / 弹窗内「新建设备」；
- 选择型号：带出占用 U 数；
- 起始 U 位：下拉只列出**合法起始位**（不越界、不重叠），也可点「找空位」自动选最小的可用起始位；
- 实时预览：在 U 位视图上高亮将要占用的区间，冲突时红色提示并禁止提交；
- 提交调用 `/idc/device/place`，失败时把服务端冲突信息原样提示。

**交互**：

- 已上架设备块可直接上下拖拽到新的起始 U 位，松开前实时判断合法性（合法绿色、非法红色），松开后调用上架接口移动；不支持跨机柜拖拽（跨机柜走「移动」弹窗选择目标机柜）。
- 单击设备块打开设备抽屉：设备名、SN、带外管理 IP、带内管理 IP、资产编号、类型、型号、占用 U 数、位置（机房 / 机柜 / U 起止）、备注，操作「编辑」「移动」「下架」「删除」。
- 「下架」二次确认后调用 `/idc/device/unplace`，设备回到未上架状态。

### 4.4 设备型号管理（P4）

表格列：型号名称、设备类型、机柜内样式、占用 U 数、额定功率、机柜内预览、引用设备数、操作（编辑 / 删除）。

- 顶部「+ 新增型号」；新增 / 编辑弹窗字段：型号名称、设备类型 `device_type`（下拉可选 switch / router / server / firewall / transport / other，也可手工输入其它字符串）、机柜内样式 `rack_style`（下拉选择）、占用 U 数（1~20）；弹窗内带机柜内预览，表格中也按所选样式展示。
- 型号被设备引用时禁止删除；改名或改 `device_type` 立即生效；被设备引用时禁止修改 `u_size`。
- `device_type` 为可变长字符串，常见取值 `switch` / `router` / `server` / `firewall` / `transport` / `other`，后续可扩展；前端按类型值做颜色和中文标签映射，未识别到的值显示原值 + 灰色，不在后端存储中文。

### 4.5 设备台账（P5）

顶部状态汇总卡片：空闲 / 预上架 / 上架 / 预下架 / 全部设备，点击可按状态筛选；筛选条件：关键字（设备名 / SN / 带外管理 IP / 带内管理 IP）、机房、模块、机柜、设备类型、状态；分页默认 20 条。

表格列：设备名、状态、SN、带外管理 IP、带内管理 IP、资产编号、公司资产、类型、型号、占用 U 数、额定功率、所在机房、所在模块、机柜编号、机柜名称、U 位（`U31-U34` 或 `--`）、操作（按状态显示预上架 / 直接上架 / 确认上架 / 取消预上架 / 预下架 / 直接下架 / 确认下架 / 取消预下架 / 查看位置 / 编辑 / 删除）。

- 「查看位置」跳转 P3 并定位到对应机柜，高亮该设备；
- 工具栏提供「导出 Excel」，按当前筛选条件导出全部匹配设备的位置表（状态、设备名、SN、设备类型、型号、占用 U 数、机房、模块、机柜编号、机柜名称、U 位、是否公司资产、备注），供机房查看上线设备位置；
- 新增 / 编辑设备弹窗字段：设备名（必填）、SN（必填，全局唯一）、带外管理 IP（`oob_mgmt_ip`）、带内管理 IP（`inband_mgmt_ip`）、资产编号、是否公司资产（`is_company_asset`，默认是）、型号（必选，选择后带出设备类型与占用 U 数）、备注。


#### 4.5.1 待录入设备（设备台账页签）

后端定时扫描 CMDB 与线上数据，按 SN 与设备台账比对，未录入台账的设备生成一条待录入记录；前端只负责查询和录入，不做扫描/比对。

- 设备台账页顶部增加「设备台账 / 待录入设备」页签，待录入页签显示待录入数量角标；
- 待录入列表筛选：状态（待录入 / 已忽略）、来源（CMDB / 线上数据 / CMDB + 线上）、关键字（SN / 设备名 / 厂商 / 型号 / IP）；
- 表格列：SN、设备名、厂商 / 型号、带外管理 IP、带内管理 IP、资产编号、来源、状态、首次发现、最近扫描、备注、操作（录入 / 忽略或取消忽略 / 备注）；
- 支持勾选多条记录批量「录入台账」，录入弹窗填写台账参数：
  - 设备型号 `model_id`（必选，统一套用到所选设备，带出设备类型、机柜内样式、占用 U 数与额定功率）；
  - 带外管理 IP、带内管理 IP、资产编号：按每台设备单独填写，弹窗表格内逐行编辑，已预填扫描值；
  - 备注统一填写（留空时使用记录中扫描到的值）；
  - SN、设备名取待录入记录的值；录入成功后设备以「空闲」状态进入设备台账，并从待录入列表移除；SN 已存在等失败项单独提示；
- 支持批量忽略 / 取消忽略、修改备注。


### 4.6 机房总览（按排查看，P6）

机房总览支持两种视图切换，默认显示**布局俯视图**，切换到**按排展示**后才按排渲染机柜正面 U 位视图。

- **布局俯视图（默认）**：按模块的 `grid_cols × grid_rows` 网格渲染俯视图，机柜显示在 `(grid_x, grid_y)` 对应格子中，展示机柜编号、描述、U 使用率、状态颜色、正面朝向和超电标记；点击机柜进入机柜 U 位页。
- **按排展示**：把机柜按模块的排方向分组，每排横向并排渲染成完整的机柜正面 U 位视图。

**排的划分**：复用模块的布局网格坐标，由模块的 `row_axis` 决定：横向（默认）时 `grid_y` 相同的机柜属于同一排，排内按 `grid_x` 升序；纵向时 `grid_x` 相同的机柜属于同一排，排内按 `grid_y` 升序。排号取分组坐标 + 1（显示「第 N 排」）；未摆放机柜（`grid_x / grid_y` 为 `NULL`）不进入按排查看。

**顶部区域**：

- 模块切换（截图中的「机房模块 点击切换」）：顶部标签列出当前机房下的模块，标签显示模块编码 + 机柜数量（如 `2F-4D · 119 个机柜`、`2F-4C · 6 个机柜`），点击切换模块；也可先通过机房下拉切换机房；
- 工具栏：
  - 视图切换：「全部展开」/「机柜总览」——全部展开显示完整 U 位，机柜总览只显示机柜外框与使用率；
  - 状态筛选（带颜色图例）：启用（绿）、预留（黄）、停用（灰）、外部机柜（紫）；
  - 「机柜大小」下拉：放大 / 标准 / 缩小，调整每台机柜的渲染宽度（U 位行高随之等比缩放）；
  - 「上架选位」复选框：勾选后，直接点击任意机柜的空闲 U 位打开上架弹窗并预填机柜与起始 U 位；
- 提示文案：「左右滑动或点击排号下方的箭头，查看其他机柜」。

**排区块**：

- 左侧固定排号列：「第 1 排」「第 2 排」……，带 `←` `→` 按钮，点击后该排机柜横向滚动一屏；
- 右侧为可横向滚动的机柜序列，每台机柜一个卡片：
  - 卡片头部：状态色块 + 机柜编号（如 `E103`）+ 「详情」链接；
  - 机柜主体：左侧 U 号刻度（顶部 U`u_height` → 底部 U1），每行一个 U；已占用 U 位渲染设备块（颜色按 `device_type` 映射，同 P3；块内显示设备名，空间不足时截断；悬停显示完整 tooltip）；空 U 位深色底；
  - 卡片底部：`已用/总U (使用率)`，如 `15/42 (35.7%)`；
  - 鼠标悬停机柜卡片显示描述（`description`）；
- 交互：
  - 单击设备块 → 打开设备抽屉（同 P3，可编辑 / 移动 / 下架 / 删除）；
  - 单击「详情」或机柜编号 → 进入 P3 该机柜 U 位页；
  - 勾选「上架选位」后单击空 U 位 → 打开上架弹窗（预填 `cabinet_id` 与 `start_u`）；
  - 顶部状态筛选只过滤机柜卡片，不影响排的展示；
- 数据一次拉取当前模块全部机柜 + 在架设备（`/idc/module/overview`），前端按排分组渲染；机柜数量多时按排做横向滚动，不做虚拟列表（单模块通常 ≤ 200 个机柜，可接受）。

> 截图里的「服务器保修 / 在保 / 即将过保 / 过保」属于设备保修状态，本期不建字段；后续如需展示，给 `idc_device` 增加 `warranty_expire_at` 或从 CMDB 带出后，在图例与设备块上扩展颜色即可（见待确认）。


### 4.7 布线管理（P7）

记录设备端口与设备端口、设备端口与配线架 / ODF 之间的线缆，支持规划状态流转。页面位于机房管理下，路由 `/idc/cabling`。

**状态**：

| 值 | 状态 | 说明 |
|---|---|---|
| 1 | 预布放 | 已规划布放，尚未确认（新增线缆默认状态） |
| 2 | 已布放 | 实际已布放 |
| 3 | 预拆除 | 计划拆除，尚未确认 |

流转：新增即 `预布放 → 已布放`，`已布放 → 预拆除 → 确认拆除（删除记录）`；支持取消预拆除。列表主要用于导出 Excel 给机房按表部署线缆。

**页面结构**：

- 顶部状态汇总卡片（预布放 / 已布放 / 预拆除 / 全部），点击可按状态筛选；
- 工具栏提供「导出 Excel」，按当前筛选结果导出机房布线部署表；
- 筛选：关键字（线缆编号 / 端口 / 设备 / SN / 型号 / 位置 / 操作描述）、机房、模块、机柜、设备、线缆类型、状态；
- 表格列（机房部署表）：状态、类型、A 端设备、A 端设备 SN、A 端设备型号、A 端位置（机房 / 模块 / 机柜 / U 位）、接口、Z 端设备、Z 端设备 SN、Z 端设备型号、Z 端位置（机房 / 模块 / 机柜 / U 位）、Z 端 IP/接口、操作描述、线缆编号、操作；设备名 / SN / 型号 / 位置由设备台账关联带出；
- 新增 / 编辑弹窗：
  - 线缆编号（选填，一般仅专线填写，填写时全局唯一）、线缆类型（光纤 / 网线 / 电源线 / 其他）；
  - A 端 / Z 端：端点类型可选「设备端口」或「配线架 / ODF / 其他端点」；设备端口选择设备并填写端口名；配线架端点填写位置与端口 / 芯号；
  - 长度（米）、走线路径、操作描述（给机房的部署说明）、备注；状态由列表操作按钮流转，不在表单直接修改；
- 操作按钮按状态显示：预布放（确认布放 / 编辑 / 删除）、已布放（预拆除 / 编辑）、预拆除（确认拆除 / 取消预拆除 / 编辑）；确认拆除后删除该线缆记录。

**与设备抽屉联动**：P3 / P6 的设备抽屉增加「关联线缆」区块，展示该设备参与的线缆、对端与状态，点击「新增 / 管理布线」跳转 P7 并带入设备端点。


---

## 五、数据模型

### 5.1 表关系

```
idc_room 1 ── N idc_module 1 ── N idc_cabinet 1 ── N idc_device（在架）
idc_device_model 1 ── N idc_device（型号引用）
```

- 不做数据库外键，级联与引用检查由业务层处理（与现有项目一致）。
- 机房、模块、机柜、型号、设备主键均为自增 `BIGINT UNSIGNED`，列名分别是 `room_id` / `module_id` / `cabinet_id` / `model_id` / `device_id`。
- 布局网格、`layout_version` 挂在 `idc_module` 上；机柜挂在 `module_id` 下，`room_id` 通过模块归属。
- 设备位置字段（`room_id`、`module_id`、`cabinet_id`、`start_u`、`end_u`）冗余在 `idc_device` 上，查询某机柜占用、某模块 / 某机房设备数无需 join 机柜表；`room_id`、`module_id` 在上架时从机柜及其模块带出。

### 5.2 DDL

完整建表语句后续追加到 `scripts/db_create.sql`（与现有脚本同风格：`DROP TABLE IF EXISTS` + 列注释 + `utf8mb4`）。

```sql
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
  UNIQUE KEY uk_room_module_code (room_id, module_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='机房模块';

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
  UNIQUE KEY uk_module_cabinet (module_id, cabinet_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='机柜';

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
```

内置型号初始化数据：

```sql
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
```

### 5.3 关键取舍

- **模块作为布局单位**：机房只做 DC 级台账，模块承载物理房间、网格与布局版本；机房汇总数据通过模块向上聚合，不单独存统计字段。
- **机柜位置用网格坐标，不用像素比例**：模块布局只需要表达「哪几个柜子挨着、在哪个区域」，网格拖拽比自由画布简单，也不会因缩放产生坐标漂移。
- **`uk_module_cabinet (module_id, cabinet_no)`**：机柜编号在模块内唯一，不同模块可重复使用相同编号；同一模块同一格子只能放一个机柜、`grid_x / grid_y` 必须同时为空或同时有值，均由应用层校验（不建位置唯一索引）。
- **`uk_room_code (room_code)` / `uk_room_module_code (room_id, module_code)`**：机房只约束编码唯一，机房名称允许重名；
- **`uk_room_module_code (room_id, module_code)`**：只约束模块编码在机房内唯一，不同机房可重复使用相同模块编码；模块名称不做唯一约束，允许同机房内重名（展示以模块编码区分）。
- **型号带设备类型、机柜内样式与 U 数**：`idc_device_model` 保留型号名称、`device_type`、`rack_style`、占用 U 数，设备通过 `model_id` 引用即可同时得到类型、样式与 U 数，不在 `idc_device` 重复维护。
- **不在设备表存型号快照**：设备只存 `model_id`，型号名称、`device_type`、`u_size` 通过关联型号表获取；型号被设备引用时禁止改 `u_size`，因此数据唯一、无同步问题。`end_u` 落库只为占用区间查询和展示。
- **`end_u` 落库而不是每次计算**：占用查询直接 `start_u <= ? AND end_u >= ?`，索引可用，也方便展示 `U31-U34`。
- **不建上下架历史表**：本期只保存当前状态；后续需要追溯时再加 `idc_device_log`。
- **设备状态不单独存列**：`cabinet_id IS NULL` 即未上架，避免状态与位置字段不一致。


### 5.4 查询与性能

`idc_device` 展示时主要关联 `idc_device_model`（型号名称、`device_type`、`u_size`）、`idc_cabinet`（机柜编号）、`idc_module`（模块编码）、`idc_room`（机房名称），最多 4 张维度表，且都是**小表 + 主键点查**：

| 表 | 预估量级 | 关联键 |
|---|---|---|
| `idc_device` | 千 ~ 万级 | 主表 |
| `idc_cabinet` | 百 ~ 千级 | `cabinet_id`（主键） |
| `idc_module` | 十 ~ 百级 | `module_id`（主键） |
| `idc_room` | 十 ~ 百级 | `room_id`（主键） |
| `idc_device_model` | 十级 | `model_id`（主键） |

查询策略：

1. **先分页设备，再 join 小表**：`idc_device` 先按筛选条件和 `LIMIT` 取出当前页（默认 20 条），再 `LEFT JOIN` 型号 / 机柜 / 模块 / 机房表补齐展示字段；每页 20 行 × 最多 4 次主键点查，开销可以忽略。
2. **筛选尽量走已有索引**：模块过滤用 `idx_module`；机房过滤先按 `idc_module` 查出该机房的 `module_id` 列表，再 `module_id IN (...)`（`idx_module`）；机柜过滤用 `idx_cabinet_u`；按 `device_type` 过滤时先查 `idc_device_model` 得到符合条件的 `model_id` 列表，再 `d.model_id IN (...)`（`idx_model`）。
3. **不 `SELECT *`**：列表只取展示所需列；设备详情单独接口，避免大字段无谓传输。
4. **避免 N+1**：列表 join 放在一条 SQL 内；如果用应用层组装，按当页的 `model_id / cabinet_id / module_id / room_id` 集合各发一次 `IN` 查询成 map，再拼装，不逐行查。
5. **维度表缓存**：型号、机房、模块、机柜数据变更频率低，接口层可以按 `room_id / module_id` 做进程内缓存（如 60 秒 TTL），写操作时主动失效；前端也可复用下拉数据。
6. **关键字模糊搜索**：设备名 / SN / 带外（带内）管理 IP 的 `LIKE '%关键字%'` 无法走 B+ 树索引，当前设备量级（千 ~ 万）全表扫描在毫秒级可接受；后续数据量上来再考虑前缀匹配或全文索引。

**`idc_device` 索引取舍**（只保留被实际查询命中的索引）：

| 索引 | 是否保留 | 原因 |
|---|---|---|
| `PRIMARY KEY (device_id)` | 保留 | 主键，详情 / 修改 / 上架按设备 ID 定位 |
| `UNIQUE KEY uk_sn (sn)` | 保留 | SN 必填唯一，按 SN 查询与查重 |
| `KEY idx_cabinet_u (cabinet_id, start_u, end_u)` | 保留 | 机柜 U 位视图、上架 / 移动时的区间重叠校验 |
| `KEY idx_module (module_id)` | 保留 | 按模块筛选设备、模块汇总统计 |
| `KEY idx_model (model_id)` | 保留 | 型号引用设备数统计、删除 / 改 U 数前检查引用、按 `device_type` 过滤先查型号再 `IN` |
| `idx_room` | 删除 | 机房过滤先解析成 `module_id IN (...)` 走 `idx_module`；机房维度小，索引收益低 |
| `idx_oob_mgmt_ip` / `idx_inband_mgmt_ip` | 删除 | 列表是 `LIKE '%关键字%'` 模糊搜索，前导通配符用不到 B+ 树索引；后续如需按 IP 精确查询再加 |
| `idx_asset_no` | 删除 | 当前没有按资产编号的精确查询入口，属于预留索引 |
| `idx_device_name` | 删除 | 设备名是 `LIKE '%关键字%'` 模糊搜索，普通索引无法命中 |

**不通过冗余快照解决 join 问题**：`model_name`、`device_type`、`room_name` 等不作为设备表冗余列维护，避免改名 / 换位置时的一致性风险；如果未来设备量到百万级或 join 真成为瓶颈，再引入读模型（展示冗余列或单独列表缓存），由写路径统一更新。


### 5.5 `idc_cable`（线缆表）

| 字段 | 类型 | 说明 |
|---|---|---|
| `cable_id` | BIGINT UNSIGNED | 主键 |
| `cable_no` | VARCHAR(64) | 线缆编号 / 标签，选填（一般仅专线填写），填写时全局唯一 |
| `cable_type` | VARCHAR(16) | `fiber` 光纤 / `copper` 网线 / `power` 电源线 / `other` |
| `status` | TINYINT UNSIGNED | 1 预布放 / 2 已布放 / 3 预拆除 |
| `a_end_type` / `b_end_type` | VARCHAR(16) | 端点类型：`device` 设备端口 / `odf` 配线架/ODF / `other` |
| `a_device_id` / `b_device_id` | BIGINT UNSIGNED | 设备端点关联 `idc_device.device_id`，配线架端点可为空 |
| `a_port_name` / `b_port_name` | VARCHAR(64) | 设备端口名或配线架端口 / 芯号 |
| `a_location` / `b_location` | VARCHAR(255) | 配线架 / ODF / 其它端点位置 |
| `length_m` | DECIMAL(8,1) | 长度（米），可空 |
| `route_text` | VARCHAR(255) | 走线路径 / 备注 |
| `operation_desc` | VARCHAR(500) | 操作描述，给机房的部署说明，如“新接口，预刷配置，布线时直接插好” |
| `remark` | TEXT | 备注 |
| `created_at` / `updated_at` | VARCHAR(10) | 创建 / 更新时间（10位时间戳） |

```sql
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
```



### 5.6 `idc_device_request`（待录入设备表）

| 字段 | 类型 | 说明 |
|---|---|---|
| `request_id` | BIGINT UNSIGNED | 主键 |
| `sn` | VARCHAR(128) | 扫描发现的设备 SN（与台账比对依据） |
| `device_name` | VARCHAR(128) | 扫描发现的设备名 |
| `vendor` / `model_name` | VARCHAR(128) | 扫描发现的厂商 / 型号 |
| `oob_mgmt_ip` / `inband_mgmt_ip` | VARCHAR(45) | 扫描发现的带外 / 带内管理 IP |
| `asset_no` | VARCHAR(64) | 扫描发现的资产编号 |
| `source` | VARCHAR(16) | 来源：`cmdb` / `online` / `cmdb+online` |
| `status` | VARCHAR(16) | `pending` 待录入 / `ignored` 已忽略 |
| `remark` | TEXT | 备注 |
| `handled_by` | VARCHAR(64) | 处理人 |
| `first_seen` / `last_seen` | VARCHAR(10) | 首次发现 / 最近扫描时间（10位时间戳） |

```sql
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
```


---

## 六、接口设计

沿用现有约定：Flask Blueprint `/idc` + `APIResponse` 包装，前端 `src/api/mapis/idc_interface.js`，全部 `POST` + JSON。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| POST | `/idc/room/list` | 机房列表（含模块数、机柜数、设备数、总 U / 已用 U） | 读 |
| POST | `/idc/room/detail` | 机房详情 | 读 |
| POST | `/idc/room/save` | 新增 / 修改机房（带 `room_id` 为修改） | 写 |
| POST | `/idc/room/delete` | 删除机房（下属模块有在架设备时拒绝） | 写 |
| POST | `/idc/module/list` | 模块列表（按 `room_id` 过滤，含机柜数、设备数、总 U / 已用 U） | 读 |
| POST | `/idc/module/detail` | 模块详情 | 读 |
| POST | `/idc/module/save` | 新增 / 修改模块（带 `module_id` 为修改） | 写 |
| POST | `/idc/module/delete` | 删除模块（有在架设备时拒绝） | 写 |
| POST | `/idc/module/layout` | 模块布局数据：网格尺寸、全部机柜位置与占用统计、`layout_version` | 读 |
| POST | `/idc/module/layout/save` | 批量保存机柜位置 / 朝向，`layout_version` 乐观锁（冲突返回 409） | 写 |
| POST | `/idc/module/overview` | 按排查看数据：模块摘要 + 按排分组的机柜（含描述、状态、使用率）+ 各机柜在架设备及 U 区间 | 读 |
| POST | `/idc/cabinet/list` | 机柜列表（按 `module_id` 过滤，可传 `room_id`） | 读 |
| POST | `/idc/cabinet/detail` | 机柜详情 + 全部设备及 U 区间 + 空闲区间 | 读 |
| POST | `/idc/cabinet/save` | 新增 / 修改机柜（带 `cabinet_id` 为修改；编号、U 数、位置、朝向、状态） | 写 |
| POST | `/idc/cabinet/delete` | 删除机柜（有在架设备时拒绝） | 写 |
| POST | `/idc/cabinet/free_u` | 空闲 U 区间；传 `u_size` 时额外返回全部合法起始 U 位 | 读 |
| POST | `/idc/device/list` | 设备台账（关键字、机房、模块、机柜、类型、上架状态，分页） | 读 |
| POST | `/idc/device/detail` | 设备详情 | 读 |
| POST | `/idc/device/save` | 新增 / 修改设备基础信息（带 `device_id` 为修改，不负责上架） | 写 |
| POST | `/idc/device/place` | 上架 / 移动：`device_id`、`cabinet_id`、`start_u` | 写 |
| POST | `/idc/device/unplace` | 下架：清空机柜与 U 位 | 写 |
| POST | `/idc/device/delete` | 删除设备（在架时拒绝） | 写 |
| POST | `/idc/device/summary` | 设备状态汇总（空闲 / 预上架 / 上架 / 预下架） | 读 |
| POST | `/idc/device/plan_rack` | 空闲 → 预上架（填写目标机柜 / 起始 U 位） | 写 |
| POST | `/idc/device/confirm_rack` | 预上架 → 上架 | 写 |
| POST | `/idc/device/cancel_rack` | 预上架 → 空闲（清空位置） | 写 |
| POST | `/idc/device/plan_unrack` | 上架 → 预下架 | 写 |
| POST | `/idc/device/cancel_unrack` | 预下架 → 上架 | 写 |
| POST | `/idc/device/confirm_unrack` | 预下架 → 空闲（清空位置） | 写 |
| POST | `/idc/device/request/list` | 待录入设备列表（状态 / 来源 / 关键字） | 读 |
| POST | `/idc/device/request/update` | 批量标记忽略 / 取消忽略 / 修改备注 | 写 |
| POST | `/idc/device/request/approve` | 批量录入设备台账（型号等台账参数 + 待录入记录 ID） | 写 |
| POST | `/idc/model/list` | 型号列表（含引用设备数） | 读 |
| POST | `/idc/model/save` | 新增 / 修改型号（带 `model_id` 为修改） | 写 |
| POST | `/idc/model/delete` | 删除型号（被引用时拒绝） | 写 |
| POST | `/idc/cable/list` | 线缆列表（关键字、机房、模块、机柜、设备、类型、状态） | 读 |
| POST | `/idc/cable/summary` | 线缆状态汇总（预布放 / 已布放 / 预拆除） | 读 |
| POST | `/idc/cable/detail` | 线缆详情 | 读 |
| POST | `/idc/cable/save` | 新增 / 修改线缆（带 `cable_id` 为修改） | 写 |
| POST | `/idc/cable/delete` | 删除线缆（已布放 / 预拆除时拒绝） | 写 |
| POST | `/idc/cable/confirm_deploy` | 预布放 → 已布放 | 写 |
| POST | `/idc/cable/plan_remove` | 已布放 → 预拆除 | 写 |
| POST | `/idc/cable/confirm_remove` | 预拆除 → 确认拆除（删除线缆记录） | 写 |
| POST | `/idc/cable/cancel_remove` | 预拆除 → 已布放 | 写 |

**权限初始化**：`scripts/db_page.sql` 新增目录「机房管理」+ 6 个页面，以及上述接口的 `pages_uri` 记录（读接口 `is_need_permission = 0`，写接口为 1，与现有页面一致）。

**典型错误返回**：

| 场景 | HTTP / code | message 示例 |
|---|---|---|
| 机柜编号重复 | 400 | 模块内已存在机柜编号 MDU1A.N1 |
| 布局版本冲突 | 409 | 模块布局已被他人修改，请刷新 |
| 机柜格子被占 | 400 | 该位置已有摆放在此的机柜 MDU1A.N2 |
| 设备 U 位越界 | 400 | 起始 U40 + 2U 超出机柜总 U 数 42U |
| 设备 U 位重叠 | 409 | U39-U40 已被设备 app_srv_01 占用 |
| 机柜有设备时删除 | 400 | 机柜内还有 3 台在架设备，请先下架 |
| 模块 / 机房有设备时删除 | 400 | 模块内还有 3 台在架设备，请先下架 |
| SN 为空或重复 | 400 / 409 | 设备 SN 不能为空 / 已存在 SN 为 SN20260001 的设备 |
| 型号被引用时删除 | 400 | 该型号已被 5 台设备引用，无法删除 |
| 型号被引用时改 U 数 | 400 | 该型号已被 5 台设备引用，不能修改占用 U 数 |

---

## 七、落地拆分

### 7.1 数据库

1. `scripts/db_create.sql` 追加「机房管理」一节：5 张表（`idc_room`、`idc_module`、`idc_cabinet`、`idc_device_model`、`idc_device`）+ 内置型号初始化数据；删除顺序按 `idc_device → idc_cabinet → idc_module → idc_device_model → idc_room`。
2. `scripts/db_page.sql` 追加页面、目录与接口权限记录。

### 7.2 后端（central-server）

```
api/api_idc.py                  # 蓝图 /idc，参数校验 + APIResponse，注册到 core/app.py
function_idc/
  func_room.py                  # 机房 CRUD、机房汇总
  func_module.py                # 模块 CRUD、模块布局读取/保存、按排查看数据
  func_cabinet.py               # 机柜 CRUD、空闲 U 计算
  func_device.py                # 设备 CRUD、上架/移动/下架（事务 + 冲突校验）
  func_model.py                 # 型号 CRUD
tables/IdcDB.py                 # DAO，继承 mysqldb_netops，SQL 全部参数化
```

分层约定：api 只做参数校验与 `APIResponse` 封装，调用 `function_idc`；`function_idc` 调用 `IdcDB`，返回 `{success, data, message, code?}`；DAO 出错返回 `"failed"`。上架 / 移动在同一个事务内锁机柜行、校验重叠、写设备行。

### 7.3 前端（chen_vue）

```
src/view/pages/idc/
  room_list.vue                 # P1 机房列表（含模块管理抽屉）
  room_layout.vue               # P2 模块布局
  cabinet_rack.vue              # P3 机柜 U 位
  device_model.vue              # P4 设备型号管理
  device_list.vue               # P5 设备台账（含待录入设备页签）
  components/DeviceRequestPanel.vue  # 待录入设备列表与批量录入
  cabling.vue                   # P7 布线管理
  components/
    RoomGrid.vue                # 模块网格画布 + 机柜块 + 拖拽摆放
    ModuleDrawer.vue            # 机房模块列表 / 新增编辑
    ModuleOverview.vue          # P6 按排查看（模块切换 + 排区块 + 机柜卡片）
    RackView.vue                # U 位视图 + 设备块 + 拖拽调整
    CabinetDrawer.vue           # 机柜详情 / 编辑
    DevicePlaceDialog.vue       # 上架 / 移动弹窗（型号、起始 U、预览）
    DeviceDrawer.vue            # 设备详情
src/api/mapis/idc_interface.js
```

- 设备类型颜色 / 中文标签映射放在页面常量里（如 `IDC_DEVICE_TYPE = {switch: {...}, router: {...}, server: {...}, ...}`），未命中时用灰色 + 原值兜底；与设备台账、U 位视图、按排查看共用。
- 路由参数：P2 用 `?module_id=`，P6 用 `?module_id=`（缺省取该机房第一个模块），P3 用 `?cabinet_id=&device_id=`（`device_id` 可选，用于从设备台账定位高亮），P7 用 `?device_id=`（可选，自动打开新增线缆并预填 A 端设备）。
- 保存布局用 `layout_version` 乐观锁；上架/移动以服务端返回为准，前端不做最终判断。

---

## 八、与意图规划的衔接（预留）

本期不改意图规划。后续意图规划参数中如涉及机房 / 机柜 / U 位，可直接复用本模块接口作为候选值来源：

- 机房下拉：`/idc/room/list`；
- 模块下拉：`/idc/module/list`（传 `room_id`）；
- 机柜下拉：`/idc/cabinet/list`（传 `module_id`）；
- 起始 U 位候选：`/idc/cabinet/free_u`（传 `cabinet_id`、`u_size`），返回合法起始 U 列表；
- 上架动作可由意图执行结果调用 `/idc/device/place`（需确认意图侧是否需要自动上架，见待确认第 4 条）。

---

## 九、设计约定（默认方案）与待确认

以下为当前默认方案，实施前请确认：

1. **模块布局形态**：采用网格摆放（一柜一格），不做上传平面底图 + 自由拖拽坐标。若需要底图（类似 Wi-Fi 地图），要增加底图字段与比例坐标，工作量和交互都会变大。
2. **布局是否自动保存**：当前设计为拖拽后手动点「保存布局」，用 `layout_version` 乐观锁；若希望每次拖拽即保存，可去掉保存按钮改为即时提交。
3. **机柜编号校验**：只校验模块内唯一，不强制 `MDU1A.N3.net.DC07` 格式。是否需要按规范校验格式或自动生成？
4. **设备数据来源**：一期设备台账在本模块手工维护，字段（设备名 / SN / 带外管理 IP / 带内管理 IP / 资产编号）可后续与 CMDB 对接导入或按 SN 回填。是否需要一期就支持「从 CMDB 搜索设备填入」？意图规划产生的设备是否需要在试运行后自动上架？
5. **设备状态**：只区分「未上架 / 在架」，不做「故障 / 维修 / 报废」状态。是否需要？
6. **删除策略**：有设备的机房 / 模块 / 机柜 / 型号禁止删除，需先清空或停用；是否需要改为二次确认后级联删除？
7. **上下架历史**：不建历史表，只存当前状态。是否需要记录每次上架 / 移动 / 下架的操作人与时间？
8. **机柜朝向 / 背面 U 位**：只记录一个正面朝向，设备不区分前后安装面；如有背装设备需求再增加 `mount_side` 字段。
