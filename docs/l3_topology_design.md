# 路由逻辑拓扑与流量模型：设计（草稿）

状态：数据模型阶段，未开发。输入为 `dev_config` 配置备份 + 路由注入点采集的路由表。

本期范围：

- 以**设备**为最小记录单位解析配置，落 `l3_as` / `l3_session` / `l3_policy`；
- 用 `l3_inject` 管理路由注入点，只对这些设备采集路由表；
- 以注入点的采集结果为种子，结合 `l3_session` 与 `l3_policy` 推导其余设备的路由表，统一落 `l3_route`；
- 前端按前缀展示路由的起源设备与逐跳传递过程。

不做全网 RIB 镜像，不做离线仿真器。

组网事实（影响模型）：

- dc09 一对设备共用一个 AS，eBGP 组网；dc07 整个机房 AS 65107，内部 OSPF，只有 bbs 是 BGP 边界。
- 外部路由只在三类设备进入：`pcs`（运营商）、`cbs`（云厂商）、`bbs`（域间与本地聚合）。
- 配置里的 neighbor 只有一个 IP，对端设备靠 `gates` / `arps` / `macs` / `ports.alias` 反查；查不到即黑盒外部域。

## 1. 数据流

```
dev_config ──parse──► l3_as（设备 + group_key）/ l3_policy / 邻接原始事实
                                   │
                        assemble ──┴──► l3_session（会话 / 边）
                                            │
l3_inject ──collect──► l3_route(collected)  │
                             │              │
                             └──derive──────┘
                                    ▼
                            l3_route(derived)
                                    │
       topo_alias / topo_layer_rule / topo_layer（展示富化）
                                    ▼
                            GET /api/l3/*
```

三个阶段职责不同，不能混：

1. **解析**：只读单台设备配置，产出本端事实。能确定的只有"这台设备是谁"（`l3_as.group_key`）、"它有什么策略"、"它有哪些本端邻接语句"。对端是谁不在这里下结论。
2. **组装**：跨设备、跨表把本端事实拼成会话/边。`remote_*`、BGP 的 `local_ip`/`local_if` 反查、OSPF 对端的网段配对都在这一步。
3. **查询**：只做聚合富化，不再解析。节点按 `l3_as.group_key` 分组，边按两端设备的 `group_key` 折叠。

配置只解析一次，落表；采集和推导按周期重跑，只重写 `l3_route`。查询时不做任何解析。

## 2. 通用约定

1. **主键是设备**。五张表都以设备管理 IP `ip` 作为记录归属，`sysname` 随行冗余写入，便于直接查询和人工核对。跨设备的关系（会话、传播）用 `ip` + 对端 `peer_addr` / `remote_ip` 表达。
2. **节点是聚合视图**。图上的节点由 `l3_as` 中相同 `group_key` 的多行聚合而成，不单独建表。`group_key` **在解析阶段随设备写入 `l3_as`**，不是查询期结合展示配置拼出来的：有 `router bgp <asn>` 的取 `<domain>:<asn>`；没有 ASN 的设备（dc07 的 pcs / bds / csw）取 `<domain>:<role>`，`role` 必须是解析期可判定的固定身份，**不能取自 alias / layer 等展示配置**；外部域取 `<domain>:peer:<addr|asn>`。查询时只按 `group_key` 做 GROUP BY。
3. **AS 不是唯一主键**。dc07 的 csw / bds / pcs 没有独立 ASN，`asn` 允许为空，节点键退化为 `<domain>:<role>`。`role` 按固定顺序判定，命中即止：
   1. **身份表**：CMDB / 维护表里显式登记的设备角色，最稳定，设备改名不受影响；
   2. **`sysname` 前缀规则**：`csw1_dc07_m01` → `csw`，`bbs1_dc07_m01` → `bbs`，`pcs1_dc07_m01` → `pcs`，`rsw1/2_mdu_dc09` → `access`；
   3. **兜底**：都不命中时取 `dev:<sysname>`，单机成节点，**不与其他未知设备合并**——宁可少聚合，不能把不相干设备并成一个假节点。

   `role` 是解析期身份，不随 `topo_alias` 变化；合并粒度由 `role` 决定：同 `role` 的冗余对（csw1 / csw2）合成一个节点，105 个 MDU 若都登记为 `access` 就合成一个"接入域"节点，想每台一个节点则不要给它们相同 `role`，走 `dev:<sysname>` 兜底。
4. **只存事实，不存展示**。名称、副标题、分类、层级、排序、颜色不落 `l3_*` 表，由 §6 的规则表在出接口前富化。
5. **每一行可追溯**。`src_log_id` 指向 `dev_config.log_id`，`updated_at` 与采集/推导时间分开记录。
6. 旧的 `routes` 表（`dest/mask/nexthop/...`）没有采集写入，不复用；路由数据一律进 `l3_route`。
7. **列是查询键，JSON 是事实载荷**。只有用于过滤、关联、去重、排序的字段才建独立列；其余属性统一放 `attrs` JSON 列。`l3_session` 的查询键是 `ip` / `local_ip` / `peer_addr` / `remote_ip` / `proto` / `admin_down`，`l3_route` 的是 `ip` / `prefix` / `state` / `source` / `next_hop`，其余进 `attrs`。
8. **空值不落 JSON**。属性没采到就不写这个键，不要写 `null` 或 `0`，否则分不清"未采集"和"值为 0"——OSPF cost 为 0、MED 为 0 都是合法值。读取方按"键不存在 = 未知"处理。
9. **JSON 必须规范化**。写入前统一序列化：键排序、紧凑分隔符、数值类型一致。`path_hash` 基于规范化后的 JSON 计算，否则同一条路径因键顺序不同产生不同 hash，幂等重写会退化成不断插入新行；`l3_session` 的配置变更检测同理。
10. **JSON 键名由写入层固定**。MySQL 不校验键名，拼错不报错、只是查不到。在 accessor 里用一份字段常量约束，解析器、推导引擎、API 都从这一份取名。
11. **JSON 不能直接建索引**。后续若出现 `attrs` 内字段的反查需求（如"哪些会话引用了 route-map X"），用虚拟生成列加索引，不要回退为独立字段：

```sql
ALTER TABLE l3_session
  ADD COLUMN policy_out VARCHAR(64)
    GENERATED ALWAYS AS (attrs->>'$.policy_out') VIRTUAL,
  ADD INDEX idx_policy_out (policy_out);
```

虚拟生成列不占存储，加索引后查询性能与真实列一致。

## 3. 数据模型

### 3.1 `l3_as` —— 设备与路由域

每台设备一行。提供节点聚合的输入和 `ip → group_key` 的映射。

| 字段 | 类型 | 说明 |
|---|---|---|
| `ip` | VARCHAR(15) | 设备管理 IP，主键 |
| `sysname` | VARCHAR(64) | 设备名，如 `cbs1_dc09_m01` |
| `asn` | BIGINT | `router bgp` 的本地 AS；OSPF-only 设备为空 |
| `rid` | VARCHAR(15) | router-id，来自 `router-id` 或 loopback |
| `domain` | VARCHAR(16) | 路由域键，如 `dc09` / `dc07`，由规则推导 |
| `group_key` | VARCHAR(64) | 节点键，解析期写入：有 ASN 取 `<domain>:<asn>`，无 ASN 设备取 `<domain>:<role>`，外部域取 `<domain>:peer:<addr\|asn>`。同键的成员设备相同 |
| `external` | TINYINT | 是否黑盒外部域 |
| `src_log_id` | BIGINT | 来源配置记录 |
| `updated_at` | VARCHAR(15) | |

索引：`(group_key)`、`(asn)`、`(domain)`。

出接口前由规则富化、**不落表**的节点字段：`name` / `sub` / `kind` / `layer_no` / `sort` / `children_domain`。同一 `group_key` 的成员在接口层合并为一个节点。

### 3.2 `l3_session` —— 控制平面会话

每条邻接一行，但行内容**不是单设备解析一次就能填满的**：解析阶段只产出本端事实（BGP neighbor 地址 / OSPF 接口启用与 area / cost），对端侧的 `remote_*`、BGP 的 `local_ip` / `local_if` 反查、OSPF 的对端配对都要在组装阶段补齐（见下方组装规则）。

| 字段 | 类型 | 说明 |
|---|---|---|
| `session_id` | VARCHAR(160) | 会话键，`<domain>:<ip>:<local_if>:<peer_addr>`，主键；OSPF 没有 `peer_addr`，末段用 `ospf` 占位 |
| `ip` | VARCHAR(15) | 本设备管理 IP |
| `sysname` | VARCHAR(64) | 本设备名 |
| `local_ip` | VARCHAR(15) | 本端接口地址，确定邻居的一侧；BGP 需按 `update-source` 或网段反查，查不到时为空 |
| `local_if` | VARCHAR(64) | 本端接口名，参与会话键与去重 |
| `peer_addr` | VARCHAR(15) | 仅 BGP 有：配置里的 `neighbor` 地址。OSPF 配置里不存在邻居地址，只能靠运行态（hello / LSDB）获得，配置阶段一律为空 |
| `remote_ip` | VARCHAR(15) | 反查出的对端管理 IP，外部域为空；用于反查"谁连我"与连边 |
| `proto` | VARCHAR(8) | `ebgp` / `ibgp` / `ospf` |
| `admin_down` | TINYINT | 配置里是否 shutdown，用于过滤有效边 |
| `attrs` | JSON | 会话属性载荷，见下 |
| `src_log_id` | BIGINT | 来源配置记录 |
| `updated_at` | VARCHAR(15) | |

索引：`(ip)`、`(peer_addr)`、`(remote_ip)`、`(proto, admin_down)`。

`attrs` 的键（全部可选，**采不到的键不写入**，不要用 `null` 或 `0` 占位）：

| 键 | 类型 | 说明 |
|---|---|---|
| `local_asn` / `remote_asn` | number | 两端 AS；AS 归属的权威来源是 `l3_as.asn`，这里只是会话上下文 |
| `remote_if` / `remote_sysname` | string | 反查出的对端接口与设备名 |
| `resolve_level` | string | 对端识别方式，可信度从高到低：`gates` > `arp` > `mac` > `ospf` > `alias` > `unknown`。`alias`（按接口 description 反查）排在最后，因为 description 常年不随变更更新，实测 edr1 Gi0/1 仍写着两年前的对端（见 §10.2） |
| `area` | string | OSPF area |
| `cost` | number | OSPF 接口 cost，需接口采集；**0 是合法值**，未采到就不写这个键 |
| `bfd` | bool | 是否启用 BFD |
| `redistribute` | string | 本设备向该会话方向重分发的来源，如 `bgp` / `static` |
| `policy_in` / `policy_out` | string | 入 / 出方向 route-map 名，键不存在表示不过滤 |
| `circuit_code` | string | 专线编号，从 alias 提取 |
| `ospf_rid` | string | OSPF router-id，仅当它与 `l3_as.rid`（BGP router-id）不同时写入 |
| `auth` | string | OSPF 接口认证方式，如 `message-digest` |
| `timers` | string | BGP keepalive / holdtime 原文，如 `1 3` |
| `if_desc` | string | 接口 description 原文，**仅供展示**，可能过期，不作为对端反查依据 |

规则：

- **不按 AS 对合并**。同一对端的多条 neighbor（不同接口 / 子接口 / 线路）各占一行，策略不同就不能合并。
- 静态路由不是会话。静态默认路由等只在 `l3_route` 中以 `proto=static` 体现。
- 只有协议邻接才产生边。接口有 IP、LLDP 有邻居但配置里没有 neighbor / OSPF 接口的，不产生 `l3_session`，也不画边。
- 两端配置都存在时，双方各有一行。去重按协议分开：BGP 按 `(local_ip, peer_addr)` 互为镜像；OSPF 没有 `peer_addr`，按被启用接口的 **网段**配对（两侧 OSPF 接口落在同一 subnet 即同一条边），对端配置不在本批里时边悬空。
- OSPF 会话行只能表达"本设备在某个接口、某个 area 上跑 OSPF"，表达不了对端是谁。邻居信息属于运行态采集，不要为了补 `peer_addr` 去猜测网段内的主机地址。
- 变更检测比较 `attrs` 时必须用规范化 JSON（见 §2.7），否则键顺序变化会被误判成配置变更。

#### 3.2.1 组装规则（解析之后、写入 `l3_session` 之前）

BGP 的解析产物只有 `(local_asn, neighbor_addr, remote_asn, update_source?, 策略, admin_down)`，需要补全后才能落行：

1. `local_ip` / `local_if`：优先取 `update-source` 指向的接口；没有 `update-source` 时，按 `neighbor` 地址所在网段反查本机接口。都查不到时 `local_ip` 留空、`session_id` 的 `local_if` 段用 `unknown`（实例见 §10.2 的 `172.28.2.154`），不要猜。
2. `remote_ip`：`peer_addr` 本身是直连接口地址时就是它；否则（iBGP loopback 会话）用 `gates` / `arp` / `mac` 反查对端设备的管理 IP，并把识别方式记进 `attrs.resolve_level`。
3. 对端节点：`peer_addr` / `remote_ip` → 对端设备 → 对端 `l3_as.group_key`。反查不到任何设备时判为外部域，节点键取 `<domain>:peer:<asn>`（有 `remote_asn`）或 `<domain>:peer:<addr>`。

OSPF 的解析产物只有 `(local_if, local_ip, area, cost, auth, redistribute)`：

1. 两侧配置都在本批里时，按 OSPF 接口所在 **subnet** 配对成一条边；`remote_ip` 取对端设备在该网段的接口地址（若能从 `gates` / `arp` 确认，否则留空）。
2. 只有一侧可见时，边悬空：`l3_session` 照常落行，但查询期不生成边，也不指向任何外部节点——避免把"没采集到"画成"连到未知设备"。
3. `cost` 来自接口采集，不是配置解析；未采集时 `attrs.cost` 不写入。

组装只在解析产物更新后的全量重建中执行，不在查询期执行；查询期只按 `group_key` 聚合。

### 3.3 `l3_policy` —— 策略展开结果

route-map 递归展开到网段级，挂在设备上。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | BIGINT | 自增主键 |
| `ip` | VARCHAR(15) | 设备管理 IP |
| `sysname` | VARCHAR(64) | 设备名 |
| `policy_name` | VARCHAR(64) | route-map 名 |
| `seq` | INT | 节点序号 |
| `action` | VARCHAR(8) | `permit` / `deny` |
| `unresolved` | TINYINT | 含未支持的 match（community / as-path 等），推导时按"未解析"标注，不静默放行 |
| `attrs` | JSON | match 与 set 的载荷，见下 |
| `src_log_id` | BIGINT | 来源配置记录 |
| `updated_at` | VARCHAR(15) | |

唯一索引：`(ip, policy_name, seq)`；索引 `(policy_name)`。

`attrs` 的键：

| 键 | 类型 | 说明 |
|---|---|---|
| `match_prefixes` | array | prefix-list 展开结果，条目形如 `{cidr, ge, le}`；无此键表示该 seq 不按前缀匹配 |
| `set_prepend` | array | prepend 的 AS 列表 |
| `set_local_pref` / `set_med` / `set_weight` | number | set 动作，无此键表示不修改该属性 |
| `unsupported` | array | 导致 `unresolved=1` 的原始 match 行，便于人工判断 |

当前现网未使用 community（两台设备全表无 Community 属性），所以不建 community 相关键；出现时按 `unsupported` 记录。

**同 AS 一致性**：同一 AS 内的成员应当使用一致的策略。策略按设备存，接口层按 `group_key` 聚合同名 route-map：`(policy_name, seq)` 完全一致的合并展示；不一致的进入 `policy_diff` 列表，前端在节点上标注"成员配置不一致"，并可按设备展开逐条查看。

### 3.4 `l3_inject` —— 路由注入点

管理"哪些设备需要采集路由表"。表中每一行就是一个采集对象。

| 字段 | 类型 | 说明 |
|---|---|---|
| `ip` | VARCHAR(15) | 注入点设备 IP，主键 |
| `sysname` | VARCHAR(64) | 设备名 |
| `domain` | VARCHAR(16) | 所属路由域 |
| `role` | VARCHAR(16) | `isp`（运营商出口）/ `cloud`（云互联）/ `inter_idc`（域间与聚合）/ `abr`（OSPF 边界，可选） |
| `cmds` | JSON | 采集命令清单，如 `["show ip route", "show ip bgp"]` |
| `interval_sec` | INT | 定时快照周期，默认 900 |
| `enabled` | TINYINT | 开关 |
| `last_collect_ts` / `last_status` | VARCHAR(15) / VARCHAR(16) | 最近一次采集时间与结果 |
| `remark` | VARCHAR(200) | 为什么选它作注入点 |
| `updated_at` | VARCHAR(15) | |

采集范围就是这张表里的设备：`pcs`（运营商）、`cbs`（云厂商）、`bbs`（域间与本地聚合），dc07 可加 `csw`（OSPF ABR）验证汇总。其余设备不采 RIB。

### 3.5 `l3_route` —— 设备路由表

每台设备 × 每个前缀 × 每条候选路径一行。采集结果和推导结果同表存放，用 `source` 区分。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | BIGINT | 自增主键 |
| `ip` | VARCHAR(15) | 所在设备的管理 IP |
| `sysname` | VARCHAR(64) | 设备名 |
| `prefix` | VARCHAR(43) | CIDR，如 `10.19.0.0/18` |
| `proto` | VARCHAR(12) | `bgp` / `ospf` / `static` / `connected` / `aggregate` |
| `next_hop` | VARCHAR(15) | 下一跳；本机产生的前缀为空。留列是为了和 `arps` / `gates` 做下一跳 → 设备的 join |
| `via_session` | VARCHAR(160) | 来自哪条会话（`l3_session.session_id`）；外部前缀为空或对端地址 |
| `state` | VARCHAR(8) | `best` / `backup` / `blocked` |
| `source` | VARCHAR(10) | `collected`（注入点实采）/ `derived`（会话+策略推导） |
| `path_hash` | VARCHAR(40) | 路径指纹，用于幂等重写 |
| `attrs` | JSON | 路径属性载荷，见下 |
| `collect_ts` / `calc_ts` | VARCHAR(15) | 采集时间 / 推导时间 |
| `updated_at` | VARCHAR(15) | |

索引：`(ip, prefix)`、`(prefix)`、`(prefix, state)`；唯一索引 `(ip, prefix, path_hash)`。

`attrs` 的键（采不到就不写该键）：

| 键 | 类型 | 说明 |
|---|---|---|
| `as_path` | array | AS-Path；OSPF 域内无此键 |
| `local_pref` / `med` / `weight` | number | BGP 属性 |
| `metric` | number | OSPF cost / BGP metric |
| `ad` | number | 管理距离，`[AD/metric]` 的斜杠前一项：eBGP 20、iBGP 200、OSPF 110、静态 1 |
| `tag` | number | NX-OS 路由表里的 tag；BGP 路由实测带源 AS（如 `45090`），等价于 `as_path[0]`，OSPF 为重分发 tag |
| `bgp_origin` | string | BGP Origin：`igp` / `egp` / `incomplete` |
| `uptime` | string | 路由存在时长，仅采集行有 |
| `iface` | string | 出接口；BGP 路由在 `show ip route` 里**没有**出接口，此时无此键 |
| `from_ip` | string | 这条路径从哪台设备学到（传播上游）；本机产生无此键 |
| `origin_ip` | string | 前缀最初的产生者：本机产生即本机 IP；外部前缀为对端地址 |
| `origin_type` | string | `network` / `aggregate` / `redistribute` / `static` / `external` / `connected` |
| `reason` | string | 落选或被拦截的原因，采集行存设备原文（如 `AS Path`、`Router Id`） |

溯源查询的形态是"按 `prefix` 取全部行再在内存里聚合"，不是 `WHERE origin_ip=`，所以 `origin_ip` 放 JSON 不影响查询。

语义：

- `state` 与设备输出的对应：`best` ← `is best path` / RIB 中的最优；`backup` ← `not best reason: ...`（有效但未优选）；`blocked` ← `received only`（收到但未装入 RIB，被策略过滤）或推导中的环路 / 单向拦截。`reason` 存设备原文（如 `AS Path`、`Router Id`）或推导原因。
- `state=best` 可以有多个（ECMP 等价分担）。
- `origin_type=network` 表示配置里的 `network` 语句且 RIB 中存在等长前缀；`aggregate` 表示 Null0 聚合；`static` 表示静态路由注入；`external` 表示从注入点的 BGP 快照收到、配置里只能看到放行清单的前缀。
- 同一设备同一前缀：有 `collected` 行时不再生成 `derived` 行（实采优先）；没有采集能力的设备只有 `derived` 行。

### 3.6 表关系

```
dev_config ──parse──► l3_as（设备 → 节点，含 group_key）
                ├──► l3_policy（设备 × route-map × seq）
                └──► 本端邻接事实 ──assemble──► l3_session（设备 × 邻居）

l3_inject ──collect──► l3_route(source=collected)

l3_session + l3_policy + 上游 l3_route ──derive──► l3_route(source=derived)
```

`l3_origin` 不再单独存在：前缀的产生信息（`attrs.origin_ip` / `attrs.origin_type`）就在 `l3_route` 的载荷里，产生者设备本身也有一行 `state=best`、`next_hop` 为空的路由记录。

## 4. 路由推导

目标是重建**每台设备**的路由表：注入点用实采，其余设备用会话与策略推导。

### 4.1 种子：注入点采集

1. 遍历 `l3_inject` 中 `enabled=1` 的设备，执行 `cmds`。
2. 解析 `show ip route`：每条前缀的 best 路径写一行，`source=collected`，列写 `next_hop`，`attrs` 写 `iface`（BGP 行没有则不写）/ `ad` / `metric` / `uptime` / `tag`。
3. 解析 `show ip bgp`（BGP 设备）：全表每条前缀只有 best 一行，把 `as_path` / `local_pref` / `weight` / `bgp_origin` 合并进对应 best 行的 `attrs`；这一步**不产生** backup。
4. 对关注前缀追加 `show ip bgp <prefix>`：每个候选写一行，按输出标记分类——`is best path` → `best`，`not best reason: ...` → `backup`，`received only` → `blocked`（`attrs.reason` 存设备原文）。
5. 本机产生的路由（connected / static / aggregate / network）写一行，`attrs.origin_ip=本机 IP`，`state=best`；BGP 里本地前缀标 `is not in urib` 属正常。
6. 外部前缀（配置里只能看到放行清单、见不到产生者）写 `attrs.origin_type=external`。

种子只看注入点。backup / blocked 只能来自 `show ip bgp <prefix>`，因此只对关注前缀查询；全表采不到的属性（OSPF 候选、对端策略结果）置空，不猜测。

### 4.2 传播

以注入点已确定的前缀集合为起点，沿 `l3_session` 做迭代传播，直到不再产生新的候选（或达到轮数上限）。

每一跳 `A → B`：

1. 取 A 上该前缀的 best 行；A 上没有该前缀则不走这条会话。
2. 会话 `admin_down=1` → 不传播，边标 `down`。
3. 应用 A 的出向策略 `attrs.policy_out`：键不存在等于全放行；命中 permit 才继续；显式 deny 标"出向拦截"；所有节点都不匹配标"出向未放行"（隐式拒绝）。
4. 应用 B 的入向策略 `attrs.policy_in`（B 的配置可解析时）：同样区分显式 deny 与隐式拒绝。
5. 加工属性：eBGP 把 A 的 AS 压入 `attrs.as_path`；应用 prepend / local-pref / MED / weight；iBGP 不增长 AS-Path；OSPF 不增长 AS-Path，累加 `attrs.metric`，重分发进入的前缀写入源 AS 的 `attrs.tag`。
6. 环路检查：目标 AS 已出现在 AS-Path 中则不传播（BGP）；OSPF 按传播链去重。前缀不送回它自己的产生者。
7. 单向性：OSPF 学来的路由不回流 BGP，除非配置里显式 `redistribute`；BGP→OSPF 方向由 `l3_session.attrs.redistribute` 控制。

策略只挂在持有配置的一侧。对端没有配置（云厂商、运营商、其他机房）时，只应用本端策略，结果标注"对端策略不可见"。

### 4.3 选路与落选

每台设备按前缀汇总候选，排序规则：

- **BGP**：weight > local-pref > 本地产生 > AS-Path 长度 > origin 类型 > MED > eBGP 优于 iBGP。
- **OSPF**：cost 最小；等 cost 的多条为 ECMP。
- 设备开启 `maximum-paths` 时，属性完全相同的多条并列 `best`。
- 其余候选写 `backup`，`reason` 写明落后项（如"AS-Path 更长"、"local-pref 更低"）；被策略挡掉的写 `blocked`。

### 4.4 输出与重算

- 推导结果写回 `l3_route`，`source=derived`，`calc_ts` 为本次推导时间。
- 重算时先删除该设备、该前缀的旧 `derived` 行再写，保证幂等（`path_hash` 兜底）。
- 注入点已有 `collected` 行时跳过推导，实采永远是准的。
- 推导结果与实采结果在注入点可对照：同一前缀，`derived` 的 best 与 `collected` 的 best 不一致时标 `mismatch`，差异原因限定为会话未建立、对端策略、手工静态路由、属性未建模四类。

### 4.5 推导的边界

- 推导假设配置已生效、会话已建立。`shutdown` 从配置读取，实际 Down 需要采集邻居状态。
- 只处理 `match ip address prefix-list` + `set as-path prepend / local-preference / metric / weight`；community、as-path-filter、嵌套 route-map 置 `unresolved=1`，原始行记入 `attrs.unsupported`。
- 传播的是"配置允许的路径"，不是"实际转发的流量"。前端必须标明这是模型结果。
- 每台设备的路由表都可以单独查看，图上任意一跳都能回答"它为什么选这条"。

## 5. 采集

### 5.1 实测数据量

在 cbs1_dc09_m01（10.143.224.19）与 bbs1_dc09_m01（10.143.224.15）上实测：

| 项目 | cbs1 | bbs1 |
|---|---|---|
| `show ip route summary` | 416 条 / 751 路径 | 420 条 / 775 路径 |
| `show ip bgp summary` | 374 条目 / 1123 路径 | 394 条目 / 1213 路径 |
| BGP 邻居 | 11 个，10 个 Up | 11 个，11 个 Up |
| 主要协议 | bgp 695、local 11、direct 11、static 1、am 10、broadcast 23 | bgp 713、local 12、direct 12、static 2、am 11、broadcast 25 |

单台设备全表在两三百行量级，入口设备（个位数）每 15 分钟采一次成本可接受；不具备推广到全网的条件。

### 5.2 可用命令与字段

只使用基础 show 命令，不依赖 `| json`、`detail`、`received-routes` 等扩展。

| 命令 | 能拿到的字段 | 用途 |
|---|---|---|
| `show ip route summary` | 路由/路径总数、各协议 best 数、掩码分布 | 采集健康度，不落库 |
| `show ip route` | 每条前缀的 best：前缀、`ubest/mbest`、下一跳、出接口（静态/直连有，BGP 没有）、`[AD/metric]`、uptime、协议、external/internal、tag | 写 `l3_route`，`state=best` |
| `show ip route <prefix>` | 同上，单前缀 | 按需核对 |
| `show ip route <proto>` | 同上，按协议过滤（如 `static`） | 排查用 |
| `show ip bgp summary` | 邻居 IP、AS、Up/Down、PfxRcd、Admin Shut | 采集健康度 / 会话状态 |
| `show ip bgp` | 每条前缀的 best：状态码、下一跳、localpref、metric、AS-Path、origin | 补齐 `l3_route` 的 AS-Path |
| `show ip bgp <prefix>` | **全部候选**：路径序号、local/internal/external、`is best path`、`not best reason`、`received only`、AS-Path、下一跳与 from、Origin、MED、localpref、weight、multipath、advertised-to | 每候选一行：best / backup / blocked |
| `show ip bgp \| include <text>` | 前缀发现 | 仅人工核查，不用于采集 |

### 5.3 实测样例

**bbs1 默认路由**：`show ip route 0.0.0.0/0` 给出 2 条 ECMP，`via 172.21.40.6 / .10, [20/0], tag 4200090101`；`show ip bgp 0.0.0.0/0` 给出 11 条候选，能看到 dc07 / dc05 方向被 prepend 成 `4200090000 ×5`，落选原因由设备直接给出（`AS Path`、`Neighbor Address`），并带 `multipath` 与 `advertised to peers`。这正好对应 `l3_route` 需要的 best / backup / blocked 三种状态。

**云上网段**：实际前缀是 `10.19.0.0/18`、`10.19.64.0/18`，没有 `/16`。cbs1 的路由表只有下一跳 `172.28.2.18`、`tag 45090`，没有出接口；`show ip bgp 10.19.0.0/18` 有 5 条路径：ccn2 的 eBGP、cbs2 的 iBGP、经 bbs 的两条，以及一条 `received only` 的短 AS-Path（收到但未装入 RIB）。bbs1 上同一前缀有 7 条路径，best 为经 dc05 的两条 ECMP，`tag 4200050000`。

**本地产生**：cbs1 的 `172.21.32.10/32` 在 BGP 中 `AS-Path: NONE`、`weight 32768`，但标记 `is not in urib`；路由表里是 `local` + `direct` 两条。bbs1 的 `10.128.0.0/12` 同理，路由表体现为 `Null0 static`，BGP 中为 local。说明"BGP 有、RIB 无"对本地产生的 /32 是正常的，不能当成缺失。

### 5.4 采集适配性限制

1. **BGP 路由没有出接口**。`show ip route` 对 BGP 只给下一跳，没有接口名。不要为此逐条查 `show ip arp`，用现有 `arps` / `lldps` 采集把下一跳映射成设备和接口，映射不到就留空。
2. **全表 BGP 只有 best**。`show ip bgp` 每条前缀一行；候选必须用 `show ip bgp <prefix>`。374 条前缀逐条查约两万行，不能全量做，只对关注前缀查。
3. **`show ip route <prefix>` 只有 best**。备份路径只能来自 BGP 明细，OSPF 没有候选可见性。
4. **OSPF 拿不到候选**。`show ip route ospf` 只有最优与 cost，备选和 SPF 过程都没有，仍由推导补。
5. **本地路由的 BGP 标记特殊**。本地产生的 /32 可能显示 `is not in urib`，与 RIB 的 `local/direct` 并存，解析时按前缀合并，不按单条状态判断缺失。
6. **路由表含非路由协议**。`am`、`broadcast`、`local`、`direct` 要过滤或单独分类，不能当成 BGP/OSPF 的拓扑边。
7. **tag 是源 AS 的快捷方式**。实测 NX-OS 在路由表里给 BGP 路由标了源 AS（`tag 45090`、`tag 4200090101`），可作 origin 的交叉校验；权威来源仍是 BGP 的 AS-Path。
8. **文本解析**。输出字段顺序稳定，但要按 NX-OS 版本适配；不依赖 JSON，也不做自然语言式匹配。

### 5.5 采集策略

| 采集 | 范围 | 命令 | 频率 |
|---|---|---|---|
| 全表快照 | `l3_inject` 中 enabled 的设备 | `show ip route` + `show ip bgp` | 15 分钟 |
| 候选明细 | 关注前缀（origin 集合 + 用户查询），单设备上限建议 50 条 | `show ip bgp <prefix>` | 15 分钟 / 按需 |
| 会话状态 | 同上 | `show ip bgp summary` | 15 分钟 |
| OSPF 参数 | bbs / csw / bds | `show ip ospf interface brief`、`show ip ospf neighbor` | 15 分钟 |

全表快照给每台设备的 best 与 AS-Path；候选明细只补关注前缀的 backup / blocked。`l3_inject` 之外的设备一律不采。

### 5.6 明确不做

- 不做全网 RIB 镜像，不采接入层路由表。
- 不用 `show ip bgp neighbors ... received-routes/advertised-routes` 做全量对账；`show ip bgp <prefix>` 的 `advertised to` 已足够定位单条前缀的传播面。
- 不做 SNMP 读 FIB（`ipCidrRouteTable` 已废弃且遍历极慢）。
- 不把采集结果回灌配置解析；采集只用于种子、对照与新鲜度。

## 6. 展示字段富化

`l3_as` 只落设备事实。节点在接口层聚合时，名称、分类、层级由三张规则表求出，规则与推导完全隔离：规则写错最多让图难看，不改变 `l3_route` 的选路结论。

### 6.1 `topo_alias`（别名字典）

| 字段 | 说明 |
|---|---|
| `key_type` | `asn` / `ip` / `prefix` / `sysname` / `alias_token` |
| `key_value` | 规范化键值 |
| `name` / `sub` | 显示名与副标题模板 |
| `kind` | cloud / isp / idc / backbone / security / lb / access / external |
| `priority` / `enabled` | |
| `remark` / `source` / `updated_at` | |

精确查表，不做正则。同一实体命中多条时按具体度取一条：`ip > prefix（最长匹配）> asn > sysname > alias_token`。

### 6.2 `topo_layer_rule`（层级规则）

| 字段 | 说明 |
|---|---|
| `priority` | 降序求值，第一条命中即停 |
| `match` | JSON 条件数组，AND 关系；字段支持 `sysname` / `asn` / `ip` / `prefix` / `alias` / `alias_token` / `kind` / `sys_type` / `proto` / `neighbor_desc` / `if_desc` |
| `layer_no` / `sort` | 命中后的层级与同层横向序号 |
| `enabled` / `remark` / `source` / `updated_at` | |

操作符：`eq` / `prefix` / `contains` / `regex` / `in` / `cidr_contains`。不做布尔嵌套。

### 6.3 `topo_layer`（层级字典）

| 字段 | 说明 |
|---|---|
| `layer_no` | 主键，0 在最上 |
| `label` / `color` / `row_h` | 层带文字、底色、行高 |
| `blocks` | JSON，同层按 `kind` 分块：`[{label, kinds[]}]` |

### 6.4 求值顺序

1. 设备特征包归一化（`ip` / `sysname` / `asn` / `alias` / `alias_token` / `kind` …）。
2. 别名查表 → `name` / `sub` / `kind`。
3. 层级规则按 `priority` 降序，第一条命中定 `layer_no` + `sort`。
4. 未命中：`kind` 已知按 `kind` 归层，否则进入"未分类"层；名称回落 `sysname` 或 `AS{asn}`。
5. 分别打 `alias_missing` / `layer_missing` 标记，供前端提示与规则覆盖率巡检。

规则集先以内置 YAML（`conf/topo_labels.yaml`）提供，表结构与之同构，后续切换到 DB 不改上层。

## 7. 接口

### 7.1 `GET /api/l3/domains/{key}`

节点与边，供画图。

| 字段 | 来源 |
|---|---|
| `domain{key,label,metric,config_ts,collect_ts}` | `l3_as.domain` + 配置/采集时间；`metric` 取 `bgp` / `ospf` |
| `layers[]` | `topo_layer` |
| `nodes[]` | `l3_as` 按 `group_key` 聚合；`members[]` 为 `{sysname, ip, rid}`；名称/层级由 §6 富化 |
| `sessions[]` | `l3_session` 去重后的边：`a` / `b` 为两端 `group_key`，`links` 为合并的会话行数；策略不同的不合并 |
| `origins[]` | `l3_route` 中 `attrs.origin_ip = ip` 或 `attrs.origin_type = external` 的去重行 |
| `prefixes[]` | `origins` 按 `prefix` 去重，附 `origin_nodes` |

`sessions[]` 的每条边输出查询列（`proto` / `admin_down` / `local_ip` / `peer_addr` / `remote_ip`）加上 `attrs` 原样透传（含 `area` / `cost` / `bfd` / `redistribute` / `policy_in` / `policy_out` / `circuit_code` / `resolve_level`），以及成员差异标记 `policy_diff`。`attrs` 直接作为对象下发，前端不做逐字段映射；键不存在即该属性未知，前端按"未配置/未采集"渲染，不要补默认值。

### 7.2 `GET /api/l3/derive?domain={key}&prefix={cidr}`

直接读 `l3_route`，不再实时推导。

| 字段 | 来源 |
|---|---|
| `origin[]` | 该前缀在 `l3_route` 中的产生者行：`ip` / `sysname` / `group_key` / `source` + `attrs` |
| `devices[]` | 每台设备一条：`group_key` / `state` / `hops`（AS-Path 长度或 OSPF cost）/ `ecmp` / `source`（collected / derived） |
| `paths[]` | 每条候选：查询列 `ip` / `sysname` / `prefix` / `proto` / `next_hop` / `via_session` / `state` / `source`，加 `attrs` 原样透传（`as_path` / `metric` / `tag` / `from_ip` / `reason` 等） |
| `mismatch[]` | 注入点上实采与推导不一致的条目 |

前端沿 `paths[].attrs.from_ip` 回溯到 `origin[]`，即得到完整传递链；`state` 决定边的颜色与箭头（箭头指向前缀产生者，与宣告方向相反）。`attrs` 为透传对象，字段缺失表示未知；前端读取时不要假设键一定存在（Vue 2 环境无 `?.`，用显式判断）。

## 8. 边界与坑

1. **带外默认路由必须排除**。每台设备都有指向带外管理网关的 `0.0.0.0/0`，不能进 `l3_route`，否则每个节点都会多出一条假出口。
2. **边是会话，不是链路**。有 IP、有 LLDP、没有 neighbor / OSPF 接口的接口不产生边。
3. **route-map 的隐式拒绝要建模**。permit 节点全部未命中同样是拒绝，要和显式 deny 区分展示（"未放行" vs "拦截"）。
4. **同一对端多条会话，策略可能不同**。不能按 AS 对合并；会话 id 必须带接口 / 线路后缀，只有策略完全一致才能合并。
5. **同一对端多条专线，单值 `circuit` 不够**。建议 `circuit_code` 改存 JSON 数组，或一条线路一行会话（现在已是按行存）。
6. **两个时间点**。配置备份时间与路由采集时间不同，接口要分别给出 `config_ts` / `collect_ts`，避免用旧配置解释新现象。
7. **同 AS 成员策略应一致**。按设备存是为了暴露差异：同名 route-map 的 `(policy_name, seq)` 在成员间不同时，节点上标 `policy_diff`。
8. **厂商语法**。cisco_nx 与 cisco_ios 已实测：IOS 的 BGP / OSPF router-id 各自独立且本例确实不同、OSPF 按接口写 `ip ospf 1 area 0`、route-map 用标准 ACL 而非 prefix-list（反掩码要转 CIDR）。H3C / 华为 / Cisco XR 需要各自 parser；飞塔没有配置备份，只能人工补。
9. **实采优先于推导**。注入点有采集结果时不推导；推导结果与实际不一致只能说明存在配置之外的因素（会话 Down、对端策略、手工路由、属性未建模）。
10. **采集字段以实测为准**。BGP 路由在 `show ip route` 中没有出接口、全表 `show ip bgp` 只有 best、本地 /32 不在 RIB，都不是异常，见 §5.4。
11. **前缀粒度不要凭印象写**。云上网段实测是 `10.19.0.0/18`、`10.19.64.0/18`，不存在 `/16`；示例和规则都要用采集到的前缀。
12. **接口 description 不可信**。edr1 Gi0/1 的 description 指向 `bds1.net.dc03`，实际对端是 cbs1。`alias` 必须是对端反查的最低优先级，且反查结果与 description 冲突时以 `gates` / `arp` 为准，不要"两边都对不上就取 description"。
13. **同一个节点内部的成员互联形态不唯一**。cbs/bbs/bds 用 iBGP、edr 用 OSPF、csw 什么都没有。`group_key` 聚合出的节点内部可以是不连通的，渲染和推导都不能假设成员间必有会话。
14. **配置里的拼写错误原样保留**。edr 的 route-map 名是 `redisbute-ospf`（设备上就这么写的），解析器不要"纠正"，否则与设备实际配置对不上。

## 9. 实施步骤

1. **建表**：`l3_as` / `l3_session` / `l3_policy` / `l3_inject` / `l3_route`，先写 DDL 与 accessor。accessor 里同时固定 `attrs` 的键名常量和规范化序列化函数（§2.9 / §2.10），解析、推导、API 都复用，不各自拼 JSON。
2. **解析**：`dev_config` → 三张解析表，覆盖 cisco_nx 与 cisco_ios 的 BGP / OSPF / route-map / prefix-list / 标准 ACL / 静态路由；先跑 dc09、dc07 全量检查覆盖率。route-map 只收被 neighbor 或 redistribute 引用的，NAT 用的不入表。
3. **采集**：按 `l3_inject` 采 `show ip route` / `show ip bgp`，解析写 `l3_route(source=collected)`；对关注前缀追加 `show ip bgp <prefix>` 取候选；补 OSPF 接口与邻居采集写 `l3_session.attrs.cost`。
4. **推导**：实现 §4 的传播与选路，写 `l3_route(source=derived)`；用注入点实采做对照，先收敛 dc09 的默认路由与云上前缀。
5. **富化**：实现 `resolveAlias()` / `resolveLayer()` 两个纯函数 + YAML，检查 `alias_missing` / `layer_missing`。
6. **接口与前端**：实现 §7 两个接口，前端删除 mock 与前端推导，改为直接渲染 `l3_route` 结果。

## 10. 示例数据（dc09 十台设备实配）

本节数据全部来自 2026-12-15 对以下 10 台设备的配置读取结果，未使用任何路由表信息。路由（`l3_route`）留到拓扑结构验证通过后再接入。

- NX-OS 8 台：`show running-config bgp` / `show running-config ospf` / `show ip interface brief` / `show route-map` / `show ip prefix-list`
- IOS 2 台：`show running-config | section router bgp|router ospf|route-map` / `show running-config interface <if>` / `show ip interface brief`

| 设备 | 管理 IP | AS | router-id | 型号 |
|---|---|---|---|---|
| cbs1_dc09_m01 | 10.143.224.19 | 4200090104 | 172.21.32.10 | N9K-C93180YC-EX |
| cbs2_dc09_m01 | 10.143.224.20 | 4200090104 | 172.21.32.11 | N9K-C93180YC-EX |
| bbs1_dc09_m01 | 10.143.224.15 | 4200090000 | 172.21.32.3 | N9K-C9336C-FX2 |
| bbs2_dc09_m01 | 10.143.224.16 | 4200090000 | 172.21.32.4 | N9K-C9336C-FX2 |
| csw1_dc09_m01 | 10.143.224.17 | 4200090011 | 172.21.32.21 | N9K-C9336C-FX2 |
| csw2_dc09_m01 | 10.143.224.18 | 4200090011 | 172.21.32.22 | N9K-C9336C-FX2 |
| bds1_dc09_m01 | 10.143.224.23 | 4200090101 | 172.21.32.5 | N9K-C93180YC-EX |
| bds2_dc09_m01 | 10.143.224.24 | 4200090101 | 172.21.32.6 | N9K-C93180YC-EX |
| edr1_dc09_m01 | 172.21.32.14 | 4200090107 | 172.21.32.14 | CISCO3945（cisco_ios） |
| edr2_dc09_m01 | 172.21.32.15 | 4200090107 | 172.21.32.15 | CISCO3945（cisco_ios） |

10 台构成 5 个 AS，每个 AS 两台成员，正好验证"节点 = `group_key` 聚合"。edr 是本批里唯一的 **cisco_ios** 设备，命令形态、字段位置、OSPF 组织方式都和 NX-OS 不同，正好验证解析器的多厂商适配。

### 10.1 `l3_as`

| ip | sysname | asn | rid | domain | group_key | external |
|---|---|---|---|---|---|---|
| 10.143.224.19 | cbs1_dc09_m01 | 4200090104 | 172.21.32.10 | dc09 | `dc09:4200090104` | 0 |
| 10.143.224.20 | cbs2_dc09_m01 | 4200090104 | 172.21.32.11 | dc09 | `dc09:4200090104` | 0 |
| 10.143.224.15 | bbs1_dc09_m01 | 4200090000 | 172.21.32.3 | dc09 | `dc09:4200090000` | 0 |
| 10.143.224.16 | bbs2_dc09_m01 | 4200090000 | 172.21.32.4 | dc09 | `dc09:4200090000` | 0 |
| 10.143.224.17 | csw1_dc09_m01 | 4200090011 | 172.21.32.21 | dc09 | `dc09:4200090011` | 0 |
| 10.143.224.18 | csw2_dc09_m01 | 4200090011 | 172.21.32.22 | dc09 | `dc09:4200090011` | 0 |
| 10.143.224.23 | bds1_dc09_m01 | 4200090101 | 172.21.32.5 | dc09 | `dc09:4200090101` | 0 |
| 10.143.224.24 | bds2_dc09_m01 | 4200090101 | 172.21.32.6 | dc09 | `dc09:4200090101` | 0 |
| 172.21.32.14 | edr1_dc09_m01 | 4200090107 | 172.21.32.14 | dc09 | `dc09:4200090107` | 0 |
| 172.21.32.15 | edr2_dc09_m01 | 4200090107 | 172.21.32.15 | dc09 | `dc09:4200090107` | 0 |

8 台 NX-OS 的 `rid` 取自 `router bgp` 下显式的 `router-id`，与各自 `Lo0` 地址一致。

**edr 的 rid 有个坑**：IOS 上 BGP 与 OSPF 的 router-id 是**两个独立配置**，且本例中不同：

| 设备 | `bgp router-id` | `router ospf` 的 `router-id` | 管理 IP / Lo0 |
|---|---|---|---|
| edr1 | 172.21.32.14 | 172.21.0.9 | 172.21.32.14 |
| edr2 | 172.21.32.15 | 172.21.0.10 | 172.21.32.15 |

`l3_as.rid` 存 BGP 的 router-id（与节点聚合、AS-Path 对应）；OSPF 的 router-id 不同时，存进 `l3_session.attrs.ospf_rid`，不要覆盖 `l3_as.rid`，也不要当成两台设备。NX-OS 上这两者同源，只有 IOS 会分叉。

另外 edr 的管理 IP 就是 Lo0（172.21.32.x，业务网段），不像 NX-OS 八台走 10.143.224.x 带外网段。`ip` 作为主键只要求唯一，不要求同网段。

外部域节点不进 `l3_as`（没有配置可解析），由 `l3_session` 的 `peer_addr` / `remote_asn` 在接口层生成。这 8 台配置里出现的对端 AS：

| 对端 AS | 出现在 | 推出的 group_key | 说明 |
|---|---|---|---|
| 45090 | cbs1/2 | `dc09:peer:45090` | 腾讯云 CCN |
| 137718 | cbs1 | `dc09:peer:137718` | 火山云 CEN |
| 64516 | cbs2 | `dc09:peer:64516` | 华为云 vgw-BJ |
| 4200010000 | cbs1 | `dc09:peer:4200010000` | 总部 BJ |
| 4200190104 | cbs1（shutdown） | `dc09:peer:4200190104` | 已停用 |
| 65107 | bbs1/2 | `dc09:peer:65107` | dc07 域 |
| 4200050000 | bbs1/2 | `dc09:peer:4200050000` | dc05 机房 |
| 4200090107 | cbs1/2 | `dc09:4200090107` | 域内，成员即 edr1/2 |
| 4200090003 | csw1/2 | `dc09:4200090003` | 域内，无成员 |
| 4200090102 / 4200090103 | bds1/2 | `dc09:4200090102` / `...103` | fw / vpn |
| 4200090150 / 4200090151 | bds1/2 | `dc09:4200090150` / `...151` | lvs / i-lvs |
| 4200091009 / 1010 / 1011 / 1012 / 1073 / 1126 | csw1/2 | `dc09:42000910xx` | MDU 接入 |

补上 edr 后，`4200090107` 从"无成员"变成有两台成员，cbs↔edr 这条边两侧都有配置可解析——这是本批里**唯一双向可见**的 eBGP 边，可以用来验证 §3.2 的"两端各一行、按 `(local_ip, peer_addr)` 去重成一条边"。

`4200090003`（csw 的对端）这类**域内 AS 但本批次无成员**的情况仍然存在：节点要出现在图上（否则边悬空），但 `members[]` 为空、`l3_as` 里没有行——这是"节点是聚合视图"必须支持的形态。

### 10.2 `l3_session`

8 台共 **105 条** 会话行（cbs1 11 + cbs2 9 + bbs1 12 + bbs2 12 + csw1 16 + csw2 16 + bds1 13 + bds2 13 + cbs1 的 1 条 OSPF 接口 = 103 条 BGP + 1 条 OSPF）。下面按设备列出全部行，`attrs` 用紧凑 JSON 表示，省略的键即未配置。

**cbs1_dc09_m01（10.143.224.19，AS 4200090104）**

| session_id | local_ip | local_if | peer_addr | proto | admin_down | attrs |
|---|---|---|---|---|---|---|
| `dc09:10.143.224.19:Eth1/12:172.17.200.50` | 172.17.200.49 | Eth1/12 | 172.17.200.50 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":4200010000,"bfd":true,"policy_in":"rp_bj_to_dc09_in_new","policy_out":"rp_bj_to_dc09_out"}` |
| `dc09:10.143.224.19:Eth1/21:172.21.8.58` | 172.21.8.57 | Eth1/21 | 172.21.8.58 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":4200090107}` |
| `dc09:10.143.224.19:Po4000:172.21.40.54` | 172.21.40.53 | Po4000 | 172.21.40.54 | ibgp | 0 | `{"local_asn":4200090104,"remote_asn":4200090104,"remote_ip":"10.143.224.20","next_hop_self":true,"update_source":"port-channel4000"}` |
| `dc09:10.143.224.19:Eth1/49:172.21.40.57` | 172.21.40.58 | Eth1/49 | 172.21.40.57 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":4200090000,"bfd":true}` |
| `dc09:10.143.224.19:Eth1/50:172.21.40.65` | 172.21.40.66 | Eth1/50 | 172.21.40.65 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":4200090000,"bfd":true}` |
| `dc09:10.143.224.19:Vlan100:172.28.2.10` | 172.28.2.9 | Vlan100 | 172.28.2.10 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":45090,"bfd":true,"policy_in":"rp_qcloud_ccn1_in","policy_out":"rp_qcloud_ccn1_out"}` |
| `dc09:10.143.224.19:Vlan102:172.28.2.18` | 172.28.2.17 | Vlan102 | 172.28.2.18 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":45090,"bfd":true,"policy_in":"rp_qcloud_ccn2_in","policy_out":"rp_qcloud_ccn2_out"}` |
| `dc09:10.143.224.19:Vlan104:172.28.2.58` | 172.28.2.57 | Vlan104 | 172.28.2.58 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":45090,"bfd":true,"policy_in":"rp_qcloud_ccn3_in","policy_out":"rp_qcloud_ccn3_out"}` |
| `dc09:10.143.224.19:Vlan106:172.28.2.90` | 172.28.2.89 | Vlan106 | 172.28.2.90 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":45090,"bfd":true,"policy_in":"rp_qcloud_ccn4_in","policy_out":"rp_qcloud_ccn4_out"}` |
| `dc09:10.143.224.19:Vlan200:172.28.2.150` | 172.28.2.149 | Vlan200 | 172.28.2.150 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":137718,"bfd":true,"policy_in":"rp_huoshan_cen1_in","policy_out":"rp_huoshan_cen1_out"}` |
| `dc09:10.143.224.19:unknown:172.28.2.154` | | | 172.28.2.154 | ebgp | 1 | `{"local_asn":4200090104,"remote_asn":4200190104,"bfd":true}` |
| `dc09:10.143.224.19:Eth1/21:ospf` | 172.21.8.57 | Eth1/21 | | ospf | 0 | `{"area":"0.0.0.0","cost":30,"auth":"message-digest"}` |

最后两行是两个必须处理的形态：

- `172.28.2.154` 在 `show ip interface brief` 里**没有对应的本端接口**（该互联段已拆），`local_ip` / `local_if` 为空，`session_id` 用 `unknown` 占位。解析器不能因为接口查不到就丢弃这条 neighbor。
- `Eth1/21` 同时承载 eBGP（peer 172.21.8.58，AS 4200090107）和 OSPF area 0。同一接口产生两条不同 `proto` 的会话行，这是这 8 台里唯一的 OSPF 配置，`cost 30` 直接来自 `ip ospf cost 30`，不需要额外采集。

**cbs2_dc09_m01（10.143.224.20，AS 4200090104）**

| session_id | local_ip | local_if | peer_addr | proto | admin_down | attrs |
|---|---|---|---|---|---|---|
| `dc09:10.143.224.20:Eth1/21:172.21.8.62` | 172.21.8.61 | Eth1/21 | 172.21.8.62 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":4200090107,"bfd":true}` |
| `dc09:10.143.224.20:Po4000:172.21.40.53` | 172.21.40.54 | Po4000 | 172.21.40.53 | ibgp | 0 | `{"local_asn":4200090104,"remote_asn":4200090104,"remote_ip":"10.143.224.19","next_hop_self":true,"update_source":"port-channel4000"}` |
| `dc09:10.143.224.20:Eth1/49:172.21.40.61` | 172.21.40.62 | Eth1/49 | 172.21.40.61 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":4200090000,"bfd":true}` |
| `dc09:10.143.224.20:Eth1/50:172.21.40.69` | 172.21.40.70 | Eth1/50 | 172.21.40.69 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":4200090000,"bfd":true}` |
| `dc09:10.143.224.20:Vlan101:172.28.2.14` | 172.28.2.13 | Vlan101 | 172.28.2.14 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":45090,"bfd":true,"policy_in":"rp_qcloud_ccn1_in","policy_out":"rp_qcloud_ccn1_out"}` |
| `dc09:10.143.224.20:Vlan103:172.28.2.22` | 172.28.2.21 | Vlan103 | 172.28.2.22 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":45090,"bfd":true,"policy_in":"rp_qcloud_ccn2_in","policy_out":"rp_qcloud_ccn2_out"}` |
| `dc09:10.143.224.20:Vlan105:172.28.2.62` | 172.28.2.61 | Vlan105 | 172.28.2.62 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":45090,"bfd":true,"policy_in":"rp_qcloud_ccn3_in","policy_out":"rp_qcloud_ccn3_out"}` |
| `dc09:10.143.224.20:Vlan107:172.28.2.94` | 172.28.2.93 | Vlan107 | 172.28.2.94 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":45090,"bfd":true,"policy_in":"rp_qcloud_ccn4_in","policy_out":"rp_qcloud_ccn4_out"}` |
| `dc09:10.143.224.20:Eth1/4:172.28.2.161` | 172.28.2.162 | Eth1/4 | 172.28.2.161 | ebgp | 0 | `{"local_asn":4200090104,"remote_asn":64516,"policy_in":"rp_huawei_vgw-BJ_in","policy_out":"rp_huawei_vgw-BJ_out"}` |

cbs1 与 cbs2 **不是镜像**：cbs1 有总部 BJ（172.17.200.50）和火山云（172.28.2.150），cbs2 有华为云 vgw-BJ（172.28.2.161）。同 AS 两台成员的上行对端不同，图上 `dc09:4200090104` 到外部域的边不能按"一个 AS 一条边"折叠。另外 cbs2 的华为云会话**没有配 `bfd`**，而其余云会话都有。

**bbs1_dc09_m01（10.143.224.15，AS 4200090000）**

| session_id | local_ip | local_if | peer_addr | proto | admin_down | attrs |
|---|---|---|---|---|---|---|
| `dc09:10.143.224.15:Po4000:172.21.40.2` | 172.21.40.1 | Po4000 | 172.21.40.2 | ibgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090000,"remote_ip":"10.143.224.16","next_hop_self":true,"update_source":"port-channel4000"}` |
| `dc09:10.143.224.15:Eth1/29:172.21.40.6` | 172.21.40.5 | Eth1/29 | 172.21.40.6 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090101,"remote_ip":"10.143.224.23","bfd":true}` |
| `dc09:10.143.224.15:Eth1/30:172.21.40.10` | 172.21.40.9 | Eth1/30 | 172.21.40.10 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090101,"remote_ip":"10.143.224.24","bfd":true}` |
| `dc09:10.143.224.15:Eth1/31:172.21.40.14` | 172.21.40.13 | Eth1/31 | 172.21.40.14 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090011,"remote_ip":"10.143.224.17","bfd":true}` |
| `dc09:10.143.224.15:Eth1/32:172.21.40.18` | 172.21.40.17 | Eth1/32 | 172.21.40.18 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090011,"remote_ip":"10.143.224.18","bfd":true}` |
| `dc09:10.143.224.15:Eth1/27:172.21.40.58` | 172.21.40.57 | Eth1/27 | 172.21.40.58 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090104,"remote_ip":"10.143.224.19","bfd":true}` |
| `dc09:10.143.224.15:Eth1/28:172.21.40.62` | 172.21.40.61 | Eth1/28 | 172.21.40.62 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090104,"remote_ip":"10.143.224.20","bfd":true}` |
| `dc09:10.143.224.15:Eth1/5:172.28.2.25` | 172.28.2.26 | Eth1/5 | 172.28.2.25 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":65107,"bfd":true,"policy_in":"rp_dc09_to_dc07_in","policy_out":"rp_dc09_to_dc07_out"}` |
| `dc09:10.143.224.15:Eth1/6:172.28.2.49` | 172.28.2.50 | Eth1/6 | 172.28.2.49 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":65107,"bfd":true,"policy_in":"rp_dc09_to_dc07_in","policy_out":"rp_dc09_to_dc07_out"}` |
| `dc09:10.143.224.15:Eth1/7:172.28.2.114` | 172.28.2.113 | Eth1/7 | 172.28.2.114 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200050000,"bfd":true,"policy_in":"rp_dc09_to_dc05_in","policy_out":"rp_dc09_to_dc05_out"}` |
| `dc09:10.143.224.15:Eth1/8:172.28.2.134` | 172.28.2.133 | Eth1/8 | 172.28.2.134 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200050000,"bfd":true,"policy_in":"rp_dc09_to_dc05_in","policy_out":"rp_dc09_to_dc05_out"}` |

**bbs2_dc09_m01（10.143.224.16，AS 4200090000）**

| session_id | local_ip | local_if | peer_addr | proto | admin_down | attrs |
|---|---|---|---|---|---|---|
| `dc09:10.143.224.16:Po4000:172.21.40.1` | 172.21.40.2 | Po4000 | 172.21.40.1 | ibgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090000,"remote_ip":"10.143.224.15","next_hop_self":true,"update_source":"port-channel4000"}` |
| `dc09:10.143.224.16:Eth1/29:172.21.40.22` | 172.21.40.21 | Eth1/29 | 172.21.40.22 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090101,"remote_ip":"10.143.224.23","bfd":true}` |
| `dc09:10.143.224.16:Eth1/30:172.21.40.26` | 172.21.40.25 | Eth1/30 | 172.21.40.26 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090101,"remote_ip":"10.143.224.24","bfd":true}` |
| `dc09:10.143.224.16:Eth1/31:172.21.40.30` | 172.21.40.29 | Eth1/31 | 172.21.40.30 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090011,"remote_ip":"10.143.224.17","bfd":true}` |
| `dc09:10.143.224.16:Eth1/32:172.21.40.34` | 172.21.40.33 | Eth1/32 | 172.21.40.34 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090011,"remote_ip":"10.143.224.18","bfd":true}` |
| `dc09:10.143.224.16:Eth1/27:172.21.40.66` | 172.21.40.65 | Eth1/27 | 172.21.40.66 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090104,"remote_ip":"10.143.224.19","bfd":true}` |
| `dc09:10.143.224.16:Eth1/28:172.21.40.70` | 172.21.40.69 | Eth1/28 | 172.21.40.70 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200090104,"remote_ip":"10.143.224.20","bfd":true}` |
| `dc09:10.143.224.16:Eth1/5:172.28.2.29` | 172.28.2.30 | Eth1/5 | 172.28.2.29 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":65107,"bfd":true,"policy_in":"rp_dc09_to_dc07_in","policy_out":"rp_dc09_to_dc07_out"}` |
| `dc09:10.143.224.16:Eth1/6:172.28.2.53` | 172.28.2.54 | Eth1/6 | 172.28.2.53 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":65107,"bfd":true,"policy_in":"rp_dc09_to_dc07_in","policy_out":"rp_dc09_to_dc07_out"}` |
| `dc09:10.143.224.16:Eth1/7:172.28.2.118` | 172.28.2.117 | Eth1/7 | 172.28.2.118 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200050000,"bfd":true,"policy_in":"rp_dc09_to_dc05_in","policy_out":"rp_dc09_to_dc05_out"}` |
| `dc09:10.143.224.16:Eth1/8:172.28.2.138` | 172.28.2.137 | Eth1/8 | 172.28.2.138 | ebgp | 0 | `{"local_asn":4200090000,"remote_asn":4200050000,"bfd":true,"policy_in":"rp_dc09_to_dc05_in","policy_out":"rp_dc09_to_dc05_out"}` |

bbs1 / bbs2 是严格镜像的 12 条。两台各有 4 个 `admin-down` 或 `link-down` 的接口（bbs1 的 Eth1/1、Eth1/2、Eth1/25、Eth1/26），这些接口有 IP 但**配置里没有对应 neighbor**，按 §3.2 规则不产生 `l3_session`、不画边。这正是"接口有 IP 不等于有会话"的实例。

**bds1_dc09_m01（10.143.224.23，AS 4200090101）**

| session_id | local_ip | local_if | peer_addr | proto | admin_down | attrs |
|---|---|---|---|---|---|---|
| `dc09:10.143.224.23:Po4000:172.21.40.38` | 172.21.40.37 | Po4000 | 172.21.40.38 | ibgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090101,"remote_ip":"10.143.224.24","next_hop_self":true,"update_source":"port-channel4000"}` |
| `dc09:10.143.224.23:Eth1/53:172.21.40.5` | 172.21.40.6 | Eth1/53 | 172.21.40.5 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090000,"remote_ip":"10.143.224.15","bfd":true,"policy_out":"rm_bbs_out"}` |
| `dc09:10.143.224.23:Eth1/54:172.21.40.21` | 172.21.40.22 | Eth1/54 | 172.21.40.21 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090000,"remote_ip":"10.143.224.16","bfd":true,"policy_out":"rm_bbs_out"}` |
| `dc09:10.143.224.23:Eth1/11:10.143.0.2` | 10.143.0.1 | Eth1/11 | 10.143.0.2 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090150,"bfd":true,"policy_in":"rm_lvs_in","policy_out":"rm_lvs_out"}` |
| `dc09:10.143.224.23:Eth1/12:10.143.0.10` | 10.143.0.9 | Eth1/12 | 10.143.0.10 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090150,"bfd":true,"policy_in":"rm_lvs_in","policy_out":"rm_lvs_out"}` |
| `dc09:10.143.224.23:Eth1/13:10.143.0.18` | 10.143.0.17 | Eth1/13 | 10.143.0.18 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090150,"bfd":true,"policy_in":"rm_lvs_in","policy_out":"rm_lvs_out"}` |
| `dc09:10.143.224.23:Eth1/14:10.143.16.2` | 10.143.16.1 | Eth1/14 | 10.143.16.2 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090151,"bfd":true}` |
| `dc09:10.143.224.23:Eth1/15:10.143.16.10` | 10.143.16.9 | Eth1/15 | 10.143.16.10 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090151}` |
| `dc09:10.143.224.23:Eth1/16:10.143.16.18` | 10.143.16.17 | Eth1/16 | 10.143.16.18 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090151}` |
| `dc09:10.143.224.23:Eth1/21:10.143.64.2` | 10.143.64.1 | Eth1/21 | 10.143.64.2 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090102,"bfd":true}` |
| `dc09:10.143.224.23:Eth1/22:10.143.64.10` | 10.143.64.9 | Eth1/22 | 10.143.64.10 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090102,"bfd":true}` |
| `dc09:10.143.224.23:Eth1/31:10.143.96.6` | 10.143.96.5 | Eth1/31 | 10.143.96.6 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090103,"bfd":true}` |
| `dc09:10.143.224.23:Eth1/32:10.143.96.22` | 10.143.96.21 | Eth1/32 | 10.143.96.22 | ebgp | 0 | `{"local_asn":4200090101,"remote_asn":4200090103,"bfd":true}` |

bds1 的 `10.143.16.10` / `10.143.16.18` 两条 i-lvs 会话**没有 `bfd`**，而同组的 `10.143.16.2` 有；bds2 对应的三条全部有 `bfd`。这类同 AS 内的细微差异正是 `policy_diff` 之外还需要按设备展开查看的原因。

**bds2_dc09_m01（10.143.224.24，AS 4200090101）** 结构与 bds1 相同，13 条，地址差异：iBGP 对 `172.21.40.37`（local 172.21.40.38）；对 bbs 为 `172.21.40.9` / `172.21.40.25`；lvs 为 `10.143.0.6/.14/.22`；i-lvs 为 `10.143.16.6/.14/.22`；fw 为 `10.143.64.6/.14`；vpn 为 `10.143.96.14/.30`。三条 i-lvs 会话均带 `bfd`。

**csw1_dc09_m01（10.143.224.17，AS 4200090011）**

| session_id | local_ip | local_if | peer_addr | proto | admin_down | attrs |
|---|---|---|---|---|---|---|
| `dc09:10.143.224.17:Eth1/31:172.21.40.13` | 172.21.40.14 | Eth1/31 | 172.21.40.13 | ebgp | 0 | `{"local_asn":4200090011,"remote_asn":4200090000,"remote_ip":"10.143.224.15","bfd":true}` |
| `dc09:10.143.224.17:Eth1/32:172.21.40.29` | 172.21.40.30 | Eth1/32 | 172.21.40.29 | ebgp | 0 | `{"local_asn":4200090011,"remote_asn":4200090000,"remote_ip":"10.143.224.16","bfd":true}` |
| `dc09:10.143.224.17:Eth1/34:172.21.40.42` | 172.21.40.41 | Eth1/34 | 172.21.40.42 | ebgp | 0 | `{"local_asn":4200090011,"remote_asn":4200090003,"bfd":true}` |
| `dc09:10.143.224.17:Po67:172.21.48.130` | 172.21.48.129 | Po67 | 172.21.48.130 | ebgp | 0 | `{"local_asn":4200090011,"remote_asn":4200091009,"bfd":true}` |
| `dc09:10.143.224.17:Po68:172.21.48.134` | 172.21.48.133 | Po68 | 172.21.48.134 | ebgp | 0 | `{"local_asn":4200090011,"remote_asn":4200091009,"bfd":true}` |
| `dc09:10.143.224.17:Po69:172.21.48.146` | 172.21.48.145 | Po69 | 172.21.48.146 | ebgp | 0 | `{"local_asn":4200090011,"remote_asn":4200091010,"bfd":true}` |
| `dc09:10.143.224.17:Po70:172.21.48.150` | 172.21.48.149 | Po70 | 172.21.48.150 | ebgp | 0 | `{"local_asn":4200090011,"remote_asn":4200091010,"bfd":true}` |
| `dc09:10.143.224.17:Po71:172.21.48.162` | 172.21.48.161 | Po71 | 172.21.48.162 | ebgp | 1 | `{"local_asn":4200090011,"remote_asn":4200091011,"bfd":true}` |
| `dc09:10.143.224.17:Po72:172.21.48.166` | 172.21.48.165 | Po72 | 172.21.48.166 | ebgp | 1 | `{"local_asn":4200090011,"remote_asn":4200091011,"bfd":true}` |
| `dc09:10.143.224.17:Po73:172.21.48.178` | 172.21.48.177 | Po73 | 172.21.48.178 | ebgp | 1 | `{"local_asn":4200090011,"remote_asn":4200091012,"bfd":true}` |
| `dc09:10.143.224.17:Po74:172.21.48.182` | 172.21.48.181 | Po74 | 172.21.48.182 | ebgp | 1 | `{"local_asn":4200090011,"remote_asn":4200091012,"bfd":true}` |
| `dc09:10.143.224.17:Po53:172.21.52.130` | 172.21.52.129 | Po53 | 172.21.52.130 | ebgp | 1 | `{"local_asn":4200090011,"remote_asn":4200091073,"bfd":true}` |
| `dc09:10.143.224.17:Po54:172.21.52.134` | 172.21.52.133 | Po54 | 172.21.52.134 | ebgp | 1 | `{"local_asn":4200090011,"remote_asn":4200091073,"bfd":true}` |
| `dc09:10.143.224.17:Po601:172.21.55.210` | 172.21.55.209 | Po601 | 172.21.55.210 | ebgp | 0 | `{"local_asn":4200090011,"remote_asn":4200091126,"bfd":true}` |
| `dc09:10.143.224.17:Po602:172.21.55.214` | 172.21.55.213 | Po602 | 172.21.55.214 | ebgp | 0 | `{"local_asn":4200090011,"remote_asn":4200091126,"bfd":true}` |

**csw2_dc09_m01（10.143.224.18，AS 4200090011）** 同构 15 条，对端地址为 csw1 的 +8（`172.21.40.17` / `.33`、`172.21.40.46`、`172.21.48.138/.142/.154/.158/.170/.174/.186/.190`、`172.21.52.138/.142`、`172.21.55.218/.222`），`admin_down` 分布一致。

csw 有两个结构性特点：

1. **csw1 与 csw2 之间没有 iBGP 会话**。cbs / bbs / bds 三对都有 `Po4000` 互联的 iBGP，csw 这一对没有——配置里既无 `Po4000` 接口也无同 AS neighbor。同一个 `group_key` 内部不连通，图上不能默认画成员间连线。
2. **6 条 `admin_down=1`**（AS 4200091011 两条、4200091012 两条、4200091073 两条，csw2 同样 6 条）。这些 MDU 节点仍要出现在图上，边按 `down` 样式渲染，不能过滤掉——否则看不出"配置里有、但被停用"。

**edr1_dc09_m01（172.21.32.14，AS 4200090107，cisco_ios）**

| session_id | local_ip | local_if | peer_addr | proto | admin_down | attrs |
|---|---|---|---|---|---|---|
| `dc09:172.21.32.14:Gi0/1:172.21.8.57` | 172.21.8.58 | GigabitEthernet0/1 | 172.21.8.57 | ebgp | 0 | `{"local_asn":4200090107,"remote_asn":4200090104,"remote_ip":"10.143.224.19","bfd":true,"timers":"1 3","if_desc":"bds1.net.dc03::eth1/39::L3"}` |
| `dc09:172.21.32.14:Gi0/1:ospf` | 172.21.8.58 | GigabitEthernet0/1 | | ospf | 0 | `{"area":"0","cost":30,"auth":"message-digest","ospf_rid":"172.21.0.9","bfd":true,"redistribute":"static"}` |
| `dc09:172.21.32.14:Gi0/0:ospf` | 172.21.8.65 | GigabitEthernet0/0 | | ospf | 0 | `{"area":"0","cost":1,"auth":"message-digest","ospf_rid":"172.21.0.9","remote_ip":"172.21.32.15","redistribute":"static"}` |

**edr2_dc09_m01（172.21.32.15，AS 4200090107，cisco_ios）**

| session_id | local_ip | local_if | peer_addr | proto | admin_down | attrs |
|---|---|---|---|---|---|---|
| `dc09:172.21.32.15:Gi0/1:172.21.8.61` | 172.21.8.62 | GigabitEthernet0/1 | 172.21.8.61 | ebgp | 0 | `{"local_asn":4200090107,"remote_asn":4200090104,"remote_ip":"10.143.224.20","bfd":true,"timers":"1 3"}` |
| `dc09:172.21.32.15:Gi0/1:ospf` | 172.21.8.62 | GigabitEthernet0/1 | | ospf | 0 | `{"area":"0","cost":30,"auth":"message-digest","ospf_rid":"172.21.0.10","bfd":true,"redistribute":"static"}` |
| `dc09:172.21.32.15:Gi0/0:ospf` | 172.21.8.66 | GigabitEthernet0/0 | | ospf | 0 | `{"area":"0","cost":1,"auth":"message-digest","ospf_rid":"172.21.0.10","remote_ip":"172.21.32.14","redistribute":"static"}` |

edr 带来五个 NX-OS 八台覆盖不到的形态：

1. **边两侧都有配置**。cbs1 的 `172.21.8.58` 与 edr1 的 `172.21.8.57` 是同一条边的两行，按 `(local_ip, peer_addr)` 互为镜像，去重后图上一条边。其余外部域（云厂商、dc07、dc05）都只有单侧。
2. **同一接口同时跑 eBGP + OSPF，两端都是**。cbs1 的 Eth1/21 和 edr1 的 Gi0/1 都在 area 0、cost 都是 30。cbs↔edr 之间因此有两条不同 `proto` 的边。
3. **OSPF router-id 与 BGP router-id 不同**（见 §10.1），存进 `attrs.ospf_rid`。
4. **成员间用 OSPF 而不是 iBGP 互联**。edr1 Gi0/0（172.21.8.65）↔ edr2 Gi0/0（172.21.8.66），cost 1，area 0，**没有** iBGP neighbor。对比：cbs/bbs/bds 用 Po4000 iBGP，csw 两台之间什么都没有。同一个 `group_key` 内部的连通方式有三种形态，节点渲染不能假设任何一种。
5. **接口 description 是陈旧的**。edr1 Gi0/1 写着 `bds1.net.dc03::eth1/39::L3`，但 BGP 配置和实际对端都是 cbs1（AS 4200090104）。`attrs.if_desc` 只作展示，**不能**用来做 `remote_ip` 反查——按 §3.2 的 `resolve_level`，这里应取 `gates` 或 `arp` 级别的结果，`alias` 级别在这个例子里会给出错误答案。

**静态路由与 OSPF 重分发**。两台都配了 `redistribute static metric-type 1 subnets route-map redisbute-ospf`，把部分静态路由注入 OSPF。按 §3.2 规则静态路由本身不产生会话，但重分发动作记在 OSPF 会话的 `attrs.redistribute` 上。注意 route-map 名在配置里拼写为 `redisbute-ospf`（少了字母 t），**原样保留**，不要在解析时"纠正"成 `redistribute-ospf`，否则与设备上的实际配置对不上。

### 10.3 `l3_policy`

这 10 台里被 neighbor / redistribute 引用到的 route-map 如下（csw 两台一个都没有；edr 的 `redisbute-ospf` 挂在重分发上而不是 neighbor 上）。下面是实际展开结果的样本（`show route-map` + `show ip prefix-list`）。

**cbs1 `rp_qcloud_ccn2_out`** —— 先拒默认路由，再放行全局清单并 prepend 自己三次：

| ip | policy_name | seq | action | unresolved | attrs |
|---|---|---|---|---|---|
| 10.143.224.19 | rp_qcloud_ccn2_out | 10 | deny | 0 | `{"match_prefixes":[{"cidr":"0.0.0.0/0"}]}` |
| 10.143.224.19 | rp_qcloud_ccn2_out | 20 | permit | 0 | `{"match_prefixes":[{"cidr":"172.17.0.0/16"},...56 条...],"set_prepend":[4200090104,4200090104,4200090104]}` |

**cbs1 `rp_qcloud_ccn2_in`** —— 只放行云侧清单，并把对端 AS prepend 三次压低优先级：

| ip | policy_name | seq | action | unresolved | attrs |
|---|---|---|---|---|---|
| 10.143.224.19 | rp_qcloud_ccn2_in | 10 | permit | 0 | `{"match_prefixes":[{"cidr":"10.18.0.0/18"},{"cidr":"10.18.128.0/18"},{"cidr":"10.18.64.0/18"},{"cidr":"10.27.0.0/16"},{"cidr":"10.49.48.0/20"},{"cidr":"10.2.0.0/16"},{"cidr":"10.18.192.0/18"},{"cidr":"10.20.0.0/16","le":20},{"cidr":"10.50.0.0/16","le":20},{"cidr":"10.19.0.0/16","le":18},{"cidr":"172.31.0.0/16"}],"set_prepend":[45090,45090,45090]}` |

注意 `pl_qcloud_ccn2` 里是 `10.19.0.0/16 le 18`——这是一条**带掩码范围的匹配**，覆盖 `/16` 到 `/18`，所以前缀本身是否存在与匹配规则是两件事。`{cidr, ge, le}` 三元组必须完整保留，不能简化成单个 CIDR。

**bbs1 `rp_dc09_to_dc07_in`** —— 对默认路由 prepend 自己五次（压低 dc07 来的默认路由），其余按全局清单放行：

| ip | policy_name | seq | action | unresolved | attrs |
|---|---|---|---|---|---|
| 10.143.224.15 | rp_dc09_to_dc07_in | 10 | permit | 0 | `{"match_prefixes":[{"cidr":"0.0.0.0/0"}],"set_prepend":[4200090000,4200090000,4200090000,4200090000,4200090000]}` |
| 10.143.224.15 | rp_dc09_to_dc07_in | 20 | permit | 0 | `{"match_prefixes":[...pl_global 56 条...]}` |

`rp_dc09_to_dc05_in` 内容与之完全相同（同样的 5 次 prepend），`rp_dc09_to_dc07_out` / `rp_dc09_to_dc05_out` 则是两条 permit 无 set。bbs1 与 bbs2 的这四个 route-map 逐条一致，`policy_diff` 为空。

**bds1 `rm_bbs_out`** —— 这是唯一带**显式兜底 deny** 的策略：

| ip | policy_name | seq | action | unresolved | attrs |
|---|---|---|---|---|---|
| 10.143.224.23 | rm_bbs_out | 10 | permit | 0 | `{"match_prefixes":[...acl_bbs_out...]}` |
| 10.143.224.23 | rm_bbs_out | 1000 | deny | 0 | `{}` |

seq 1000 没有任何 match 子句，等于"其余全拒"。它与隐式拒绝的区别在于：隐式拒绝是解析器补出来的推论，这条是配置里写明的。前端应当区分显示，`attrs` 为 `{}` 正好表达"无匹配条件"。

**bds1 `rm_lvs_in` / `rm_lvs_out`** —— 反向结构，先 deny 特定清单再全放行：

| ip | policy_name | seq | action | unresolved | attrs |
|---|---|---|---|---|---|
| 10.143.224.23 | rm_lvs_in | 10 | deny | 0 | `{"match_prefixes":[...acl_lvs_in...]}` |
| 10.143.224.23 | rm_lvs_in | 1000 | permit | 0 | `{}` |
| 10.143.224.23 | rm_lvs_out | 10 | deny | 0 | `{"match_prefixes":[{"cidr":"0.0.0.0/0"}]}` |
| 10.143.224.23 | rm_lvs_out | 30000 | permit | 0 | `{}` |

`rm_lvs_out` 的 seq 跨度到 30000，说明 `seq` 不能假设连续或小范围，用 INT 存、按值排序。

**csw1 / csw2 完全没有 route-map**。16 条会话全部无 `policy_in` / `policy_out`，即全放行。`l3_policy` 里这两台没有任何行——这是正常状态，不是解析失败。

**edr1 / edr2 的 route-map 是另一种形态**。cisco_ios 上 route-map 用**标准 ACL** 匹配，不是 prefix-list：

| ip | policy_name | seq | action | unresolved | attrs |
|---|---|---|---|---|---|
| 172.21.32.14 | redisbute-ospf | 10 | permit | 0 | `{"match_acl":"route-map-ospf","match_prefixes":[{"cidr":"9.234.1.0/24"},{"cidr":"9.234.101.0/24"}],"attached_to":"ospf_redistribute_static"}` |
| 172.21.32.15 | redisbute-ospf | 10 | permit | 0 | `{"match_acl":"route-map-ospf","match_prefixes":[{"cidr":"9.234.1.0/24"},{"cidr":"9.234.101.0/24"},{"cidr":"9.234.56.11/32"}],"attached_to":"ospf_redistribute_static"}` |

两点要注意：

1. **ACL 通配符掩码要转成 CIDR**。`access-list 1 permit 9.234.1.0 0.0.0.255` 的 `0.0.0.255` 是反掩码，取反得 `/24`；裸写 `permit 9.234.56.11` 没有掩码，默认 `/32`。解析器对 NX-OS 读 prefix-list、对 IOS 读 ACL，产物都归一到 `match_prefixes`，上层策略推导不区分来源。但原始 ACL 名保留在 `match_acl` 里，便于回溯。
2. **这不是 BGP 策略，是重分发策略**。`attached_to` 标明它挂在 `redistribute static` 上而不是 neighbor 上，渲染边标签时不能当成 `policy_in` / `policy_out`。edr 上另外三个 route-map（`unipay-produce` / `unipay-test` / `BOC`）用 `match interface` 做 NAT 选路，与 L3 拓扑无关，**不入 `l3_policy`**——解析器按"是否被 neighbor 或 redistribute 引用"过滤，而不是把配置里所有 route-map 都收进来。

### 10.4 节点聚合结果

把 `l3_as` 按 `group_key` 聚合、`l3_session` 按 AS 对折叠后，这 10 台在 dc09 图上产生 5 个内部节点：

| group_key | name（富化） | members | 上行 | 下行 | 成员间互联 |
|---|---|---|---|---|---|
| `dc09:4200090104` | cbs | cbs1 / cbs2 | 腾讯云 ×4、火山云、华为云、总部 BJ、4200190104（down） | bbs ×4、edr ×2（ebgp）+ ×2（ospf） | iBGP Po4000 |
| `dc09:4200090000` | bbs | bbs1 / bbs2 | cbs ×4、dc07 ×4、dc05 ×4 | bds ×4、csw ×4 | iBGP Po4000 |
| `dc09:4200090101` | bds | bds1 / bds2 | bbs ×4 | lvs ×6、i-lvs ×6、fw ×4、vpn ×4 | iBGP Po4000 |
| `dc09:4200090011` | csw | csw1 / csw2 | bbs ×4、4200090003 ×2 | MDU 6 组共 24 条（其中 12 条 admin_down） | **无** |
| `dc09:4200090107` | edr | edr1 / edr2 | cbs ×2（ebgp）+ ×2（ospf） | 静态路由（不产生会话） | **OSPF，非 iBGP** |

"×N" 是 `links` 字段——同一对 AS 之间的会话行数。例如 bbs↔cbs 之间有 4 条物理会话（bbs1-cbs1、bbs1-cbs2、bbs2-cbs1、bbs2-cbs2），折叠成图上 1 条边、`links=4`。

cbs↔edr 之间的 2 条 eBGP 是**双侧都采到的同一批边**：cbs1 的 `Eth1/21 → 172.21.8.58` 与 edr1 的 `Gi0/1 → 172.21.8.57` 是同一条，cbs2 与 edr2 同理。折叠时按 §3.2 的 `(local_ip, peer_addr)` 互查去重，`links=2` 而不是 4。这是本批唯一能验证去重规则的数据。

最后一列说明：**同一个节点内部的成员互联有三种形态**（iBGP / OSPF / 无），节点渲染不能假设任何一种。

层级（`layer_no`）由规则表给出，与本批数据无关，按既有划分：cbs 在出口层，bbs 在骨干层，bds 在承载层，csw 在汇聚层，edr 与 cbs 同层（都是边界）。

### 10.5 `GET /api/l3/domains/dc09` 响应片段

把 §10.1–10.4 装配成接口响应，前端直接渲染。只列与这 8 台相关的部分。

```json
{
  "domain": { "key": "dc09", "label": "dc09 · eBGP", "metric": "bgp", "config_ts": "1765785600" },
  "nodes": [
    { "group_key": "dc09:4200090104", "asn": "4200090104", "name": "cbs", "sub": "AS4200090104 · 云互联出口",
      "kind": "border", "layer_no": 1, "sort": 2, "external": false,
      "members": [
        { "sysname": "cbs1_dc09_m01", "ip": "10.143.224.19", "rid": "172.21.32.10" },
        { "sysname": "cbs2_dc09_m01", "ip": "10.143.224.20", "rid": "172.21.32.11" }
      ] },
    { "group_key": "dc09:4200090000", "asn": "4200090000", "name": "bbs", "sub": "AS4200090000 · 骨干 / 分流",
      "kind": "backbone", "layer_no": 2, "sort": 5, "external": false,
      "members": [
        { "sysname": "bbs1_dc09_m01", "ip": "10.143.224.15", "rid": "172.21.32.3" },
        { "sysname": "bbs2_dc09_m01", "ip": "10.143.224.16", "rid": "172.21.32.4" }
      ] },
    { "group_key": "dc09:4200090101", "asn": "4200090101", "name": "bds", "sub": "AS4200090101 · 承载",
      "kind": "backbone", "layer_no": 3, "sort": 1, "external": false,
      "members": [
        { "sysname": "bds1_dc09_m01", "ip": "10.143.224.23", "rid": "172.21.32.5" },
        { "sysname": "bds2_dc09_m01", "ip": "10.143.224.24", "rid": "172.21.32.6" }
      ] },
    { "group_key": "dc09:4200090011", "asn": "4200090011", "name": "csw", "sub": "AS4200090011 · 汇聚",
      "kind": "backbone", "layer_no": 4, "sort": 1, "external": false,
      "members": [
        { "sysname": "csw1_dc09_m01", "ip": "10.143.224.17", "rid": "172.21.32.21" },
        { "sysname": "csw2_dc09_m01", "ip": "10.143.224.18", "rid": "172.21.32.22" }
      ] },
    { "group_key": "dc09:peer:45090", "asn": "45090", "name": "腾讯云 CCN", "sub": "AS45090",
      "kind": "external", "layer_no": 0, "sort": 2, "external": true, "members": [] },
    { "group_key": "dc09:4200090107", "asn": "4200090107", "name": "edr", "sub": "AS4200090107 · 专线边界",
      "kind": "border", "layer_no": 1, "sort": 3, "external": false,
      "internal_link": "ospf", "members": [
        { "sysname": "edr1_dc09_m01", "ip": "172.21.32.14", "rid": "172.21.32.14" },
        { "sysname": "edr2_dc09_m01", "ip": "172.21.32.15", "rid": "172.21.32.15" }
      ] },
    { "group_key": "dc09:4200090003", "asn": "4200090003", "name": null, "sub": null,
      "kind": null, "layer_no": 4, "sort": null, "external": false,
      "alias_missing": true, "members": [] }
  ],
  "sessions": [
    { "id": "dc09:bbs-cbs", "a": "dc09:4200090000", "b": "dc09:4200090104",
      "proto": "ebgp", "links": 4, "admin_down": false,
      "attrs": { "bfd": true } },
    { "id": "dc09:cbs-qcloud", "a": "dc09:4200090104", "b": "dc09:peer:45090",
      "proto": "ebgp", "links": 8, "admin_down": false,
      "attrs": { "bfd": true, "policy_in": "rp_qcloud_ccn1_in", "policy_out": "rp_qcloud_ccn1_out",
                 "policy_diff": false } },
    { "id": "dc09:cbs-huoshan", "a": "dc09:4200090104", "b": "dc09:peer:137718",
      "proto": "ebgp", "links": 1, "admin_down": false,
      "attrs": { "bfd": true, "policy_in": "rp_huoshan_cen1_in", "policy_out": "rp_huoshan_cen1_out",
                 "only_members": ["cbs1_dc09_m01"] } },
    { "id": "dc09:cbs-huawei", "a": "dc09:4200090104", "b": "dc09:peer:64516",
      "proto": "ebgp", "links": 1, "admin_down": false,
      "attrs": { "policy_in": "rp_huawei_vgw-BJ_in", "policy_out": "rp_huawei_vgw-BJ_out",
                 "only_members": ["cbs2_dc09_m01"] } },
    { "id": "dc09:cbs-dead", "a": "dc09:4200090104", "b": "dc09:peer:4200190104",
      "proto": "ebgp", "links": 1, "admin_down": true,
      "attrs": { "bfd": true, "no_local_if": true } },
    { "id": "dc09:cbs-edr", "a": "dc09:4200090104", "b": "dc09:4200090107",
      "proto": "ebgp", "links": 2, "admin_down": false,
      "attrs": { "bfd": true, "timers": "1 3", "both_sides": true } },
    { "id": "dc09:cbs-edr-ospf", "a": "dc09:4200090104", "b": "dc09:4200090107",
      "proto": "ospf", "links": 2, "admin_down": false,
      "attrs": { "area": "0", "cost": 30, "auth": "message-digest", "both_sides": true } },
    { "id": "dc09:bbs-dc07", "a": "dc09:4200090000", "b": "dc09:peer:65107",
      "proto": "ebgp", "links": 4, "admin_down": false,
      "attrs": { "bfd": true, "policy_in": "rp_dc09_to_dc07_in", "policy_out": "rp_dc09_to_dc07_out",
                 "prepend_in": 5, "policy_diff": false } },
    { "id": "dc09:bbs-dc05", "a": "dc09:4200090000", "b": "dc09:peer:4200050000",
      "proto": "ebgp", "links": 4, "admin_down": false,
      "attrs": { "bfd": true, "policy_in": "rp_dc09_to_dc05_in", "policy_out": "rp_dc09_to_dc05_out",
                 "prepend_in": 5, "policy_diff": false } },
    { "id": "dc09:bbs-bds", "a": "dc09:4200090000", "b": "dc09:4200090101",
      "proto": "ebgp", "links": 4, "admin_down": false,
      "attrs": { "bfd": true, "policy_out": "rm_bbs_out" } },
    { "id": "dc09:bbs-csw", "a": "dc09:4200090000", "b": "dc09:4200090011",
      "proto": "ebgp", "links": 4, "admin_down": false, "attrs": { "bfd": true } },
    { "id": "dc09:bds-lvs", "a": "dc09:4200090101", "b": "dc09:4200090150",
      "proto": "ebgp", "links": 6, "admin_down": false,
      "attrs": { "bfd": true, "policy_in": "rm_lvs_in", "policy_out": "rm_lvs_out" } },
    { "id": "dc09:bds-ilvs", "a": "dc09:4200090101", "b": "dc09:4200090151",
      "proto": "ebgp", "links": 6, "admin_down": false,
      "attrs": { "bfd_partial": true } },
    { "id": "dc09:csw-1011", "a": "dc09:4200090011", "b": "dc09:4200091011",
      "proto": "ebgp", "links": 4, "admin_down": true, "attrs": { "bfd": true } },
    { "id": "dc09:csw-4200090003", "a": "dc09:4200090011", "b": "dc09:4200090003",
      "proto": "ebgp", "links": 2, "admin_down": false, "attrs": {} }
  ]
}
```

`sessions[].attrs` 里出现了四个**聚合阶段才产生**的键，它们不在 `l3_session` 表里：

| 键 | 含义 | 为什么需要 |
|---|---|---|
| `only_members` | 这条边只有部分成员配了 | cbs1 有火山云、cbs2 有华为云，折叠后必须说明是谁的 |
| `bfd_partial` | 成员间 bfd 配置不一致 | bds1 的三条 i-lvs 会话只有一条带 bfd |
| `policy_diff` | 同 AS 成员的同名 route-map 内容不一致 | 本批数据全部一致，所以是 `false` |
| `both_sides` | 这条边两端设备都采到了配置 | cbs↔edr 是本批唯一双侧可见的边，可用于核对去重 |

节点上的 `internal_link` 同理是聚合产物，取值 `ibgp` / `ospf` / `none`：

- cbs / bbs / bds → `ibgp`（Po4000）
- edr → `ospf`（Gi0/0 互联，172.21.8.65 ↔ .66，cost 1）
- csw → `none`

成员间会话（无论 iBGP 还是 OSPF）**不作为图上的边输出**，只折进 `internal_link` 和节点弹窗，否则节点自己会连自己。

两个 `alias_missing: true` 的节点（`4200090003`、腾讯云等外部 AS 之外）是**只在别人的 neighbor 配置里出现过的 AS**：`4200090003` 是 csw 的对端，本批没采到它的成员设备，所以 `members` 为空、富化字段全 null。前端按 `alias_missing` 渲染成浅色待补节点，而不是报错或隐藏。注意 `4200090107`（edr）在本轮之前也是这个状态——补采两台设备后它才变成完整节点，这正是增量补采应有的表现。

### 10.6 demo 页面如何使用这批数据

页面：`chen_vue/src/view/pages/demo/test2.vue`（Vue 2.7.16 + webpack 4，手写 SVG，无 `?.` / `??`）。

当前 mock 的 `DC09_NODES` / `DC09_SESSIONS` 是人工编的占位数据，与本节实配有四处对不上，接入时需要同步改：

| mock 现状 | 实配 | 处理 |
|---|---|---|
| cbs 节点 `members` 只列 1 台 | cbs1 + cbs2，rid 分别 172.21.32.10 / .11 | 补全 members，弹窗里能看到两台 |
| `dc09:cbs-qcloud` 的 `links: 4` | 实为 8（cbs1 四条 + cbs2 四条） | 改为 8 |
| 没有华为云 `dc09:peer:64516` 节点 | cbs2 有 `rp_huawei_vgw-BJ` 会话 | 新增外部节点与边 |
| `session()` 规范化函数把 `cost` / `policy_in` 等做成平铺字段 | 后端改为 `attrs` 透传 | 改 `session()` 为保留 `attrs` 对象 |

`session()` 规范化函数要跟着 §2.7 的列 / JSON 划分改：

```js
function session (o) {
  return {
    id: o.id,
    a: o.a,
    b: o.b,
    proto: o.proto,
    links: typeof o.links === 'number' ? o.links : null,
    admin_down: !!o.admin_down,
    // attrs 原样透传，键缺失即未配置/未采集，不补默认值
    attrs: o.attrs || {}
  }
}
```

模板里读 `attrs` 必须显式判断，不能用可选链：

```html
<span v-if="s.attrs.bfd" class="tag-bfd">BFD</span>
<span v-if="s.attrs.bfd_partial" class="tag-warn">BFD 部分启用</span>
<span v-if="s.attrs.policy_out">出向 {{ s.attrs.policy_out }}</span>
<span v-if="s.attrs.prepend_in">入向 prepend ×{{ s.attrs.prepend_in }}</span>
<span v-if="s.attrs.only_members">仅 {{ s.attrs.only_members.join(' / ') }}</span>
```

**这批数据在页面上能看到的效果**（全部来自配置，不含路由）：

1. **4 个内部节点各含 2 台成员**，点击节点弹窗列出 `sysname` / `ip` / `rid` 两行——验证"节点是 `group_key` 聚合视图"。
2. **cbs 到外部域的边不对称**：火山云边标"仅 cbs1_dc09_m01"、华为云边标"仅 cbs2_dc09_m01"。如果按"一个 AS 一条边"折叠就会丢掉这个信息。
3. **csw 下方 6 组 MDU 中有 3 组整体置灰**（AS 4200091011 / 4200091012 / 4200091073，共 12 条 `admin_down`），边用虚线 + down 样式。
4. **csw 节点带"成员间无 iBGP"标记**，另外三个节点没有——这是配置里真实存在的结构差异。
5. **bds↔i-lvs 边带"BFD 部分启用"告警标**，来自 bds1 的三条会话中只有一条配了 bfd。
6. **bbs 到 dc07 / dc05 的边标"入向 prepend ×5"**，解释了为什么这两个方向来的默认路由优先级低。
7. **csw 的边上没有任何策略标签**，因为这两台确实没有 route-map——空值不渲染成"无策略"文字，直接不显示标签。
8. **cbs↔edr 之间画两条边**，一条 eBGP、一条 OSPF，同一对节点、不同 `proto`。渲染时要按 `proto` 分色并做弧度偏移，否则两条边会重叠在一起看不出来。
9. **edr 节点标"成员间 OSPF"**，与 cbs/bbs/bds 的"iBGP"、csw 的"无"形成三种取值。`internal_link` 是枚举不是布尔。
10. **`4200090003` 渲染成浅色待补节点**（`alias_missing: true`、`members: []`），挂在 csw 下方。点开只能看到 AS 号，没有成员——提示该补采。edr 在本轮补采前也是这个样子。

另外两处**不渲染**的内容，但需要在实现时留意：

- edr 的三个 NAT route-map（`unipay-produce` / `unipay-test` / `BOC`）不入 `l3_policy`，页面上看不到。按"被 neighbor 或 redistribute 引用"过滤。
- edr1 Gi0/1 的 description 写着 `bds1.net.dc03::eth1/39::L3`，但实际对端是 cbs1。这是 §6 里 `resolve_level` 必须把 `alias` 排在 `gates` / `arp` 之后的直接证据：按别名反查会把这条边画到 dc03 的 bds1 上，整个 dc09 出口结构就错了。页面上该字段只在弹窗里以原文展示，并标注"接口描述（可能过期）"。

验证顺序：先用这 10 台把节点聚合、边折叠、双侧去重、`admin_down` 渲染、成员差异标记跑通，确认拓扑结构正确后，再接 `l3_route` 做路由起源与传递路径。
