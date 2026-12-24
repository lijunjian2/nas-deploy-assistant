"""用 Edge headless + CDP 校验客户端界面（商店页 + 原部署页）。"""

from __future__ import annotations

import json
import pathlib
import re

from app_store import catalog
from deploy_engine import DEFAULT_DEPLOY_CODE

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "ui_check_build"
OUT.mkdir(exist_ok=True)

src = (HERE / "deploy_client.py").read_text(encoding="utf-8")
html = re.search(r'HTML = r"""(.*?)"""', src, re.S).group(1)
(OUT / "ui_preview.html").write_text(html, encoding="utf-8")

items = catalog()
(OUT / "catalog.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
(OUT / "default_code.json").write_text(json.dumps(DEFAULT_DEPLOY_CODE), encoding="utf-8")

compose_map = {}
from app_store import STORE_APPS, render_compose
for app in STORE_APPS:
    compose_map[app.id] = {
        "base": render_compose(app),
        "port": app.port,
    }
(OUT / "compose_map.json").write_text(json.dumps(compose_map), encoding="utf-8")

from dockerhub_store import hub_catalog
hub_items = hub_catalog()
(OUT / "hub_catalog.json").write_text(json.dumps(hub_items, ensure_ascii=False), encoding="utf-8")

mirror_usable = ["https://docker.1ms.run", "https://docker.m.daocloud.io", "https://hub.rat.dev"]
mirrors = {
    "ok": True, "cached": False, "checked_at": 1766570000,
    "fastest": "https://docker.1ms.run", "fastest_ms": 128.0, "fastest_name": "毫秒镜像",
    "usable": mirror_usable, "addresses": mirror_usable, "registry_mirrors": mirror_usable,
    "enabled_set": False, "enabled_hosts": ["docker.1ms.run", "docker.m.daocloud.io", "hub.rat.dev"],
    "search_hosts": ["docker.1ms.run", "hub.rat.dev"],
    "daemon_json": "{\n  \"registry-mirrors\": [\n    \"https://docker.1ms.run\",\n    \"https://docker.m.daocloud.io\",\n    \"https://hub.rat.dev\"\n  ]\n}",
    "items": [
        {"base": "https://docker.1ms.run", "host": "docker.1ms.run", "name": "毫秒镜像",
         "note": "公开可用，支持官方与社区镜像", "ms": 128.0, "reachable": True, "pullable": True, "detail": "", "tags": 0},
        {"base": "https://docker.m.daocloud.io", "host": "docker.m.daocloud.io", "name": "DaoCloud 镜像站",
         "note": "公开可用，需 Bearer 认证（客户端已自动处理）", "ms": 260.0, "reachable": True, "pullable": True, "detail": "", "tags": 0},
        {"base": "https://hub.rat.dev", "host": "hub.rat.dev", "name": "Rat's Hub",
         "note": "公开可用，Docker Hub 反向代理", "ms": 480.0, "reachable": True, "pullable": True, "detail": "", "tags": 0},
        {"base": "https://docker.nju.edu.cn", "host": "docker.nju.edu.cn", "name": "南京大学镜像站",
         "note": "校园镜像，可能限制来源 IP", "ms": 90.0, "reachable": True, "pullable": False, "detail": "HTTP 403", "tags": 0},
        {"base": "https://dockerproxy.net", "host": "dockerproxy.net", "name": "DockerProxy",
         "note": "公开代理，网络不稳时自动跳过", "ms": None, "reachable": False, "pullable": False,
         "detail": "URLError: The handshake operation timed out", "tags": 0},
    ],
}
(OUT / "hub_mirrors.json").write_text(json.dumps(mirrors, ensure_ascii=False), encoding="utf-8")

# ---- 1Panel 应用商店（离线桩数据，覆盖直装 / 随附数据库 / 必填表单 / 不支持）----
_OP_PORTS = {
    "alist": [{"envKey": "PANEL_APP_PORT_HTTP", "label": "HTTP 端口", "default": 5244, "target": 5244}],
    "wordpress": [{"envKey": "PANEL_APP_PORT_HTTP", "label": "HTTP 端口", "default": 8080, "target": 80}],
    "outline": [{"envKey": "PANEL_APP_PORT_HTTP", "label": "HTTP 端口", "default": 3000, "target": 3000}],
    "openlist": [{"envKey": "PANEL_APP_PORT_HTTP", "label": "HTTP 端口", "default": 5244, "target": 5244}],
}


def _op_detail(key: str, version: str, **kw) -> dict:
    base = {
        "ok": True, "key": key, "version": version, "versions": [version],
        "ports": _OP_PORTS[key], "primary": "PANEL_APP_PORT_HTTP",
        "primary_port": _OP_PORTS[key][0]["default"], "port_editable": True,
        "required": [], "secrets": [], "sidecars": [], "readiness": "http",
        "unsupported": "", "image": f"demo/{key}:{version}", "notes": [],
        "host_net": False, "data_files": 0,
    }
    base.update(kw)
    return base


op_items = [
    {"id": "onepanel:alist", "key": "alist", "source": "onepanel", "name": "AList", "desc": "一个支持多存储的文件列表程序",
     "tags": ["存储"], "category": "存储", "version": "3.70.0", "versions": ["3.70.0", "3.69.0"],
     "github": "https://github.com/AlistGo/alist", "website": "https://alist.nn.ci", "document": ""},
    {"id": "onepanel:openlist", "key": "openlist", "source": "onepanel", "name": "OpenList", "desc": "支持多种存储的文件列表程序",
     "tags": ["存储"], "category": "存储", "version": "4.2.10", "versions": ["4.2.10"],
     "github": "https://github.com/OpenListTeam/OpenList", "website": "", "document": ""},
    {"id": "onepanel:outline", "key": "outline", "source": "onepanel", "name": "Outline", "desc": "团队知识库与文档协作平台",
     "tags": ["建站", "知识库"], "category": "建站", "version": "1.14.1", "versions": ["1.14.1"],
     "github": "https://github.com/outline/outline", "website": "https://www.getoutline.com",
     "document": "https://docs.getoutline.com"},
    {"id": "onepanel:wordpress", "key": "wordpress", "source": "onepanel", "name": "WordPress", "desc": "全球最流行的开源内容管理系统",
     "tags": ["建站", "CMS"], "category": "建站", "version": "7.2.0", "versions": ["7.2.0", "7.1.0"],
     "github": "https://github.com/WordPress/WordPress", "website": "https://wordpress.org",
     "document": "https://wordpress.org/documentation/"},
]
op_detail = {
    "alist": _op_detail("alist", "3.70.0", versions=["3.70.0", "3.69.0"], image="alistgo/alist:3.70.0"),
    "wordpress": _op_detail(
        "wordpress", "7.2.0", versions=["7.2.0", "7.1.0"], image="wordpress:6.8",
        sidecars=["MySQL 8.4 数据库"], data_files=2,
        secrets=[{"envKey": "PANEL_DB_USER_PASSWORD", "label": "数据库用户密码", "value": "Ab12Cd34Ef56Gh78"}]),
    "wordpress_old": _op_detail(
        "wordpress", "7.1.0", versions=["7.2.0", "7.1.0"], image="wordpress:6.7",
        sidecars=["MySQL 8.4 数据库"], data_files=2,
        secrets=[{"envKey": "PANEL_DB_USER_PASSWORD", "label": "数据库用户密码", "value": "Ab12Cd34Ef56Gh78"}]),
    "outline": _op_detail(
        "outline", "1.14.1", image="outlinewiki/outline:1.14.1",
        sidecars=["PostgreSQL 16 数据库", "Redis 7 缓存"], data_files=1,
        required=[
            {"envKey": "GITHUB_OAUTH_CLIENT_ID", "label": "GitHub OAuth Client ID", "type": "text", "placeholder": "GitHub OAuth Client ID"},
            {"envKey": "GITHUB_OAUTH_CLIENT_SECRET", "label": "GitHub OAuth Client Secret", "type": "password", "placeholder": "GitHub OAuth Client Secret"},
        ],
        secrets=[{"envKey": "PANEL_SMTP_PASSWORD", "label": "SMTP 密码", "value": "Xy98Mn76"}]),
    "openlist": _op_detail(
        "openlist", "4.2.10", image="openlistteam/openlist:4.2.10",
        unsupported="该应用模板使用 extends 引用外部文件，暂不支持一键安装"),
}

mock_js = """
window.__calls = [];
window.__oauth = {mode: '', user: null, client_id: '', pollCount: 0, flow: {status: 'idle'},
  hosts_block: '检测到本机 hosts 把 github.com 指向 127.0.0.1（屏蔽列表）', hosts_block_api: ''};
const MIRRORS = __MIRRORS__;
window.__mirrors = {enabled_set: false, enabled_hosts: (MIRRORS.enabled_hosts || []).slice()};
window.__idxState = {ok: true, ready: false, syncing: false, stale: false, phase: 'idle', loaded: 0, total: 0,
  percent: 0, count: 0, updated_at: '', hosts: []};
window.__idxRows = null;
window.__idxSyncFail = '';
window.__hubAuth = {ok: true, configured: false, provider: '', username: '', host: '', has_token: false,
  token_masked: '', token_expires_in: 0, message: '无需登录即可浏览并一键安装全部 Docker Hub 镜像；登录仅用于自动获取仓库 Token（更高拉取配额 / 私有仓库）',
  providers: [{id: 'mirror', name: '毫秒镜像账号（docker.1ms.run）', hint: '用户名填 1ms 账号，密码填用户中心创建的 Docker 密钥'},
              {id: 'dockerhub', name: 'Docker Hub 官方账号', hint: '用户名 + 密码或个人访问令牌（PAT）'}]};
const ITEMS = __ITEMS__;
const HUB_ITEMS = __HUB_ITEMS__;
const OP_ITEMS = __OP_ITEMS__;
const OP_DETAIL = __OP_DETAIL__;
const DEFAULT_CODE = __CODE__;
const COMPOSE = __COMPOSE__;
const HUB_RESOLVE = {
  'nginx:stable-alpine': {ok: true, image: 'nginx:stable-alpine', repo: 'nginx', tag: 'stable-alpine', official: true,
    tags: ['stable-alpine', 'latest', '1.27-alpine', '1.27'], meta: {ports: [80], volumes: [], description: 'Official build of Nginx.', created: '2026-12-09'}, warnings: []},
  'redis:alpine': {ok: true, image: 'redis:alpine', repo: 'redis', tag: 'alpine', official: true,
    tags: ['alpine', 'latest', '7.4-alpine', '7.4'], meta: {ports: [6379], volumes: ['/data'], description: 'Redis is the world fastest data platform', created: '2026-12-19'}, warnings: []},
  'bitnami/redis:latest': {ok: true, image: 'bitnami/redis:latest', repo: 'bitnami/redis', tag: 'latest', official: false,
    tags: ['latest', '7.4', '7.2'], meta: {ports: [6379], volumes: ['/bitnami/redis/data'], description: 'Bitnami Redis 容器镜像', created: '2026-12-10'}, warnings: []}
};
const hubMeta = {
  nginx: {ports: [80], volumes: [], created: '2026-12-09'},
  redis: {ports: [6379], volumes: ['/data'], created: '2026-12-19'}
};
const ghInfo = {
  ok: true, repo: 'demo/nas-app', name: 'nas-app',
  description: '测试仓库真实介绍（来自 GitHub API）', stars: 12345, language: 'Go',
  license: 'MIT', pushed_at: '2026-12-20', html_url: 'https://github.com/demo/nas-app',
  homepage: '', topics: ['docker', 'nas'], compose_file: 'compose.yaml',
  compose_text: 'services:\\n  demo:\\n    image: alpine:latest\\n    ports:\\n      - "9999:80"\\n'
};
window.pywebview = { api: {
  default_code: async () => DEFAULT_CODE,
  poll_logs: async () => ({logs: []}),
  get_status: async () => ({state: 'idle'}),
  store_catalog: async () => { window.__calls.push({fn:'store_catalog'}); return ITEMS; },
  store_sync: async (force) => { window.__calls.push({fn:'store_sync', force: !!force}); return {items: ITEMS, updated: ITEMS.length, failed: [], elapsed_ms: 420,
    accel: {fastest: 'https://ghproxy.net/https://raw.githubusercontent.com', ms: 320, cached: false}}; },
  github_repo_info: async (repo) => {
    window.__calls.push({fn:'github_repo_info', repo});
    if (repo === 'nomcompose/repo') {
      return {ok: true, repo: 'nomcompose/repo', name: 'repo', description: '仅有 Dockerfile 的项目（无 Compose）',
        stars: 321, language: 'Shell', license: 'Apache-2.0', pushed_at: '2026-11-11',
        html_url: 'https://github.com/nomcompose/repo', homepage: '', topics: ['docker'],
        default_branch: 'main', compose_file: '', compose_text: ''};
    }
    return ghInfo;
  },
  github_search: async (q, page, force) => {
    window.__calls.push({fn:'github_search', q, page: page || 1, force: !!force});
    if (q === 'empty-test') return {ok: true, total: 0, page: 1, per_page: 20, query: q, items: []};
    if ((page || 1) === 2) return {ok: true, total: 498, page: 2, per_page: 20, query: q, items: [
      {repo:'demo/page-two', name:'page-two', owner:'demo', description:'第二页仓库', stars: 88, language: 'Go',
       license: 'MIT', pushed_at: '2026-10-01', topics: [], archived: false, html_url: 'https://github.com/demo/page-two'}
    ]};
    return {ok: true, total: 498, page: 1, per_page: 20, query: q + ' in:name,description,readme', items: [
      {repo:'louislam/dockge', name:'dockge', owner:'louislam', description:'A fancy self-hosted docker compose manager',
       stars:25043, language:'TypeScript', license:'MIT', pushed_at:'2026-12-01', topics:['docker'], archived:false,
       html_url:'https://github.com/louislam/dockge'},
      {repo:'demo/nas-app', name:'nas-app', owner:'demo', description:'测试仓库', stars:12345, language:'Go',
       license:'MIT', pushed_at:'2026-12-20', topics:[], archived:false, html_url:'https://github.com/demo/nas-app'},
      {repo:'nomcompose/repo', name:'repo', owner:'nomcompose', description:'仅有 Dockerfile 的项目（无 Compose）', stars:321,
       language:'Shell', license:'Apache-2.0', pushed_at:'2026-11-11', topics:[], archived:false,
       html_url:'https://github.com/nomcompose/repo'}
    ]};
  },
  store_compose_preview: async (id, port, custom) => {
    window.__calls.push({fn:'store_compose_preview', id, port});
    if (custom) return custom;
    const c = COMPOSE[id];
    if (!c) return '';
    return port && port !== c.port ? c.base.split(`"${c.port}:${c.port}"`).join(`"${port}:${c.port}"`) : c.base;
  },
  store_install: async (...args) => { window.__calls.push({fn:'store_install', args}); return {ok: true}; },
  github_token_get: async () => ({ok: true, configured: !!window.__ghToken,
    masked: window.__ghToken ? (window.__oauth.mode === 'oauth' ? 'gho_…test' : 'ghp_…test') : '',
    valid: window.__ghToken ? true : null, message: '', source: window.__ghToken ? 'file' : '',
    kind: window.__ghToken ? (window.__oauth.mode === 'oauth' ? 'oauth' : 'manual') : '',
    saved_at: window.__ghToken ? '2026-12-25 00:20:00' : '', token_valid: window.__ghToken ? true : null,
    token_message: window.__ghToken ? '访问令牌已通过 GitHub 验证（配额剩余 4999/5000 次/小时）' : ''}),
  github_token_verify: async () => {
    window.__calls.push({fn:'github_token_verify'});
    return {ok: true, configured: !!window.__ghToken, masked: window.__oauth.mode === 'oauth' ? 'gho_…test' : 'ghp_…test',
      valid: true, message: '访问令牌已通过 GitHub 验证（配额剩余 4999/5000 次/小时）', kind: 'oauth', saved_at: '2026-12-25 00:20:00'};
  },
  github_token_save: async (token) => {
    window.__calls.push({fn:'github_token_save', token});
    if (!token) { window.__ghToken = ''; return {ok: true, configured: false, masked: '', message: '已清除 GitHub Token（恢复匿名访问）'}; }
    if (String(token).indexOf('bad') >= 0) return {ok: false, error: 'GitHub Token 无效或已过期（401 Bad credentials）'};
    window.__ghToken = token;
    return {ok: true, configured: true, masked: 'ghp_…test', message: 'Token 验证通过并已保存'};
  },
  github_oauth_status: async () => {
    window.__calls.push({fn:'github_oauth_status'});
    const oauthMode = window.__oauth.mode === 'oauth';
    return {ok: true, configured: !!window.__ghToken, masked: window.__ghToken ? (oauthMode ? 'gho_…test' : 'ghp_…test') : '',
      valid: true, message: '', source: window.__ghToken ? 'file' : '', mode: window.__oauth.mode,
      kind: oauthMode ? 'oauth' : 'manual', saved_at: '2026-12-25 00:20:00',
      token_valid: window.__ghToken ? true : null,
      token_message: window.__ghToken ? '访问令牌已随 GitHub 授权自动保存并通过验证（配额 5000 次/小时）' : '',
      user: window.__oauth.user, client_id: window.__oauth.client_id,
      client_id_source: window.__oauth.client_id_source || (window.__oauth.client_id ? 'file' : ''),
      client_builtin: window.__oauth.client_id_source === 'builtin',
      hosts_block: window.__oauth.hosts_block, hosts_block_api: window.__oauth.hosts_block_api, flow: window.__oauth.flow};
  },
  github_oauth_open_create_app: async (preferProxy) => { window.__calls.push({fn:'github_oauth_open_create_app', preferProxy: !!preferProxy}); return {ok: true, url: 'https://github.com/settings/applications/new', mode: 'proxy', browser: 'msedge.exe', message: '已通过内置加速通道在独立浏览器窗口打开 GitHub 授权页（不受 hosts 屏蔽影响；首次使用需在该窗口登录 GitHub 账号）'}; },
  github_oauth_start: async (cid) => {
    window.__calls.push({fn:'github_oauth_start', cid});
    if (!cid || String(cid).indexOf('.') < 0) return {ok: false, error: 'Client ID 格式不正确：应为 GitHub OAuth App 页面显示的 Client ID'};
    window.__oauth.client_id = cid;
    window.__oauth.flow = {status: 'pending', user_code: 'ABCD-1234', verification_uri: 'https://github.com/login/device', expires_in: 900, interval: 5};
    window.__oauth.pollCount = 0;
    return {ok: true, status: 'pending', user_code: 'ABCD-1234', verification_uri: 'https://github.com/login/device', client_id: cid, expires_in: 900, interval: 5};
  },
  github_oauth_open_verify: async (preferProxy) => { window.__calls.push({fn:'github_oauth_open_verify', preferProxy: !!preferProxy}); return {ok: true, url: 'https://github.com/login/device', opened: true, mode: 'proxy', browser: 'msedge.exe', message: '已通过内置加速通道在独立浏览器窗口打开 GitHub 授权页（不受 hosts 屏蔽影响；首次使用需在该窗口登录 GitHub 账号）'}; },
  github_oauth_poll: async () => {
    window.__calls.push({fn:'github_oauth_poll'});
    window.__oauth.pollCount = (window.__oauth.pollCount || 0) + 1;
    if (window.__oauth.pollCount < 2) return {ok: true, status: 'pending', expires_in: 880, message: '等待在 GitHub 授权页确认授权…'};
    window.__oauth.mode = 'oauth'; window.__oauth.user = {login: 'alice', name: 'Alice', html_url: 'https://github.com/alice'};
    window.__oauth.flow = {status: 'success'};
    window.__ghToken = 'gho_auto_saved_token_for_ui_check';
    return {ok: true, status: 'success', message: 'GitHub 授权登录成功，已自动获取并保存访问令牌（gho_…test）',
      user: window.__oauth.user, token_saved: true, token_masked: 'gho_…test'};
  },
  github_oauth_cancel: async () => { window.__calls.push({fn:'github_oauth_cancel'}); return {ok: true}; },
  github_oauth_logout: async () => {
    window.__calls.push({fn:'github_oauth_logout'});
    window.__oauth.mode = ''; window.__oauth.user = null; window.__oauth.flow = {status: 'idle'};
    window.__ghToken = '';
    return {ok: true, configured: false, masked: '', mode: '', user: null, hosts_block: '', hosts_block_api: '', flow: {status: 'idle'}};
  },
  github_unblock_hosts: async () => {
    window.__calls.push({fn:'github_unblock_hosts'});
    window.__oauth.hosts_block = ''; window.__oauth.hosts_block_api = '';
    return {ok: true, removed: 6, message: '已解除 6 条 GitHub hosts 屏蔽（原文件已备份）'};
  },
  onepanel_sync: async (force) => {
    window.__calls.push({fn:'onepanel_sync', force: !!force});
    if (window.__opFail) throw new Error('timed out');
    return {items: OP_ITEMS, total: 286, meta_loaded: 280, fetched: force ? 286 : 0, failed: 0,
      cached: !force, elapsed_ms: 86, accel: {fastest: 'https://gh-proxy.com', ms: 120}};
  },
  onepanel_detail: async (key, version) => {
    window.__calls.push({fn:'onepanel_detail', key, version: version || ''});
    const d = (key === 'wordpress' && version === '7.1.0') ? OP_DETAIL.wordpress_old : OP_DETAIL[key];
    if (!d) return {ok: false, error: '未知应用：' + key};
    return JSON.parse(JSON.stringify(d));
  },
  onepanel_preview: async (key, version, port, overrides, host) => {
    window.__calls.push({fn:'onepanel_preview', key, version, port, overrides, host});
    const p = port || (key === 'outline' ? 3000 : key === 'wordpress' ? 8080 : 5244);
    return `services:\\n  op-${key}:\\n    image: demo/${key}:${version}\\n    ports:\\n      - "${p}:${p}"\\n`;
  },
  onepanel_install: async (...args) => { window.__calls.push({fn:'onepanel_install', args}); return {ok: true}; },
  test_connection: async () => ({ok:true, arch:'x86_64', docker_version:'27.0.0', containers:[]}),
  storage_spaces: async () => [{name:'存储空间 · nvme11', path:'/tmp/zfsv3/nvme11/18688850462/data', desc:'18688850462/data'}],
  browse_dirs: async () => [{name:'music', path:'/tmp/zfsv3/nvme11/18688850462/data/music', mtime:'2026-12-24 10:00', size:'-'}],
  create_dir: async () => ({name:'new', path:'/tmp/new'}),
  hub_catalog: async () => { window.__calls.push({fn:'hub_catalog'}); return HUB_ITEMS; },
  hub_mirrors: async (force) => {
    window.__calls.push({fn:'hub_mirrors', force: !!force});
    return Object.assign({}, MIRRORS, {enabled_set: window.__mirrors.enabled_set, enabled_hosts: window.__mirrors.enabled_hosts.slice()});
  },
  hub_set_enabled_mirrors: async (hosts) => {
    window.__calls.push({fn:'hub_set_enabled_mirrors', hosts: (hosts || []).slice()});
    window.__mirrors.enabled_set = true;
    window.__mirrors.enabled_hosts = (hosts || []).slice();
    return {ok: true, enabled_hosts: (hosts || []).slice(), enabled_set: true};
  },
  hub_auth_status: async () => { window.__calls.push({fn:'hub_auth_status'}); return Object.assign({}, window.__hubAuth); },
  hub_login: async (provider, username, secret) => {
    window.__calls.push({fn:'hub_login', provider, username, hasSecret: !!secret});
    if (String(secret).indexOf('bad') === 0) return {ok: false, error: '登录失败：用户名或 Docker 密钥不正确'};
    const kind = provider === 'dockerhub' ? 'Docker Hub' : '毫秒镜像';
    Object.assign(window.__hubAuth, {ok: true, configured: true, provider, username, has_token: true,
      token_masked: 'eyJhbG…9f2c', token_expires_in: 1500,
      message: '已登录' + kind + '账号 ' + username + '，已获得仓库 Token（登录通道已生效）'});
    return Object.assign({}, window.__hubAuth);
  },
  hub_logout: async () => {
    window.__calls.push({fn:'hub_logout'});
    Object.assign(window.__hubAuth, {ok: true, configured: false, provider: '', username: '', has_token: false,
      token_masked: '', token_expires_in: 0, message: '无需登录即可浏览、筛选并安装全部镜像；登录仅用于自动获取仓库 Token（更高拉取配额 / 私有仓库）'});
    return Object.assign({}, window.__hubAuth);
  },
  hub_resolve: async (ref) => {
    window.__calls.push({fn:'hub_resolve', ref});
    if (HUB_RESOLVE[ref]) return HUB_RESOLVE[ref];
    const base = String(ref).split(':')[0];
    return {ok: true, image: ref, repo: base, tag: String(ref).split(':')[1] || 'latest', official: !base.includes('/'),
      tags: ['latest', 'stable'], meta: hubMeta[base] || {ports: [], volumes: [], created: '2026-12-01'}, warnings: []};
  },
  hub_preview: async (spec) => {
    window.__calls.push({fn:'hub_preview', spec});
    const ports = (spec.host_port && spec.container_port) ? `    ports:\\n      - "${spec.host_port}:${spec.container_port}"\\n` : '';
    let img = spec.image;
    if (spec.mirror) {
      const repo = String(spec.image).split(':')[0];
      const full = repo.includes('/') ? repo : 'library/' + repo;
      img = spec.mirror + '/' + full + (String(spec.image).includes(':') ? ':' + String(spec.image).split(':').pop() : '');
    }
    return `services:\\n  dh-app:\\n    image: ${img}\\n${ports}    restart: unless-stopped\\n`;
  },
  hub_install: async (...args) => { window.__calls.push({fn:'hub_install', args}); return {ok: true}; },
  hub_search: async (q, page) => {
    window.__calls.push({fn:'hub_search', q, page: page || 1});
    if (q === 'offline-test') return {online: false, items: [], error: 'timed out', total: 0};
    if (q === 'libtest/demo:1.0') return {online: true, fallback: true, error: '', total: 1, page: 1, page_size: 25, source: 'mirror',
      hint: '官方搜索接口 hub.docker.com 不可达，已通过镜像加速站直接读取 libtest/demo:1.0 的实时标签与元数据',
      items: [{id:'hubs-libtest-demo-1-0', name:'libtest/demo', repo:'libtest/demo', image:'libtest/demo:1.0', tag:'1.0',
        category:'Docker Hub 搜索', port:8080, ports:[8080], volumes:['/data'], env:{TZ:'Asia/Shanghai'},
        tagline:'Libtest demo image', intro:'Libtest demo image', highlights:[], official:false, pulls:0, stars:0,
        updated:'2026-12-01', readiness:'tcp', builtin:false, source:'mirror'}]};
    const pageItems = (page || 1) > 1 ? [
      {id:'hubs-plex-two', name:'plex-two/server', repo:'plex-two/server', image:'plex-two/server', tag:'latest', category:'Docker Hub 搜索',
       port:0, ports:[], volumes:[], env:{TZ:'Asia/Shanghai'}, tagline:'Plex 第二页结果', intro:'Plex', highlights:[],
       official:false, pulls:3000, stars:12, updated:'2026-12-18', builtin:false, source:'mirror_search'},
      {id:'hubs-plex-three', name:'plex-three/agent', repo:'plex-three/agent', image:'plex-three/agent', tag:'latest', category:'Docker Hub 搜索',
       port:0, ports:[], volumes:[], env:{TZ:'Asia/Shanghai'}, tagline:'Plex 第三页结果', intro:'Plex', highlights:[],
       official:false, pulls:2000, stars:7, updated:'2026-12-15', builtin:false, source:'mirror_search'}
    ] : [
      {id:'hubs-linuxserver-plex', name:'linuxserver/plex', repo:'linuxserver/plex', image:'linuxserver/plex', tag:'latest', category:'Docker Hub 搜索',
       port:0, ports:[], volumes:[], env:{TZ:'Asia/Shanghai'}, tagline:'Plex Media Server 家庭影音服务器', intro:'Plex', highlights:[],
       official:false, pulls:500000000, stars:9000, updated:'2026-12-20', builtin:false, source:'mirror_search'},
      {id:'hubs-plex-utils', name:'plex-utils/tool', repo:'plex-utils/tool', image:'plex-utils/tool', tag:'latest', category:'Docker Hub 搜索',
       port:0, ports:[], volumes:[], env:{TZ:'Asia/Shanghai'}, tagline:'Plex 辅助工具', intro:'plex', highlights:[],
       official:false, pulls:1000, stars:5, updated:'2026-12-01', builtin:false, source:'mirror_search'}
    ];
    return {online: true, error: '', fallback: true, total: 57, page: page || 1, page_size: 25, source: '1ms',
      hint: '已通过国内镜像搜索服务（1ms.run）检索 Docker Hub 全量镜像：共 57 个结果，当前第 ' + (page || 1) + ' 页', items: pageItems};
  },
  hub_catalog_page: async (page) => {
    window.__calls.push({fn:'hub_catalog_page', page: page || 1});
    if (window.__catalogHang) return new Promise(() => {});
    if (window.__catalogFail) return {online: false, items: [], total: 0, error: window.__catalogFail, hosts: [], skipped: []};
    const enabled = (window.__mirrors.enabled_hosts || []).slice();
    const mk = (id, repo, desc, official, pulls, stars) => ({id, name: repo, repo, image: repo, tag: 'latest', category: '镜像目录',
      port: 0, ports: [], volumes: [], env: {TZ: 'Asia/Shanghai'}, tagline: desc, intro: desc, highlights: [],
      official, pulls, stars, updated: '2026-12-01', readiness: 'tcp', builtin: false, source: 'mirror_catalog'});
    const PAGES = {
      1: [mk('hubs-alist', 'alist', '一个支持多种存储的文件列表程序（镜像目录第 1 项）', false, 1234000, 43000),
          mk('hubs-vaultwarden-server', 'vaultwarden/server', '轻量 Bitwarden 兼容密码服务器', false, 560000, 12000),
          mk('hubs-uptime-kuma', 'uptime-kuma', '自托管监控工具', true, 88000, 9000)],
      2: [mk('hubs-jc21-nginx-proxy-manager', 'jc21/nginx-proxy-manager', '反向代理与证书管理面板', false, 320000, 15000),
          mk('hubs-homeassistant-home-assistant', 'homeassistant/home-assistant', '开源智能家居平台', false, 410000, 8000),
          mk('hubs-immich-app-immich', 'immich-app/immich', '自托管照片视频备份', false, 210000, 30000)],
      3: [mk('hubs-nextcloud', 'nextcloud', '自托管网盘与协作平台', true, 190000, 7000)]
    };
    const items = PAGES[page || 1] || [];
    return {online: true, items, total: 7, page: page || 1, page_size: 24, source: '1ms',
      hosts: ['1ms.run'], mirror_hosts: enabled, skipped: [],
      has_more: (page || 1) < 3, error: '',
      hint: '镜像目录来自公开全量索引 1ms.run（无需登录）：共 7 个镜像，当前第 ' + (page || 1) + ' 页'};
  },
  hub_catalog_state: async () => {
    window.__calls.push({fn:'hub_catalog_state'});
    return Object.assign({}, window.__idxState);
  },
  hub_catalog_sync: async (force) => {
    window.__calls.push({fn:'hub_catalog_sync', force: !!force});
    if (window.__idxSyncFail) return {ok: false, error: window.__idxSyncFail, ready: false, syncing: false, phase: 'error'};
    return Object.assign({}, window.__idxState);
  },
  hub_catalog_query: async (q, page, size) => {
    window.__calls.push({fn:'hub_catalog_query', q: q || '', page: page || 1, size: size || 60});
    const rows = window.__idxRows;
    if (!rows) return {online: true, index: false, items: [], total: 0, page: 1, has_more: false, error: ''};
    const kw = String(q || '').toLowerCase().trim();
    const matched = kw ? rows.filter(r => (r.repo + ' ' + (r.tagline || '')).toLowerCase().includes(kw)) : rows.slice();
    const ps = size || 60, p = page || 1;
    const items = matched.slice((p - 1) * ps, p * ps);
    return {online: true, index: true, items, total: matched.length, page: p, page_size: ps,
      has_more: p * ps < matched.length, source: '1ms_index', query: q || '',
      hosts: (window.__idxState.hosts || []), error: '', hint: ''};
  },
  accel_status: async (force) => {
    window.__calls.push({fn:'accel_status', force: !!force});
    return {ok: true,
      github: [{base:'https://ghproxy.net/https://raw.githubusercontent.com', ms: 320}, {base:'https://raw.githubusercontent.com', ms: 820}],
      docker_tag: [{base:'https://docker.1ms.run', ms: 110}, {base:'https://docker.1panel.live', ms: 300}],
      docker_registry: [{base:'https://docker.1ms.run', ms: 128}, {base:'https://docker.m.daocloud.io', ms: 260},
                        {base:'https://hub.rat.dev', ms: 480}, {base:'https://docker.1panel.live', ms: 620}],
      docker_blob: [{base:'https://docker.1ms.run', ms: 120}, {base:'https://docker.1panel.live', ms: 280}]};
  },
  ai_config_get: async () => ({ok:true, enabled:true, auto_fix:true, base_url:'https://api.deepseek.com/v1', model:'deepseek-chat', has_key:false, key_masked:'', ready:false}),
  ai_config_save: async (cfg) => {
    window.__calls.push({fn:'ai_config_save', cfg});
    if (cfg.api_key) window.__savedAiKey = cfg.api_key;
    return {ok:true, enabled:true, auto_fix: cfg.auto_fix !== false, base_url: cfg.base_url, model: cfg.model,
      has_key: !!window.__savedAiKey, key_masked: window.__savedAiKey ? 'sk-t…1234' : '', ready: !!window.__savedAiKey};
  },
  ai_test: async (cfg) => {
    window.__calls.push({fn:'ai_test', cfg});
    return (cfg && cfg.api_key) || window.__savedAiKey ? {ok:true, reply:'OK', elapsed_ms: 88}
      : {ok:false, error:'尚未配置可用的 AI 接口（需要 Base URL、模型与 API Key）'};
  },
  ai_fix_compose: async (text, host, port, user, pwd) => {
    window.__calls.push({fn:'ai_fix_compose', text, host, port, user, hasPwd: !!pwd});
    return {ok:true, compose: text.replace('nginx:latest', 'nginx:stable'), changed:true,
      issues:[{code:'tag_missing', level:'warn', service:'web', message:'镜像标签不存在：nginx:latest，已自动替换为 nginx:stable', fixed:true}],
      builds:[{service:'web', image:'nasbuild/demo-web:local', platform:'linux/amd64'}],
      ai_used:true, arch:'linux/amd64', warnings:[]};
  },
}};
"""
mock_js = mock_js.replace("__ITEMS__", json.dumps(items, ensure_ascii=False))
mock_js = mock_js.replace("__HUB_ITEMS__", json.dumps(hub_items, ensure_ascii=False))
mock_js = mock_js.replace("__MIRRORS__", json.dumps(mirrors, ensure_ascii=False))
mock_js = mock_js.replace("__CODE__", json.dumps(DEFAULT_DEPLOY_CODE))
mock_js = mock_js.replace("__COMPOSE__", json.dumps(compose_map, ensure_ascii=False))
mock_js = mock_js.replace("__OP_ITEMS__", json.dumps(op_items, ensure_ascii=False))
mock_js = mock_js.replace("__OP_DETAIL__", json.dumps(op_detail, ensure_ascii=False))
(OUT / "mock.js").write_text(mock_js, encoding="utf-8")

assert_js = r"""
(async () => {
  const out = [];
  const ok = (name, cond, extra='') => out.push({name, ok: !!cond, extra: String(extra)});
  const errors = [];
  window.addEventListener('error', e => errors.push(e.message));
  window.addEventListener('unhandledrejection', e => errors.push(String(e.reason)));
  const $ = id => document.getElementById(id);
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const click = el => el && el.click();

  await sleep(120);
  ok('启动加载部署代码', $('deployCode').value.includes('NASTOOL-DEPLOY-V1'));
  ok('分类下拉已预先填充（初始化未完成也不会筛成 0 项）', $('hubCategory').options.length === 7 && $('hubCategory').value === '全部',
     $('hubCategory').options.length + ' | ' + $('hubCategory').value);
  ok('tab初始状态', !$('tabDeploy').hidden && $('tabStore').hidden);
  click(document.querySelector('.tab[data-tab="store"]'));
  await sleep(80);
  ok('切换到商店页', $('tabStore').hidden === false && $('tabDeploy').hidden === true);
  ok('商店项目卡片数=21', document.querySelectorAll('#appList .app-card').length === 21, document.querySelectorAll('#appList .app-card').length);
  ok('默认选中详情含介绍', $('appDetail').innerText.includes('Jellyfin') && $('appDetail').innerText.includes('媒体服务器'));

  $('storeSearch').value = 'navidrome';
  $('storeSearch').dispatchEvent(new Event('input'));
  ok('搜索过滤命中1项', document.querySelectorAll('#appList .app-card').length === 1, document.querySelectorAll('#appList .app-card').length);
  click(document.querySelector('#appList .app-card'));
  ok('搜索结果详情正确', $('appDetail').innerText.includes('Navidrome') && $('appDetail').innerText.includes('4533'));
  $('storeSearch').value = '';
  $('storeSearch').dispatchEvent(new Event('input'));

  $('storeCategory').value = '影音媒体';
  $('storeCategory').dispatchEvent(new Event('change'));
  ok('分类筛选=4项', document.querySelectorAll('#appList .app-card').length === 4, document.querySelectorAll('#appList .app-card').length);
  $('storeCategory').value = '全部';
  $('storeCategory').dispatchEvent(new Event('change'));

  // 分类下拉被清空（例如启动初始化被意外打断）时，列表仍应自动补齐分类并按「全部」显示 21 个内置精选
  $('storeCategory').innerHTML = '';
  Store.render();
  ok('分类下拉为空时自动补齐并按「全部」显示全部项目',
     $('storeCategory').options.length === 7 && $('storeCategory').value === '全部'
     && document.querySelectorAll('#appList .app-card').length === 21,
     $('storeCategory').options.length + ' | ' + $('storeCategory').value + ' | ' + document.querySelectorAll('#appList .app-card').length);

  $('user').value = 'nas';
  $('pwd').value = 'secret';
  click(document.querySelector('#appList .app-card[data-app="jellyfin"]'));
  $('appPort').value = '9096';
  click($('previewComposeBtn'));
  await sleep(80);
  ok('Compose预览含自定义端口', $('composePreview').innerText.includes('9096:8096'));
  click($('previewComposeBtn'));
  ok('Compose预览可收起', $('composePreview').hidden === true);

  click($('installAppBtn'));
  await sleep(120);
  ok('一键安装后切到日志页', $('tabDeploy').hidden === false);
  const installCall = window.__calls.find(c => c.fn === 'store_install');
  ok('一键安装参数正确', !!installCall && installCall.args[4] === '/tmp/zfsv3/nvme11/18688850462/data/nas-file-tool-compose'
     && installCall.args[5] === 'jellyfin' && installCall.args[6] === 9096,
     JSON.stringify(installCall && installCall.args));
  ok('一键安装携带 GitHub 源码仓库用于架构适配构建', !!installCall && installCall.args[9] === 'jellyfin/jellyfin', JSON.stringify(installCall && installCall.args[9]));

  click(document.querySelector('.tab[data-tab="store"]'));
  await sleep(120);
  ok('商店启动自动同步并展示加速线路', $('storeAccelHint').textContent.includes('GitHub 加速') && $('storeAccelHint').textContent.includes('最快线路'),
     $('storeAccelHint').textContent);
  const autoSyncCall = window.__calls.find(c => c.fn === 'store_sync');
  ok('启动时自动同步为缓存优先模式', !!autoSyncCall && autoSyncCall.force === false, JSON.stringify(autoSyncCall));
  click($('syncGithubBtn'));
  await sleep(150);
  const syncCalls = window.__calls.filter(c => c.fn === 'store_sync');
  ok('手动同步强制刷新', syncCalls.length >= 2 && syncCalls[syncCalls.length - 1].force === true, JSON.stringify(syncCalls));
  ok('同步GitHub按钮恢复可用', $('syncGithubBtn').disabled === false && $('syncGithubBtn').textContent.includes('同步'));

  click($('importRepoBtn'));
  ok('GitHub导入弹窗打开', $('ghModal').classList.contains('show'));
  $('ghRepoInput').value = 'demo/nas-app';
  click($('ghQueryBtn'));
  await sleep(120);
  ok('导入查询显示真实介绍', $('ghResult').innerText.includes('测试仓库真实介绍') && !!$('ghInstallBtn'));
  const modalErrors = errors.length;
  document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true}));
  ok('ESC关闭导入弹窗', !$('ghModal').classList.contains('show'));

  click($('importRepoBtn'));
  click($('ghModal'));
  ok('点击遮罩关闭导入弹窗', !$('ghModal').classList.contains('show'));

  // ---- GitHub 公开仓库在线搜索（内置 21 个精选之外）----
  click($('importRepoBtn'));
  ok('导入弹窗包含在线搜索框', !!$('ghSearchInput') && !!$('ghSearchBtn'));
  $('ghSearchInput').value = 'docker compose';
  click($('ghSearchBtn'));
  await sleep(160);
  ok('GitHub 搜索返回公开仓库列表', document.querySelectorAll('#ghSearchList .gh-hit').length === 3
     && $('ghSearchList').innerText.includes('dockge'), $('ghSearchList').innerText.slice(0, 120));
  const ghSearchCall = window.__calls.filter(c => c.fn === 'github_search').pop();
  ok('GitHub 搜索携带关键词', !!ghSearchCall && ghSearchCall.q === 'docker compose', JSON.stringify(ghSearchCall));
  ok('搜索结果显示总数与 Star', $('ghSearchList').innerText.includes('498') && $('ghSearchList').innerText.includes('25k'),
     $('ghSearchList').innerText.slice(0, 160));
  ok('搜索结果展示语言/许可证/更新时间', $('ghSearchList').innerText.includes('TypeScript') && $('ghSearchList').innerText.includes('MIT')
     && $('ghSearchList').innerText.includes('2026-12-01'), $('ghSearchList').innerText.slice(0, 200));
  const beforeRepoCalls = window.__calls.filter(c => c.fn === 'github_repo_info').length;
  click(document.querySelector('#ghSearchList .gh-hit[data-repo="demo/nas-app"]'));
  await sleep(160);
  ok('点击搜索结果自动读取仓库详情', $('ghRepoInput').value === 'demo/nas-app'
     && window.__calls.filter(c => c.fn === 'github_repo_info').length === beforeRepoCalls + 1
     && $('ghResult').innerText.includes('测试仓库真实介绍') && !!$('ghInstallBtn'),
     $('ghRepoInput').value + ' | ' + $('ghResult').innerText.slice(0, 60));
  $('ghSearchInput').value = 'empty-test';
  click($('ghSearchBtn'));
  await sleep(140);
  ok('GitHub 搜索无结果给出提示', $('ghSearchList').innerText.includes('没有匹配'), $('ghSearchList').innerText.slice(0, 80));
  click($('closeGhBtn'));
  ok('搜索后弹窗可关闭', !$('ghModal').classList.contains('show'));

  // ---- 1Panel 应用商店（GitHub 商店接入）----
  click(document.querySelector('#storeSource .seg-btn[data-src="onepanel"]'));
  await sleep(220);
  ok('切到 1Panel 应用商店来源',
     [...document.querySelectorAll('#storeSource .seg-btn')].some(b => b.dataset.src === 'onepanel' && b.classList.contains('active'))
     && $('syncGithubBtn').textContent === '刷新 1Panel 商店索引' && $('importRepoBtn').hidden === true,
     $('syncGithubBtn').textContent + ' hidden=' + $('importRepoBtn').hidden);
  const opSyncCall = window.__calls.find(c => c.fn === 'onepanel_sync');
  ok('进入 1Panel 来源自动同步（缓存优先）', !!opSyncCall && opSyncCall.force === false, JSON.stringify(opSyncCall));
  ok('1Panel 应用卡片=4', document.querySelectorAll('#appList .app-card[data-op]').length === 4,
     document.querySelectorAll('#appList .app-card').length);
  ok('1Panel 商店计数与同步提示',
     $('storeCount').textContent.includes('4 个 1Panel 应用') && $('storeAccelHint').textContent.includes('1Panel 应用商店：共 286 个应用')
     && $('storeAccelHint').textContent.includes('本地缓存'),
     $('storeCount').textContent + ' | ' + $('storeAccelHint').textContent);
  ok('1Panel 搜索占位提示', $('storeSearch').placeholder.includes('1Panel'));
  ok('1Panel 分类下拉按标签聚合', [...$('storeCategory').options].map(o => o.value).includes('存储')
     && [...$('storeCategory').options].map(o => o.value).includes('建站'), [...$('storeCategory').options].map(o => o.value).join(','));
  ok('默认选中首个 1Panel 应用详情',
     $('appDetail').innerText.includes('AList') && $('appDetail').innerText.includes('5244')
     && $('appDetail').innerText.includes('alistgo/alist:3.70.0'), $('appDetail').innerText.slice(0, 100));

  $('storeSearch').value = 'outline';
  $('storeSearch').dispatchEvent(new Event('input'));
  ok('1Panel 搜索过滤命中 1 项', document.querySelectorAll('#appList .app-card[data-op]').length === 1,
     document.querySelectorAll('#appList .app-card').length);
  $('storeSearch').value = '';
  $('storeSearch').dispatchEvent(new Event('input'));
  $('storeCategory').value = '存储';
  $('storeCategory').dispatchEvent(new Event('change'));
  ok('1Panel 分类筛选=2 项', document.querySelectorAll('#appList .app-card[data-op]').length === 2,
     document.querySelectorAll('#appList .app-card').length);
  $('storeCategory').value = '全部';
  $('storeCategory').dispatchEvent(new Event('change'));

  window.__opFail = true;
  click($('syncGithubBtn'));
  await sleep(100);
  ok('1Panel 同步失败给出明确提示',
     $('storeCount').textContent === '加载失败' && $('appList').innerText.includes('加载 1Panel 应用商店失败')
     && $('syncGithubBtn').disabled === false,
     $('storeCount').textContent);
  window.__opFail = false;
  click($('syncGithubBtn'));
  await sleep(180);
  const opRefresh = window.__calls.filter(c => c.fn === 'onepanel_sync').pop();
  ok('刷新 1Panel 索引强制更新并恢复卡片', opRefresh.force === true
     && document.querySelectorAll('#appList .app-card[data-op]').length === 4, JSON.stringify(opRefresh));

  click(document.querySelector('#appList .app-card[data-op="wordpress"]'));
  await sleep(160);
  ok('WordPress 详情：随附 MySQL 与固定凭据',
     $('appDetail').innerText.includes('MySQL 8.4 数据库') && $('appDetail').innerText.includes('自动生成并固定的凭据')
     && $('appDetail').innerText.includes('Ab12Cd34Ef56Gh78') && $('appDetail').innerText.includes('wordpress:6.8'),
     $('appDetail').innerText.slice(0, 160));
  ok('WordPress 端口与版本下拉',
     !!$('opPort') && $('opPort').value === '8080' && !!$('opVersion') && $('opVersion').options.length === 2
     && $('opVersion').value === '7.2.0', ($('opPort') || {}).value);
  ok('WordPress 无必填表单项', document.querySelectorAll('#appDetail [data-op-env]').length === 0);

  $('opVersion').value = '7.1.0';
  $('opVersion').dispatchEvent(new Event('change', {bubbles: true}));
  await sleep(160);
  const verCall = window.__calls.filter(c => c.fn === 'onepanel_detail').pop();
  ok('切换应用版本重新读取模板', verCall.key === 'wordpress' && verCall.version === '7.1.0'
     && $('appDetail').innerText.includes('版本 7.1.0') && $('appDetail').innerText.includes('wordpress:6.7'),
     JSON.stringify(verCall));
  $('opVersion').value = '7.2.0';
  $('opVersion').dispatchEvent(new Event('change', {bubbles: true}));
  await sleep(140);

  $('opPort').value = '18080';
  click($('previewComposeBtn'));
  await sleep(120);
  const opPreview = window.__calls.filter(c => c.fn === 'onepanel_preview').pop();
  ok('1Panel Compose 预览携带自定义端口与 NAS 地址',
     !!opPreview && opPreview.key === 'wordpress' && opPreview.version === '7.2.0' && opPreview.port === 18080
     && opPreview.host === '192.168.2.199', JSON.stringify(opPreview && {key: opPreview.key, version: opPreview.version, port: opPreview.port, host: opPreview.host}));
  ok('1Panel Compose 预览渲染结果', !$('composePreview').hidden
     && $('composePreview').innerText.includes('18080:18080') && $('composePreview').innerText.includes('demo/wordpress:7.2.0'));
  click($('previewComposeBtn'));
  ok('1Panel 预览可收起', $('composePreview').hidden === true);

  click($('installAppBtn'));
  await sleep(200);
  ok('1Panel 一键安装后切到日志页', $('tabDeploy').hidden === false && $('tabStore').hidden === true);
  const opInstall = window.__calls.find(c => c.fn === 'onepanel_install');
  ok('1Panel 安装参数正确（连接/目录/key/版本/端口）',
     !!opInstall && opInstall.args[0] === '192.168.2.199' && opInstall.args[1] === 10000
     && opInstall.args[2] === 'nas' && opInstall.args[3] === 'secret'
     && opInstall.args[4] === '/tmp/zfsv3/nvme11/18688850462/data/nas-file-tool-compose'
     && opInstall.args[5] === 'wordpress' && opInstall.args[6] === '7.2.0' && opInstall.args[7] === 18080
     && JSON.stringify(opInstall.args[8]) === '{}', JSON.stringify(opInstall && opInstall.args));

  click(document.querySelector('.tab[data-tab="store"]'));
  await sleep(120);
  click(document.querySelector('#appList .app-card[data-op="outline"]'));
  await sleep(160);
  ok('Outline 详情：随附数据库/Redis 与必填表单项',
     $('appDetail').innerText.includes('PostgreSQL 16 数据库') && $('appDetail').innerText.includes('Redis 7 缓存')
     && document.querySelectorAll('#appDetail [data-op-env]').length === 2
     && $('appDetail').innerText.includes('GITHUB_OAUTH_CLIENT_ID'), $('appDetail').innerText.slice(0, 120));
  click($('previewComposeBtn'));
  await sleep(80);
  ok('必填项未填时阻止预览并提示字段',
     $('status').innerText.includes('请先填写必填参数') && $('status').innerText.includes('GITHUB_OAUTH_CLIENT_ID')
     && window.__calls.filter(c => c.fn === 'onepanel_preview').every(c => c.key !== 'outline'),
     $('status').innerText);
  document.querySelector('#appDetail [data-op-env="GITHUB_OAUTH_CLIENT_ID"]').value = 'cid-123';
  document.querySelector('#appDetail [data-op-env="GITHUB_OAUTH_CLIENT_SECRET"]').value = 'sec-456';
  click($('previewComposeBtn'));
  await sleep(120);
  const outPreview = window.__calls.filter(c => c.fn === 'onepanel_preview').pop();
  ok('填写必填项后预览携带覆盖值与默认端口',
     !!outPreview && outPreview.key === 'outline' && outPreview.port === 3000
     && outPreview.overrides.GITHUB_OAUTH_CLIENT_ID === 'cid-123' && outPreview.overrides.GITHUB_OAUTH_CLIENT_SECRET === 'sec-456',
     JSON.stringify(outPreview && {key: outPreview.key, port: outPreview.port, overrides: outPreview.overrides}));
  click($('previewComposeBtn'));

  click(document.querySelector('#appList .app-card[data-op="openlist"]'));
  await sleep(160);
  ok('不支持的应用展示原因并禁用安装/预览',
     $('appDetail').innerText.includes('该应用暂不支持一键安装') && $('appDetail').innerText.includes('extends')
     && $('installAppBtn').disabled === true && $('previewComposeBtn').disabled === true,
     $('appDetail').innerText.slice(0, 120));
  click($('installAppBtn'));
  await sleep(60);
  ok('不支持的应用不会触发安装调用', window.__calls.filter(c => c.fn === 'onepanel_install').length === 1
     && $('tabStore').hidden === false);

  click(document.querySelector('#storeSource .seg-btn[data-src="builtin"]'));
  await sleep(140);
  ok('切回内置精选恢复卡片/导入/刷新按钮',
     document.querySelectorAll('#appList .app-card[data-app]').length === 21 && $('importRepoBtn').hidden === false
     && $('syncGithubBtn').textContent === '同步 GitHub 信息' && $('storeCategory').value === '全部'
     && $('appDetail').innerText.includes('Jellyfin'),
     $('syncGithubBtn').textContent + ' cards=' + document.querySelectorAll('#appList .app-card[data-app]').length);

  // ---- GitHub 公开仓库来源（全站展示，含暂不支持一键部署的仓库）----
  click(document.querySelector('#storeSource .seg-btn[data-src="github"]'));
  await sleep(220);
  ok('切到 GitHub 公开仓库来源',
     [...document.querySelectorAll('#storeSource .seg-btn')].some(b => b.dataset.src === 'github' && b.classList.contains('active'))
     && $('syncGithubBtn').textContent === '刷新 GitHub 公开展示' && $('importRepoBtn').hidden === true
     && $('storeSearch').placeholder.includes('GitHub 全站'),
     $('syncGithubBtn').textContent + ' | ' + $('storeSearch').placeholder);
  const ghFirst = window.__calls.filter(c => c.fn === 'github_search').pop();
  ok('进入公开仓库默认按「全部 Docker」搜索',
     !!ghFirst && ghFirst.q.includes('docker') && ghFirst.page === 1 && ghFirst.force === false, JSON.stringify(ghFirst));
  ok('公开仓库列表展示全部 3 项（含不可部署仓库）',
     document.querySelectorAll('#appList .app-card[data-gh]').length === 3
     && $('appList').innerText.includes('louislam/dockge') && $('appList').innerText.includes('nomcompose/repo'),
     document.querySelectorAll('#appList .app-card').length);
  ok('公开仓库计数与说明',
     $('storeCount').textContent.includes('GitHub 公开仓库') && $('storeCount').textContent.includes('含暂不支持一键部署')
     && $('storeAccelHint').textContent.includes('GitHub 公开仓库'), $('storeCount').textContent);
  ok('公开仓库主题分类下拉', [...$('storeCategory').options].map(o => o.value).includes('Compose 项目')
     && [...$('storeCategory').options].map(o => o.value).includes('Docker 镜像'),
     [...$('storeCategory').options].map(o => o.value).join(','));

  const installsBeforeGh = window.__calls.filter(c => c.fn === 'store_install').length;
  click(document.querySelector('#appList .app-card[data-gh="nomcompose/repo"]'));
  await sleep(180);
  ok('不可一键部署的仓库仍展示介绍、原因与仓库地址',
     $('appDetail').innerText.includes('暂不支持一键部署') && $('appDetail').innerText.includes('未找到 compose')
     && $('appDetail').innerText.includes('仅有 Dockerfile 的项目') && $('appDetail').innerText.includes('nomcompose/repo'),
     $('appDetail').innerText.slice(0, 150));
  ok('不可部署仓库的部署按钮禁用且无预览按钮', $('installAppBtn').disabled === true && $('previewComposeBtn') === null);
  click($('installAppBtn'));
  await sleep(60);
  ok('不可部署仓库不会触发安装', window.__calls.filter(c => c.fn === 'store_install').length === installsBeforeGh
     && $('tabStore').hidden === false);

  click(document.querySelector('#appList .app-card[data-gh="demo/nas-app"]'));
  await sleep(180);
  ok('可部署仓库展示 Compose 检测与可用安装按钮',
     $('appDetail').innerText.includes('支持一键部署') && $('appDetail').innerText.includes('compose.yaml')
     && $('installAppBtn').disabled === false && $('previewComposeBtn') !== null,
     $('appDetail').innerText.slice(0, 140));
  click($('previewComposeBtn'));
  await sleep(120);
  ok('公开仓库 Compose 预览显示原始内容', !$('composePreview').hidden && $('composePreview').innerText.includes('alpine:latest'));
  click($('previewComposeBtn'));
  click($('installAppBtn'));
  await sleep(180);
  ok('公开仓库一键部署后切到日志页', $('tabDeploy').hidden === false && $('tabStore').hidden === true);
  const ghInstall = window.__calls.filter(c => c.fn === 'store_install').pop();
  ok('公开仓库部署参数携带仓库 Compose 与仓库地址',
     !!ghInstall && String(ghInstall.args[5]).startsWith('gh-demo-nas-app') && ghInstall.args[7].includes('alpine:latest')
     && ghInstall.args[9] === 'demo/nas-app', JSON.stringify(ghInstall && {id: ghInstall.args[5], repo: ghInstall.args[9]}));

  click(document.querySelector('.tab[data-tab="store"]'));
  await sleep(100);
  click($('ghNextPage'));
  await sleep(180);
  const ghPage2 = window.__calls.filter(c => c.fn === 'github_search').pop();
  ok('公开仓库支持翻到第 2 页', ghPage2.page === 2 && $('appList').innerText.includes('demo/page-two')
     && $('appList').innerText.includes('第 2 /'), JSON.stringify(ghPage2));
  click($('ghPrevPage'));
  await sleep(180);
  ok('公开仓库可翻回第 1 页', window.__calls.filter(c => c.fn === 'github_search').pop().page === 1
     && $('appList').innerText.includes('louislam/dockge'));

  $('storeCategory').value = 'Compose 项目';
  $('storeCategory').dispatchEvent(new Event('change'));
  await sleep(180);
  const ghCatCall = window.__calls.filter(c => c.fn === 'github_search').pop();
  ok('切换主题按 topic:docker-compose 重新搜索', ghCatCall.q === 'topic:docker-compose' && ghCatCall.page === 1, JSON.stringify(ghCatCall));
  click($('syncGithubBtn'));
  await sleep(180);
  ok('刷新按钮强制重新搜索公开仓库', window.__calls.filter(c => c.fn === 'github_search').pop().force === true);
  $('storeSearch').value = 'immich';
  $('storeSearch').dispatchEvent(new KeyboardEvent('keydown', {key:'Enter', bubbles:true}));
  await sleep(180);
  const ghTypedCall = window.__calls.filter(c => c.fn === 'github_search').pop();
  ok('搜索框回车按关键词叠加主题搜索全站', ghTypedCall.q.includes('immich') && ghTypedCall.q.includes('topic:docker-compose')
     && ghTypedCall.page === 1, JSON.stringify(ghTypedCall));
  $('storeSearch').value = '';
  $('storeSearch').dispatchEvent(new Event('input'));
  click(document.querySelector('#storeSource .seg-btn[data-src="builtin"]'));
  await sleep(180);
  ok('从公开仓库切回内置精选', $('appDetail').innerText.includes('Jellyfin') && $('syncGithubBtn').textContent === '同步 GitHub 信息'
     && $('storeCategory').value === '全部', $('syncGithubBtn').textContent);

  click(document.querySelector('.tab[data-tab="deploy"]'));
  click($('browseBtn'));
  await sleep(120);
  ok('存储空间弹窗仍可打开', $('dirModal').classList.contains('show') && $('spaceList').innerText.includes('存储空间'));
  ok('存储空间列表项', document.querySelectorAll('.sp-item').length === 1);
  click($('upBtn'));
  await sleep(60);
  click($('closeModalBtn'));
  ok('存储空间弹窗可关闭', !$('dirModal').classList.contains('show'));

  // ---- 自动加速与 AI 修复 ----
  ok('自动加速状态显示最快线路', $('accelHint').textContent.includes('自动加速已启用') && $('accelHint').textContent.includes('docker.1ms.run'), $('accelHint').textContent);
  click($('accelProbeBtn'));
  await sleep(100);
  const accelCalls = window.__calls.filter(c => c.fn === 'accel_status');
  ok('重新测速强制刷新线路', accelCalls.length >= 2 && accelCalls[accelCalls.length - 1].force === true, JSON.stringify(accelCalls));
  ok('AI 面板默认读取配置', $('aiBase').value === 'https://api.deepseek.com/v1' && $('aiModel').value === 'deepseek-chat' && $('aiAutoFix').checked === true);
  $('aiBase').value = 'https://api.example.com/v1';
  $('aiModel').value = 'demo-model';
  $('aiKey').value = 'sk-test-key-1234';
  click($('aiSaveBtn'));
  await sleep(100);
  const saveCall = window.__calls.find(c => c.fn === 'ai_config_save');
  ok('保存 AI 设置传参正确', !!saveCall && saveCall.cfg.base_url === 'https://api.example.com/v1' && saveCall.cfg.model === 'demo-model'
     && saveCall.cfg.api_key === 'sk-test-key-1234' && saveCall.cfg.auto_fix === true, JSON.stringify(saveCall));
  ok('保存后 Key 不回显且提示已保存', $('aiKey').value === '' && $('aiKey').placeholder.includes('已保存'), $('aiKey').placeholder);
  ok('AI 状态显示已启用', $('aiState').textContent.includes('AI 修复已启用') && $('aiState').textContent.includes('demo-model'), $('aiState').textContent);
  click($('aiTestBtn'));
  await sleep(100);
  ok('测试 AI 连接成功提示', $('aiState').textContent.includes('AI 接口可用') && $('aiState').textContent.includes('88'), $('aiState').textContent);
  $('aiCompose').value = 'services:\n  web:\n    image: nginx:latest\n    ports:\n      - "8080:80"\n';
  click($('aiFixBtn'));
  await sleep(150);
  const fixCall = window.__calls.find(c => c.fn === 'ai_fix_compose');
  ok('AI 修复调用携带 Compose 与连接信息', !!fixCall && fixCall.text.includes('nginx:latest') && fixCall.host === '192.168.2.199'
     && fixCall.port === 10000 && fixCall.user === 'nas' && fixCall.hasPwd === true,
     JSON.stringify(fixCall && {host: fixCall.host, port: fixCall.port, user: fixCall.user}));
  ok('AI 修复结果展示修复后 Compose 与构建镜像', !$('aiResult').hidden && $('aiResult').innerText.includes('nginx:stable')
     && $('aiResult').innerText.includes('nasbuild/demo-web:local') && $('aiResult').innerText.includes('AI 已参与'),
     $('aiResult').innerText.slice(0, 120));

  // ---- Docker Hub 商店 ----
  click(document.querySelector('.tab[data-tab="hub"]'));
  await sleep(160);
  ok('切换到 Docker Hub 商店', $('tabHub').hidden === false && $('tabDeploy').hidden === true && $('tabStore').hidden === true);
  ok('Docker Hub 加速线路提示', $('hubAccelHint').textContent.includes('Docker Hub 自动加速') && $('hubAccelHint').textContent.includes('docker.1ms.run'), $('hubAccelHint').textContent);
  const catCall1 = window.__calls.filter(c => c.fn === 'hub_catalog_page')[0];
  ok('进入商店即自动加载全部镜像目录（无需登录）', !!catCall1 && catCall1.page === 1
     && window.__calls.some(c => c.fn === 'hub_catalog'), JSON.stringify(catCall1));
  ok('商店列表展示已勾选仓库里的镜像目录', document.querySelectorAll('#hubList .app-card').length === 3
     && $('hubList').innerText.includes('alist') && $('hubList').innerText.includes('vaultwarden/server')
     && $('hubList').innerText.includes('uptime-kuma')
     && document.querySelectorAll('#hubList .hub-search-tag').length === 3
     && document.querySelector('#hubList .hub-search-tag').textContent === '镜像目录',
     document.querySelectorAll('#hubList .app-card').length);
  ok('镜像目录标注来源与镜像总数', $('hubCount').textContent.includes('镜像目录')
     && $('hubCount').textContent.includes('来源 1ms.run') && $('hubCount').textContent.includes('共 7 个镜像')
     && $('hubCount').textContent.includes('已显示 3 个') && $('hubCount').textContent.includes('第 1 页'),
     $('hubCount').textContent);
  ok('镜像目录底部提供加载下一页', !$('hubMoreBar').hidden && !!$('hubDirMoreBtn')
     && $('hubMoreBar').innerText.includes('已显示 3 / 共 7 个镜像'), $('hubMoreBar').innerText);
  ok('默认选中镜像目录首个镜像并展示介绍', $('hubDetail').innerText.includes('alist')
     && $('hubDetail').innerText.includes('文件列表程序'), $('hubDetail').innerText.slice(0, 120));
  ok('镜像地址勾选界面默认隐藏', $('mirrorBox').hidden === true && $('mirrorToggleBtn').hidden === false
     && $('mirrorToggleBtn').textContent === '镜像仓库设置');
  click($('mirrorToggleBtn'));
  ok('点击镜像仓库设置可临时展开勾选界面', $('mirrorBox').hidden === false && $('mirrorToggleBtn').textContent === '收起镜像仓库设置');
  click($('mirrorToggleBtn'));
  ok('再次点击镜像仓库设置重新隐藏', $('mirrorBox').hidden === true && $('mirrorToggleBtn').textContent === '镜像仓库设置');
  ok('国内镜像仓库地址面板已加载', window.__calls.some(c => c.fn === 'hub_mirrors')
     && document.querySelectorAll('#mirrorList .mirror-item').length === 5, document.querySelectorAll('#mirrorList .mirror-item').length);
  ok('镜像仓库面板标注可用数量与最快线路', $('mirrorSummary').textContent.includes('3 个可正常拉取')
     && $('mirrorSummary').textContent.includes('docker.1ms.run') && $('mirrorList').innerText.includes('可拉取'),
     $('mirrorSummary').textContent);
  ok('镜像仓库面板展示全部地址与不可用原因', $('mirrorList').innerText.includes('https://docker.1ms.run')
     && $('mirrorList').innerText.includes('https://docker.nju.edu.cn') && $('mirrorList').innerText.includes('HTTP 403')
     && $('mirrorList').innerText.includes('https://dockerproxy.net') && $('mirrorList').innerText.includes('不可达'));
  ok('可用镜像仓库排在前面、不可用按钮置灰', document.querySelector('#mirrorList .mirror-item').dataset.mirrorItem === 'docker.1ms.run'
     && document.querySelectorAll('#mirrorList [data-mirror-use]')[0].dataset.mirrorUse === 'docker.1ms.run'
     && document.querySelector('#mirrorList [data-mirror-use="docker.nju.edu.cn"]').disabled === true
     && document.querySelector('#mirrorList [data-mirror-use="dockerproxy.net"]').disabled === true);
  ok('镜像仓库面板支持多选勾选（默认勾选 3 个可用仓库）',
     document.querySelectorAll('#mirrorList [data-mirror-check]').length === 5
     && document.querySelectorAll('#mirrorList [data-mirror-check]:checked').length === 3
     && document.querySelector('#mirrorList [data-mirror-check="docker.nju.edu.cn"]').disabled === true
     && $('mirrorSummary').textContent.includes('已勾选 3 个仓库'),
     $('mirrorSummary').textContent);
  const daoCk = document.querySelector('#mirrorList [data-mirror-check="docker.m.daocloud.io"]');
  daoCk.checked = false;
  daoCk.dispatchEvent(new Event('change', {bubbles: true}));
  await sleep(120);
  const uncheckCall = window.__calls.filter(c => c.fn === 'hub_set_enabled_mirrors').pop();
  ok('取消勾选后保存启用列表（不含被取消仓库）', !!uncheckCall
     && uncheckCall.hosts.length === 2 && !uncheckCall.hosts.includes('docker.m.daocloud.io')
     && uncheckCall.hosts.includes('docker.1ms.run'), JSON.stringify(uncheckCall));
  ok('取消勾选后摘要与拉取线路下拉同步更新', $('mirrorSummary').textContent.includes('已勾选 2 个仓库')
     && $('hubMirror').options.length === 3, $('hubMirror').options.length);
  click($('mirrorClearBtn'));
  await sleep(160);
  ok('取消勾选全部镜像仓库后仍可直接浏览全部镜像目录', $('mirrorSummary').textContent.includes('已勾选 0 个仓库')
     && $('status').innerText.includes('已取消勾选全部镜像仓库')
     && document.querySelectorAll('#hubList .app-card').length === 3
     && $('hubCount').textContent.includes('镜像目录'), $('status').innerText.slice(0, 90) + ' | ' + $('hubCount').textContent);
  click($('mirrorSelectAllBtn'));
  await sleep(120);
  const allCall = window.__calls.filter(c => c.fn === 'hub_set_enabled_mirrors').pop();
  ok('勾选全部可用恢复 3 个镜像仓库', !!allCall && allCall.hosts.length === 3
     && document.querySelectorAll('#mirrorList [data-mirror-check]:checked').length === 3
     && $('mirrorSummary').textContent.includes('已勾选 3 个仓库'), JSON.stringify(allCall));
  await sleep(120);
  ok('调整镜像仓库勾选后自动按新勾选刷新镜像目录', window.__calls.filter(c => c.fn === 'hub_catalog_page').length >= 4
     && document.querySelectorAll('#hubList .app-card').length === 3
     && $('hubCount').textContent.includes('镜像目录'), window.__calls.filter(c => c.fn === 'hub_catalog_page').length);

  // ---- Docker Hub 账号登录（获取仓库 Token）----
  ok('仓库账号登录为可选项并收在镜像仓库设置面板内', $('mirrorBox').contains($('hubAuthBar'))
     && !$('hubLoginBtn').hidden && $('hubLogoutBtn').hidden && $('hubAuthChip').hidden
     && $('hubAuthState').textContent.includes('无需登录') && $('hubAuthState').textContent.includes('仓库 Token'),
     $('hubAuthState').textContent);
  click($('hubLoginBtn'));
  await sleep(120);
  ok('登录弹窗打开并列出两种登录方式', $('hubLoginModal').classList.contains('show')
     && $('hubLoginProvider').options.length === 2 && $('hubLoginProviderHint').textContent.includes('Docker 密钥'));
  $('hubLoginProvider').value = 'dockerhub';
  $('hubLoginProvider').dispatchEvent(new Event('change'));
  ok('切换 Docker Hub 官方登录方式提示对应说明', $('hubLoginSecretLabel').textContent.includes('PAT')
     && $('hubLoginProviderHint').textContent.includes('PAT'));
  $('hubLoginProvider').value = 'mirror';
  $('hubLoginProvider').dispatchEvent(new Event('change'));
  click($('hubLoginSubmitBtn'));
  await sleep(60);
  ok('未填写账号密码时提示必填', $('hubLoginState').textContent.includes('请填写用户名'));
  $('hubLoginUser').value = 'alice';
  $('hubLoginSecret').value = 'bad-secret';
  click($('hubLoginSubmitBtn'));
  await sleep(120);
  ok('凭据错误时弹窗保持打开并显示错误原因', $('hubLoginModal').classList.contains('show')
     && $('hubLoginState').textContent.includes('不正确'), $('hubLoginState').textContent);
  $('hubLoginSecret').value = 'nas-docker-key-123456';
  click($('hubLoginSubmitBtn'));
  await sleep(150);
  const loginCall = window.__calls.filter(c => c.fn === 'hub_login').pop();
  ok('登录请求携带登录方式与用户名且不泄露密钥日志', !!loginCall && loginCall.provider === 'mirror'
     && loginCall.username === 'alice' && loginCall.hasSecret === true, JSON.stringify(loginCall));
  ok('登录成功后显示账号与仓库 Token 状态', !$('hubAuthChip').hidden
     && $('hubAuthChip').textContent.includes('毫秒镜像：alice')
     && $('hubAuthChip').textContent.includes('Token 有效')
     && $('hubAuthState').textContent.includes('1500') === false
     && $('hubAuthState').textContent.includes('分钟内有效'), $('hubAuthChip').textContent + ' | ' + $('hubAuthState').textContent);
  ok('登录成功后隐藏登录按钮并显示退出登录', $('hubLoginBtn').hidden && !$('hubLogoutBtn').hidden
     && !$('hubLoginModal').classList.contains('show'));
  click($('hubLogoutBtn'));
  await sleep(120);
  ok('退出登录后恢复未登录状态', !$('hubLoginBtn').hidden && $('hubLogoutBtn').hidden && $('hubAuthChip').hidden
     && window.__calls.some(c => c.fn === 'hub_logout'));

  ok('详情页提供拉取线路下拉且默认为官方', $('hubMirror') && $('hubMirror').value === ''
     && $('hubMirror').options.length === 4, $('hubMirror') ? $('hubMirror').options.length : -1);
  await sleep(150);
  ok('镜像目录条目选中后读取实时标签', $('hubTag').options.length === 2
     && [...$('hubTag').options].some(o => o.value === 'stable'), $('hubTag').options.length);
  ok('实时标签提示文案', $('hubTagHint').textContent.includes('已读取 2 个实时标签'), $('hubTagHint').textContent);

  $('hubCategory').value = '数据库';
  $('hubCategory').dispatchEvent(new Event('change'));
  ok('Docker Hub 分类筛选=数据库 6 项', document.querySelectorAll('#hubList .app-card').length === 6, document.querySelectorAll('#hubList .app-card').length);
  $('hubCategory').value = '全部';
  $('hubCategory').dispatchEvent(new Event('change'));

  $('hubSearch').value = 'redis';
  $('hubSearch').dispatchEvent(new Event('input'));
  ok('Docker Hub 搜索过滤 redis=1 项', document.querySelectorAll('#hubList .app-card').length === 1, document.querySelectorAll('#hubList .app-card').length);
  click(document.querySelector('#hubList .app-card'));
  await sleep(150);
  ok('Redis 详情显示端口 6379 与缓存介绍', $('hubDetail').innerText.includes('6379') && $('hubDetail').innerText.includes('内存'));
  $('hubHostPort').value = '16379';
  $('hubTag').value = '7.4-alpine';
  $('hubTag').dispatchEvent(new Event('change', {bubbles: true}));
  ok('切换镜像标签同步当前镜像', $('hubImageLabel').textContent === 'redis:7.4-alpine', $('hubImageLabel').textContent);
  click(document.querySelector('#mirrorList [data-mirror-use="docker.1ms.run"]'));
  await sleep(60);
  ok('设为拉取线路后镜像名带仓库前缀', $('hubMirror').value === 'docker.1ms.run'
     && $('hubImageLabel').textContent === 'docker.1ms.run/library/redis:7.4-alpine', $('hubImageLabel').textContent);
  ok('设为拉取线路后卡片高亮且状态提示', document.querySelector('#mirrorList .mirror-item').classList.contains('active')
     && document.querySelector('#mirrorList [data-mirror-use="docker.1ms.run"]').textContent.includes('当前拉取线路')
     && $('status').innerText.includes('docker.1ms.run'), $('status').innerText);
  click($('hubPreviewBtn'));
  await sleep(100);
  ok('Docker Hub Compose 预览含自定义端口与镜像', $('hubPreview').innerText.includes('16379:6379') && $('hubPreview').innerText.includes('redis:7.4-alpine'), $('hubPreview').innerText.slice(0, 120));
  ok('Compose 预览使用所选镜像仓库前缀', $('hubPreview').innerText.includes('image: docker.1ms.run/library/redis:7.4-alpine'), $('hubPreview').innerText.slice(0, 160));
  click($('hubPreviewBtn'));
  ok('Docker Hub 预览可收起', $('hubPreview').hidden === true);

  $('hubSearch').value = '';
  $('hubSearch').dispatchEvent(new Event('input'));
  click($('hubInstallBtn'));
  await sleep(150);
  ok('Docker Hub 一键安装后切到日志页', $('tabDeploy').hidden === false && $('tabHub').hidden === true);
  const hubCall = window.__calls.find(c => c.fn === 'hub_install');
  ok('Docker Hub 安装参数正确', !!hubCall
     && hubCall.args[4] === '/tmp/zfsv3/nvme11/18688850462/data/nas-file-tool-compose'
     && hubCall.args[5].image === 'redis:7.4-alpine'
     && hubCall.args[5].host_port === '16379'
     && hubCall.args[5].container_port === '6379'
     && hubCall.args[5].readiness === 'tcp'
     && hubCall.args[5].volumes_text.includes('./data:/data'),
     JSON.stringify(hubCall && hubCall.args[5]));
  ok('Docker Hub 安装参数携带所选镜像仓库前缀', !!hubCall && hubCall.args[5].mirror === 'docker.1ms.run',
     JSON.stringify(hubCall && hubCall.args[5] && hubCall.args[5].mirror));

  click(document.querySelector('.tab[data-tab="hub"]'));
  $('hubSearch').value = 'bitnami/redis:latest';
  click($('hubResolveBtn'));
  await sleep(200);
  ok('按镜像名读取后详情正确', $('hubDetail').innerText.includes('bitnami/redis') && $('hubDetail').innerText.includes('Bitnami Redis'));
  ok('按镜像名读取自动识别端口与数据卷', $('hubContainerPort').value === '6379' && $('hubVolumes').value.includes('/bitnami/redis/data'), $('hubVolumes').value);
  ok('按镜像名读取后分类为镜像直装', (document.querySelector('#hubList .app-card.active .cat') || {}).textContent === '镜像直装');
  ok('新选镜像继承已选拉取线路', $('hubMirror').value === 'docker.1ms.run'
     && $('hubImageLabel').textContent === 'docker.1ms.run/bitnami/redis:latest', $('hubImageLabel').textContent);
  $('hubMirror').value = '';
  $('hubMirror').dispatchEvent(new Event('change', {bubbles: true}));
  await sleep(40);
  ok('拉取线路可切回 Docker Hub 官方', $('hubMirror').value === '' && $('hubImageLabel').textContent === 'bitnami/redis:latest'
     && $('status').innerText.includes('官方'), $('hubImageLabel').textContent + ' | ' + $('status').innerText);

  const mirrorCallsBefore = window.__calls.filter(c => c.fn === 'hub_mirrors').length;
  click($('mirrorRefreshBtn'));
  await sleep(80);
  const mirrorCalls = window.__calls.filter(c => c.fn === 'hub_mirrors');
  ok('重新测速调用镜像仓库探测（force）', mirrorCalls.length === mirrorCallsBefore + 1 && mirrorCalls.pop().force === true
     && $('mirrorRefreshBtn').disabled === false, mirrorCalls.length);
  click($('mirrorCopyAllBtn'));
  await sleep(60);
  ok('复制全部镜像仓库地址给出反馈', $('status').innerText.includes('复制'), $('status').innerText);
  click($('mirrorCopyJsonBtn'));
  await sleep(60);
  ok('复制 daemon.json 给出反馈', $('status').innerText.includes('复制'), $('status').innerText);
  click(document.querySelector('#mirrorList .mirror-item .mi-url'));
  await sleep(60);
  ok('点击镜像仓库地址即可复制', $('status').innerText.includes('复制'), $('status').innerText);

  $('hubSearch').value = 'offline-test';
  click($('hubOnlineBtn'));
  await sleep(150);
  ok('在线搜索不可达时给出明确提示', $('status').innerText.includes('无法访问镜像搜索服务') && $('hubOnlineBtn').disabled === false, $('status').innerText);
  $('hubSearch').value = 'plex';
  click($('hubOnlineBtn'));
  await sleep(150);
  ok('在线搜索成功追加结果到列表', document.querySelectorAll('#hubList .app-card').length === 2, document.querySelectorAll('#hubList .app-card').length);
  ok('在线搜索结果展示拉取数', $('hubList').innerText.includes('亿') || $('hubList').innerText.includes('万'));
  const searchCall1 = window.__calls.filter(c => c.fn === 'hub_search').pop();
  ok('全量镜像搜索请求第 1 页并显示总数与已显示数量', searchCall1.page === 1
     && $('hubCount').textContent.includes('共 57 个结果') && $('hubCount').textContent.includes('已显示 2 个')
     && $('hubCount').textContent.includes('1ms.run'), $('hubCount').textContent);
  ok('全量镜像搜索结果显示「加载下一页」', !$('hubMoreBar').hidden && !!$('hubMoreBtn')
     && $('hubMoreBar').innerText.includes('已显示 2 / 共 57 个镜像'), $('hubMoreBar').innerText);
  click($('hubMoreBtn'));
  await sleep(160);
  const searchCall2 = window.__calls.filter(c => c.fn === 'hub_search').pop();
  ok('点击加载下一页请求第 2 页并追加去重结果', searchCall2.page === 2 && searchCall2.q === 'plex'
     && document.querySelectorAll('#hubList .app-card').length === 4
     && $('hubCount').textContent.includes('已显示 4 个') && $('hubMoreBar').innerText.includes('第 3 页'),
     $('hubCount').textContent);

  $('hubSearch').value = 'libtest/demo:1.0';
  click($('hubOnlineBtn'));
  await sleep(160);
  ok('Docker Hub 官方搜索不可达时回退为镜像加速站直读', $('status').innerText.includes('镜像加速站直接读取')
     && $('hubList').innerText.includes('libtest/demo'), $('status').innerText);
  const mirrorCard = document.querySelector('#hubList .app-card');
  ok('回退结果保留镜像元数据端口', !!mirrorCard && $('hubList').innerText.includes('8080'), $('hubList').innerText.slice(0, 120));

  // ---- 镜像目录翻页（已勾选仓库里的镜像目录）----
  $('hubSearch').value = '';
  $('hubSearch').dispatchEvent(new Event('input'));
  await sleep(80);
  ok('清空搜索后回到镜像目录并保留当前选中条目', document.querySelectorAll('#hubList .app-card').length === 4
     && document.querySelector('#hubList .app-card').classList.contains('active')
     && $('hubCount').textContent.includes('镜像目录') && $('hubCount').textContent.includes('已显示 3 个'),
     document.querySelectorAll('#hubList .app-card').length + ' | ' + $('hubCount').textContent);
  const catBefore = window.__calls.filter(c => c.fn === 'hub_catalog_page').length;
  click($('hubDirMoreBtn'));
  await sleep(160);
  const catCall2 = window.__calls.filter(c => c.fn === 'hub_catalog_page').pop();
  ok('加载镜像目录下一页请求第 2 页', window.__calls.filter(c => c.fn === 'hub_catalog_page').length === catBefore + 1
     && catCall2.page === 2, JSON.stringify(catCall2));
  ok('镜像目录第 2 页追加到列表并更新计数', document.querySelectorAll('#hubList .app-card').length === 7
     && $('hubList').innerText.includes('jc21/nginx-proxy-manager') && $('hubList').innerText.includes('immich-app/immich')
     && $('hubCount').textContent.includes('已显示 6 个') && $('hubCount').textContent.includes('第 2 页')
     && $('hubMoreBar').innerText.includes('第 3 页'), $('hubCount').textContent);
  click($('hubDirMoreBtn'));
  await sleep(160);
  ok('镜像目录加载完最后一页后隐藏加载更多', document.querySelectorAll('#hubList .app-card').length === 8
     && $('hubList').innerText.includes('nextcloud') && $('hubList').innerText.includes('alist')
     && $('hubCount').textContent.includes('已显示 7 个') && $('hubMoreBar').hidden === true,
     document.querySelectorAll('#hubList .app-card').length + ' | ' + $('hubCount').textContent);

  // ---- 镜像目录兜底：后端无响应/报错时不卡在「正在加载…」，始终保留内置精选 ----
  Hub.dir = null;
  window.__catTimeoutMs = 160;
  window.__catalogHang = true;
  await Hub.loadCatalog(false, false);
  ok('镜像目录后端无响应时按超时结束加载', Hub.dirLoading === false && $('status').innerText.includes('加载全部镜像目录失败')
     && $('status').innerText.includes('超时'), $('status').innerText);
  ok('超时后展示内置精选镜像而不是空列表或加载中', document.querySelectorAll('#hubList .app-card').length >= 16
     && $('hubList').innerText.includes('Nginx') && $('hubCount').textContent.includes('内置精选 16 个')
     && !$('hubCount').textContent.includes('正在加载'), $('hubCount').textContent);
  window.__catalogHang = false;
  window.__catalogFail = '1ms.run 全量镜像目录：timed out';
  await Hub.loadCatalog(false, false);
  ok('目录服务报错时提示原因并保留内置精选', Hub.dirLoading === false && $('status').innerText.includes('1ms.run 全量镜像目录')
     && $('hubCount').textContent.includes('全部镜像目录暂不可用') && document.querySelectorAll('#hubList .app-card').length >= 16,
     $('hubCount').textContent);
  window.__catalogFail = '';
  window.__catTimeoutMs = 0;
  await Hub.loadCatalog(false, true);
  ok('镜像目录恢复后重新展示全部镜像目录', document.querySelectorAll('#hubList .app-card').length === 4
     && $('hubList').innerText.includes('alist') && $('hubCount').textContent.includes('镜像目录'),
     document.querySelectorAll('#hubList .app-card').length + ' | ' + $('hubCount').textContent);

  // ---- 全量镜像列表自动加载：打开 Docker Hub 商店后自动枚举第三方镜像仓库全部镜像并切到本机索引 ----
  const mkIdx = (id, repo, desc, official, pulls, stars) => ({id, name: repo, repo, image: repo, tag: 'latest',
    category: '镜像目录', port: 0, ports: [], volumes: [], env: {TZ: 'Asia/Shanghai'}, tagline: desc, intro: desc,
    highlights: [], official, pulls, stars, updated: '2026-12-01', readiness: 'tcp', builtin: false, source: 'mirror_catalog'});
  window.__idxRows = [
    mkIdx('hubs-nginx', 'nginx', 'Official Nginx web server', true, 20000000000, 20000),
    mkIdx('hubs-redis', 'redis', 'Official Redis', true, 12000000000, 12000),
    mkIdx('hubs-linuxserver-plex', 'linuxserver/plex', 'Plex Media Server 家庭影音服务器', false, 500000000, 9000),
    mkIdx('hubs-nextcloud-idx', 'nextcloud', '自托管网盘与协作平台（全量索引）', true, 190000, 7000),
  ];
  window.__idxPollMs = 30;
  window.__idxState = {ok: true, ready: false, syncing: true, stale: false, phase: 'enum', loaded: 12300,
    total: 205954, percent: 6, count: 0, updated_at: '', hosts: []};
  const syncCallsBefore = window.__calls.filter(c => c.fn === 'hub_catalog_sync').length;
  await Hub.startFullSync();
  await sleep(40);
  ok('同步进行中在计数行显示自动加载进度', $('hubCount').textContent.includes('正在自动加载全部镜像列表')
     && $('hubCount').textContent.includes('12,300') && $('hubCount').textContent.includes('205,954')
     && $('hubCount').textContent.includes('6%'), $('hubCount').textContent);
  ok('无需用户点击即自动发起全量镜像同步', window.__calls.filter(c => c.fn === 'hub_catalog_sync').length > syncCallsBefore,
     window.__calls.filter(c => c.fn === 'hub_catalog_sync').length + ' | ' + syncCallsBefore);
  ok('同步进行中界面仍可浏览（保留当前目录列表）', document.querySelectorAll('#hubList .app-card').length >= 1,
     document.querySelectorAll('#hubList .app-card').length);

  window.__idxState = {ok: true, ready: true, syncing: false, stale: false, phase: 'done', loaded: 205954,
    total: 205954, percent: 100, count: 205954, updated_at: '2026-12-25 00:30', hosts: ['docker.1ms.run']};
  await sleep(280);
  ok('全量索引就绪后自动切换为全部镜像列表', !!(Hub.idx && Hub.idx.ready) && $('hubCount').textContent.includes('全部镜像列表')
     && $('hubCount').textContent.includes('共 4 个镜像') && $('hubCount').textContent.includes('docker.1ms.run')
     && $('hubCount').textContent.includes('免登录') && $('hubCount').textContent.includes('已显示 4 个')
     && $('hubCount').textContent.includes('索引更新于 2026-12-25 00:30'), $('hubCount').textContent);
  ok('全部镜像列表直接展示本机索引里的镜像（无需再点加载下一页）', Hub.idx.items.length === 4
     && $('hubList').innerText.includes('linuxserver/plex') && $('hubList').innerText.includes('nginx')
     && $('hubList').innerText.includes('Official Redis'),
     Hub.idx.items.length + ' | ' + $('hubList').innerText.slice(0, 60));
  ok('自动切换后不再显示「正在加载」或空列表', !$('hubCount').textContent.includes('正在加载')
     && !$('hubList').innerText.includes('没有匹配的镜像'), $('hubCount').textContent);

  // 搜索框直接筛选本机全量索引
  $('hubSearch').value = 'plex';
  $('hubSearch').dispatchEvent(new Event('input'));
  await sleep(340);
  ok('搜索框在本机全量索引里筛选全部镜像', window.__calls.some(c => c.fn === 'hub_catalog_query' && c.q === 'plex' && c.page === 1)
     && Hub.idx.items.length === 1 && Hub.idx.total === 1 && $('hubList').innerText.includes('linuxserver/plex')
     && $('hubCount').textContent.includes('筛选「plex」') && $('hubCount').textContent.includes('共 1 个匹配镜像'),
     $('hubCount').textContent);
  $('hubSearch').value = '';
  $('hubSearch').dispatchEvent(new Event('input'));
  await sleep(340);
  ok('清空搜索框恢复显示全部镜像列表', Hub.idx.query === '' && Hub.idx.total === 4
     && $('hubCount').textContent.includes('全部镜像列表：共 4 个镜像'), $('hubCount').textContent);

  // 全部镜像 60 个一页：加载下一页从本机索引追加
  const many = [];
  for (let i = 0; i < 70; i++) many.push(mkIdx('hubs-fill-' + i, 'fill/demo-' + i, '填充镜像 ' + i, false, 100 - i, 1));
  window.__idxRows = many;
  await Hub.loadIndexPage(1, true);
  ok('全部镜像列表按 60 个一页展示并提供加载下一页', Hub.idx.items.length >= 60 && Hub.idx.total === 70
     && window.__calls.some(c => c.fn === 'hub_catalog_query' && c.page === 1 && c.size === 60),
     Hub.idx.items.length + ' | ' + Hub.idx.total);
  await Hub.loadIndexPage(2, true);
  await sleep(60);
  ok('加载下一页从本机索引追加剩余镜像', Hub.idx.items.length === 70 && Hub.idx.page === 2 && Hub.idx.hasMore === false
     && $('hubMoreBar').hidden === true, Hub.idx.items.length + ' | ' + Hub.idx.page + ' | ' + $('hubMoreBar').hidden);

  // 自动加载失败：给出原因、保留可浏览目录，不再卡加载
  window.__idxRows = null;
  Hub.idx = null;
  Hub.sync = null;
  window.__idxState = {ok: true, ready: false, syncing: false, stale: false, phase: 'idle', loaded: 0, total: 0,
    percent: 0, count: 0, updated_at: '', hosts: []};
  window.__idxSyncFail = '无法连接镜像仓库读取镜像目录';
  await Hub.startFullSync();
  await sleep(60);
  ok('自动加载全部镜像失败时给出原因并保持可浏览', Hub.idx === null
     && $('hubCount').textContent.includes('自动加载全部镜像列表失败')
     && $('hubCount').textContent.includes('无法连接镜像仓库读取镜像目录'), $('hubCount').textContent);
  window.__idxSyncFail = '';

  // 再次打开 Docker Hub 标签页会自动重试
  const stCallsBefore = window.__calls.filter(c => c.fn === 'hub_catalog_state').length;
  click(document.querySelector('.tab[data-tab="hub"]'));
  await sleep(80);
  ok('打开 Docker Hub 标签页自动检查并补发全量镜像加载', window.__calls.filter(c => c.fn === 'hub_catalog_state').length > stCallsBefore
     && window.__calls.filter(c => c.fn === 'hub_catalog_sync').length >= 2,
     window.__calls.filter(c => c.fn === 'hub_catalog_state').length);

  // ---- GitHub Token 设置 ----
  ok('GitHub Token 默认提示未配置', $('ghTokenState').textContent.includes('未配置'), $('ghTokenState').textContent);
  $('ghTokenInput').value = 'ghp_bad_token_000000000000';
  click($('ghTokenSaveBtn'));
  await sleep(120);
  ok('无效 Token 提示 401 且输入保留', $('ghTokenState').textContent.includes('401') && $('ghTokenInput').value === 'ghp_bad_token_000000000000',
     $('ghTokenState').textContent);
  const badTok = window.__calls.filter(c => c.fn === 'github_token_save').pop();
  ok('Token 保存调用携带完整输入', !!badTok && badTok.token === 'ghp_bad_token_000000000000', JSON.stringify(badTok));
  $('ghTokenInput').value = 'ghp_good_token_1234567890abcdef';
  click($('ghTokenSaveBtn'));
  await sleep(180);
  ok('有效 Token 保存后显示脱敏状态并清空输入', $('ghTokenState').textContent.includes('ghp_…test') && $('ghTokenInput').value === '',
     $('ghTokenState').textContent);
  ok('Token 保存成功后自动触发重新同步', window.__calls.filter(c => c.fn === 'store_sync').length >= 3,
     window.__calls.filter(c => c.fn === 'store_sync').length);
  click($('ghTokenClearBtn'));
  await sleep(120);
  ok('清除 Token 后恢复匿名提示', $('ghTokenState').textContent.includes('未配置'), $('ghTokenState').textContent);

  // ---- GitHub OAuth 授权登录 ----
  ok('顶部显示 GitHub 授权登录入口', !$('ghOauthLoginBtn').hidden && $('ghOauthLogoutBtn').hidden && $('ghOauthState').textContent.includes('5000 次/小时'), $('ghOauthState').textContent);
  click($('ghOauthLoginBtn'));
  await sleep(160);
  ok('授权弹窗打开并展示 3 步说明', $('ghOauthModal').classList.contains('show') && $('ghOauthModal').innerText.includes('Enable Device Flow'));
  ok('检测到 hosts 屏蔽并显示一键解除按钮', !$('ghOauthBlocked').hidden && !$('ghOauthUnblockBtn').hidden && $('ghOauthBlockedText').textContent.includes('127.0.0.1'), $('ghOauthBlockedText').textContent);
  ok('hosts 屏蔽提示说明会自动用加速通道打开授权页', $('ghOauthBlockedText').textContent.includes('加速通道') && $('ghOauthBlockedText').textContent.includes('无需改 hosts'), $('ghOauthBlockedText').textContent);
  ok('hosts 屏蔽时授权页按钮改名为加速窗口', $('ghOauthOpenVerifyBtn').textContent.includes('加速窗口'), $('ghOauthOpenVerifyBtn').textContent);
  click($('ghOauthUnblockBtn'));
  await sleep(160);
  ok('一键解除 hosts 后提示已解除', $('ghOauthBlocked').classList.contains('ok') && $('ghOauthBlockedText').textContent.includes('已解除'), $('ghOauthBlockedText').textContent);
  ok('解除 hosts 调用后端接口', window.__calls.some(c => c.fn === 'github_unblock_hosts'));
  click($('ghOauthCreateAppBtn'));
  ok('打开创建 OAuth App 页面', window.__calls.some(c => c.fn === 'github_oauth_open_create_app'));
  $('ghOauthClientInput').value = 'abc';
  click($('ghOauthStartBtn'));
  await sleep(80);
  ok('Client ID 不合法时给出格式提示', $('ghOauthClientHint').textContent.includes('格式不正确'), $('ghOauthClientHint').textContent);
  $('ghOauthClientInput').value = 'Iv1.0a1b2c3d4e5f6071';
  click($('ghOauthStartBtn'));
  await sleep(200);
  ok('获取授权码后显示一次性授权码', !$('ghOauthStepCode').hidden && $('ghOauthCode').textContent === 'ABCD-1234', $('ghOauthCode').textContent);
  ok('自动打开 GitHub 授权页面', window.__calls.some(c => c.fn === 'github_oauth_open_verify'));
  ok('显示加速窗口打开结果提示', $('ghOauthVerifyHint').textContent.includes('内置加速通道') && $('ghOauthVerifyHint').textContent.includes('独立浏览器窗口'), $('ghOauthVerifyHint').textContent);
  ok('开始轮询授权结果', window.__calls.some(c => c.fn === 'github_oauth_poll'));
  click($('ghOauthOpenVerifyBtn'));
  ok('可手动再次打开授权页面', window.__calls.filter(c => c.fn === 'github_oauth_open_verify').length >= 2);
  await sleep(2500);
  ok('授权成功后显示已登录完成页', !$('ghOauthStepDone').hidden && $('ghOauthDoneMsg').textContent.includes('alice'), $('ghOauthDoneMsg').textContent);
  ok('完成页说明访问令牌已自动保存到本机', $('ghOauthDoneMsg').textContent.includes('访问令牌已自动保存')
     && $('ghOauthDoneMsg').textContent.includes('gho_…test'), $('ghOauthDoneMsg').textContent);
  ok('顶部显示已登录 GitHub 账号', !$('ghOauthUser').hidden && $('ghOauthUser').textContent.includes('alice') && !$('ghOauthLogoutBtn').hidden && $('ghOauthLoginBtn').hidden, $('ghOauthUser').textContent);
  ok('登录后隐藏手动的访问令牌输入框与「保存并验证」', $('ghTokenManualRow').hidden === true
     && getComputedStyle($('ghTokenManualRow')).display === 'none', $('ghTokenManualRow').hidden + '|' + getComputedStyle($('ghTokenManualRow')).display);
  ok('登录后显示只读的自动保存令牌状态', $('ghTokenAutoRow').hidden === false
     && $('ghTokenAutoChip').textContent.includes('已自动保存') && $('ghTokenAutoChip').textContent.includes('gho_…test')
     && $('ghTokenAutoState').textContent.includes('通过验证') && $('ghTokenAutoState').textContent.includes('无需手动填写'),
     $('ghTokenAutoChip').textContent + ' | ' + $('ghTokenAutoState').textContent);
  ok('前端登录态记录令牌已验证（后续同步直接携带，无需手动验证）', GhOauth.status && GhOauth.status.mode === 'oauth'
     && GhOauth.status.token_valid === true && GhOauth.status.masked === 'gho_…test',
     JSON.stringify(GhOauth.status && {mode: GhOauth.status.mode, token_valid: GhOauth.status.token_valid, masked: GhOauth.status.masked}));
  ok('登录后内置精选同步使用已保存令牌（无需再验证）', window.__calls.filter(c => c.fn === 'store_sync').length >= 4,
     window.__calls.filter(c => c.fn === 'store_sync').length);
  const syncCount = window.__calls.filter(c => c.fn === 'store_sync').length;
  ok('授权成功后自动重新同步商店', syncCount >= 4, syncCount);
  click($('ghOauthDoneBtn'));
  await sleep(60);
  ok('完成后关闭弹窗', !$('ghOauthModal').classList.contains('show'));
  click($('ghTokenVerifyBtn'));
  await sleep(160);
  ok('可手动重新验证自动保存的令牌', window.__calls.some(c => c.fn === 'github_token_verify')
     && $('ghTokenAutoState').textContent.includes('通过验证'), $('ghTokenAutoState').textContent);
  click($('ghOauthLogoutBtn'));
  await sleep(180);
  ok('退出登录后恢复未登录状态', $('ghOauthUser').hidden && !$('ghOauthLoginBtn').hidden && $('ghOauthLogoutBtn').hidden, $('ghOauthState').textContent);
  ok('退出登录后恢复手动令牌输入行并隐藏自动令牌行', $('ghTokenManualRow').hidden === false
     && $('ghTokenAutoRow').hidden === true, $('ghTokenManualRow').hidden + '|' + $('ghTokenAutoRow').hidden);
  ok('退出登录调用后端接口', window.__calls.some(c => c.fn === 'github_oauth_logout'));
  // 安装包已内置 OAuth App 时：隐藏 3 步创建说明，直接可获取授权码
  window.__oauth.client_id = 'Ov23liBuiltinDemo0001'; window.__oauth.client_id_source = 'builtin';
  click($('ghOauthLoginBtn'));
  await sleep(180);
  ok('内置 OAuth App 时隐藏创建步骤并提示可直接登录', !$('ghOauthBuiltinNote').hidden && $('ghOauthBuiltinNote').textContent.includes('已内置 GitHub OAuth App')
     && $('ghOauthSteps').hidden && $('ghOauthCreateAppRow').hidden && $('ghOauthClientHint').textContent.includes('已内置在安装包中'),
     $('ghOauthBuiltinNote').textContent + ' | ' + $('ghOauthClientHint').textContent);
  click($('closeGhOauthBtn'));
  await sleep(60);
  window.__oauth.client_id = ''; window.__oauth.client_id_source = '';

  ok('无前端运行异常', errors.length === modalErrors, errors.join(' | '));

  return JSON.stringify({assertions: out, calls: window.__calls.map(c => c.fn)});
})()
"""
(OUT / "assert.js").write_text(assert_js, encoding="utf-8")
print("素材已生成：", OUT)
