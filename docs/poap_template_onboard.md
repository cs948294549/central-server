# POAP 配置模板与配置向导：当前实现说明

本文记录 2026-11-27 时点已实现的功能，依据前后端代码整理。`docs/device_onboarding/` 是早期设计稿，与本文有出入时以本文为准。

## 1. 功能概述

| 功能 | 页面 | 作用 |
|---|---|---|
| 模板管理 | `poap_template.vue` | 按厂商维护 Jinja 配置文本，从文本自动提取参数清单，调整参数的显示名称、控件和作用域，查看历史版本 |
| 配置向导 | `poap_onboard.vue` | 选择模板和厂商，按参数清单动态生成表单，填写后交给后端渲染出每台设备的配置 |

核心约定：

- 模板是一段 Jinja 文本，**文本里出现的名字就是需要人工填写的参数**，不做任何推导。
- 模板按厂商拆分，每个厂商一份配置文本、一份参数清单、一个独立版本号。
- 参数提取和渲染都在后端完成，前端只负责展示和组装上下文，预览和导出用同一个渲染器。

涉及文件：

| 层 | 路径 |
|---|---|
| 前端页面 | `chen_vue/src/view/pages/poap/poap_template.vue`、`poap_onboard.vue` |
| 前端公共字典 | `chen_vue/src/view/pages/poap/utils/params.js`（控件类型、作用域、列过滤） |
| 前端接口 | `chen_vue/src/api/mapis/poap_interface.js`、`arch_template_interface.js` |
| 后端 API | `central-server/api/api_poap.py`（提取/校验/渲染）、`api/api_arch_template.py`（模板 CRUD） |
| 后端逻辑 | `function_poap/jinja_template.py`（AST 校验、参数提取、渲染）、`jinja_filters.py`、`func_arch_template.py` |
| 数据库 | `tables/ArchTemplateDB.py`、建表脚本 `scripts/arch_template.sql` |

## 2. 整体流程

```mermaid
graph LR
A[模板管理: 编写 Jinja 配置] --> B[后端 AST 提取参数]
B --> C[调整显示名/控件/作用域]
C --> D[保存: 配置+参数清单入库, 版本+1, 写快照]
D --> E[配置向导: 选模板和厂商]
E --> F[按参数清单生成表单并填写]
F --> G[展开为每台设备的意图 JSON]
G --> H[后端渲染: 校验语法, 查缺参数, 渲染]
H --> I[预览 / 复制 / 导出]
```

## 3. 数据模型

建表脚本：`scripts/arch_template.sql`。三张表均为 InnoDB、utf8mb4，时间字段存 Unix 时间戳字符串。

**arch_template（模板主表）**

| 字段 | 说明 |
|---|---|
| `tid` | 业务主键，前端生成，形如 `tpl_<毫秒时间戳>_<随机6位>` |
| `name` / `arch_type` / `description` / `tags(JSON)` | 名称、架构类型（如 `400g-bgp`）、说明、标签 |
| `is_active` | 1 启用，0 停用（删除即置 0，是软删除） |
| `min_expand_unit` | 最小扩张单元：配置向导里每添加一个"单元"生成的设备台数 |
| `created_by` / `updated_by` / `created_at` / `updated_at` | 审计字段，操作人取 `g.user.username` |

**arch_template_config（按厂商一行）**：唯一键 `(tid, vendor)`。`version` 为该厂商的版本号，`config_a` 是 Jinja 文本（MEDIUMTEXT），`params` 是参数清单（JSON 数组）。

**arch_template_snapshot（版本快照）**：唯一键 `(tid, vendor, version)`，保存 `config_a`、`params`、`change_summary`、`updated_by`。

`config_a` 的 `a` 是早期 A/Z 端设计的遗留命名。`migrate_drop_z_side.sql` 已去掉 `config_z` 和 `has_z_side`，模板现在只有一份配置文本。

## 4. 模板语法

只允许三种写法，其余在校验阶段拒绝并报行号：

```
{{ 参数名 }}                      取值，可带过滤器
{% for x in 集合 %}…{% endfor %}  展开多行，可带 else
{% if 参数名 %}…{% endif %}       条件取舍，可带 elif / else
```

**禁止的语法**（`FORBIDDEN_HINT`）：`set`、`macro`、`call`、`filter` 块、`include`、`extends`、`import`、`from`、`block`、`with`、`do`、`break`、`continue`、函数调用。

**嵌套限制**：

- `for` 最多两层嵌套，不支持 `recursive`，循环变量只能是简单名字。
- 取值最多两层（`a.b`），`a.b.c` 报错。`loop` 是内置变量，不算参数。
- `x["字段"]` 与 `x.字段` 等价；`x[下标]` 算作对集合本身的引用。

**过滤器白名单**（`ALLOWED_FILTERS`，未登记的报错并列出可用项）：

| 类别 | 名称 |
|---|---|
| 自定义（地址换算） | `ip_only`（10.0.0.1/30→10.0.0.1）、`prefix_len`（→30）、`netmask`（→255.255.255.252）、`wildcard`（→反掩码）、`network`（→网络地址）、`dotted`（→`10.0.0.1 255.255.255.252`） |
| Jinja 内置 | `default` `join` `length` `count` `lower` `upper` `trim` `replace` `int` `string` `first` `last` |

自定义过滤器对无法解析的地址返回空串，不抛异常。

**测试白名单**（配合 `if` 使用）：`defined` `undefined` `none` `equalto` `eq` `ne` `in` `number` `string` `sameas` `even` `odd`。

**Jinja 环境**：`trim_blocks` 和 `lstrip_blocks` 关闭，`keep_trailing_newline` 开启，不转义（`autoescape=False`）。

## 5. 参数提取

后端用 Jinja 自己的 AST 提取（`extract_params`），不用正则。一次遍历同时做语法白名单校验和引用收集。

返回结构：

| 字段 | 含义 |
|---|---|
| `ok` / `errors[{lineno,message}]` | 语法是否合规及错误位置 |
| `variables` | 顶层标量参数 |
| `collections` | 被 `for` 遍历的集合，值为集合内被引用的字段，如 `{"links": ["a_ip","z_ip"]}` |
| `objects` | 没被遍历、但按 `a.b` 取过字段的单个对象，如 `{"to_core1_ip": ["local","remote"]}` |
| `paths` | 所有引用的完整路径 |
| `loop_vars` / `filters` / `tests` / `blocks` | 循环变量名、用到的过滤器与测试、`for`/`if` 块数 |

归类规则：被遍历的算集合；没遍历但出现 `a.b` 的算对象，同时 `a` 不再算标量；其余算标量。循环变量的字段会还原到集合路径上，嵌套集合取最长匹配（`for pp in link.port_pairs` 中的 `pp.a_port` 归到 `links.port_pairs.a_port`）。

### 前端把提取结果转成参数清单

`poap_template.vue` 的 `buildParamsFromExtract` 负责转换。重新扫描时按参数 key 保留已调整过的设置，新增的参数才按规则猜默认值，消失的参数被移除。

| 提取结果 | 默认控件 | 说明 |
|---|---|---|
| 有子字段的集合 | 明细表 `table` | 子字段生成默认列，列类型按名字猜 |
| 被遍历但没引用子字段 | 文本列表 `string-list` | |
| 对象（`a.b`） | 明细表且 `max_rows=1` | 表单里只有一行，不能增删 |
| 名字以 `_ports` 结尾 | 端口列表 `port-list` | |
| 名字以 `_permit` / `_list` 结尾 | 文本列表 | |
| `vlan_*`、`stp_*`、`server_count`、`hsrp_group`、`*_agg`、`*_domain`、`*_start`、`*_revision`、`*_priority*` | 数字 `int` | |
| `idc` | 单选 `select` | |
| 其他 | 文本 `string` | |

列类型猜测：名字以 `_ports` 结尾或等于 `ports` 为端口列表；`vlan_*`、`*_agg`、`*_domain`、`*_priority*`、`*_as` 为数字；其余为文本。

作用域默认值：`idc`、`room_tag`、`mgmt_vrf`、`mgmt_if`、`timezone`、`admin_password`、`dns_server`、`mgmt_gw`、`tacacs_host`、`tacacs_key`、`ntp_server`、`syslog_host1/2`、`snmp_community`、`snmp_acl_*`、`boot_image` 归**批次级**，其余一律**单元级**。**设备级没有默认猜测，需要在参数清单里手工改。**

结构变化时以结构为准：旧类型是标量（`string`/`int`/`select`/`port-list`/`string-list`）而新结构有子字段，改成明细表；旧类型是 `string` 而新结构是纯遍历，改成文本列表。`json-text` 视为作者有意为之，保留。

### 参数清单的字段

| 字段 | 说明 | 模板管理页可编辑 |
|---|---|---|
| `key` | 参数名，来自模板，不可改 | 否 |
| `label` | 显示名称，默认等于 key | 是 |
| `type` | 控件类型，见下表 | 是 |
| `scope` | 作用域，见下表 | 是 |
| `path` | 值写入意图的路径，默认等于 key | 否 |
| `required` / `default` / `help` | 必填标记、默认值、说明 | 是（默认值对 `table`、`port-list`、`string-list` 不可编辑） |
| `columns` / `max_rows` | 明细表的列定义、是否单行 | 是 |
| `sort_num` | 排序，按清单顺序以 10 递增 | 通过上下移动调整 |
| `options` / `placeholder` / `min` / `max` / `row_unit` / `width` | 单选项、占位符、数字范围、行的叫法、栅格宽度 | 否，重新扫描时会保留已有值 |

控件类型（`utils/params.js`）：`string` 文本、`int` 数字、`select` 单选、`string-list` 文本列表、`port-list` 端口列表、`table` 明细表、`json-text` JSON。明细表的列控件限于 `string`、`int`、`select`、`port-list`。

作用域：`batch` 批次级（整批次填一次）、`group` 单元级（一个单元内的设备共用）、`device` 设备级（每台设备各填）。

## 6. 后端接口

统一响应包：`{code, data, message}`，`code === 0` 表示成功，前端用 `unwrap` 解包。

### 6.1 模板能力：`/poap`（`api_poap.py`）

| 接口 | 入参 | 返回 |
|---|---|---|
| `POST /poap/template/params` | `{source}` 或 `{configs:{厂商:文本}}` | 单文本返回提取结果，多厂商返回 `{厂商: 提取结果}` |
| `POST /poap/template/validate` | `{source}` | `{ok, errors}`，语法不合规时仍返回成功码，看 `data.ok` |
| `POST /poap/template/render` | `{source, context, strict}`，`strict` 默认 true | `{ok, text, missing, errors}`，失败时同样走成功码，看 `data.ok` |
| `GET /poap/template/syntax` | 无 | 可用语法、过滤器、测试清单 |

`validate` 和 `syntax` 的前端封装已存在，当前两个页面都没有调用。

### 6.2 模板管理：`/arch_template`（`api_arch_template.py`）

| 接口 | 说明 |
|---|---|
| `GET /list` | 参数 `keyword`、`arch_type`、`is_active`、`vendor`、`page`（默认 1）、`page_size`（默认 20）。返回 `{list,total}`，每项带 `vendors` 数组，不含配置全文 |
| `GET /detail?tid=` | 主表字段加 `configs:{厂商:{vendor,version,config_a,params,...}}` |
| `POST /create` | 必填 `tid`、`name`；`configs` 里每个厂商写入时版本为 1 |
| `POST /update` | 主表字段只更新传入的；`configs` 里每个厂商存在则更新，不存在则新增 |
| `POST /delete` | 软删除，`is_active` 置 0 |
| `POST /duplicate` | `{tid,new_tid}`，名称加 `_copy`，配置版本重置为 1 |
| `GET /snapshot/list?tid=&vendor=` | 版本倒序 |
| `GET /snapshot/detail?tid=&vendor=&version=` | 指定版本的配置与参数清单 |

更新时 `increment_version` 默认 true：版本号加 1，并以**新内容**写一条快照（`change_summary` 可选）。传 false 则只覆盖不升版本。

## 7. 渲染与校验

`render_template(source, context, strict)` 的步骤：

1. 语法校验，不通过直接返回 `errors`。
2. `find_missing` 比对模板引用与上下文，得到 `missing`。上下文摊平成点号路径，**空字符串、`None`、空列表、空字典算未填**，`0` 和 `False` 算已填。
3. `strict=true` 且有 `missing`：返回失败，错误信息为"参数缺失：…"。
4. `strict=false`：缺失参数渲染成 `<<未填:名字>>`，空集合当作空迭代，用于预览。
5. 渲染并返回 `text`。

向导里预览用 `strict=false`，导出全部配置用 `strict=true`。

`find_missing` 把 `{% if x %}` 里引用的 `x` 也计入引用。**只用于 `if` 判断的可选参数，留空时在严格模式下同样报缺失**，导出会失败。

## 8. 模板管理页（poap_template.vue）

路由 `/pages/poap/poap_template`。

**列表**：名称（停用的带"停用"标签）、架构类型、厂商标签、最小扩张单元、更新时间。分页在前端做（一次拉 9999 条）。每行操作：编辑、用于规划（跳到向导并带 `tid`）、复制、删除。

**编辑抽屉**（宽 70%）分两个标签页：

- **基本信息**：名称（必填）、架构类型、说明、标签（可自建）、最小扩张单元（1 到 64）。
- **配置模板**：顶部"新增厂商"，每个厂商一个卡片标签，内含：
  - 版本号标签、"历史版本"按钮（新建模板时禁用）、"删除该厂商"按钮。
  - **配置**：整段 Jinja 文本框。
  - **参数清单**：重新扫描、逐项调整（显示名称、控件、作用域、默认值、必填、说明、上下移动）。控件为明细表的行可展开编辑列定义（字段 key、显示名称、控件、单选项）和"只有一行"开关。

厂商代号由用户手输，提示与 `lib_ssh` 一致，如 `cisco_nx`、`h3c`、`huawei`。页面不校验代号是否在支持范围内。

**保存流程**：

1. 校验名称非空、至少一个厂商。
2. 对每个厂商重新调用提取接口，参数清单与最新配置文本同步。
3. 任一厂商有语法错误则阻断保存，弹出带行号的错误通知。
4. 新建走 `create`；编辑走 `update`，所有厂商都带 `increment_version: true`。

**保存时版本号的行为**：编辑保存时页面把抽屉里的**所有厂商**都以 `increment_version: true` 提交，因此没改动的厂商版本号也会 +1，并产生快照。提示文案写的是"已改动厂商版本 +1"，与实际行为不一致。

**历史版本**：弹窗列出版本、修改人、时间、变更摘要；点击一行查看该版本的配置文本和参数项数。参数清单本身不展示，只显示数量。页面没有"回滚到此版本"的操作，也没有填写变更摘要的入口，所以摘要列目前总是空。

## 9. 配置向导页（poap_onboard.vue）

路由 `/pages/poap/poap_onboard`，支持 `?tid=` 直达。页面切回时（`activated`）刷新模板列表。共四步。

### 步骤 0：选择模板

卡片网格展示模板（名称、说明、架构类型、厂商、标签、最小扩张单元角标）。点击选中后在卡片内选择厂商；模板只有一个厂商时自动选中。选定后下方显示该厂商的参数清单（参数、类型、作用域、意图路径、说明）。"填写规划参数"在选定厂商前不可点。

列表不过滤停用模板，`is_active=0` 的模板仍会出现在卡片里。

### 步骤 1：输入规划

按参数清单的作用域分三块：

| 区域 | 内容 |
|---|---|
| 批次级参数 | 页面顶部一块，全批次共用 |
| 单元（折叠面板） | "添加单元"按钮增加单元，至少保留一个。每个单元内先放单元级参数 |
| 单元内的设备卡片 | 始终出现，不依赖模板是否声明设备级参数。台数固定为最小扩张单元，每台有固定的"主机名"和"序列号"，再加设备级参数。单元本身可填"单元名称" |

各控件的表单行为：

| 类型 | 表单 |
|---|---|
| `string` / `int` / `select` | 输入框 / 数字框（受 `min`、`max` 约束）/ 下拉 |
| `port-list` / `string-list` | 逐项输入，可增删，另有"批量"数量加"生成"按钮，生成会**清空**原有内容 |
| `table` | 明细表，按列定义渲染单元格；`max_rows=1` 时只有一行，无增删；否则可增删行，带批量生成 |
| `json-text` | 文本框，输入合法 JSON 时解析成对象，非法时暂存原文 |

明细表里 `port-list` 列用逗号分隔输入，保存为数组。`columns[].needs` 可让列只在清单里存在某参数时才显示。新增行时如果列里有 `member` 字段，会按行数在设备台数间轮转。

初始值：文本类取 `default`（没有则空串）；列表类固定两个空项；`max_rows=1` 的明细表预置一行；其余明细表和 `json-text` 为空数组。

### 步骤 2：意图

点"推导意图"把输入展开成每台设备一条意图（对应代码里的 `buildIntents`）：

- 批次级参数取一次，放入 `batch`。
- 每台设备：先按设备级参数从设备对象取值，再按单元级参数从单元对象取值，同一单元内共享。
- 固定字段：`_hostname`、`_sn`、`_unit_name`、`_member_id`、`vendor`、`mode`（固定 `create`）、`config_tpl`（该厂商的配置文本）。前四项由平台生成，作为意图标识，模板不依赖它们。
- `max_rows=1` 的明细表在这里由单元素数组还原成对象，所以模板里可以写 `x.local`。
- 单元没有设备时报错"设备表为空"。

页面左侧显示推导日志，右侧是设备意图表和所选设备的意图 JSON（可复制）。"导入全部意图 JSON"弹窗预填当前结果，改完可整体导回：每项必须是对象、有 `_hostname`、`vendor` 必须在当前模板内；缺省的 `mode` 取 `create`，`_unit_name` 取"未分组"，`_member_id` 按序号补齐，`_sn` 取 `sn`。旧字段名 `member_id`、`unit_name`、`sn` 会被转换成带下划线的形式。导入后会替换推导结果，回到上一步重新推导会覆盖。

### 步骤 3：渲染与导出

- 左侧"下发批次"按意图的 `_unit_name` 分组（缺省为"未分组"），点击设备切换预览。
- 右侧是渲染结果，上方显示片段标签与行数。预览为非严格渲染，有 `missing` 时弹出警告并列出参数名。
- 渲染前的上下文由 `buildContext` 构造：`batch` 字段、意图字段平铺在一起，去掉 `batch` 和 `_template`。**因此模板里直接引用参数名即可，不需要加 `batch.` 前缀。**
- 渲染结果由 `wrapLines` 包上头尾：注释头（主机名、厂商/型号、模式），Cisco 系用 `configure terminal` 开头、`copy running-config startup-config` 结尾，其他厂商用 `system-view` 开头、`return` 加 `save force` 结尾，注释符分别为 `!` 和 `#`。**这些包装发生在前端，不在模板里；模板不要再写进入配置模式和保存的命令。**
- 渲染失败时，结果区显示"渲染失败"及带行号的原因；模板没有该厂商文本时显示"模板未提供 X 的配置"。
- "导出全部配置"对每台设备做**严格**渲染，任一台失败就不导出；全部成功则合并成一个文本文件，按批次分段，文件名 `poap_<idc>_<单元数>组.txt`。

## 10. 现状与已知问题

下面是阅读代码得到的现状，没有实际运行验证。

**未完成**

- "推送变更工单"是占位：弹确认框后只提示"Demo 模拟 … 已生成工单 OP-20261125-001（mock）"，没有调用 `function_op` 的变更工单接口，也不下发设备。
- 步骤 3 页面文案"上游增量必须先于接入层下发"没有对应逻辑，批次之间没有先后顺序控制。
- 意图的 `mode` 固定为 `create`，增量修改（`modify`）只能通过导入 JSON 设置，渲染逻辑本身不区分两种模式，仅在注释头里显示。
- 设备折叠卡片始终渲染，主机名和序列号不再依赖模板是否声明设备级参数；单元名称可编辑，推导时写入 `_unit_name`，批次按它分组。
- 向导没有填写完整性校验，必填标记只是表单上的星号；缺失由后端渲染时发现。
- 文件名里的 `idc` 取自 `inputData.idc`，模板没有 `idc` 参数时落到 `DC09` 这个写死的默认值。

**与文案或设计不一致**

- 编辑保存会让所有厂商版本 +1（见第 8 节）。
- `GET /arch_template/list` 返回的 `is_active` 不过滤，向导会显示停用模板。
- 步骤 0 的说明和步骤 3 的"片段"标签沿用了早期"配置片段"的说法，当前模板是单段整体配置，片段标签永远只有一个"整段配置"。`poap_onboard.vue` 里还留着未被调用的方法（`isL3`、`nextMduNum`）和未使用的样式（`frag-*`、`tpl-frag`、`ic-*` 等）。
- 步骤 3 的批次按 `_unit_name` 分组，单元名称由用户在单元卡片里填写，缺省"单元 N"。
- `DERIVED_SETS` 里 `server_ports` 会被展开成 `server_count`、`server_port_prefix`、`server_port_start` 三个参数，意味着模板里遍历 `server_ports` 时，表单要求填的是这三个参数。后端渲染上下文里并没有生成 `server_ports` 列表的逻辑，需要确认这条路径是否仍在使用。

**可考虑的改进**

- 保存时只对内容有变化的厂商升版本。
- 参数清单里把模板里已有的参数变成设备级需要手工改，可以按名字（如 `hostname`、`mgmt_ip`、`member_id`）给默认作用域。
- 在模板编辑器里接入已有的 `/poap/template/syntax` 和 `/poap/template/validate`，做过滤器提示和边写边校。
- 可选参数（只在 `if` 里用）在严格渲染时不应算缺失，需要给参数清单增加"可选"语义，并让 `find_missing` 参考它。

