"""
L3 逻辑拓扑组装：把 data/l3_router 下「一设备一文件」的解析结果聚合成前端可渲染的域视图。

阶段划分（docs/l3_topology_design.md §1）：
    解析  func_router.collect_and_update_router  本端事实，写 data/l3_router/<ip>.json
    组装  本模块                                  跨设备配对，产出 nodes / sessions / layers
    查询  api.api_l3                              GET /api/l3/domains[/{key}]

组装只读 get_router_data() 的合并结果，不写回任何文件；解析产物更新后全量重建即可。
字段语义与前端 demo（chen_vue/src/view/pages/demo/test2.vue）保持一致：
    nodes[].group_key / asn / name / sub / kind / layer_no / external /
              children_domain / alias_missing / layer_missing / internal_link / members[]
    sessions[].id / a / b / proto / links / admin_down / attrs
attrs 键不存在即未知，不写 null / 0 占位；值不一致的键不写并打 policy_diff。
"""
import logging
import re
from collections import defaultdict

from function_policy.func_router import get_router_data

logger = logging.getLogger(__name__)


# ============================================================
# 富化规则（conf/topo_labels.yaml 就绪前的内置版本）
# ============================================================

# 设计文档 §2.3：rsw / asw 并入接入域，避免汇聚下每台交换机单独成节点
ROLE_MAP = {"rsw": "access", "asw": "access"}

ROLE_LABELS = {
    "cbs": {"name": "核心交换机", "kind": "border", "layer_no": 1},
    "pcs": {"name": "生产核心", "kind": "border", "layer_no": 1},
    "edr": {"name": "出口路由器", "kind": "border", "layer_no": 1},
    "bbr": {"name": "骨干路由器", "kind": "border", "layer_no": 1},
    "bbs": {"name": "骨干交换机", "kind": "backbone", "layer_no": 2},
    "bds": {"name": "数据交换机", "kind": "backbone", "layer_no": 3},
    "csw": {"name": "汇聚交换机", "kind": "backbone", "layer_no": 4},
    "dsw": {"name": "汇聚交换机", "kind": "backbone", "layer_no": 4},
    "access": {"name": "接入域", "kind": "access", "layer_no": 5},
    "oob": {"name": "带外管理", "kind": "access", "layer_no": 5},
    "fw": {"name": "防火墙", "kind": "security", "layer_no": 2},
    "vpn": {"name": "VPN 网关", "kind": "security", "layer_no": 2},
    "lvs": {"name": "负载均衡", "kind": "lb", "layer_no": 2},
    "ilvs": {"name": "负载均衡", "kind": "lb", "layer_no": 2},
}

# 前端画布分层；节点 layer_no 落在其中一层，layer_missing 的节点并入末层
DEFAULT_LAYERS = [
    {"no": 0, "label": "外部域（配置不可见）", "color": "#f4f6f8", "row_h": 80},
    {"no": 1, "label": "出口", "color": "#eef3f7", "row_h": 84},
    {"no": 2, "label": "安全 / 负载均衡", "color": "#f6f7f9", "row_h": 88},
    {"no": 3, "label": "数据骨干", "color": "#f7f8fa", "row_h": 88},
    {"no": 4, "label": "汇聚", "color": "#f8f9fb", "row_h": 88},
    {"no": 5, "label": "接入", "color": "#fafbfc", "row_h": 88},
]

# 单侧可聚合的标量属性：多行值完全一致才写入
SCALAR_KEYS = (
    "area", "cost", "ospf_rid",
    "local_asn", "remote_asn", "local_as", "ebgp_multihop",
    "timers", "update_source", "neighbor_desc", "vrf",
    "next_hop_self", "circuit_code",
)
POLICY_KEYS = ("policy_in", "policy_out")


# ============================================================
# 设备事实（本端）
# ============================================================

def _derive_domain(sysname):
    """与 func_router._derive_domain 一致：cbs1_dc09_m01 → dc09，提取不到为 unknown"""
    m = re.search(r'(?:^|_)(dc\d+)(?:_|$)', sysname or "", re.IGNORECASE)
    if m:
        return m.group(1).lower()
    return "unknown"


def _derive_role(sysname):
    """sysname 前缀即角色；rsw / asw 归并入 access，全数字前缀返回 None 走兜底"""
    m = re.match(r'^([A-Za-z]+)', sysname or "")
    if not m:
        return None
    role = m.group(1).lower()
    return ROLE_MAP.get(role, role)


def _pick(bgp_procs, ospf_procs):
    bgp = next((p for p in bgp_procs if not p.get("vrf")), None)
    if bgp is None and bgp_procs:
        bgp = bgp_procs[0]
    ospf = next((p for p in ospf_procs if not p.get("vrf")), None)
    if ospf is None and ospf_procs:
        ospf = ospf_procs[0]
    return bgp, ospf


def _build_facts(merged):
    """l3_router → {device_ip: fact}，并固化 group_key（domain:asn 优先，其次 domain:role）"""
    meta = {d.get("ip"): d for d in (merged.get("devices") or [])}
    facts = {}

    for row in merged.get("l3_router") or []:
        ip = row.get("device_ip")
        if not ip:
            continue
        info = meta.get(ip) or {}
        sysname = row.get("sysname") or info.get("sysname") or ""
        routers = row.get("routers") or []
        bgp, ospf = _pick(
            [r for r in routers if r.get("type") == "bgp"],
            [r for r in routers if r.get("type") == "ospf"],
        )

        domain = _derive_domain(sysname)
        role = _derive_role(sysname)
        asn = bgp.get("asn") if bgp else None

        if asn is not None:
            group_key = "{}:{}".format(domain, asn)
        elif role:
            group_key = "{}:{}".format(domain, role)
        else:
            # 兜底单机成节点，不与其他未知设备合并
            group_key = "{}:dev:{}".format(domain, sysname or ip)

        fact = {
            "ip": ip,
            "sysname": sysname,
            "vendor": row.get("vendor") or info.get("vendor") or "",
            "domain": domain,
            "role": role,
            "asn": asn,
            "group_key": group_key,
            "router_id": (bgp or {}).get("router_id") or (ospf or {}).get("router_id"),
            "has_bgp": bgp is not None,
            "has_ospf": ospf is not None,
            "config_time": info.get("config_time"),
            "collect_time": info.get("collect_time"),
        }
        facts[ip] = fact

    return facts


# ============================================================
# 边聚合
# ============================================================

def _is_peer_key(key):
    return ":peer:" in key


def _order_pair(a, b):
    """外部节点固定放在 b 端；其余按字典序，保证同一条边只出现一次"""
    a_peer, b_peer = _is_peer_key(a), _is_peer_key(b)
    if a_peer != b_peer:
        return (b, a) if a_peer else (a, b)
    return (a, b) if a <= b else (b, a)


class _EdgeAgg:
    """按 (domain, a, b, proto) 聚合边；links 用 unit 去重，双侧采到的镜像会话只算一条"""

    def __init__(self):
        self.items = {}

    def add(self, domain, a, b, proto, row=None, unit=None, both_sides=False):
        a, b = _order_pair(a, b)
        key = (domain, a, b, proto)
        item = self.items.get(key)
        if item is None:
            item = {
                "domain": domain, "a": a, "b": b, "proto": proto,
                "units": set(), "rows": [], "down": 0,
                "both_sides": False, "no_local_if": False,
            }
            self.items[key] = item
        if unit is not None:
            item["units"].add(unit)
        if row is not None:
            item["rows"].append(row)
            if row.get("admin_down"):
                item["down"] += 1
            if not row.get("local_if"):
                item["no_local_if"] = True
        if both_sides:
            item["both_sides"] = True
        return item

    def finalize(self, members):
        """把聚合中间态转成 sessions[]：attrs 合并、both_sides / only_members / policy_diff"""
        sessions = []
        for (domain, a, b, proto), item in self.items.items():
            rows = item["rows"]
            attrs = {}

            bfd_rows = [r for r in rows if (r.get("attrs") or {}).get("bfd")]
            if bfd_rows:
                attrs["bfd"] = True
                if len(bfd_rows) != len(rows):
                    attrs["bfd_partial"] = True

            if len(rows) >= 2:
                for key in POLICY_KEYS:
                    values = [(r.get("attrs") or {}).get(key) for r in rows]
                    present = [v for v in values if v is not None]
                    if not present:
                        continue
                    if len(present) == len(rows) and len(set(present)) == 1:
                        attrs[key] = present[0]
                    else:
                        attrs["policy_diff"] = True

            for key in SCALAR_KEYS:
                values = [(r.get("attrs") or {}).get(key) for r in rows]
                if values and values[0] is not None and all(v == values[0] for v in values):
                    attrs[key] = values[0]

            if item["both_sides"]:
                attrs["both_sides"] = True

            # only_members：该端成员里只有部分设备在这个网段上被采到
            only = []
            for endpoint in (a, b):
                if _is_peer_key(endpoint):
                    continue
                total = len(members.get(endpoint) or [])
                active = {r.get("sysname") for r in rows
                          if r.get("group_key") == endpoint and r.get("sysname")}
                if active and 0 < len(active) < total:
                    only.extend(sorted(active))
            if only:
                attrs["only_members"] = only

            if item["no_local_if"]:
                attrs["no_local_if"] = True

            session = {
                "id": "{}:{}:{}:{}".format(domain, a, b, proto),
                "a": a, "b": b, "proto": proto,
                "links": len(item["units"]) or 1,
                "admin_down": bool(rows) and item["down"] == len(rows),
            }
            if attrs:
                session["attrs"] = attrs
            sessions.append(session)
        return sessions


# ============================================================
# 节点
# ============================================================

def _internal_node(group_key, fact, label):
    node = {"group_key": group_key, "external": False, "members": []}
    if fact["asn"] is not None:
        node["asn"] = str(fact["asn"])
    if label:
        node["name"] = label["name"]
        node["kind"] = label["kind"]
        node["layer_no"] = label["layer_no"]
    else:
        node["layer_missing"] = True
        node["alias_missing"] = True
    # 同组可能有不同角色前缀（rsw/asw 归并），第一个出现角色的展示名保留
    node["_role"] = fact["role"]
    return node


def _peer_node(domain, asn, addr, children_domain):
    """外部 / 跨域对端节点：没有配置可看，固定 external + layer 0"""
    suffix = str(asn) if asn is not None else addr
    key = "{}:peer:{}".format(domain, suffix)
    node = {
        "group_key": key, "external": True, "kind": "external",
        "layer_no": 0, "alias_missing": True, "members": [],
    }
    if asn is not None:
        node["asn"] = str(asn)
        node["sub"] = "AS{}".format(asn)
    elif addr:
        node["sub"] = addr
    if children_domain:
        node["children_domain"] = children_domain
    return node


def _add_member(node, fact):
    member = {"sysname": fact["sysname"], "ip": fact["ip"]}
    if fact["router_id"]:
        member["rid"] = str(fact["router_id"])
    node["members"].append(member)


# ============================================================
# 组装
# ============================================================

def _index(facts):
    """peer_addr → 已采集设备；同域 ASN → group_key"""
    by_ip = {f["ip"]: f for f in facts.values()}
    asn_group = {}
    for f in facts.values():
        if f["asn"] is not None:
            asn_group[(f["domain"], f["asn"])] = f["group_key"]
    return by_ip, asn_group


def _build_graph(facts, merged):
    by_ip, asn_group = _index(facts)
    edges = _EdgeAgg()
    intra = {}          # group_key → 'ibgp' / 'ospf'
    peer_nodes = {}     # group_key → node（外部 / 跨域）

    def mark_intra(group_key, kind):
        if intra.get(group_key) != "ibgp":
            intra[group_key] = kind

    def register_peer(domain, asn, addr, children_domain):
        node = _peer_node(domain, asn, addr, children_domain)
        existing = peer_nodes.get(node["group_key"])
        if existing:
            if children_domain and not existing.get("children_domain"):
                existing["children_domain"] = children_domain
            return existing["group_key"]
        peer_nodes[node["group_key"]] = node
        return node["group_key"]

    # ---------- BGP ----------
    for row in merged.get("l3_router_peer") or []:
        if row.get("proto") == "ospf":
            continue
        fact = facts.get(row.get("ip"))
        peer_addr = row.get("peer_addr")
        if not fact or not peer_addr:
            continue

        attrs = row.get("attrs") or {}
        remote_asn = attrs.get("remote_asn")
        domain = fact["domain"]
        local_group = fact["group_key"]
        target = by_ip.get(peer_addr)

        if target is not None:
            if target["domain"] == domain:
                if target["group_key"] == local_group:
                    mark_intra(local_group, "ibgp")
                    continue
                b_key = target["group_key"]
            else:
                # 跨域：本域视角只看到对端，作为外部节点，标注 children_domain 供下钻
                b_key = register_peer(
                    domain,
                    remote_asn if remote_asn is not None else target["asn"],
                    peer_addr,
                    target["domain"],
                )
        elif remote_asn is not None:
            if remote_asn == fact["asn"]:
                mark_intra(local_group, "ibgp")
                continue
            same_domain = asn_group.get((domain, remote_asn))
            if same_domain and same_domain != local_group:
                b_key = same_domain
            else:
                b_key = register_peer(domain, remote_asn, peer_addr, None)
        else:
            b_key = register_peer(domain, None, peer_addr, None)

        if row.get("local_ip"):
            unit = ("ip",) + tuple(sorted((row["local_ip"], peer_addr)))
        else:
            unit = ("sid", row.get("session_id") or (fact["ip"], peer_addr))

        proto = row.get("proto") or ("ibgp" if remote_asn == fact["asn"] else "ebgp")
        edges.add(
            domain, local_group, b_key, proto,
            row=dict(row, group_key=local_group), unit=unit,
        )

    # ---------- OSPF ----------
    nets = defaultdict(list)
    seen = set()
    for row in merged.get("l3_router_peer") or []:
        if row.get("proto") != "ospf":
            continue
        fact = facts.get(row.get("ip"))
        net_addr = row.get("net_addr")
        if not fact or not net_addr:
            continue
        area = (row.get("attrs") or {}).get("area")
        net_key = (net_addr, area)
        dedupe = (row.get("ip"), row.get("local_if"), net_key)
        if dedupe in seen:
            continue
        seen.add(dedupe)
        nets[net_key].append((fact, row))

    for (net_addr, area), items in nets.items():
        by_group = defaultdict(list)
        for fact, row in items:
            by_group[fact["group_key"]].append((fact, row))

        if len(by_group) == 1:
            group_key = next(iter(by_group))
            if len({fact["ip"] for fact, _ in items}) >= 2:
                mark_intra(group_key, "ospf")
            continue

        groups = sorted(by_group)
        for i, g1 in enumerate(groups):
            for g2 in groups[i + 1:]:
                f1, _ = by_group[g1][0]
                f2, _ = by_group[g2][0]
                rows1 = [dict(r, group_key=g1) for _, r in by_group[g1]]
                rows2 = [dict(r, group_key=g2) for _, r in by_group[g2]]

                if f1["domain"] == f2["domain"]:
                    edges.add(
                        f1["domain"], g1, g2, "ospf",
                        row=rows1[0], unit=(net_addr, area), both_sides=True,
                    )
                    for r in rows1[1:] + rows2:
                        edges.add(f1["domain"], g1, g2, "ospf", row=r)
                else:
                    # 跨域 OSPF：两端各在自己的域里看到一个外部对端
                    b1 = register_peer(f1["domain"], None, f2["ip"], f2["domain"])
                    edges.add(
                        f1["domain"], g1, b1, "ospf",
                        row=rows1[0], unit=(net_addr, area), both_sides=True,
                    )
                    for r in rows1[1:]:
                        edges.add(f1["domain"], g1, b1, "ospf", row=r)

                    b2 = register_peer(f2["domain"], None, f1["ip"], f1["domain"])
                    edges.add(
                        f2["domain"], g2, b2, "ospf",
                        row=rows2[0], unit=(net_addr, area), both_sides=True,
                    )
                    for r in rows2[1:]:
                        edges.add(f2["domain"], g2, b2, "ospf", row=r)

    return edges, intra, peer_nodes


def build_domains():
    """全量组装，返回 {domain: 域视图}；供单域查询与列表共用"""
    merged = get_router_data()
    facts = _build_facts(merged)
    if not facts:
        return {}

    edges, intra, peer_nodes = _build_graph(facts, merged)

    # 节点：按 group_key 聚合成员
    domains = {}

    def ensure_domain(key):
        if key not in domains:
            domains[key] = {
                "domain": {"key": key},
                "layers": [dict(x) for x in DEFAULT_LAYERS],
                "nodes": [], "sessions": [],
            }
        return domains[key]

    node_by_key = {}
    members = defaultdict(list)
    for fact in facts.values():
        view = ensure_domain(fact["domain"])
        key = fact["group_key"]
        node = node_by_key.get(key)
        if node is None:
            node = _internal_node(key, fact, ROLE_LABELS.get(fact["role"] or ""))
            view["nodes"].append(node)
            node_by_key[key] = node
        _add_member(node, fact)
        members[key].append(fact["sysname"])

    # 外部 / 跨域节点挂到所属域
    for key, node in peer_nodes.items():
        domain = node["group_key"].split(":", 1)[0]
        view = ensure_domain(domain)
        view["nodes"].append(node)

    sessions = edges.finalize(members)
    for session in sessions:
        view = domains.get(session["id"].split(":", 1)[0])
        if view is not None:
            view["sessions"].append(session)

    # 节点内部互联形态：ibgp / ospf / none，三种都可能出现
    for key, node in node_by_key.items():
        node["internal_link"] = intra.get(key, "none")
        node.pop("_role", None)

    _fill_domain_meta(domains, facts)
    return domains


def _fill_domain_meta(domains, facts):
    """domain.metric / config_ts / collect_ts / label：聚合域内设备事实"""
    stats = defaultdict(lambda: {"bgp": 0, "ospf": 0, "config_ts": None, "collect_ts": None})
    for fact in facts.values():
        s = stats[fact["domain"]]
        if fact["has_bgp"]:
            s["bgp"] += 1
        if fact["has_ospf"]:
            s["ospf"] += 1
        ct, lt = fact.get("config_time"), fact.get("collect_time")
        if ct and (s["config_ts"] is None or str(ct) > str(s["config_ts"])):
            s["config_ts"] = ct
        if lt and (s["collect_ts"] is None or lt > s["collect_ts"]):
            s["collect_ts"] = lt

    for key, view in domains.items():
        s = stats.get(key, {})
        metric = "bgp" if s.get("bgp", 0) > s.get("ospf", 0) else "ospf"
        view["domain"].update({
            "label": "{} · {}".format(key, metric.upper()),
            "metric": metric,
            "config_ts": str(s["config_ts"]) if s.get("config_ts") else None,
            "collect_ts": str(s["collect_ts"]) if s.get("collect_ts") else None,
            "device_count": sum(1 for f in facts.values() if f["domain"] == key),
        })


def get_domains():
    """域列表，按设备数倒序"""
    domains = build_domains()
    result = []
    for view in domains.values():
        domain = view["domain"]
        result.append({
            "key": domain["key"],
            "label": domain.get("label"),
            "metric": domain.get("metric"),
            "device_count": domain.get("device_count"),
            "node_count": len(view["nodes"]),
            "session_count": len(view["sessions"]),
            "config_ts": domain.get("config_ts"),
            "collect_ts": domain.get("collect_ts"),
        })
    result.sort(key=lambda x: (-(x["device_count"] or 0), x["key"]))
    return result


def get_domain_topology(key):
    """单域视图；不存在或没有采集数据返回 None"""
    view = build_domains().get(key)
    if not view:
        return None
    # 保持前端 mock 的域对象结构
    view["origins"] = []
    view["prefixes"] = []
    return view
