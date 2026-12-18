"""
L3 逻辑拓扑组装：把数据库 l3_router / l3_router_peer / l3_policy 的解析结果聚合成前端可渲染的域视图。

阶段划分（docs/l3_topology_design.md §1）：
    解析  func_router.collect_and_update_router  本端事实，写入 l3_router / l3_router_peer / l3_policy
    组装  本模块                                  跨设备配对，产出 nodes / sessions / layers
    查询  api.api_l3                              GET /api/l3/domains[/{key}]

组装只读 get_router_data() 的合并结果，不写回任何文件；解析产物更新后全量重建即可。
字段语义与前端 demo（chen_vue/src/view/pages/demo/test2.vue）保持一致：
    nodes[].group_key / asn / name / sub / layer_no / external /
              children_domain / alias_missing / layer_missing / internal_link / members[]
    sessions[].id / a / b / proto / links / admin_down / attrs
attrs 键不存在即未知，不写 null / 0 占位；值不一致的键不写并打 policy_diff。
"""
import ipaddress
import json
import logging
import re
from collections import defaultdict
from pathlib import Path

import yaml

from function_policy.func_router import get_router_data
from tables.PrefixListDB import PrefixListDB

logger = logging.getLogger(__name__)

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "topo_labels.yaml"

# 层带配色 / 高度：配置里不配样式，按层序循环取
LAYER_COLORS = ("#f4f6f8", "#eef3f7", "#f6f7f9", "#eef3f7", "#f6f7f9", "#f4f6f8", "#f7f8fa")
LAYER_ROW_H = 84

_cfg_cache = {"path": None, "mtime": None, "data": None}


# ============================================================
# 规则配置（config/topo_labels.yaml）
# ============================================================

def _load_labels():
    """读取 config/topo_labels.yaml；按文件 mtime 缓存，改完规则无需重启刷新"""
    try:
        st = CONFIG_PATH.stat()
    except OSError as err:
        logger.error("读取规则文件 %s 失败: %s", CONFIG_PATH, err)
        return {}
    if (_cfg_cache["path"] == str(CONFIG_PATH)
            and _cfg_cache["mtime"] == st.st_mtime
            and _cfg_cache["data"] is not None):
        return _cfg_cache["data"]
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception as err:
        logger.error("解析规则文件 %s 失败: %s", CONFIG_PATH, err)
        return {}
    _cfg_cache.update(path=str(CONFIG_PATH), mtime=st.st_mtime, data=data)
    return data


def _rule_enabled(rule):
    return rule.get("enabled", True) is not False


def _sorted_rules(rules):
    return sorted((r for r in (rules or []) if _rule_enabled(r)),
                  key=lambda r: -(r.get("priority") or 0))


def _match_pattern(pattern, value):
    if pattern is None:
        return None
    if value is None:
        return None
    try:
        return re.search(pattern, str(value))
    except re.error as err:
        logger.error("规则正则非法 %r: %s", pattern, err)
        return None


def _expand_template(template, **values):
    if template is None:
        return None
    out = str(template)
    for key, val in values.items():
        out = out.replace("{" + key + "}", "" if val is None else str(val))
    return out


def _resolve_domain(fact, domain_rules):
    """domain_rules 匹配；未命中沿用解析阶段的 domain"""
    fields = {
        "sysname": fact.get("sysname"),
        "ip": fact.get("ip"),
        "role": fact.get("role"),
        "alias": fact.get("alias"),
    }
    for rule in _sorted_rules(domain_rules):
        m = _match_pattern(rule.get("pattern"), fields.get(rule.get("match_field") or "sysname"))
        if not m:
            continue
        key = rule.get("domain_key")
        if not key or key == "$inherit":
            return fact["_default_domain"]
        if "$" in key:
            key = re.sub(r'\$(\d+)', lambda g: m.group(int(g.group(1))) or "", key)
        return str(key).lower()
    return fact["_default_domain"]


def _resolve_layer(fact, layer_rules):
    """layer_rules 匹配 -> (layer_no, name, layer_missing, rule_key)

    rule_key 用来区分同一 layer_no 下的不同规则（cbs / pcs 同在 1 层但是不同节点）
    """
    for rule in _sorted_rules(layer_rules):
        m = _match_pattern(rule.get("pattern"), fact.get("sysname"))
        if not m:
            continue
        layer_no = rule.get("layer_no")
        fallback = rule.get("pattern") == ".*"
        name = rule.get("name_template")
        rule_key = rule.get("group_key") or name or rule.get("pattern") or str(layer_no)
        return layer_no, name, fallback, rule_key
    return None, None, True, None


def _resolve_peer(domain, asn, addr, peer_rules):
    """peer_rules 匹配 -> 外部节点描述；无匹配规则时按 ASN/IP 兜底"""
    for rule in _sorted_rules(peer_rules):
        if rule.get("match_asn") is not None:
            if asn is None:
                continue
            if not _match_pattern(rule.get("match_asn"), asn):
                continue
        if rule.get("match_ip") is not None:
            if not addr:
                continue
            if not _match_pattern(rule.get("match_ip"), addr):
                continue
        return _peer_from_rule(rule, domain, asn, addr)

    # 没有配置能命中：沿用原行为
    key = str(asn) if asn is not None else addr
    return {
        "key": "{}:peer:{}".format(domain, key),
        "domain": domain,
        "layer_no": 0,
        "sort": None,
        "name": None,
        "sub": "AS{}".format(asn) if asn is not None else addr,
        "asn": asn,
    }


def _peer_from_rule(rule, domain, asn, addr):
    dedupe = rule.get("dedupe_key") or "asn"
    if dedupe == "asn" and asn is not None:
        key = str(asn)
    elif dedupe == "ip_prefix" and addr:
        prefix_len = rule.get("ip_prefix_len") or 24
        try:
            key = str(ipaddress.ip_network("{}/{}".format(addr, prefix_len), strict=False))
        except ValueError:
            key = addr
    else:
        key = str(asn) if asn is not None and dedupe == "asn" else (addr or str(asn))

    domain_key = rule.get("domain_key")
    target_domain = domain if not domain_key or domain_key == "inherit" else str(domain_key)

    node_key = _expand_template(
        rule.get("node_key_template") or "{domain}:peer:{key}",
        domain=target_domain, key=key,
    )
    name = _expand_template(rule.get("name_template"), domain=target_domain, key=key)
    sub = _expand_template(rule.get("sub_template"), domain=target_domain, key=key)
    return {
        "key": node_key,
        "domain": target_domain,
        "layer_no": rule.get("layer_no", 0),
        "sort": rule.get("sort"),
        "name": name,
        "sub": sub,
        "asn": asn,
    }


def _layer_defs(cfg):
    """layer_rules 推导出层带定义：{layer_no: {no, label, color, row_h}}"""
    names = defaultdict(list)
    for rule in _sorted_rules(cfg.get("layer_rules")):
        no = rule.get("layer_no")
        if no is None:
            continue
        name = rule.get("name_template") or "第 {} 层".format(no)
        if name not in names[no]:
            names[no].append(name)
    labels = {no: " / ".join(ns) for no, ns in names.items()}
    for rule in _sorted_rules(cfg.get("peer_rules")):
        no = rule.get("layer_no", 0)
        labels.setdefault(no, rule.get("layer_name") or "外部域")
    defs = {}
    for idx, no in enumerate(sorted(labels)):
        defs[no] = {
            "no": no,
            "label": labels[no],
            "color": LAYER_COLORS[idx % len(LAYER_COLORS)],
            "row_h": LAYER_ROW_H,
        }
    return defs

# role 归一化：供 domain_rules / layer_rules 的 match_field: role 使用
ROLE_MAP = {"rsw": "access", "asw": "access"}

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


def _build_facts(merged, cfg):
    """l3_router → {device_ip: fact}；按 domain_rules / layer_rules 定域、定层、定 group_key"""
    meta = {d.get("ip"): d for d in (merged.get("devices") or [])}
    facts = {}
    domain_rules = cfg.get("domain_rules")
    layer_rules = cfg.get("layer_rules")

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
        # 没跑 BGP/OSPF 的设备不进拓扑，避免无协议设备把域和节点带出来
        if bgp is None and ospf is None:
            continue

        role = _derive_role(sysname)
        asn = bgp.get("asn") if bgp else None
        base = {
            "ip": ip,
            "sysname": sysname,
            "role": role,
            "_default_domain": _derive_domain(sysname),
        }
        domain = _resolve_domain(base, domain_rules)
        base["domain"] = domain
        layer_no, layer_name, layer_missing, layer_rule_key = _resolve_layer(base, layer_rules)
        if layer_no is None:
            layer_no = 99
        # 同域同层、且命中同一条 layer_rules 的设备合并成一个节点；
        # 同层不同规则（如 cbs 与 pcs 都在 layer_no=1）各自成节点
        group_key = "{}:layer:{}:{}".format(domain, layer_no, layer_rule_key or layer_no)

        fact = {
            "ip": ip,
            "sysname": sysname,
            "vendor": row.get("vendor") or info.get("vendor") or "",
            "domain": domain,
            "role": role,
            "asn": asn,
            "layer_no": layer_no,
            "layer_name": layer_name,
            "layer_missing": layer_missing,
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


def _normalize_area(area):
    """OSPF area 归一化：不同厂商输出 0 / 0.0.0.0 / 0.0.0.1，统一成整数字符串再配对"""
    if area is None:
        return None
    text = str(area).strip()
    try:
        if "." in text:
            return str(int(ipaddress.IPv4Address(text)))
        return str(int(text))
    except ValueError:
        return text


def _order_pair(a, b):
    """外部节点固定放在 b 端；其余按字典序，保证同一条边只出现一次"""
    a_peer, b_peer = _is_peer_key(a), _is_peer_key(b)
    if a_peer != b_peer:
        return (b, a) if a_peer else (a, b)
    return (a, b) if a <= b else (b, a)


def _link_detail(proto, unit, rows):
    """单条物理链路明细：BGP 取一端配置并补镜像端设备名；OSPF 一条网段列出网段上各设备"""
    rows = [r for r in rows if r]
    d = {}
    if proto == "ospf":
        d["net_addr"] = unit[0]
        if unit[1] is not None:
            d["area"] = unit[1]
        ends = []
        for r in rows:
            end = {}
            for k in ("group_key", "sysname", "ip", "local_if", "local_ip"):
                if r.get(k):
                    end[k] = r[k]
            if end:
                ends.append(end)
        d["ends"] = ends
    else:
        # 双侧都采到同一 physical link 时只有一条 unit，本端优先取带 local_if 的行
        prim = next((r for r in rows if r.get("local_if")), rows[0] if rows else {})
        for k in ("sysname", "ip", "local_if", "local_ip", "peer_addr"):
            if prim.get(k):
                d[k] = prim[k]
        mirror = None
        if prim.get("peer_addr"):
            mirror = next(
                (r for r in rows if r is not prim and r.get("local_ip") == prim["peer_addr"]),
                None,
            )
        if mirror:
            if mirror.get("sysname"):
                d["peer_sysname"] = mirror["sysname"]
            if mirror.get("local_if"):
                d["peer_if"] = mirror["local_if"]
    if any(r.get("admin_down") for r in rows):
        d["admin_down"] = True
    return d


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
                "units": {}, "rows": [], "down": 0,
                "both_sides": False, "no_local_if": False,
            }
            self.items[key] = item
        if unit is not None:
            # unit 相同的行归同一条物理链路（BGP 双侧镜像行、OSPF 同一网段的各设备行）
            item["units"].setdefault(unit, [])
            if row is not None:
                item["units"][unit].append(row)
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

            details = [
                _link_detail(proto, unit, unit_rows)
                for unit, unit_rows in item["units"].items()
            ]
            session = {
                "id": "{}:{}:{}:{}".format(domain, a, b, proto),
                "a": a, "b": b, "proto": proto,
                "links": len(details) or 1,
                "admin_down": bool(rows) and item["down"] == len(rows),
            }
            if details:
                session["links_detail"] = details
            if attrs:
                session["attrs"] = attrs
            sessions.append(session)
        return sessions


# ============================================================
# 节点
# ============================================================

def _internal_node(group_key, fact, layer_label=None):
    node = {"group_key": group_key, "external": False, "members": []}
    if fact["asn"] is not None:
        node["asn"] = str(fact["asn"])
    node["layer_no"] = fact["layer_no"]
    name = fact.get("layer_name") or layer_label
    if name:
        node["name"] = name
    if fact.get("layer_missing"):
        node["layer_missing"] = True
        node["alias_missing"] = True
    return node


def _peer_node(domain, asn, addr, children_domain, peer_rules):
    """外部 / 跨域对端节点：按 peer_rules 去重、命名、归域、归层"""
    spec = _resolve_peer(domain, asn, addr, peer_rules)
    node = {
        "group_key": spec["key"],
        "external": True,
        "layer_no": spec.get("layer_no", 0),
        "members": [],
        "_domain": spec.get("domain") or domain,
    }
    if spec.get("sort") is not None:
        node["sort"] = spec["sort"]
    if spec.get("name"):
        node["name"] = spec["name"]
    if spec.get("sub"):
        node["sub"] = spec["sub"]
    if asn is not None:
        node["asn"] = str(asn)
    if children_domain:
        node["children_domain"] = children_domain
    if not node.get("name"):
        node["alias_missing"] = True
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


def _build_graph(facts, merged, cfg):
    by_ip, asn_group = _index(facts)
    edges = _EdgeAgg()
    intra = {}          # group_key → 'ibgp' / 'ospf'
    peer_nodes = {}     # group_key → node（外部 / 跨域）
    peer_rules = cfg.get("peer_rules")

    def mark_intra(group_key, kind):
        if intra.get(group_key) != "ibgp":
            intra[group_key] = kind

    def register_peer(domain, asn, addr, children_domain):
        node = _peer_node(domain, asn, addr, children_domain, peer_rules)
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
            if same_domain:
                if same_domain == local_group:
                    mark_intra(local_group, "ibgp")
                    continue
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
        area = _normalize_area((row.get("attrs") or {}).get("area"))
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
                        edges.add(f1["domain"], g1, g2, "ospf", row=r, unit=(net_addr, area))
                else:
                    # 跨域 OSPF：两端各在自己的域里看到一个外部对端
                    b1 = register_peer(f1["domain"], None, f2["ip"], f2["domain"])
                    edges.add(
                        f1["domain"], g1, b1, "ospf",
                        row=rows1[0], unit=(net_addr, area), both_sides=True,
                    )
                    for r in rows1[1:]:
                        edges.add(f1["domain"], g1, b1, "ospf", row=r, unit=(net_addr, area))

                    b2 = register_peer(f2["domain"], None, f1["ip"], f1["domain"])
                    edges.add(
                        f2["domain"], g2, b2, "ospf",
                        row=rows2[0], unit=(net_addr, area), both_sides=True,
                    )
                    for r in rows2[1:]:
                        edges.add(f2["domain"], g2, b2, "ospf", row=r, unit=(net_addr, area))

    return edges, intra, peer_nodes


def _load_prefix_lists(ips):
    """按设备读 prefix_list_records：{(device_ip, pl_name): entries}

    getRecordsList 在 finally 里关闭 cursor/conn，所以每台设备都要新建实例。
    返回按 collected_at DESC 排序，同一设备同名列表只取最新一条。
    """
    pl_map = {}
    for ip in sorted(set(ips)):
        try:
            rows = PrefixListDB().getRecordsList({"device_ip": ip})
        except Exception as err:
            logger.error("查询 prefix_list_records 异常 %s: %s", ip, err)
            continue
        if rows == "failed":
            logger.error("查询 prefix_list_records 失败 %s", ip)
            continue
        for rec in rows or []:
            key = (rec.get("device_ip") or ip, rec.get("pl_name"))
            if key not in pl_map:
                pl_map[key] = rec.get("entries") or []
    return pl_map


def _prefix_list_match(entries):
    """prefix_list_records.entries -> plMatch 可用的条目字符串列表

    返回 (match, complete)；列表里有 deny 条目时语义无法用纯 match 列表表达，complete=False。
    entries 元素形如 {seq, action, prefix, ge?, le?}。
    """
    match = []
    complete = True
    for entry in entries or []:
        action = (entry.get("action") or "permit").lower()
        prefix = entry.get("prefix")
        if not prefix:
            continue
        if action == "deny":
            complete = False
            continue
        s = prefix
        if entry.get("ge") is not None:
            s += " ge {}".format(entry["ge"])
        if entry.get("le") is not None:
            s += " le {}".format(entry["le"])
        match.append(s)
    return match, complete


def _expand_policy_seq(row, ip, pl_map):
    """单条 l3_policy 记录 -> 前端 evalPolicy 用的一行 {seq, action, match, ...}"""
    attrs = row.get("attrs") or {}
    seq = {
        "seq": row.get("seq"),
        "action": row.get("action") or "permit",
    }
    unresolved = bool(row.get("unresolved"))
    match = []

    names = attrs.get("match_prefix_list") or []
    if names:
        seq["prefix_lists"] = list(names)
        for name in names:
            entries = pl_map.get((ip, name))
            if entries is None:
                # 该设备 prefix_list_records 里没有这条列表，无法展开
                unresolved = True
                continue
            expanded, complete = _prefix_list_match(entries)
            match.extend(expanded)
            if not complete:
                unresolved = True

    if attrs.get("match_acl"):
        # ACL 不在 prefix_list_records 里，暂不展开
        seq["match_acl"] = attrs["match_acl"]
        unresolved = True

    if not names and not attrs.get("match_acl"):
        # 没写 match = 匹配所有路由
        match = ["0.0.0.0/0 le 32"]
    seq["match"] = match

    prepend = attrs.get("set_prepend")
    if prepend:
        if len(set(prepend)) == 1:
            seq["prepend"] = len(prepend)
            seq["prependAs"] = str(prepend[0])
        else:
            # 混 ASN 的 prepend 前端表达不了，按未解析处理
            seq["prepend"] = len(prepend)
            unresolved = True
    if attrs.get("set_local_pref") is not None:
        seq["localPref"] = attrs["set_local_pref"]
    if attrs.get("set_med") is not None:
        seq["med"] = attrs["set_med"]
    if attrs.get("set_weight") is not None:
        seq["weight"] = attrs["set_weight"]
    if attrs.get("unsupported"):
        seq["unsupported"] = attrs["unsupported"]
    return seq, unresolved


def _build_policies(merged, facts):
    """按域聚合 l3_policy + prefix_list_records，展开成 {name: {seqs, unresolved?}}

    同名策略在不同设备上可能有差异（如 qcloud ccn 各节点 set_prepend 不同），
    这里取设备数最多的变体，差异只记日志。
    """
    rows_by_policy = defaultdict(lambda: defaultdict(list))  # (domain, name) -> ip -> l3_policy 行
    for row in merged.get("l3_policy") or []:
        ip = row.get("ip")
        fact = facts.get(ip)
        if not fact:
            continue
        rows_by_policy[(fact["domain"], row.get("policy_name"))][ip].append(row)

    if not rows_by_policy:
        return {}

    # 只查真正引用到 prefix-list 的设备，避免无谓的 DB 查询
    policy_ips = {
        row.get("ip")
        for by_ip in rows_by_policy.values()
        for rows in by_ip.values()
        for row in rows
        if (row.get("attrs") or {}).get("match_prefix_list")
    }
    pl_map = _load_prefix_lists(policy_ips)

    result = defaultdict(dict)
    for (domain, name), by_ip in rows_by_policy.items():
        variants = defaultdict(list)  # signature -> [(ip, seqs, unresolved)]
        for ip, rows in by_ip.items():
            seqs = []
            unresolved = False
            for row in sorted(rows, key=lambda r: (r.get("seq") is None, r.get("seq") or 0)):
                seq, bad = _expand_policy_seq(row, ip, pl_map)
                if bad:
                    unresolved = True
                seqs.append(seq)
            sig = json.dumps(seqs, sort_keys=True, ensure_ascii=False)
            variants[sig].append((ip, seqs, unresolved))

        best = max(variants.values(), key=lambda v: (len(v), sorted(x[0] for x in v)))
        if len(variants) > 1:
            logger.warning(
                "策略 %s 在域 %s 有 %d 个不同版本，取设备数最多的 %d 台版本",
                name, domain, len(variants), len(best),
            )
        _, seqs, unresolved = best[0]
        policy = {"seqs": seqs}
        if unresolved:
            policy["unresolved"] = True
        result[domain][name] = policy
    return result


def _load_router_data():
    """数据入口：从数据库三张表读取（func_router.get_router_data），规则加工不变"""
    return get_router_data()


def build_domains():
    """全量组装，返回 {domain: 域视图}；供单域查询与列表共用"""
    cfg = _load_labels()
    merged = _load_router_data()
    facts = _build_facts(merged, cfg)
    if not facts:
        return {}

    edges, intra, peer_nodes = _build_graph(facts, merged, cfg)
    layer_all = _layer_defs(cfg)

    # 节点：按 group_key 聚合成员
    domains = {}

    def ensure_domain(key):
        if key not in domains:
            domains[key] = {
                "domain": {"key": key},
                "layers": [],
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
            node = _internal_node(key, fact, (layer_all.get(fact["layer_no"]) or {}).get("label"))
            view["nodes"].append(node)
            node_by_key[key] = node
        _add_member(node, fact)
        members[key].append(fact["sysname"])

    # 外部 / 跨域节点挂到所属域
    for node in peer_nodes.values():
        domain = node.pop("_domain", None) or node["group_key"].split(":", 1)[0]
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

    # 层带：只保留本域节点实际用到的层，按 layer_no 排序
    for key, view in domains.items():
        used = sorted({n["layer_no"] for n in view["nodes"] if n.get("layer_no") is not None})
        for no in used:
            d = layer_all.get(no)
            if d is None:
                d = {"no": no, "label": "第 {} 层".format(no),
                     "color": LAYER_COLORS[no % len(LAYER_COLORS)], "row_h": LAYER_ROW_H}
            view["layers"].append(dict(d))

    _fill_domain_meta(domains, facts)
    policies = _build_policies(merged, facts)
    for key, view in domains.items():
        view["policies"] = policies.get(key, {})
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


def _merge_views(domains, selected):
    """多域合并：跨域对端节点还原成目标域真实节点，会话端点跟着重映射"""
    views = [domains[k] for k in selected]

    # 目标域内部节点索引：ASN / 成员 IP → group_key
    target_nodes = {}
    for k in selected:
        by_asn, by_ip = {}, {}
        for n in domains[k]["nodes"]:
            if n.get("external"):
                continue
            if n.get("asn") is not None:
                by_asn.setdefault(str(n["asn"]), n["group_key"])
            for m in n.get("members") or []:
                if m.get("ip"):
                    by_ip.setdefault(m["ip"], n["group_key"])
        target_nodes[k] = (by_asn, by_ip)

    remap = {}
    nodes = []
    seen_nodes = set()
    for view in views:
        for n in view["nodes"]:
            cd = n.get("children_domain")
            if n.get("external") and cd in target_nodes:
                by_asn, by_ip = target_nodes[cd]
                gk = None
                if n.get("asn") is not None:
                    gk = by_asn.get(str(n["asn"]))
                if gk is None:
                    peer_ip = n["group_key"].rsplit(":", 1)[-1]
                    gk = by_ip.get(peer_ip)
                if gk:
                    remap[n["group_key"]] = gk
                    continue
            if n["group_key"] in seen_nodes:
                continue
            seen_nodes.add(n["group_key"])
            nodes.append(dict(n))

    sessions = []
    by_pair = {}
    for view in views:
        for s in view["sessions"]:
            a = remap.get(s["a"], s["a"])
            b = remap.get(s["b"], s["b"])
            if a == b:
                continue
            if a > b:
                a, b = b, a
            pair = (a, b, s.get("proto"))
            if pair in by_pair:
                existing = by_pair[pair]
                if not existing.get("links_detail") and s.get("links_detail"):
                    existing["links_detail"] = s["links_detail"]
                    existing["links"] = s.get("links", existing.get("links"))
                continue
            ss = dict(s)
            ss["a"], ss["b"] = a, b
            by_pair[pair] = ss
            sessions.append(ss)

    layers = {}
    for view in views:
        for L in view["layers"]:
            layers.setdefault(L.get("no"), dict(L))
    layers = [layers[no] for no in sorted(layers, key=lambda x: (x is None, x))]

    metrics = [view["domain"].get("metric") for view in views]
    metric = "bgp" if "bgp" in metrics else (metrics[0] if metrics else "ospf")
    config_ts = [view["domain"].get("config_ts") for view in views if view["domain"].get("config_ts")]
    collect_ts = [view["domain"].get("collect_ts") for view in views if view["domain"].get("collect_ts")]
    policies = {}
    for view in views:
        policies.update(view.get("policies") or {})

    return {
        "domain": {
            "key": ",".join(selected),
            "label": " + ".join(view["domain"].get("label") or view["domain"].get("key") for view in views),
            "metric": metric,
            "config_ts": max(config_ts) if config_ts else None,
            "collect_ts": max(collect_ts) if collect_ts else None,
            "device_count": sum(view["domain"].get("device_count") or 0 for view in views),
        },
        "layers": layers,
        "nodes": nodes,
        "sessions": sessions,
        "origins": [],
        "prefixes": [],
        "policies": policies,
    }


def get_domains_topology(keys):
    """多域合并视图；keys 中无效的域忽略，全部无效返回 None"""
    domains = build_domains()
    selected = []
    for key in keys or []:
        if key in domains and key not in selected:
            selected.append(key)
    if not selected:
        return None
    if len(selected) == 1:
        view = domains[selected[0]]
        view["origins"] = []
        view["prefixes"] = []
        return view
    return _merge_views(domains, selected)
