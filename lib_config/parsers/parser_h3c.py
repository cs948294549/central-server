"""
H3C 配置解析器

支持解析 H3C 设备的路由策略配置：
  - ip ip-prefix    地址前缀列表
  - bgp             BGP 进程与邻居（本端事实）
  - ospf            OSPF 进程与启用接口（本端事实）
  - route_policy    route-policy 条目（if-match / apply）

H3C 配置语法与 Cisco NX-OS 的主要差异：
  BGP:   bgp <asn>  (非 router bgp)
         peer <ip> as-number <asn>  (非 neighbor remote-as)
         peer <ip> route-policy <name> import/export  (非 route-map in/out)
         address-family 下 peer enable 才启用邻居
  OSPF:  ospf <pid> → area <id> → network <ip> <wildcard>
         接口下 ospf <pid> area <area-id>
  route-policy:
         route-policy <name> permit node <seq>
         if-match ip-prefix <name>
         apply local-preference / as-path / cost
  前缀列表:
         ip ip-prefix <name> index <seq> permit/deny <ip> <len> [greater-equal <ge>] [less-equal <le>]
"""

import ipaddress
import re
import logging
from typing import Any, Dict, List, Optional
from lib_config.parsers.parser_base import BaseParser, register_parser
from lib_config.models import (
    PrefixListConfig,
    PrefixListEntry,
    Action,
)

logger = logging.getLogger(__name__)


@register_parser('h3c')
class H3CParser(BaseParser):
    """H3C 设备配置解析器"""

    def __init__(self, vendor: str, raw_cfg: str):
        super().__init__(vendor, raw_cfg)

    def _init_available_sections(self) -> None:
        self.available_sections = {
            'prefix_lists',
            'bgp',
            'ospf',
            'route_policy',
        }

    # ==================== 地址前缀列表 ====================

    def parse_prefix_lists(self) -> List[PrefixListConfig]:
        """
        解析 H3C 地址前缀列表

        H3C 格式（单行）：
            ip ip-prefix PL_NAME index 10 permit 10.0.0.0 8 greater-equal 16 less-equal 24
            ip ip-prefix PL_NAME index 20 deny 0.0.0.0 0 less-equal 32

        Returns:
            List[PrefixListConfig]: 前缀列表配置列表
        """
        pattern = re.compile(
            r'^ip\s+ip-prefix\s+(?P<name>\S+)\s+index\s+(?P<seq>\d+)\s+'
            r'(?P<action>permit|deny)\s+(?P<ip>\S+)\s+(?P<len>\d+)'
            r'(?:\s+greater-equal\s+(?P<ge>\d+))?'
            r'(?:\s+less-equal\s+(?P<le>\d+))?',
            re.IGNORECASE
        )

        pl_map: Dict[str, List[PrefixListEntry]] = {}

        for node in self.config_tree:
            m = pattern.match(node['content'].strip())
            if not m:
                continue

            name = m.group('name')
            seq = int(m.group('seq'))
            action = Action.PERMIT if m.group('action').lower() == 'permit' else Action.DENY

            try:
                net = ipaddress.ip_network(f"{m.group('ip')}/{m.group('len')}", strict=False)
                prefix = str(net)
            except ValueError:
                logger.debug(f"[{self.vendor}] 忽略无法解析的前缀: {node['content']}")
                continue

            ge = int(m.group('ge')) if m.group('ge') else None
            le = int(m.group('le')) if m.group('le') else None

            pl_map.setdefault(name, []).append(
                PrefixListEntry(seq=seq, action=action, prefix=prefix, ge=ge, le=le)
            )

        result = []
        for name, entries in pl_map.items():
            entries.sort(key=lambda e: e.seq)
            result.append(PrefixListConfig(name=name, entries=entries))

        logger.info(f"[{self.vendor}] 解析到 {len(result)} 个地址前缀列表")
        return result

    # ==================== L3 路由公共工具 ====================

    @staticmethod
    def _normalize_cidr(ip: str, mask_or_len: str) -> Optional[str]:
        """将 ip + 掩码/长度 归一化为 CIDR 字符串"""
        try:
            if '.' in mask_or_len:
                net = ipaddress.ip_network(f"{ip}/{mask_or_len}", strict=False)
            else:
                net = ipaddress.ip_network(f"{ip}/{mask_or_len}", strict=False)
            if net.version != 4:
                return None
            return str(net)
        except ValueError:
            return None

    @staticmethod
    def _parse_redistribute(proto: str, rest: str) -> Dict[str, Any]:
        """解析 import-route 的附加参数（route-policy / cost-type / cost）"""
        item = {'proto': proto.lower()}
        m = re.search(r'route-policy\s+(?P<name>\S+)', rest, re.IGNORECASE)
        if m:
            item['route_map'] = m.group('name')
        m = re.search(r'cost-type\s+(?P<type>\S+)', rest, re.IGNORECASE)
        if m:
            item['metric_type'] = m.group('type')
        m = re.search(r'\bcost\s+(?P<val>\d+)', rest, re.IGNORECASE)
        if m:
            item['metric'] = int(m.group('val'))
        return item

    # ==================== BGP ====================

    def parse_bgp(self) -> List[Dict[str, Any]]:
        """
        解析 H3C BGP 本端事实

        H3C BGP 格式：
            bgp <asn>
             router-id <rid>
             peer <ip> as-number <remote_asn>
             peer <ip> connect-interface <if>
             peer <ip> description <desc>
             peer <ip> bfd
             #
             address-family ipv4 unicast
              network <ip> <mask>
              import-route <proto> [route-policy <name>]
              peer <ip> enable
              peer <ip> route-policy <name> import
              peer <ip> route-policy <name> export
              peer <ip> next-hop-local
             #

        Returns:
            List[Dict[str, Any]]
        """
        header_pattern = re.compile(
            r'^bgp\s+(?P<asn>\d+)$',
            re.IGNORECASE
        )

        def ensure_neighbor(neighbors: Dict[str, Dict], addr: str) -> Dict:
            if addr not in neighbors:
                neighbors[addr] = {'peer_addr': addr}
            return neighbors[addr]

        def apply_peer_line(nei: Dict, rest: str) -> None:
            """处理 peer <ip> <rest> 中 rest 的部分"""
            rest = rest.strip()
            lowered = rest.lower()

            m = re.match(r'^as-number\s+(?P<asn>\d+)$', rest, re.IGNORECASE)
            if m:
                nei['remote_asn'] = int(m.group('asn'))
                return

            m = re.match(r'^connect-interface\s+(?P<if>\S+)', rest, re.IGNORECASE)
            if m:
                nei['update_source'] = m.group('if')
                return

            m = re.match(r'^route-policy\s+(?P<name>\S+)\s+(?P<dir>import|export)$', rest, re.IGNORECASE)
            if m:
                direction = 'in' if m.group('dir').lower() == 'import' else 'out'
                nei[f"policy_{direction}"] = m.group('name')
                return

            m = re.match(r'^description\s+(?P<desc>.+)$', rest, re.IGNORECASE)
            if m:
                nei['description'] = m.group('desc').strip()
                return

            m = re.match(r'^timer\s+keepalive\s+(?P<ka>\d+)\s+hold\s+(?P<hold>\d+)', rest, re.IGNORECASE)
            if m:
                nei['timers'] = f"{m.group('ka')} {m.group('hold')}"
                return

            m = re.match(r'^ebgp-max-hop\s+(?P<hop>\d+)', rest, re.IGNORECASE)
            if m:
                nei['ebgp_multihop'] = int(m.group('hop'))
                return

            if lowered in ('shutdown', 'ignore'):
                nei['admin_down'] = True
                return

            if lowered == 'bfd':
                nei['bfd'] = True
                return

            if lowered in ('next-hop-local',):
                nei['next_hop_self'] = True
                return

        processes = []
        if not self.config_tree:
            return processes

        for node in self.config_tree:
            header = header_pattern.match(node['content'].strip())
            if not header:
                continue

            process = {
                'local_asn': int(header.group('asn')),
                'networks': [],
                'redistribute': [],
                'neighbors': {},
            }

            def walk(children, in_af: bool) -> None:
                for child in children:
                    content = child['content'].strip()
                    if not content or content.startswith('#'):
                        continue

                    # address-family 块
                    if re.match(r'^address-family\b', content, re.IGNORECASE):
                        walk(child['child'], True)
                        continue

                    # peer <ip> <attr>
                    m = re.match(
                        r'^peer\s+(?P<addr>[\d.]+)\s+(?P<rest>.+)$', content, re.IGNORECASE
                    )
                    if m:
                        nei = ensure_neighbor(process['neighbors'], m.group('addr'))
                        apply_peer_line(nei, m.group('rest'))
                        continue

                    # router-id
                    m = re.match(r'^router-id\s+(?P<rid>[\d.]+)$', content, re.IGNORECASE)
                    if m:
                        process['router_id'] = m.group('rid')
                        continue

                    # network (address-family 下)
                    m = re.match(
                        r'^network\s+(?P<ip>\S+)(?:\s+(?P<mask>\S+))?',
                        content, re.IGNORECASE
                    )
                    if m and in_af:
                        mask = m.group('mask') or '255.255.255.255'
                        cidr = self._normalize_cidr(m.group('ip'), mask)
                        if cidr and cidr not in process['networks']:
                            process['networks'].append(cidr)
                        continue

                    # import-route
                    m = re.match(
                        r'^import-route\s+(?P<proto>\S+)(?P<rest>.*)$',
                        content, re.IGNORECASE
                    )
                    if m:
                        process['redistribute'].append(
                            self._parse_redistribute(m.group('proto'), m.group('rest'))
                        )
                        continue

                    # vpn-instance 下的 bgp 进程（忽略 vrf 子块，只看顶层）
                    if re.match(r'^vpn-instance\b|^ip vpn-instance\b', content, re.IGNORECASE):
                        continue

            walk(node['child'], False)

            process['neighbors'] = list(process['neighbors'].values())
            processes.append(process)

        logger.info(f"[{self.vendor}] 解析到 {len(processes)} 个 BGP 进程")
        return processes

    # ==================== OSPF ====================

    def parse_ospf(self) -> List[Dict[str, Any]]:
        """
        解析 H3C OSPF 本端事实

        H3C OSPF 在进程块里按 area 分组配置网段：
            ospf <pid>
             router-id <rid>
             area <area-id>
              network <ip> <wildcard>
             #
            #

        接口级配置（决定实际启用 OSPF 的接口）在接口块里：
            interface <name>
             ip address <ip> <mask>
             ospf <pid> area <area-id>
             ospf cost <cost>
             ospf bfd enable

        Returns:
            List[Dict[str, Any]]
        """
        header_pattern = re.compile(r'^ospf\s+(?P<pid>\d+)', re.IGNORECASE)
        iface_pattern = re.compile(r'^interface\s+(?P<name>\S+)$', re.IGNORECASE)

        processes: Dict[str, Dict] = {}

        def get_proc(pid: str) -> Dict:
            if pid not in processes:
                processes[pid] = {
                    'process_id': pid,
                    'networks': [],
                    'redistribute': [],
                    'interfaces': [],
                }
            return processes[pid]

        if not self.config_tree:
            return []

        # 1. 扫描 ospf <pid> 顶层块
        for node in self.config_tree:
            m = header_pattern.match(node['content'].strip())
            if not m:
                continue

            pid = m.group('pid')
            proc = get_proc(pid)

            # router-id / area / network / redistribute 在子节点
            current_area = None
            for child in node['child']:
                content = child['content'].strip()
                if not content or content.startswith('#'):
                    current_area = None
                    continue

                rm = re.match(r'^router-id\s+(?P<rid>[\d.]+)$', content, re.IGNORECASE)
                if rm:
                    proc['router_id'] = rm.group('rid')
                    continue

                rm = re.match(r'^area\s+(?P<area>\S+)$', content, re.IGNORECASE)
                if rm:
                    current_area = rm.group('area')
                    # 递归扫 area 子块里的 network
                    for grandchild in child['child']:
                        gc = grandchild['content'].strip()
                        nm = re.match(
                            r'^network\s+(?P<ip>\S+)\s+(?P<wildcard>\S+)', gc, re.IGNORECASE
                        )
                        if nm:
                            try:
                                net = ipaddress.ip_network(
                                    f"{nm.group('ip')}/{nm.group('wildcard')}", strict=False
                                )
                                subnet = str(net)
                            except ValueError:
                                subnet = nm.group('ip')
                            entry = {'subnet': subnet, 'area': current_area}
                            if entry not in proc['networks']:
                                proc['networks'].append(entry)
                    continue

                rm = re.match(
                    r'^import-route\s+(?P<proto>\S+)(?P<rest>.*)$', content, re.IGNORECASE
                )
                if rm:
                    proc['redistribute'].append(
                        self._parse_redistribute(rm.group('proto'), rm.group('rest'))
                    )
                    continue

                rm = re.match(r'^silent-interface\s+(?P<if>\S+)', content, re.IGNORECASE)
                if rm:
                    proc.setdefault('passive_interfaces', []).append(rm.group('if'))
                    continue

        # 2. 扫描接口块中的 ospf <pid> area <area>
        for node in self.config_tree:
            ifm = iface_pattern.match(node['content'].strip())
            if not ifm:
                continue

            if_name = ifm.group('name')
            local_ip = None
            local_prefix = None
            subnet = None
            cost = None
            bfd = False
            ospf_lines = []  # (pid, area)

            for child in node['child']:
                content = child['content'].strip()
                if not content:
                    continue

                # ip address
                m = re.match(
                    r'^ip\s+address\s+(?P<ip>[\d.]+)\s+(?P<mask>[\d.]+)',
                    content, re.IGNORECASE
                )
                if m:
                    try:
                        iface_obj = ipaddress.ip_interface(
                            f"{m.group('ip')}/{m.group('mask')}"
                        )
                        local_ip = str(iface_obj.ip)
                        local_prefix = iface_obj.network.prefixlen
                        subnet = str(iface_obj.network)
                    except ValueError:
                        pass
                    continue

                # ospf <pid> area <area>
                m = re.match(
                    r'^ospf\s+(?P<pid>\d+)\s+area\s+(?P<area>\S+)',
                    content, re.IGNORECASE
                )
                if m:
                    ospf_lines.append((m.group('pid'), m.group('area')))
                    continue

                # ospf cost
                m = re.match(r'^ospf\s+cost\s+(?P<cost>\d+)', content, re.IGNORECASE)
                if m:
                    cost = int(m.group('cost'))
                    continue

                # ospf bfd enable
                if re.match(r'^ospf\s+bfd\s+enable', content, re.IGNORECASE):
                    bfd = True
                    continue

            for pid, area in ospf_lines:
                proc = get_proc(pid)
                entry = {'local_if': if_name, 'area': area}
                if local_ip:
                    entry['local_ip'] = local_ip
                    entry['local_prefix'] = local_prefix
                    entry['subnet'] = subnet
                if cost is not None:
                    entry['cost'] = cost
                if bfd:
                    entry['bfd'] = True
                proc['interfaces'].append(entry)

        result = list(processes.values())
        logger.info(f"[{self.vendor}] 解析到 {len(result)} 个 OSPF 进程")
        return result

    # ==================== route-policy ====================

    def parse_route_policy(self) -> List[Dict[str, Any]]:
        """
        解析 H3C route-policy 条目

        H3C 格式：
            route-policy <name> permit node <seq>
             if-match ip-prefix <name>
             if-match ip address acl <name>
             apply local-preference <value>
             apply as-path <asn> additive
             apply cost <value>
             apply preferred-value <value>
            #

        if-match / apply 未支持的子句记入 unsupported，置 unresolved=1。

        Returns:
            List[Dict[str, Any]]
        """
        header_pattern = re.compile(
            r'^route-policy\s+(?P<name>\S+)\s+(?P<action>permit|deny)\s+node\s+(?P<seq>\d+)$',
            re.IGNORECASE
        )

        maps: Dict[str, List[Dict]] = {}

        if not self.config_tree:
            return []

        for node in self.config_tree:
            header = header_pattern.match(node['content'].strip())
            if not header:
                continue

            name = header.group('name')
            action = header.group('action').lower()
            seq = int(header.group('seq'))
            entries = maps.setdefault(name, [])

            attrs: Dict[str, Any] = {}
            unsupported: List[str] = []
            unresolved = 0

            for child in node['child']:
                line = child['content'].strip()
                if not line or line.startswith('#'):
                    continue

                lowered = line.lower()

                if lowered.startswith('if-match '):
                    rest = line[len('if-match '):].strip()

                    m = re.match(r'^ip-prefix\s+(?P<name>\S+)', rest, re.IGNORECASE)
                    if m:
                        names = attrs.setdefault('match_prefix_list', [])
                        if m.group('name') not in names:
                            names.append(m.group('name'))
                        continue

                    m = re.match(r'^ip\s+address\s+acl\s+(?P<name>\S+)', rest, re.IGNORECASE)
                    if m:
                        attrs['match_acl'] = m.group('name')
                        continue

                    m = re.match(r'^ip\s+address\s+prefix-list\s+(?P<name>\S+)', rest, re.IGNORECASE)
                    if m:
                        names = attrs.setdefault('match_prefix_list', [])
                        if m.group('name') not in names:
                            names.append(m.group('name'))
                        continue

                    unsupported.append(line)
                    unresolved = 1
                    continue

                if lowered.startswith('apply '):
                    rest = line[len('apply '):].strip()

                    m = re.match(r'^local-preference\s+(?P<val>\d+)$', rest, re.IGNORECASE)
                    if m:
                        attrs['set_local_pref'] = int(m.group('val'))
                        continue

                    m = re.match(r'^cost\s+(?P<val>\d+)$', rest, re.IGNORECASE)
                    if m:
                        attrs['set_med'] = int(m.group('val'))
                        continue

                    m = re.match(r'^preferred-value\s+(?P<val>\d+)$', rest, re.IGNORECASE)
                    if m:
                        attrs['set_weight'] = int(m.group('val'))
                        continue

                    # as-path <asn ...> additive  or  as-path { <asn> | leave-as-is }
                    m = re.match(r'^as-path\s+(?P<asns>[\d\s]+?)(?:\s+additive)?$', rest, re.IGNORECASE)
                    if m:
                        tokens = m.group('asns').split()
                        if all(t.isdigit() for t in tokens):
                            attrs['set_prepend'] = [int(t) for t in tokens]
                            continue

                    unsupported.append(line)
                    unresolved = 1
                    continue

                # 其余行（description 等）不影响匹配语义，记入 unsupported
                if not lowered.startswith('description '):
                    unsupported.append(line)
                    unresolved = 1

            if unsupported:
                attrs['unsupported'] = unsupported

            entries.append({
                'policy_name': name,
                'seq': seq,
                'action': action,
                'unresolved': unresolved,
                'attrs': attrs,
            })

        result = []
        for name, entries in maps.items():
            entries.sort(key=lambda e: e['seq'])
            result.extend(entries)

        logger.info(f"[{self.vendor}] 解析到 {len(result)} 条 route-policy 规则")
        return result
