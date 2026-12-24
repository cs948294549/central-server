# POAP 配置模板、配置向导与意图规划：当前实现说明

本文依据当前代码整理，覆盖三块功能：模板管理（`poap_template.vue`）、配置向导（`poap_onboard.vue`）、意图规划（`poap_intent.vue`），以及对应的后端接口与逻辑。`docs/device_onboarding/` 是早期设计稿，与本文有出入时以本文为准。

## 1. 功能概述

| 功能 | 页面 | 作用 |
|---|---|---|
| 模板管理 | `poap_template.vue` | 按厂商维护 Jinja 配置文本，从文本自动提取参数清单，调整参数的显示名称、控件、作用域，查看历史版本 |
| 配置向导 | `poap_onboard.vue` | 选择模板和厂商，按参数清单动态生成表单，填写后展开为设备意图，交给后端渲染出每台设备的配置 |
| 意图规划 | `poap_intent.vue` | 在模板之上再封装一层：填一张平铺入参表，由一段意图级转换脚本一次推导出多台设备的模板参数 |

核心约定：

- 模板是一段 Jinja 文本，**文本里出现的名字就是需要人工填写的参数**，模板本身不做推导。
- 模板按厂商拆分，每个厂商一份配置文本、一份参数清单、一个独立版本号。
- 参数提取和渲染都在后端完成（`function_poap/jinja_template.py`），前端只负责展示和组装上下文，向导预览、导出、意图试运行共用同一个渲染器。
- 意图不按设备逐台填参数，而是「一张平铺入参表 + 一段转换脚本 + 一组模板绑定」：设备数量、IP 分配、每台用哪个模板全部由脚本推导。
- 意图转换脚本在服务端独立子进程中执行，带超时与内存上限。

## 2. 涉及文件

| 层 | 路径 |
|---|---|
| 前端页面 | `chen_vue/src/view/pages/poap/poap_template.vue`、`poap_onboard.vue`、`poap_intent.vue` |
| 前端公共字典 | `chen_vue/src/view/pages/poap/utils/params.js`（`PARAM_TYPES`、`COLUMN_TYPES`、`PARAM_SCOPES`、`visibleColumns`） |
| 前端接口 | `chen_vue/src/api/mapis/poap_interface.js`、`poap_intent_interface.js`、`arch_template_interface.js` |
| 后端接口 | `central-server/api/api_poap.py`（模板提取/渲染 + 意图全部接口，`/poap` 蓝图）、`api/api_arch_template.py`（模板 CRUD，`/arch_template` 蓝图） |
| 后端逻辑 | `function_poap/jinja_template.py`（AST 校验、参数提取、渲染）、`jinja_filters.py`（过滤器/测试白名单）、`func_arch_template.py`（模板管理）、`func_intent.py`（意图校验与运行）、`intent_runner.py`（脚本子进程执行器） |
| 数据库 | `tables/ArchTemplateDB.py`、`tables/IntentDB.py`，建表脚本 `scripts/db_create.sql` |

## 3. 整体流程

```
模板管理：编写 Jinja 配置 → 后端 AST 提取参数 → 调整显示名/控件/作用域
         → 保存（配置 + 参数清单入库，厂商版本 +1，写快照）

配置向导：选模板 + 选厂商 → 按参数清单（batch/group/device）填表
         → 前端 buildIntents 展开为每台设备一条意图
         → 后端 render_template 严格渲染 → 预览 / 复制 / 导出

意图规划：维护平铺入参表 + 模板绑定 + 转换脚本
         → 试运行：后端执行 params(inputs)，返回 {ip|tid|vendor: 模板参数}
         → 逐索引校验绑定、模板配置存在，做参数对齐
         → 前端按需取模板配置文本做非严格渲染预览
```

## 4. 数据模型

建表脚本：`scripts/db_create.sql`（业务架构模板表、意图规划表两节）。表均为 InnoDB、utf8mb4，时间字段存 Unix 时间戳字符串。删除均为软删除（`is_active = 0`）。

### 4.1 配置模板

**arch_template（模板主表）**

| 字段 | 说明 |
|---|---|
| `tid` | 业务主键，前端生成，形如 `tpl_<毫秒时间戳>_<随机6位>` |
| `name` / `arch_type` / `description` / `tags(JSON)` | 名称、架构类型（如 `400g-bgp`）、说明、标签 |
| `is_active` | 1 启用，0 停用 |
| `min_expand_unit` | 最小扩张单元：配置向导里每个"单元"固定生成的设备台数 |
| `created_by` / `updated_by` / `created_at` / `updated_at` | 审计字段，操作人取 `g.user.username` |

**arch_template_config（按厂商一行）**：唯一键 `(tid, vendor)`。`version` 为该厂商的版本号，`config_a` 是 Jinja 配置文本（MEDIUMTEXT），`params` 是参数清单（JSON 数组）。

**arch_template_snapshot（版本快照）**：唯一键 `(tid, vendor, version)`，保存 `config_a`、`params`、`change_summary`、`updated_by`、`updated_at`。

`config_a` 的 `a` 是早期 A/Z 端设计的遗留命名，Z 端字段已去掉。

### 4.2 意图规划

**intent（意图主表）**

| 字段 | 说明 |
|---|---|
| `iid` | 业务主键，形如 `intent_<毫秒时间戳>_<随机5位>` |
| `name` / `arch_type` / `description` / `tags` | 基本信息 |
| `code` | 意图级转换脚本（Python），入口 `def params(inputs) -> dict` |
| `code_version` | 脚本版本号，脚本内容变化时自增 |
| `input_schema` | 平铺入参清单（JSON 数组），与模板参数名无关 |
| `test_inputs` | 样例入参，字段预留，当前页面未使用 |
| `is_active` / 审计字段 | 同模板表 |

**intent_binding（模板绑定）**：唯一键 `(iid, tid, vendor)`，一行 = 一个意图 × 一个模板 × 一个厂商。`mode` 取 `create`（新建整份配置）或 `modify`（现网增量），只影响顺序默认值与展示标签，**不裁剪渲染结果**；`sort_order` 数字小的先下发（接口/前端字段名是 `order`，落库列名是 `sort_order`），增量默认 10、新建默认 20。绑定按 `(tid, vendor)` 对账：新增插入、变化更新、提交里不再出现的删除。

**intent_snapshot（脚本快照）**：唯一键 `(iid, version)`，保存 `code`、`change_summary`、`updated_by`、`updated_at`。只在脚本内容变化时写入（新建意图写 v1，摘要为"新建意图"）；只改名称、入参、绑定不产生新版本。

## 5. 模板语法

只允许三种写法，其余在校验阶段拒绝并报行号：

```
{{ 参数名 }}                      取值，可带过滤器
{% for x in 集合 %}…{% endfor %}  展开多行，可带 else
{% if 参数名 %}…{% endif %}       条件取舍，可带 elif / else
```

**禁止的语法**（`FORBIDDEN_HINT`，命中后给出友好提示）：`{% set %}`、`{% macro %}`、`{% call %}`、`{% filter %}`、`{% include %}`、`{% extends %}`、`{% import %}`、`{% from %}`、`{% block %}`、`{% with %}`、`{% do %}`、`break`、`continue`、函数调用。白名单之外的其他 AST 节点报"不支持的语法：<节点名>"。

**嵌套限制**：

- `for` 最多两层嵌套，不支持 `recursive`，循环变量只能是简单名字。
- 取值路径最多两层（`a.b`），`a.b.c` 报错；`loop` 是内置循环变量，不算参数。
- `x["字段"]` 与 `x.字段` 等价；`x[下标]` 算作对集合本身的引用。

**过滤器白名单**（`jinja_filters.py`，未登记的报错并列出可用项）：

| 类别 | 名称 |
|---|---|
| 自定义（地址换算） | `ip_only`（10.0.0.1/30→10.0.0.1）、`prefix_len`（→30）、`netmask`（→255.255.255.252）、`wildcard`（→反掩码）、`network`（→网络地址）、`dotted`（→`10.0.0.1 255.255.255.252`） |
| Jinja 内置 | `default` `join` `length` `count` `lower` `upper` `trim` `replace` `int` `string` `first` `last` |

自定义过滤器对无法解析的地址返回空串（`dotted` 原样返回），不抛异常。

**测试白名单**（配合 `if` 使用）：`defined` `undefined` `none` `equalto` `eq` `ne` `in` `number` `string` `sameas` `even` `odd`。

**Jinja 环境**：`trim_blocks` / `lstrip_blocks` 关闭，`keep_trailing_newline` 开启，`autoescape=False`。非严格模式下缺失参数渲染成 `<<未填:名字>>`，空集合当作空迭代。

## 6. 参数提取与参数清单

### 6.1 后端提取（`extract_params`）

用 Jinja 自己的 AST 提取，不用正则。一次遍历同时做语法白名单校验和引用收集。

| 字段 | 含义 |
|---|---|
| `ok` / `errors[{lineno,message}]` | 语法是否合规及错误位置 |
| `variables` | 顶层标量参数（出现过 `a.b` 的根名不再算标量） |
| `collections` | 被 `for` 遍历的集合，值为集合内被引用到的字段，如 `{"links": ["a_ip","z_ip"]}` |
| `objects` | 没被遍历、但按 `a.b` 取过字段的单个对象，如 `{"to_core1_ip": ["net_local","ip_remote"]}` |
| `paths` / `loop_vars` / `filters` / `tests` / `blocks` | 所有完整路径、循环变量、用到的过滤器与测试、`for`/`if` 块数 |

归类规则：被遍历的算集合；没遍历但出现 `a.b` 的算对象；其余算标量。循环变量的字段会还原到集合路径上，嵌套集合取最长匹配（`for pp in link.port_pairs` 中的 `pp.a_port` 归到 `links.port_pairs.a_port`）。

### 6.2 前端转成参数清单（`poap_template.vue` 的 `buildParamsFromExtract`）

重新扫描时按参数 key 保留已调整过的设置，新增参数排到已有参数之后，消失的参数被移除。每个厂商的提取结果合并成一份清单。

| 提取结果 | 默认控件 |
|---|---|
| 有子字段的集合 | 明细表 `table`，子字段生成默认列（列类型见下） |
| 被遍历但没引用子字段 | 文本列表 `string-list` |
| 对象（`a.b`） | 明细表且 `max_rows=1`，表单里只有一行 |
| 名字以 `_ports` 结尾 | 端口列表 `port-list` |
| 名字以 `_permit` / `_list` 结尾 | 文本列表 `string-list` |
| `vlan_*`、`stp_*`、`server_count`、`hsrp_group`、`*_agg`、`*_domain`、`*_start`、`*_revision`、`*_priority*` | 数字 `int` |
| `idc` | 单选 `select` |
| 其他 | 文本 `string` |

列类型猜测（`guessColumnType`）：`_ports` 结尾或等于 `ports` 为 `port-list`；`vlan_*`、`*_agg`、`*_domain`、`*_priority*`、`*_as` 为 `int`；其余为 `string`。

**派生集合**（`DERIVED_SETS`）：模板里 `for` 遍历 `server_ports` 时，表单上填的不是 `server_ports` 本身，而是 `server_count`、`server_port_prefix`、`server_port_start` 三个参数，扫描结果里把 `server_ports` 替换成这三个 key。

作用域默认值（`guessScope`）：`idc`、`room_tag`、`mgmt_vrf`、`mgmt_if`、`timezone`、`admin_password`、`dns_server`、`mgmt_gw`、`tacacs_host`、`tacacs_key`、`ntp_server`、`syslog_host1`、`syslog_host2`、`snmp_community`、`snmp_acl_v4`、`snmp_acl_v6`、`snmp_acl_permit`、`boot_image` 归**批次级**（`batch`），其余一律**单元级**（`group`）。**设备级没有默认猜测，需要在参数清单里手工改。**

结构变化时以结构为准：旧类型是标量而新结构有子字段，改成明细表；旧类型是 `string` 而新结构是纯遍历，改成文本列表。`json-text` 视为作者有意为之，保留。

### 6.3 参数清单的字段

| 字段 | 说明 | 模板管理页可编辑 |
|---|---|---|
| `key` | 参数名，来自模板，不可改 | 否 |
| `label` | 显示名称，默认等于 key | 是 |
| `type` | 控件类型 | 是 |
| `scope` | 作用域：`batch` 批次级 / `group` 单元级 / `device` 设备级 | 是 |
| `path` | 值写入意图的路径，默认等于 key | 否 |
| `required` / `default` / `help` | 必填、默认值、说明 | 是（默认值对 `table`、`port-list`、`string-list` 不可编辑） |
| `columns` / `max_rows` | 明细表的列定义、是否单行 | 是（`table` 行展开后编辑列 key / 显示名称 / 控件 / 单选项，可增删列，可勾选"只有一行"） |
| `sort_num` | 排序，按清单顺序以 10 递增 | 通过上下移动调整 |
| `options` / `placeholder` / `min` / `max` / `row_unit` / `width` | 单选项、占位符、数字范围、行的叫法、栅格宽度 | 否，重新扫描时保留已有值 |

控件类型（`utils/params.js`）：`string` 文本、`int` 数字、`select` 单选、`string-list` 文本列表、`port-list` 端口列表、`table` 明细表、`json-text` JSON。明细表的列控件限于 `string`、`int`、`select`、`port-list`，列不能再嵌套表。`columns[].needs` 可让列只在参数清单里存在某参数时才显示（`visibleColumns`）。

> 作用域只用于模板管理和配置向导。意图规划的入参是一张平铺表，不使用作用域。

## 7. 渲染与严格校验

`render_template(source, context, strict)` 的步骤：

1. 语法校验（`validate_template`），不通过直接返回 `errors`。
2. `find_missing` 比对模板引用与上下文，得到 `missing`。上下文摊平成点号路径，**空字符串、`None`、空列表、空字典算未填**，`0` 和 `False` 算已填。
3. `strict=true` 且有 `missing`：返回失败，错误信息为"参数缺失：…"。
4. `strict=false`：缺失参数渲染成 `<<未填:名字>>`，空集合当作空迭代，用于预览。
5. 渲染并返回 `text`。

`find_missing` 把 `{% if x %}` 里引用的 `x` 也计入引用。**只用于 `if` 判断的可选参数，留空时在严格模式下同样报缺失**，导出会失败。

使用场景：

- 配置向导的渲染预览与导出全部使用 `strict=true`（渲染失败时在结果区以注释形式显示失败原因与缺失参数）。
- 意图规划试运行的「渲染预览」使用 `strict=false`，缺失参数在结果上方提示。

## 8. 后端接口

统一响应包：`{code, data, message}`，`code === 0` 表示成功，前端用 `unwrap` 解包。

### 8.1 模板能力与意图规划：`/poap`（`api_poap.py`）

| 接口 | 入参 | 返回 |
|---|---|---|
| `POST /poap/template/params` | `{source}` 或 `{configs:{厂商: 模板文本}}` | 单文本返回提取结果；多厂商返回 `{厂商: 提取结果}` |
| `POST /poap/template/render` | `{source, context, strict}`，`strict` 默认 true | `{ok, text, missing, errors}`；渲染失败也走成功码，看 `data.ok` |
| `GET /poap/intent/list` | `keyword`、`arch_type`、`is_active`、`tid`、`page`、`page_size` | `{list,total}`，不含脚本全文；每项带 `bindings` 与 `input_count` |
| `GET /poap/intent/detail?iid=` | — | 意图全部字段 + `bindings` |
| `POST /poap/intent/save` | `{iid, name, ..., code, input_schema, bindings, change_summary}` | 按 iid upsert；脚本内容变化时 `code_version+1` 并写快照 |
| `POST /poap/intent/delete` | `{iid}` | 软删除，绑定与快照保留 |
| `POST /poap/intent/run` | `{iid, inputs}` 或 `{def, inputs}`（未保存的定义） | `{devices, logs, align, elapsed_ms}` |
| `GET /poap/intent/snapshot/list?iid=` | — | 版本倒序，不含脚本全文 |
| `GET /poap/intent/snapshot/detail?iid=&version=` | — | 该版本脚本全文与摘要 |
| `POST /poap/intent/test` | `{code, inputs, bindings?}` | 执行脚本，返回 `{ok, params, entries, elapsed_ms}`；失败时带 `kind` / `lineno` / `message` |

`/poap/intent/run` 与 `/poap/intent/test` 的执行细节见 §11.6。

### 8.2 模板管理：`/arch_template`（`api_arch_template.py`）

| 接口 | 说明 |
|---|---|
| `GET /arch_template/list` | 参数 `keyword`、`arch_type`、`is_active`、`vendor`、`page`（默认 1）、`page_size`（默认 20）。返回 `{list,total}`，每项带 `vendors` 数组，不含配置全文 |
| `GET /arch_template/detail?tid=` | 主表字段加 `configs:{厂商:{vendor,version,config_a,params,...}}` |
| `POST /arch_template/create` | 必填 `tid`、`name`；`configs` 里每个厂商写入时版本为 1 |
| `POST /arch_template/update` | 主表字段只更新传入的；`configs` 里每个厂商存在则更新，不存在则新增（版本 1） |
| `POST /arch_template/delete` | 软删除，`is_active` 置 0 |
| `POST /arch_template/duplicate` | `{tid, new_tid}`，名称加 `_copy`，配置版本重置为 1 |
| `GET /arch_template/snapshot/list?tid=&vendor=` | 版本倒序 |
| `GET /arch_template/snapshot/detail?tid=&vendor=&version=` | 指定版本的配置与参数清单 |

更新时 `increment_version` 默认 true：版本号加 1，并以**新内容**写一条快照（`change_summary` 可选）。传 false 则只覆盖不升版本。

## 9. 模板管理页（`poap_template.vue`）

路由 `/pages/poap/poap_template`。

**列表**：一次拉 `page_size: 9999`，分页在前端做（默认每页 20，可选 10/20/50/100）。列为名称（停用的带"停用"标签）、架构类型、厂商标签、最小扩张单元、更新时间；操作：编辑、使用、复制、删除。"使用"跳到配置向导并带 `tid`（`/pages/poap/poap_onboard?tid=...`）。

**编辑抽屉**（宽 70%）分两个标签页：

- **基本信息**：名称（必填）、架构类型、说明、标签（可自建）、最小扩张单元（1 到 64，提示"点一次添加增加 N 台设备"）。
- **配置模板**：顶部说明三种 Jinja 写法，并列出可用过滤器与测试（与 `jinja_filters.py` 同步：地址换算 6 个自定义过滤器、12 个内置过滤器、11 个测试）。"新增厂商"弹出输入框，要求厂商代号非空且不重复（与 `lib_ssh` 一致，如 `cisco_nx`、`h3c`、`huawei`，页面不校验代号是否在支持范围内）。每个厂商一个卡片标签，内含：
  - 版本号标签、"历史版本"按钮（新建模板时禁用）、"删除该厂商"按钮；
  - **配置**：整段 Jinja 文本框；
  - **参数清单**：重新扫描、逐项调整（显示名称、控件、作用域、默认值、必填、说明、上下移动）；`table` 行可展开编辑列定义和"只有一行"开关；底部提示可用参数 `{{ key }}`。

**重新扫描**（`rescanParams`）：把该厂商当前配置文本送 `/poap/template/params`，用现有参数清单作为 `existing` 合并；有语法错误弹出不自动关闭的错误通知（带行号），否则提示参数数量增减。

**保存流程**：

1. 校验名称非空、至少一个厂商。
2. 对每个厂商重新调用提取接口，参数清单与最新配置文本同步。
3. 任一厂商有语法错误则阻断保存，弹出带行号的错误通知。
4. 新建走 `create`；编辑走 `update`，且所有厂商都带 `increment_version: true`（没改动的厂商也会升版本并写快照）。页面不填 `change_summary`，快照摘要为空。

**历史版本**：弹窗列出版本、修改人、时间、变更摘要；点击一行查看该版本的配置文本和参数项数。没有"回滚到此版本"，要回退就把旧内容复制到编辑框再保存。

**复制 / 删除**：复制生成新的 `tid`（`tpl_` 前缀），名称加 `_copy`；删除为软删除。

## 10. 配置向导页（`poap_onboard.vue`）

路由 `/pages/poap/poap_onboard`，支持 `?tid=` 直达。`created` 拉模板列表（`page_size: 9999`，不过滤 `is_active`），`activated` 切回本页时刷新列表并在当前模板仍存在时重新加载详情。共四步（`activeStep` 0–3）。

### 步骤 0：选择模板

卡片网格展示模板（名称、说明、架构类型、厂商、标签、最小扩张单元角标）。点击选中后拉详情；模板只有一个厂商时自动选中。选中后在卡片内选择厂商；下方显示该厂商的参数清单（参数、类型、作用域、意图路径、说明）。"填写规划参数"在选定厂商前不可点。

列表不过滤停用模板，`is_active=0` 的模板仍会出现在卡片里。

### 步骤 1：输入规划

按参数清单的作用域分三块：

| 区域 | 内容 |
|---|---|
| 批次级参数 | 页面顶部一块，整批次共用；列表类参数占整行，其余按 `p.width \|\| 8` 栅格 |
| 单元（折叠面板） | "添加单元"按最小扩张单元生成新单元，至少保留一个；单元标题显示单元名、`business_type`（如有）、设备数；多于一个单元时可删除。单元本身有固定字段"单元名称"（写入 `_unit_name`，默认 `单元 N`），随后是单元级参数 |
| 单元内的设备卡片 | 始终出现，数量固定为 `min_expand_unit`（`makeUnit` 生成）；每台有固定的"主机名"（`_hostname`）和"序列号"（`_sn`），再加设备级参数 |

各控件的表单行为：

| 类型 | 表单 |
|---|---|
| `string` / `int` / `select` | 输入框 / 数字框（受 `min`、`max` 约束）/ 下拉 |
| `port-list` / `string-list` | 逐项输入，可增删，另有"批量"数量加"生成"按钮，生成会**清空**原有内容（列表补 N 个空串） |
| `table` | 明细表，按列定义渲染单元格；`max_rows=1` 时只有一行，无增删、无批量；否则可增删行，带批量生成（补 N 行空行）。`port-list` 列用逗号分隔输入，保存为数组；`select` 列用列定义里的 `options` |
| `json-text` | 文本框，输入合法 JSON 时解析成对象，空串存 `[]`，非法时暂存原文（推导前会校验失败） |

明细表的列先经 `visibleColumns(p, 当前厂商参数 key)` 过滤 `needs`。新增行时如果列里有 `member` 字段（且当前值为非 undefined），会按已有行数在设备台数间轮转。初始值（`makeUnit` / `selectVendor`）：文本类取 `default`（没有则空串）；列表类取 `['', '']`（批次级列表取 `default` 数组或 `['']`）；`max_rows=1` 的明细表预置一行空行；其余明细表和 `json-text` 为空数组。

### 步骤 2：意图

点"推导意图"把输入展开成每台设备一条意图（`buildIntents`）：

- 批次级参数取一次，放入 `batch`。
- 每台设备：先按设备级参数从设备对象取值，再按单元级参数从单元对象取值，同一单元内共享；按参数 `path` 写入（`setNested`），同一路径后写覆盖先写。
- 固定字段：`_hostname`、`_sn`、`_unit_name`、`_member_id`、`vendor`、`mode`（固定 `create`）、`config_tpl`（该厂商的配置文本）。前四项由平台生成，单元名为空时回退 `单元 N`。
- `max_rows=1` 的明细表在这里由单元素数组还原成对象，所以模板里可以写 `x.local`。
- 单元没有设备时报错"单元 N 设备表为空"。

页面左侧显示推导日志（时间线），右侧是设备意图表和所选设备的意图 JSON（可复制；JSON 展示时去掉 `config_tpl` / `main_hosts`，`server_ports` 超过 2 项时只显示前 2 项并加 `_note`）。

**导入全部意图 JSON**：弹窗预填当前导出结果（已去掉 `config_tpl` / `main_hosts`），改完可整体导回。校验：必须是非空数组、每项是对象、有 `_hostname`（兼容 `hostname`）、`vendor`（缺省取当前所选厂商）必须在当前模板配置里。规整：`mode` 只取 `modify` / 其余一律 `create`；`_sn` 缺省取 `sn`；`_member_id` 缺省取 `member_id` 或序号；`_unit_name` 缺省取 `unit_name` 或"未分组"；旧字段名 `hostname` / `sn` / `member_id` / `unit_name` 会被转换并删除；`config_tpl` 按 `vendor` 从当前模板补回。任一项有错则整体不导入并列出错误。导入后替换推导结果，回到上一步重新推导会覆盖。

### 步骤 3：渲染与导出

- 左侧"下发批次"按意图的 `_unit_name`（缺省"未分组"）分组，组名排序后展示，组内点击设备切换预览；批次说明文案固定为"全新完整配置，设备未承载业务，可整段下发"。
- 右侧是渲染结果，上方显示片段标签与行数。**渲染一律走严格模式**（`strict: true`），缺参数直接失败，结果区以注释形式显示"渲染失败"、带行号的错误与缺失参数列表。模板没有该厂商文本时显示注释"模板未提供 X 的配置"。
- 渲染前的上下文由 `buildContext` 构造：`batch` 字段、意图字段平铺在一起，去掉 `batch` 和 `_template`。**因此模板里直接引用参数名即可，不需要加 `batch.` 前缀。**
- 渲染结果由 `wrapLines` 包上头尾：注释头（主机名、厂商/型号、模式），Cisco 系（`cisco_nx` / `cisco_ios` / `cisco_xr`）用 `configure terminal` 开头、`copy running-config startup-config` 结尾、注释符 `!`；其他厂商用 `system-view` 开头、`return` + `save force` 结尾、注释符 `#`。**这些包装发生在前端，不在模板里；模板不要再写进入配置模式和保存的命令。**
- 片段标签目前永远只有一个"整段配置"（含包装后的总行数）。
- "导出全部配置"对每台设备做严格渲染，任一台失败就整体不导出并提示失败台数；全部成功则合并成一个文本文件，按批次分段，文件名 `poap_<idc>_<单元数>组.txt`（`idc` 取 `inputData.idc`，没有时落到写死的 `DC09`）。
- "推送变更工单"是占位：确认后弹出"Demo 模拟"成功通知（工单号 `OP-20261125-001` mock），不调用真实工单接口，也不下发设备。
- 左侧提示"上游增量必须先于接入层下发"目前没有对应逻辑，批次之间没有先后顺序控制。

## 11. 意图规划页（`poap_intent.vue`）

路由 `/pages/poap/poap_intent`。

### 11.1 设计

一个意图 = **一张平铺入参表 + 一段转换脚本 + 一组模板绑定**：

```
入参（input_schema，平铺 JSON） ──┐
                                  ├─► params(inputs) ──► {"设备IP|模板tid|厂商": {模板参数}}
模板绑定（tid × vendor × 顺序）──┘                              │
                                                               ▼
                                        逐个索引：查绑定 → 查模板配置 → 参数对齐
                                        前端按需取模板文本渲染预览
```

- 入参的 key 与模板参数名**无关**，中间映射全部由脚本完成。设备数量、管理 IP 分配、每台设备用哪个模板都在脚本里算。
- 绑定只声明「这个意图可能产出哪些模板 × 厂商组合」以及下发顺序、模式；脚本返回的每个索引必须落在某条绑定里，否则运行时报错。绑定不按模板的厂商列表自动生成，新增厂商必须人工完成适配。
- 一个意图可以同时覆盖多种角色（如 rsw 和 csw），各自对应不同模板、不同参数形状。

### 11.2 入参设计

在「入参」页维护，字段结构：

| 字段 | 说明 |
|---|---|
| `key` / `label` | 参数名、显示名称，二者都必填且 key 唯一 |
| `type` | `string` / `int` / `select` / `string-list` / `port-list` / `table` / `json-text` |
| `default` / `required` / `help` | 默认值、必填、说明（默认值对 `table` / `port-list` / `string-list` 不显示输入框） |
| `columns` | 仅 `table` 使用，列控件限 `string` / `int` / `select` / `port-list` |
| `sort_num` | 保存时按列表顺序重排，10 递增 |

约定：

- 顶层列表（`string-list` / `port-list`）在试运行表单里是逗号分隔文本，提交时转成数组。
- **表格行里的 `port-list` 列是逗号分隔字符串**，不会转成数组；脚本里要自己切分。这是当前实现的一个不一致点，写脚本时注意。
- 能从其他字段推导出来的值不建参数（对端地址、优先级、占位列表等都在脚本里生成）。

### 11.3 转换脚本

- 入口固定 `def params(inputs) -> dict`，只收一个参数（`validate_script` 会检查入口存在且恰好一个参数）；`inputs` 就是 11.2 的平铺表。
- 返回 `{"设备IP|模板tid|厂商": {模板参数...}}`，一个索引产出一份配置；索引三段都不能为空，参数必须是字典。
- 「插入模板」会放一段骨架（`SCRIPT_SKELETON`）：`TEMPLATES` 按角色映射 `{tid, vendor}`、`DEFAULTS` 公共默认值、`build_device(row, inputs)` 返回 `[(ip, role, 参数), ...]`、固定的 `params()` 循环（读 `inputs["dev_list"]`，按 `TEMPLATES[role]` 拼索引）。只有角色映射和组装逻辑需要改。
- 运行环境（`intent_runner.py`）：独立子进程（Linux 优先 fork，否则 spawn），5 秒墙钟超时、256MB 内存上限、返回 JSON 上限 2MB；禁止写文件（`RLIMIT_FSIZE=0`）、禁止 fork（`RLIMIT_NPROC=0`）、清空环境变量；只能导入 `ipaddress / re / math / itertools / collections / json / string / functools / decimal / fractions / textwrap`；内置函数只保留纯计算白名单（无 `open` / `eval` / `exec` / `getattr` 等）。
- 业务错误用 `raise IntentBusinessError("...")`，信息原样展示（`kind=business`）；其他异常按代码 bug 处理（`kind=error`）并带脚本行号。
- 脚本内容变化保存时 `code_version` 自增并写快照；历史版本只查看，不回滚。

### 11.4 编辑与测试

页面加载时拉取启用的意图列表（`GET /poap/intent/list?is_active=1&page_size=9999`）和可绑定模板（`GET /arch_template/list?is_active=1&page_size=9999`）。

列表列：意图名称（停用带标签）、说明、引用模板（模板·厂商标签）、入参数量、更新时间；操作：编辑、试运行、删除。

编辑抽屉（宽 72%）四个标签页：

1. **基本信息**：名称（必填）、架构类型、说明、标签。
2. **入参**：见 11.2，可增删、上下移动，`table` 行展开编辑列。
3. **模板绑定**：表格列为模板（下拉）、模板 ID（可复制）、厂商（下拉，选项来自该模板的 `vendors`）、模式（新建 `create` / 增量 `modify`，切换时若顺序未改过自动带默认值：增量 10、新建 20）、顺序（1–99）、删除。已引用模板里存在但未绑定的厂商会以提示形式列出，不自动补行。
4. **转换脚本**：版本标签、「插入模板」（已有内容时确认覆盖）、「测试」、「历史版本」、脚本编辑框。

**保存校验**（前端 `validateIntent`）：
- 名称非空；每个入参 key 非空、唯一、label 非空；
- 至少一条绑定；每条绑定必须选了存在的模板、选了厂商且厂商在该模板配置里；`(tid, vendor)` 不重复；
- 脚本非空。

保存时弹窗要求填写**变更摘要**（必填，写入脚本快照）。后端保存前再校验一遍：名称、入参 key 唯一、绑定存在且厂商在模板内、`(tid, vendor)` 唯一、脚本可编译且有单参数入口 `params(inputs)`。校验失败返回错误清单（`data.errors`），保存成功后由 `IntentDB.saveIntent` 在同一事务里 upsert 主表、按需升版本写快照、对账绑定。

**测试**（「测试」按钮）：不需要保存意图，直接对当前编辑框里的脚本执行。输入框预填按入参清单造的样例 JSON（有非空 `default` 用默认值，`int` 为 1，`table` / 列表为 `[]`，其余为空串），可手动改成真实数据；请求携带当前脚本、inputs 和已选好的 `(tid, vendor)` 绑定清单。结果按索引列出"通过 / 有问题"与说明，并展示返回的原始字典；失败时显示行号与错误信息。

### 11.5 试运行

点列表行「试运行」，先取意图详情，再打开弹窗（宽 80%）：

**左侧入参**：按 `input_schema` 生成表单（`string` / `json-text` 输入框、`int` 数字框、`select` 下拉、列表类型逗号分隔文本、`table` 可增删行、`int` 列数字框其余输入框）。初始值：列表与 `table` 为空数组，其余取 `default` 或空串。必填校验只针对 `input_schema` 中 `required` 的参数（空串 / 空数组 / 空值算未填）。

右上角「编辑入参 JSON」打开 JSON 弹窗：

- 预填当前入参；可以改字段，也可以整段粘贴新的 JSON 后整体替换；
- 兼容 `{"iid": "...", "inputs": {...}}` 外层格式（入参清单里没有 `inputs` 字段时拆包）；
- 按清单类型规整：顶层列表转数组，表格行里的 `port-list` 列保持逗号字符串，数字列转数值，`table` 必须是对象数组，其他类型转字符串；
- 不在清单里的 key 忽略并提示；解析失败或没匹配到字段时在弹窗内报错，不清空已有输入；导入时以默认值为底整体替换。

**右侧结果**：

- 运行日志（每个索引一行、共生成多少份）。
- 设备表：设备 IP、模板、厂商、顺序、模式、对齐。对齐按「模板配置文本里真正引用到的参数」（后端重新 `extract_params`，不依赖参数清单）比对脚本产出，缺参标红（"缺参"），点行切换预览。
- 下方标签页：「设备意图」显示该设备的完整参数 JSON；「渲染预览」按需拉取模板详情（列表接口不带配置全文，缓存后使用），用**非严格**渲染该厂商的配置文本，有 `missing` 时在结果上方列出参数名。

**底部按钮**：关闭、提交工单（占位，提示"提交工单功能暂未对接，先占位"）、运行转换。

运行调用 `POST /poap/intent/run`（传 `{iid, inputs}`；后端也支持 `def` 传未保存的定义，但当前页面只传 `iid`）。后端在子进程里执行一次脚本，逐索引查绑定、加载模板配置、做参数对齐，返回设备清单与日志。**对齐结果里的 `extra` 只展示不阻断**，缺参也不会让整个运行失败——是否可用于下发需要看对齐列。

### 11.6 后端运行与对齐（`func_intent.py`）

`run_intent` 步骤：

1. 取意图定义：`data.def` 优先，否则按 `iid` 读库。
2. 要求有绑定、有脚本；`inputs` 必须是 JSON 对象。
3. `run_script(code, inputs)` 在子进程执行 `params(inputs)`，返回结果必须是字典且非空。
4. 逐索引校验：索引格式 `ip|tid|vendor`、参数是字典、`(tid, vendor)` 有绑定、模板存在、模板 `is_active` 为真、该厂商有配置。
5. 组装设备：`{_ip, tid, vendor, mode(绑定 mode，默认 create), order(绑定 sort_order，默认 10), params}`，并做 `_check_align`。
6. 设备按 `(order, _ip)` 排序，日志追加"共生成 N 份设备配置（M 个索引）"。

`_check_align`：用模板配置文本 `extract_params` 得到真正引用的参数集合（`variables` + `collections` 的键 + `objects` 的键），脚本参数中为空（`None` / 空白串 / 空列表 / 空字典）的记为 `missing`，脚本给了但模板没用到的记为 `extra`，`ok = not missing`。**这一步只做对齐检查，不渲染配置**；渲染由前端拿到参数后单独调用 `/poap/template/render`。

`test_script` 走同一套 `run_script` 与对齐逻辑，区别是不读库：脚本语法错误或执行失败返回 `success: false` 并在 `data` 里带 `{ok: false, kind, lineno, message, elapsed_ms}`；执行成功但个别索引有问题时，整体 `success: true`，问题记在对应 `entries[i]`（`ok: false` + `message`，如索引格式错误、未绑定、模板缺该厂商配置、缺参）。

## 12. 现状与已知问题

**占位与未完成**

- 意图页「提交工单」和向导页「推送变更工单」都是占位：只弹提示或 mock 通知，没有调用变更工单接口，也不下发设备。
- 意图的 `test_inputs` 字段预留但未使用；测试和试运行的样例入参是页面现造的。
- 向导步骤 3 的文案"上游增量必须先于接入层下发"没有对应逻辑，批次之间没有先后顺序控制；批次说明固定写"全新完整配置"，与设备的 `mode` 无关。
- 意图试运行页面目前总是传 `iid`（已保存版本），后端虽支持 `def` 但页面未接入。

**与文案或设计不一致**

- 模板编辑保存会让**所有厂商**版本 +1（见第 9 节），没改动的厂商也会产生快照；页面没有填写变更摘要的入口，摘要列总是空。
- `GET /arch_template/list` 不按 `is_active` 过滤，向导步骤 0 会显示停用模板（意图页的可绑定模板接口带了 `is_active=1`）。
- 向导步骤 0 的说明和步骤 3 的"片段"标签沿用了早期"配置片段"的说法，当前模板是单段整体配置，片段标签永远只有一个"整段配置"。
- 向导文件名里的 `idc` 取自 `inputData.idc`，模板没有 `idc` 参数时落到写死的 `DC09`。
- 意图绑定的 `mode` 只影响顺序默认值和展示标签，不裁剪渲染结果；`modify` 走的是同一份模板文本。
- 表格行里的 `port-list` 列在意图入参和表单里保持逗号字符串，而顶层同名类型是数组，脚本需要区别处理；向导表单的表格 `port-list` 列则是数组（`setPortsCell` 按逗号切分），两页行为不一致。
- `poap_interface.js` 里 `extractTemplateParams` 的注释仍写着 `{configs:{厂商:{a,z}}}`，实际接口约定是 `{configs: {厂商: 模板文本}}`。

**可考虑的改进**

- 模板保存时只对内容有变化的厂商升版本。
- 参数清单里常见的设备级参数（`hostname`、`mgmt_ip`、`member_id`）给默认作用域，减少手工调整。
- 可选参数（只在 `if` 里用）在严格渲染时不应算缺失，需要给参数清单增加"可选"语义，并让 `find_missing` 参考它。
- 意图试运行直接传当前编辑中的草稿（后端 `/poap/intent/run` 已支持 `def`），省去"先保存再试运行"。
- 统一表格行 `port-list` 的序列化形式，或在脚本侧提供统一的切分辅助。
