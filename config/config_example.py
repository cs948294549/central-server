class Config:
    """中心服务配置"""
    # API服务配置
    service_ip = "0.0.0.0"
    service_port = 8080
    log_level = "INFO"

    # WebSocket服务配置
    websocket_enable = True
    websocket_ip = "0.0.0.0"
    websocket_port = 8081

    # JWT 认证配置
    # 注意：JWT Secret Key 是后端专用密钥，用于签名和验证 Token
    # ⚠️ 重要：修改此密钥后，所有已签发的 Token 将立即失效，用户需重新登录
    # 生产环境请使用强随机密钥，运行: python scripts/generate_secret_key.py
    jwt_secret_key = "xxxpXVCJ9.eyJ1c2VybmFtZSI6ImFkbWlu"
    jwt_algorithm = "HS256"
    jwt_expire_hours = 24  # JWT Token 有效期（小时）

    # AES 密钥，用于解密前端登录时对LDAP密码的加密（需与前端 AES_SECRET 保持一致，自行填写）
    aes_secret = "xx"

    # LDAP/AD 认证配置
    # 认证方式：先用只读代理账号(ldap_bind_dn/ldap_bind_password)搜索用户DN，再用该DN+用户密码单独bind校验
    ldap_server = "ldap.example.com"  # LDAP/AD 服务器地址
    ldap_port = 389
    ldap_use_ssl = False
    ldap_bind_dn = "CN=LDAP-Proxy-Read,OU=Service Account,DC=example,DC=com"  # 只读代理账号DN
    ldap_bind_password = "xx"  # 只读代理账号密码，自行填写
    ldap_base_dn = "DC=example,DC=com"  # 用户搜索base DN
    ldap_user_search_filter = "(sAMAccountName={username})"  # 用户搜索过滤器

    # 时间戳验证配置
    # Apptime 时间戳允许的最大偏差（秒），用于防止重放攻击
    timestamp_tolerance = 300  # 默认 5 分钟

    # ⚠️ 统一认证说明：
    # 所有用户数据存储在 users 表中，支持两种认证方式：
    # 1. Web 用户登录：POST /system/login 获取 JWT Token，后续请求使用 Authorization: Bearer <token>
    # 2. API 调用：直接使用 username 作为 key，md5(identify+timestamp) 作为 secret
    # 详细文档请查看: docs/AUTHENTICATION.md

    # 定时任务配置
    # 是否启用定时任务功能：False 时调度器不启动，tasks/task_config.yaml 中的任务全部不注册
    task_enable = True
    task_config_file = "config/task_config.yaml"

    # 数据采集配置
    collect_enable = True
    collect_kafka_topic = "collect_data"

    # Agent 管理平台配置
    # 调度线程 + 工作线程池，负责把 todo 派发给各 Agent 容器
    # 设计文档见 projects/claude_agent/docs/AGENT_SCHEDULING.md
    agent_enable = True
    # 全局并发上限：同时在跑的 todo 数。各角色的上限在 agent_endpoints 表里单独配
    agent_max_concurrent = 10

    # Syslog服务器配置
    # 旧管线已废弃，syslog 采集/解析/告警由 switchlog 独立进程负责
    syslog_enable = False
    syslog_kafka_topic = "syslog_data"

    # 消息队列配置
    # 消息队列类型: "kafka" 或 "redis"
    queue_type = "redis"  # 默认使用 Redis 队列，切换为 "kafka" 使用 Kafka

    # Kafka 配置
    kafka_server = ["localhost:9092"]

    # Redis配置
    redis_host = "localhost"
    redis_port = 6379
    redis_db = 0

    # Redis队列配置（用于替代Kafka）
    queue_key_collect = "queue:collect_data"
    queue_key_syslog = "queue:syslog_data"

    # MySQL配置
    mysql_config = {
        "db_host": "localhost",
        "db_user": "root",
        "db_token": "root",
        "db_port": 3306,
        "db_name": "netops",  # 数据库名称
    }

    # SNMP配置
    snmp_community = "public"  # SNMP团体字符串

    # SSH配置 影响设备登陆
    ssh_username = "admin"  # SSH用户名（必须修改）
    ssh_password = "password"  # SSH密码（必须修改）

    # tencent 影响腾讯云查询
    tencent_SECRET_ID = ""
    tencent_SECRET_KEY = ""

    # ark 影响火山云查询
    volcano_ACCESS_KEY_ID = ""
    volcano_SECRET_ACCESS_KEY = ""

    # ocean cmdb的token
    # 仅影响服务器归属查询（func_cmdb.transIP / searchServer）；
    # esflow 本身只能查流量 Top，IP 归属完全依赖这个 token
    cmdb_access_token = ""

    # Elasticsearch 配置（esflow/ElastiFlow 流量查询）
    es_hosts = ["https://localhost:9200"]
    es_user = "elastic"
    es_password = ""
    es_verify_certs = False  # 生产环境建议使用 True 并配置证书

    # Zabbix API 配置
    zabbix_config = {
        "api_url": "http://xxx/api_jsonrpc.php",
        "api_token": "xxx"  # API token（必须修改为你自己的）
    }

    # 企业微信智能机器人消息推送（经 network_bot 的 /api/send 转发，复用其长连接）
    wecom_bot_config = {
        "api_url": "http://localhost:3000/api/send",
        "timeout": 10,
    }

    # SABase 对外接口 Token（GET /operations/api/v1/servers 需要 servers:read）
    sabase_token = ""

class LocalConfig:
    sign_key = "xx"