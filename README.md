# NAS部署助手

[![release](https://img.shields.io/github/v/release/lijunjian2/nas-deploy-assistant?label=release)](https://github.com/lijunjian2/nas-deploy-assistant/releases/latest) [![license](https://img.shields.io/badge/license-MIT-2ea44f)](LICENSE) [![platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078d6)](https://github.com/lijunjian2/nas-deploy-assistant/releases/latest)

> 在 Windows 上把 Docker Compose 项目一键部署到自己的 NAS —— 选中项目、点一下，自动生成 Compose、上传、拉镜像、起容器。

<p align="center">
  <img src="docs/screenshots/demo.gif" alt="演示：部署工具 → GitHub 镜像商店 → Docker Hub 商店" width="820">
</p>

<p align="center">
  <sub>大图：<a href="docs/screenshots/deploy-page.png">部署工具</a> ｜ <a href="docs/screenshots/github-store.png">GitHub 镜像商店</a> ｜ <a href="docs/screenshots/dockerhub-store.png">Docker Hub 商店</a></sub>
</p>

**[⬇ 下载一键安装包](https://github.com/lijunjian2/nas-deploy-assistant/releases/latest)** ｜ **[全部版本](https://github.com/lijunjian2/nas-deploy-assistant/releases)** ｜ [从源码构建](#五从源码运行与打包)

**三步用起来**：装好 → 在「部署工具」页填 NAS 地址、1Panel 面板端口与 API 密钥 → 在商店里选项目点「一键部署」。

**核心能力**

- **三个商店，一个入口**：Docker Hub（免登录浏览公开镜像，本机缓存约一万个热门镜像）、GitHub（内置精选 + 公开仓库主题浏览与搜索）、1Panel 应用商店
- **一键部署**：自动生成 Compose → 上传 NAS → 拉镜像 → 启动容器；Compose 先校验，常见问题自动修复
- **网络不卡**：国内镜像加速站可多选，生成的 Compose 自动带前缀；GitHub 设备码登录把配额从 60 次/小时提到 5000 次/小时，hosts 被屏蔽也能完成授权
- **凭据只存本机**：NAS 地址、面板密钥、仓库账号、GitHub 令牌全部保存在 `%USERPROFILE%\.nas-deploy-assistant`，不上传任何第三方服务器
- **安装也简单**：约 18 MB 一键安装包，可自定义安装目录，写入「应用和功能」卸载列表，安装过程无需联网

---

### 仓库内容

Windows 桌面客户端 + NAS 端 Web 工具（Docker Compose 项目）：在电脑上一键把 Docker 项目部署到自己的 NAS（通过 1Panel 面板），
并内置 **GitHub 商店**、**Docker Hub 商店**、**1Panel 应用商店** 等镜像 / 项目来源。

- 一键安装包：`installer/NAS部署助手-一键安装包.exe`（Windows 64 位，双击安装，可自定义安装目录，创建桌面 / 开始菜单快捷方式并写入「应用和功能」卸载项，安装过程不需要联网）
- 客户端程序：`deploy-client/dist/NAS部署助手.exe`（Windows 64 位，单文件，免安装）
- 客户端源码：`deploy-client/`（Python 3.13 + pywebview + PyInstaller）
- 安装包源码：`installer/`（C# WinForms，`build.ps1` 用系统自带 `csc.exe` 把客户端 exe 作为资源嵌入）
- NAS 端：`app/`、`Dockerfile`、`compose.yaml`、`deploy-code.txt`（NAS 文件整理工具 / 部署模板）

---

## 一、下载与使用

1. **推荐：一键安装包** `installer/NAS部署助手-一键安装包.exe`（Releases 页面同名附件 `NAS-Deploy-Assistant-Setup-v1.0.7.exe`），双击后按向导安装：
   - 默认安装到 `C:\Program Files\NAS部署助手`，可点「浏览...」改到任意文件夹（例如 `D:\NAS部署助手`）；
   - 默认勾选「创建桌面快捷方式」「创建开始菜单快捷方式，并写入“应用和功能”卸载列表」「安装完成后立即运行 NAS部署助手」；
   - 安装过程只释放内置的客户端 exe 并创建快捷方式，**不需要联网**；之后从桌面 / 开始菜单启动，卸载在 Windows「应用和功能」里点「卸载」，或运行安装目录下的 `uninstall.exe`；
   - 支持静默安装：`NAS部署助手-一键安装包.exe /S /DIR="D:\NAS部署助手"`（可选 `/DESKTOP=0`、`/STARTMENU=0`、`/RUN=0`）；静默卸载：`uninstall.exe /S`。

   ![安装界面预览](installer/安装界面预览.png)

2. **免安装单文件**：下载 `deploy-client/dist/NAS部署助手.exe`，或在 Releases 页面下载最新版附件 `NAS-Deploy-Assistant-v1.0.7.exe`（同一文件，GitHub 附件名只保留 ASCII），双击运行。
3. 在「部署」页填写 NAS 地址、1Panel 面板端口与 API 密钥，测试连接。
4. 在「GitHub 商店 / Docker Hub 商店 / 1Panel 应用商店」选择项目，点「一键部署」即可按 Compose 部署到 NAS。

> 安装包与客户端 exe 均未做代码签名，首次运行可能出现 Windows SmartScreen 提示，点「更多信息 → 仍要运行」即可。

> 客户端只在本机读写自己的缓存目录 `%USERPROFILE%\.nas-deploy-assistant`，登录凭据仅保存在本机，不上传到任何服务器。
>
> 界面会等桌面桥接（pywebview 的 `pywebviewready` 事件）就绪后再启动商店、Docker Hub 镜像目录、GitHub 授权状态等模块，各模块独立加载、单独捕获异常；任一初始化异常会显示在窗口底部状态栏（红色）并记录在页面错误列表，不会静默空白；商店分类下拉为空时也会自动补齐并按「全部」显示项目。

## 二、GitHub 登录与公共仓库访问（如何解决匿名 403 / 每分钟限额）

GitHub 匿名 REST API 每个 IP 每小时只有 60 次请求，商店同步、仓库搜索很快就会返回 `403 rate limit`。
登录 GitHub 后配额提升到 **5000 次/小时**，并可在公开仓库搜索、项目详情读取时携带你的账号身份。

客户端采用 **OAuth Device Flow**（设备码授权，不需要 Client Secret，也不会接触你的 GitHub 密码）：

1. 商店页顶部点击「登录 GitHub」→ 弹窗内点击「获取授权码」；
2. 浏览器会自动打开 `github.com/login/device`，把弹窗里的一次性授权码粘贴进去并点 Authorize；
3. 客户端每 2 秒自动轮询，授权成功后**立即自动获取访问令牌（scope 仅 `read:user`）并保存到用户本机**（`%USERPROFILE%\.nas-deploy-assistant\github_token.txt`，权限 600，另有 `github_token_meta.json` 记录来源与保存时间）；保存不再依赖一次在线校验（校验超时也不会丢令牌），随后自动验证并显示配额余量；
4. 令牌自动用于 GitHub 商店、内置精选同步、公开仓库搜索与项目读取，**无需再手动点「保存并验证」**：登录后界面把手动「访问令牌」输入框隐藏，改为只读的「已自动保存 gho_…xxx · 已验证 · 无需手动填写」状态（附「重新验证」按钮）；
5. 若令牌被 GitHub 判定失效（401），界面提示重新授权登录；若只是被限流，提示会说明当前已使用你的登录账号配额（5000 次/小时）而不再要求填写 Token。

> **安装包已内置 OAuth App（Client ID `Ov23linbTM9x6J5HXpr1`，Device Flow 已开启）**，安装后直接点「获取授权码」即可，不需要自己创建 OAuth App。
>
> **本机 hosts 屏蔽 github.com 时**：系统默认浏览器打不开 GitHub 授权页，客户端会自动启动一个本地 HTTPS 隧道（只放行 GitHub 域名，绑定 `127.0.0.1` 随机端口），并用 Edge/Chrome 的独立配置目录 + `--proxy-server` 打开授权页——不需要修改 hosts、不需要管理员权限；登录 Cookie 保存在缓存目录 `oauth_browser_profile`，下次免重复登录。也可用手机访问 `github.com/login/device` 输入授权码。
>
> 若之前一键解除过 hosts 但仍被第三方加速器（如 Steam++/Watt Toolkit 等）重新写回屏蔽条目，以加速窗口方式打开即可，不依赖 hosts。

### 首次需要准备一次 OAuth App（仅发布者做一次，普通用户无需操作）

GitHub 不允许程序通过 API 创建 OAuth App，因此需要**发布者**在 GitHub 网页上创建一次，然后把 Client ID 内置到安装包里：

1. 打开 <https://github.com/settings/applications/new>（Settings → Developer settings → OAuth Apps → New OAuth App）；
2. Application name 填 `NAS部署助手`；Homepage URL 与 Authorization callback URL 都填 `http://127.0.0.1`；
3. 勾选 **Enable Device Flow**，点击 **Register application**；
4. 复制页面上的 **Client ID**（形如 `Iv1.xxxxxxxxxxxxxxxx` 或 `Ov23li…`），它**不是密钥**，可以公开。

把 Client ID 内置到程序有两种方式（任选其一）：

- 发布前写入 `deploy-client/github_oauth.py` 的 `DEFAULT_CLIENT_ID = "Ov23linbTM9x6J5HXpr1"`（当前已写入），重新执行 `python build_client.py dist` 打包；
- 或运行时设置环境变量 `GITHUB_OAUTH_CLIENT_ID=<Client ID>`。

内置后，所有用户在「登录 GitHub」弹窗里**看不到创建步骤**，直接点「获取授权码」就能完成登录。
未内置时，弹窗也会给出相同的 3 步创建说明，并把 Client ID 保存到本机配置（仅对当前电脑生效）。

> 说明：`Iv1.0123456789abcdef` 等示例占位值会被程序识别并拒绝，不会提交给 GitHub。
> 也可以不登录，直接粘贴 GitHub Personal Access Token（scope 至少 `public_repo` 只读亦可）在「访问令牌」栏使用；手动 Token 与授权登录令牌共用同一本机存储，二者同时存在时优先使用环境变量，其次登录授权令牌，某个失效会自动尝试下一个。

### 其他 GitHub 相关能力

- 一键解除 hosts 屏蔽：本机 hosts 把 `github.com` / `api.github.com` 指向 `127.0.0.1` 时，客户端用 DoH 获取真实 IP 并固定 IP 直连（带 SNI 证书校验）来访问 GitHub；同时提供「一键解除 hosts 屏蔽」按钮（UAC 授权，修改前自动备份 hosts）。
- 授权页加速窗口（`login_proxy.py`）：本地 CONNECT 隧道只允许 `github.com` / `*.githubassets.com` / `*.githubusercontent.com` / `*.github.io` / `*.githubapp.com`，其它域名返回 403、非 CONNECT 返回 405、只允许 443 端口；解析走 DoH 真实 IP，仅监听 `127.0.0.1` 随机端口。
- GitHub 商店：内置精选项目 + 公开仓库主题浏览（全部 Docker / Compose / 自托管 / 家庭实验室 / NAS 存储 / Docker 镜像）+ 关键词搜索分页；仓库有 Compose 文件可一键部署，没有 Compose 的也会完整展示项目介绍。

## 三、Docker Hub 商店（免登录自动加载全部镜像列表 + 本机全量索引筛选 + 可选仓库账号 / 多选国内镜像仓库）

- **免登录直接浏览全部镜像**：进入商店即自动加载 Docker Hub 全部镜像列表（公开全量索引 `1ms.run`，国内直连、无需登录任何第三方镜像仓库；该服务不可用时并发回退到公开镜像仓库的 Registry v2 `/v2/_catalog` 仓库清单）；点击列表里的镜像会自动读取实时标签、端口与数据卷。是否登录仓库账号、是否勾选镜像仓库都不影响浏览全部镜像列表。
- **打开界面自动加载全部镜像列表（本机全量索引）**：切入 Docker Hub 商店后客户端在后台自动读取第三方镜像仓库的镜像列表（`1ms.run` 公开索引，按拉取数排序的前 100 页 × 100 条 = 10000 个热门镜像，实测约 7 秒），去掉重复并过滤非法镜像名后压缩保存到本机 `%USERPROFILE%\.nas-deploy-assistant\catalog_index.json.gz`（约 340 KB，含简介、拉取数、Star、是否官方、更新时间）；列表自动切换到本机索引，显示「全部镜像列表：共 N 个镜像，已显示 M 个」与同步进度，无需逐个点「加载下一页」。索引 24 小时内不重复同步，过期时先用旧索引并在后台刷新；刷新失败保留旧索引并提示原因。索引单次查询最多返回前 10000 条，超出部分的长尾镜像用搜索框关键词或「搜索全部镜像」检索（`1ms.run` 按关键词检索，同样免登录）。
- **搜索框即时筛选 + 滚动自动续载**：本机索引就绪后，在搜索框输入关键词（空格分隔多个词需同时命中，名称与简介都参与匹配）即在 10000 条索引内即时筛选并回到第 1 页，清空关键词恢复全部列表；列表每页 60 条，滚动到底部附近自动加载下一页，也可点底部「加载下一页」。
- **加载兜底，不会卡在「正在加载…」**：目录请求超过 18 秒或服务报错就立即结束加载，列表保留内置精选 16 个镜像并给出原因；首屏先显示内置精选，再无缝切换为全部镜像目录，分类下拉在脚本加载时即填好，任何时刻都不会显示「共 0 个镜像」。
- **仓库账号登录（可选，收在「镜像仓库设置」面板内）**：支持「毫秒镜像账号（docker.1ms.run）」与「Docker Hub 官方账号」两种登录方式，登录后用账号向对应仓库认证服务换取仓库 Token，用于鉴权读取标签与清单（凭据只发给对应仓库的认证接口）。不登录也能浏览、搜索并安装全部镜像。
- **国内镜像仓库多选（勾选界面默认隐藏）**：镜像地址勾选面板默认收起，点击工具栏「镜像仓库设置」可展开/收起；面板列出所有国内镜像加速站（实测可达 / 可拉取状态），每个可用仓库前有复选框，可多选并保存，「勾选全部可用」「取消全选」一键操作。勾选只决定读取镜像标签 / 清单与拉取线路用哪些仓库，取消全部勾选后仍可正常浏览全部镜像目录。
- **全量镜像分页搜索**：点「搜索全部镜像」后通过 `1ms.run` 公开全量搜索接口按页检索 Docker Hub 全部镜像（同样免登录、不依赖镜像仓库勾选），结果区显示「已显示 M / 共 N 个镜像（第 P 页）」，底部「加载下一页」可一直翻到全部结果；Docker Hub 官方接口可达时优先使用官方接口。
- 拉取镜像时可选择镜像加速线路，安装参数、Compose 源码会自动带上镜像站前缀。

## 四、目录结构

```
.
├── deploy-client/                 # NAS部署助手 Windows 客户端源码
│   ├── deploy_client.py           # 主程序（pywebview 前端界面 + Backend 接口）
│   ├── app_store.py               # GitHub 商店：仓库信息 / 同步 / 搜索 / Token
│   ├── github_oauth.py            # GitHub OAuth Device Flow 登录、hosts 屏蔽检测与解除
│   ├── login_proxy.py             # 本地 HTTPS 隧道代理（hosts 被屏蔽时打开 GitHub 授权页）
│   ├── dockerhub_store.py         # Docker Hub 商店：镜像站探测、标签/清单读取、全量搜索、本机全量镜像索引
│   ├── dockerhub_auth.py          # 仓库账号登录与仓库 Token 管理
│   ├── onepanel_store.py          # 1Panel 应用商店接入
│   ├── net_accel.py               # 自动加速：测速排序、DoH 解析、固定 IP 直连
│   ├── deploy_engine.py           # 部署引擎（生成 compose / 上传 NAS / 启动）
│   ├── compose_doctor.py          # Compose 校验与 AI 自动修复
│   ├── build_client.py            # PyInstaller 打包脚本
│   ├── run_ui_check.py + ui_cdp_check.mjs  # 前端无头浏览器断言（203 项）
│   ├── ui_boot_check.mjs          # 真实启动时序检查：桥接就绪后才初始化（13 项）
│   ├── test_*.py                  # 离线单元测试（168 项，5 项按环境跳过）
│   ├── dist/NAS部署助手.exe        # 已打包的 Windows 客户端
│   └── package_b64.py             # 打包时由 build_client.py 自动生成（已忽略）
├── installer/                     # 一键安装包源码（C# WinForms，内嵌客户端 exe）
│   ├── Installer.cs               # 安装 / 卸载界面与逻辑（自定义目录、快捷方式、卸载注册表、静默模式、桌面刷新）
│   ├── build.ps1                  # 构建脚本：用系统 csc.exe 把 deploy-client/dist/NAS部署助手.exe 与 nas.ico 内嵌
│   ├── nas.ico / app.manifest     # NAS 图标（16~256 六种尺寸）与安装程序清单
│   ├── make-icon.ps1              # 用 System.Drawing 重绘 nas.ico（改图标后跑一次即可）
│   ├── NAS部署助手-一键安装包.exe    # 已构建的一键安装包（19,063,296 字节，内嵌最新客户端与 NAS 图标）
│   └── 安装界面预览.png
├── docs/screenshots/              # README 首屏界面截图（部署工具 / GitHub 镜像商店 / Docker Hub 商店）
├── app/                           # NAS 端 Web 工具（文件去编号前缀 / 重复清理）FastAPI 应用
├── Dockerfile / compose.yaml      # NAS 端容器构建与编排
└── deploy-code.txt                # 客户端可识别的部署代码示例
```

## 五、从源码运行与打包

```bat
cd deploy-client
pip install pywebview paramiko
python deploy_client.py            :: 直接运行（需要本机 Python 3.11+）
python build_client.py dist        :: 重新打包单文件 exe 到 dist/NAS部署助手.exe
cd ..
powershell -ExecutionPolicy Bypass -File installer\build.ps1   :: 重新构建一键安装包（把 dist 里的客户端 exe 嵌入安装程序，需要 Windows 自带的 .NET Framework 4 csc.exe）
```

## 六、测试

```bat
cd deploy-client
set SKIP_GITHUB_LIVE=1
set SKIP_HUB_LIVE=1
python -m unittest test_app_store test_accel_ai test_onepanel_store test_dockerhub_store test_github_oauth test_dockerhub_auth test_deploy_engine test_ui_boot

python run_ui_check.py             :: 生成前端检查素材 ui_check_build/
node ui_cdp_check.mjs              :: 用 Edge 无头浏览器运行 203 项界面断言
node ui_boot_check.mjs             :: 模拟真实桌面端「桥接晚于页面加载注入」，验证各模块自动初始化（13 项）
```

## 七、安全说明

- 仓库中不包含任何 Token、密码、Client Secret、NAS API 密钥或日志。
- GitHub 登录只用 OAuth Device Flow（scope `read:user`），Token 与账号信息保存在本机缓存目录；`oauth_logout` 可随时清除。
- 镜像站 / Docker Hub 账号密码只保存在本机 `%USERPROFILE%\.nas-deploy-assistant\dockerhub_auth.json`（仅当前用户可读），界面只显示脱敏后的用户名与 Token。
- `unblock_github_hosts` 修改系统 hosts 前会备份到缓存目录，并且只注释 GitHub 相关回环条目。

---

## 八、开源许可

本项目以 **MIT License** 开源，详见 [LICENSE](LICENSE)。

可以自由用于个人或商业项目，修改、分发、二次开发都可以，保留版权声明即可。

> 注意：程序连接的 NAS、1Panel 面板、GitHub、Docker Hub 均为你自己的服务或第三方服务，请遵守对应平台的使用条款；仓库中不包含任何第三方商标授权。