"""Docker Hub 仓库商店：精选官方镜像目录、镜像标签与元数据解析、Compose 生成与一键安装。

网络说明：本机与 NAS 直连 hub.docker.com 往往不可达，因此：
- 目录内置 16 个常用 Docker Hub 官方镜像（介绍、拉取数、星标、端口、数据卷均已核实）；
- 实时标签列表通过 Docker 镜像加速站的 Registry v2 接口读取（tags/list）；
- 镜像默认端口 / 数据卷 / 描述通过镜像清单的 config blob 读取；
- 只有「在线搜索 Docker Hub」才访问 hub.docker.com，不可达时返回 online=False，由界面提示改用镜像名直读。
"""

from __future__ import annotations

import gzip
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

import net_accel
import dockerhub_auth
from app_store import install_app
from deploy_engine import DeployError, LogFn

HUB_API = "https://hub.docker.com/v2"
HUB_WEB = "https://hub.docker.com"
# 1ms.run 镜像搜索服务：国内直连，覆盖 Docker Hub 全量镜像并支持翻页（与 docker.1ms.run 同一运营方）
MIRROR_SEARCH_URL = "https://1ms.run/api/v1/registry/search"
SEARCH_MIRROR_HOSTS = ("docker.1ms.run", "hub.rat.dev")
CATALOG_MIRROR_MAX = 4          # 目录回退 _catalog 时并发探测的镜像仓库数量上限
HUB_API_FAIL_TTL = 600.0
_HUB_API_BAD_UNTIL = 0.0

# 国内可用的 Docker 镜像仓库（加速站）。商店启动时会并发探测每个地址能否真实读取 Docker Hub 镜像标签，
# 可用的排在前面并作为「建议写入 NAS 的 registry-mirrors」；不可用/需登录的只展示状态、不参与请求。
MIRROR_SITES: tuple[dict, ...] = (
    {"base": "https://docker.1ms.run", "name": "毫秒镜像", "note": "公开可用，支持官方与社区镜像"},
    {"base": "https://docker.1panel.live", "name": "1Panel 镜像加速", "note": "公开可用，1Panel 官方加速线路"},
    {"base": "https://hub.rat.dev", "name": "Rat's Hub", "note": "公开可用，Docker Hub 反向代理"},
    {"base": "https://docker.m.daocloud.io", "name": "DaoCloud 镜像站", "note": "公开可用，需 Bearer 认证（客户端已自动处理）"},
    {"base": "https://dockerproxy.net", "name": "DockerProxy", "note": "公开代理，网络不稳时自动跳过"},
    {"base": "https://docker.xuanyuan.me", "name": "轩辕镜像", "note": "公开代理，响应慢时自动跳过"},
    {"base": "https://docker.rainbond.cc", "name": "Rainbond 镜像", "note": "公开代理，网络不稳时自动跳过"},
    {"base": "https://docker.1panel.top", "name": "1Panel.top 加速", "note": "公开代理，限流时自动跳过"},
    {"base": "https://docker.fnnas.com", "name": "飞牛镜像仓库", "note": "飞牛 NAS 环境可用，其他网络可能需登录", "public": False},
    {"base": "https://docker.nju.edu.cn", "name": "南京大学镜像站", "note": "校园镜像，可能限制来源 IP"},
    {"base": "https://docker.hlmirror.com", "name": "浩瀚镜像", "note": "公开镜像，部分内容需登录", "public": False},
    {"base": "https://mirror.ccs.tencentyun.com", "name": "腾讯云内网镜像", "note": "仅腾讯云服务器内网可用", "public": False},
)
MIRROR_BASES = tuple(site["base"] for site in MIRROR_SITES)
# 无需登录即可使用的公开镜像站（自动加速展示用；实测后仍以 mirror_status 的可用集合为准）
PUBLIC_MIRROR_BASES = tuple(site["base"] for site in MIRROR_SITES if site.get("public", True))
TAG_MIRRORS = MIRROR_BASES
BLOB_MIRRORS = MIRROR_BASES
MANIFEST_ACCEPT = (
    "application/vnd.oci.image.index.v1+json, "
    "application/vnd.docker.distribution.manifest.list.v2+json, "
    "application/vnd.oci.image.manifest.v1+json, "
    "application/vnd.docker.distribution.manifest.v2+json"
)
HUB_CATEGORIES = ("全部", "数据库", "缓存与消息", "Web 与代理", "开发运维", "内容建站", "镜像直装")
DOCKER_REGISTRIES = ("", "docker.io", "index.docker.io", "registry-1.docker.io")

_SEG = r"[a-z0-9]+(?:[._-][a-z0-9]+)*"
IMAGE_RE = re.compile(
    r"^(?:(?P<registry>(?:[a-z0-9-]+\.)+[a-z0-9-]+(?::\d+)?|localhost(?::\d+)?)/)?"
    r"(?P<repo>" + _SEG + r"(?:/" + _SEG + r")*)"
    r"(?::(?P<tag>[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}))?$"
)
CONTAINER_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,62}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
VOLUME_RE = re.compile(r"^(?P<host>\./[^\s:]+|/[^\s:]+):(?P<container>/[^\s:]*)(?::(?P<mode>ro|rw))?$")


@dataclass(frozen=True)
class HubImage:
    id: str
    name: str
    category: str
    repo: str
    tag: str
    port: int
    tagline: str
    intro: str
    highlights: tuple[str, ...]
    docs: str
    ports: tuple[int, ...] = ()
    volumes: tuple[str, ...] = ()
    environment: dict[str, str] = field(default_factory=dict)
    command: str = ""
    user: str = ""
    readiness: str = "tcp"
    pulls: int = 0
    stars: int = 0
    updated: str = ""

    @property
    def image(self) -> str:
        return f"{self.repo}:{self.tag}"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "repo": self.repo,
            "image": self.image,
            "tag": self.tag,
            "port": self.port,
            "ports": list(self.ports or (self.port,)),
            "volumes": list(self.volumes),
            "env": dict(self.environment),
            "command": self.command,
            "user": self.user,
            "readiness": self.readiness,
            "tagline": self.tagline,
            "intro": self.intro,
            "highlights": list(self.highlights),
            "docs": self.docs,
            "official": True,
            "pulls": self.pulls,
            "stars": self.stars,
            "updated": self.updated,
            "builtin": True,
            "source": "builtin",
        }


def _img(
    id: str, name: str, category: str, repo: str, tag: str, port: int,
    tagline: str, intro: str, highlights: tuple[str, ...],
    *, ports: tuple[int, ...] = (), volumes: tuple[str, ...] = (),
    environment: dict[str, str] | None = None, command: str = "", user: str = "",
    readiness: str = "tcp", pulls: int = 0, stars: int = 0, updated: str = "",
) -> HubImage:
    env = {"TZ": "Asia/Shanghai"}
    if environment:
        env.update(environment)
    return HubImage(
        id=id, name=name, category=category, repo=repo, tag=tag, port=port,
        tagline=tagline, intro=intro, highlights=highlights,
        docs=f"{HUB_WEB}/_/{repo.split('/')[-1]}" if "/" not in repo else f"{HUB_WEB}/r/{repo}",
        ports=ports or (port,), volumes=volumes, environment=env,
        command=command, user=user, readiness=readiness,
        pulls=pulls, stars=stars, updated=updated,
    )


HUB_CATALOG: tuple[HubImage, ...] = (
    _img(
        "nginx", "Nginx", "Web 与代理", "nginx", "stable-alpine", 80,
        "高性能 Web 服务器与反向代理",
        "Nginx 官方镜像的稳定 Alpine 分支，体积小、启动快，可作为静态网站服务器、反向代理或负载均衡器。默认首页开箱即可访问，容器内监听 80 端口；需要自定义站点时，把配置放到安装目录并挂载到 /etc/nginx/conf.d 即可。",
        ("官方 stable-alpine 稳定分支", "默认即可提供 HTTP 服务", "可挂载 nginx.conf / conf.d 做反向代理", "常作为其他服务的前置网关"),
        readiness="http", pulls=13765884742, stars=21451, updated="2026-12-24",
    ),
    _img(
        "httpd", "Apache httpd", "Web 与代理", "httpd", "latest", 80,
        "Apache HTTP Server 官方镜像",
        "Apache httpd 是最经典的 Web 服务器之一，支持 .htaccess、丰富的模块与虚拟主机配置。默认页面（It works!）开箱可用，网站根目录位于容器内 /usr/local/apache2/htdocs，监听 80 端口。",
        ("官方维护，长期稳定更新", "默认页面开箱可访问", "支持 .htaccess 与富模块生态", "可挂载 ./data 到网站根目录发布页面"),
        readiness="http", volumes=("./data:/usr/local/apache2/htdocs",),
        pulls=4772953380, stars=4935, updated="2026-12-21",
    ),
    _img(
        "redis", "Redis", "缓存与消息", "redis", "alpine", 6379,
        "内存键值数据库与高速缓存",
        "Redis 官方 Alpine 镜像，可用于缓存、会话存储、消息队列与排行榜等场景，支持持久化与主从复制。默认端口 6379，数据目录 /data 已挂载到安装目录的 data 子目录；对公网开放前请在配置中开启访问密码。",
        ("内存读写，延迟极低", "支持 RDB/AOF 持久化", "可用于缓存、队列与分布式锁", "已默认挂载 ./data 持久化数据"),
        volumes=("./data:/data",), readiness="tcp",
        pulls=12047139399, stars=13651, updated="2026-12-23",
    ),
    _img(
        "mysql", "MySQL", "数据库", "mysql", "latest", 3306,
        "最流行的开源关系型数据库",
        "MySQL 官方镜像，适合承载各类 Web 应用与业务数据库。首次启动会按环境变量创建 root 密码与初始数据库，数据目录 /var/lib/mysql 已挂载到 ./data 持久化。首次初始化需要 20~60 秒，请耐心等待端口就绪。",
        ("官方镜像，持续跟随新版本", "一键设置 root 密码与初始库", "数据目录已挂载，重建容器不丢数据", "兼容所有 MySQL 客户端与 ORM"),
        volumes=("./data:/var/lib/mysql",),
        environment={"MYSQL_ROOT_PASSWORD": "changeme123", "MYSQL_DATABASE": "nas"},
        readiness="tcp", pulls=5391548387, stars=16204, updated="2026-12-22",
    ),
    _img(
        "mariadb", "MariaDB", "数据库", "mariadb", "latest", 3306,
        "MySQL 兼容的开源关系数据库分支",
        "MariaDB 由 MySQL 原作者主导维护，完全兼容 MySQL 协议与 SQL 语法，新版本在查询优化与安全特性上更活跃。通过环境变量设置 root 密码与初始数据库，数据目录 /var/lib/mysql 已挂载到 ./data。",
        ("与 MySQL 协议完全兼容", "官方镜像体积小、更新快", "支持 Galera 集群扩展", "数据目录已挂载持久化"),
        volumes=("./data:/var/lib/mysql",),
        environment={"MARIADB_ROOT_PASSWORD": "changeme123", "MARIADB_DATABASE": "nas"},
        readiness="tcp", pulls=3331231373, stars=6121, updated="2026-12-22",
    ),
    _img(
        "postgres", "PostgreSQL", "数据库", "postgres", "latest", 5432,
        "功能强大的开源对象关系数据库",
        "PostgreSQL 官方镜像，支持 JSONB、全文检索、地理信息与丰富扩展，适合复杂业务与数据分析。通过 POSTGRES_PASSWORD 设置超级用户密码，数据目录位于 /var/lib/postgresql，已挂载到 ./data。",
        ("ACID 事务与丰富的数据类型", "强大的扩展生态（PostGIS、pgvector）", "默认创建指定名称的业务库", "数据目录已挂载持久化"),
        volumes=("./data:/var/lib/postgresql",),
        environment={"POSTGRES_PASSWORD": "postgres", "POSTGRES_DB": "nas"},
        readiness="tcp", pulls=13510634993, stars=15073, updated="2026-12-22",
    ),
    _img(
        "mongo", "MongoDB", "数据库", "mongo", "latest", 27017,
        "面向文档的 NoSQL 数据库",
        "MongoDB 官方镜像，以类 JSON 的文档存储数据，模式灵活，适合日志、内容管理与物联网数据。首次启动可通过环境变量初始化管理员账号，数据目录 /data/db 已挂载到 ./data/db。",
        ("文档模型，字段可灵活变化", "内置副本集与分片能力", "首次启动自动创建管理员账号", "适合日志、IoT 与内容数据"),
        volumes=("./data/db:/data/db",),
        environment={"MONGO_INITDB_ROOT_USERNAME": "admin", "MONGO_INITDB_ROOT_PASSWORD": "changeme123"},
        readiness="tcp", pulls=4992404648, stars=10755, updated="2026-12-16",
    ),
    _img(
        "influxdb", "InfluxDB", "数据库", "influxdb", "latest", 8086,
        "高性能时序数据库与监控面板",
        "InfluxDB 2.x 面向指标、监控与物联网时序数据，内置采集、Flux 查询与可视化面板。首次启动按环境变量自动完成初始化（管理员、组织、存储桶与 Token），访问 8086 端口即可进入 Web 界面。",
        ("专为时间序列数据设计", "内置 Bucket、任务与告警", "自带 Web 仪表盘", "首次启动自动初始化账号"),
        volumes=("./data/etc:/etc/influxdb2", "./data/lib:/var/lib/influxdb2"),
        environment={
            "DOCKER_INFLUXDB_INIT_MODE": "setup",
            "DOCKER_INFLUXDB_INIT_USERNAME": "admin",
            "DOCKER_INFLUXDB_INIT_PASSWORD": "changeme12345",
            "DOCKER_INFLUXDB_INIT_ORG": "nas",
            "DOCKER_INFLUXDB_INIT_BUCKET": "nas",
            "DOCKER_INFLUXDB_INIT_ADMIN_TOKEN": "nas-influx-token-changeme",
        },
        readiness="http", pulls=1127994141, stars=2016, updated="2026-12-19",
    ),
    _img(
        "clickhouse", "ClickHouse Server", "数据库", "clickhouse/clickhouse-server", "latest", 8123,
        "列式存储的实时分析数据库",
        "ClickHouse 是开源列式分析数据库（OLAP），擅长对海量数据做实时聚合查询，比传统数据库快数十到上千倍。HTTP 接口端口 8123，原生 TCP 端口 9000，数据目录 /var/lib/clickhouse 已挂载到 ./data/data。",
        ("列式存储，亿级数据秒级聚合", "HTTP 与原生 TCP 双协议", "适合日志分析与指标仓库", "首次启动已创建 admin / changeme123"),
        ports=(8123, 9000),
        volumes=("./data/data:/var/lib/clickhouse", "./data/logs:/var/log/clickhouse-server"),
        environment={
            "CLICKHOUSE_USER": "admin",
            "CLICKHOUSE_PASSWORD": "changeme123",
            "CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT": "1",
        },
        readiness="http", pulls=408457849, stars=284, updated="2026-12-24",
    ),
    _img(
        "memcached", "Memcached", "缓存与消息", "memcached", "latest", 11211,
        "轻量高性能分布式内存缓存",
        "Memcached 是经典的内存键值缓存，协议简单、延迟极低，常用来为数据库或网页应用减轻读压力。默认端口 11211，本身不做持久化，重启后数据清空。",
        ("极低延迟的纯内存缓存", "单容器零配置即可使用", "协议简单，几乎所有语言都有客户端", "适合作为数据库前置缓存"),
        readiness="tcp", pulls=13479176879, stars=2479, updated="2026-12-21",
    ),
    _img(
        "rabbitmq", "RabbitMQ", "缓存与消息", "rabbitmq", "management", 15672,
        "开源消息队列与 AMQP 代理（带管理后台）",
        "RabbitMQ 官方 management 镜像，内置 AMQP 消息队列与 Web 管理后台。15672 端口为管理界面（默认账号 admin / changeme123），5672 端口供应用收发消息，适合任务排队与系统解耦。",
        ("支持 AMQP、MQTT、STOMP 多协议", "自带 Web 管理后台", "支持死信队列与延迟消息", "数据目录已挂载持久化"),
        ports=(15672, 5672),
        volumes=("./data:/var/lib/rabbitmq",),
        environment={"RABBITMQ_DEFAULT_USER": "admin", "RABBITMQ_DEFAULT_PASS": "changeme123"},
        readiness="http", pulls=3961088753, stars=5379, updated="2026-12-23",
    ),
    _img(
        "adminer", "Adminer", "Web 与代理", "adminer", "latest", 8080,
        "单文件数据库 Web 管理面板",
        "Adminer 用单个 PHP 文件实现数据库管理，支持 MySQL、MariaDB、PostgreSQL、SQLite、Elasticsearch 等，界面轻量、启动即用。部署后访问 8080 端口，填入数据库地址、账号与密码即可登录管理。",
        ("单文件实现，启动即用", "支持 MySQL / PostgreSQL / SQLite 等", "无需额外配置即可连接其他容器", "适合临时或日常数据库运维"),
        readiness="http", pulls=416193591, stars=983, updated="2026-12-21",
    ),
    _img(
        "traefik", "Traefik", "Web 与代理", "traefik", "latest", 8080,
        "云原生边缘路由器与反向代理",
        "Traefik 是面向容器与微服务的现代反向代理，可自动发现服务并申请证书。此模板以 --api.insecure=true 启动并映射 8080 端口，部署完成后直接访问 8080 即可看到 Dashboard；正式对外提供服务时请改为安全模式并挂载静态配置。",
        ("自动发现容器并生成路由", "内置 Dashboard 可视化路由", "原生支持 Let's Encrypt 证书", "单二进制、资源占用低"),
        ports=(8080, 80), command="--api.insecure=true --entrypoints.web.address=:80",
        readiness="http", pulls=3647743821, stars=3687, updated="2026-12-20",
    ),
    _img(
        "jenkins", "Jenkins", "开发运维", "jenkins/jenkins", "lts", 8080,
        "开源持续集成与自动化服务器",
        "Jenkins 是最流行的 CI/CD 自动化服务器，支持流水线、上千个插件与定时构建。部署后访问 8080 端口完成解锁与初始化，管理员初始密码位于数据目录的 secrets/initialAdminPassword。首次启动约需 1 分钟，已默认以 root 运行以兼容 NAS 目录权限。",
        ("Pipeline 流水线即代码", "1800+ 插件覆盖构建与部署", "支持定时构建与 Webhook", "数据目录已挂载到 ./data"),
        ports=(8080, 50000), volumes=("./data:/var/jenkins_home",),
        environment={"JAVA_OPTS": "-Duser.timezone=Asia/Shanghai"},
        user="root", readiness="http", pulls=5018129737, stars=4264, updated="2026-12-22",
    ),
    _img(
        "sonarqube", "SonarQube", "开发运维", "sonarqube", "latest", 9000,
        "代码质量与安全扫描平台",
        "SonarQube 社区版可对 Java、JS、Python、Go 等 30+ 语言做静态代码分析，发现 Bug、漏洞与代码异味。访问 9000 端口，默认账号 admin / admin。首次启动较慢（1~3 分钟），且要求宿主机内存 ≥ 2GB、vm.max_map_count ≥ 262144。",
        ("30+ 语言静态代码分析", "漏洞与代码异味可视化报告", "支持与 CI 流水线集成", "数据、扩展、日志已挂载到 ./data"),
        volumes=(
            "./data/data:/opt/sonarqube/data",
            "./data/extensions:/opt/sonarqube/extensions",
            "./data/logs:/opt/sonarqube/logs",
        ),
        readiness="http", pulls=1234391034, stars=2564, updated="2026-12-16",
    ),
    _img(
        "ghost", "Ghost", "内容建站", "ghost", "latest", 2368,
        "现代化的博客与内容发布平台",
        "Ghost 是开源的博客与 Newsletter 平台，写作体验好、主题丰富，内置会员订阅与 SEO 优化。访问 2368 端口完成站点初始化，内容与主题保存在 /var/lib/ghost/content，已挂载到 ./data。",
        ("专注写作的现代编辑器", "内置会员订阅与邮件推送", "主题与插件生态丰富", "内容目录已挂载持久化"),
        volumes=("./data:/var/lib/ghost/content",),
        readiness="http", pulls=384807675, stars=1810, updated="2026-12-19",
    ),
)


def hub_catalog() -> list[dict]:
    """返回内置 Docker Hub 镜像目录（可直接序列化给前端）。"""
    return [a.to_dict() for a in HUB_CATALOG]


def _find_catalog(repo: str) -> HubImage | None:
    repo = (repo or "").strip().lower()
    short = repo[len("library/"):] if repo.startswith("library/") else repo
    for a in HUB_CATALOG:
        if a.repo == short or a.repo == repo:
            return a
    return None


# --------------------------------------------------------------------------- #
# 镜像引用解析与网络读取
# --------------------------------------------------------------------------- #

_MIRROR_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::\d{2,5})?$")


def normalize_mirror_host(mirror: str) -> str:
    """把用户/界面给出的镜像仓库地址规范成主机名（如 https://docker.1ms.run/ → docker.1ms.run）。"""
    text = (mirror or "").strip().lower()
    if not text:
        return ""
    text = re.sub(r"^https?://", "", text).rstrip("/")
    if "/" in text or not _MIRROR_HOST_RE.fullmatch(text):
        raise DeployError(f"镜像仓库地址不合法：{mirror}（示例：docker.1ms.run 或 https://docker.1ms.run）")
    return text


def parse_image_ref(ref: str) -> dict:
    """解析并校验镜像引用，返回 {registry, repo, tag, full_repo, canonical}。"""
    text = (ref or "").strip()
    if not text or len(text) > 220:
        raise DeployError("镜像名不能为空，且长度不超过 220")
    if any(c in text for c in " \t\r\n\"'\\;"):
        raise DeployError(f"镜像名包含非法字符：{text}")
    m = IMAGE_RE.fullmatch(text)
    if not m:
        raise DeployError(f"镜像名格式不合法：{text}（示例：nginx:stable-alpine、linuxserver/plex:latest）")
    registry = m.group("registry") or ""
    repo = m.group("repo")
    tag = m.group("tag") or ""
    head = repo.split("/")[0]
    # registry.example.com/app 这类写法中，首段带点但被匹配进 repo，这里不常见，直接按 Docker Hub 仓库处理
    # 仅裸写 library/xxx 时提示；带镜像站前缀（如 docker.1ms.run/library/nginx:1.27）是合法的拉取写法
    if head in ("library",) and not registry:
        raise DeployError("镜像名请不要以 library/ 开头，直接写官方镜像名即可，例如 nginx:latest")
    full_repo = repo if "/" in repo else "library/" + repo
    canonical = (f"{registry}/" if registry and registry not in DOCKER_REGISTRIES else "") + repo
    if tag:
        canonical += f":{tag}"
    return {
        "registry": registry,
        "repo": repo,
        "tag": tag,
        "full_repo": full_repo,
        "canonical": canonical,
    }


_AUTH_PARAM_RE = re.compile(r'([A-Za-z][A-Za-z0-9_-]*)="([^"]*)"')
_TOKEN_CACHE: dict[str, tuple[float, str]] = {}
_TOKEN_TTL = 120.0


def _bearer_token(challenge: str, timeout: float) -> str:
    """按 Registry v2 的 WWW-Authenticate: Bearer realm=... 获取拉取令牌。

    已登录仓库账号（dockerhub_auth）时，向对应仓库的认证服务附带 Basic 凭据，
    换取登录用户的仓库 Token（更高配额 / 镜像站登录通道）；凭据只发给匹配的 realm。
    """
    if not challenge or not challenge.lower().startswith("bearer "):
        return ""
    params = dict(_AUTH_PARAM_RE.findall(challenge[7:]))
    realm = params.get("realm") or ""
    if not realm.startswith("https://"):
        return ""
    query = {k: params[k] for k in ("service", "scope") if params.get(k)}
    url = realm + ("?" + urllib.parse.urlencode(query) if query else "")
    auth_header = dockerhub_auth.basic_auth_for_realm(realm)
    cache_key = url + ("|" + str(len(auth_header)) + ":" + auth_header[-6:] if auth_header else "")
    hit = _TOKEN_CACHE.get(cache_key)
    if hit and time.time() - hit[0] < _TOKEN_TTL:
        return hit[1]
    headers = {"User-Agent": "nas-deploy-assistant", "Accept": "application/json"}
    if auth_header:
        headers["Authorization"] = auth_header
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(512 * 1024))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return ""
    token = str((data or {}).get("token") or (data or {}).get("access_token") or "")
    if token:
        _TOKEN_CACHE[cache_key] = (time.time(), token)
        try:
            if auth_header:
                dockerhub_auth._record_token(  # noqa: SLF001 - 记录最近一次仓库 Token 状态供界面展示
                    token, int((data or {}).get("expires_in") or 300),
                    str(params.get("scope") or ""), urllib.parse.urlsplit(realm).hostname or "", "registry")
        except Exception:  # noqa: BLE001 - 状态记录失败不影响拉取
            pass
    return token


def _http_get(url: str, accept: str | None = None, timeout: float = 12.0, auth: bool = True) -> bytes:
    """GET 资源；遇到 Registry v2 的 401 Bearer 挑战时自动取令牌并重试一次（如 DaoCloud 镜像站）。"""
    headers = {"User-Agent": "nas-deploy-assistant", "Accept": accept or "*/*"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(2 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        challenge = (exc.headers.get("WWW-Authenticate") or "") if exc.headers else ""
        if not auth or exc.code != 401 or not challenge.lower().startswith("bearer"):
            raise
        token = _bearer_token(challenge, timeout)
        if not token:
            raise
        req2 = urllib.request.Request(url, headers={**headers, "Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req2, timeout=timeout) as resp:
            return resp.read(2 * 1024 * 1024)


# 运行期失败过的镜像站（10 分钟内排到候选末尾，避免每次请求都先撞上不可用线路）
# 标签接口与清单接口分开记录：如 DaoCloud 禁用了 tags/list，但拉取清单/镜像仍可用
_BAD_MIRRORS: dict[str, float] = {}
_BAD_TAG_MIRRORS: dict[str, float] = {}
_BAD_TTL = 600.0


def _mark_mirror(base: str, ok: bool, tags_only: bool = False) -> None:
    table = _BAD_TAG_MIRRORS if tags_only else _BAD_MIRRORS
    if ok:
        table.pop(base, None)
    else:
        table[base] = time.time()


_ENABLED_MIRRORS_KEY = "hub:enabled_mirrors:v1"


def mirror_host(base: str) -> str:
    return re.sub(r"^https?://", "", str(base or "").strip().lower()).rstrip("/")


def enabled_mirrors() -> list[str] | None:
    """用户在界面上勾选启用的镜像仓库主机名；从未设置时返回 None（表示默认启用全部可用仓库）。"""
    data = net_accel.cache_get(_ENABLED_MIRRORS_KEY, ttl=365 * 24 * 3600)
    if isinstance(data, dict) and isinstance(data.get("hosts"), list):
        valid = {mirror_host(site["base"]) for site in MIRROR_SITES}
        return [h for h in (str(x).strip().lower() for x in data["hosts"]) if h in valid]
    return None


def set_enabled_mirrors(hosts) -> dict:
    """保存勾选启用的镜像仓库（可多选）；之后标签/清单读取与在线搜索都只使用勾选的仓库。"""
    valid = [mirror_host(site["base"]) for site in MIRROR_SITES]
    clean: list[str] = []
    for host in hosts or []:
        h = mirror_host(host)
        if h in valid and h not in clean:
            clean.append(h)
    net_accel.cache_set(_ENABLED_MIRRORS_KEY, {"hosts": clean, "updated": int(time.time())})
    return {"ok": True, "enabled_hosts": clean, "enabled_set": True}


def effective_enabled_hosts(data: dict | None = None) -> list[str]:
    """当前生效的已勾选镜像仓库：显式勾选优先；未设置时默认全部可用仓库。"""
    enabled = enabled_mirrors()
    if enabled is not None:
        return enabled
    if data is not None:
        return [mirror_host(b) for b in (data.get("usable") or [])]
    cached = net_accel.cache_get("hub:mirrors:v1", ttl=MIRROR_STATUS_TTL)
    if isinstance(cached, dict) and cached.get("usable"):
        return [mirror_host(b) for b in cached["usable"]]
    return [mirror_host(site["base"]) for site in MIRROR_SITES if site.get("public", True)]


def _candidate_bases() -> tuple[str, ...]:
    """请求候选：最近实测可拉取的镜像站中，只保留用户勾选启用的那些。"""
    cached = net_accel.cache_get("hub:mirrors:v1", ttl=600.0)
    bases = list(cached["usable"]) if isinstance(cached, dict) and cached.get("usable") else list(dict.fromkeys(TAG_MIRRORS + BLOB_MIRRORS))
    enabled = enabled_mirrors()
    if enabled is not None:
        bases = [b for b in bases if mirror_host(b) in enabled]
    return tuple(bases)


def _ordered_mirrors(force: bool = False, tags: bool = False) -> list[str]:
    """按实时测速排序镜像加速站（标签与清单共用一次测速结果，最快线路优先）。"""
    ordered = net_accel.ordered_bases(
        "docker_registry", _candidate_bases(),
        probe_path="/v2/", timeout=1.8, force=force,
    )
    table = _BAD_TAG_MIRRORS if tags else _BAD_MIRRORS
    now = time.time()
    good = [b for b in ordered if not (now - table.get(b, 0.0) < _BAD_TTL)]
    bad = [b for b in ordered if b not in good]
    return good + bad


def _is_mirror_registry(registry: str) -> bool:
    """判断 registry 主机名是否属于内置的国内镜像仓库（用于识别带前缀的镜像引用）。"""
    host = (registry or "").strip().lower()
    return any(host == re.sub(r"^https?://", "", b) for b in MIRROR_BASES)


# --------------------------------------------------------------------------- #
# 国内镜像仓库状态探测（供 Docker Hub 商店展示 / 复制 / 选用）
# --------------------------------------------------------------------------- #

_MIRROR_STATUS: dict = {"at": 0.0, "data": None}
_MIRROR_LOCK = threading.RLock()
MIRROR_STATUS_TTL = 600.0
_MIRROR_CACHE_KEY = "hub:mirrors:v1"


def _probe_mirror(site: dict, timeout: float = 4.0) -> dict:
    """实测一个镜像仓库：/v2/ 是否响应 + 能否真实读取 library/alpine 的标签列表。"""
    base = str(site.get("base") or "").rstrip("/")
    host = re.sub(r"^https?://", "", base)
    out: dict = {
        "base": base, "host": host,
        "name": site.get("name") or host, "note": site.get("note") or "",
        "ms": None, "reachable": False, "pullable": False, "detail": "", "tags": 0,
    }
    started = time.perf_counter()
    status = 0
    challenge = ""
    try:
        req = urllib.request.Request(base + "/v2/", headers={"User-Agent": "nas-deploy-assistant"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200) or 200
        out["reachable"] = True
    except urllib.error.HTTPError as exc:
        # 401/403/429 等说明服务器可达，只是访问受限
        status = exc.code
        challenge = (exc.headers.get("WWW-Authenticate") or "") if exc.headers else ""
        out["reachable"] = True
        out["detail"] = f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        out["detail"] = f"{type(exc).__name__}: {exc}"[:120]
    if out["reachable"]:
        out["ms"] = round((time.perf_counter() - started) * 1000, 1)
    else:
        out["detail"] = (out["detail"] + "（连接失败，跳过镜像清单检查）")[:160]
        return out
    # 需要登录（401/403 且不是 Bearer 认证）或被限流（429）的站点不可能是公开镜像仓库，直接判定不可用
    if status == 429:
        out["detail"] = (out["detail"] + "（触发限流，暂不可用）")[:160]
        return out
    if status in (401, 403) and not challenge.lower().startswith("bearer"):
        out["detail"] = (out["detail"] + "（需要登录或限制访问）")[:160]
        return out
    try:
        # 以拉取镜像真正需要的 manifests 接口判断是否可用（部分镜像站禁用 tags/list 但仍可拉取）
        raw = _http_get(
            base + "/v2/library/alpine/manifests/latest", accept=MANIFEST_ACCEPT, timeout=timeout + 1.2,
        )
        doc = json.loads(raw)
        if isinstance(doc, dict) and (doc.get("config") or doc.get("manifests")):
            out["pullable"] = True
            out["detail"] = ""
        else:
            out["detail"] = out["detail"] or "镜像清单为空"
    except Exception as exc:  # noqa: BLE001 - 逐站收集失败原因
        msg = f"读取镜像清单失败：{exc}" if str(exc) else f"读取镜像清单失败：{type(exc).__name__}"
        out["detail"] = (out["detail"] + "；" + msg) if out["detail"] else msg
    out["detail"] = out["detail"][:160]
    return out


def mirror_status(force: bool = False, timeout: float = 2.2) -> dict:
    """探测所有国内镜像仓库地址，返回可用/不可用状态、最快线路与建议的 daemon.json。"""
    now = time.time()

    def read_cache():
        mem = _MIRROR_STATUS.get("data")
        if mem and now - float(_MIRROR_STATUS.get("at") or 0.0) < MIRROR_STATUS_TTL:
            return mem
        disk = net_accel.cache_get(_MIRROR_CACHE_KEY, ttl=MIRROR_STATUS_TTL)
        if isinstance(disk, dict) and disk.get("items"):
            return disk
        return None

    def as_result(data: dict, cached: bool = True) -> dict:
        result = dict(data)
        result["cached"] = cached
        enabled = enabled_mirrors()
        usable_hosts = [mirror_host(b) for b in (data.get("usable") or [])]
        if enabled is None:
            result["enabled_set"] = False
            result["enabled_hosts"] = usable_hosts
        else:
            result["enabled_set"] = True
            result["enabled_hosts"] = [h for h in enabled if h in usable_hosts]
        result["search_hosts"] = [h for h in SEARCH_MIRROR_HOSTS if not enabled or h in enabled]
        return result

    if not force:
        cached = read_cache()
        if cached is not None:
            return as_result(cached)

    with _MIRROR_LOCK:
        # 并发到达（商店面板 + 自动加速）时只跑一次真实探测，其余复用刚写入的结果
        if not force:
            cached = read_cache()
            if cached is not None:
                return as_result(cached)
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(len(MIRROR_SITES) or 1, 16)) as pool:
            items = list(pool.map(lambda s: _probe_mirror(s, timeout), MIRROR_SITES))
        # 可用在前（按延迟升序）→ 可达但不可读 → 不可达
        items.sort(key=lambda x: (0 if x["pullable"] else 1 if x["reachable"] else 2,
                                  x["ms"] if x["ms"] is not None else 1e9))
        usable = [x for x in items if x["pullable"]]
        data = {
            "ok": True,
            "checked_at": int(time.time()),
            "cached": False,
            "items": items,
            "usable": [x["base"] for x in usable],
            "addresses": [x["base"] for x in usable],
            "fastest": usable[0]["base"] if usable else "",
            "fastest_ms": usable[0]["ms"] if usable else None,
            "fastest_name": usable[0]["name"] if usable else "",
            "registry_mirrors": [x["base"] for x in usable],
            "daemon_json": json.dumps({"registry-mirrors": [x["base"] for x in usable]}, ensure_ascii=False, indent=2),
        }
        _MIRROR_STATUS["at"] = time.time()
        _MIRROR_STATUS["data"] = data
        net_accel.cache_set(_MIRROR_CACHE_KEY, data)
        return as_result(data, cached=False)


def _ordered_tag_mirrors(force: bool = False) -> list[str]:
    return _ordered_mirrors(force, tags=True)


def _ordered_blob_mirrors(force: bool = False) -> list[str]:
    return _ordered_mirrors(force)


def remote_tags(full_repo: str, timeout: float = 10.0) -> list[str]:
    """通过镜像加速站读取镜像的全部标签（Registry v2 tags/list），自动优先最快线路。"""
    cache_key = f"hub:tags:{full_repo}"
    cached = net_accel.cache_get(cache_key, ttl=CACHE_TTL)
    if isinstance(cached, list) and cached:
        return [str(t) for t in cached]
    errors: list[str] = []
    ordered = _ordered_tag_mirrors()
    if not ordered:
        raise DeployError("未勾选任何可用的国内镜像仓库，请在 Docker Hub 商店的镜像仓库面板勾选至少一个可用仓库")
    for base in ordered:
        try:
            raw = _http_get(f"{base}/v2/{full_repo}/tags/list", timeout=timeout)
            data = json.loads(raw)
            tags = data.get("tags") or []
            if tags:
                result = [str(t) for t in tags]
                net_accel.cache_set(cache_key, result)
                _mark_mirror(base, True, tags_only=True)
                return result
            _mark_mirror(base, False, tags_only=True)
            errors.append(f"{base}: 返回空标签")
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            _mark_mirror(base, False, tags_only=True)
            errors.append(f"{base}: {exc}")
    raise DeployError("读取镜像标签失败：" + "；".join(errors)[:260])


def _semver_parts(tag: str) -> tuple[list[int], str] | None:
    m = re.fullmatch(r"v?(\d+(?:\.\d+){0,3})(?:-([a-z][a-z0-9.\-]*))?", tag)
    if not m:
        return None
    return [int(x) for x in m.group(1).split(".")], m.group(2) or ""


def rank_tags(tags: list[str], limit: int = 36) -> list[str]:
    """把镜像标签整理为「常用标签在前 + 最新版本降序」的稳定顺序。"""
    seen: set[str] = set()
    uniq: list[str] = []
    for t in tags:
        if t and t not in seen:
            seen.add(t)
            uniq.append(t)

    head_order = (
        "latest", "stable", "stable-alpine", "lts", "lts-jdk21", "lts-alpine",
        "alpine", "slim", "management", "mainline",
    )
    head = [t for t in head_order if t in seen]
    # 形如 4-management 的管理版标签
    head += sorted(t for t in uniq if t.endswith("-management") and t not in head)[:2]

    numeric: list[tuple[list[int], str]] = []
    variants: dict[str, list[str]] = {}
    for t in uniq:
        parts = _semver_parts(t)
        if not parts:
            continue
        nums, suffix = parts
        if len(nums) >= 2 and not suffix:
            numeric.append((nums, t))
        elif suffix:
            variants.setdefault(suffix, []).append(t)
    numeric.sort(key=lambda item: (item[0], len(item[0]) > 2), reverse=True)

    out: list[str] = list(head)
    added: set[str] = set(out)
    for nums, t in numeric[:12]:
        for cand in (t, f"{t}-alpine", f"{t}-slim"):
            if cand in seen and cand not in added:
                out.append(cand)
                added.add(cand)
    for t in uniq:
        if len(out) >= limit:
            break
        if t not in added:
            out.append(t)
            added.add(t)
    return out[:limit]


_META_CACHE: dict[str, tuple[float, dict]] = {}
_TAGS_CACHE: dict[str, tuple[float, list[str]]] = {}
CACHE_TTL = 600.0


def _cached_tags(full_repo: str, timeout: float = 10.0) -> list[str]:
    hit = _TAGS_CACHE.get(full_repo)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    tags = remote_tags(full_repo, timeout=timeout)
    _TAGS_CACHE[full_repo] = (time.time(), tags)
    return tags


def image_metadata(image: str, timeout: float = 15.0) -> dict:
    """读取镜像清单的 config blob，获取真实暴露端口、数据卷、标签描述与创建时间。"""
    parsed = parse_image_ref(image)
    if parsed["registry"] not in DOCKER_REGISTRIES:
        raise DeployError("仅支持解析 Docker Hub 上的镜像元数据")
    repo = parsed["full_repo"]
    tag = parsed["tag"] or "latest"
    key = f"{repo}:{tag}"
    hit = _META_CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    disk = net_accel.cache_get(f"hub:meta:{key}", ttl=CACHE_TTL)
    if isinstance(disk, dict) and disk:
        _META_CACHE[key] = (time.time(), disk)
        return disk

    errors: list[str] = []
    ordered = _ordered_blob_mirrors()
    if not ordered:
        raise DeployError("未勾选任何可用的国内镜像仓库，请在 Docker Hub 商店的镜像仓库面板勾选至少一个可用仓库")
    for base in ordered:
        try:
            manifest = json.loads(_http_get(
                f"{base}/v2/{repo}/manifests/{tag}", accept=MANIFEST_ACCEPT, timeout=timeout,
            ))
            if isinstance(manifest, dict) and "manifests" in manifest:
                chosen = None
                for item in manifest["manifests"]:
                    plat = item.get("platform") or {}
                    if plat.get("architecture") == "amd64" and plat.get("os") == "linux":
                        chosen = item
                        break
                chosen = chosen or manifest["manifests"][0]
                manifest = json.loads(_http_get(
                    f"{base}/v2/{repo}/manifests/{chosen['digest']}",
                    accept=MANIFEST_ACCEPT, timeout=timeout,
                ))
            digest = ((manifest.get("config") or {}).get("digest")) or ""
            if not digest:
                raise ValueError("清单缺少 config digest")
            blob = json.loads(_http_get(f"{base}/v2/{repo}/blobs/{digest}", timeout=timeout))
            inner = blob.get("config") or {}
            labels = {k: v for k, v in (inner.get("Labels") or {}).items() if isinstance(v, str)}
            ports: list[int] = []
            for key_name in (inner.get("ExposedPorts") or {}):
                num = str(key_name).split("/")[0]
                if num.isdigit() and 1 <= int(num) <= 65535:
                    ports.append(int(num))
            meta = {
                "ports": sorted(set(ports)),
                "volumes": sorted((inner.get("Volumes") or {}).keys()),
                "labels": labels,
                "description": labels.get("org.opencontainers.image.description") or "",
                "title": labels.get("org.opencontainers.image.title") or "",
                "source": labels.get("org.opencontainers.image.source") or labels.get("org.opencontainers.image.url") or "",
                "created": (blob.get("created") or "")[:10],
            }
            _META_CACHE[key] = (time.time(), meta)
            net_accel.cache_set(f"hub:meta:{key}", meta)
            _mark_mirror(base, True)
            return meta
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError) as exc:
            _mark_mirror(base, False)
            errors.append(f"{base}: {exc}")
    raise DeployError(f"读取镜像元数据失败（{key}）：" + "；".join(errors)[:220])


def image_platforms(image: str, timeout: float = 12.0) -> list[str]:
    """读取镜像清单支持的平台列表，如 ['linux/amd64', 'linux/arm64']；单架构镜像也返回其一。"""
    parsed = parse_image_ref(image)
    if parsed["registry"] not in DOCKER_REGISTRIES:
        return []
    repo = parsed["full_repo"]
    tag = parsed["tag"] or "latest"
    key = f"hub:platforms:{repo}:{tag}"
    cached = net_accel.cache_get(key, ttl=24 * 3600)
    if isinstance(cached, list) and cached:
        return [str(p) for p in cached]
    errors: list[str] = []
    ordered = _ordered_blob_mirrors()
    if not ordered:
        raise DeployError("未勾选任何可用的国内镜像仓库，请在 Docker Hub 商店的镜像仓库面板勾选至少一个可用仓库")
    for base in ordered:
        try:
            manifest = json.loads(_http_get(
                f"{base}/v2/{repo}/manifests/{tag}", accept=MANIFEST_ACCEPT, timeout=timeout,
            ))
            platforms: list[str] = []
            if isinstance(manifest, dict) and "manifests" in manifest:
                for item in manifest["manifests"]:
                    plat = item.get("platform") or {}
                    os_name, arch = plat.get("os"), plat.get("architecture")
                    if os_name and arch and arch != "unknown":
                        variant = plat.get("variant")
                        platforms.append(f"{os_name}/{arch}" + (f"/{variant}" if variant else ""))
            else:
                cfg = _http_get(f"{base}/v2/{repo}/blobs/{manifest['config']['digest']}", timeout=timeout)
                inner = (json.loads(cfg).get("config") or {})
                # 单架构清单：由 config blob 的架构字段还原
                blob_arch = json.loads(cfg).get("architecture") or inner.get("architecture") or ""
                if blob_arch:
                    platforms.append(f"linux/{blob_arch}")
            platforms = sorted(set(platforms))
            if platforms:
                net_accel.cache_set(key, platforms)
                _mark_mirror(base, True)
                return platforms
            _mark_mirror(base, False)
            errors.append(f"{base}: 清单未声明平台")
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError) as exc:
            _mark_mirror(base, False)
            errors.append(f"{base}: {exc}")
    raise DeployError(f"读取镜像支持平台失败（{repo}:{tag}）：" + "；".join(errors)[:200])


def resolve_image(ref: str, timeout: float = 10.0) -> dict:
    """按镜像名解析真实标签列表与镜像元数据；标签与元数据均失败时抛错。"""
    parsed = parse_image_ref(ref)
    repo = parsed["repo"]
    tag = parsed["tag"] or "latest"
    is_mirror_prefix = parsed["registry"] not in DOCKER_REGISTRIES and _is_mirror_registry(parsed["registry"])
    if parsed["registry"] and parsed["registry"] not in DOCKER_REGISTRIES:
        # 带镜像站前缀的写法（docker.1ms.run/library/nginx:1.27）保留前缀，可直接用于 Compose
        image = f"{parsed['registry']}/{parsed['full_repo'] if is_mirror_prefix else repo}:{tag}"
    else:
        image = f"{repo}:{tag}"
    is_hub = parsed["registry"] in DOCKER_REGISTRIES or is_mirror_prefix
    item = _find_catalog(parsed["full_repo"] if is_mirror_prefix else repo) if is_hub else None
    # 元数据接口只接受 Docker Hub 原始镜像名：把镜像站前缀与 library/ 命名空间还原掉
    meta_repo = parsed["full_repo"] if is_mirror_prefix else repo
    if meta_repo.startswith("library/"):
        meta_repo = meta_repo.split("/", 1)[1]
    meta_ref = f"{meta_repo}:{tag}" if is_hub else image

    tags: list[str] = []
    tag_error = ""
    meta: dict = {"ports": [], "volumes": [], "labels": {}, "description": "", "title": "", "source": "", "created": ""}
    meta_error = ""
    if is_hub:
        # 标签列表与镜像元数据并行读取，冷启动耗时减半
        from concurrent.futures import ThreadPoolExecutor

        def _load_tags():
            try:
                return rank_tags(_cached_tags(parsed["full_repo"], timeout=timeout), limit=40), ""
            except DeployError as exc:
                return [], str(exc)

        def _load_meta():
            try:
                return image_metadata(meta_ref, timeout=timeout + 5), ""
            except DeployError as exc:
                return None, str(exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_tags = pool.submit(_load_tags)
            f_meta = pool.submit(_load_meta)
            tags, tag_error = f_tags.result()
            loaded_meta, meta_error = f_meta.result()
        if loaded_meta is not None:
            meta = loaded_meta
    if tag and tag not in tags:
        tags = [tag] + tags
    if not tags and not meta.get("ports") and not meta.get("description"):
        raise DeployError(f"无法读取镜像 {image}：{tag_error or meta_error or '镜像不存在或镜像加速站不可用'}")

    return {
        "image": image,
        "repo": f"{parsed['registry']}/{repo}" if parsed["registry"] and parsed["registry"] not in DOCKER_REGISTRIES else repo,
        "tag": tag,
        "official": is_hub and "/" not in repo,
        "catalog_id": item.id if item else "",
        "name": item.name if item else (meta.get("title") or repo.split("/")[-1]),
        "tags": tags[:40],
        "meta": meta,
        "warnings": [w for w in (tag_error, meta_error) if w],
        "accel": net_accel.last_rank("docker_registry"),
    }


def _mirror_search_item(query: str, timeout: float = 12.0) -> dict | None:
    """hub.docker.com 搜索接口不可达时，把输入当作镜像引用，经镜像加速站直读标签与元数据。"""
    ref = (query or "").strip()
    if not ref or any(ch.isspace() for ch in ref):
        return None
    try:
        info = resolve_image(ref, timeout=timeout)
    except Exception:  # noqa: BLE001 - 解析失败说明不是可读镜像，交给上层返回离线提示
        return None
    meta = info.get("meta") or {}
    ports = [int(p) for p in (meta.get("ports") or []) if str(p).isdigit()]
    desc = meta.get("description") or ""
    repo = info.get("repo") or ref
    tag = info.get("tag") or "latest"
    return {
        "id": "hubs-" + re.sub(r"[^a-z0-9]+", "-", f"{repo}-{tag}".lower()),
        "name": repo,
        "repo": repo,
        "image": info.get("image") or ref,
        "tag": tag,
        "category": "Docker Hub 搜索",
        "port": ports[0] if ports else 0,
        "ports": ports,
        "volumes": [str(v) for v in (meta.get("volumes") or [])],
        "env": {"TZ": "Asia/Shanghai"},
        "tagline": desc or "通过镜像加速站直读的镜像",
        "intro": desc or f"（镜像未提供简介）来源：https://hub.docker.com/r/{repo}",
        "highlights": [],
        "official": bool(info.get("official")),
        "pulls": 0,
        "stars": 0,
        "updated": str(meta.get("created") or ""),
        "readiness": "tcp",
        "builtin": False,
        "source": "mirror",
    }


def _map_search_row(row: dict, source: str) -> dict | None:
    """把 Docker Hub 官方搜索行或 1ms 镜像搜索行统一成商店条目。"""
    if not isinstance(row, dict):
        return None
    raw_name = str(row.get("repo_name") or row.get("repository_name") or "").strip()
    if not raw_name:
        return None
    display = raw_name[len("library/"):] if raw_name.startswith("library/") else raw_name
    try:
        parse_image_ref(display)
    except DeployError:
        return None
    desc = str(row.get("short_description") or row.get("description") or "").strip()
    updated_raw = str(row.get("last_updated") or row.get("last_modified") or "")
    pulls_raw = row.get("pull_count")
    stars_raw = row.get("star_count")
    return {
        "id": "hubs-" + re.sub(r"[^a-z0-9]+", "-", display.lower()),
        "name": display,
        "repo": display,
        "image": display,
        "tag": "latest",
        "category": "Docker Hub 搜索",
        "port": 0,
        "ports": [],
        "volumes": [],
        "env": {"TZ": "Asia/Shanghai"},
        "tagline": desc or "Docker Hub 镜像",
        "intro": desc or "（Docker Hub 未提供简介）",
        "highlights": [],
        "official": bool(row.get("is_official")),
        "pulls": int(pulls_raw) if str(pulls_raw or "").isdigit() else 0,
        "stars": int(stars_raw) if str(stars_raw or "").isdigit() else 0,
        "updated": updated_raw[:10],
        "readiness": "tcp",
        "builtin": False,
        "source": source,
    }


def _plain_get_json(url: str, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "nas-deploy-assistant", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(4 * 1024 * 1024)
    data = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(data, dict):
        raise ValueError("响应不是 JSON 对象")
    return data


def mirror_search(query: str, page: int = 1, page_size: int = 25, timeout: float = 8.0,
                  force: bool = False) -> dict:
    """1ms.run 镜像搜索服务：国内直连，检索 Docker Hub 全量镜像（支持翻页），返回统一商店条目。"""
    q = (query or "").strip()
    page = max(1, int(page or 1))
    page_size = max(1, min(50, int(page_size or 25)))
    key = f"hub:msearch:{q.lower()}:{page}:{page_size}"
    if not force:
        cached = net_accel.cache_get(key, ttl=600.0)
        if isinstance(cached, dict) and "items" in cached:
            return cached
    url = MIRROR_SEARCH_URL + "?" + urllib.parse.urlencode({"query": q, "page": page, "page_size": page_size})
    data = _plain_get_json(url, timeout=timeout)
    if int(data.get("code") or 0) != 0:
        raise ValueError(str(data.get("message") or data.get("msg") or "镜像搜索服务返回错误"))
    payload = data.get("data") or {}
    items = [it for it in (_map_search_row(r, "mirror_search") for r in (payload.get("list") or [])) if it]
    result = {
        "items": items,
        "total": int(payload.get("total") or 0),
        "page": int(payload.get("page") or page),
        "page_size": int(payload.get("page_size") or page_size),
        "source": "1ms",
    }
    net_accel.cache_set(key, result)
    return result


def _map_catalog_name(raw_name: str, host: str = "") -> dict | None:
    """把 Registry v2 `_catalog` 返回的仓库名映射成商店条目（无简介/拉取数，仅目录项）。"""
    name = str(raw_name or "").strip()
    if not name:
        return None
    display = name[len("library/"):] if name.startswith("library/") else name
    try:
        parse_image_ref(display)
    except DeployError:
        return None
    official = "/" not in display
    from_host = f"来自 {host} 镜像目录" if host else "来自镜像仓库目录"
    return {
        "id": "hubs-" + re.sub(r"[^a-z0-9]+", "-", display.lower()),
        "name": display,
        "repo": display,
        "image": display,
        "tag": "latest",
        "category": "镜像目录",
        "port": 0,
        "ports": [],
        "volumes": [],
        "env": {"TZ": "Asia/Shanghai"},
        "tagline": f"Docker Hub 官方镜像（{from_host}）" if official else f"Docker Hub 镜像（{from_host}）",
        "intro": f"{'Docker Hub 官方镜像' if official else 'Docker Hub 镜像'}，{from_host}；点击后自动读取实时标签、端口与数据卷。",
        "highlights": [],
        "official": official,
        "pulls": 0,
        "stars": 0,
        "updated": "",
        "readiness": "tcp",
        "builtin": False,
        "source": "mirror_catalog",
    }


def _registry_catalog_page(host: str, page: int = 1, page_size: int = 24, timeout: float = 8.0,
                          force: bool = False) -> dict:
    """读取单个镜像仓库的 Registry v2 `/v2/_catalog` 仓库清单（游标翻页，按页缓存 10 分钟）。

    返回 {"items": [...], "has_more": bool, "next_cursor": str}；仓库不支持或未授权时抛 DeployError。
    """
    host = mirror_host(host)
    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or 24)))
    key = f"hub:rcatalog:{host}:{page}:{page_size}"
    if not force:
        cached = net_accel.cache_get(key, ttl=600.0)
        if isinstance(cached, dict) and "items" in cached:
            return cached
    cursor = ""
    if page > 1:
        prev = _registry_catalog_page(host, page - 1, page_size, timeout=timeout, force=force)
        cursor = prev.get("next_cursor") or ""
        if not cursor:
            empty = {"items": [], "has_more": False, "next_cursor": ""}
            net_accel.cache_set(key, empty)
            return empty
    params = {"n": page_size}
    if cursor:
        params["last"] = cursor
    url = f"https://{host}/v2/_catalog?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": "nas-deploy-assistant", "Accept": "application/json"}
    try:
        try:
            resp = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout)
        except urllib.error.HTTPError as exc:
            challenge = (exc.headers.get("WWW-Authenticate") or "") if exc.headers else ""
            if exc.code != 401 or not challenge.lower().startswith("bearer"):
                raise DeployError(f"{host} 不支持列出镜像目录（HTTP {exc.code}）") from exc
            token = _bearer_token(challenge, timeout)
            if not token:
                raise DeployError(f"{host} 列出镜像目录需要令牌，获取失败（HTTP 401）") from exc
            resp = urllib.request.urlopen(
                urllib.request.Request(url, headers={**headers, "Authorization": f"Bearer {token}"}), timeout=timeout)
        with resp:
            raw = resp.read(4 * 1024 * 1024)
            link = resp.headers.get("Link") or resp.headers.get("link") or ""
    except DeployError:
        raise
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise DeployError(f"无法连接 {host} 读取镜像目录：{exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError as exc:
        raise DeployError(f"{host} 镜像目录响应不是合法 JSON") from exc
    names = data.get("repositories") if isinstance(data, dict) else None
    items = [it for it in (_map_catalog_name(n, host) for n in (names or [])) if it]
    next_cursor = ""
    m = re.search(r'<([^>]+)>\s*;\s*rel="?next"?', link or "")
    if m:
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(m.group(1)).query)
        next_cursor = (qs.get("last") or [""])[0]
    result = {"items": items, "has_more": bool(next_cursor), "next_cursor": next_cursor}
    net_accel.cache_set(key, result)
    return result


def _catalog_candidate_hosts() -> list[str]:
    """镜像目录的候选镜像仓库（主机名）：勾选的优先，其次实测可用的，最后全部公开仓库。

    浏览镜像目录不需要登录，也不要求先勾选某个仓库；勾选只决定优先尝试顺序。
    """
    ordered: list[str] = []

    def add(host: str) -> None:
        h = mirror_host(host)
        if h and h not in ordered:
            ordered.append(h)

    for h in (enabled_mirrors() or []):
        add(h)
    cached = net_accel.cache_get(_MIRROR_CACHE_KEY, ttl=MIRROR_STATUS_TTL)
    if isinstance(cached, dict):
        for base in (cached.get("usable") or []):
            add(base)
    for site in MIRROR_SITES:
        if site.get("public", True):
            add(site["base"])
    return ordered


def mirror_catalog(page: int = 1, page_size: int = 24, timeout: float = 8.0, force: bool = False) -> dict:
    """列出 Docker Hub 全部镜像目录（按页返回，无需登录任何第三方镜像仓库）。

    数据来源（按顺序尝试，全部公开、免登录）：
    1. 1ms.run 公开全量镜像目录（国内直连，含简介、拉取数、Star，可翻页到底）；
    2. 1ms.run 失败时，并发读取候选镜像仓库的 Registry v2 `/v2/_catalog` 仓库清单，取优先级最高且成功的一个；
    3. 都失败时返回 online=False 与原因，界面保留内置精选目录不受影响。
    """
    page = max(1, int(page or 1))
    page_size = max(1, min(50, int(page_size or 24)))
    hosts = _catalog_candidate_hosts()
    skipped: list[str] = []
    errors: list[str] = []

    # 1) 1ms.run 公开全量目录：只是公开索引，与登录、镜像勾选无关
    try:
        res = mirror_search("", page, page_size, timeout=max(5.0, min(8.0, float(timeout))), force=force)
        items = []
        for it in res.get("items") or []:
            row = dict(it)
            row["source"] = "mirror_catalog"
            row["category"] = "镜像目录"
            items.append(row)
        total = int(res.get("total") or 0)
        has_more = bool(items) and (page * page_size < total if total else True)
        return {
            "online": True, "items": items, "total": total,
            "page": int(res.get("page") or page), "page_size": int(res.get("page_size") or page_size),
            "source": "1ms", "hosts": ["1ms.run"], "mirror_hosts": hosts,
            "skipped": [], "has_more": has_more, "error": "",
            "hint": f"镜像目录来自公开全量索引 1ms.run（无需登录）：共 {total} 个镜像，当前第 {page} 页",
        }
    except Exception as exc:  # noqa: BLE001 - 1ms 失败时继续尝试 _catalog
        errors.append(f"1ms.run 全量镜像目录：{exc}")

    # 2) Registry v2 _catalog 回退：并发探测前几个候选仓库，按候选顺序取第一个成功的
    candidates = hosts[:CATALOG_MIRROR_MAX]
    if candidates:
        from concurrent.futures import ThreadPoolExecutor

        def probe(host: str):
            try:
                return host, _registry_catalog_page(
                    host, page, page_size,
                    timeout=min(5.0, max(2.5, float(timeout) - 2.0)), force=force,
                ), ""
            except Exception as exc:  # noqa: BLE001 - 逐站收集失败原因
                return host, None, str(exc)

        with ThreadPoolExecutor(max_workers=len(candidates)) as pool:
            probed = {host: (res, err) for host, res, err in pool.map(probe, candidates)}
        for host in hosts:
            if host not in probed:
                continue
            res, err = probed[host]
            if res is not None:
                return {
                    "online": True, "items": res["items"], "total": 0, "page": page, "page_size": page_size,
                    "source": "catalog", "hosts": [host], "mirror_hosts": hosts,
                    "skipped": [h for h in hosts if h != host],
                    "has_more": bool(res.get("has_more")), "error": "",
                    "hint": f"镜像目录来自镜像仓库 {host} 的公开仓库清单（Registry v2 _catalog）",
                }
            skipped.append(host)
            errors.append(err)

    return {"online": False, "items": [], "total": 0, "page": page, "page_size": page_size,
            "source": "", "hosts": [], "mirror_hosts": hosts, "skipped": skipped, "has_more": False,
            "error": "；".join(dict.fromkeys(errors))[:320] or "镜像目录服务暂时不可用，请稍后重试"}


# ---- 全量镜像索引：打开 Docker Hub 商店后，后台自动读取第三方镜像仓库（1ms.run，覆盖 Docker Hub 全量镜像）
# 的镜像列表到本机索引，界面无需逐个点「加载下一页」即可直接浏览、筛选；索引 24 小时内不重复同步 ----
#
# 数据来源与上限（均为实测）：
# 1. 1ms.run 公开镜像搜索接口按拉取数排序返回全部镜像（含简介、拉取数、Star、更新时间）；
#    单次查询最多返回前 10000 条（page * page_size 超过 10000 时接口返回「搜索最多支持前 10000 条结果」），
#    因此索引按 100 页 × 每页 100 条并发读取，取前 10000 个热门镜像；
# 2. 镜像仓库 `/v2/_catalog` 游标清单受每 IP 每小时 1000 次请求的限流（Ratelimit-Limit: 1000;w=3600，
#    超限返回 429 + Retry-After: 3600），无法在打开界面时稳定取全，因此不作为默认索引来源；
# 3. 超出前 10000 条的长尾镜像由搜索框 /「搜索全部镜像」按关键词检索覆盖。

CATALOG_INDEX_FILE = "catalog_index.json.gz"
CATALOG_INDEX_META_FILE = "catalog_index_meta.json"
CATALOG_INDEX_TTL = 24 * 3600.0          # 24 小时内不重复同步；过期后先用旧索引并后台刷新
CATALOG_MAX_RESULTS = 10000              # 1ms.run 镜像搜索接口单次查询上限
CATALOG_PAGE_SIZE = 100
CATALOG_SYNC_PAGES = CATALOG_MAX_RESULTS // CATALOG_PAGE_SIZE   # 100 页
CATALOG_SYNC_WORKERS = 6
CATALOG_QUERY_PAGE_SIZE = 60

_CATALOG_LOCK = threading.RLock()
_CATALOG_STATE: dict = {
    "running": False, "phase": "idle", "loaded": 0, "total": 0, "pages_done": 0,
    "error": "", "started_at": 0.0, "finished_at": 0.0,
}
_CATALOG_INDEX_MEM: dict = {"key": None, "rows": None, "hay": None}


def catalog_index_path():
    return net_accel.cache_dir() / CATALOG_INDEX_FILE


def catalog_index_meta_path():
    return net_accel.cache_dir() / CATALOG_INDEX_META_FILE


def _catalog_update(**kw) -> None:
    with _CATALOG_LOCK:
        _CATALOG_STATE.update(kw)


def _catalog_meta_read() -> dict:
    try:
        data = json.loads(catalog_index_meta_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _catalog_read_index():
    """读取本机全量镜像索引，返回 (rows, hay)。rows 每行为 [名称, 简介, 拉取数, Star, 是否官方, 更新时间]，
    hay 为对应的小写检索串（名称 + 简介）；没有索引或文件损坏时返回 (None, None)。
    """
    path = catalog_index_path()
    try:
        st = path.stat()
    except OSError:
        return None, None
    key = (str(path), st.st_mtime, st.st_size)
    with _CATALOG_LOCK:
        if _CATALOG_INDEX_MEM.get("key") == key and _CATALOG_INDEX_MEM.get("rows") is not None:
            return _CATALOG_INDEX_MEM["rows"], _CATALOG_INDEX_MEM.get("hay") or []
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            rows = json.load(fh)
    except (OSError, ValueError):
        return None, None
    if not isinstance(rows, list) or not rows:
        return None, None
    hay = [(str(r[0]) + "\x00" + str(r[1])).lower() for r in rows]
    with _CATALOG_LOCK:
        _CATALOG_INDEX_MEM.update({"key": key, "rows": rows, "hay": hay})
    return rows, hay


def catalog_sync_state() -> dict:
    """全量镜像索引状态（界面轮询用）：是否就绪、是否在后台同步、进度、更新时间与来源。"""
    with _CATALOG_LOCK:
        live = dict(_CATALOG_STATE)
    meta = _catalog_meta_read()
    count = int(meta.get("count") or 0)
    ready = count > 0 and catalog_index_path().exists()
    running = bool(live.get("running"))
    updated = float(meta.get("updated_at") or 0.0)
    total = int(live.get("total") or 0) if running else count
    loaded = int(live.get("loaded") or 0) if running else count
    if running:
        percent = min(99, int(loaded * 100 / total)) if total else 0
    else:
        percent = 100 if ready else 0
    phase = str(live.get("phase") or "idle")
    if not running and phase == "idle":
        phase = "done" if ready else "idle"
    return {
        "ok": True,
        "ready": bool(ready),
        "syncing": running,
        "phase": phase,
        "loaded": loaded,
        "total": total,
        "pages_done": int(live.get("pages_done") or 0),
        "pages_total": int(meta.get("pages_total") or 0),
        "percent": percent,
        "error": str(live.get("error") or ""),
        "updated_at": str(meta.get("updated_at_text") or ""),
        "updated_ts": updated,
        "stale": bool(ready and (time.time() - updated > CATALOG_INDEX_TTL)),
        "count": count,
        "available_total": int(meta.get("available_total") or 0),
        "missing_pages": int(meta.get("missing_pages") or 0),
        "hosts": list(meta.get("hosts") or []),
        "source": "1ms_search_index",
    }


def catalog_sync_start(force: bool = False) -> dict:
    """开始后台同步全部镜像索引（幂等）。索引 24 小时内已同步且未 force 时立即返回当前状态。"""
    with _CATALOG_LOCK:
        if _CATALOG_STATE.get("running"):
            started = False
        else:
            meta = _catalog_meta_read()
            fresh = (catalog_index_path().exists() and int(meta.get("count") or 0) > 0
                     and time.time() - float(meta.get("updated_at") or 0.0) <= CATALOG_INDEX_TTL)
            if fresh and not force:
                return catalog_sync_state()
            _CATALOG_STATE.update({"running": True, "phase": "enum", "loaded": 0, "total": 0,
                                   "pages_done": 0, "error": "", "started_at": time.time(),
                                   "finished_at": 0.0})
            started = True
    if started:
        threading.Thread(target=_catalog_sync_worker, name="hub-catalog-sync", daemon=True).start()
    return catalog_sync_state()


def _mirror_search_page(page: int = 1, page_size: int = CATALOG_PAGE_SIZE,
                        timeout: float = 8.0) -> tuple[list[dict], int]:
    """1ms.run 镜像搜索服务单页（空关键词 = 按拉取数排序的镜像目录），返回 (列表, 总数)。"""
    url = MIRROR_SEARCH_URL + "?" + urllib.parse.urlencode(
        {"query": "", "page": int(page), "page_size": int(page_size)})
    data = _plain_get_json(url, timeout=timeout)
    if int(data.get("code") or 0) != 0:
        raise ValueError(str(data.get("message") or data.get("msg") or "镜像搜索服务返回错误"))
    payload = data.get("data") or {}
    return payload.get("list") or [], int(payload.get("total") or 0)


def _catalog_row_from_search(row: dict) -> list | None:
    """把 1ms.run 搜索行转成紧凑索引行 [名称, 简介, 拉取数, Star, 是否官方, 更新时间]。"""
    if not isinstance(row, dict):
        return None
    raw_name = str(row.get("repository_name") or row.get("repo_name") or "").strip()
    if not raw_name:
        return None
    display = raw_name[len("library/"):] if raw_name.startswith("library/") else raw_name
    try:
        parse_image_ref(display)
    except DeployError:
        return None
    desc = str(row.get("description") or row.get("short_description") or "").strip()
    pulls_raw = row.get("pull_count")
    stars_raw = row.get("star_count")
    updated = str(row.get("last_modified") or row.get("last_updated") or "")[:10]
    return [
        display, desc,
        int(pulls_raw) if str(pulls_raw or "").isdigit() else 0,
        int(stars_raw) if str(stars_raw or "").isdigit() else 0,
        1 if row.get("is_official") else 0,
        updated,
    ]


def _catalog_row_item(row: list) -> dict:
    """把一行索引记录转成商店条目。"""
    name = str(row[0] or "")
    desc = str(row[1] or "")
    official = bool(row[4])
    return {
        "id": "hubs-" + re.sub(r"[^a-z0-9]+", "-", name.lower()),
        "name": name, "repo": name, "image": name, "tag": "latest",
        "category": "镜像目录", "port": 0, "ports": [], "volumes": [],
        "env": {"TZ": "Asia/Shanghai"},
        "tagline": desc or ("Docker Hub 官方镜像" if official else "Docker Hub 镜像"),
        "intro": desc or (
            f"{'Docker Hub 官方镜像' if official else 'Docker Hub 镜像'}，来自第三方镜像仓库全量镜像目录；"
            "点击后自动读取实时标签、端口与数据卷。"),
        "highlights": [], "official": official,
        "pulls": int(row[2] or 0), "stars": int(row[3] or 0), "updated": str(row[5] or ""),
        "readiness": "tcp", "builtin": False, "source": "mirror_catalog",
    }


def catalog_query(query: str = "", page: int = 1, page_size: int = CATALOG_QUERY_PAGE_SIZE) -> dict:
    """在本机全量镜像索引里筛选并分页（毫秒级，无网络请求）。

    索引尚未生成时回退到 mirror_catalog 的在线分页目录（返回 index=False），界面照常可用。
    """
    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or CATALOG_QUERY_PAGE_SIZE)))
    rows, hay = _catalog_read_index()
    if not rows:
        res = mirror_catalog(page, min(50, page_size))
        res["index"] = False
        return res
    q = (query or "").strip()
    tokens = [t for t in q.lower().split() if t]
    start = (page - 1) * page_size
    if tokens:
        idxs = [i for i, h in enumerate(hay) if all(t in h for t in tokens)]
        total = len(idxs)
        chunk = [rows[i] for i in idxs[start:start + page_size]]
    else:
        total = len(rows)
        chunk = rows[start:start + page_size]
    meta = _catalog_meta_read()
    hosts = list(meta.get("hosts") or [])
    return {
        "online": True, "index": True, "items": [_catalog_row_item(r) for r in chunk],
        "total": total, "page": page, "page_size": page_size,
        "has_more": start + len(chunk) < total, "source": "1ms_index", "query": q,
        "hosts": hosts, "mirror_hosts": hosts, "skipped": [], "error": "",
        "available_total": int(meta.get("available_total") or 0),
        "hint": f"本机全量镜像索引：共 {int(meta.get('count') or total)} 个镜像，"
                f"来源 {('、'.join(hosts) or '1ms.run')}（免登录）",
    }


def _catalog_sync_worker() -> None:
    """后台自动读取第三方镜像仓库全部镜像列表（前 10000 个热门镜像）并写入本机索引。"""
    err = ""
    try:
        try:
            first_rows, total = _mirror_search_page(1, CATALOG_PAGE_SIZE, timeout=8.0)
        except Exception as exc:  # noqa: BLE001
            raise DeployError(f"无法连接镜像索引服务（1ms.run）：{exc}") from exc
        total = int(total or 0)
        pages_total = max(1, min(CATALOG_SYNC_PAGES, (total + CATALOG_PAGE_SIZE - 1) // CATALOG_PAGE_SIZE if total else 1))
        target = min(total, pages_total * CATALOG_PAGE_SIZE) if total else pages_total * CATALOG_PAGE_SIZE
        _catalog_update(phase="enum", total=target, loaded=0, pages_done=0)
        rows_map: dict[str, list] = {}
        lock = threading.Lock()
        counters = {"pages": 0, "missing": 0}

        def absorb(lst: list[dict]) -> None:
            for row in lst:
                rec = _catalog_row_from_search(row)
                if rec:
                    with lock:
                        rows_map[rec[0]] = rec

        absorb(first_rows)
        with lock:
            counters["pages"] = 1
        _catalog_update(loaded=len(rows_map), pages_done=1)

        if pages_total > 1:
            from concurrent.futures import ThreadPoolExecutor, as_completed

            def fetch(page: int):
                for _ in range(3):
                    try:
                        return _mirror_search_page(page, CATALOG_PAGE_SIZE, timeout=8.0)[0]
                    except Exception:  # noqa: BLE001 - 单页失败重试
                        time.sleep(0.4)
                return None

            with ThreadPoolExecutor(max_workers=CATALOG_SYNC_WORKERS) as pool:
                futures = {pool.submit(fetch, p): p for p in range(2, pages_total + 1)}
                for fut in as_completed(futures):
                    lst = fut.result()
                    absorb(lst or [])
                    with lock:
                        counters["pages"] += 1
                        if lst is None:
                            counters["missing"] += 1
                        loaded_now, pages_now = len(rows_map), counters["pages"]
                    _catalog_update(loaded=loaded_now, pages_done=pages_now)
        if not rows_map:
            raise DeployError("镜像索引服务没有返回任何镜像列表")
        rows = sorted(rows_map.values(), key=lambda r: (-r[2], r[0]))
        path = catalog_index_path()
        tmp = path.with_name(path.name + ".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
        now = time.time()
        meta = {
            "updated_at": now,
            "updated_at_text": time.strftime("%Y-%m-%d %H:%M", time.localtime(now)),
            "count": len(rows), "hosts": ["1ms.run"], "source": "1ms_search_index",
            "available_total": total, "pages_total": pages_total,
            "missing_pages": counters["missing"],
        }
        meta_path = catalog_index_meta_path()
        tmp_meta = meta_path.with_name(meta_path.name + ".tmp")
        tmp_meta.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_meta, meta_path)
        _catalog_update(total=len(rows), loaded=len(rows), error="")
    except Exception as exc:  # noqa: BLE001
        err = str(exc)
    finally:
        _catalog_update(running=False, error=err, finished_at=time.time(),
                        phase=("done" if not err else "error"))


def _official_search(query: str, page: int = 1, page_size: int = 25, timeout: float = 4.0) -> dict:
    url = f"{HUB_API}/search/repositories/?" + urllib.parse.urlencode(
        {"query": query, "page": page, "page_size": page_size})
    budget = min(3.0, max(1.5, float(timeout)))
    status, data, err = net_accel.pinned_json("GET", url, headers={"Accept": "application/json"}, timeout=budget)
    if status == 200 and isinstance(data, dict):
        return data
    raw = _http_get(url, timeout=budget)
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Docker Hub 搜索响应异常")
    return parsed


def search_hub(query: str, page: int = 1, page_size: int = 25, timeout: float = 4.0,
               force: bool = False) -> dict:
    """在线搜索 Docker Hub 全部镜像。

    线路：官方搜索 API（DoH 真实 IP 直连 / 系统代理）→ 1ms.run 国内镜像搜索服务（支持翻页，
    覆盖全量镜像）→ 输入像完整镜像名时经勾选的镜像仓库直接读取标签与元数据。
    """
    global _HUB_API_BAD_UNTIL
    q = (query or "").strip()
    page = max(1, int(page or 1))
    page_size = max(1, min(50, int(page_size or 25)))
    if not q:
        return {"online": True, "items": [], "error": "", "total": 0, "page": 1, "page_size": page_size, "source": ""}
    ref_like = ("/" in q or ":" in q) and not any(ch.isspace() for ch in q)

    if ref_like and page == 1:
        fallback_item = _mirror_search_item(q)
        if fallback_item:
            return {
                "online": True, "items": [fallback_item], "error": "", "total": 1, "page": 1,
                "page_size": page_size, "source": "mirror", "fallback": True,
                "hint": f"官方搜索接口 hub.docker.com 不可达，已通过镜像加速站直接读取 {fallback_item['repo']}:{fallback_item['tag']} 的实时标签与元数据",
            }

    official_err = ""
    if force or time.time() >= _HUB_API_BAD_UNTIL:
        try:
            data = _official_search(q, page, page_size, timeout=timeout)
            _HUB_API_BAD_UNTIL = 0.0
            items = [it for it in (_map_search_row(r, "search") for r in (data.get("results") or [])) if it]
            return {
                "online": True, "items": items, "error": "",
                "total": int(data.get("count") or len(items)),
                "page": page, "page_size": page_size, "source": "dockerhub",
            }
        except Exception as exc:  # noqa: BLE001 - 官方接口不可达时回退镜像搜索
            official_err = str(exc)
            _HUB_API_BAD_UNTIL = time.time() + HUB_API_FAIL_TTL

    # 1ms.run 公开镜像搜索服务：免登录、国内直连，不依赖镜像仓库勾选（勾选只影响拉取/标签/清单）
    mirror_err = ""
    try:
        res = mirror_search(q, page, page_size, timeout=max(6.0, float(timeout)), force=force)
        return {
            "online": True, **res, "error": "", "fallback": True, "official_error": official_err,
            "hint": f"已通过国内镜像搜索服务（1ms.run）检索 Docker Hub 全量镜像：共 {res['total']} 个结果，当前第 {res['page']} 页",
        }
    except Exception as exc:  # noqa: BLE001
        mirror_err = str(exc)

    if not ref_like:
        fallback_item = _mirror_search_item(q)
        if fallback_item:
            return {
                "online": True, "items": [fallback_item], "error": "", "total": 1, "page": 1,
                "page_size": page_size, "source": "mirror", "fallback": True,
                "hint": f"已通过镜像加速站直接读取 {fallback_item['repo']}:{fallback_item['tag']} 的实时标签与元数据",
            }
    parts = [p for p in (official_err, mirror_err) if p]
    host_hint = net_accel.hosts_block_hint("hub.docker.com")
    if host_hint:
        parts.append(host_hint)
    return {"online": False, "items": [], "error": "；".join(parts)[:320] or "镜像搜索不可用"}


# --------------------------------------------------------------------------- #
# 安装规格、Compose 生成与一键安装
# --------------------------------------------------------------------------- #

def parse_volume_lines(text: str) -> list[str]:
    """解析「主机路径:容器路径[:ro]」多行文本。"""
    out: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = VOLUME_RE.fullmatch(line)
        if not m or ".." in m.group("host").split("/"):
            raise DeployError(f"数据卷格式应为 主机路径:容器路径，例如 ./data:/data（错误行：{line}）")
        host = m.group("host").rstrip("/") or m.group("host")
        container = m.group("container").rstrip("/") or "/"
        mode = f":{m.group('mode')}" if m.group("mode") else ""
        out.append(f"{host}:{container}{mode}")
    return out


def parse_env_lines(text: str) -> dict[str, str]:
    """解析「KEY=VALUE」多行文本。"""
    out: dict[str, str] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise DeployError(f"环境变量格式应为 KEY=VALUE（错误行：{line}）")
        key, value = line.split("=", 1)
        key = key.strip()
        if not ENV_KEY_RE.fullmatch(key):
            raise DeployError(f"环境变量名不合法：{key}")
        out[key] = value.strip().strip('"')
    return out


def _check_free_text(value: str, label: str, limit: int = 2000) -> str:
    text = (value or "").strip()
    if len(text) > limit:
        raise DeployError(f"{label}过长（最多 {limit} 字符）")
    if any(c in text for c in "\r\n"):
        raise DeployError(f"{label}不能包含换行")
    return text


def _port_value(value, label: str) -> int:
    text = str(value or "").strip()
    if not text:
        return 0
    if not text.isdigit():
        raise DeployError(f"{label}必须是数字：{text}")
    num = int(text)
    if not (1 <= num <= 65535):
        raise DeployError(f"{label}超出范围（1-65535）：{num}")
    return num


def default_container_name(repo: str, registry: str = "") -> str:
    base = repo.split("/")[-1].lower()
    slug = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:40] or "image"
    if not slug[0].isalpha():
        slug = "img-" + slug
    return f"dh-{slug}"


def build_image_spec(
    image: str,
    *,
    host_port=None,
    container_port=None,
    volumes_text: str = "",
    env_text: str = "",
    command: str = "",
    container: str = "",
    user: str = "",
    readiness: str = "tcp",
    mirror: str = "",
) -> dict:
    """把界面输入整理成可校验的安装规格（纯函数，供预览、安装与单测共用）。

    mirror：可选镜像仓库前缀（如 docker.1ms.run）。填写后 compose 的 image 使用
    `<mirror>/<官方命名空间>/<镜像>:<标签>`，让 NAS 无需配置 registry-mirrors 也能从该仓库拉取。
    """
    parsed = parse_image_ref(image)
    canonical = parsed["canonical"]
    # canonical 不含 tag 时补上 latest 便于前端与日志展示
    if ":" not in canonical.split("/")[-1]:
        canonical += ":latest"
    repo = f"{parsed['registry']}/{parsed['repo']}" if parsed["registry"] and parsed["registry"] not in DOCKER_REGISTRIES else parsed["repo"]
    tag = parsed["tag"] or "latest"
    is_hub_image = parsed["registry"] in DOCKER_REGISTRIES
    mirror_host = normalize_mirror_host(mirror) if is_hub_image else ""
    pull_image = f"{mirror_host}/{parsed['full_repo']}:{tag}" if mirror_host else canonical

    name = (container or "").strip() or default_container_name(parsed["repo"], parsed["registry"])
    if not CONTAINER_RE.fullmatch(name):
        raise DeployError(f"容器名不合法：{name}（需以小写字母开头，仅含小写字母、数字、. _ -）")

    host_num = _port_value(host_port, "主机端口")
    cont_num = _port_value(container_port, "容器端口")
    if bool(host_num) != bool(cont_num):
        raise DeployError("主机端口与容器端口需要同时填写，或同时留空（不映射端口）")
    ports = [{"host": host_num, "container": cont_num}] if host_num and cont_num else []

    volumes = parse_volume_lines(volumes_text)
    env = parse_env_lines(env_text)
    env.setdefault("TZ", "Asia/Shanghai")
    cmd = _check_free_text(command, "启动命令", 500)
    user_text = _check_free_text(user, "运行用户", 64)
    if user_text and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:-]*", user_text):
        raise DeployError(f"运行用户不合法：{user_text}")
    mode = (readiness or "tcp").strip().lower()
    if mode not in ("http", "tcp", "none"):
        raise DeployError(f"就绪检查方式不合法：{readiness}")
    if not ports and mode != "none":
        mode = "none"

    return {
        "image": canonical,
        "repo": repo,
        "tag": tag,
        "mirror": mirror_host,
        "pull_image": pull_image,
        "container": name,
        "service": name,
        "port": host_num,
        "container_port": cont_num,
        "ports": ports,
        "volumes": volumes,
        "env": env,
        "command": cmd,
        "user": user_text,
        "readiness": mode,
    }


def _yaml_quote(value: str, label: str) -> str:
    text = str(value)
    if any(c in text for c in "\r\n"):
        raise DeployError(f"{label}不能包含换行：{text[:40]}")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_hub_compose(spec: dict) -> str:
    """根据安装规格生成 compose.yaml 文本。"""
    image = spec.get("pull_image") or spec.get("image", "")
    pull_parsed = parse_image_ref(image)
    base_parsed = parse_image_ref(spec.get("image", ""))
    if spec.get("pull_image") and (
        pull_parsed["full_repo"] != base_parsed["full_repo"] or pull_parsed["tag"] != base_parsed["tag"]
    ):
        raise DeployError("镜像仓库前缀与镜像名不一致，拒绝生成 Compose")
    name = spec.get("container", "")
    if not CONTAINER_RE.fullmatch(name):
        raise DeployError(f"容器名不合法：{name}")
    service = spec.get("service") or name
    if not CONTAINER_RE.fullmatch(service):
        raise DeployError(f"服务名不合法：{service}")

    lines = [
        "services:",
        f"  {service}:",
        f"    image: {image}",
        f"    container_name: {name}",
        "    restart: unless-stopped",
    ]
    ports = spec.get("ports") or []
    if ports:
        lines.append("    ports:")
        for item in ports:
            host = _port_value(item.get("host"), "主机端口")
            cont = _port_value(item.get("container"), "容器端口")
            if not host or not cont:
                raise DeployError("端口映射不完整")
            lines.append(f'      - "{host}:{cont}"')
    volumes = spec.get("volumes") or []
    if volumes:
        lines.append("    volumes:")
        for vol in volumes:
            lines.append(f"      - {_yaml_quote(vol, '数据卷')}")
    env = spec.get("env") or {}
    if env:
        lines.append("    environment:")
        for key, value in env.items():
            if not ENV_KEY_RE.fullmatch(str(key)):
                raise DeployError(f"环境变量名不合法：{key}")
            lines.append(f"      {key}: {_yaml_quote(value, '环境变量值')}")
    command = spec.get("command") or ""
    if command:
        lines.append(f"    command: {_yaml_quote(command, '启动命令')}")
    user = spec.get("user") or ""
    if user:
        lines.append(f"    user: {_yaml_quote(user, '运行用户')}")
    return "\n".join(lines) + "\n"


def _guess_source_repo(image: str) -> str:
    """从镜像元数据标签里找源码仓库（org.opencontainers.image.source）。"""
    try:
        meta = image_metadata(image, timeout=8.0)
        m = re.search(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", meta.get("source") or "")
        if m:
            return m.group(1).removesuffix(".git")
    except Exception:  # noqa: BLE001 - 元数据缺失不影响安装
        pass
    return ""


def install_hub_image(
    host: str,
    port: int,
    username: str,
    password: str,
    install_dir: str,
    spec: dict,
    log: LogFn | None = None,
) -> dict:
    """一键安装 Docker Hub 镜像：复用商店安装引擎（上传 Compose → 拉取镜像 → 就绪检查）。"""
    compose_text = render_hub_compose(spec)
    readiness = spec.get("readiness") or "tcp"
    source_repo = _guess_source_repo(spec.get("image", ""))
    result = install_app(
        host, int(port), username, password, install_dir,
        spec.get("container") or "dh-image",
        custom_compose=compose_text,
        compose_filename="compose.yaml",
        log=log,
        readiness=readiness,
        source_repo=source_repo,
        compose_source="dockerhub",
    )
    result["source"] = "dockerhub"
    result["image"] = spec.get("pull_image") or spec.get("image", "")
    result["mirror"] = spec.get("mirror", "")
    return result
