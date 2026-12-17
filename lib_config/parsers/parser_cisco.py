"""
Cisco 配置解析器

支持解析 Cisco NX-OS / IOS / IOS-XR 设备的策略配置
"""

import ipaddress
import re
import logging
from typing import Any, Dict, List, Optional
from lib_config.parsers.parser_base import BaseParser, register_parser
from lib_config.models import (
    PrefixListConfig,
    PrefixListEntry,
    AclConfig,
    AclEntry,
    AddrGroupConfig,
    AddrGroupEntry,
    PortGroupConfig,
    PortGroupEntry,
    Action
)
from utils.ipaddr import wildcard2length, length2netmask, getNet

logger = logging.getLogger(__name__)

# 系统自动生成的 ACL, 名称统一以 copp 开头, 不属于业务策略, 不采集
IGNORED_ACL_PREFIXES = ('copp',)


@register_parser('cisco_nx')
@register_parser('cisco_ios')
@register_parser('cisco_xr')
class CiscoParser(BaseParser):
    """Cisco 设备配置解析器（支持 NX-OS、IOS、IOS-XR）"""

    def __init__(self, vendor: str, raw_cfg: str):
        super().__init__(vendor, raw_cfg)

    def _init_available_sections(self) -> None:
        """初始化支持的配置项"""
        self.available_sections = {
            'prefix_lists',    # 地址前缀列表
            'access_lists',    # 访问控制列表
            'address_groups',  # 地址组（地址簿）
            'port_groups',     # 端口组（端口簿）
            'bgp',             # BGP 进程与邻居（本端事实）
            'ospf',            # OSPF 进程与启用接口（本端事实）
            'route_policy',    # 被 neighbor / redistribute 引用的 route-map
        }

    # ==================== 地址 / 端口文本归一化 ====================

    def _parse_addr(self, text: Optional[str]) -> Optional[Dict[str, Any]]:
        """
        地址文本归一化为 AddressSpec

        单主机不单设 type: 设备回显里 `permit ip any host 10.18.71.16` 最终就是
        `permit ip any 10.18.71.16/32`, host 只是输入写法, 一律归一为 network + /32。
        """
        if not text:
            return None

        tokens = text.split()
        lowered = tokens[0].lower()

        if lowered == 'any':
            return {'type': 'any'}

        if lowered == 'host':
            return {'type': 'network',
                    'address': f'{tokens[1]}/{"128" if ":" in tokens[1] else "32"}'}

        if lowered in ('addrgroup', 'object-group'):
            return {'type': 'addrgroup', 'name': tokens[-1]}

        if '/' in tokens[0]:
            address, length = tokens[0].split('/', 1)
            if not length.isdigit():
                logger.debug(f"[{self.vendor}] 无法识别的地址掩码长度: {text}")
                return None
            if ':' in address:
                return {'type': 'network', 'address': tokens[0]}
            return {'type': 'network',
                    'address': f'{getNet(address, length2netmask(int(length)))}/{length}'}

        # 点分十进制, 可能跟反掩码
        if len(tokens) == 1:
            return {'type': 'network', 'address': f'{tokens[0]}/32'}

        length = wildcard2length(tokens[1])
        return {'type': 'network',
                'address': f'{getNet(tokens[0], length2netmask(length))}/{length}'}

    def _parse_port(self, text: Optional[str]) -> Optional[Dict[str, Any]]:
        """端口文本归一化为 PortSpec, 数字存整数, 别名存字符串"""
        if not text:
            return None

        tokens = text.split()
        lowered = tokens[0].lower()

        if lowered in ('portgroup', 'object-group'):
            return {'type': 'portgroup', 'name': tokens[-1]}

        ports = []
        for token in tokens[1:]:
            ports.append(int(token) if token.isdigit() else token)
        return {'type': 'direct', 'op': lowered, 'ports': ports}

    def parse_prefix_lists(self) -> List[PrefixListConfig]:
        """
        解析 Cisco 地址前缀列表

        使用 self.config_tree 节点树进行解析

        Cisco 格式示例:
        ip prefix-list idc-networks seq 10 permit 172.16.0.0/12 ge 16 le 24
        ip prefix-list idc-networks seq 20 permit 10.0.0.0/8 ge 16 le 24
        ip prefix-list idc-networks seq 100 deny 0.0.0.0/0 le 32

        Returns:
            List[PrefixListConfig]: 前缀列表配置列表
        """
        # 正则表达式匹配前缀列表条目
        # 格式: ip prefix-list <name> [seq <num>] <action> <prefix> [ge <num>] [le <num>]
        pattern = re.compile(
            r'^ip\s+prefix-list\s+'
            r'(?P<name>\S+)\s+'
            r'(?:seq\s+(?P<seq>\d+)\s+)?'  # seq 可选
            r'(?P<action>permit|deny)\s+'
            r'(?P<prefix>[\d.]+/\d+)'
            r'(?:\s+ge\s+(?P<ge>\d+))?'
            r'(?:\s+le\s+(?P<le>\d+))?',
            re.IGNORECASE
        )

        # 按名称分组存储条目
        prefix_lists_dict = {}

        # 遍历配置树节点
        if self.config_tree:
            for node in self.config_tree:
                content = node['content'].strip()
                match = pattern.match(content)

                if match:
                    name = match.group('name')
                    seq = int(match.group('seq')) if match.group('seq') else None
                    action = match.group('action').lower()
                    prefix = match.group('prefix')
                    ge = int(match.group('ge')) if match.group('ge') else None
                    le = int(match.group('le')) if match.group('le') else None

                    # 如果没有显式 seq，自动分配
                    if seq is None:
                        if name not in prefix_lists_dict:
                            seq = 10
                        else:
                            existing_seqs = [e.seq for e in prefix_lists_dict[name]]
                            seq = max(existing_seqs) + 10 if existing_seqs else 10

                    # 创建条目
                    entry = PrefixListEntry(
                        seq=seq,
                        action=Action.PERMIT if action == 'permit' else Action.DENY,
                        prefix=prefix,
                        ge=ge,
                        le=le,
                        description=None
                    )

                    # 按名称分组
                    if name not in prefix_lists_dict:
                        prefix_lists_dict[name] = []

                    prefix_lists_dict[name].append(entry)

        # 转换为 PrefixListConfig 列表
        prefix_lists = []
        for name, entries in prefix_lists_dict.items():
            # 按序列号排序
            entries.sort(key=lambda e: e.seq)

            prefix_list = PrefixListConfig(
                name=name,
                entries=entries,
                description=None
            )
            prefix_lists.append(prefix_list)

        logger.info(f"[{self.vendor}] 解析到 {len(prefix_lists)} 个前缀列表")
        for pl in prefix_lists:
            logger.debug(f"  - {pl.name}: {len(pl.entries)} 条规则")

        return prefix_lists

    def parse_access_lists(self) -> List[AclConfig]:
        """
        解析 Cisco 访问控制列表

        Cisco 格式示例:
        ip access-list acl_office_to_idc
          statistics per-entry
          100 permit tcp any any established
          200 permit tcp any addrgroup og_ip_idcnet portgroup og_port_per
          230 permit tcp any 10.37.0.0/16 eq 2181
          910 deny tcp any addrgroup og_ip_idcnet
        ip access-list standard route-map-ospf
          permit 9.234.1.0 0.0.0.255
          permit 9.234.101.0 0.0.0.255
        Returns:
            List[AclConfig]: ACL 配置列表
        """
        # 块头: ip access-list [standard|extended] <标识> / ipv6 access-list <标识>
        header_pattern = re.compile(
            r'^(?P<family>ipv6|ip)\s+access-list\s+'
            r'(?:(?P<kind>standard|extended)\s+)?'
            r'(?P<ident>\S+)$',
            re.IGNORECASE
        )

        # 地址: any / host x / addrgroup x / x.x.x.x [反掩码] / x/n / v6字面量
        # 反掩码必须整体匹配, 不能只吃 0.0.0.255 开头的 0, 否则会被算成 0.0.0.0/0
        addr = (r'(?:any|host\s+\S+|(?:addrgroup|object-group(?:\s+network)?)\s+\S+'
                r'|[0-9a-fA-F:.]+(?:/\d+)?(?:\s+(?:[\d.]+|0))?)')
        # 端口: portgroup x / object-group service x / eq 80 / range 5900 5930
        port = r'(?:(?:portgroup|object-group(?:\s+service)?)\s+\S+|(?:eq|gt|lt|neq|range)\s+\S+(?:\s+\S+)?)'

        # 带端口的规则: [seq] <action> <protocol> <src> [src_port] <dst> [dst_port] [options]
        rule_port_pattern = re.compile(
            r'^(?:(?P<seq>\d+)\s+)?(?P<action>permit|deny)\s+(?P<protocol>\S+)\s+'
            r'(?P<src>' + addr + r')\s*(?P<src_port>' + port + r')?\s+'
            r'(?P<dst>' + addr + r')\s*(?P<dst_port>' + port + r')?'
            r'(?P<options>.*)$',
            re.IGNORECASE
        )

        # 无端口的规则: [seq] <action> <protocol> <src> <dst> [options]
        rule_pattern = re.compile(
            r'^(?:(?P<seq>\d+)\s+)?(?P<action>permit|deny)\s+(?P<protocol>\S+)\s+'
            r'(?P<src>' + addr + r')\s+'
            r'(?P<dst>' + addr + r')\s*'
            r'(?P<options>.*)$',
            re.IGNORECASE
        )

        # 标准 ACL 规则: [seq] <action> <src> [options]
        # 只有源地址, 没有 protocol / 目的地址, 如: permit 9.234.1.0 0.0.0.255
        rule_standard_pattern = re.compile(
            r'^(?:(?P<seq>\d+)\s+)?(?P<action>permit|deny)\s+'
            r'(?P<src>' + addr + r')\s*'
            r'(?P<options>.*)$',
            re.IGNORECASE
        )

        # 注释行: [seq] remark [文本]
        # 分组的 *_start / *_end 标记本身是规则, 也参与 seq 比对, 不是可有可无的装饰
        # 文本可缺省, 裸 remark 行同样占一个 seq, 丢掉会让后续增删的 seq 对齐错位
        rule_remark_pattern = re.compile(
            r'^(?:(?P<seq>\d+)\s+)?remark(?:\s+(?P<remark>.*))?$',
            re.IGNORECASE
        )

        # 按 (标识, 地址族) 分组存储
        access_lists_dict = {}

        if self.config_tree:
            for node in self.config_tree:
                header = header_pattern.match(node['content'].strip())
                if not header:
                    continue

                ident = header.group('ident')

                # copp 开头的 ACL 是系统策略, 直接跳过（含 ipv6）
                if ident.lower().startswith(IGNORED_ACL_PREFIXES):
                    logger.debug(f"[{self.vendor}] 跳过系统 ACL: {ident}")
                    continue

                kind = header.group('kind')
                acl_type = 'ipv6' if header.group('family').lower() == 'ipv6' else 'ipv4'
                if kind:
                    acl_kind = 'basic' if kind.lower() == 'standard' else 'advanced'
                else:
                    acl_kind = 'advanced' if ident.isdigit() else 'named'

                key = (ident, acl_type)
                if key not in access_lists_dict:
                    access_lists_dict[key] = {
                        'acl_name': ident,
                        'acl_number': int(ident) if ident.isdigit() else None,
                        'acl_type': acl_type,
                        'acl_kind': acl_kind,
                        'entries': []
                    }

                for child in node['child']:
                    content = child['content'].strip()

                    # 行尾 ! 之后是描述, 只取规则部分
                    if '!' in content:
                        content = content.split('!', 1)[0].strip()
                    if not content:
                        continue

                    # 块内非规则行: statistics per-entry / description 等
                    # 注意 remark 不在此列, 它作为独立条目参与解析
                    if content.split()[0].lower() in (
                        'statistics', 'no', 'description', 'counters', 'evaluate'
                    ):
                        continue

                    remark_match = rule_remark_pattern.match(content)
                    if remark_match:
                        seq = int(remark_match.group('seq')) if remark_match.group('seq') else None
                        if seq is None:
                            existing_seqs = [e.seq for e in access_lists_dict[key]['entries']]
                            seq = max(existing_seqs) + 10 if existing_seqs else 10

                        access_lists_dict[key]['entries'].append(AclEntry(
                            seq=seq,
                            action=Action.REMARK,
                            protocol=None,
                            src=None,
                            dst=None,
                            # 裸 remark 没有文本, 存空串保持 remark 键存在, 与"非注释行不带该键"的约定相区分
                            remark=(remark_match.group('remark') or '').strip()
                        ))
                        continue

                    # 标准 ACL 的规则只有源地址, 优先用标准规则匹配
                    patterns = (rule_standard_pattern,) if acl_kind == 'basic' \
                        else (rule_port_pattern, rule_pattern)

                    rule = None
                    for pattern in patterns:
                        candidate = pattern.match(content)
                        if candidate:
                            # 端口位置解析不出来说明该规则无端口
                            if candidate.groupdict().get('src_port') is not None and \
                                    self._parse_port(candidate.group('src_port')) is None:
                                continue
                            if candidate.groupdict().get('dst_port') is not None and \
                                    self._parse_port(candidate.group('dst_port')) is None:
                                continue
                            rule = candidate
                            break

                    if not rule:
                        logger.debug(f"[{self.vendor}] 忽略无法识别的行: {content}")
                        continue

                    groups = rule.groupdict()
                    src = self._parse_addr(groups.get('src'))
                    dst = self._parse_addr(groups.get('dst'))

                    # 目的地址省略时补 any
                    if src is not None and dst is None and not groups.get('dst'):
                        dst = {'type': 'any'}
                    if src is None or dst is None:
                        logger.debug(f"[{self.vendor}] 忽略地址不全的规则: {content}")
                        continue

                    options = {}
                    if 'established' in (groups.get('options') or '').lower():
                        options['established'] = True

                    seq = int(groups.get('seq')) if groups.get('seq') else None
                    if seq is None:
                        existing_seqs = [e.seq for e in access_lists_dict[key]['entries']]
                        seq = max(existing_seqs) + 10 if existing_seqs else 10

                    access_lists_dict[key]['entries'].append(AclEntry(
                        seq=seq,
                        action=Action.PERMIT if groups['action'].lower() == 'permit' else Action.DENY,
                        # 标准 ACL 不写协议, 语义上等同 ip
                        protocol=(groups.get('protocol') or 'ip').lower(),
                        src=src,
                        src_port=self._parse_port(groups.get('src_port')),
                        dst=dst,
                        dst_port=self._parse_port(groups.get('dst_port')),
                        options=options
                    ))

        # 转换为 AclConfig 列表
        access_lists = []
        for data in access_lists_dict.values():
            data['entries'].sort(key=lambda e: e.seq)
            access_lists.append(AclConfig(
                acl_name=data['acl_name'],
                entries=data['entries'],
                acl_number=data['acl_number'],
                acl_type=data['acl_type'],
                acl_kind=data['acl_kind']
            ))

        logger.info(f"[{self.vendor}] 解析到 {len(access_lists)} 个 ACL")
        for acl in access_lists:
            logger.debug(f"  - {acl.acl_name}({acl.acl_type}): {len(acl.entries)} 条规则")

        return access_lists

    def parse_address_groups(self) -> List[AddrGroupConfig]:
        """
        解析 Cisco 地址组（地址簿）

        Cisco 格式示例:
        object-group ip address og_ip_relay
          10 host 10.33.144.129
          20 host 10.32.19.83
        object-group ip address og_ip_idcnet
          10 10.32.0.0/14
          20 10.36.0.0/16
        object-group ipv6 address og_ip_v6
          10 host 2408:8000::1

        条目只有两种写法: host <IP> 与 <IP>/<LEN>，均归一化为 CIDR

        Returns:
            List[AddrGroupConfig]: 地址组配置列表（ACL 规则内以 addrgroup 名称引用）
        """
        header_pattern = re.compile(
            r'^object-group\s+(?P<family>ipv6|ip)\s+address\s+(?P<name>\S+)$',
            re.IGNORECASE
        )

        # [seq] host x | [seq] x/n
        entry_pattern = re.compile(
            r'^(?:\d+\s+)?'
            r'(?:(?P<host>host)\s+)?'
            r'(?P<value>\S+)$',
            re.IGNORECASE
        )

        def normalize_net(cidr: str) -> str:
            """x/n 归一化为网络号/长度, 如 10.32.1.5/14 -> 10.32.0.0/14"""
            net = ipaddress.ip_network(cidr, strict=False)
            return f'{net.network_address}/{net.prefixlen}'

        groups = []
        if not self.config_tree:
            return groups

        for node in self.config_tree:
            header = header_pattern.match(node['content'].strip())
            if not header:
                continue

            name = header.group('name')
            addr_type = 'ipv6' if header.group('family').lower() == 'ipv6' else 'ipv4'
            k = 0
            entries = []

            for child in node['child']:
                content = child['content'].strip()
                if '!' in content:
                    content = content.split('!', 1)[0].strip()
                if not content:
                    continue

                k += 1
                seq = int(content.split()[0]) if content.split()[0].isdigit() else k * 10

                match = entry_pattern.match(content)
                if not match:
                    logger.debug(f"[{self.vendor}] 忽略无法识别的地址组行: {content}")
                    continue

                literal = match.group('value')

                try:
                    if match.group('host'):
                        kind = 'host'
                        addresses = [f'{literal}/{"128" if ":" in literal else "32"}']
                    else:
                        kind = 'network'
                        addresses = [normalize_net(literal)]
                except ValueError as err:
                    logger.debug(f"[{self.vendor}] 地址组 {name} 行解析失败({err}): {content}")
                    continue

                entries.append(AddrGroupEntry(
                    seq=seq, kind=kind, addresses=addresses, description=None
                ))

            entries.sort(key=lambda e: e.seq)
            groups.append(AddrGroupConfig(name=name, entries=entries, addr_type=addr_type))

        logger.info(f"[{self.vendor}] 解析到 {len(groups)} 个地址组")
        for group in groups:
            logger.debug(f"  - {group.name}({group.addr_type}): {len(group.entries)} 条")

        return groups

    def parse_port_groups(self) -> List[PortGroupConfig]:
        """
        解析 Cisco 端口组（端口簿）

        Cisco 格式示例:
        object-group ip port og_port_bigdata_proxy
          10 eq 7777
          20 eq 8042
        object-group ip port og_port_web
          10 range 8080 8090
          20 gt 1024
          30 neq 80

        条目为 <op> <端口号>，op 取 eq / gt / lt / neq / range（range 带两个端口号）

        Returns:
            List[PortGroupConfig]: 端口组配置列表（ACL 规则内以 portgroup 名称引用）
        """
        header_pattern = re.compile(
            r'^object-group\s+\S+\s+port\s+(?P<name>\S+)$',
            re.IGNORECASE
        )

        # eq 80 / gt 1024 / lt 1024 / neq 80 / range 80 90
        entry_pattern = re.compile(
            r'^(?:\d+\s+)?'
            r'(?P<op>eq|gt|lt|neq|range)\s+'
            r'(?P<value>.+)$',
            re.IGNORECASE
        )

        groups = []
        if not self.config_tree:
            return groups

        for node in self.config_tree:
            header = header_pattern.match(node['content'].strip())
            if not header:
                continue

            name = header.group('name')
            k = 0
            entries = []

            for child in node['child']:
                content = child['content'].strip()
                if '!' in content:
                    content = content.split('!', 1)[0].strip()
                if not content:
                    continue

                k += 1
                seq = int(content.split()[0]) if content.split()[0].isdigit() else k * 10

                match = entry_pattern.match(content)
                if not match:
                    logger.debug(f"[{self.vendor}] 忽略无法识别的端口组行: {content}")
                    continue

                op = match.group('op').lower()
                tokens = match.group('value').split()

                # 端口值, 数字存整数, 别名(domain/www)存字符串
                try:
                    ports = [int(t) if t.isdigit() else t for t in tokens[:2 if op == 'range' else 1]]
                except (ValueError, IndexError) as err:
                    logger.debug(f"[{self.vendor}] 端口组 {name} 行解析失败({err}): {content}")
                    continue

                entries.append(PortGroupEntry(
                    seq=seq, op=op, ports=ports, description=None
                ))

            entries.sort(key=lambda e: e.seq)
            groups.append(PortGroupConfig(name=name, entries=entries))

        logger.info(f"[{self.vendor}] 解析到 {len(groups)} 个端口组")
        for group in groups:
            logger.debug(f"  - {group.name}: {len(group.entries)} 条")

        return groups

    # ==================== L3 路由配置（BGP / OSPF / route-map） ====================

    @staticmethod
    def _normalize_cidr(text: str) -> Optional[str]:
        """CIDR 归一化为网络号/长度, 非法或非 IPv4 返回 None"""
        try:
            net = ipaddress.ip_network(text, strict=False)
        except ValueError:
            return None
        if net.version != 4:
            return None
        return f'{net.network_address}/{net.prefixlen}'

    @staticmethod
    def _parse_redistribute(proto: str, rest: str) -> Dict[str, Any]:
        """解析 redistribute 的附加参数（route-map / metric-type / metric / subnets）"""
        item = {'proto': proto.lower()}
        m = re.search(r'route-map\s+(?P<name>\S+)', rest, re.IGNORECASE)
        if m:
            item['route_map'] = m.group('name')
        m = re.search(r'metric-type\s+(?P<type>\d+)', rest, re.IGNORECASE)
        if m:
            item['metric_type'] = int(m.group('type'))
        # metric-type 后面紧跟数字, 这里的 \s+ 保证不会误吃 metric-type
        m = re.search(r'\bmetric\s+(?P<metric>\d+)', rest, re.IGNORECASE)
        if m:
            item['metric'] = int(m.group('metric'))
        if re.search(r'\bsubnets\b', rest, re.IGNORECASE):
            item['subnets'] = True
        return item

    def parse_bgp(self) -> List[Dict[str, Any]]:
        """
        解析 BGP 本端事实（不做对端组装）

        只产出配置里写下的东西: 本端 ASN / router-id、address-family 下宣告的
        网段与 redistribute、每个 neighbor 的 remote-as / update-source /
        策略 / timers / shutdown。local_ip、对端节点、会话去重都在组装阶段完成。

        NX-OS 与 IOS 两种写法都支持:
        NX-OS（neighbor 块 + 子命令）
            router bgp 4200090000
              neighbor 172.28.2.25
                remote-as 65107
                address-family ipv4 unicast
                  route-map rp_dc09_to_dc07_in in
        IOS（neighbor 一行一条）
            router bgp 4200090107
              neighbor 172.21.8.57 remote-as 4200090104
              neighbor 172.21.8.57 route-map xxx in

        返回值每个 router bgp 进程一项；未配置的键不写入（缺键即未知）。

        Returns:
            List[Dict[str, Any]]: 解析结果
        """
        header_pattern = re.compile(
            r'^router\s+bgp\s+(?P<asn>\d+)(?:\s+vrf\s+(?P<vrf>\S+))?$',
            re.IGNORECASE
        )

        def ensure_neighbor(neighbors: Dict[str, Dict[str, Any]], addr: str) -> Dict[str, Any]:
            if addr not in neighbors:
                neighbors[addr] = {'peer_addr': addr}
            return neighbors[addr]

        def apply_neighbor_line(nei: Dict[str, Any], text: str) -> None:
            text = text.strip()
            if not text:
                return
            lowered = text.lower()

            m = re.match(r'^remote-as\s+(?P<asn>\d+)$', text, re.IGNORECASE)
            if m:
                nei['remote_asn'] = int(m.group('asn'))
                return
            m = re.match(r'^update-source\s+(?P<if>\S+)$', text, re.IGNORECASE)
            if m:
                nei['update_source'] = m.group('if')
                return
            m = re.match(r'^route-map\s+(?P<name>\S+)\s+(?P<dir>in|out)$', text, re.IGNORECASE)
            if m:
                nei[f"policy_{m.group('dir').lower()}"] = m.group('name')
                return
            m = re.match(r'^description\s+(?P<desc>.+)$', text, re.IGNORECASE)
            if m:
                nei['description'] = m.group('desc').strip()
                return
            m = re.match(r'^timers\s+(?P<keepalive>\d+)\s+(?P<hold>\d+)$', text, re.IGNORECASE)
            if m:
                nei['timers'] = f"{m.group('keepalive')} {m.group('hold')}"
                return
            m = re.match(r'^local-as\s+(?P<asn>\d+)', text, re.IGNORECASE)
            if m:
                nei['local_as'] = int(m.group('asn'))
                return
            m = re.match(r'^ebgp-multihop\s+(?P<hop>\d+)', text, re.IGNORECASE)
            if m:
                nei['ebgp_multihop'] = int(m.group('hop'))
                return
            if lowered == 'shutdown':
                nei['admin_down'] = True
                return
            if lowered == 'bfd':
                nei['bfd'] = True
                return
            if lowered == 'next-hop-self':
                nei['next_hop_self'] = True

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
            if header.group('vrf'):
                process['vrf'] = header.group('vrf')

            def walk(children, neighbor: Optional[Dict[str, Any]]) -> None:
                for child in children:
                    content = child['content'].strip()
                    if not content or content.startswith('!'):
                        continue

                    # neighbor 块头（NX-OS）: neighbor <ip> 单独一行, 属性在子节点里
                    m = re.match(r'^neighbor\s+(?P<addr>[\d.]+)\s*$', content, re.IGNORECASE)
                    if m:
                        nei = ensure_neighbor(process['neighbors'], m.group('addr'))
                        walk(child['child'], nei)
                        continue

                    # neighbor 单行属性（IOS）: neighbor <ip> <attr>
                    m = re.match(r'^neighbor\s+(?P<addr>[\d.]+)\s+(?P<rest>.+)$', content, re.IGNORECASE)
                    if m:
                        nei = ensure_neighbor(process['neighbors'], m.group('addr'))
                        apply_neighbor_line(nei, m.group('rest'))
                        walk(child['child'], nei)
                        continue

                    # address-family 只是作用域, 内部条目自带 neighbor 地址
                    if re.match(r'^address-family\b', content, re.IGNORECASE):
                        walk(child['child'], neighbor)
                        continue

                    # neighbor 块内的裸属性行
                    if neighbor is not None:
                        apply_neighbor_line(neighbor, content)

                    # router bgp / address-family 级配置
                    m = re.match(r'^router-id\s+(?P<rid>[\d.]+)$', content, re.IGNORECASE)
                    if m:
                        process['router_id'] = m.group('rid')
                        continue

                    m = re.match(r'^network\s+(?P<prefix>\S+)', content, re.IGNORECASE)
                    if m:
                        cidr = self._normalize_cidr(m.group('prefix'))
                        if cidr and cidr not in process['networks']:
                            process['networks'].append(cidr)
                        continue

                    m = re.match(
                        r'^redistribute\s+(?P<proto>\S+)(?P<rest>.*)$', content, re.IGNORECASE
                    )
                    if m:
                        process['redistribute'].append(
                            self._parse_redistribute(m.group('proto'), m.group('rest'))
                        )

            walk(node['child'], None)
            process['neighbors'] = list(process['neighbors'].values())
            processes.append(process)

        logger.info(f"[{self.vendor}] 解析到 {len(processes)} 个 BGP 进程")
        for process in processes:
            logger.debug(
                f"  - AS{process['local_asn']}: "
                f"{len(process['neighbors'])} 个邻居, {len(process['networks'])} 条 network"
            )

        return processes

    def parse_ospf(self) -> List[Dict[str, Any]]:
        """
        解析 OSPF 本端事实

        OSPF 的会话在接口上：`ip ospf <pid> area <area>`（IOS）/
        `ip router ospf <pid> area <area>`（NX-OS），cost、BFD 也都在
        接口块里，所以这里同时扫 `router ospf` 和 `interface` 两类节点。

        产出每个进程的 process_id / router-id / redistribute / network 语句，
        以及启用 OSPF 的接口（含 local_ip、掩码、area、cost、passive、bfd）。
        remote_ip 不在这里推，组装阶段按网段配对。

        Returns:
            List[Dict[str, Any]]: 解析结果
        """
        header_pattern = re.compile(
            r'^router\s+ospf\s+(?P<pid>\S+)(?:\s+vrf\s+(?P<vrf>\S+))?$',
            re.IGNORECASE
        )
        interface_pattern = re.compile(r'^interface\s+(?P<name>\S+)$', re.IGNORECASE)

        # IOS 的 network 语句: network 10.0.0.0 0.255.255.255 area 0
        network_pattern = re.compile(
            r'^network\s+(?P<ip>\S+)\s+(?P<wildcard>\S+)\s+area\s+(?P<area>\S+)$',
            re.IGNORECASE
        )

        processes: Dict[str, Dict[str, Any]] = {}
        if not self.config_tree:
            return []

        for node in self.config_tree:
            header = header_pattern.match(node['content'].strip())
            if not header:
                continue

            pid = header.group('pid')
            process = processes.setdefault(pid, {
                'process_id': pid,
                'redistribute': [],
                'networks': [],
            })
            if header.group('vrf'):
                process['vrf'] = header.group('vrf')

            for child in node['child']:
                content = child['content'].strip()
                if not content or content.startswith('!'):
                    continue

                m = re.match(r'^router-id\s+(?P<rid>[\d.]+)$', content, re.IGNORECASE)
                if m:
                    process['router_id'] = m.group('rid')
                    continue

                m = re.match(
                    r'^redistribute\s+(?P<proto>\S+)(?P<rest>.*)$', content, re.IGNORECASE
                )
                if m:
                    process['redistribute'].append(
                        self._parse_redistribute(m.group('proto'), m.group('rest'))
                    )
                    continue

                m = network_pattern.match(content)
                if m:
                    try:
                        length = wildcard2length(m.group('wildcard'))
                        subnet = getNet(m.group('ip'), length2netmask(length))
                    except ValueError:
                        logger.debug(f"[{self.vendor}] 忽略无法识别的 OSPF network: {content}")
                        continue
                    process['networks'].append({'subnet': f'{subnet}/{length}',
                                                'area': m.group('area')})
                    continue

                m = re.match(r'^passive-interface\s+(?P<name>\S+)', content, re.IGNORECASE)
                if m:
                    process.setdefault('passive_interfaces', []).append(m.group('name'))

        # 接口层：OSPF 使能 + 接口地址 / cost
        interfaces_by_pid: Dict[str, List[Dict[str, Any]]] = {}

        for node in self.config_tree:
            iface_match = interface_pattern.match(node['content'].strip())
            if not iface_match:
                continue

            if_name = iface_match.group('name')
            local_ip = None
            local_prefix = None
            subnet = None
            cost = None
            passive = False
            bfd = False
            network_type = None
            priority = None
            ospf_areas = []

            for child in node['child']:
                content = child['content'].strip()
                if not content or content.startswith('!'):
                    continue

                tokens = content.split()

                # 接口地址: NX-OS `ip address a.b.c.d/len`, IOS `ip address ip mask`
                if len(tokens) >= 3 and tokens[0].lower() == 'ip' and tokens[1].lower() == 'address':
                    if 'secondary' in (t.lower() for t in tokens[3:]):
                        continue
                    if '/' in tokens[2]:
                        cidr = tokens[2]
                    elif len(tokens) >= 4:
                        cidr = f'{tokens[2]}/{tokens[3]}'
                    else:
                        continue
                    try:
                        ip_iface = ipaddress.ip_interface(cidr)
                    except ValueError:
                        logger.debug(f"[{self.vendor}] 忽略无法识别的接口地址: {content}")
                        continue
                    if ip_iface.version != 4:
                        continue
                    local_ip = str(ip_iface.ip)
                    local_prefix = ip_iface.network.prefixlen
                    subnet = f'{ip_iface.network.network_address}/{local_prefix}'
                    continue

                # OSPF 使能: `ip ospf <pid> area <area>` / `ip router ospf <pid> area <area>`
                m = re.match(
                    r'^ip\s+(?:router\s+)?ospf\s+(?P<pid>\S+)\s+area\s+(?P<area>\S+)$',
                    content, re.IGNORECASE
                )
                if m:
                    ospf_areas.append((m.group('pid'), m.group('area')))
                    continue

                m = re.match(r'^ip\s+ospf\s+cost\s+(?P<cost>\d+)$', content, re.IGNORECASE)
                if m:
                    cost = int(m.group('cost'))
                    continue

                if re.match(r'^ip\s+(?:router\s+)?ospf\s+passive-interface$',
                            content, re.IGNORECASE):
                    passive = True
                    continue

                if re.match(r'^ip\s+ospf\s+bfd$', content, re.IGNORECASE):
                    bfd = True
                    continue

                m = re.match(r'^ip\s+ospf\s+network\s+(?P<type>\S+)$', content, re.IGNORECASE)
                if m:
                    network_type = m.group('type')
                    continue

                m = re.match(r'^ip\s+ospf\s+priority\s+(?P<priority>\d+)$',
                             content, re.IGNORECASE)
                if m:
                    priority = int(m.group('priority'))

            for pid, area in ospf_areas:
                entry: Dict[str, Any] = {
                    'local_if': if_name,
                    'process_id': pid,
                    'area': area,
                }
                if local_ip is not None:
                    entry['local_ip'] = local_ip
                    entry['local_prefix'] = local_prefix
                    entry['subnet'] = subnet
                if cost is not None:
                    entry['cost'] = cost
                if passive:
                    entry['passive'] = True
                if bfd:
                    entry['bfd'] = True
                if network_type is not None:
                    entry['network_type'] = network_type
                if priority is not None:
                    entry['priority'] = priority
                interfaces_by_pid.setdefault(pid, []).append(entry)

        result = []
        for pid, process in processes.items():
            process['interfaces'] = interfaces_by_pid.pop(pid, [])
            result.append(process)

        # 接口上引用了未显式配置 router ospf 的进程, 也要保留
        for pid in sorted(interfaces_by_pid):
            result.append({'process_id': pid, 'interfaces': interfaces_by_pid[pid]})

        logger.info(f"[{self.vendor}] 解析到 {len(result)} 个 OSPF 进程")
        for process in result:
            logger.debug(
                f"  - ospf {process['process_id']}: "
                f"{len(process['interfaces'])} 个使能接口"
            )

        return result

    def parse_route_policy(self) -> List[Dict[str, Any]]:
        """
        解析 route-map 条目（只提取规则，不展开 prefix-list）

        记录 `match ip address prefix-list <name>` 引用的 prefix-list 名和
        `match ip address <acl>` 的 ACL 名，网段内容由 `parse_prefix_lists()` /
        `parse_access_lists()` 各自产出，本方法不重复展开。set 子句支持
        `as-path prepend / local-preference / metric / weight`，其余
        match / set 子句（community、as-path-filter、match interface 等）
        记进 `unsupported` 并置 `unresolved=1`。

        不做引用过滤，设备上配置的 route-map 全部产出；哪些被 neighbor 或
        redistribute 引用由组装阶段判断。

        Returns:
            List[Dict[str, Any]]: 每条 route-map 条目一项
        """
        header_pattern = re.compile(
            r'^route-map\s+(?P<name>\S+)\s+(?P<action>permit|deny)'
            r'(?:\s+(?P<seq>\d+))?$',
            re.IGNORECASE
        )

        maps: Dict[str, List[Dict[str, Any]]] = {}
        if not self.config_tree:
            return []

        for node in self.config_tree:
            header = header_pattern.match(node['content'].strip())
            if not header:
                continue

            name = header.group('name')
            action = header.group('action').lower()
            entries = maps.setdefault(name, [])

            seq = int(header.group('seq')) if header.group('seq') else None
            if seq is None:
                seq = max((e['seq'] for e in entries), default=0) + 10

            attrs: Dict[str, Any] = {}
            unsupported: List[str] = []
            unresolved = 0

            for child in node['child']:
                line = child['content'].strip()
                if not line or line.startswith('!'):
                    continue

                lowered = line.lower()

                # 描述行不影响匹配语义
                if lowered.startswith('description '):
                    continue

                if lowered.startswith('match '):
                    rest = line[len('match '):].strip()

                    if rest.lower().startswith('ip address prefix-list '):
                        names = attrs.setdefault('match_prefix_list', [])
                        for pl_name in rest[len('ip address prefix-list '):].split():
                            if pl_name not in names:
                                names.append(pl_name)
                        continue

                    if rest.lower().startswith('ip address '):
                        attrs['match_acl'] = rest[len('ip address '):].strip()
                        continue

                    unsupported.append(line)
                    unresolved = 1
                    continue

                if lowered.startswith('set '):
                    rest = line[len('set '):].strip()

                    m = re.match(r'^as-path\s+prepend\s+(?P<asns>.+)$', rest, re.IGNORECASE)
                    if m:
                        tokens = m.group('asns').split()
                        if all(t.isdigit() for t in tokens):
                            attrs['set_prepend'] = [int(t) for t in tokens]
                        else:
                            unsupported.append(line)
                            unresolved = 1
                        continue

                    m = re.match(r'^local-preference\s+(?P<value>\d+)$', rest, re.IGNORECASE)
                    if m:
                        attrs['set_local_pref'] = int(m.group('value'))
                        continue

                    m = re.match(r'^metric\s+(?P<value>\d+)$', rest, re.IGNORECASE)
                    if m:
                        attrs['set_med'] = int(m.group('value'))
                        continue

                    m = re.match(r'^weight\s+(?P<value>\d+)$', rest, re.IGNORECASE)
                    if m:
                        attrs['set_weight'] = int(m.group('value'))
                        continue

                    unsupported.append(line)
                    unresolved = 1
                    continue

                # continue / on-match 等控制流不属于展开范围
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

        logger.info(f"[{self.vendor}] 解析到 {len(result)} 条 route-map 规则")
        for name, entries in maps.items():
            logger.debug(f"  - {name}: {len(entries)} 条")

        return result


# ==================== 测试代码 ====================

if __name__ == "__main__":
    # 配置日志
    logging.basicConfig(
        level=logging.DEBUG,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )

    cisco_config = '''
ip access-list route-map-ospf
    235 permit ip any 10.18.24.12/32 
    240 remark IP-Group-Monitor_end
    245 remark IP-Group-Sec_start
    250 permit ip any 10.33.18.242/32 
    255 permit ip any 10.32.194.192/32
'''

    # 测试解析器
    from lib_config import get_parser
    import json

    print("=" * 60)
    print("Cisco 配置解析测试")
    print("=" * 60)

    # 获取解析器
    parser = get_parser('cisco_nx', cisco_config)
    print(f"\n{parser}\n")

    # 解析 ACL / 地址组 / 端口组
    result = parser.parse(sections=['access_lists', 'address_groups', 'port_groups'])

    print("\n解析结果:")
    print(f"  ACL 数量: {len(result.access_lists)}")
    print(f"  地址组数量: {len(result.address_groups)}")
    print(f"  端口组数量: {len(result.port_groups)}")
    print(json.dumps(result.to_dict(), ensure_ascii=False))
    for acl in result.access_lists:
        print(f"\n  ACL: {acl.acl_name}  type={acl.acl_type}  kind={acl.acl_kind}  number={acl.acl_number}")
        print(f"    规则数: {len(acl.entries)}")
        for entry in acl.entries:
            print(f"      {json.dumps(entry.to_dict(), ensure_ascii=False)}")

    for group in result.address_groups:
        print(f"\n  地址组: {group.name}  type={group.addr_type}")
        for entry in group.entries:
            print(f"      {json.dumps(entry.to_dict(), ensure_ascii=False)}")

    for group in result.port_groups:
        print(f"\n  端口组: {group.name}")
        for entry in group.entries:
            print(f"      {json.dumps(entry.to_dict(), ensure_ascii=False)}")

    # ---------------- L3 路由配置示例 ----------------
    # bbs1_dc09_m01 形态（NX-OS）：neighbor 块 + address-family 下挂策略，
    # 另有 shutdown 邻居和一个只在 NAT 用、不应进 l3_policy 的 route-map。
    l3_nx_config = '''
interface Ethernet1/5
  description to-dc07
  ip address 172.28.2.26/30
interface Ethernet1/27
  ip address 172.21.40.57/30
interface port-channel4000
  ip address 172.21.40.1/30
router bgp 4200090000
  router-id 172.21.32.3
  address-family ipv4 unicast
    network 10.128.0.0/12
    network 172.21.32.0/19
  neighbor 172.21.40.2
    remote-as 4200090000
    update-source port-channel4000
    next-hop-self
  neighbor 172.21.40.58
    remote-as 4200090104
    bfd
  neighbor 172.28.2.25
    remote-as 65107
    bfd
    address-family ipv4 unicast
      route-map rp_dc09_to_dc07_in in
      route-map rp_dc09_to_dc07_out out
  neighbor 172.21.48.166
    remote-as 4200091011
    shutdown
ip prefix-list pl_dc07_default seq 10 permit 0.0.0.0/0
ip prefix-list pl_dc07_default seq 20 permit 10.19.0.0/16 le 18
ip prefix-list pl_dc09_global seq 10 permit 10.128.0.0/12
ip prefix-list pl_dc09_global seq 20 permit 172.21.32.0/19 ge 19 le 24
route-map rp_dc09_to_dc07_in permit 10
  match ip address prefix-list pl_dc07_default
  set as-path prepend 4200090000 4200090000 4200090000 4200090000 4200090000
route-map rp_dc09_to_dc07_in permit 20
  match ip address prefix-list pl_dc09_global
  set local-preference 200
route-map rp_dc09_to_dc07_out permit 10
route-map rm_nat permit 10
  match interface Ethernet1/5
  set ip next-hop 1.1.1.1
'''

    # edr1_dc09_m01 形态（IOS）：OSPF 在接口上使能，route-map 用标准 ACL 匹配，
    # 且只挂在 redistribute static 上。
    l3_ios_config = '''
interface GigabitEthernet0/1
 description bds1.net.dc03::eth1/39::L3
 ip address 172.21.8.58 255.255.255.252
 ip ospf authentication message-digest
 ip ospf bfd
 ip ospf cost 30
 ip ospf 1 area 0
interface GigabitEthernet0/0
 ip address 172.21.8.65 255.255.255.252
 ip ospf authentication message-digest
 ip ospf cost 1
 ip ospf 1 area 0
router ospf 1
 router-id 172.21.0.9
 redistribute static metric-type 1 subnets route-map redisbute-ospf
router bgp 4200090107
 neighbor 172.21.8.57 remote-as 4200090104
 neighbor 172.21.8.57 bfd
 neighbor 172.21.8.57 timers 1 3
ip access-list standard route-map-ospf
 permit 9.234.1.0 0.0.0.255
 permit 9.234.101.0 0.0.0.255
route-map redisbute-ospf permit 10
 match ip address route-map-ospf
route-map unipay-produce permit 10
 match interface GigabitEthernet0/1
'''

    print("\n" + "=" * 60)
    print("L3 路由配置解析测试（NX-OS / bbs1_dc09_m01）")
    print("=" * 60)
    parser = get_parser('cisco_nx', l3_nx_config)
    l3_result = parser.parse(sections=['bgp', 'ospf', 'route_policy'])
    print(json.dumps({
        'bgp': l3_result.bgp,
        'ospf': l3_result.ospf,
        'route_policy': l3_result.route_policy,
    }, ensure_ascii=False, indent=2))

    print("\n" + "=" * 60)
    print("L3 路由配置解析测试（IOS / edr1_dc09_m01）")
    print("=" * 60)
    parser = get_parser('cisco_ios', l3_ios_config)
    l3_result = parser.parse(sections=['bgp', 'ospf', 'route_policy'])
    print(json.dumps({
        'bgp': l3_result.bgp,
        'ospf': l3_result.ospf,
        'route_policy': l3_result.route_policy,
    }, ensure_ascii=False, indent=2))

