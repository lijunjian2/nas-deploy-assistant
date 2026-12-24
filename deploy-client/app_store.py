"""GitHub Docker 镜像商店：精选项目目录、GitHub 实时信息同步与通用一键安装引擎。

内置目录中的项目均来自真实 GitHub 开源仓库，并附带可直接运行的 Compose 模板；
客户端可调用 GitHub API 刷新 stars / 描述 / 许可证，也可按仓库地址导入 compose 项目。
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

import net_accel

from deploy_engine import (
    DeployError,
    LogFn,
    SSHClientWrapper,
    compose_command,
    norm_remote_path,
)

GITHUB_API = "https://api.github.com"
# 匿名 API 限额被用尽（403）或直连失败时，改走支持 api.github.com 透传的加速站；
# 注意：绝不把用户 Token 发送给第三方加速站。
GITHUB_API_BASES = ("https://api.github.com",)
GITHUB_API_PROXIES = ("https://gh-proxy.com/https://api.github.com",)
GITHUB_TOKEN_FILE = "github_token.txt"
GITHUB_TOKEN_META_FILE = "github_token_meta.json"
GH_API_TTL = 6 * 3600.0
GH_API_STALE_TTL = 7 * 24 * 3600.0
_GH_AUTH: dict = {"valid": None, "invalid_at": 0.0, "last": {}}
RAW_BASES = (
    "https://ghproxy.net/https://raw.githubusercontent.com",
    "https://raw.githubusercontent.com",
    "https://gh-proxy.com/https://raw.githubusercontent.com",
)
COMPOSE_NAMES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
CONTAINER_RE = re.compile(r"^[a-z][a-z0-9_.-]*$")
CATEGORIES = ("全部", "影音媒体", "下载同步", "效率文档", "系统运维", "网络安全", "开发存储")


@dataclass(frozen=True)
class StoreApp:
    id: str
    name: str
    category: str
    repo: str
    image: str
    port: int
    tagline: str
    intro: str
    highlights: tuple[str, ...]
    docs: str
    ports: tuple[int, ...] = ()
    volumes: tuple[str, ...] = ()
    environment: dict[str, str] = field(default_factory=dict)
    command: str = ""
    extra_services: str = ""
    docker_sock: bool = False
    health_path: str = "/"
    stars: int = 0
    license_name: str = ""
    language: str = ""
    pushed_at: str = ""
    upstream_desc: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "repo": self.repo,
            "image": self.image,
            "port": self.port,
            "ports": list(self.ports or (self.port,)),
            "volumes": list(self.volumes),
            "tagline": self.tagline,
            "intro": self.intro,
            "highlights": list(self.highlights),
            "docs": self.docs,
            "stars": self.stars,
            "license": self.license_name,
            "language": self.language,
            "pushed_at": self.pushed_at,
            "upstream_desc": self.upstream_desc,
            "builtin": True,
        }


def _app(
    id: str, name: str, category: str, repo: str, image: str, port: int,
    tagline: str, intro: str, highlights: tuple[str, ...], docs: str,
    *, ports: tuple[int, ...] = (), volumes: tuple[str, ...] = (),
    environment: dict[str, str] | None = None, command: str = "",
    extra_services: str = "", docker_sock: bool = False,
    health_path: str = "/", stars: int = 0, license_name: str = "",
    language: str = "",
) -> StoreApp:
    return StoreApp(
        id=id, name=name, category=category, repo=repo, image=image, port=port,
        tagline=tagline, intro=intro, highlights=highlights, docs=docs,
        ports=ports or (port,), volumes=volumes,
        environment=environment or {}, command=command,
        extra_services=extra_services, docker_sock=docker_sock,
        health_path=health_path, stars=stars, license_name=license_name,
        language=language,
    )


STORE_APPS: tuple[StoreApp, ...] = (
    _app(
        "jellyfin", "Jellyfin", "影音媒体", "jellyfin/jellyfin",
        "jellyfin/jellyfin:latest", 8096,
        "完全免费开源的私人媒体服务器",
        "Jellyfin 是 Emby 的开源分支，可把 NAS 上的电影、剧集、音乐和照片整理成带海报墙、字幕与转码能力的多端影音库，无任何付费订阅或功能限制。支持硬件加速转码与 DLNA 投屏。",
        ("无版权限制、完全免费", "支持 Intel/AMD/NVIDIA 硬件转码", "Web、手机、TV 客户端齐全", "可挂载 NAS 媒体目录只读浏览"),
        "https://jellyfin.org",
        volumes=("./data/config:/config", "./data/media:/media"),
        environment={"TZ": "Asia/Shanghai"},
        health_path="/health", stars=60869, license_name="GPL-2.0", language="C#",
    ),
    _app(
        "navidrome", "Navidrome", "影音媒体", "navidrome/navidrome",
        "deluan/navidrome:latest", 4533,
        "轻量、高性能的个人音乐流媒体服务",
        "Navidrome 用 Go 编写，直接索引 NAS 上的 mp3 / flac / dsf 等音乐文件，提供 Subsonic API 与现代化 Web 播放器，内存占用极低，非常适合配合已有的音乐库使用。",
        ("单文件部署、资源占用小", "兼容 Subsonic 客户端（Symfonium 等）", "自动读取 ID3 标签与封面", "支持多用户与播放列表"),
        "https://www.navidrome.org",
        volumes=("./data:/data",),
        environment={"ND_TZ": "Asia/Shanghai", "ND_ENABLETRANSCODINGCONFIG": "true"},
        stars=25530, license_name="GPL-3.0", language="Go",
    ),
    _app(
        "alist", "AList", "影音媒体", "AlistGo/alist",
        "xhofe/alist:latest", 5246,
        "把多种网盘与本地目录聚合为文件列表 / WebDAV",
        "AList 支持将阿里云盘、百度网盘、OneDrive、S3 以及本机目录统一挂载成一个可浏览的文件列表，并暴露标准 WebDAV 接口，便于在 NAS 与播放器之间打通存储。",
        ("支持 40+ 存储后端", "提供 WebDAV 与文件直链", "Web 界面在线预览与打包下载", "内置定时任务与缓存"),
        "https://alist.nn.ci",
        ports=(5246,), volumes=("./data:/opt/alist/data",),
        environment={"TZ": "Asia/Shanghai", "PUID": "0", "PGID": "0", "UMASK": "022"},
        stars=50571, license_name="AGPL-3.0", language="Go",
    ),
    _app(
        "qbittorrent", "qBittorrent", "下载同步", "qbittorrent/qBittorrent",
        "linuxserver/qbittorrent:latest", 8080,
        "无广告、功能完整的 BT 下载客户端",
        "基于 linuxserver 官方镜像的 qBittorrent WebUI 版，支持磁力链、种子、RSS 自动订阅与下载完成脚本，适合长期挂在 NAS 上做下载机。",
        ("界面清爽无广告", "支持 RSS 与自动分类", "内置搜索插件与限速策略", "WebUI 远程管理"),
        "https://www.qbittorrent.org",
        volumes=("./data/config:/config", "./data/downloads:/downloads"),
        environment={"PUID": "0", "PGID": "0", "UMASK": "022", "TZ": "Asia/Shanghai", "WEBUI_PORT": "8080"},
        stars=43014, license_name="GPL-2.0", language="C++",
    ),
    _app(
        "syncthing", "Syncthing", "下载同步", "syncthing/syncthing",
        "syncthing/syncthing:latest", 8384,
        "去中心化的点对点文件同步工具",
        "Syncthing 不依赖中心服务器，设备间通过加密直连同步文件，适合在 NAS 与电脑、手机之间做双向文件夹同步，所有数据留在自己的设备上。",
        ("端到端加密、P2P 直连", "支持版本控制与忽略规则", "局域网高速同步", "Web 管理界面直观"),
        "https://syncthing.net",
        volumes=("./data/config:/var/syncthing/config", "./data/sync:/var/syncthing"),
        environment={"PUID": "0", "PGID": "0", "TZ": "Asia/Shanghai"},
        stars=92084, license_name="MPL-2.0", language="Go",
    ),
    _app(
        "filebrowser", "File Browser", "下载同步", "filebrowser/filebrowser",
        "filebrowser/filebrowser:latest", 8082,
        "给 NAS 目录加一个网页文件管理器",
        "File Browser 在指定目录上提供上传、下载、在线预览、重命名、编辑与分享链接能力，可替代部分 FTP / WebDAV 场景，手机浏览器也能直接管理文件。",
        ("单容器零依赖", "在线编辑文本/代码", "支持用户权限与分享链接", "可指定根目录隔离访问范围"),
        "https://filebrowser.org",
        volumes=("./data/srv:/srv", "./data/config:/config", "./data/database:/database"),
        environment={"PUID": "0", "PGID": "0", "TZ": "Asia/Shanghai"},
        stars=35801, license_name="Apache-2.0", language="Go",
    ),
    _app(
        "paperless", "Paperless-ngx", "效率文档", "paperless-ngx/paperless-ngx",
        "ghcr.io/paperless-ngx/paperless-ngx:latest", 8000,
        "扫描、OCR 与归档纸质文档的知识库",
        "Paperless-ngx 可自动对扫描件/PDF 做 OCR 识别、提取日期与标签、生成全文索引，把发票、合同、说明书整理成可搜索的电子档案，内置 Redis 与 PostgreSQL 依赖。",
        ("全自动 OCR 与全文检索", "自动分类、标签与智能匹配", "内置邮件抓取与消费目录", "一键附带数据库与缓存容器"),
        "https://docs.paperless-ngx.com",
        volumes=(
            "./data/data:/usr/src/paperless/data",
            "./data/media:/usr/src/paperless/media",
            "./data/consume:/usr/src/paperless/consume",
            "./data/export:/usr/src/paperless/export",
        ),
        environment={
            "PAPERLESS_REDIS": "redis://redis:6379",
            "PAPERLESS_DBHOST": "db",
            "PAPERLESS_DBENGINE": "postgresql",
            "PAPERLESS_TIME_ZONE": "Asia/Shanghai",
            "PAPERLESS_OCR_LANGUAGES": "chi-sim+eng",
            "USERMAP_UID": "0", "USERMAP_GID": "0",
        },
        extra_services=(
            "  redis:\n"
            "    image: valkey/valkey:9-alpine\n"
            "    restart: unless-stopped\n"
            "    volumes:\n"
            "      - ./data/redis:/data\n"
            "  db:\n"
            "    image: postgres:18-alpine\n"
            "    restart: unless-stopped\n"
            "    environment:\n"
            "      POSTGRES_DB: paperless\n"
            "      POSTGRES_USER: paperless\n"
            "      POSTGRES_PASSWORD: paperless\n"
            "    volumes:\n"
            "      - ./data/pgdata:/var/lib/postgresql/data\n"
        ),
        stars=49633, license_name="GPL-3.0", language="Python",
    ),
    _app(
        "stirling-pdf", "Stirling-PDF", "效率文档", "Stirling-Tools/Stirling-PDF",
        "stirlingtools/stirling-pdf:latest", 8085,
        "本地部署的全功能 PDF 工具箱",
        "Stirling-PDF 提供 50+ 种 PDF 操作：合并、拆分、压缩、旋转、加水印、OCR、格式转换与签署，全部在 NAS 本地完成，敏感文件无需上传第三方网站。",
        ("50+ PDF 处理功能", "数据不出内网", "支持中文 OCR", "响应式 Web 界面"),
        "https://github.com/Stirling-Tools/Stirling-PDF",
        volumes=(
            "./data/configs:/configs",
            "./data/logs:/logs",
            "./data/tessdata:/usr/share/tessdata",
        ),
        environment={
            "SYSTEM_DEFAULTLOCALE": "zh-CN",
            "SYSTEM_MAXFILESIZE": "100",
            "SECURITY_ENABLELOGIN": "false",
            "TZ": "Asia/Shanghai",
        },
        stars=99701, license_name="Apache-2.0", language="TypeScript",
    ),
    _app(
        "it-tools", "IT-Tools", "效率文档", "corentinth/it-tools",
        "corentinth/it-tools:latest", 8086,
        "面向开发者的在线小工具合集",
        "IT-Tools 收录了编码转换、正则测试、JSON/YAML 格式化、时间戳、哈希计算、颜色与 UUID 生成等常用工具，界面简洁，适合内网常备。",
        ("60+ 实用开发工具", "纯前端离线可用", "无追踪、无登录", "深色模式与快捷键"),
        "https://it-tools.tech",
        stars=41574, license_name="GPL-3.0", language="Vue",
    ),
    _app(
        "calibre-web", "Calibre-Web", "效率文档", "linuxserver/docker-calibre-web",
        "linuxserver/calibre-web:latest", 8083,
        "把 Calibre 书库变成网页电子书服务器",
        "Calibre-Web 读取 Calibre 的 metadata.db，提供网页端的书架管理、在线阅读、电子书推送（Kindle）与用户权限，适合管理 NAS 上的 epub / pdf 藏书。",
        ("复用已有 Calibre 书库", "支持在线阅读与推送", "多用户与借阅权限", "内置 OPDS 供阅读器订阅"),
        "https://github.com/janisdd/calibreweb",
        volumes=("./data/config:/config", "./data/books:/books"),
        environment={"PUID": "0", "PGID": "0", "TZ": "Asia/Shanghai"},
        stars=1436, license_name="GPL-3.0", language="Python",
    ),
    _app(
        "portainer", "Portainer CE", "系统运维", "portainer/portainer",
        "portainer/portainer-ce:latest", 9000,
        "Docker 容器可视化管理面板",
        "Portainer Community Edition 通过 Web 界面管理 NAS 上的容器、镜像、网络与数据卷，支持一键启停、日志查看和 Compose 栈部署，是 NAS Docker 入门最常用的面板。",
        ("容器/镜像/卷可视化管理", "在线查看实时日志与终端", "支持 Compose Stack 部署", "中文本地化完善"),
        "https://www.portainer.io",
        volumes=("./data:/data",),
        docker_sock=True,
        stars=39066, license_name="Apache-2.0", language="TypeScript",
    ),
    _app(
        "uptime-kuma", "Uptime Kuma", "系统运维", "louislam/uptime-kuma",
        "louislam/uptime-kuma:1", 3001,
        "自建服务可用性监控与告警面板",
        "Uptime Kuma 可定时探测 HTTP / TCP / Ping / Docker 容器状态，记录响应时间并生成公开状态页，支持 Telegram、企业微信、邮件等多种告警通知。",
        ("支持 20+ 监控类型", "可生成公开状态页", "丰富告警渠道", "轻量单容器"),
        "https://github.com/louislam/uptime-kuma",
        volumes=("./data:/app/data",),
        stars=95887, license_name="MIT", language="JavaScript",
    ),
    _app(
        "homarr", "Homarr", "系统运维", "homarr-labs/homarr",
        "ghcr.io/homarr-labs/homarr:latest", 7575,
        "可拖拽的 NAS 服务导航仪表盘",
        "Homarr 把已部署的容器与服务集中到一个首页，支持 80+ 集成、小组件、图标库及拖拽布局，无需手写 YAML，适合做 NAS 的统一入口。",
        ("拖拽式自定义面板", "80+ 服务集成与状态组件", "内置认证与多用户", "无需写配置文件"),
        "https://homarr.dev",
        volumes=("./data:/app/data",),
        environment={"TZ": "Asia/Shanghai", "PUID": "0", "PGID": "0"},
        stars=5608, license_name="Apache-2.0", language="TypeScript",
    ),
    _app(
        "grafana", "Grafana", "系统运维", "grafana/grafana",
        "grafana/grafana:latest", 3000,
        "指标可视化与监控大屏",
        "Grafana 可对接 Prometheus、Node Exporter 等数据源，把 NAS 的 CPU、内存、磁盘与网络指标绘成实时图表，并设置阈值告警。",
        ("丰富的官方仪表盘模板", "支持多数据源与告警", "中文界面", "插件生态成熟"),
        "https://grafana.com",
        volumes=("./data:/var/lib/grafana",),
        environment={"GF_SECURITY_ADMIN_USER": "admin", "GF_SECURITY_ADMIN_PASSWORD": "admin", "TZ": "Asia/Shanghai"},
        stars=78557, license_name="AGPL-3.0", language="Go",
    ),
    _app(
        "nginx-proxy-manager", "Nginx Proxy Manager", "网络安全", "NginxProxyManager/nginx-proxy-manager",
        "jc21/nginx-proxy-manager:latest", 81,
        "图形化反向代理与自动 HTTPS 证书",
        "通过 Web 界面管理 Nginx 反代、子域名与 SSL 证书，内置 Let's Encrypt 自动申请与续期，免去手写 nginx.conf 的麻烦。",
        ("可视化配置反代与重定向", "自动申请/续期免费证书", "支持泛域名与访问控制", "适合内网服务统一入口"),
        "https://nginxproxymanager.com",
        ports=(81, 80, 443),
        volumes=("./data:/data", "./data/letsencrypt:/etc/letsencrypt"),
        stars=35100, license_name="MIT", language="JavaScript",
    ),
    _app(
        "adguard-home", "AdGuard Home", "网络安全", "AdguardTeam/AdGuardHome",
        "adguard/adguardhome:latest", 3000,
        "全网络去广告与防追踪 DNS 服务器",
        "AdGuard Home 部署在 NAS 上后，把路由器 DNS 指向它即可为全家设备拦截广告与跟踪域名，支持 DoH/DoT 加密查询、自定义规则与查询日志。",
        ("全屋设备生效，无需逐端安装", "支持 DoH / DoT / 加密上游", "可视化查询统计与过滤日志", "支持自定义黑名单与重写"),
        "https://adguard.com/en/adguard-home/overview.html",
        ports=(3000, 53),
        volumes=("./data/work:/opt/adguardhome/work", "./data/conf:/opt/adguardhome/conf"),
        stars=39527, license_name="GPL-3.0", language="TypeScript",
    ),
    _app(
        "vaultwarden", "Vaultwarden", "网络安全", "dani-garcia/vaultwarden",
        "vaultwarden/server:latest", 8087,
        "兼容 Bitwarden 的轻量密码保险库",
        "Vaultwarden（原 bitwarden_rs）用 Rust 实现 Bitwarden 服务端协议，资源占用极低，可用官方 Bitwarden 客户端连接自建密码库，支持共享组织与 TOTP。",
        ("兼容官方 Bitwarden 全平台客户端", "单容器、内存占用小", "支持组织共享与附件", "可关闭公开注册"),
        "https://github.com/dani-garcia/vaultwarden",
        volumes=("./data:/data",),
        environment={"TZ": "Asia/Shanghai", "SIGNUPS_ALLOWED": "true"},
        stars=73220, license_name="AGPL-3.0", language="Rust",
    ),
    _app(
        "gitea", "Gitea", "开发存储", "go-gitea/gitea",
        "gitea/gitea:latest", 3000,
        "轻量自建 Git 代码托管服务",
        "Gitea 是 Go 编写的自建 Git 服务，提供仓库管理、代码评审、Issue、Wiki、CI 与包注册，适合个人或小团队在 NAS 上托管私有代码。",
        ("安装简单、资源占用低", "内置 Wiki、Issue 与 PR", "支持 Actions 与包管理", "支持 LDAP/OAuth 登录"),
        "https://about.gitea.com",
        ports=(3000, 2222),
        volumes=("./data:/data",),
        environment={"USER_UID": "1000", "USER_GID": "1000", "TZ": "Asia/Shanghai", "GITEA__database__DB_TYPE": "sqlite3"},
        stars=59821, license_name="MIT", language="Go",
    ),
    _app(
        "minio", "MinIO", "开发存储", "minio/minio",
        "minio/minio:latest", 9000,
        "高性能 S3 兼容对象存储",
        "MinIO 提供与 Amazon S3 兼容的对象存储 API，可在 NAS 上自建私有云存储桶，配合备份工具、相册或应用做海量非结构化数据存储。",
        ("S3 API 完全兼容", "内置管理控制台", "支持纠删码与版本控制", "可对接 rclone / 备份软件"),
        "https://min.io",
        ports=(9000, 9001),
        volumes=("./data:/data",),
        environment={"MINIO_ROOT_USER": "minioadmin", "MINIO_ROOT_PASSWORD": "minioadmin"},
        command="server /data --console-address ':9001'",
        stars=61269, license_name="AGPL-3.0", language="Go",
    ),
    _app(
        "immich", "Immich", "影音媒体", "immich-app/immich",
        "ghcr.io/immich-app/immich-server:release", 2283,
        "高性能自托管照片与视频备份方案",
        "Immich 类似 Google Photos，支持手机 App 自动备份、人脸与地点聚类、地图视图、共享相册和机器学习智能检索，采用 PostgreSQL + Redis + ML 多容器架构。",
        ("手机端自动后台备份", "人脸识别、地图与智能搜索", "支持 RAW 与 HEIC", "一键附带 PostgreSQL / Redis / ML"),
        "https://immich.app",
        volumes=("./data/upload:/data", "./data/cache:/cache"),
        environment={
            "TZ": "Asia/Shanghai",
            "DB_HOSTNAME": "database", "DB_USERNAME": "postgres",
            "DB_PASSWORD": "postgres", "DB_DATABASE": "immich",
            "REDIS_HOSTNAME": "redis",
            "MACHINE_LEARNING_HOST": "immich-machine-learning",
        },
        extra_services=(
            "  redis:\n"
            "    image: valkey/valkey:9-alpine\n"
            "    restart: unless-stopped\n"
            "    volumes:\n"
            "      - ./data/redis:/data\n"
            "  database:\n"
            "    image: ghcr.io/immich-app/postgres:19-vectorchord1.5.0\n"
            "    restart: unless-stopped\n"
            "    environment:\n"
            "      POSTGRES_USER: postgres\n"
            "      POSTGRES_PASSWORD: postgres\n"
            "      POSTGRES_DB: immich\n"
            "    volumes:\n"
            "      - ./data/postgres:/var/lib/postgresql/data\n"
            "  immich-machine-learning:\n"
            "    image: ghcr.io/immich-app/immich-machine-learning:release\n"
            "    restart: unless-stopped\n"
            "    volumes:\n"
            "      - ./data/model-cache:/cache\n"
        ),
        stars=123801, license_name="AGPL-3.0", language="TypeScript",
    ),
    _app(
        "nextcloud", "Nextcloud", "效率文档", "nextcloud/server",
        "nextcloud:apache", 8088,
        "自建私有云盘、日历与协作平台",
        "Nextcloud 提供文件同步、在线文档、日历、联系人、相册与多人共享，可把 NAS 变成可随时远程访问的私有云，替代商业网盘。",
        ("WebDAV / 桌面与手机客户端同步", "在线协作文档与日历", "细粒度共享与权限控制", "插件生态丰富"),
        "https://nextcloud.com",
        volumes=("./data:/var/www/html",),
        environment={"TZ": "Asia/Shanghai"},
        stars=0, license_name="AGPL-3.0", language="PHP",
    ),
)


def catalog() -> list[dict]:
    """返回内置商店项目列表（可直接序列化给前端）。"""
    return [a.to_dict() for a in STORE_APPS]


def _mask_token(token: str) -> str:
    token = (token or "").strip()
    if not token:
        return ""
    if len(token) <= 12:
        return "已配置"
    return f"{token[:4]}…{token[-4:]}"


def github_token_path():
    return net_accel.cache_dir() / GITHUB_TOKEN_FILE


def github_token_meta_path():
    return net_accel.cache_dir() / GITHUB_TOKEN_META_FILE


def github_token() -> str:
    """读取 GitHub Token：优先环境变量 GITHUB_TOKEN/GH_TOKEN，其次本地配置文件。"""
    env = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if env:
        return env
    try:
        return github_token_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _saved_file_token() -> str:
    """只读取本机保存的 Token 文件（不含环境变量）。"""
    try:
        return github_token_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _candidate_tokens() -> list[tuple[str, str]]:
    """全部可用的已保存 Token：环境变量与本地文件（去重），供自动降级尝试。"""
    out: list[tuple[str, str]] = []
    env = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if env:
        out.append((env, "env"))
    file_tok = _saved_file_token()
    if file_tok and file_tok != env:
        out.append((file_tok, "file"))
    return out


def _write_token_file(token: str, source: str = "manual") -> None:
    """把访问令牌写入用户本机配置目录（仅当前用户可读）并记录来源。"""
    path = github_token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    try:
        github_token_meta_path().write_text(json.dumps({
            "source": source or "manual",
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "masked": _mask_token(token),
        }, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(github_token_meta_path(), 0o600)
        except OSError:
            pass
    except OSError:
        pass


def _read_token_meta() -> dict:
    try:
        data = json.loads(github_token_meta_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def mark_token_valid(message: str = "Token 有效") -> None:
    """由已成功的 Token 请求（如 OAuth 登录后的 /user）直接标记令牌有效。"""
    _GH_AUTH.update({"valid": True, "invalid_at": 0.0,
                     "last": {"route": "直连（Token）", "token": "ok", "message": message}})


def github_token_info() -> dict:
    env = bool((os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip())
    token = github_token()
    meta = _read_token_meta() if token else {}
    return {
        "ok": True,
        "configured": bool(token),
        "source": "env" if env else ("file" if token else ""),
        "masked": _mask_token(token),
        "valid": _GH_AUTH.get("valid"),
        "message": str((_GH_AUTH.get("last") or {}).get("message") or ""),
        "kind": str(meta.get("source") or ("manual" if token else "")),
        "saved_at": str(meta.get("saved_at") or ""),
        "hosts_hint": net_accel.hosts_block_hint("api.github.com"),
    }


def _github_request(url: str, token: str = "", timeout: float = 8.0) -> tuple[int, dict | None, str]:
    """单次 GitHub API 请求，返回 (状态码, JSON, 错误说明)；网络失败时状态码为 0。"""
    headers = {
        "User-Agent": "nas-deploy-assistant",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if url.startswith(GITHUB_API):
        # 线路 1：DoH 解析真实 IP 直连，绕过 hosts 把 api.github.com 指向 127.0.0.1 的屏蔽
        p_status, p_data, p_err = net_accel.pinned_json("GET", url, headers=headers, timeout=timeout)
        if p_status:
            return p_status, p_data, p_err
    # 线路 2：常规请求（系统 DNS / 系统代理）
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        return 200, data if isinstance(data, dict) else {}, ""
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            body = json.loads(exc.read().decode("utf-8", "replace"))
            detail = str(body.get("message") or "")
        except Exception:  # noqa: BLE001 - 错误体不一定是 JSON
            pass
        return exc.code, None, detail or f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return 0, None, str(exc)


def save_github_token(token: str, verify: bool = True, source: str = "manual") -> dict:
    """保存 GitHub Token 到用户本机（失败不覆盖旧值）。

    verify=False 用于「令牌已由 GitHub 授权服务器签发」的 OAuth 场景：先立即落盘，
    避免在线校验偶发超时把已签发的授权令牌误判为保存失败；配额校验随后自动进行。
    """
    token = (token or "").strip()
    path = github_token_path()
    if not token:
        try:
            path.unlink()
        except OSError:
            pass
        try:
            github_token_meta_path().unlink()
        except OSError:
            pass
        _GH_AUTH.update({"valid": None, "invalid_at": 0.0, "last": {}})
        return {"ok": True, "configured": False, "masked": "", "message": "已清除 GitHub Token（恢复匿名访问）"}
    if not re.fullmatch(r"[A-Za-z0-9_]{20,255}", token):
        return {"ok": False, "error": "Token 格式不正确：应为 ghp_ 或 github_pat_ 开头的一串字符，且不能包含空格"}
    if not verify:
        try:
            _write_token_file(token, source)
        except OSError as exc:
            return {"ok": False, "error": f"写入本地凭据失败：{exc}"}
        kind = "登录授权" if source == "oauth" else "访问"
        _GH_AUTH.update({"valid": None, "invalid_at": 0.0,
                         "last": {"route": "自动保存", "token": "ok",
                                  "message": f"GitHub {kind}令牌已自动保存到本机（{_mask_token(token)}）"}})
        return {"ok": True, "configured": True, "verified": False, "masked": _mask_token(token),
                "message": f"GitHub {kind}令牌已自动保存到本机"}
    status, data, err = _github_request(GITHUB_API + "/rate_limit", token=token, timeout=8.0)
    if status == 200 and isinstance(data, dict):
        try:
            _write_token_file(token, source)
        except OSError as exc:
            return {"ok": False, "error": f"Token 验证通过但写入本地配置失败：{exc}"}
        _GH_AUTH.update({"valid": True, "invalid_at": 0.0, "last": {"route": "直连（Token）", "token": "ok", "message": "Token 有效"}})
        return {"ok": True, "configured": True, "verified": True, "masked": _mask_token(token), "message": "Token 验证通过并已保存"}
    if status == 401:
        _GH_AUTH.update({"valid": False, "invalid_at": time.time(),
                         "last": {"route": "", "token": "invalid", "message": "GitHub Token 无效或已过期（401 Bad credentials）"}})
        return {
            "ok": False,
            "error": "GitHub Token 无效或已过期（401 Bad credentials）。请在 GitHub → Settings → Developer settings → "
                     "Personal access tokens 重新生成（Classic 勾选 public_repo 即可），确认完整复制后再保存。",
        }
    return {"ok": False, "error": f"验证 Token 失败：{err or ('HTTP ' + str(status))}"}


def verify_github_token(timeout: float = 8.0) -> dict:
    """校验本机已保存的访问令牌并刷新配额/有效期状态；网络失败不会把令牌判为失效。"""
    info = github_token_info()
    token = github_token()
    if not token:
        _GH_AUTH.update({"valid": None, "invalid_at": 0.0, "last": {}})
        return info
    status, data, err = _github_request(GITHUB_API + "/rate_limit", token=token, timeout=timeout)
    if status == 200 and isinstance(data, dict):
        rate = (data.get("resources") or {}).get("core") or data.get("rate") or {}
        remaining, limit = rate.get("remaining"), rate.get("limit")
        detail = f"访问令牌已通过 GitHub 验证（配额剩余 {remaining}/{limit} 次/小时）" if remaining is not None and limit else "访问令牌已通过 GitHub 验证"
        _GH_AUTH.update({"valid": True, "invalid_at": 0.0,
                         "last": {"route": "直连（Token）", "token": "ok", "message": detail}})
    elif status == 401:
        _GH_AUTH.update({"valid": False, "invalid_at": time.time(),
                         "last": {"route": "", "token": "invalid",
                                  "message": "GitHub 授权已失效（401），请重新点「GitHub 授权登录」"}})
    else:
        # 网络波动/加速线路不可用：保留已保存令牌，不标记失效
        _GH_AUTH["last"] = {"route": "", "token": "none",
                            "message": f"暂时无法验证访问令牌（{err or ('HTTP ' + str(status))}），商店请求仍会自动携带该令牌"}
    return github_token_info()


def _github_get(path: str, timeout: float = 8.0, force: bool = False) -> dict:
    """读取 GitHub API：已保存 Token（环境变量 / 登录授权）→ 直连匿名 → 加速站透传，逐级降级；
    结果缓存 6 小时，失败回退历史缓存。登录授权得到的 Token 会自动携带，无需手动填写。"""
    if not path.startswith("/"):
        path = "/" + path
    cache_key = f"gh:api:{path}"
    if not force:
        cached = net_accel.cache_get(cache_key, ttl=GH_API_TTL)
        if isinstance(cached, dict) and cached:
            return cached
    candidates = _candidate_tokens()
    if candidates and _GH_AUTH.get("invalid_at") and time.time() - float(_GH_AUTH["invalid_at"]) < 600:
        candidates = []  # 最近 10 分钟内已确认全部 Token 无效，避免每个仓库重复 401
    routes: list[tuple[str, str, str]] = []
    for tok, _kind in candidates:
        routes.append((GITHUB_API + path, tok, "直连（Token）"))
    routes.append((GITHUB_API + path, "", "直连（匿名）"))
    for base in GITHUB_API_PROXIES:
        routes.append((base + path, "", "加速站 " + base.split("/")[2]))

    errors: list[str] = []
    bad_tokens: set[str] = set()
    rate_limited = False
    for url, tok, label in routes:
        status, data, err = _github_request(url, token=tok, timeout=timeout)
        if status == 200 and isinstance(data, dict):
            net_accel.cache_set(cache_key, data)
            if tok:
                _GH_AUTH["valid"] = True
                _GH_AUTH["invalid_at"] = 0.0
            _GH_AUTH["last"] = {"route": label, "token": "ok" if tok else "none", "message": ""}
            return data
        if status == 401:
            if tok:
                bad_tokens.add(tok)
                _GH_AUTH["valid"] = False
                _GH_AUTH["invalid_at"] = time.time()
                errors.append(f"{label}：Token 无效或已过期（401 Bad credentials）")
            else:
                errors.append(f"{label}：401 未授权")
            continue
        if status in (403, 429):
            low = (err or "").lower()
            if status == 429 or "rate limit" in low or "abuse" in low or not low:
                rate_limited = True
                if tok:
                    errors.append(f"{label}：已登录 Token 请求被限流（{status} {err or 'rate limit'}）")
                else:
                    errors.append(f"{label}：API 限额已用完（{status} {err or 'rate limit'}）")
            else:
                errors.append(f"{label}：{status} {err}")
            continue
        errors.append(f"{label}：{err or ('HTTP ' + str(status))}")

    # 只有全部已保存 Token 都被 GitHub 401 拒绝时才判定令牌失效（单一 Token 失效自动尝试下一个）
    token_bad = bool(candidates) and len(bad_tokens) == len(candidates)
    if token_bad:
        _GH_AUTH["valid"] = False
        _GH_AUTH["invalid_at"] = time.time()

    stale = net_accel.cache_get(cache_key, ttl=GH_API_STALE_TTL)
    if isinstance(stale, dict) and stale:
        _GH_AUTH["last"] = {
            "route": "cache",
            "token": "invalid" if token_bad else ("rate_limited" if rate_limited else "none"),
            "message": "GitHub API 暂时不可用，已使用历史缓存数据",
        }
        return stale

    host_hint = net_accel.hosts_block_hint("api.github.com")
    if token_bad and rate_limited:
        msg = "GitHub 登录 Token 已无效（401），且匿名线路也被限流（403）；请重新点「GitHub 授权登录」"
    elif token_bad:
        msg = "GitHub Token 无效或已过期（401 Bad credentials）；请重新点「GitHub 授权登录」"
    elif rate_limited and candidates:
        msg = "GitHub 已限流（403/429）：当前自动使用已登录账号的 Token（5000 次/小时配额），请稍后重试；若持续失败可重新点「GitHub 授权登录」刷新令牌"
    elif rate_limited:
        msg = "GitHub 匿名 API 限额已用完（403，每 IP 每小时 60 次）；填入有效 GitHub Token 可提升到 5000 次/小时"
    else:
        msg = "GitHub API 全部线路不可用"
    detail = "；".join(dict.fromkeys(errors))[:260]
    _GH_AUTH["last"] = {
        "route": "",
        "token": "invalid" if token_bad else ("rate_limited" if rate_limited else "none"),
        "message": msg + ("（" + detail + "）" if detail else ""),
    }
    raise DeployError(f"{msg}{('；' + host_hint) if host_hint else ''}")


def sync_github_info(apps: list[dict] | None = None, timeout: float = 8.0,
                     force: bool = False) -> dict:
    """用 GitHub API 并发刷新目录的 stars / 描述 / 许可证 / 最近更新时间（带 10 分钟缓存）。"""
    from concurrent.futures import ThreadPoolExecutor

    started = time.perf_counter()
    items = apps if apps is not None else catalog()
    repos = [item.get("repo", "") for item in items]

    def fetch(repo: str):
        if not REPO_RE.fullmatch(repo):
            return None
        try:
            return _github_get("/repos/" + repo, timeout=timeout, force=force)
        except Exception:
            return False

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(fetch, repos))

    updated, failed, cached = 0, [], 0
    for item, info in zip(items, results):
        if info is None:
            continue
        if info is False:
            failed.append(item.get("repo", ""))
            continue
        item["stars"] = int(info.get("stargazers_count") or 0)
        item["upstream_desc"] = info.get("description") or ""
        item["language"] = info.get("language") or item.get("language", "")
        lic = info.get("license") or {}
        if lic.get("spdx_id") and lic.get("spdx_id") != "NOASSERTION":
            item["license"] = lic["spdx_id"]
        item["pushed_at"] = (info.get("pushed_at") or "")[:10]
        updated += 1
    return {
        "items": items,
        "updated": updated,
        "failed": failed,
        "elapsed_ms": round((time.perf_counter() - started) * 1000),
        "accel": net_accel.last_rank("github_raw"),
        "auth": {
            "configured": bool(github_token()),
            "masked": _mask_token(github_token()),
            "valid": _GH_AUTH.get("valid"),
            "last": dict(_GH_AUTH.get("last") or {}),
            "hosts_hint": net_accel.hosts_block_hint("api.github.com"),
        },
    }


def github_repo_info(repo: str, timeout: float = 8.0) -> dict:
    """按 owner/repo 查询 GitHub 仓库真实介绍，并探测根目录 compose 文件。"""
    repo = (repo or "").strip()
    if repo.startswith("https://github.com/"):
        repo = repo[len("https://github.com/"):].strip("/")
        if repo.endswith(".git"):
            repo = repo[:-4]
    if not REPO_RE.fullmatch(repo):
        raise DeployError("GitHub 仓库格式应为 owner/repo 或 https://github.com/owner/repo")

    info = _github_get("/repos/" + repo, timeout=timeout)
    branch = info.get("default_branch") or "main"
    compose_file, compose_text = "", ""
    # 并发探测 4 个候选文件名（缺失时加速站返回 404 较慢，串行最坏要 20 多秒）；命中后按优先级取名
    from concurrent.futures import ThreadPoolExecutor

    def _probe(name: str) -> tuple[str, str]:
        try:
            text = _fetch_raw(repo, branch, name, timeout=timeout)
            if text and "services:" in text:
                return name, text
        except Exception:
            pass
        return "", ""

    with ThreadPoolExecutor(max_workers=len(COMPOSE_NAMES)) as pool:
        found = list(pool.map(_probe, COMPOSE_NAMES))
    for name, text in found:
        if text:
            compose_file, compose_text = name, text
            break
    return {
        "repo": repo,
        "name": info.get("name") or repo.split("/")[-1],
        "description": info.get("description") or "（该仓库未填写简介）",
        "stars": int(info.get("stargazers_count") or 0),
        "language": info.get("language") or "",
        "license": (info.get("license") or {}).get("spdx_id") or "",
        "pushed_at": (info.get("pushed_at") or "")[:10],
        "homepage": info.get("homepage") or "",
        "html_url": info.get("html_url") or f"https://github.com/{repo}",
        "default_branch": branch,
        "compose_file": compose_file,
        "compose_text": compose_text,
        "topics": list(info.get("topics") or [])[:8],
    }


def search_github_repos(query: str, limit: int = 12, force: bool = False,
                        timeout: float = 10.0, page: int = 1) -> dict:
    """在线搜索 GitHub 公开仓库，用于发现内置精选目录之外的全部 Docker / 开源项目。

    未带 GitHub 限定符（如 topic:、stars:、language:）时，默认限定在名称/简介/README 中匹配；
    结果按 Star 排序，交给界面「读取项目」进一步探测 Compose 后一键安装；
    根目录没有 Compose 的仓库同样会被列出（由界面标注为暂不支持一键部署）。
    """
    q = (query or "").strip()
    if not q:
        raise DeployError("请输入要搜索的 GitHub 项目关键词")
    if ":" not in q:
        q = f"{q} in:name,description,readme"
    per_page = max(1, min(int(limit), 30))
    page_no = max(1, min(int(page), 50))
    path = ("/search/repositories?q=" + urllib.parse.quote(q)
            + f"&sort=stars&order=desc&per_page={per_page}&page={page_no}")
    data = _github_get(path, timeout=timeout, force=force)
    items: list[dict] = []
    for raw in data.get("items") or []:
        if not isinstance(raw, dict):
            continue
        full = (raw.get("full_name") or "").strip()
        if not REPO_RE.fullmatch(full):
            continue
        lic = (raw.get("license") or {}).get("spdx_id") or ""
        items.append({
            "repo": full,
            "name": raw.get("name") or full.split("/")[-1],
            "owner": (raw.get("owner") or {}).get("login") or full.split("/")[0],
            "description": raw.get("description") or "",
            "stars": int(raw.get("stargazers_count") or 0),
            "language": raw.get("language") or "",
            "license": "" if lic in ("", "NOASSERTION", "Other") else lic,
            "pushed_at": (raw.get("pushed_at") or "")[:10],
            "topics": list(raw.get("topics") or [])[:6],
            "archived": bool(raw.get("archived")),
            "html_url": raw.get("html_url") or f"https://github.com/{full}",
        })
    return {
        "items": items,
        "total": int(data.get("total_count") or len(items)),
        "query": q,
        "page": page_no,
        "per_page": per_page,
        "incomplete": bool(data.get("incomplete_results")),
        "auth": {
            "configured": bool(github_token()),
            "masked": _mask_token(github_token()),
            "valid": _GH_AUTH.get("valid"),
            "last": dict(_GH_AUTH.get("last") or {}),
        },
    }


def _fetch_raw(repo: str, branch: str, filename: str, timeout: float = 8.0) -> str:
    """读取仓库 raw 文件：并发请求多个加速线路取最快成功结果，并写入 10 分钟缓存。"""
    cache_key = f"gh:raw:{repo}:{branch}:{filename}"
    cached = net_accel.cache_get(cache_key, ttl=600.0)
    if isinstance(cached, str) and cached:
        return cached
    bases = net_accel.ordered_bases("github_raw", RAW_BASES, probe_path="/", timeout=2.5)
    urls = [f"{base}/{repo}/{branch}/{filename}" for base in bases]
    try:
        data, _ = net_accel.race_get(urls, timeout=timeout, max_bytes=512 * 1024)
        text = data.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 - 全部线路失败，尝试过期缓存
        stale = net_accel.cache_get(cache_key, ttl=24 * 3600)
        if isinstance(stale, str) and stale:
            return stale
        raise DeployError(f"无法读取 {filename}：{exc}") from exc
    if text:
        net_accel.cache_set(cache_key, text)
    return text


def render_compose(app: StoreApp, port_offset: int = 0, container_name: str = "") -> str:
    """生成可直接运行的 Compose 文本；port_offset 用于端口顺延避让。"""
    name = container_name or app.id
    if not CONTAINER_RE.fullmatch(name):
        raise DeployError(f"容器名不合法：{name}")
    ports = [p + port_offset for p in app.ports]
    lines = ["services:", f"  {app.id}:", f"    image: {app.image}",
             f"    container_name: {name}", "    restart: unless-stopped"]
    lines.append("    ports:")
    for i, host_port in enumerate(ports):
        target = app.ports[i]
        lines.append(f'      - "{host_port}:{target}"')
    if app.volumes:
        lines.append("    volumes:")
        for vol in app.volumes:
            lines.append(f'      - "{vol}"')
    if app.docker_sock:
        lines.append('      - "/var/run/docker.sock:/var/run/docker.sock:ro"')
    if app.environment:
        lines.append("    environment:")
        for k, v in app.environment.items():
            lines.append(f"      {k}: \"{v}\"")
    if app.command:
        lines.append(f'    command: "{app.command}"')
    if app.extra_services:
        deps = re.findall(r"^  ([a-z][a-z0-9_-]*):$", app.extra_services, flags=re.M)
        if deps:
            lines.append("    depends_on:")
            for dep in deps:
                lines.append(f"      - {dep}")
        lines.append(app.extra_services.rstrip())
    return "\n".join(lines) + "\n"


def parse_host_ports(compose_text: str) -> list[int]:
    """从 compose 文本中提取映射到主机的端口号（粗略解析，用于冲突提示）。

    按端口在模板中出现的顺序返回（第一个即主服务端口），不排序：
    例如 1Panel 模板把主访问端口写在第一个映射，其他端口为附带的调试/管理端口。
    """
    result: list[int] = []
    in_ports = False
    for raw in compose_text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if stripped == "ports:" or stripped.startswith("ports: "):
            in_ports = True
            if stripped.startswith("ports: ["):
                for m in re.findall(r'"(\d+):\d+"', stripped):
                    p = int(m.split(":")[0])
                    if p not in result:
                        result.append(p)
            continue
        if in_ports:
            if not line.startswith("      ") or (stripped and not stripped.startswith("-")):
                in_ports = False
                continue
            m = re.search(r'"?(\d{2,5}):(\d{2,5})(?:/(tcp|udp))?"?', stripped)
            if m:
                p = int(m.group(1))
                if p not in result:
                    result.append(p)
    return result


def _occupied_ports(ssh: SSHClientWrapper) -> set[int]:
    code, out, _ = ssh.run(
        "sudo docker ps --format '{{.Ports}}'", timeout=20, check=False, quiet=True
    )
    if code != 0:
        return set()
    ports: set[int] = set()
    for m in re.finditer(r"0\.0\.0\.0:(\d+)->", out):
        ports.add(int(m.group(1)))
    for m in re.finditer(r":::(\d+)->", out):
        ports.add(int(m.group(1)))
    return ports


def _container_exists(ssh: SSHClientWrapper, name: str) -> bool:
    code, _, _ = ssh.run(
        f"sudo docker inspect '{name}' >/dev/null 2>&1", timeout=15, check=False, quiet=True
    )
    return code == 0


def install_app(
    host: str,
    port: int,
    username: str,
    password: str,
    install_dir: str,
    app_id: str,
    *,
    custom_port: int | None = None,
    custom_compose: str = "",
    compose_filename: str = "compose.yaml",
    log: LogFn | None = None,
    readiness: str = "http",
    source_repo: str = "",
    compose_source: str = "",
    display_name: str = "",
    extra_files: dict[str, bytes] | None = None,
) -> dict:
    """一键安装商店项目：上传 Compose 到 NAS 安装目录并启动容器。

    readiness: http 等待 HTTP 响应；tcp 等待端口监听（数据库/缓存等）；none 仅检查容器运行。
    extra_files: 额外写入安装目录的文件（相对路径 -> 内容），用于同步 1Panel 应用默认配置。
    """
    emit = log or (lambda msg, level="info": None)
    base_dir = norm_remote_path(install_dir.strip())
    app = next((a for a in STORE_APPS if a.id == app_id), None)

    if custom_compose:
        compose_text = custom_compose
        if "services:" not in compose_text:
            raise DeployError("Compose 内容缺少 services: 段，无法安装")
        project_name = re.sub(r"[^a-z0-9_-]", "", (app_id or "github-app").lower())[:40] or "github-app"
        default_ports = parse_host_ports(compose_text)
        main_port = default_ports[0] if default_ports else 0
        display_name = display_name or app_id or "GitHub 项目"
    else:
        if app is None:
            raise DeployError(f"未找到商店项目：{app_id}")
        project_name = app.id
        default_ports = list(app.ports)
        main_port = custom_port or app.port
        display_name = app.name
        compose_text = render_compose(app)

    if custom_port is not None:
        if not (1 <= int(custom_port) <= 65535):
            raise DeployError(f"端口不合法：{custom_port}")
        if default_ports and app is not None:
            offset = int(custom_port) - app.port
            compose_text = render_compose(app, port_offset=offset)
        elif default_ports:
            compose_text = re.sub(
                r'"?(\d{2,5}):(\d{2,5})"?',
                lambda m: f'"{int(custom_port)}:{m.group(2)}"',
                compose_text, count=1,
            )
        main_port = int(custom_port)

    if not CONTAINER_RE.fullmatch(project_name):
        project_name = "gh-" + re.sub(r"[^a-z0-9_-]", "", project_name.lower())[:36]
    # 使用独立项目名，避免与 NAS 上已有的同名 Compose 项目互相覆盖
    compose_project = f"nasstore-{project_name}"[:60]

    ssh = SSHClientWrapper(host, port, username, password, log=emit, timeout=20)
    try:
        emit(f"检查 NAS Docker 环境，目标项目：{display_name}", "stage")
        _, dver, _ = ssh.run("sudo docker version --format '{{.Server.Version}}'",
                             timeout=20, check=False, quiet=True)
        if not dver.strip():
            raise DeployError("NAS 上未检测到可用的 Docker 服务")
        compose_cmd = compose_command(ssh)
        if not compose_cmd:
            raise DeployError("未检测到 Docker Compose，请先安装 Compose 插件后再使用镜像商店")
        emit(f"Docker {dver.strip()} / Compose 就绪", "ok")

        occupied = _occupied_ports(ssh)
        safe_file = "compose.yaml" if not re.fullmatch(r"[A-Za-z0-9_.-]+", compose_filename) else compose_filename
        target_dir = base_dir + "/" + project_name

        # AI Compose 医生：语法/端口/标签/架构自适应修复 + 按当前 NAS 架构构建镜像
        from compose_doctor import prepare_compose, repair_after_failure
        _, arch_out, _ = ssh.run("uname -m", timeout=15, check=False, quiet=True)
        nas_arch = arch_out.strip()

        def _write_compose(text: str) -> None:
            content_b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
            write_script = (
                "import base64, os\n"
                f"target_dir = {json.dumps(target_dir, ensure_ascii=False)}\n"
                f"target_file = os.path.join(target_dir, {json.dumps(safe_file, ensure_ascii=False)})\n"
                "os.makedirs(target_dir, exist_ok=True)\n"
                f"data = base64.b64decode('{content_b64}').decode('utf-8')\n"
                "with open(target_file, 'w', encoding='utf-8') as fh:\n"
                "    fh.write(data)\n"
                "print(target_file)\n"
            )
            script_b64 = base64.b64encode(write_script.encode("utf-8")).decode("ascii")
            ssh.run(
                f"sudo python3 -c \"import base64;exec(base64.b64decode('{script_b64}'))\"",
                timeout=30,
            )

        def _write_extra_files(files: dict[str, bytes]) -> None:
            tidy: dict[str, bytes] = {}
            for rel, content in files.items():
                clean = rel.replace("\\", "/").lstrip("/")
                if not clean or ".." in clean.split("/"):
                    continue
                tidy[clean] = content
            if not tidy:
                return
            import io
            import zipfile
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for rel, content in tidy.items():
                    zf.writestr(rel, content)
            payload_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            script = (
                "import base64, io, os, zipfile\n"
                f"target_dir = {json.dumps(target_dir, ensure_ascii=False)}\n"
                f"zf = zipfile.ZipFile(io.BytesIO(base64.b64decode('{payload_b64}')))\n"
                "for name in zf.namelist():\n"
                "    clean = name.replace('\\\\', '/').lstrip('/')\n"
                "    if not clean or '..' in clean.split('/'):\n"
                "        continue\n"
                "    dest = os.path.join(target_dir, *clean.split('/'))\n"
                "    os.makedirs(os.path.dirname(dest), exist_ok=True)\n"
                "    with open(dest, 'wb') as fh:\n"
                "        fh.write(zf.read(name))\n"
                "print(len(zf.namelist()))\n"
            )
            script_b64 = base64.b64encode(script.encode("utf-8")).decode("ascii")
            ssh.run(
                f"sudo python3 -c \"import base64;exec(base64.b64decode('{script_b64}'))\"",
                timeout=60,
            )

        prepared = prepare_compose(
            ssh, compose_text, log=emit, nas_arch=nas_arch, occupied=occupied,
            project_name=project_name, project_dir=target_dir,
            source_repo=source_repo, compose_source=compose_source or ("github" if custom_compose else "builtin"),
        )
        compose_text = prepared["compose"]
        fixes = list(prepared.get("fixes") or [])
        builds_done = list(prepared.get("builds") or [])
        ai_used = bool(prepared.get("ai_used"))
        for issue in fixes:
            if issue.get("level") == "warn":
                emit(issue.get("message", ""), "warn")
            elif issue.get("fixed"):
                emit(issue.get("message", ""), "info")

        def _remap_main_port(port_value: int, issues: list[dict]) -> int:
            """端口冲突自动顺延后，同步健康探测的主端口（如 18524 → 18525）。"""
            for issue in issues:
                m = re.search(r"主机端口\s*(\d+)\s*已被占用，已自动顺延为\s*(\d+):",
                              str(issue.get("message", "")))
                if m and int(m.group(1)) == port_value:
                    port_value = int(m.group(2))
            return port_value

        main_port = _remap_main_port(main_port, fixes)

        target_ports = parse_host_ports(compose_text)
        conflicts = [p for p in target_ports if p in occupied and p not in (53,)]
        if conflicts:
            raise DeployError(
                f"端口已被占用：{', '.join(map(str, conflicts))}。请更换端口或停止对应容器后重试。"
            )

        emit(f"上传 Compose 项目至：{target_dir}", "stage")
        _write_compose(compose_text)
        if extra_files:
            try:
                _write_extra_files(extra_files)
                emit(f"已写入 {len(extra_files)} 个默认配置文件", "info")
            except Exception as exc:  # noqa: BLE001 - 默认配置写入失败不阻断主流程
                emit(f"写入默认配置文件失败（已忽略）：{exc}", "warn")

        legacy_name = ""
        code, cinfo, _ = ssh.run(
            f"sudo docker inspect '{project_name}' --format '{{{{index .Config.Labels \"com.docker.compose.project.working_dir\"}}}}|{{{{.State.Status}}}}'",
            timeout=20, check=False, quiet=True,
        )
        if code == 0 and cinfo.strip():
            workdir, _, status = cinfo.strip().partition("|")
            if workdir == target_dir:
                emit(f"检测到当前项目的旧容器 {project_name}（{status}），将原地更新", "info")
            else:
                legacy_name = f"{project_name}-legacy-{time.strftime('%Y%m%d-%H%M%S')}"
                emit(
                    f"检测到本机已有同名容器 {project_name}（{status}），重命名保留为 {legacy_name}，不删除数据",
                    "stage",
                )
                ssh.run(
                    f"sudo docker stop '{project_name}' >/dev/null 2>&1; "
                    f"sudo docker rename '{project_name}' '{legacy_name}'",
                    timeout=60, check=False, quiet=True,
                )

        emit("拉取镜像并启动容器（首次安装需下载镜像，耗时取决于 NAS 网络）…", "stage")

        def _compose_up() -> None:
            ssh.run(
                f"cd '{target_dir}' && {compose_cmd} -p '{compose_project}' -f '{safe_file}' up -d",
                timeout=600,
            )

        try:
            _compose_up()
        except Exception as exc:
            text = str(exc)
            low = text.lower()
            if any(k in low for k in ("timeout", "timed out", "deadline", "i/o", "connection reset", "tls", "no such host")):
                raise DeployError(
                    "镜像拉取或启动超时：NAS 访问 Docker 镜像源较慢，请检查 Docker 镜像加速后重试。"
                    "原始信息：" + text[-300:]
                ) from exc
            emit("Compose 启动失败，尝试自动诊断修复后重试…", "warn")
            repaired = repair_after_failure(
                ssh, compose_text, text, log=emit, nas_arch=nas_arch, occupied=occupied,
                project_name=project_name, project_dir=target_dir, source_repo=source_repo,
            )
            if not repaired:
                raise
            compose_text = repaired["compose"]
            fixes.extend(repaired.get("fixes") or [])
            builds_done.extend(repaired.get("builds") or [])
            ai_used = ai_used or bool(repaired.get("ai_used"))
            for issue in repaired.get("fixes") or []:
                if issue.get("fixed"):
                    emit(issue.get("message", ""), "info")
            main_port = _remap_main_port(main_port, fixes)
            _write_compose(compose_text)
            emit("已应用修复，重新启动容器…", "stage")
            _compose_up()

        code, status_out, _ = ssh.run(
            f"{compose_cmd} -p '{compose_project}' -f '{target_dir}/{safe_file}' ps --format '{{{{.Names}}}}|{{{{.Status}}}}'",
            timeout=25, check=False, quiet=True,
        )
        if code == 0 and "Exited" in status_out:
            logs_code, logs_out, _ = ssh.run(
                f"sudo docker logs --tail 20 '{project_name}' 2>&1",
                timeout=20, check=False, quiet=True,
            )
            raise DeployError("容器启动后立即退出：" + (logs_out.strip() or status_out.strip())[:400])

        state_cmd = f"sudo docker inspect '{project_name}' --format '{{{{.State.Status}}}}'"

        def _container_state() -> str:
            _, state_out, _ = ssh.run(state_cmd, timeout=20, check=False, quiet=True)
            return state_out.strip()

        warnings: list[str] = []
        ready = False
        mode = (readiness or "http").lower()
        if main_port and mode == "http":
            emit(f"等待服务就绪：http://127.0.0.1:{main_port}/", "info")
            cp = f"curl -s -o /dev/null -w '%{{http_code}}' --max-time 3 'http://127.0.0.1:{main_port}/'"
            for _ in range(30):
                _, code_out, _ = ssh.run(cp, timeout=10, check=False, quiet=True)
                http_code = code_out.strip()
                if http_code.isdigit() and http_code != "000" and not http_code.startswith("5"):
                    ready = True
                    emit(f"服务已就绪（HTTP {http_code}）", "ok")
                    break
                time.sleep(2)
            if not ready:
                warnings.append("服务仍在初始化，可稍后手动刷新访问地址")
                emit("60 秒内未检测到 HTTP 响应，容器可能仍在初始化", "warn")
        elif main_port and mode == "tcp":
            emit(f"等待端口就绪：127.0.0.1:{main_port}", "info")
            probe = (
                "python3 -c \"import socket; s=socket.socket(); s.settimeout(2); "
                f"r=s.connect_ex(('127.0.0.1',{main_port})); s.close(); "
                "print('open' if r==0 else 'closed')\""
            )
            for attempt in range(30):
                _, probe_out, _ = ssh.run(probe, timeout=12, check=False, quiet=True)
                if "open" in probe_out:
                    ready = True
                    emit(f"端口 {main_port} 已开始监听", "ok")
                    break
                if attempt >= 2 and _container_state() in ("exited", "dead"):
                    break
                time.sleep(2)
            if not ready:
                warnings.append("端口暂未就绪，容器可能仍在初始化")
                emit("60 秒内端口未监听，容器可能仍在初始化", "warn")
        else:
            ready = True

        container_state = _container_state() or "unknown"
        if container_state != "running":
            _, logs_out, _ = ssh.run(
                f"sudo docker logs --tail 25 '{project_name}' 2>&1",
                timeout=20, check=False, quiet=True,
            )
            detail = logs_out.strip()[-600:] or container_state
            raise DeployError(f"容器未处于运行状态（{container_state}）：{detail}")

        emit("安装完成", "ok")
        scheme = "https" if main_port in (443,) else "http"
        return {
            "ok": True,
            "app_id": project_name,
            "name": display_name,
            "container": project_name,
            "url": f"{scheme}://{host}:{main_port}/" if (main_port and mode == "http") else "",
            "endpoint": f"{host}:{main_port}" if main_port else "",
            "port": main_port,
            "ports": parse_host_ports(compose_text) or target_ports,
            "install_dir": target_dir,
            "compose": compose_text,
            "legacy_container": legacy_name,
            "warnings": warnings,
            "ready": ready,
            "fixes": fixes,
            "builds": builds_done,
            "ai_used": ai_used,
        }
    finally:
        ssh.close()
