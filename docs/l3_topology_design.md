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
dev_config ──parse──► l3_as / l3_session / l3_policy
                            │          │          │
l3_inject ──collect──► l3_route(collected)        │
                            │          │          │
                            └──derive──┴──────────┘
                                       ▼
                               l3_route(derived)
                                       │
          topo_alias / topo_layer_rule / topo_layer（展示富化）
                                       ▼
                               GET /api/l3/*
```

配置只解析一次，落表；采集和推导按周期重跑，只重写 `l3_route`。查询时不做任何解析。

## 2. 通用约定

1. **主键是设备**。五张表都以设备管理 IP `ip` 作为记录归属，`sysname` 随行冗余写入，便于直接查询和人工核对。跨设备的关系（会话、传播）用 `ip` + 对端 `peer_addr` / `remote_ip` 表达。
2. **节点是聚合视图**。图上的节点由 `l3_as` 中相同 `group_key` 的多行聚合而成，不单独建表。`group_key` 形如 `<domain>:<asn>` 或 `<domain>:<role>`，外部域为 `<domain>:peer:<addr|asn>`。
3. **AS 不是唯一主键**。dc07 的 csw / bds / pcs 没有独立 ASN，`asn` 允许为空。
4. **只存事实，不存展示**。名称、副标题、分类、层级、排序、颜色不落 `l3_*` 表，由 §6 的规则表在出接口前富化。
5. **每一行可追溯**。`src_log_id` 指向 `dev_config.log_id`，`updated_at` 与采集/推导时间分开记录。
6. 旧的 `routes` 表（`dest/mask/nexthop/...`）没有采集写入，不复用；路由数据一律进 `l3_route`。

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
| `group_key` | VARCHAR(64) | 节点键，同 AS 的成员相同；外部域使用对端标识 |
| `external` | TINYINT | 是否黑盒外部域 |
| `src_log_id` | BIGINT | 来源配置记录 |
| `updated_at` | VARCHAR(15) | |

索引：`(group_key)`、`(asn)`、`(domain)`。

出接口前由规则富化、**不落表**的节点字段：`name` / `sub` / `kind` / `layer_no` / `sort` / `children_domain`。同一 `group_key` 的成员在接口层合并为一个节点。

### 3.2 `l3_session` —— 控制平面会话

每条邻居语句（BGP neighbor / OSPF 邻接）一行，全部字段来自**本设备**。

| 字段 | 类型 | 说明 |
|---|---|---|
| `session_id` | VARCHAR(160) | 会话键，`<domain>:<ip>:<local_if>:<peer_addr>`，主键 |
| `ip` | VARCHAR(15) | 本设备管理 IP |
| `sysname` | VARCHAR(64) | 本设备名 |
| `local_ip` / `local_if` | VARCHAR(15) / VARCHAR(64) | 本端接口地址与接口名 |
| `local_asn` | BIGINT | 本端 AS |
| `peer_addr` | VARCHAR(15) | 配置里的 neighbor 地址 / OSPF 邻居地址 |
| `remote_ip` | VARCHAR(15) | 反查出的对端管理 IP，外部域为空 |
| `remote_if` / `remote_sysname` | VARCHAR(64) | 反查出的对端接口与设备名 |
| `remote_asn` | BIGINT | 对端 AS |
| `resolve_level` | VARCHAR(12) | 对端识别方式：`gates` / `arp` / `mac` / `alias` / `ospf` / `unknown` |
| `proto` | VARCHAR(8) | `ebgp` / `ibgp` / `ospf` |
| `area` | VARCHAR(16) | OSPF area，BGP 为空 |
| `cost` | INT | OSPF 接口 cost，需接口采集；BGP 为空 |
| `bfd` | TINYINT | 是否启用 BFD |
| `admin_down` | TINYINT | 配置里是否 shutdown |
| `redistribute` | VARCHAR(32) | 本设备向该会话方向重分发的来源，如 `bgp` / `static`，无则为空 |
| `policy_in` / `policy_out` | VARCHAR(64) | 入 / 出方向 route-map 名，空表示不过滤 |
| `circuit_code` | VARCHAR(64) | 专线编号，从 alias 提取 |
| `src_log_id` | BIGINT | 来源配置记录 |
| `updated_at` | VARCHAR(15) | |

索引：`(ip)`、`(peer_addr)`、`(remote_ip)`。

规则：

- **不按 AS 对合并**。同一对端的多条 neighbor（不同接口 / 子接口 / 线路）各占一行，策略不同就不能合并。
- 静态路由不是会话。静态默认路由等只在 `l3_route` 中以 `proto=static` 体现。
- 只有协议邻接才产生边。接口有 IP、LLDP 有邻居但配置里没有 neighbor / OSPF 接口的，不产生 `l3_session`，也不画边。
- 两端配置都存在时，双方各有一行；接口层按 `(local_ip, peer_addr)` 去重成一条边。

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
| `match_prefixes` | JSON | prefix-list 展开结果，条目形如 `{cidr, ge, le}` |
| `set_prepend` | JSON | prepend 的 AS 列表 |
| `set_local_pref` / `set_med` / `set_weight` | INT | 其他 set 动作 |
| `unresolved` | TINYINT | 含未支持的 match（community / as-path 等），推导时按"未解析"标注，不静默放行 |
| `src_log_id` | BIGINT | 来源配置记录 |
| `updated_at` | VARCHAR(15) | |

唯一索引：`(ip, policy_name, seq)`。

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
| `next_hop` | VARCHAR(15) | 下一跳；本机产生的前缀为空 |
| `iface` | VARCHAR(64) | 出接口 |
| `from_ip` | VARCHAR(15) | 这条路径从哪台设备学到（传播上游）；本机产生为空 |
| `via_session` | VARCHAR(160) | 来自哪条会话（`l3_session.session_id`）；外部前缀为空或对端地址 |
| `as_path` | JSON | AS-Path；OSPF 域内为空 |
| `local_pref` / `med` / `weight` | INT | BGP 属性 |
| `metric` | INT | OSPF cost / BGP metric |
| `ad` | INT | 管理距离，即 `[AD/metric]` 的斜杠前一项：eBGP 20、iBGP 200、OSPF 110、静态 1 |
| `tag` | INT | NX-OS 路由表里的 tag；实测 BGP 路由带源 AS（如 `tag 45090`），OSPF 带重分发 tag |
| `bgp_origin` | VARCHAR(12) | BGP Origin 属性：`igp` / `egp` / `incomplete`；非 BGP 为空 |
| `uptime` | VARCHAR(16) | 路由在表中的存在时长；推导行为空 |
| `origin_ip` | VARCHAR(15) | 前缀最初的产生者：本机产生即本机 IP；外部前缀为对端地址 |
| `origin_type` | VARCHAR(16) | `network` / `aggregate` / `redistribute` / `static` / `external` / `connected` |
| `state` | VARCHAR(8) | `best` / `backup` / `blocked` |
| `reason` | VARCHAR(200) | 落选或被拦截的原因 |
| `source` | VARCHAR(10) | `collected`（注入点实采）/ `derived`（会话+策略推导） |
| `path_hash` | VARCHAR(40) | 路径指纹，用于幂等 |
| `collect_ts` / `calc_ts` | VARCHAR(15) | 采集时间 / 推导时间 |
| `updated_at` | VARCHAR(15) | |

索引：`(ip, prefix)`、`(prefix)`、`(origin_ip)`；唯一索引 `(ip, prefix, path_hash)`。

语义：

- `state` 与设备输出的对应：`best` ← `is best path` / RIB 中的最优；`backup` ← `not best reason: ...`（有效但未优选）；`blocked` ← `received only`（收到但未装入 RIB，被策略过滤）或推导中的环路 / 单向拦截。`reason` 存设备原文（如 `AS Path`、`Router Id`）或推导原因。
- `state=best` 可以有多个（ECMP 等价分担）。
- `origin_type=network` 表示配置里的 `network` 语句且 RIB 中存在等长前缀；`aggregate` 表示 Null0 聚合；`static` 表示静态路由注入；`external` 表示从注入点的 BGP 快照收到、配置里只能看到放行清单的前缀。
- 同一设备同一前缀：有 `collected` 行时不再生成 `derived` 行（实采优先）；没有采集能力的设备只有 `derived` 行。

### 3.6 表关系

```
dev_config ──parse──► l3_as（设备 → 节点）
                └──► l3_session（设备 × 邻居）
                └──► l3_policy（设备 × route-map × seq）

l3_inject ──collect──► l3_route(source=collected)

l3_session + l3_policy + 上游 l3_route ──derive──► l3_route(source=derived)
```

`l3_origin` 不再单独存在：前缀的产生信息（`origin_ip` / `origin_type`）就是 `l3_route` 中的列，产生者设备本身也有一行 `state=best`、`next_hop` 为空的路由记录。

## 4. 路由推导

目标是重建**每台设备**的路由表：注入点用实采，其余设备用会话与策略推导。

### 4.1 种子：注入点采集

1. 遍历 `l3_inject` 中 `enabled=1` 的设备，执行 `cmds`。
2. 解析 `show ip route`：每条前缀的 best 路径写一行，`source=collected`，带上 `next_hop` / `iface`（有则取）/ `ad` / `metric` / `uptime` / `tag`。
3. 解析 `show ip bgp`（BGP 设备）：全表每条前缀只有 best 一行，把 AS-Path / `local_pref` / `weight` / `bgp_origin` 合并到对应 best 行；这一步**不产生** backup。
4. 对关注前缀追加 `show ip bgp <prefix>`：每个候选写一行，按输出标记分类——`is best path` → `best`，`not best reason: ...` → `backup`，`received only` → `blocked`（`reason` 存设备原文）。
5. 本机产生的路由（connected / static / aggregate / network）写一行，`origin_ip=本机 IP`，`state=best`；BGP 里本地前缀标 `is not in urib` 属正常。
6. 外部前缀（配置里只能看到放行清单、见不到产生者）写 `origin_type=external`。

种子只看注入点。backup / blocked 只能来自 `show ip bgp <prefix>`，因此只对关注前缀查询；全表采不到的属性（OSPF 候选、对端策略结果）置空，不猜测。

### 4.2 传播

以注入点已确定的前缀集合为起点，沿 `l3_session` 做迭代传播，直到不再产生新的候选（或达到轮数上限）。

每一跳 `A → B`：

1. 取 A 上该前缀的 best 行；A 上没有该前缀则不走这条会话。
2. 会话 `admin_down=1` → 不传播，边标 `down`。
3. 应用 A 的出向策略 `policy_out`：无策略等于全放行；命中 permit 才继续；显式 deny 标"出向拦截"；所有节点都不匹配标"出向未放行"（隐式拒绝）。
4. 应用 B 的入向策略 `policy_in`（B 的配置可解析时）：同样区分显式 deny 与隐式拒绝。
5. 加工属性：eBGP 把 A 的 AS 压入 AS-Path；应用 prepend / local-pref / MED / weight；iBGP 不增长 AS-Path；OSPF 不增长 AS-Path，累加 cost，重分发进入的前缀写入源 AS 的 tag。
6. 环路检查：目标 AS 已出现在 AS-Path 中则不传播（BGP）；OSPF 按传播链去重。前缀不送回它自己的产生者。
7. 单向性：OSPF 学来的路由不回流 BGP，除非配置里显式 `redistribute`；BGP→OSPF 方向由 `l3_session.redistribute` 控制。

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
- 只处理 `match ip address prefix-list` + `set as-path prepend / local-preference / metric / weight`；community、as-path-filter、嵌套 route-map 标 `unresolved`。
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
| `origins[]` | `l3_route` 中 `origin_ip = ip` 或 `origin_type = external` 的去重行 |
| `prefixes[]` | `origins` 按 `prefix` 去重，附 `origin_nodes` |

`sessions[]` 保留 `proto` / `area` / `cost` / `bfd` / `admin_down` / `redistribute` / `policy_in` / `policy_out` / `circuit` / `peer_ip`，以及成员差异标记 `policy_diff`。

### 7.2 `GET /api/l3/derive?domain={key}&prefix={cidr}`

直接读 `l3_route`，不再实时推导。

| 字段 | 来源 |
|---|---|
| `origin[]` | 该前缀在 `l3_route` 中的产生者行：`ip` / `sysname` / `group_key` / `origin_type` / `source` |
| `devices[]` | 每台设备一条：`group_key` / `state` / `hops`（AS-Path 长度或 OSPF cost）/ `ecmp` / `source`（collected / derived） |
| `paths[]` | 每条候选：`ip` / `sysname` / `from_ip` / `via_session` / `proto` / `as_path` / `metric` / `tag` / `state` / `reason` |
| `mismatch[]` | 注入点上实采与推导不一致的条目 |

前端沿 `paths[].from_ip` 回溯到 `origin[]`，即得到完整传递链；`state` 决定边的颜色与箭头（箭头指向前缀产生者，与宣告方向相反）。

## 8. 边界与坑

1. **带外默认路由必须排除**。每台设备都有指向带外管理网关的 `0.0.0.0/0`，不能进 `l3_route`，否则每个节点都会多出一条假出口。
2. **边是会话，不是链路**。有 IP、有 LLDP、没有 neighbor / OSPF 接口的接口不产生边。
3. **route-map 的隐式拒绝要建模**。permit 节点全部未命中同样是拒绝，要和显式 deny 区分展示（"未放行" vs "拦截"）。
4. **同一对端多条会话，策略可能不同**。不能按 AS 对合并；会话 id 必须带接口 / 线路后缀，只有策略完全一致才能合并。
5. **同一对端多条专线，单值 `circuit` 不够**。建议 `circuit_code` 改存 JSON 数组，或一条线路一行会话（现在已是按行存）。
6. **两个时间点**。配置备份时间与路由采集时间不同，接口要分别给出 `config_ts` / `collect_ts`，避免用旧配置解释新现象。
7. **同 AS 成员策略应一致**。按设备存是为了暴露差异：同名 route-map 的 `(policy_name, seq)` 在成员间不同时，节点上标 `policy_diff`。
8. **厂商语法**。当前只做 cisco_nx；H3C / 华为 / Cisco XR 需要各自 parser；飞塔没有配置备份，只能人工补。
9. **实采优先于推导**。注入点有采集结果时不推导；推导结果与实际不一致只能说明存在配置之外的因素（会话 Down、对端策略、手工路由、属性未建模）。
10. **采集字段以实测为准**。BGP 路由在 `show ip route` 中没有出接口、全表 `show ip bgp` 只有 best、本地 /32 不在 RIB，都不是异常，见 §5.4。
11. **前缀粒度不要凭印象写**。云上网段实测是 `10.19.0.0/18`、`10.19.64.0/18`，不存在 `/16`；示例和规则都要用采集到的前缀。

## 9. 实施步骤

1. **建表**：`l3_as` / `l3_session` / `l3_policy` / `l3_inject` / `l3_route`，先写 DDL 与 accessor。
2. **解析**：`dev_config` → 三张解析表，覆盖 cisco_nx 的 BGP / OSPF / route-map / prefix-list / 静态路由；先跑 dc09、dc07 全量检查覆盖率。
3. **采集**：按 `l3_inject` 采 `show ip route` / `show ip bgp`，解析写 `l3_route(source=collected)`；对关注前缀追加 `show ip bgp <prefix>` 取候选；补 OSPF 接口与邻居采集写 `l3_session.cost`。
4. **推导**：实现 §4 的传播与选路，写 `l3_route(source=derived)`；用注入点实采做对照，先收敛 dc09 的默认路由与云上前缀。
5. **富化**：实现 `resolveAlias()` / `resolveLayer()` 两个纯函数 + YAML，检查 `alias_missing` / `layer_missing`。
6. **接口与前端**：实现 §7 两个接口，前端删除 mock 与前端推导，改为直接渲染 `l3_route` 结果。
