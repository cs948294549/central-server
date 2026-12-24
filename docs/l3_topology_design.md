# L3 路由逻辑拓扑：设计

状态：**解析阶段 + 拓扑展示已实现**；路由表采集与推导（`l3_route`）未开发。

| 模块 | 位置 |
|---|---|
| 建表 | `scripts/db_create.sql`（L3 路由信息表一节） |
| 解析与采集 | `function_policy/func_router.py`、定时任务 `tasks/collect_routers.py` |
| 存取层 | `tables/L3RouterDB.py` |
| 接口 | `api/api_l3.py` |
| 前端页面 | `chen_vue/src/view/pages/device/l3_topology.vue` |

本期范围：

- 从 `dev_config` 最新配置备份解析每台设备的 BGP / OSPF / route-policy，落三张表 `l3_router` / `l3_router_peer` / `l3_policy`；
- 接口只提供三张表的原始数据，不做聚合；
- 前端拉全量原始数据，在页面内完成域划分、节点聚合、边合并、布局与交互。

不做路由表采集、不做路由推导、不做全网 RIB 镜像。

组网事实（影响模型）：

- 配置里的 BGP neighbor 只有一个 IP，对端设备靠设备管理 IP / router-id / 本端接口地址反查；查不到就按 ASN 归并或落到外部节点。
- OSPF 配置里没有对端地址，只能用接口所在网段 `net_addr` + `area` 作为跨设备配对的键。
- dc09 一对设备共用一个 AS，eBGP 组网；dc07 整个机房 AS 65107，内部 OSPF。

## 1. 数据流

```
dev_config（最新配置备份）
        │
   get_parser(vendor, cfg).parse(sections=["bgp", "ospf", "route_policy"])
        │
   func_router.py 解析阶段（只产出本端事实）
        ├──► l3_router       设备与路由进程（每设备一行）
        ├──► l3_router_peer  控制平面邻接（BGP 邻居 / OSPF 启用接口，每行一条）
        └──► l3_policy       route-map 条目（不展开前缀）
                    │
          GET /api/l3/routers（原始数据，全量）
                    │
          l3_topology.vue（页面内组装）
            域划分 → 节点聚合 → 外部节点 → 边合并去重 → 分层布局 → SVG 渲染
```

三个阶段职责不同，不能混：

1. **解析**（后端 `func_router.py`，已实现）：只读单台设备配置，产出本端事实。BGP 的 `local_ip` / `local_if` 在这一步按 `update-source` 或网段反查本机接口；对端是谁、对端属于哪个节点不在这里下结论。
2. **组装**（前端 `l3_topology.vue` 的 `buildDomain`）：跨设备、跨表把本端事实拼成节点与边。BGP 对端反查、OSPF 对端按 `(net_addr, area)` 配对、外部节点生成、边折叠去重都在这一步。
3. **渲染**（前端 `layoutDomain` / `nodeViews` / `edgeViews`）：只做布局与展示，不改语义。

后端每次解析整台设备替换写入（先删该 IP 三张表旧行再插入），不做增量。

## 2. 数据表

三张表都以设备管理 IP `ip`（`l3_router` 里列名是 `device_ip`）作为记录归属，`sysname` 随行冗余写入。不使用外键，级联由业务层处理。

通用约定：

1. **只存事实，不存展示**。节点名称、层级、颜色、排序都不落表，全部由前端规则常量在渲染前求出。
2. **列是查询键，JSON 是事实载荷**。用于过滤、关联、去重的字段才建独立列，其余属性放 `attrs` JSON。
3. **空值不落 JSON**。没采到的属性不写这个键，不写 `null` 或 `0` 占位；读取方按"键不存在 = 未知"处理。`cost` 例外——0 是合法值，采到就写。
4. **JSON 键名由写入层固定**，解析器、存取层、前端都按同一套键名读取。
5. `src_log_id` 指向 `dev_config.log_id`，用于追溯来源配置。
6. `attrs` 为空对象时落库为 `NULL`，接口读取时省略 `attrs` 键（前端按空对象处理）。

### 2.1 `l3_router` —— 设备与路由进程

每台有 BGP 或 OSPF 进程的设备一行。

| 字段 | 类型 | 说明 |
|---|---|---|
| `device_ip` | VARCHAR(45) | 设备管理 IP，主键 |
| `sysname` | VARCHAR(128) | 设备名 |
| `vendor` | VARCHAR(40) | 厂商，来自设备台账 |
| `routers` | JSON | 路由进程数组，每个 BGP / OSPF 进程一项 |

`routers[]` 的字段（按协议特性放置，未配置的键不写）：

| 键 | 适用 | 说明 |
|---|---|---|
| `type` | 必有 | `bgp` / `ospf` |
| `vrf` | 可选 | 进程所属 VRF；默认实例无此键 |
| `asn` | bgp | 本地 AS |
| `process_id` | ospf | 进程号，字符串 |
| `router_id` | 两者 | router-id；IOS 上 BGP 与 OSPF 各自独立 |
| `area` | ospf | 进程涉及的全部 area 去重排序后的数组（汇总自 network 语句与接口） |
| `networks` | 两者 | 配置的 network 语句原文结构 |
| `redistribute` | 两者 | 重分发配置数组（`proto` / `route_map` / `subnets` 等） |
| `passive_interfaces` | ospf | 被动接口列表，有才写 |

### 2.2 `l3_router_peer` —— 控制平面邻接

BGP 每个 neighbor 一行；OSPF 每个启用接口一行。

| 字段 | 类型 | 说明 |
|---|---|---|
| `session_id` | VARCHAR(255) | 会话键，主键 |
| `ip` | VARCHAR(45) | 本设备管理 IP |
| `sysname` | VARCHAR(128) | 本设备名 |
| `local_ip` | VARCHAR(45) | 本端接口地址；查不到为空 |
| `local_if` | VARCHAR(128) | 本端接口名 |
| `peer_addr` | VARCHAR(45) | 仅 BGP 有：配置里的 neighbor 地址；OSPF 为空 |
| `net_addr` | VARCHAR(64) | 仅 OSPF 有：接口所在网段，跨设备配对键 |
| `proto` | VARCHAR(16) | `ebgp` / `ibgp` / `ospf` |
| `admin_down` | TINYINT | 是否 admin down；OSPF 恒为 0 |
| `attrs` | JSON | 会话属性，见下 |
| `src_log_id` | BIGINT | 来源配置记录 |

索引：`(ip)`、`(peer_addr)`、`(net_addr)`。

`session_id` 规则：

- BGP：`<domain>:<ip>:<local_if>:<peer_addr>`，`local_if` 查不到时用 `unknown` 占位；
- OSPF：`<domain>:<ip>:<local_if>:ospf`。

`domain` 由 `_derive_domain(sysname)` 从设备名提取：正则 `(?:^|_)(dc\d+)(?:_|$)`，命中取小写（`cbs1_dc09_m01` → `dc09`），否则 `unknown`。

`attrs` 的键：

| 键 | 适用 | 说明 |
|---|---|---|
| `local_asn` / `remote_asn` | bgp | 两端 AS |
| `vrf` | 可选 | 进程所属 VRF |
| `bfd` | 两者 | 是否启用 BFD，为真才写 |
| `next_hop_self` | bgp | 为真才写 |
| `policy_in` / `policy_out` | bgp | 入 / 出方向 route-map 名 |
| `update_source` | bgp | `update-source` 原文 |
| `timers` | bgp | keepalive / holdtime 原文 |
| `local_as` | bgp | neighbor 级 `local-as` |
| `ebgp_multihop` | bgp | 跳数 |
| `afi` / `afi_list` | bgp | 地址族配置 |
| `neighbor_desc` | bgp | neighbor description 原文，仅展示 |
| `area` | ospf | OSPF area，原文 |
| `cost` | ospf | 接口 cost，采到就写（0 合法） |
| `ospf_rid` | ospf | 仅当 OSPF router-id 与 BGP router-id 不同时写入 |

规则：

- 不按 AS 对合并。同一对端的多条 neighbor（不同接口 / 子接口 / 线路）各占一行，策略不同不能合并。
- 只有协议邻接才产生行。接口有 IP、有 LLDP、但配置里没有 neighbor / OSPF 接口的，不产生行，也不画边。
- BGP 的 `proto` 在 `remote_asn` 存在时才写：等于本端 AS 为 `ibgp`，否则 `ebgp`。
- OSPF 没有 `peer_addr`，行只能表达"本设备在某个接口、某个 area 上跑 OSPF"，对端是谁由前端按 `(net_addr, area)` 配对。
- 同一接口可同时产生 BGP 行和 OSPF 行（如 dc09 cbs 的 Eth1/21 与 edr 的 Gi0/1 同时跑 eBGP 和 OSPF）。

### 2.3 `l3_policy` —— route-map 条目

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | BIGINT UNSIGNED | 自增主键 |
| `ip` | VARCHAR(45) | 设备管理 IP |
| `sysname` | VARCHAR(128) | 设备名 |
| `policy_name` | VARCHAR(128) | route-map 名 |
| `seq` | INT | 节点序号；配置未写 seq 时按 10 递增补出 |
| `action` | VARCHAR(16) | `permit` / `deny` |
| `unresolved` | TINYINT | 含未支持的 match / set（community、as-path-filter、match interface 等） |
| `attrs` | JSON | match 与 set 载荷，见下 |
| `src_log_id` | BIGINT | 来源配置记录 |

唯一索引 `(ip, policy_name, seq)`；索引 `(ip)`。

`attrs` 的键（未配置不写）：

| 键 | 类型 | 说明 |
|---|---|---|
| `match_prefix_list` | array | `match ip address prefix-list` 引用的 prefix-list 名列表，**只记名字不展开** |
| `match_acl` | string | `match ip address <acl>` 引用的 ACL 名，只记名字不展开 |
| `set_prepend` | array | `set as-path prepend` 的 AS 列表（全为数字才收） |
| `set_local_pref` / `set_med` / `set_weight` | number | set 动作 |
| `unsupported` | array | 导致 `unresolved=1` 的原始配置行 |

注意：

- 解析器**不做引用过滤**，设备上配置的 route-map 全部产出。哪些被 neighbor 或 redistribute 引用由组装阶段判断——目前组装阶段未实现，前端只在 peer 的 `attrs.policy_in` / `policy_out` 指向某 route-map 时展示它，NAT 用的 route-map 入库但不显示。
- 前缀列表 / ACL 内容不在这里展开，前端点名字时调既有前缀列表接口查明细。
- route-map 名按设备原文保留，拼写错误不纠正（如 edr 的 `redisbute-ospf`）。

## 3. 解析阶段（`func_router.py`）

### 3.1 入口与前置检查

入口 `collect_and_update_router(ip)`，由 `tasks/collect_routers.py` 按设备并发调用。流程：

1. `CollectDB().getDeviceList({"host": ip})` 查设备台账；设备不在台账中则清掉该 IP 的三张表历史数据并返回失败。
2. `get_latest_config_by_ip(ip)` 取最新配置备份；无配置返回失败（保留历史数据）。
3. `get_parser(vendor, cfg)` 初始化解析器；解析器不支持的 vendor 返回失败。
4. 检查 `PARSER_SECTIONS = ["bgp", "ospf", "route_policy"]` 是否都在 `parser.available_sections` 中，缺任一项返回失败。
5. `parser.parse(sections=PARSER_SECTIONS)`；`parser.config_tree` 为空视为解析失败，保留历史数据。
6. 构造三张表的行，写入前做"有无路由协议"检查（见 §3.5）。

失败时返回 `{"success": False, "message": ...}`，不清历史数据；只有"设备不在台账"和"无 BGP/OSPF 进程"两种情况会清理历史数据。

### 3.2 `l3_router` 构造

- 每个 BGP 进程产出 `{type: "bgp", vrf?, asn?, router_id?, networks, redistribute}`；
- 每个 OSPF 进程产出 `{type: "ospf", vrf?, process_id?, router_id?, area?, networks, redistribute, passive_interfaces?}`，其中 `area` 汇总自该进程的 network 语句与接口并去重排序；
- 每台设备固定产出一行（`routers` 可能为空数组）。

### 3.3 `l3_router_peer` 构造

先 `_collect_interfaces(config_tree)` 扫描配置里所有接口的 IPv4 主地址（跳过 `secondary` 与 IPv6），得到 `{if_name, local_ip, network}` 列表，供 BGP 反查本端接口。

**BGP**：遍历每个 BGP 进程的每个 neighbor：

- `local_ip` / `local_if` 由 `_resolve_local` 求：优先 `update-source` 指向的接口；没有 `update-source` 时按 neighbor 地址所在网段反查本机接口；`update-source` 指向的接口没有地址时保留接口名、地址留空；都查不到时两者都为空，`session_id` 用 `unknown` 占位。**不能因为接口查不到就丢弃这条 neighbor**（实例：dc09 cbs1 的 neighbor `172.28.2.154` 接口已拆，`local_ip`/`local_if` 为空、`admin_down=1`）。
- `proto`：`remote_asn == local_asn` → `ibgp`，否则 `ebgp`。
- `attrs` 按 §2.2 的键名收：`bfd` / `next_hop_self` 只在为真时写；`policy_in` / `policy_out` / `update_source` / `timers` / `local_as` / `ebgp_multihop` / `afi` / `afi_list` 非空即写；neighbor `description` 写入 `neighbor_desc`。

**OSPF**：遍历每个 OSPF 进程的每个接口：

- `local_if` / `local_ip` 取解析器给出的接口字段，缺失时 `session_id` 用 `unknown` 占位；
- `net_addr` 由 `_ospf_net_addr` 求：优先接口 `subnet`，否则用 `local_ip` + `local_prefix` 推出网段；
- `attrs`：`area`、`cost`（0 也写）、`bfd`（为真才写）、`ospf_rid`（与默认 BGP 进程的 router-id 不同才写）；
- `admin_down` 恒为 0。

BGP router-id 取默认实例（无 vrf）的 BGP 进程的 `router_id`，用于 OSPF 的 `ospf_rid` 对比。

### 3.4 `l3_policy` 构造

解析器 `route_policy` 的每条记录原样复制，补上 `ip`、`sysname`、`src_log_id`。每条记录的键即 §2.3 的列 + `attrs`。

### 3.5 写入与清理

`L3RouterDB().replace_device(ip, tables)`：在同一个事务里先 `DELETE` 该 IP 在三张表的旧行，再 `executemany` 插入本次结果。

特殊分支：若 `routers` 中没有任何 `type` 为 `bgp` / `ospf` 的进程，视为"未发现路由协议"，调 `delete_device(ip)` 清掉该设备历史行，返回 `success: True`。

### 3.6 已知坑

1. **IOS 的 BGP 与 OSPF router-id 各自独立**，可能不同（dc09 edr1：BGP `172.21.32.14`，OSPF `172.21.0.9`）。`l3_router.routers[].router_id` 各存各的，OSPF 侧差异写进 `l3_router_peer.attrs.ospf_rid`。
2. **IOS route-map 用标准 ACL 匹配**（`match ip address <acl>`），解析器只记 `match_acl` 名，不展开网段；反掩码转 CIDR 在 ACL 解析侧处理。
3. **接口 description 不可信**，仅写入 `neighbor_desc` 供展示，不作为对端反查依据。
4. **`local_ip` 在不同设备可能重复**（如 MDU 的 Vlan 接口都是 172.21.36.x 网段），前端反查对端时按候选列表处理，命中多个时用 `remote_asn` 消歧。
5. **`update-source` 指向的接口在配置里不存在时**，保留接口名、`local_ip` 为空。
6. **vendor 支持范围**由 `lib_config/parsers` 决定，`cisco_nx`（`parser_cisco.py`）、`cisco_ios`（`parser_ios.py`）、H3C（`parser_h3c.py`）已提供 `route_policy` 解析；解析器缺任一 section 时该设备采集失败并保留历史数据。

## 4. 接口

`api/api_l3.py`，只提供原始数据；历史的 `/api/l3/domains`、`/topology`、`/rules` 组装接口已下线（`function_policy/func_l3_topology.py` 不再被引用）。

### 4.1 `GET /api/l3/routers`

全量原始数据：

```json
{
  "schema": "l3_router_v1",
  "devices": [{ "ip": "...", "sysname": "...", "vendor": "..." }],
  "l3_router": [ { "device_ip": "...", "sysname": "...", "vendor": "...", "routers": [ ... ] } ],
  "l3_router_peer": [ { "session_id": "...", "ip": "...", "sysname": "...", "local_ip": "...", "local_if": "...",
                        "peer_addr": "...", "net_addr": "...", "proto": "...", "admin_down": 0,
                        "attrs": { ... }, "src_log_id": 1 } ],
  "l3_policy": [ { "ip": "...", "sysname": "...", "policy_name": "...", "seq": 10, "action": "permit",
                   "unresolved": 0, "attrs": { ... }, "src_log_id": 1 } ]
}
```

- `l3_router[].routers`、`l3_router_peer[].attrs`、`l3_policy[].attrs` 由存取层解析 JSON；`attrs` 为空时该键被省略。
- 读取失败时 `get_router_data()` 返回空表结构（`devices: []`，三张表都是空数组），不报错。

### 4.2 `GET /api/l3/routers/<ip>`

单设备原始数据：`{"schema", "device", "counts", "l3_router", "l3_router_peer", "l3_policy"}`，三张表只含该 IP 的行；设备无数据时返回 `code != 0` 的错误响应。

## 5. 前端拓扑页（`l3_topology.vue`）

Vue 2 + 手写 SVG，无 `?.` / `??`。页面挂载时调 `collectorApi.getL3Routers()` 拉全量 `GET /api/l3/routers`，所有组装都在 computed 里对 `rawData` 做。

### 5.1 域选择

- `domainList`：遍历 `l3_router`，按 `resolveDomain(sysname)` 收集域，每个域一个 chip。
- `selectedDomains` 支持多选；`domainModels` 对每个选中域各跑一次 `buildDomain(key)` + `applyExpansion(base)`。
- 多域时 `currentDomain` 把各域节点按 `group_key` 合并（本域节点优先），边按 `[a, b, proto]` 排序后合并，`layout` 把每个域单独排一份坐标再水平拼接，域间留 `GAP = 80`，顶部画域标题。
- 跨域占位：本域节点 + 指向**未选中域**的节点一起参与本域布局，选中域内的其他节点交给各自域的模型，避免重复。

### 5.2 展示规则常量

规则直接写在页面脚本顶部（注释约定与 `central-server/config/topo_labels.yaml` 保持一致；该 YAML 目前不存在，以页面常量为准）。所有规则按 `priority` 从大到小匹配，第一条命中生效。

**`DOMAIN_RULES`**（`resolveDomain`，pattern 为 `re.search` 语义）：

| priority | pattern | domain_key |
|---|---|---|
| 100 | `_(dc\d+)_` | `$1` |
| 90 | `(?:\w+?\d*)_corp_([a-z]+)_` | `corp_$1` |

未命中时回落 `deriveDomain(sysname)`（与后端 `_derive_domain` 同正则），再不行取 `unknown`。

**`LAYER_RULES`**（`resolveLayer`，按 sysname 定 `layer_no` 与层名）：

| priority | pattern | layer_no | name |
|---|---|---|---|
| 100 | `csw\d+_` | 4 | 核心层 |
| 95 | `bb[sr]\d+_` | 3 | 骨干层 |
| 91 | `cbs\d+_` | 1 | 云出口 |
| 90 | `pcs\d+_` | 1 | 公网出口 |
| 89 | `edr\d+_` | 1 | 边界设备 |
| 85 | `bds\d+_` | 4 | 承载层 |
| 80 | `dsw\d+_` | 5 | 汇聚层 |
| 71 | `rsw\d+_` | 6 | 接入层 |
| 70 | `asw\d+_` | 6 | 楼间接入层 |
| 69 | `oob\d+_` | 5 | 带外核心 |
| 0 | `.*` | 99 | 未分层设备（`missing=true`） |

`LAYER_DEFS` 由 `LAYER_RULES` 的层名按 `layer_no` 汇总，`PEER_RULES` 的 `layer_name` 补充外部层；颜色按 `LAYER_COLORS` 循环取，行高固定 84。

**`PEER_RULES`**（未识别对端 / OSPF 虚拟节点的展示规则）：

| priority | 匹配 | dedupe | domain_key | layer_no | name_tpl / sub_tpl |
|---|---|---|---|---|---|
| 120 | `matchAsn: ^4200090150$` | asn | dc09 | 2（lvs层） | lvs / `AS{key} · 外网 LB` |
| 119 | `matchAsn: ^4200090151$` | asn | dc09 | 2（lvs层） | i-lvs / `AS{key} · 内网 LB` |
| 119 | `matchAsn: ^42000910` | asn | dc09 | 6（接入层） | access / `AS{key} · 待回收` |
| 115 | `matchOspfNet: 10.39.0.{0,4,8,12,16,20,24,28}/30` | rule | dc07 | 2 | lvs / `OSPF · lvs` |
| 110 | `matchAsn: ^45090$` | asn | inherit | 0 | 腾讯云 / `AS{key} · 腾讯云` |
| 110 | `matchAsn: ^64516$` | asn | inherit | 0 | 华为云 / `AS{key} · 华为云` |
| 110 | `matchAsn: ^137718$` | asn | inherit | 0 | 火山云 / `AS{key} · 火山云` |
| 110 | `matchAsn: ^4200090102$` | asn | dc09 | 2 | FW / `AS{key} · 防火墙` |
| 110 | `matchAsn: ^4200090103$` | asn | dc09 | 2 | VPN / `AS{key} · VPN` |
| 110 | `matchAsn: ^4200070112$` | asn | dc03 | 2 | FW / `AS{key} · 防火墙` |
| 110 | `matchAsn: ^4200070106$` | asn | dc07 | 2 | FW / `AS{key} · 防火墙` |
| 100 | `matchAsn: .*` | asn | inherit | 0 | `AS{key}` / 外部 AS |
| 10 | `matchIp: .*` | ip | inherit | 0 | `{key}` |

- 规则字段：`matchAsn` / `matchIp`（正则）、`matchOspfNet`（网段列表精确匹配，仅 OSPF 路径用）、`matchArea`（正则，仅 OSPF 路径用）、`dedupe`（`asn` / `rule` / `area` / `net` / `ip_prefix`）、`domain_key`（`inherit` 表示沿用本域）、`node_key_template`（默认 `{domain}:peer:{key}`）、`name_tpl` / `sub_tpl`（`{key}` / `{domain}` 占位）。
- 外部节点 `group_key` 默认是 `<目标域>:peer:<key>`；`key` 由 `dedupe` 决定：`asn` 取 AS 号，`rule` 取规则名（`name_tpl`），`area` 取 `area-<area>`，`net` 取 `net_addr`，`ip_prefix` 取 `/24`，否则取地址或 AS 号。
- OSPF 虚拟节点规则不参与 BGP 路径匹配（`matchOspfNet` / `matchArea` 规则在 `resolvePeerSpec` 里跳过）。

### 5.3 节点聚合（`buildDomain`）

**设备事实**：遍历 `l3_router`，每台设备取默认实例（优先非 vrf）的 bgp 进程和 ospf 进程；两者都没有则跳过。得到 `{ip, sysname, domain, layer_no, layer_name, layer_missing, asn, router_id, groupKey}`，其中 `router_id` 取 `bgp.router_id || ospf.router_id`。

**聚合键 `group_key`**（前端现算，不落库）：

```
有 ASN：<domain>:layer:<layer_no>:<layer_rule_name>:AS<asn>
无 ASN：<domain>:layer:<layer_no>:<layer_rule_name>
```

同域、同层、同一条 layer_rule、同 ASN 的设备合并为一个节点；ASN 不同的设备（如汇聚层不同 AS）各自成节点。

**地址反查 `resolveTarget(peerAddr, attrs)`**：候选地址索引 `addrCandidates` 由三部分组成：

1. 设备管理 IP `device_ip`；
2. 各路由进程的 `router_id`；
3. `l3_router_peer.local_ip`（归属到该行 `ip` 对应的设备）。

命中多个候选时，若 `attrs.remote_asn` 存在则按设备 ASN 过滤；过滤后仍不唯一则返回 `null`（不猜）。

**内部节点**：本域设备按 `group_key` 聚合成节点，`members[]` 为 `{ip, sysname, rid}`。节点 `name` 取层名（`layer_name`），`sub` 在只有一个 ASN 时为 `AS{asn}`，否则为 `N 台设备` 或唯一成员的 sysname。`alias_missing` / `layer_missing` 等于 `layer.missing`（命中的是兜底 `.*` 规则时为真）。

**外部节点**：`registerPeer` 按 `PEER_RULES` 生成，节点字段 `external: true`、`layer_no` / `sort` / `name` / `sub` / `asn` 来自规则，`members: []`；同一 `group_key` 只建一次，`children_domain` 记录关联域。`registerDomainNode` 用于"对端设备在本系统数据里但属于其他域"：直接用目标设备的聚合节点 `group_key`，`external: false`，`name` 为 `<目标域> · <目标层名>`，`members` 列出目标组全部成员，`children_domain` 为目标域。只有 `_domain === 当前域` 的外部节点会加入当前域模型。

### 5.4 边构造与合并

边按 `(a, b, proto)` 合并，`id = <domain>:<a>::<b>::<proto>`。排序规则：外部节点（key 含 `:peer:`）固定放 `b` 端；两侧同类时按 key 字典序，保证双向会话落到同一条边。每条边保留所有原始行 `rows[]`。

- `links` = 去重后的 `unit` 数（有 `local_ip` 用两端接口地址对 `ip:<local_ip>-<peer_addr>` 排序拼成，否则用 `sid:<session_id>`），也就是物理/逻辑会话条数。
- `admin_down`：所有行都 down 才为 true；任一行正常即为 false。
- `attrs`：取第一行的 `attrs`（边详情里逐行看各自 `attrs`）。

**BGP**（`l3_router_peer` 中 `proto != 'ospf'` 的行）：

1. `resolveTarget(peer_addr, attrs)` 命中本域设备：同聚合组 → 记入 `internalPeers`（组内会话，收起态不画，展开后画成员间连线）；不同组 → 连到目标组。
2. 命中其他域设备 → `registerDomainNode` 连到对方聚合节点。
3. 未命中设备但 `remote_asn` 存在：等于本机 AS → 记入 `internalPeers`；本域有同 ASN 的组 → 组内记 `internalPeers` 或跨组连边；都没有 → `registerPeer` 生成外部节点。
4. 连 `remote_asn` 都没有 → 按 `peer_addr` 走 `PEER_RULES` 生成外部节点。

**OSPF**（`proto == 'ospf'` 的行）：按 `(net_addr, normalizeArea(attrs.area))` 分组（area 把 `0.0.0.1` 这类点分写法归一为整数）；同设备同接口同网段去重。

- 组内只有一个聚合组：
  - 若命中 `resolveOspfPeerSpec`（`matchOspfNet` / `matchArea` 规则）→ 连到虚拟外部节点（`dedupe` 决定虚拟节点粒度：`rule` 整条规则共用一个节点，`area` 按 area，`net` 按网段）；
  - 否则组内设备两两配对，记入 `internalPeers`（展开后才画）。
- 组内有多个聚合组：同域 → 两两聚合组连边；跨域 → 双向各连到对方聚合节点（`registerDomainNode`）。

**`internalPeers`**：同节点成员之间的会话（iBGP、组内 OSPF），收起态不作为图上的边输出，展开节点后才补成成员间连线，避免节点自己连自己。

### 5.5 展开 / 收起

`expandable` 为"非外部节点且成员数 > 1"。点击"展开 ›"后 `applyExpansion` 把该聚合节点拆成每设备一个节点：

- 子节点 `group_key = <group_key>#<ip>`，`parent_key` 指回聚合组，`name` 用 sysname，`sub` 为 `AS{asn} · {ip}`（无 ASN 时只显示 ip），成员按 sysname 排序保证左右顺序稳定；
- 原边的每一行按 `row.a_ip` / `row.b_ip` 重挂到具体设备节点；两端都展开时落到设备↔设备，一端展开时落到设备↔对端聚合节点；
- 该组的 `internalPeers` 补成成员间连线；
- 点击子节点或聚合节点的展开按钮都能收起整组。

### 5.6 布局与绘制

- **分层布局**：节点按 `layer_no` 分行，每行一条层带（`LAYER_ROW_H = 84`，层间距 `LAYER_GAP = 10`），层带左侧留 `LABEL_W = 120` 放层名；同层节点按 `sortRow` 排序（外部节点在前，再按 `sort`、`sort_group`、`group_key`），节点间距 `BLOCK_GAP = 64`，水平居中。
- **节点**：内部节点 182×52，外部节点 158×44（白底、无左侧色条、文字居中）；左侧色条颜色按 `layer_no` 取 `NODE_COLORS`；`alias_missing` 红框、`layer_missing` 橙框；成员数 > 1 时右上角蓝色角标显示成员数；可展开节点右下角"展开 › / 收起"按钮。
- **边**：颜色按 `proto`（`ebgp` 绿 / `ibgp` 青 / `ospf` 紫，`static` 灰已定义但当前不产生）；`admin_down` 用虚线 `5,5`；`links > 1` 线宽 2；端点取节点中心，直线连接，箭头指向 `b` 端。默认线透明度 0.15，悬停或关联选中节点时高亮到 1 并显示标签。
- **边标签**（悬停显示）：`×<links>`（>1 时）、`BFD`、`in:<policy_in>`、`out:<policy_out>`，用 ` · ` 连接。
- **交互**：滚轮缩放（0.1–3）、拖拽平移；点击域 chip 切换；点节点/边打开右侧抽屉；抽屉里的 prefix-list 名可点击弹出前缀列表明细。

### 5.7 抽屉

**节点抽屉**：

- 基本信息：`group_key`、`asn`、类型（external / internal）、`layer_no`、`sub`、`children_domain`；`alias_missing` 时提示"该节点未在布局规则中定义"。
- 设备列表：成员设备（外部节点按 ASN 从全量 `l3_router` 补出同 ASN 设备），每台设备列出 `vendor` 与各路由进程：类型、vrf、AS、pid、area（超过 8 个折叠显示总数）、router-id、`networks`、`redistribute`。
- 邻居 Peer 列表：成员设备的全部 `l3_router_peer` 行，按行展示本端 / 对端、`attrs` 全量表格；BGP 对端名用 `addrIndex` 反查，OSPF 对端用 `ospfNetIndex` 按 `(net_addr, area)` 找同网段其他设备；行内展示 `policy_in` / `policy_out` 对应 route-map 的全部条目（按 `seq` 排序），条目的 `attrs` 中 `match_prefix_list` 渲染为可点击的 prefix-list 名，其余键值直接显示，`unresolved` 标红。

**边抽屉**：会话 `id` / 两端名称与 `group_key` / `proto` / `links` / `admin_down`、合并后 `attrs` 表、以及每一行原始会话的明细（本端 / 对端、`local_if`、`peer_addr`、逐行 `attrs`、入 / 出策略条目）。

**前缀列表弹窗**：点击 `match_prefix_list` 里的名字，调 `prefixListApi.getRecordsList({device_ip, pl_name})`，合并所有条目按 `seq` 排序，展示 `seq / action / prefix / ge / le`。

### 5.8 颜色常量

- `PROTO_COLORS`：`ebgp #27ae60`、`ibgp #3b7f8f`、`ospf #7a4fb5`、`static #8d949c`。
- `NODE_COLORS`：按 `layer_no % 6` 取色作为节点左侧色条。
- `LAYER_COLORS`：层带底色，按层顺序循环。

## 6. 已知限制与注意事项

1. **边是会话，不是链路**。接口有 IP、有 LLDP、没有 neighbor / OSPF 接口的不产生边。
2. **同 AS 成员不保证连通，也不保证同构**。cbs / bbs / bds 用 iBGP（Po4000），edr 用 OSPF（Gi0/0），csw 两台之间没有任何会话；节点内部连通方式不能假设。
3. **边方向不表示流量方向**。箭头固定指向 `b` 端（外部节点或字典序较大者），仅用于视觉。
4. **同一对节点多条边会重叠**。cbs↔edr 同时有 eBGP 和 OSPF 两条边，当前画直线不做弧度偏移，两条线叠在一起；靠颜色与悬停区分，后续需要做偏移。
5. **外部节点归属规则里的 `domain_key`**。跨域规则（如 `dc03` / `dc07` 的 FW 规则）生成的外部节点 `_domain` 是目标域，只加入目标域模型；当前域单独查看时该节点没有坐标，对应边会被 `edgeViews` 跳过，需要同时选中目标域或后续调整归属。
6. **外部节点按 ASN 聚合，不区分对端设备**。同一 AS 的多个对端（如腾讯云四条 CCN 会话）在图上是一个节点一条边，靠 `links` 计数与抽屉明细区分。
7. **`attrs` 键缺失表示未知**。前端不补默认值；没有 `bfd` 键就不显示 BFD 标签，不能当成"关闭"。
8. **路由表数据尚未接入**。页面只反映配置里的控制平面邻接关系，不是实际转发的流量或当前会话状态（`admin_down` 来自配置，不是运行态 Up/Down）。
9. **`l3_policy` 全量入库**。解析器不过滤未被引用的 route-map，NAT 等 route-map 也在表里，页面只按 peer 的 `policy_in` / `policy_out` 展示。
10. **前缀列表 / ACL 内容不在 L3 表里**，按需调既有前缀列表接口；IOS 的 `match_acl` 目前只显示名字，不提供点开明细。
11. **前端规则硬编码在 vue 里**，改规则要改前端重新发布；后端 `_derive_domain` 只识别 `dcNN`，`corp_*` 域只在前端规则里有。

## 7. 后续规划（未实现）

以下为路由表采集与推导阶段的规划，当前代码未实现：

- 补组装阶段（跨设备反查对端、OSPF 对端配对等）是否下沉到后端，或继续由前端组装；
- 路由注入点配置与 `show ip route` / `show ip bgp` / `show ip bgp <prefix>` 采集，落 `l3_route`（best / backup / blocked）；
- 基于会话与策略的前缀传播推导、注入点实采与推导结果对照；
- 前端按前缀展示路由起源与逐跳传递路径；
- 展示规则从页面常量迁到配置或数据库（`topo_labels.yaml` / `topo_alias` / `topo_layer_rule` / `topo_layer`）。
