# 路由逻辑拓扑与流量模型：设计（草稿）

状态：需求推导阶段，未开发。数据来源已在 dc09 实机验证。
现有物理拓扑基于 LLDP，只能表达"谁和谁连着线"。本设计解决"流量实际往哪走、为什么"。

本期范围：**L1 控制平面会话图 + L2 策略推导流量走向**，全部由配置文本和已有采集数据算出。
不做 L3 实际路由表比对（`routes` 表 / `show ip bgp`），后续作为推导结果的对照数据接入。

## 1. 目标

从 `dev_config` 里备份的配置文本，解析 BGP / OSPF / 静态路由与路由策略，结合现有 SNMP 采集数据，产出一张逻辑拓扑：

- 节点是**路由域（AS）**，不是单台设备
- 边是**控制平面会话**，不是物理链路
- 边上带**策略语义**（prepend / local-pref / MED / 前缀过滤）
- 选定一个前缀，能推导出它从哪产生、经哪些会话传播、每个 AS 优选哪条、落选的为什么落选

最终回答的问题：某个网段的流量从 A 到 B 走哪条路，以及改哪一行配置能改变它。

## 2. 关键前提：AS 即逻辑节点

dc09 实测的 AS 分配规律：**一对设备共用一个 AS，AS 号里编码了机房和角色**。

| AS | 成员 | 角色 |
|---|---|---|
| 4200090000 | bbs1 + bbs2_dc09_m01 | 骨干，机房间通信与分流决策点 |
| 4200090011 | csw1 + csw2_dc09_m01 | 汇聚 |
| 4200090101 | bds1 + bds2_dc09_m01 | 承载 |
| 4200090102 | fw1 + fw2_dc09_m01 | 防火墙 |
| 4200090103 | vpn1_dc09_m01 | VPN |
| 4200090104 | cbs1 + cbs2_dc09_m01 | 云互联出口 |
| 4200090105 | pcs1 + pcs2_dc09_m01 | 公网出口 |
| 4200090150 / 4200090151 | lvs / i-lvs | 负载均衡（外网 / 内网） |
| 4200090011 下挂 1009/1010/1126 | rsw | 接入（1011/1012/1073 为 shutdown） |
| 65107 / 4200050000 | dc07 / dc05 | 其他机房 |
| 4200010000 | bbs1_corp_bj_m01 | 总部，经 cbs 接入 |
| 45090 / 137718 | 腾讯云 CCN / 火山云 CEN | 云厂商 |

全网 eBGP 组网（相邻 AS 号不同），少量同 AS 内 iBGP 仅用于成对设备之间（`update-source port-channel4000` + `next-hop-self`）。

**推论**：逻辑图节点取 AS 粒度，dc09 从 20+ 台设备收敛到约 15 个 AS 节点，边数大幅下降。单台设备的差异（如只有 cbs1 连腾讯云、cbs2 不连）在展开节点时呈现。

## 3. 数据来源与拼接

配置里的 BGP neighbor 只有一个 IP，必须反查出"对端是谁"才能成图。三级兜底，均已实测：

| 级别 | 方法 | 实测样例 |
|---|---|---|
| 1 | `gates` 表按互联地址匹配同网段 | cbs1 `neighbor 172.21.40.57` → bbs1_dc09_m01 / Eth1/27 |
| 2 | `arps` / `macs` 表反查 | 跨机房、子接口场景补充 |
| 3 | 本端端口 `alias` 命名规范解析成外部域 | cbs1 Vlan100 alias `pT:ccn1_dc05:dcx-f8mefhe0:dc-jfctorzj`；Eth1/1 alias `dT:qcloud:TC:TSC19070-01-010-003` |

跨机房的边还能从 alias 里取到专线编号，例如 bbs1 Eth1/5 的 `pT:bbs1_dc07_m01:100G1/5:SJHL:KXGX1000221`（世纪互联专线），可与专线台账关联。

云厂商、运营商侧的配置拿不到，画成黑盒域节点，身份来自 alias。

| 数据项 | 来源 |
|---|---|
| BGP 本地 AS / router-id / neighbor / remote-as / BFD / shutdown / in-out 策略名 | `dev_config.detail` |
| route-map 节点、match prefix-list、set 动作 | `dev_config.detail` |
| prefix-list 条目 | `dev_config.detail` |
| 前缀产生（`network` / Null0 聚合 / redistribute / 静态默认路由） | `dev_config.detail` |
| 互联地址 → 对端设备 | `gates` / `arps` / `macs` |
| 接口描述、速率、专线编号 | `ports.alias` / `ports.speed` |
| 设备名、厂商、型号 | `devices` |
| 物理路径对照 | `lldps` |

## 4. 数据模型

解析结果必须落表。几百台设备的配置不可能每次画图现解析。

### l3_as — 路由域

| 字段 | 说明 |
|---|---|
| `asn` | AS 号，主键 |
| `as_name` | 展示名，如 `bbs_dc09` |
| `members` | 成员设备 IP 列表 |
| `router_ids` | 各成员 router-id |
| `role` | 角色：backbone / border / access / security / external / cloud |
| `idc` | 所属机房 |
| `is_external` | 是否黑盒外部域（云厂商、运营商、未采集） |
| `layer` | 布局层级，用于分层排版 |

### l3_session — 控制平面会话

| 字段 | 说明 |
|---|---|
| `local_ip` / `local_if` / `local_asn` | 本端设备、接口、AS |
| `peer_addr` | 配置里的 neighbor 地址 |
| `remote_ip` / `remote_if` / `remote_asn` | 反查出的对端；外部域时 `remote_ip` 为空 |
| `resolve_level` | 对端是怎么认出来的：gates / arp / mac / alias / unknown |
| `proto` | ebgp / ibgp / ospf / static |
| `bfd` | 是否启用 |
| `admin_down` | 配置里是否 shutdown |
| `policy_in` / `policy_out` | 入出方向策略名，空表示不过滤 |
| `circuit_code` | 专线编号，从 alias 提取 |
| `src_log_id` | 来源配置记录，用于追溯与新鲜度 |

### l3_origin — 前缀产生

| 字段 | 说明 |
|---|---|
| `asn` | 产生者 |
| `prefix` | 网段 |
| `origin_type` | network / aggregate / redistribute / static-injected |
| `depends_on` | 依赖条件，如 `network 0.0.0.0/0` 依赖静态默认路由存在 |

### l3_policy — 策略展开结果

route-map 要递归展开到网段级别，否则图上无法判断某个前缀是否被放行。

| 字段 | 说明 |
|---|---|
| `policy_name` | route-map 名 |
| `seq` | 节点序号 |
| `action` | permit / deny |
| `match_prefixes` | prefix-list 展开后的网段列表（含 `le` / `ge` 约束） |
| `set_prepend` | prepend 的 AS 列表 |
| `set_local_pref` / `set_med` / `set_weight` | 其他 set 动作 |

`pl_global` 在 dc09 有 50+ 条目，展开后前缀集合需要聚合展示，不在图上全列。

## 5. 流量走向推导（L2 核心算法）

不依赖路由表，纯策略推导。输入一个前缀，输出每个 AS 的优选下一跳。

```
1. 从 l3_origin 找到该前缀的产生者 AS，起始 AS-Path 长度 = 0
2. 沿 l3_session 做 BFS 传播，每跳依次判断：
   a. admin_down 为真 → 边存在但不传播，标记"管理关闭"
   b. 发送方 policy_out：匹配到 permit 节点才放行；无策略 = 全放行；
      匹配到 deny 或无任何节点匹配 → 标记"出向被过滤"，终止该分支
   c. 累加发送方自身 AS（eBGP 跨 AS 加 1 跳）
   d. 应用 policy_out 的 set 动作（prepend 加长 AS-Path、set med 等）
   e. 接收方 policy_in：同样判断放行，应用 set 动作
      （prepend 在 in 方向同样加长 AS-Path，这是本网压低路径的主要手段）
3. 每个 AS 汇总收到的全部候选路径，按 BGP 选路规则排序：
   weight > local-pref > AS-Path 长度 > origin > MED > eBGP 优于 iBGP
4. AS-Path 长度等且其他属性相同的多条 → 等价负载分担（设备上有 maximum-paths 32）
5. 优选路径连成有向图 = 流量走向；其余标记为备份或被过滤，并给出落选原因
```

### 实证：dc09 默认路由

`0.0.0.0/0` 的完整链路，全部由配置得出：

```
世纪互联三线上行
  → pcs1 静态: ip route 0.0.0.0/0 Ethernet1/47 120.133.61.177 track 1 name Public-3Way-Uplink
  → pcs AS4200090105: network 0.0.0.0/0 注入 BGP
  → fw AS4200090102 → bds AS4200090101 → bbs AS4200090000 → csw → rsw
```

bbs AS4200090000 收到默认路由的三个方向，策略推导：

| 来源 | in 方向策略 | 推导 AS-Path 长度 | 判定 |
|---|---|---|---|
| bds 172.21.40.6 / .10 | 无策略，全收 | 3（0101 0102 0105） | **优选，2 条等价分担** |
| dc07 172.28.2.25 / .49 | `rp_dc09_to_dc07_in` 对 `pl_default` prepend 自身 AS ×5 | 1 + 5 = 6 | 备份，AS-Path 过长 |
| dc05 172.28.2.114 / .134 | 同上 | 2 + 5 = 7 | 备份 |

这就是"bbs 分流"的配置依据：机房间收到的默认路由被人为拉长 5 跳压成备份，互联网出口固定走本机房 pcs。

该推导结果与设备实际选路一致（实际 best 为 172.21.40.6，ubest 2 条，落选原因设备自己标注为 "not best reason: AS Path"），说明 L2 纯策略推导对本网这种规整的 eBGP 组网是可靠的。

### 实证：云互联只承载云上网段

cbs AS4200090104 对腾讯云 AS45090 的策略：

```
rp_qcloud_ccn1_out  permit 10  match pl_default            （默认路由原样宣告给云）
                    permit 20  match pl_global  prepend ×4
rp_qcloud_ccn1_in   permit 10  match pl_global  prepend 45090 ×4
```

in 方向**没有放行 pl_default 的节点**，所以不从云侧接收默认路由——互联网出口流量在策略上就不可能走云互联。云互联只承载 `pl_global` 覆盖的内网网段，且 prepend ×4 压低，优先走直连路径。

于是用户视角的"bbs 分流"在图上是三条带权重的分支：

| 方向 | 承载什么 | 策略权重 |
|---|---|---|
| bds → fw → pcs | 互联网出口流量 | 无压低，优选 |
| cbs → 腾讯云 / 火山云 | 去云上网段的流量 | 两侧各 prepend ×4 |
| dc07 / dc05 | 机房间互访 | 默认路由 prepend ×5 压成备份 |

## 6. 视图设计

按路由层级分层排版，不沿用物理坐标（iBGP 走 loopback，一条逻辑边可跨多个物理跳）。

```
外部域   世纪互联 | 腾讯云CCN | 火山云CEN | 总部BJ | dc07 | dc05
出口     pcs AS...0105          cbs AS...0104
安全     fw AS...0102   vpn AS...0103
承载     bds AS...0101                      lvs / i-lvs 旁挂
骨干     bbs AS4200090000  ← 分流决策点，横向连 dc07 / dc05
汇聚     csw AS...0011
接入     rsw AS...1009 / 1010 / 1126
```

交互核心是**选前缀看传播**：

- 顶部选前缀（`0.0.0.0/0`、`10.128.0.0/12`、`172.21.32.0/19`、云上网段）
- 图上高亮：产生者加标记；优选路径粗实线带箭头；备份路径细虚线；被过滤的边置灰并断开
- 边上标注策略动作，如 `prepend ×5`、`AS-Path 6`、`仅 pl_global`
- 点 AS 节点展开成员设备与逐条会话（协议、对端、BFD、策略、shutdown）
- 底部给选路推导表：候选路径、AS-Path、策略动作、判定与落选原因

## 7. 边界与坑

1. **带外默认路由必须排除**。每台设备都有 `ip route 0.0.0.0/0 10.143.224.1`，是带外管理口的默认路由。不过滤掉会给每个节点多画一条假的出口边，整张图会糊。识别方式：下一跳落在带外管理网段。
2. **厂商语法**。dc09 全是 cisco_nx，优先只做这一种跑通；H3C / 华为 / Cisco XR 的 BGP 配置块结构不同，需各自 parser；飞塔拿不到配置备份，只能人工补。
3. **策略展开的完整性**。本期只处理 `match ip address prefix-list` + `set as-path prepend / local-preference / metric / weight`。community-filter、as-path-filter、嵌套 route-map 先标记为"未解析"，不要静默当成全放行。
4. **数据新鲜度**。配置备份与 SNMP 采集是两个时间点，会话边上要标来源配置的时间，避免拿旧配置解释新现象。
5. **推导与实际的偏差**。L2 推导假设配置生效且会话 Established。配了未 shutdown 但实际 Down 的会话、对端策略导致的不对称，都要等 L3 对照数据接入才能发现。图上应明示"这是配置推导结果，非实际转发状态"。
6. **成对设备的 AS 内差异**。同 AS 两台设备的 peer 不一定对称（如 csw1 有 6 个 shutdown 的 peer）。聚合节点上需要标注"成员间配置不一致"，避免聚合掩盖问题。

## 9. OSPF 域的对接（dc07 实证）

dc07 的协议边界和 dc09 完全不同，现有"节点=AS、边=BGP"的模型必须扩展。

### 9.1 架构差异

| | dc09 | dc07 |
|---|---|---|
| AS 结构 | 每个角色对独立 AS（42000900xx） | 整个机房一个 AS 65107 |
| 汇聚 csw | BGP（AS 4200090011），rsw 是 eBGP 邻居 | `bgp feature disabled`，纯 OSPF |
| 接入侧 | eBGP | OSPF，按 MDU 划 area（0.0.0.1、0.0.0.7…），csw1 上 111 个接口、105+ 邻居 |
| BGP 说话人 | bbs / csw / bds / fw / vpn / cbs / pcs | 只有 bbs1、bbs2（AS 65107）；cbs1 是独立 AS 4200070104 |
| 默认路由 | pcs `network 0.0.0.0/0` 注入 BGP | pcs 静态默认经 `redistribute static` 注入 OSPF（tag 1000） |

dc07 实测：csw1/csw2、bds1 的 `show feature` 里 bgp 均为 disabled，OSPF 跑在 area 0（对接 bbs/bds/csw2）和 105 个 MDU area 上。

### 9.2 边界与注入口

- **bbs1/bbs2_dc07（AS 65107）**：
  ```
  router ospf 1
    redistribute bgp 65107 route-map rp_dc07_bgp_to_ospf
  route-map rp_dc07_bgp_to_ospf permit 20
    match ip address prefix-list pl_dc07_bgp_to_ospf   # 约 70 条
    set metric-type type-1
  ```
  BGP 配置里**没有 redistribute ospf**，所以是单向灌入：BGP → OSPF，OSPF 域内学到的不会回灌给 BGP。
- **pcs1_dc07**：`ip route 0.0.0.0/0 Ethernet1/47 183.84.9.73 track 1 tag 1000` +
  `redistribute static route-map rp_static_to_ospf`（只 match `pl_default`）。
- **bds1_dc07**：纯 OSPF，默认路由从 pcs 学到 `[110/14]`，再以 `[110/19]` 传给 csw。bbs 的 prefix-list 里没有 `0.0.0.0/0`，**默认路由不经过 bbs**。

### 9.3 关键发现：OSPF tag 保留了源 AS

csw 上 `show ip route ospf` 实测：

```
9.234.1.0/24    [110/6]  via 172.20.200.126/134 (bbs1/bbs2)  tag 4200090000
10.2.0.0/16     [110/6]                                          tag 4200050000
172.26.0.0/16   [110/11]                                         tag 4200070104
10.19.0.0/18    [110/11] via 172.20.200.66/70 (bds1)             tag 4200050000
```

tag 数值正好是源 AS。OSPF 里没有 AS-Path，这个 tag 是域内唯一的来源标记，图上必须带着它。

### 9.4 推导规则的变化

- **BGP 区**：仍按 AS-Path 长度 → localPref → MED 选路。
- **OSPF 区**：AS-Path 失效，改用 cost；等 cost 多条等价分担（实测默认路由 `ubest/mbest: 2/0`）。
- **跨边界**：按 route-map + prefix-list 过滤，`metric-type 1` 时外部 metric 累加内部 cost；源 AS 写入 tag。
- **单向性**：BGP→OSPF 有，OSPF→BGP 无。图上要把这条方向标出来，避免误以为接入侧网段会被宣告出去。

### 9.5 实例：三个前缀在 dc07 的路径

| 前缀 | 路径 | 依据 |
|---|---|---|
| `0.0.0.0/0` | pcs 静态 → OSPF → bds `[110/14]` → csw `[110/19]` → MDU area → rsw | bbs 的 `pl_dc07_bgp_to_ospf` 不含 0/0 |
| `172.21.32.0/19` | dc09 bbs → eBGP → bbs_dc07 → OSPF tag 4200090000 → csw → rsw | bbs 重分发 |
| `10.19.0.0/18` | 云 → dc05 中转 → bbs_dc07 → OSPF tag 4200050000 → csw | 实测 tag 为 dc05 的 AS |

另外 csw 上有浮动静态 `ip route 10.48.0.0/16 Eth6/34 172.20.200.126 200`（AD 200，经 bbs 备用），优先级低于 OSPF（110），只在 OSPF 失效时生效。

### 9.6 图上的表达

- dc07 从黑盒外部节点改为**可展开节点**：bbs（BGP 边界）/ csw（OSPF ABR）/ bds / pcs / cbs / rsw 聚合。
- OSPF 边用点线 + area 标注；重分发边用 ⇄ 图标并标 `tag 4200090000`。
- csw 上 105 个 MDU area 聚合成一个「接入域」节点，展开后按 area 列（每个 area 通常 2 台 rsw）。
- 边上标注度量口径：BGP 边写 AS-Path 长度，OSPF 边写 cost。

## 10. 后续：L3 对照

推导结果落表后，接入 `routes`（proto=14 为 BGP）或 `show ip bgp <prefix>` 做对照：

- 推导优选 = 实际 best → 绿色，配置与现网一致
- 推导优选 ≠ 实际 best → 红色，存在配置之外的因素（会话 Down、对端策略、手工干预）
- 这一层是巡检价值最大的地方，但依赖 L1-L2 先把"应该怎么走"算准
