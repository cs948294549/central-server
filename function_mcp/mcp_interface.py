from function_mcp.func_switch import run_cmd, get_vendor, create_change_order
from function_mcp.func_message import sendMessage
from function_mcp.func_cmdb import (
    search_device_list, location_device, query_cloud_bill, transIP,
    search_dedicated_line, get_dedicated_line_detail
)
from function_mcp.func_flow import query_flow_traffic, GROUPS, DIRECTIONS
from function_mcp.func_zabbix_flow import query_zabbix_port_traffic
from function_collector.func_search import get_ex_portinfo


# --------------------------
# MCP 工具定义 (纯手写，不依赖 SDK)
# --------------------------
MCP_TOOLS_prompt = [
    {
        "name": "run_cmd",
        "description": "登录交换机设备执行命令，获取执行结果",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ip": {"type": "string", "description": "交换机IP"},
                "cmds": {"type": "array", "description": "需要执行的命令列表"},
                "vendor": {"type": "string", "description": "设备厂商，没有获取到具体的信息就不填，可选[h3c/huawei/cisco_nx (nx系列)/cisco_xr(非nx系列)]"},
            },
            "required": ["ip", "cmds"]
        }
    },
    {
        "name": "location_device",
        "description": "用于定位设备并获取详细网络信息。输入设备名/SN/IP等关键字，返回该设备的多维度数据（设备信息、ARP表、LLDP邻居、MAC地址表、接口IP表等）。注意：返回数据有数量限制，适合查询单个或少量设备的详细信息，不适合批量获取完整列表。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "search_key": {"type": "string", "description": "关键字对于设备可模糊匹配，如 dc19 csw"},
            },
            "required": ["search_key"]
        }
    },
    {
        "name": "search_device_list",
        "description": "用于搜索并返回完整的设备列表。仅通过设备名（sysname）和设备自身描述信息（sysdesc，包含型号、版本等）进行筛选。返回完整的匹配设备列表，但仅包含设备基本信息（IP、设备名、型号、版本等），不包含ARP/LLDP/MAC表等详细数据。适合需要获取完整设备清单的场景。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sysname": {"type": "string", "description": "关键字对于设备可模糊匹配，如 dc19 csw"},
                "sysdesc_reg": {"type": "string", "description": "设备描述中可带设备型号，如 N9K-C9336C-FX2"},
            },
            "required": ["sysname"]
        }
    },
    # {
    #     "name": "send_message",
    #     "description": "发送消息通知（支持点对点和群组消息）",
    #     "inputSchema": {
    #         "type": "object",
    #         "properties": {
    #             "msg": {"type": "string", "description": "消息内容"},
    #             "msg_type": {"type": "string", "description": "消息类型：p2p（点对点）或 group（群组）"},
    #             "receiver": {"type": "string", "description": "接收者ID（p2p为用户ID，group为群组ID）"},
    #         },
    #         "required": ["msg", "msg_type", "receiver"]
    #     }
    # },
    # {
    #     "name": "get_vendor",
    #     "description": "获取设备厂商信息",
    #     "inputSchema": {
    #         "type": "object",
    #         "properties": {
    #             "ip": {"type": "string", "description": "设备IP"},
    #         },
    #         "required": ["ip"]
    #     }
    # },
    {
        "name": "query_cloud_bill",
        "description": "查询云平台账单信息，支持腾讯云和火山云。可按标签筛选，返回费用汇总、产品分类、支付方式等信息。默认不返回明细账单以节省内容。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cloud_provider": {"type": "string", "description": "云平台标识：tencent（腾讯云）或 volcano（火山云）"},
                "month": {"type": "string", "description": "账单月份，格式：yyyy-MM，如 2026-08"},
                "tag_key": {"type": "string", "description": "标签键（可选），用于筛选特定标签的资源，如：24H 网络带宽"},
                "tag_value": {"type": "string", "description": "标签值（可选），配合tag_key使用，如：24H 网络带宽"},
                "include_details": {"type": "boolean", "description": "是否包含明细账单（默认false），设为true时返回每条资源的详细信息"}
            },
            "required": ["cloud_provider", "month"]
        }
    },
    {
        "name": "transIP",
        "description": "给文本里每一行的 IP 补上 CMDB 归属描述，格式：IP(描述)。用于把 mtr/traceroute 记录的裸 IP 转换成可读的交换机/服务器路径。每行只处理第一个匹配到的 IP，查不到描述的 IP 原样保留。仅覆盖内网交换机与内网服务器，公网 IP（运营商/CDN 等）和未登记的内网 IP 查不到属正常现象，原样返回即可，不代表查询失败。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ip_text": {"type": "string", "description": "原始文本，如 mtr/traceroute 的执行结果，可多行"},
                "search_type": {"type": "string", "description": "查询类型：switch（按交换机查，返回 sysname）或 server（按服务器查，返回产品名+使用人+描述），默认 switch"},
            },
            "required": ["ip_text"]
        }
    },
    {
        "name": "query_flow_traffic",
        "description": "查询某条网络线路（公网出口或专线）在指定方向上的明细 IP 大流量统计（基于 esflow/ElastiFlow），必须同时指定线路 group 和方向 direction。用于排查出口大流量 IP、定位异常占用带宽的服务器。默认查询最近 30 分钟。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "group": {
                    "type": "string",
                    "enum": list(GROUPS),
                    "description": "不要自定义生成，只能用枚举列表",
                },
                "direction": {
                    "type": "string",
                    "enum": list(DIRECTIONS),
                    "description": "方向，必填，相对线路主站点（名称里第一个站点）：如 博兴-M5专线+入口=M5→博兴 博兴-M5专线+出口=博兴→M5",
                },
                "top_n": {"type": "integer", "description": "每个方向返回前 N 个 IP，默认 5"},
                "last_minutes": {"type": "integer", "description": "查询最近 N 分钟，默认 30；传了 time_min 时忽略此项"},
                "time_min": {"type": "string", "description": "起始时间，北京时间，格式如 2026-12-09 08:00 或 2026-12-09T08:00:00"},
                "time_max": {"type": "string", "description": "结束时间，北京时间，格式同 time_min；只传 time_min 时默认到当前时刻"}
            },
            "required": ["group", "direction"]
        }
    },
    {
        "name": "query_zabbix_port_traffic",
        "description": "查询设备端口或指定监控项在时间段的 Zabbix 流量数据，返回峰值/均值/Top N 采样点；port_id（接口流量）与 item_key（任意单监控项）二选一，raw=true 时额外返回全部原始采样点。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "设备名（Zabbix 中的 host），如 pcs1_dc07_m01、dc07-95th-quota"},
                "port_id": {"type": "string", "description": "接口索引，如 436231168（net.if.in[436231168] 里的编号），与 item_key 二选一"},
                "item_key": {"type": "string", "description": "监控项 key（Zabbix item 的 key_ 精确值），如 current_bps.eth1_47，与 port_id 二选一"},
                "last_minutes": {"type": "integer", "description": "查询最近 N 分钟，默认 60；传了 start_time 时忽略"},
                "start_time": {"type": "string", "description": "起始时间，北京时间，格式如 2026-12-09 04:00 或 2026-12-09T04:00:00"},
                "end_time": {"type": "string", "description": "结束时间，北京时间，格式同 start_time；不传默认当前时刻"},
                "top_n": {"type": "integer", "description": "返回前 N 个峰值采样点，默认 10"},
                "raw": {"type": "boolean", "description": "为 true 时额外返回全部原始采样点（points 列表），默认 false"}
            },
            "required": ["host"]
        }
    },
    {
        "name": "get_ex_portinfo",
        "description": "按设备 IP 返回该设备的完整端口列表（含 port_id、接口名 if_name、速率、光模块/链路状态、管理状态、接口别名、对端 LLDP 邻居、三层网关 IP 等）。port_id 可直接作为 query_zabbix_port_traffic 的 port_id 参数使用。适合在不知道接口索引时，先按 IP 查到端口表再定位接口；只需单台设备时使用。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ip": {"type": "string", "description": "设备管理 IP，如 10.39.224.11"}
            },
            "required": ["ip"]
        }
    },
    {
        "name": "search_dedicated_line",
        "description": "查询专线台账列表（对应 /api/dedicated_line/list）。只支持两种搜索条件：线路编码（circuit_code，运营商电路号/订单号）和专线名称（line_name，模糊匹配），两者都不传则返回全部。每条记录含专线类型、带宽、成本、两端位置及互联组概要（A/Z 端设备与端口）。不含图片与路由图。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "circuit_code": {"type": "string", "description": "线路编码（运营商电路号/订单号），模糊匹配"},
                "line_name": {"type": "string", "description": "专线名称，模糊匹配"},
            },
            "required": []
        }
    },
    {
        "name": "get_dedicated_line_detail",
        "description": "查询单条专线详情（对应 /api/dedicated_line/detail）。按线路编码精确匹配优先，其次按专线名称模糊匹配；名称命中多条时只返回候选列表，需要改用线路编码精确定位。返回两端位置/光交/引接缆、路径、距离、成本及互联组两端设备与端口；图片与路由图不返回。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "circuit_code": {"type": "string", "description": "线路编码（运营商电路号/订单号），精确匹配"},
                "line_name": {"type": "string", "description": "专线名称，模糊匹配"},
            },
            "required": []
        }
    },
    {
        "name": "create_change_order",
        "description": "创建网络设备变更工单（含执行命令与回滚命令，提交后由平台下发执行,提交前先展示变更内容）。命令编写要点：\n1. 多条命令用换行符 \\n 分隔；\n2.首行必须进入配置模式：Cisco 用configure terminal / conf t，H3C/华为用 system-view；\n3. 末尾退出到用户视图再保存：Cisco 用 end + copy running-config startup-config，H3C/华为用 return + save。save 之后不要再补 y/N，平台会自动应答。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "order_content": {
                    "type": "object",
                    "description": "工单内容",
                    "properties": {
                        "title": {"type": "string", "description": "工单标题，简要描述变更内容"},
                        "descrip": {"type": "string", "description": "工单详细描述，说明变更目的、影响范围、注意事项等"}
                    },
                    "required": ["title", "descrip"]
                },
                "devices": {
                    "type": "array",
                    "description": "设备配置列表",
                    "items": {
                        "type": "object",
                        "properties": {
                            "ip": {"type": "string", "description": "设备IP地址"},
                            "cmd_exec": {"type": "string", "description": "执行命令（多行命令用换行符分隔）。必须以进入配置模式的命令开头：Cisco设备用'configure terminal'或'conf t'，H3C/华为设备用'system-view'"},
                            "cmd_roll": {"type": "string", "description": "回滚命令（多行命令用换行符分隔）。必须以进入配置模式的命令开头，用于在变更失败时恢复配置"},
                            "batch": {"type": "integer", "description": "执行批次，用于分批执行，默认为1"},
                            "tag": {"type": "string", "description": "设备标签，用于标识此设备的变更内容"}
                        },
                        "required": ["ip", "cmd_exec", "cmd_roll"]
                    }
                }
            },
            "required": ["order_content", "devices"]
        }
    }
]


MCP_TOOLS = {
    "run_cmd": run_cmd,
    "location_device": location_device,
    "search_device_list": search_device_list,
    "query_cloud_bill": query_cloud_bill,
    "transIP": transIP,
    "query_flow_traffic": query_flow_traffic,
    "query_zabbix_port_traffic": query_zabbix_port_traffic,
    "get_ex_portinfo": get_ex_portinfo,
    "search_dedicated_line": search_dedicated_line,
    "get_dedicated_line_detail": get_dedicated_line_detail,
    "create_change_order": create_change_order
}
