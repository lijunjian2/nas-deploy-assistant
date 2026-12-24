"""NAS部署助手（Windows Docker 图形客户端）。

用法：双击 NAS部署助手.exe，填写 NAS SSH 连接信息与部署代码，
设置安装目录后点击「开始自动部署」即可完成 Compose 项目上传、镜像构建与容器启动。
"""

from __future__ import annotations

import queue
import threading
import time
import traceback
import webbrowser

import webview

import net_accel
from app_store import (
    RAW_BASES,
    catalog,
    github_repo_info,
    github_token_info,
    install_app,
    render_compose,
    save_github_token,
    search_github_repos,
    sync_github_info,
    verify_github_token,
)
from github_oauth import (
    oauth_cancel,
    oauth_logout,
    oauth_open_create_app,
    oauth_open_verify,
    oauth_poll,
    oauth_start,
    oauth_status,
    save_client_id,
    unblock_github_hosts,
)
from compose_doctor import (
    ai_repair,
    diagnose_compose,
    docker_arch,
    llm_ready,
    load_ai_config,
    ping_ai,
    prepare_compose,
    public_ai_config,
    save_ai_config,
)
from deploy_engine import (
    DEFAULT_DEPLOY_CODE,
    DeployError,
    SSHClientWrapper,
    browse_remote_dirs,
    create_remote_dir,
    deploy,
    list_storage_spaces,
    parse_deploy_code,
    test_connection,
)
from dockerhub_store import (
    BLOB_MIRRORS,
    PUBLIC_MIRROR_BASES,
    TAG_MIRRORS,
    build_image_spec,
    catalog_query,
    catalog_sync_start,
    catalog_sync_state,
    hub_catalog,
    install_hub_image,
    mirror_catalog,
    mirror_status,
    render_hub_compose,
    resolve_image,
    search_hub,
    set_enabled_mirrors,
)
from dockerhub_auth import (
    auth_status as hub_auth_status,
    login as hub_login,
    logout as hub_logout,
)
from onepanel_store import (
    app_detail as onepanel_app_detail,
    install_onepanel_app,
    render_compose as render_onepanel_compose,
    sync_store as sync_onepanel_store,
)
from package_b64 import PACKAGE_B64


HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>NAS部署助手</title>
<style>
  :root{--bg:#f5f7fb;--card:#fff;--line:#e3e8f0;--text:#1f2937;--muted:#6b7280;--brand:#2563eb;--brand2:#1d4ed8;--ok:#059669;--warn:#d97706;--err:#dc2626;--log:#0f172a}
  *{box-sizing:border-box}
  [hidden]{display:none!important}
  body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 "Microsoft YaHei","Segoe UI",sans-serif}
  header{background:linear-gradient(120deg,#1d4ed8,#3b82f6);color:#fff;padding:18px 24px}
  header h1{margin:0;font-size:19px;font-weight:650;letter-spacing:.2px}
  header p{margin:4px 0 0;opacity:.88;font-size:12.5px}
  main{padding:18px 24px 28px;max-width:1120px;margin:0 auto}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}
  .card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;box-shadow:0 1px 3px rgba(15,23,42,.04)}
  .card h2{margin:0 0 12px;font-size:14px;font-weight:650;display:flex;align-items:center;gap:8px}
  .badge{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--brand)}
  .field{margin-bottom:11px}
  .field label{display:block;font-size:12.5px;color:var(--muted);margin-bottom:5px}
  .row{display:flex;gap:10px}
  .row>*{flex:1}
  input[type=text],input[type=password],textarea{width:100%;border:1px solid #cfd8e6;border-radius:8px;padding:8px 10px;font:13px/1.5 "Microsoft YaHei","Consolas",monospace;color:var(--text);background:#fff;outline:none}
  input:focus,textarea:focus{border-color:var(--brand);box-shadow:0 0 0 3px rgba(37,99,235,.12)}
  textarea{resize:vertical;min-height:168px}
  .btn{border:1px solid transparent;border-radius:8px;padding:8px 14px;font:13px "Microsoft YaHei",sans-serif;cursor:pointer;white-space:nowrap;transition:.15s}
  .btn-primary{background:var(--brand);color:#fff;font-weight:600}
  .btn-primary:hover{background:var(--brand2)}
  .btn-primary:disabled{opacity:.55;cursor:not-allowed}
  .btn-ghost{background:#f1f5f9;color:#334155;border-color:#e2e8f0}
  .btn-ghost:hover{background:#e2e8f0}
  .btn-sm{padding:6px 10px;font-size:12px}
  .actions{display:flex;gap:10px;align-items:center;margin-top:12px}
  .status{display:flex;align-items:center;gap:8px;padding:9px 12px;border-radius:8px;background:#eff6ff;color:#1e40af;font-size:12.5px;margin-bottom:10px}
  .status.ok{background:#ecfdf5;color:#047857}
  .status.err{background:#fef2f2;color:#b91c1c}
  .status.running{background:#fffbeb;color:#b45309}
  .logbox{background:var(--log);color:#cbd5e1;border-radius:10px;padding:12px 14px;height:300px;overflow:auto;font:12px/1.65 "Consolas","Microsoft YaHei",monospace;white-space:pre-wrap;word-break:break-all}
  .logbox .t{color:#64748b;margin-right:8px}
  .logbox .cmd{color:#93c5fd}
  .logbox .out{color:#cbd5e1}
  .logbox .ok{color:#6ee7b7}
  .logbox .warn{color:#fcd34d}
  .logbox .err{color:#fca5a5}
  .logbox .stage{color:#c4b5fd;font-weight:600}
  .hint{font-size:12px;color:var(--muted);margin-top:6px}
  a{color:#60a5fa}
  .modal{position:fixed;inset:0;background:rgba(15,23,42,.45);display:none;align-items:center;justify-content:center;z-index:20}
  .modal.show{display:flex}
  .modal .panel{background:#fff;border-radius:12px;width:760px;max-width:94vw;height:520px;max-height:84vh;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 18px 48px rgba(15,23,42,.22)}
  .modal .head{padding:11px 16px;border-bottom:1px solid var(--line);font-weight:650;display:flex;justify-content:space-between;align-items:center;background:#f8fafc}
  .sp-picker{display:flex;flex:1;min-height:0}
  .sp-side{width:188px;flex:0 0 188px;border-right:1px solid var(--line);background:#f8fafc;padding:10px 8px;overflow:auto}
  .sp-side .cap{font-size:11.5px;color:var(--muted);padding:2px 8px 8px}
  .sp-item{padding:8px 10px;border-radius:8px;cursor:pointer;margin-bottom:4px}
  .sp-item:hover{background:#eaf1ff}
  .sp-item.active{background:#e0ecff;color:#1d4ed8;font-weight:600}
  .sp-item .n{font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .sp-item .d{font-size:11px;color:var(--muted);font-weight:400;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}
  .sp-main{flex:1;min-width:0;display:flex;flex-direction:column}
  .sp-bar{display:flex;align-items:center;gap:8px;padding:10px 14px;border-bottom:1px solid var(--line)}
  .sp-bar .btn{padding:5px 10px;font-size:12px}
  .sp-path{flex:1;min-width:0;background:#f1f5f9;border-radius:6px;padding:6px 10px;font:12.5px "Consolas","Microsoft YaHei",monospace;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#334155}
  .sp-new{display:none;align-items:center;gap:8px;padding:8px 14px;border-bottom:1px solid var(--line);background:#eff6ff}
  .sp-new.show{display:flex}
  .sp-new input{flex:1}
  .sp-table{flex:1;min-height:0;display:flex;flex-direction:column;overflow:hidden}
  .sp-th,.sp-row{display:grid;grid-template-columns:36px 1fr 68px 128px;align-items:center;padding:8px 14px}
  .sp-th{background:#f8fafc;border-bottom:1px solid var(--line);font-size:12px;color:var(--muted)}
  .sp-rows{flex:1;overflow:auto}
  .sp-row{border-bottom:1px solid #f1f5f9;font-size:13px;cursor:pointer}
  .sp-row:hover{background:#eff6ff}
  .sp-row.active{background:#e0ecff}
  .sp-row .name{display:flex;align-items:center;gap:8px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .sp-row .muted{color:var(--muted);font-size:12px}
  .sp-foot{display:flex;justify-content:space-between;align-items:center;padding:10px 14px;border-top:1px solid var(--line);background:#f8fafc;font-size:12.5px}
  .sp-foot .btns{display:flex;gap:8px}
  .sp-empty{padding:32px 16px;text-align:center;color:var(--muted);font-size:13px}
  .tabs{display:flex;gap:4px;margin-top:14px}
  .tab{border:0;background:transparent;color:#e0e7ff;padding:7px 16px;border-radius:8px 8px 0 0;font:13.5px "Microsoft YaHei",sans-serif;cursor:pointer}
  .tab:hover{background:rgba(255,255,255,.14)}
  .tab.active{background:var(--bg);color:#1d4ed8;font-weight:650}
  .global-status{padding:0 24px;background:var(--bg)}
  .global-status .status{margin-bottom:0}
  .store-tools{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:14px}
  .store-tools .search{flex:1;min-width:180px}
  .store-tools select{width:auto;min-width:118px;border:1px solid #cfd8e6;border-radius:8px;padding:8px 10px;font:13px "Microsoft YaHei",sans-serif;background:#fff;color:var(--text)}
  .store-src{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-bottom:12px}
  .store-src .hint{margin:0;flex:1;min-width:220px}
  .gh-token-bar{display:flex;flex-direction:column;gap:8px;margin:-4px 0 12px;padding:9px 12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px}
  .gh-auth-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
  .gh-auth-title{font-size:12px;font-weight:600;color:#334155;flex:0 0 60px}
  .gh-token-bar input{flex:0 1 250px;min-width:180px;padding:6px 9px;border:1px solid #cbd5e1;border-radius:8px;font-size:12px}
  .gh-token-bar .hint{margin:0;flex:1;min-width:200px}
  .gh-user-chip{display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;background:#dcfce7;color:#166534;font-size:12px;font-weight:600;border:1px solid #bbf7d0}
  .oauth-steps{font-size:12.5px;line-height:1.75;color:#334155;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px 14px}
  .oauth-steps ol{margin:4px 0 0;padding-left:20px}
  .oauth-steps code{font:11.5px Consolas,monospace;background:#eef2f7;border-radius:4px;padding:1px 5px}
  .oauth-warn{font-size:12.5px;line-height:1.65;color:#92400e;background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:9px 12px;margin-bottom:12px}
  .oauth-warn.ok{color:#166534;background:#f0fdf4;border-color:#bbf7d0}
  .oauth-warn .actions{margin-top:6px}
  .oauth-code-row{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:10px 0}
  .oauth-code{font:700 30px/1.2 Consolas,monospace;letter-spacing:6px;color:#1d4ed8;background:#eff6ff;border:1px dashed #93c5fd;border-radius:10px;padding:10px 18px;user-select:all}
  .oauth-status{font-size:12.5px;color:#b45309;background:#fffbeb;border-radius:8px;padding:8px 12px;margin:6px 0 8px}
  .oauth-status.err{color:#b91c1c;background:#fef2f2}
  .oauth-status.ok{color:#047857;background:#ecfdf5}
  .seg{display:inline-flex;background:#eef2f9;border:1px solid var(--line);border-radius:9px;padding:3px;gap:3px}
  .seg button{border:0;background:transparent;color:#475569;font:12.5px "Microsoft YaHei",sans-serif;padding:6px 12px;border-radius:7px;cursor:pointer;white-space:nowrap}
  .seg button:hover{background:#e2e8f0}
  .seg button.active{background:#fff;color:#1d4ed8;font-weight:650;box-shadow:0 1px 2px rgba(15,23,42,.12)}
  .seg button em{font-style:normal;font-size:11px;color:#64748b;margin-left:4px}
  .detail code{font:11.5px Consolas,monospace;background:#f1f5f9;border-radius:4px;padding:1px 5px;color:#475569}
  .detail .opts.stack{flex-direction:column;align-items:stretch;gap:9px}
  .detail .opts.stack .field{margin:0}
  .detail .opts.stack .field.sm{max-width:none}
  .detail select.mini-select{width:auto;min-width:130px;padding:4px 8px;font-size:12px}
  .chip.secret{background:#ecfdf5;color:#047857;font-family:Consolas,monospace}
  .store-layout{display:grid;grid-template-columns:minmax(300px,44%) 1fr;gap:16px;align-items:start}
  .app-list{max-height:570px;overflow:auto;display:grid;gap:8px;padding-right:4px}
  .gh-pager{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:4px 2px;font-size:12px;color:var(--muted)}
  .gh-pager button{flex:0 0 auto}
  .gh-cant{font-size:12px;color:#b91c1c;background:#fef2f2;border:1px solid #fecaca;border-radius:8px;padding:8px 10px;margin:8px 0;line-height:1.6}
  .app-card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:11px 13px;cursor:pointer;transition:.15s}
  .app-card:hover{border-color:#93c5fd;background:#f8fbff}
  .app-card.active{border-color:var(--brand);background:#eff6ff;box-shadow:0 0 0 2px rgba(37,99,235,.12)}
  .app-card .top{display:flex;justify-content:space-between;align-items:center;gap:8px}
  .app-card .title{font-size:14px;font-weight:650;display:flex;align-items:center;gap:7px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .app-card .cat{font-size:11px;color:#1d4ed8;background:#dbeafe;border-radius:5px;padding:1px 6px;flex:0 0 auto}
  .app-card .stars{font-size:11.5px;color:#b45309;flex:0 0 auto}
  .app-card .desc{font-size:12px;color:var(--muted);margin-top:5px;line-height:1.45;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
  .app-card .meta{font-size:11px;color:#94a3b8;margin-top:5px;font-family:Consolas,monospace}
  .detail{background:#fff;border:1px solid var(--line);border-radius:12px;padding:18px 20px}
  .detail h3{margin:0;font-size:19px;font-weight:680;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
  .detail .chips{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 12px}
  .chip{font-size:11.5px;background:#f1f5f9;color:#475569;border-radius:6px;padding:2px 8px}
  .chip.star{background:#fef3c7;color:#b45309}
  .detail .intro{font-size:13px;line-height:1.75;color:#334155;background:#f8fafc;border-left:3px solid var(--brand);padding:10px 12px;border-radius:0 8px 8px 0;margin-bottom:12px}
  .detail .hl{margin:0 0 12px;padding-left:18px;font-size:12.5px;color:#475569;line-height:1.8}
  .detail .kv{display:grid;grid-template-columns:82px 1fr;gap:6px 10px;font-size:12.5px;margin-bottom:14px}
  .detail .kv .k{color:var(--muted)}
  .detail .kv .v{font-family:Consolas,"Microsoft YaHei",monospace;word-break:break-all;color:#1e293b}
  .detail .opts{display:flex;gap:10px;align-items:flex-end;margin-bottom:12px}
  .detail .opts .field{margin:0;flex:1}
  .detail .opts .field.sm{max-width:130px}
  .detail .actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px}
  .detail a{color:var(--brand);text-decoration:none}
  .detail a:hover{text-decoration:underline}
  .compose-pre{background:var(--log);color:#cbd5e1;border-radius:8px;padding:10px 12px;font:11.5px/1.55 Consolas,monospace;max-height:210px;overflow:auto;white-space:pre-wrap;word-break:break-all;margin-top:10px}
  .modal .panel.sm{width:600px;height:auto;max-height:82vh}
  .gh-body{padding:16px 18px;overflow:auto;flex:1}
  .gh-body .intro{font-size:13px;line-height:1.7;color:#334155;background:#f8fafc;border-radius:8px;padding:10px 12px;margin:10px 0}
  .gh-body .kv{display:grid;grid-template-columns:88px 1fr;gap:5px 10px;font-size:12.5px}
  .gh-body .kv .k{color:var(--muted)}
  .gh-body .kv .v{word-break:break-all}
  .gh-hits{display:flex;flex-direction:column;gap:6px;margin:8px 0 14px}
  .gh-hit{text-align:left;border:1px solid var(--line);background:#f8fafc;border-radius:8px;padding:8px 10px;cursor:pointer;font:inherit}
  .gh-hit:hover{border-color:#93c5fd;background:#eff6ff}
  .gh-hit-t{display:flex;justify-content:space-between;gap:8px;font-size:13px;color:#0f172a}
  .gh-hit-t span{color:#b45309;white-space:nowrap;font-size:12px}
  .gh-hit-d{font-size:12.5px;color:#475569;margin-top:3px;line-height:1.55;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
  .gh-hit-m{font-size:11.5px;color:var(--muted);margin-top:3px}
  .detail select{width:100%;border:1px solid #cfd8e6;border-radius:8px;padding:8px 10px;font:13px "Microsoft YaHei",sans-serif;color:var(--text);background:#fff;outline:none}
  .detail select:focus{border-color:var(--brand);box-shadow:0 0 0 3px rgba(37,99,235,.12)}
  textarea.mini{min-height:68px;font-size:12px;line-height:1.55}
  .hub-grid{display:grid;gap:10px;margin-bottom:10px}
  .hub-grid .field{margin:0}
  .mirror-box{border:1px solid #e2e8f0;border-radius:10px;padding:10px 12px;margin-bottom:12px;background:#f8fafc}
  .mirror-head{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px}
  .mirror-head .mirror-title{font-size:13px;font-weight:600;color:#334155}
  .mirror-head .hint{margin:0;flex:1;min-width:220px}
  .mirror-list{display:grid;gap:8px;grid-template-columns:repeat(auto-fill,minmax(255px,1fr))}
  .mirror-item{display:flex;flex-direction:column;gap:4px;background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:8px 10px}
  .mirror-item.active{border-color:#2563eb;box-shadow:0 0 0 1px #2563eb inset}
  .mirror-item .mi-top{display:flex;align-items:center;gap:6px;justify-content:space-between}
  .mirror-item .mi-name{font-size:12px;font-weight:600;color:#1e293b}
  .mirror-item .mi-url{font-size:12px;color:#2563eb;word-break:break-all;cursor:pointer}
  .mirror-item .mi-note{font-size:11px;color:#64748b;line-height:1.45}
  .mirror-item .mi-badge{font-size:11px;padding:1px 7px;border-radius:999px;white-space:nowrap}
  .mirror-item .mi-badge.ok{background:#dcfce7;color:#166534}
  .mirror-item .mi-badge.bad{background:#f1f5f9;color:#64748b}
  .mirror-item .mi-badge.warn{background:#fef3c7;color:#92400e}
  .mirror-item .mi-act{display:flex;gap:6px;margin-top:2px;flex-wrap:wrap}
  .mirror-item .mi-act .btn{padding:2px 8px;font-size:11px}
  .mirror-item .mi-check{display:inline-flex;align-items:center;gap:4px;font-size:12px;font-weight:600;color:#334155;cursor:pointer;white-space:nowrap}
  .mirror-item .mi-check input{width:14px;height:14px;margin:0;cursor:pointer;accent-color:#2563eb}
  .mirror-item .mi-check.disabled{color:#94a3b8;cursor:not-allowed}
  .mirror-item.off{border-style:dashed;background:#fafafa}
  .mirror-box .gh-token-bar{margin:10px 0 0;background:#fff}
  .mirror-box .mirror-sep{font-size:12px;color:#64748b;margin:10px 0 0}
  .hub-auth-chip{display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;background:#e0f2fe;color:#075985;font-size:12px;font-weight:600;border:1px solid #bae6fd}
  .hub-more{display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:10px;padding:12px 0 4px}
  .hub-more .hint{margin:0}
  .hub-search-tag{font-size:11px;color:#0369a1;background:#e0f2fe;border-radius:4px;padding:0 5px;margin-left:4px}
  .detail .hint.warn{color:#b45309}
  @media(max-width:840px){.grid,.store-layout{grid-template-columns:1fr}}
</style>
</head>
<body>
<header>
  <h1>NAS部署助手</h1>
  <p>粘贴部署代码 → 设置 NAS 安装目录 → 填写 SSH 用户名与密码 → 点击开始，自动完成上传、构建与启动</p>
  <div class="tabs">
    <button type="button" class="tab active" data-tab="deploy">部署工具</button>
    <button type="button" class="tab" data-tab="store">GitHub 镜像商店</button>
    <button type="button" class="tab" data-tab="hub">Docker Hub 商店</button>
  </div>
</header>
<div class="global-status"><div id="status" class="status" style="margin-top:12px">就绪：填写连接信息后点击「测试连接」或「开始自动部署」</div></div>
<main id="tabDeploy">
  <div class="grid">
    <section class="card">
      <h2><span class="badge"></span>NAS 连接与安装目录</h2>
      <div class="row">
        <div class="field"><label>NAS 地址</label><input type="text" id="host" value="192.168.2.199"></div>
        <div class="field" style="max-width:130px"><label>SSH 端口</label><input type="text" id="port" value="10000"></div>
      </div>
      <div class="row">
        <div class="field"><label>SSH 用户名</label><input type="text" id="user" placeholder="NAS 登录用户名"></div>
        <div class="field"><label>SSH 密码</label><input type="password" id="pwd" placeholder="NAS 登录密码"></div>
      </div>
      <div class="field">
        <label>安装目录（NAS 上存放 Compose 项目的绝对路径）</label>
        <div class="row">
          <input type="text" id="installDir" value="/tmp/zfsv3/nvme11/18688850462/data/nas-file-tool-compose">
          <button type="button" class="btn btn-ghost btn-sm" id="browseBtn" style="flex:0 0 auto">浏览存储空间</button>
        </div>
        <div class="hint">目录不存在会自动创建；若已有旧版容器将重命名为 legacy 备份，不删除数据。</div>
      </div>
      <div class="actions">
        <button type="button" class="btn btn-ghost" id="testBtn">测试连接</button>
        <button type="button" class="btn btn-primary" id="startBtn">开始自动部署</button>
      </div>
    </section>

    <section class="card">
      <h2><span class="badge"></span>部署代码</h2>
      <textarea id="deployCode" spellcheck="false"></textarea>
      <div class="actions" style="justify-content:space-between">
        <span class="hint">由发布方提供，整段粘贴即可；安装目录以上方输入框为准</span>
        <button type="button" class="btn btn-ghost btn-sm" id="resetCodeBtn">恢复默认代码</button>
      </div>
    </section>
  </div>

  <section class="card" style="margin-top:16px" id="aiCard">
    <h2><span class="badge"></span>自动加速与 AI 修复</h2>
    <div class="hint" id="accelHint" style="margin-bottom:8px">正在测速 GitHub 与 Docker 镜像线路…</div>
    <div class="actions" style="justify-content:flex-start;margin:0 0 10px">
      <button type="button" class="btn btn-ghost btn-sm" id="accelProbeBtn">重新测速</button>
      <span class="hint">商店访问自动走最快线路，测速结果缓存 10 分钟；Compose 异常时自动修复并构建适配当前 NAS 架构的镜像</span>
    </div>
    <div class="row">
      <div class="field"><label>AI 接口 Base URL（OpenAI 兼容，如 DeepSeek / Kimi / 通义 / 本地 Ollama）</label><input type="text" id="aiBase" placeholder="https://api.deepseek.com/v1"></div>
      <div class="field" style="max-width:200px"><label>模型</label><input type="text" id="aiModel" placeholder="deepseek-chat"></div>
    </div>
    <div class="row">
      <div class="field"><label>API Key（留空表示不修改已保存的 Key）</label><input type="password" id="aiKey" placeholder="sk-..."></div>
      <label class="hint" style="display:flex;align-items:center;gap:6px;margin-top:20px;white-space:nowrap"><input type="checkbox" id="aiAutoFix" checked> Compose 异常时自动 AI 修复</label>
    </div>
    <div class="actions" style="justify-content:flex-start;margin:2px 0 8px">
      <button type="button" class="btn btn-ghost btn-sm" id="aiSaveBtn">保存 AI 设置</button>
      <button type="button" class="btn btn-ghost btn-sm" id="aiTestBtn">测试 AI 连接</button>
      <span class="hint" id="aiState">未配置 AI 接口时使用内置规则引擎</span>
    </div>
    <div class="field">
      <label>Compose 源码诊断（粘贴有问题的 Compose，自动修复语法/端口/镜像标签，并按 NAS 架构构建镜像）</label>
      <textarea id="aiCompose" class="mini" spellcheck="false" placeholder="services:&#10;  app:&#10;    image: nginx:latest&#10;    ports:&#10;      - &quot;8080:80&quot;"></textarea>
    </div>
    <div class="actions" style="justify-content:flex-start">
      <button type="button" class="btn btn-primary btn-sm" id="aiFixBtn">AI 诊断并修复 Compose</button>
      <span class="hint">部署工具、GitHub 商店、Docker Hub 安装时也会自动执行该流程</span>
    </div>
    <div id="aiResult" hidden></div>
  </section>

  <section class="card" style="margin-top:16px">
    <h2><span class="badge"></span>部署状态与实时日志</h2>
    <div id="logbox" class="logbox"></div>
  </section>
</main>

<main id="tabStore" hidden>
  <div class="store-src">
    <div class="seg" id="storeSource">
      <button type="button" class="seg-btn active" data-src="builtin">内置精选 <em>21</em></button>
      <button type="button" class="seg-btn" data-src="onepanel">1Panel 应用商店 <em>286+</em></button>
      <button type="button" class="seg-btn" data-src="github">GitHub 公开仓库 <em>全站</em></button>
    </div>
    <div class="hint" id="storeSourceHint">内置精选为逐项校验过的一键模板；1Panel 应用商店实时同步 1Panel-dev/appstore，自动适配当前 NAS 并随附数据库容器；GitHub 公开仓库直接浏览 GitHub 全站项目（含暂不支持一键部署的仓库）</div>
  </div>
  <div class="gh-token-bar" id="ghTokenBar">
    <div class="gh-auth-row">
      <span class="gh-auth-title">GitHub 账号</span>
      <button type="button" class="btn btn-primary btn-sm" id="ghOauthLoginBtn">GitHub 授权登录</button>
      <span class="gh-user-chip" id="ghOauthUser" hidden></span>
      <button type="button" class="btn btn-ghost btn-sm" id="ghOauthLogoutBtn" hidden>退出登录</button>
      <span class="hint" id="ghOauthState">授权登录后以你的 GitHub 账号访问公共仓库（5000 次/小时，不再被匿名限额 403 拦截）</span>
    </div>
    <div class="gh-auth-row" id="ghTokenManualRow">
      <span class="gh-auth-title">访问令牌</span>
      <input type="password" id="ghTokenInput" placeholder="ghp_... 或 github_pat_..." autocomplete="off" spellcheck="false">
      <button type="button" class="btn btn-ghost btn-sm" id="ghTokenSaveBtn">保存并验证</button>
      <button type="button" class="btn btn-ghost btn-sm" id="ghTokenClearBtn">清除</button>
      <span class="hint" id="ghTokenState">未配置（匿名 API 每 IP 每小时 60 次，容易被限流 403）</span>
    </div>
    <div class="gh-auth-row" id="ghTokenAutoRow" hidden>
      <span class="gh-auth-title">访问令牌</span>
      <span class="hub-auth-chip" id="ghTokenAutoChip">已自动保存</span>
      <span class="hint" id="ghTokenAutoState"></span>
      <button type="button" class="btn btn-ghost btn-sm" id="ghTokenVerifyBtn">重新验证</button>
    </div>
  </div>
  <div class="store-tools">
    <input type="text" class="search" id="storeSearch" placeholder="搜索项目名称、介绍、GitHub 仓库…">
    <select id="storeCategory"></select>
    <button type="button" class="btn btn-ghost btn-sm" id="syncGithubBtn">同步 GitHub 信息</button>
    <button type="button" class="btn btn-ghost btn-sm" id="importRepoBtn">从 GitHub 仓库导入</button>
    <button type="button" class="btn btn-ghost btn-sm" id="goDeployBtn">查看部署日志</button>
  </div>
  <div class="store-layout">
    <div>
      <div class="hint" id="storeAccelHint" style="margin-bottom:6px"></div>
      <div class="hint" style="margin-bottom:8px" id="storeCount">正在加载项目目录…</div>
      <div class="app-list" id="appList"></div>
    </div>
    <section class="detail" id="appDetail">
      <div class="sp-empty">选择左侧项目查看介绍与一键安装</div>
    </section>
  </div>
</main>

<main id="tabHub" hidden>
  <div class="store-tools">
    <input type="text" class="search" id="hubSearch" placeholder="在镜像目录中筛选，或输入镜像名（如 nginx:1.27、linuxserver/plex）后点「读取镜像」">
    <select id="hubCategory"></select>
    <button type="button" class="btn btn-ghost btn-sm" id="hubResolveBtn">读取镜像</button>
    <button type="button" class="btn btn-ghost btn-sm" id="hubOnlineBtn">搜索全部镜像</button>
    <button type="button" class="btn btn-ghost btn-sm" id="mirrorToggleBtn">镜像仓库设置</button>
    <button type="button" class="btn btn-ghost btn-sm" id="hubGoDeployBtn">查看部署日志</button>
  </div>
  <div class="mirror-box" id="mirrorBox" hidden>
    <div class="mirror-head">
      <span class="mirror-title">国内镜像仓库地址（可选）</span>
      <span class="hint" id="mirrorSummary">正在探测国内镜像仓库（读取镜像标签与清单）…</span>
      <button type="button" class="btn btn-ghost btn-sm" id="mirrorSelectAllBtn">勾选全部可用</button>
      <button type="button" class="btn btn-ghost btn-sm" id="mirrorClearBtn">取消全选</button>
      <button type="button" class="btn btn-ghost btn-sm" id="mirrorRefreshBtn">重新测速</button>
      <button type="button" class="btn btn-ghost btn-sm" id="mirrorCopyAllBtn">复制全部地址</button>
      <button type="button" class="btn btn-ghost btn-sm" id="mirrorCopyJsonBtn">复制 daemon.json</button>
    </div>
    <div class="mirror-list" id="mirrorList"></div>
    <div class="gh-token-bar" id="hubAuthBar">
      <div class="gh-auth-row">
        <span class="gh-auth-title">仓库账号（可选）</span>
        <button type="button" class="btn btn-primary btn-sm" id="hubLoginBtn">登录获取仓库 Token</button>
        <span class="hub-auth-chip" id="hubAuthChip" hidden></span>
        <button type="button" class="btn btn-ghost btn-sm" id="hubLogoutBtn" hidden>退出登录</button>
        <span class="hint" id="hubAuthState">无需登录即可浏览、筛选并一键安装全部 Docker Hub 镜像；登录 Docker Hub 或毫秒镜像账号仅用于自动获取仓库 Token（更高拉取配额 / 私有仓库 / 镜像站登录通道）</span>
      </div>
    </div>
  </div>
  <div class="store-layout">
    <div>
      <div class="hint" id="hubAccelHint" style="margin-bottom:6px"></div>
      <div class="hint" style="margin-bottom:8px" id="hubCount">正在显示内置精选镜像，并加载全部镜像目录…</div>
      <div class="app-list" id="hubList"></div>
      <div class="hub-more" id="hubMoreBar" hidden></div>
    </div>
    <section class="detail" id="hubDetail">
      <div class="sp-empty">选择左侧镜像查看介绍并一键安装</div>
    </section>
  </div>
</main>

<div class="modal" id="ghModal" aria-hidden="true">
  <div class="panel sm">
    <div class="head"><span>从 GitHub 搜索 / 导入 Docker 项目</span><button class="btn btn-ghost btn-sm" id="closeGhBtn">关闭</button></div>
    <div class="gh-body">
      <div class="field">
        <label>搜索 GitHub 公开仓库（关键词，或 GitHub 语法如 stars:&gt;500 topic:docker-compose）</label>
        <div class="row">
          <input type="text" id="ghSearchInput" placeholder="例如 immich、音乐服务器、备份，回车搜索">
          <button type="button" class="btn btn-primary" id="ghSearchBtn" style="flex:0 0 auto">搜索仓库</button>
        </div>
      </div>
      <div id="ghSearchList"></div>
      <div class="field">
        <label>或直接填 GitHub 仓库地址 / owner/repo</label>
        <div class="row">
          <input type="text" id="ghRepoInput" placeholder="例如 jellyfin/jellyfin 或 https://github.com/jellyfin/jellyfin">
          <button type="button" class="btn btn-ghost" id="ghQueryBtn" style="flex:0 0 auto">读取项目</button>
        </div>
      </div>
      <div id="ghResult"><div class="hint">搜索或填入仓库后，读取真实项目介绍与根目录 Compose 文件。</div></div>
    </div>
  </div>
</div>

<div class="modal" id="ghOauthModal" aria-hidden="true">
  <div class="panel sm">
    <div class="head"><span>GitHub 账号授权登录（OAuth Device Flow）</span><button type="button" class="btn btn-ghost btn-sm" id="closeGhOauthBtn">关闭</button></div>
    <div class="gh-body">
      <div class="oauth-warn" id="ghOauthBlocked" hidden>
        <div id="ghOauthBlockedText"></div>
        <div class="actions">
          <button type="button" class="btn btn-ghost btn-sm" id="ghOauthUnblockBtn">一键解除 hosts 屏蔽（需管理员授权）</button>
          <span class="hint" id="ghOauthUnblockState" style="margin:0"></span>
        </div>
      </div>

      <div id="ghOauthStepClient">
        <div class="status ok" id="ghOauthBuiltinNote" hidden style="margin-bottom:8px"></div>
        <div class="oauth-steps" id="ghOauthSteps">
          首次使用只需 3 步准备一个 GitHub OAuth App（只用 Client ID，不保存也不上传 Client Secret）；若安装包已内置 OAuth App，这一步会自动省略：
          <ol>
            <li>点击下方按钮打开 GitHub「New OAuth App」页面并登录你的 GitHub 账号；</li>
            <li>Application name 填 <code>NAS部署助手</code>，Homepage URL 与 Authorization callback URL 都填 <code>http://127.0.0.1</code>；</li>
            <li>勾选 <b>Enable Device Flow</b>，点击 Register application，复制页面上的 <b>Client ID</b> 粘贴到下方。</li>
          </ol>
        </div>
        <div class="actions" style="margin:8px 0 12px" id="ghOauthCreateAppRow">
          <button type="button" class="btn btn-ghost btn-sm" id="ghOauthCreateAppBtn">打开 GitHub 创建 OAuth App 页面</button>
        </div>
        <div class="field">
          <label>OAuth App Client ID</label>
          <div class="row">
            <input type="text" id="ghOauthClientInput" placeholder="例如 Iv1.0123456789abcdef 或 Ov23li…" autocomplete="off" spellcheck="false">
            <button type="button" class="btn btn-primary" id="ghOauthStartBtn" style="flex:0 0 auto">获取授权码</button>
          </div>
        </div>
        <div class="hint" id="ghOauthClientHint"></div>
      </div>

      <div id="ghOauthStepCode" hidden>
        <div class="hint" id="ghOauthCodeHint" style="margin-top:0">在 GitHub 授权页输入下面的一次性授权码：</div>
        <div class="oauth-code-row">
          <span class="oauth-code" id="ghOauthCode">----</span>
          <button type="button" class="btn btn-primary btn-sm" id="ghOauthCopyCodeBtn">复制授权码</button>
          <button type="button" class="btn btn-primary btn-sm" id="ghOauthOpenVerifyBtn">打开 GitHub 授权页面</button>
        </div>
        <div class="oauth-status" id="ghOauthFlowState">等待获取授权码…</div>
        <div class="hint" id="ghOauthVerifyHint" style="margin:2px 0 6px"></div>
        <div class="hint">在打开的 GitHub 页面粘贴授权码并点击 Authorize 即可；本窗口会自动查询授权结果，成功后自动完成登录。检测到 hosts 屏蔽时，会自动用内置加速通道在独立浏览器窗口打开授权页（不受 hosts 影响，首次需在该窗口登录 GitHub 账号）；也可用手机或其他设备访问 <b>github.com/login/device</b> 输入授权码，同样能完成登录。</div>
        <div class="actions">
          <button type="button" class="btn btn-ghost btn-sm" id="ghOauthRestartBtn">重新获取授权码</button>
          <button type="button" class="btn btn-ghost btn-sm" id="ghOauthChangeClientBtn">修改 Client ID</button>
        </div>
      </div>

      <div id="ghOauthStepDone" hidden>
        <div class="status ok" id="ghOauthDoneMsg">GitHub 授权登录成功</div>
        <div class="hint" id="ghOauthDoneHint">已获得只读访问权限（read:user），GitHub 商店与公开仓库搜索会自动使用你的账号配额（5000 次/小时）。</div>
        <div class="actions">
          <button type="button" class="btn btn-primary btn-sm" id="ghOauthDoneBtn">完成</button>
        </div>
      </div>
    </div>
  </div>
</div>

<div class="modal" id="hubLoginModal" aria-hidden="true">
  <div class="panel sm">
    <div class="head"><span>登录仓库账号（获取仓库 Token）</span><button type="button" class="btn btn-ghost btn-sm" id="closeHubLoginBtn">关闭</button></div>
    <div class="gh-body">
      <div class="oauth-steps">
        登录成功后，客户端会用该账号向对应仓库的认证服务换取 <b>仓库 Token（Registry Bearer Token）</b>，只保存在本机；
        之后读取镜像标签、清单、元数据以及拉取镜像时自动携带（登录配额 / 私有仓库 / 镜像站登录通道）。凭据只发送给对应仓库自己的认证接口。
      </div>
      <div class="field" style="margin-top:12px">
        <label>登录方式</label>
        <select id="hubLoginProvider"></select>
      </div>
      <div class="hint" id="hubLoginProviderHint"></div>
      <div class="field" style="margin-top:10px">
        <label>用户名</label>
        <input type="text" id="hubLoginUser" autocomplete="off" spellcheck="false" placeholder="账号用户名">
      </div>
      <div class="field">
        <label id="hubLoginSecretLabel">Docker 密钥（用户中心创建）</label>
        <input type="password" id="hubLoginSecret" autocomplete="off" spellcheck="false" placeholder="请输入密码 / Docker 密钥 / 个人访问令牌（PAT）">
      </div>
      <div class="actions">
        <button type="button" class="btn btn-primary" id="hubLoginSubmitBtn">登录并获取仓库 Token</button>
        <span class="hint" id="hubLoginState" style="margin:0"></span>
      </div>
    </div>
  </div>
</div>

<div class="modal" id="dirModal" aria-hidden="true">
  <div class="panel">
    <div class="head"><span>选择存储位置</span><button class="btn btn-ghost btn-sm" id="closeModalBtn">关闭</button></div>
    <div class="sp-picker">
      <aside class="sp-side">
        <div class="cap">存储空间</div>
        <div id="spaceList"><div class="hint" style="padding:0 8px">正在读取…</div></div>
      </aside>
      <div class="sp-main">
        <div class="sp-bar">
          <button type="button" class="btn btn-ghost" id="upBtn" title="返回上一级">↑</button>
          <div class="sp-path" id="pathBar">/</div>
          <button type="button" class="btn btn-ghost" id="refreshBtn">刷新</button>
          <button type="button" class="btn btn-primary" id="newFolderBtn">新建文件夹</button>
        </div>
        <div class="sp-new" id="newFolderBar">
          <input type="text" id="newFolderName" placeholder="输入新文件夹名称">
          <button type="button" class="btn btn-primary" id="createFolderBtn">创建</button>
          <button type="button" class="btn btn-ghost" id="cancelFolderBtn">取消</button>
        </div>
        <div class="sp-table">
          <div class="sp-th"><span></span><span>名称</span><span>大小</span><span>修改时间</span></div>
          <div class="sp-rows" id="dirList"><div class="sp-empty">正在读取…</div></div>
        </div>
        <div class="sp-foot">
          <span id="selectedInfo">选中 0 项</span>
          <div class="btns">
            <button type="button" class="btn btn-ghost" id="cancelModalBtn">取消</button>
            <button type="button" class="btn btn-primary" id="confirmModalBtn">确定</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</div>

<script>
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const logbox = $('logbox');
let lastLogId = 0;
let running = false;

function setStatus(text, cls='') {
  $('status').className = 'status ' + cls;
  $('status').innerHTML = text;
}
// 界面异常统一记录并把最近一条显示到状态栏，避免初始化失败时界面静默空白、无从排查
window.__uiErrors = window.__uiErrors || [];
function uiError(msg) {
  const text = String((msg && msg.message) || msg || '').trim();
  if (!text) return;
  window.__uiErrors.push(text);
  try { console.error('[界面异常]', text); } catch (e) {}
  try {
    const el = $('status');
    if (el) { el.className = 'status err'; el.textContent = '界面异常：' + text; }
  } catch (e) {}
}
window.addEventListener('error', e => { if (e && e.message) uiError(e.message); });
window.addEventListener('unhandledrejection', e => {
  const r = e && e.reason;
  uiError((r && (r.message || r)) || '未处理的异步异常');
});
// pywebview 在页面加载完成后才注入 window.pywebview 并派发 pywebviewready 事件，
// 页面脚本执行时它还不存在：所有后端接口调用都要等它就绪，否则启动初始化会整体中断
const apiReady = new Promise(resolve => {
  const hasApi = () => !!(window.pywebview && window.pywebview.api && Object.keys(window.pywebview.api).length > 0);
  if (hasApi()) { resolve(); return; }
  let done = false;
  let timer = null;
  const finish = () => {
    if (done) return;
    done = true;
    if (timer) clearInterval(timer);
    resolve();
  };
  window.addEventListener('pywebviewready', finish, { once: true });
  timer = setInterval(() => { if (hasApi()) finish(); }, 80);
  setTimeout(finish, 20000);
});
function appendLog(item) {
  const div = document.createElement('div');
  div.innerHTML = `<span class="t">[${esc(item.t)}]</span><span class="${esc(item.level)}">${esc(item.msg)}</span>`;
  logbox.appendChild(div);
  logbox.scrollTop = logbox.scrollHeight;
}
function fields() {
  return {
    host: $('host').value.trim(),
    port: parseInt($('port').value.trim(), 10),
    user: $('user').value.trim(),
    pwd: $('pwd').value,
    installDir: $('installDir').value.trim(),
    code: $('deployCode').value,
  };
}
function checkConnFields(f, needDir) {
  if (!f.host || !f.port || !f.user || !f.pwd) { setStatus('请填写 NAS 地址、SSH 端口、用户名和密码', 'err'); return false; }
  if (needDir && !f.installDir.startsWith('/')) { setStatus('安装目录必须是 NAS 上的绝对路径（以 / 开头）', 'err'); return false; }
  return true;
}
// 调用后端接口并加超时保护：后端网络慢或浏览器桥接无响应时也一定会结束，界面不会被「正在加载…」卡死
function apiCall(name, ms, ...args) {
  return new Promise((resolve, reject) => {
    let done = false;
    const limit = Math.max(50, Number(ms) || 15000);
    const timer = setTimeout(() => {
      if (done) return;
      done = true;
      reject(new Error(`请求 ${name} 超时（${(limit / 1000).toFixed(limit < 1000 ? 1 : 0)} 秒无响应）`));
    }, limit);
    Promise.resolve()
      .then(() => apiReady)
      .then(() => pywebview.api[name](...args))
      .then(v => { if (done) return; done = true; clearTimeout(timer); resolve(v); },
            e => { if (done) return; done = true; clearTimeout(timer); reject(e); });
  });
}

async function pollLogs() {
  try {
    const data = await pywebview.api.poll_logs();
    for (const item of data.logs) appendLog(item);
    const st = await pywebview.api.get_status();
    if (st.state === 'running' && !running) {
      running = true;
      $('startBtn').disabled = true;
      $('startBtn').textContent = '部署中…';
      setStatus('正在自动部署，请等待…', 'running');
    } else if (st.state !== 'running' && running) {
      running = false;
      $('startBtn').disabled = false;
      $('startBtn').textContent = '开始自动部署';
    }
    if (st.state === 'done') {
      const link = st.url
        ? `访问 <a href="${esc(st.url)}" target="_blank">${esc(st.url)}</a>`
        : (st.endpoint ? `端口 ${esc(st.endpoint)}（TCP 服务，无网页界面）` : '容器已启动');
      setStatus(`部署成功：${link} ｜ 容器 ${esc(st.container)} ｜ 目录 ${esc(st.install_dir)}`, 'ok');
    } else if (st.state === 'error') {
      setStatus('部署失败：' + esc(st.summary), 'err');
    }
  } catch (e) {}
}

$('testBtn').addEventListener('click', async () => {
  const f = fields();
  if (!checkConnFields(f, false)) return;
  setStatus('正在测试 SSH 与 Docker 环境…', 'running');
  try {
    const r = await pywebview.api.test_connection(f.host, f.port, f.user, f.pwd);
    if (r.ok) setStatus(`连接成功：${esc(r.arch)} ｜ Docker ${esc(r.docker_version)} ｜ 现有容器 ${r.containers.length} 个`, 'ok');
    else setStatus('连接失败：' + esc(r.error), 'err');
  } catch (e) { setStatus('连接异常：' + esc(String(e)), 'err'); }
});

$('startBtn').addEventListener('click', async () => {
  const f = fields();
  if (!checkConnFields(f, true)) return;
  if (!f.code.trim()) { setStatus('请粘贴部署代码', 'err'); return; }
  $('logbox').innerHTML = '';
  setStatus('正在启动自动部署…', 'running');
  const r = await pywebview.api.start_deploy(f.host, f.port, f.user, f.pwd, f.installDir, f.code);
  if (!r.ok) setStatus('无法启动部署：' + esc(r.error), 'err');
});

$('resetCodeBtn').addEventListener('click', async () => {
  $('deployCode').value = await pywebview.api.default_code();
  setStatus('已恢复默认部署代码', '');
});

const Picker = {
  conn: null, spaces: [], space: null, current: '/', parent: null, selected: '',

  open() {
    this.conn = fields();
    this.spaces = []; this.space = null; this.current = '/'; this.parent = null; this.selected = '';
    $('dirModal').classList.add('show');
    $('dirModal').setAttribute('aria-hidden', 'false');
    $('newFolderBar').classList.remove('show');
    $('spaceList').innerHTML = '<div class="hint" style="padding:0 8px">正在读取…</div>';
    $('dirList').innerHTML = '<div class="sp-empty">正在读取存储空间…</div>';
    this.load();
  },

  close() {
    $('dirModal').classList.remove('show');
    $('dirModal').setAttribute('aria-hidden', 'true');
    $('newFolderBar').classList.remove('show');
  },

  async load() {
    const c = this.conn;
    try {
      const spaces = await pywebview.api.storage_spaces(c.host, c.port, c.user, c.pwd);
      this.spaces = spaces || [];
      if (!this.spaces.length) {
        $('spaceList').innerHTML = '<div class="hint" style="padding:0 8px">未检测到存储空间</div>';
        $('dirList').innerHTML = '<div class="sp-empty">未检测到可浏览的存储空间</div>';
        return;
      }
      this.renderSpaces();
      const prefix = c.installDir || '';
      let best = this.spaces[0];
      for (const s of this.spaces) {
        if (prefix === s.path || prefix.startsWith(s.path + '/')) {
          if (s.path.length > best.path.length) best = s;
        }
      }
      this.space = best;
      this.renderSpaces();
      await this.browse(best.path);
      if (prefix.startsWith(best.path + '/')) {
        const parent = prefix.slice(0, prefix.lastIndexOf('/'));
        if (parent.startsWith(best.path)) {
          await this.browse(parent);
          this.select(prefix);
        }
      }
    } catch (e) {
      $('spaceList').innerHTML = '<div class="hint" style="padding:0 8px">读取失败</div>';
      $('dirList').innerHTML = `<div class="sp-empty">读取存储空间失败：${esc(String(e))}</div>`;
    }
  },

  renderSpaces() {
    $('spaceList').innerHTML = this.spaces.map((s, i) =>
      `<div class="sp-item ${this.space && this.space.path === s.path ? 'active' : ''}" data-idx="${i}" title="${esc(s.path)}">
         <div class="n">${esc(s.name)}</div><div class="d">${esc(s.desc || s.path)}</div>
       </div>`
    ).join('');
  },

  async browse(path) {
    const c = this.conn;
    $('pathBar').textContent = path;
    $('dirList').innerHTML = '<div class="sp-empty">正在读取…</div>';
    try {
      const dirs = await pywebview.api.browse_dirs(c.host, c.port, c.user, c.pwd, path);
      this.current = path;
      this.parent = path.length > 1 ? path.slice(0, path.lastIndexOf('/')) || '/' : null;
      $('upBtn').disabled = this.parent === null;
      $('pathBar').textContent = path;
      this.renderRows(dirs || []);
    } catch (e) {
      $('dirList').innerHTML = `<div class="sp-empty">读取目录失败：${esc(String(e))}</div>`;
    }
  },

  renderRows(dirs) {
    if (!dirs.length) { $('dirList').innerHTML = '<div class="sp-empty">（此目录暂无子文件夹）</div>'; }
    else {
      $('dirList').innerHTML = dirs.map(d =>
        `<div class="sp-row ${this.selected === d.path ? 'active' : ''}" data-path="${esc(d.path)}" title="双击进入：${esc(d.name)}">
           <span><input type="checkbox" ${this.selected === d.path ? 'checked' : ''} data-check="${esc(d.path)}"></span>
           <span class="name">📁 ${esc(d.name)}</span>
           <span class="muted">${esc(d.size || '-')}</span>
           <span class="muted">${esc(d.mtime || '')}</span>
         </div>`
      ).join('');
    }
    this.updateInfo();
  },

  select(path) {
    this.selected = path;
    $('dirList').querySelectorAll('.sp-row').forEach(row => {
      const on = row.dataset.path === path;
      row.classList.toggle('active', on);
      const cb = row.querySelector('input[type=checkbox]');
      if (cb) cb.checked = on;
    });
    this.updateInfo();
  },

  updateInfo() {
    $('selectedInfo').textContent = this.selected ? `选中 1 项：${this.selected}` : '选中 0 项';
  },

  async createFolder() {
    const name = $('newFolderName').value.trim();
    if (!name) return;
    const c = this.conn;
    try {
      const created = await pywebview.api.create_dir(c.host, c.port, c.user, c.pwd, this.current, name);
      $('newFolderBar').classList.remove('show');
      $('newFolderName').value = '';
      await this.browse(this.current);
      if (created && created.path) this.select(created.path);
    } catch (e) {
      $('dirList').insertAdjacentHTML('afterbegin',
        `<div class="sp-empty" style="color:var(--err);padding:8px">创建失败：${esc(String(e))}</div>`);
    }
  },

  confirm() {
    const target = this.selected || this.current;
    $('installDir').value = target;
    this.close();
  }
};

$('browseBtn').addEventListener('click', () => Picker.open());
$('closeModalBtn').addEventListener('click', () => Picker.close());
$('cancelModalBtn').addEventListener('click', () => Picker.close());
$('confirmModalBtn').addEventListener('click', () => Picker.confirm());
$('dirModal').addEventListener('click', e => { if (e.target === $('dirModal')) Picker.close(); });
$('upBtn').addEventListener('click', () => { if (Picker.parent) Picker.browse(Picker.parent); });
$('refreshBtn').addEventListener('click', () => Picker.browse(Picker.current));
$('spaceList').addEventListener('click', e => {
  const item = e.target.closest('.sp-item');
  if (!item) return;
  Picker.space = Picker.spaces[Number(item.dataset.idx)];
  Picker.selected = '';
  Picker.renderSpaces();
  Picker.browse(Picker.space.path);
});
$('dirList').addEventListener('change', e => {
  const cb = e.target.closest('input[data-check]');
  if (cb) Picker.select(cb.checked ? cb.dataset.check : '');
});
$('dirList').addEventListener('click', e => {
  if (e.target.closest('input[data-check]')) return;
  const row = e.target.closest('.sp-row');
  if (row) Picker.select(row.dataset.path);
});
$('dirList').addEventListener('dblclick', e => {
  if (e.target.closest('input[data-check]')) return;
  const row = e.target.closest('.sp-row');
  if (row) Picker.browse(row.dataset.path);
});
$('newFolderBtn').addEventListener('click', () => {
  $('newFolderBar').classList.toggle('show');
  if ($('newFolderBar').classList.contains('show')) $('newFolderName').focus();
});
$('cancelFolderBtn').addEventListener('click', () => {
  $('newFolderBar').classList.remove('show');
  $('newFolderName').value = '';
});
$('createFolderBtn').addEventListener('click', () => Picker.createFolder());
$('newFolderName').addEventListener('keydown', e => {
  if (e.key === 'Enter') Picker.createFolder();
  if (e.key === 'Escape') $('newFolderBar').classList.remove('show');
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    if ($('dirModal').classList.contains('show')) Picker.close();
    if ($('ghModal').classList.contains('show')) GhImport.close();
    if ($('ghOauthModal').classList.contains('show')) GhOauth.close();
    if ($('hubLoginModal').classList.contains('show')) HubAuth.close();
  }
});

function showTab(name) {
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  $('tabDeploy').hidden = name !== 'deploy';
  $('tabStore').hidden = name !== 'store';
  $('tabHub').hidden = name !== 'hub';
}
document.querySelectorAll('.tab').forEach(btn => btn.addEventListener('click', () => {
  showTab(btn.dataset.tab);
  if (btn.dataset.tab === 'hub' && typeof Hub !== 'undefined' && Hub.onOpen) Hub.onOpen();
}));
$('goDeployBtn').addEventListener('click', () => showTab('deploy'));

const CATEGORIES = ['全部','影音媒体','下载同步','效率文档','系统运维','网络安全','开发存储'];
const fmtStars = n => n >= 1000 ? (n / 1000).toFixed(1).replace(/\.0$/, '') + 'k' : String(n || 0);
const fmtNum = n => Number(n || 0).toLocaleString('en-US');

const GhToken = {
  apply(r) {
    if (!r) return;
    const input = $('ghTokenInput'), box = $('ghTokenState');
    if (input && r.configured) input.placeholder = `已保存：${r.masked || ''}（留空不修改，可粘贴新 Token 替换）`;
    if (!box) return;
    let txt = r.configured ? `当前：${r.masked || '已配置'}` : '未配置（匿名 API 每 IP 每小时 60 次，容易被限流 403）';
    if (r.message) txt += ' · ' + r.message;
    box.textContent = txt;
    box.style.color = r.valid === false ? '#b91c1c' : '';
  },
  async init() {
    try {
      const r = await pywebview.api.github_token_get();
      this.apply(r);
    } catch (e) { /* 读取 Token 状态失败时保持默认提示 */ }
  },
  async save(clear) {
    const input = $('ghTokenInput');
    const token = clear ? '' : input.value.trim();
    if (!clear && !token) { setStatus('请先粘贴 GitHub Token（ghp_... 或 github_pat_...）再保存', 'err'); return; }
    const btn = $('ghTokenSaveBtn');
    btn.disabled = true; btn.textContent = '验证中…';
    try {
      const r = await pywebview.api.github_token_save(token);
      if (r && r.ok) {
        input.value = '';
        input.placeholder = r.configured ? `已保存：${r.masked}（留空不修改）` : 'ghp_... 或 github_pat_...';
        this.apply({ configured: !!r.configured, masked: r.masked || '', valid: true, message: r.message || '' });
        setStatus(r.configured ? 'GitHub Token 验证通过并已保存，正在重新同步商店信息…' : '已清除 GitHub Token，恢复匿名访问', 'ok');
        if (r.configured) Store.sync(true);
        GhOauth.refresh();
      } else {
        const msg = String((r && r.error) || '保存失败');
        const box = $('ghTokenState');
        if (box) { box.textContent = msg; box.style.color = '#b91c1c'; }
        setStatus('GitHub Token 保存失败：' + esc(msg), 'err');
      }
    } catch (e) {
      setStatus('GitHub Token 保存异常：' + esc(String(e)), 'err');
    } finally { btn.disabled = false; btn.textContent = '保存并验证'; }
  },
  async verify() {
    const btn = $('ghTokenVerifyBtn'), st = $('ghTokenAutoState');
    if (btn) { btn.disabled = true; btn.textContent = '验证中…'; }
    try {
      const r = await pywebview.api.github_token_verify();
      if (r && r.configured) {
        const txt = r.message || (r.valid === true ? '访问令牌已验证' : r.valid === false ? '访问令牌已失效，请重新授权登录' : '暂时无法验证访问令牌，稍后再试');
        if (st) { st.textContent = txt; st.style.color = r.valid === true ? '#166534' : (r.valid === false ? '#b91c1c' : ''); }
        setStatus('GitHub 访问令牌校验：' + txt, r.valid === true ? 'ok' : 'warn');
        GhOauth.refresh();
      } else {
        setStatus('尚未保存 GitHub 访问令牌', 'warn');
      }
    } catch (e) {
      setStatus('校验 GitHub 访问令牌失败：' + String(e), 'err');
    } finally { if (btn) { btn.disabled = false; btn.textContent = '重新验证'; } }
  },
};

const GhOauth = {
  status: null,
  pollTimer: 0,
  opened: false,
  step(name) {
    $('ghOauthStepClient').hidden = name !== 'client';
    $('ghOauthStepCode').hidden = name !== 'code';
    $('ghOauthStepDone').hidden = name !== 'done';
  },
  applyStatus(r) {
    if (!r || r.ok === false) return;
    this.status = r;
    const user = r.user || null;
    const chip = $('ghOauthUser'), login = $('ghOauthLoginBtn'), logout = $('ghOauthLogoutBtn'), state = $('ghOauthState');
    const autoRow = $('ghTokenAutoRow'), manualRow = $('ghTokenManualRow');
    if (r.mode === 'oauth' && user && user.login) {
      chip.hidden = false;
      chip.textContent = '已登录：' + user.login + (user.name ? '（' + user.name + '）' : '');
      login.hidden = true; logout.hidden = false;
      state.textContent = '已通过 GitHub 授权登录' + (r.masked ? '（' + r.masked + '）' : '') + '，访问令牌已自动保存到本机，商店与内置精选同步自动携带（5000 次/小时）';
      // 已用 GitHub 授权自动获取并保存令牌：隐藏手动填写/保存并验证输入框，改为只读的自动令牌状态
      if (autoRow) autoRow.hidden = false;
      if (manualRow) manualRow.hidden = true;
      if ($('ghTokenAutoChip')) $('ghTokenAutoChip').textContent = '已自动保存' + (r.masked ? ' ' + r.masked : '');
      const ast = $('ghTokenAutoState');
      if (ast) {
        const valid = r.token_valid;
        ast.style.color = valid === true ? '#166534' : (valid === false ? '#b91c1c' : '');
        ast.textContent = valid === true
          ? ((r.token_message || '访问令牌已验证') + (r.saved_at ? '，本机保存于 ' + r.saved_at : '') + '；无需手动填写')
          : (r.token_message || (valid === false ? '访问令牌已失效，请重新授权登录' : '访问令牌已随授权自动保存，正在验证…'));
      }
      if ($('ghTokenVerifyBtn')) { $('ghTokenVerifyBtn').hidden = false; $('ghTokenVerifyBtn').disabled = false; $('ghTokenVerifyBtn').textContent = '重新验证'; }
    } else {
      chip.hidden = true; logout.hidden = true; login.hidden = false;
      if (autoRow) autoRow.hidden = true;
      if (manualRow) manualRow.hidden = false;
      state.textContent = r.configured
        ? '当前使用手动填写的 Token（' + (r.masked || '') + '），推荐改用 GitHub 授权登录'
        : '授权登录后以你的 GitHub 账号访问公共仓库（5000 次/小时，不再被匿名限额 403 拦截）';
    }
  },
  blockedHtml() {
    const st = this.status || {};
    const box = $('ghOauthBlocked'), txt = $('ghOauthBlockedText');
    if (!box || !txt) return;
    const blockedMain = st.hosts_block || '';
    const blockedApi = st.hosts_block_api || '';
    if (!blockedMain && !blockedApi) { box.hidden = true; return; }
    box.hidden = false;
    box.classList.remove('ok');
    const which = blockedMain ? 'github.com' : 'api.github.com';
    txt.textContent = '检测到本机 hosts 把 ' + which + ' 指向 127.0.0.1（第三方屏蔽列表）：系统默认浏览器打不开 GitHub 授权页。'
      + '点「获取授权码」后会自动用内置加速通道在独立浏览器窗口打开授权页（不受 hosts 影响，无需改 hosts）。'
      + '也可点右侧按钮注释掉 GitHub 相关屏蔽条目恢复默认浏览器访问（会弹出系统管理员 UAC 确认，修改前自动备份 hosts）。';
    $('ghOauthUnblockBtn').hidden = false;
  },
  async refresh() {
    try {
      const r = await pywebview.api.github_oauth_status();
      this.applyStatus(r);
      if (r && r.ok) this.blockedHtml();
    } catch (e) { /* 状态读取失败时保持默认提示 */ }
  },
  async open() {
    this.stopPoll();
    $('ghOauthModal').classList.add('show');
    $('ghOauthModal').setAttribute('aria-hidden', 'false');
    $('ghOauthClientHint').textContent = '';
    $('ghOauthUnblockState').textContent = '';
    $('ghOauthVerifyHint').textContent = '';
    $('ghOauthFlowState').className = 'oauth-status';
    await this.refresh();
    const st = this.status || {};
    const input = $('ghOauthClientInput');
    const builtin = st.client_id_source === 'builtin';
    const srcLabel = {env: '来自环境变量', file: '来自本地配置', builtin: '已内置在安装包中'};
    if (st.client_id) input.value = st.client_id;
    $('ghOauthBuiltinNote').hidden = !builtin;
    $('ghOauthSteps').hidden = !!builtin;
    $('ghOauthCreateAppRow').hidden = !!builtin;
    if (builtin) {
      $('ghOauthBuiltinNote').textContent = '已内置 GitHub OAuth App（Client ID：' + st.client_id + '），直接点「获取授权码」即可登录，无需创建应用。';
    }
    $('ghOauthStartBtn').textContent = st.client_id ? '获取授权码' : '保存并获取授权码';
    $('ghOauthOpenVerifyBtn').textContent = st.hosts_block ? '用加速窗口打开 GitHub 授权页' : '打开 GitHub 授权页面';
    if (st.client_id) $('ghOauthClientHint').textContent = '已保存 Client ID：' + st.client_id + '（' + (srcLabel[st.client_id_source] || '来自本地配置') + '），可直接点击「获取授权码」。';
    if (st.mode === 'oauth' && st.user && st.user.login) {
      $('ghOauthClientHint').textContent = '当前已登录 GitHub：' + st.user.login + '；重新授权会覆盖当前登录。';
    }
    this.step('client');
  },
  close(silent) {
    this.stopPoll();
    $('ghOauthModal').classList.remove('show');
    $('ghOauthModal').setAttribute('aria-hidden', 'true');
    if (!silent) { try { pywebview.api.github_oauth_cancel(); } catch (e) { /* 忽略 */ } }
  },
  stopPoll() {
    if (this.pollTimer) { clearInterval(this.pollTimer); this.pollTimer = null; }
  },
  setFlowState(text, kind) {
    const el = $('ghOauthFlowState');
    el.textContent = text;
    el.className = 'oauth-status' + (kind ? ' ' + kind : '');
  },
  async start(clientId) {
    const cid = String(clientId == null ? $('ghOauthClientInput').value : clientId).trim();
    const hint = $('ghOauthClientHint');
    if (!cid && !(this.status && this.status.client_id)) {
      hint.style.color = '#b91c1c';
      hint.textContent = '请先填写 GitHub OAuth App 的 Client ID';
      return;
    }
    const btn = $('ghOauthStartBtn');
    btn.disabled = true; btn.textContent = '正在申请授权码…';
    hint.style.color = ''; hint.textContent = '';
    try {
      const r = await pywebview.api.github_oauth_start(cid);
      if (r && r.ok && r.status === 'pending') {
        $('ghOauthCode').textContent = r.user_code || '';
        $('ghOauthVerifyHint').textContent = '';
        this.setFlowState('等待在 GitHub 授权页输入授权码并确认…');
        $('ghOauthClientInput').value = r.client_id || cid;
        this.step('code');
        this.opened = false;
        this.startPoll();
        this.openVerify(true, !!(this.status && this.status.hosts_block));
      } else {
        hint.style.color = '#b91c1c';
        hint.textContent = (r && (r.error || r.message)) || '获取授权码失败';
        setStatus('GitHub 授权失败：' + String((r && r.error) || '未知错误'), 'err');
      }
    } catch (e) {
      hint.style.color = '#b91c1c';
      hint.textContent = '获取授权码异常：' + String(e);
    } finally {
      btn.disabled = false;
      btn.textContent = '获取授权码';
    }
  },
  async openVerify(auto, preferProxy) {
    const hint = $('ghOauthVerifyHint');
    try {
      const r = await pywebview.api.github_oauth_open_verify(!!preferProxy);
      if (r && hint) {
        if (r.mode === 'proxy' && r.opened !== false) {
          hint.style.color = '#166534';
          hint.textContent = r.message || '已通过内置加速通道在独立浏览器窗口打开 GitHub 授权页（不受 hosts 屏蔽影响）';
          this.opened = true;
        } else if (r.opened === false) {
          hint.style.color = '#b45309';
          hint.textContent = '浏览器未能自动打开，请手动复制地址 ' + (r.url || 'https://github.com/login/device') + ' 打开，或用手机访问 github.com/login/device 输入上方授权码';
        } else {
          hint.style.color = '';
          hint.textContent = r.message || '已在浏览器打开 GitHub 授权页';
          if (!auto || r.ok) this.opened = true;
        }
      }
    } catch (e) { /* 打开浏览器失败不影响授权码展示 */ }
  },
  startPoll() {
    this.stopPoll();
    this.poll();
    this.pollTimer = setInterval(() => this.poll(), 2000);
  },
  async poll() {
    if (!$('ghOauthModal').classList.contains('show')) { this.stopPoll(); return; }
    try {
      const r = await pywebview.api.github_oauth_poll();
      if (!r) return;
      if (r.status === 'pending') {
        const left = r.expires_in ? Math.max(0, Math.floor((r.expires_in - 1) / 60)) : 0;
        const msg = r.message || '等待在 GitHub 授权页确认授权…';
        this.setFlowState(msg + (r.expires_in ? '（授权码约 ' + left + ' 分钟内有效）' : ''));
        return;
      }
      if (r.status === 'success') {
        this.stopPoll();
        const st = await pywebview.api.github_oauth_status();
        const masked = (st && st.masked) || r.token_masked || '';
        if (st && !st.masked && masked) st.masked = masked;
        this.applyStatus(st);
        const u = r.user || (st && st.user) || {};
        $('ghOauthDoneMsg').textContent = 'GitHub 授权登录成功' + (u.login ? '：' + u.login : '')
          + (masked ? '，访问令牌已自动保存（' + masked + '）' : '，访问令牌已自动保存到本机');
        this.step('done');
        setStatus('GitHub 账号 ' + (u.login || '') + ' 授权登录成功，已自动获取并保存访问令牌' + (masked ? '（' + masked + '）' : '')
          + '，正在使用你的账号配额同步内置精选…', 'ok');
        if (typeof Store !== 'undefined' && Store.sync) Store.sync(true);
        try { const tk = await pywebview.api.github_token_get(); GhToken.apply(tk); } catch (e) { /* 忽略 */ }
        return;
      }
      this.stopPoll();
      this.setFlowState((r.error || r.message || '授权未完成，请重试'), 'err');
      setStatus('GitHub 授权未完成：' + String(r.error || r.message || ''), 'warn');
    } catch (e) {
      this.setFlowState('查询授权状态异常：' + String(e), 'err');
    }
  },
  async logout() {
    try {
      const r = await pywebview.api.github_oauth_logout();
      if (r) this.applyStatus(r);
      if (this.status && this.status.hosts_block) this.blockedHtml();
      setStatus('已退出 GitHub 授权登录，本地 Token 已清除（恢复匿名访问）', 'ok');
      if (typeof Store !== 'undefined' && Store.sync) Store.sync(true);
    } catch (e) { setStatus('退出登录失败：' + String(e), 'err'); }
  },
  async unblock() {
    const btn = $('ghOauthUnblockBtn'), st = $('ghOauthUnblockState');
    btn.disabled = true; btn.textContent = '等待管理员授权…'; st.style.color = ''; st.textContent = '';
    try {
      const r = await pywebview.api.github_unblock_hosts();
      if (r && r.ok) {
        st.style.color = '#166534';
        st.textContent = r.message || '已解除 hosts 屏蔽';
        const after = await pywebview.api.github_oauth_status();
        this.applyStatus(after);
        const box = $('ghOauthBlocked');
        if (after && (after.hosts_block || after.hosts_block_api)) {
          box.hidden = false;
          $('ghOauthBlockedText').textContent = '仍检测到 hosts 屏蔽条目，请按提示手动处理。';
        } else {
          box.hidden = false; box.classList.add('ok');
          $('ghOauthBlockedText').textContent = '✓ hosts 屏蔽已解除，现在可以打开 GitHub 授权页并完成登录。';
          $('ghOauthUnblockBtn').hidden = true;
        }
        setStatus('hosts 中 GitHub 屏蔽条目已解除（原文件已备份）', 'ok');
      } else {
        st.style.color = '#b91c1c';
        st.textContent = (r && r.error) || '解除失败';
        btn.disabled = false; btn.textContent = '一键解除 hosts 屏蔽（需管理员授权）';
      }
    } catch (e) {
      st.style.color = '#b91c1c'; st.textContent = '解除异常：' + String(e);
      btn.disabled = false; btn.textContent = '一键解除 hosts 屏蔽（需管理员授权）';
    }
  },
};

const GH_CATS = ['全部 Docker', 'Compose 项目', '自托管 Self-hosted', '家庭实验室 Homelab', 'NAS 存储', 'Docker 镜像'];
const GH_CAT_QUERY = {
  '全部 Docker': 'docker in:name,description,readme',
  'Compose 项目': 'topic:docker-compose',
  '自托管 Self-hosted': 'topic:self-hosted',
  '家庭实验室 Homelab': 'topic:homelab',
  'NAS 存储': 'nas docker in:name,description,readme',
  'Docker 镜像': 'topic:docker-image'
};
const Store = {
  source: 'builtin',
  items: [], selected: null,
  opItems: [], opSelected: null, opLoaded: false, opLoading: false,
  opCats: ['全部'], opDetail: null, opSeq: 0,
  ghItems: [], ghSelected: '', ghDetail: null, ghSeq: 0, ghLoaded: false, ghLoading: false,
  ghPage: 1, ghTotal: 0, ghQuery: '', ghPerPage: 20,

  async init() {
    this.setCategoryOptions(CATEGORIES);
    try {
      this.items = await pywebview.api.store_catalog() || [];
    } catch (e) {
      setStatus('加载镜像商店失败：' + esc(String(e)), 'err');
      $('storeCount').textContent = '加载失败';
      return;
    }
    this.render();
    if (this.items.length) this.select(this.items[0].id);
    this.sync(false);
  },

  setCategoryOptions(list) {
    const sel = $('storeCategory');
    sel.innerHTML = list.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('');
    if (list.length) sel.value = list[0];
  },

  async setSource(src) {
    if (src === this.source) return;
    this.source = src;
    document.querySelectorAll('#storeSource .seg-btn').forEach(b => b.classList.toggle('active', b.dataset.src === src));
    $('importRepoBtn').hidden = src !== 'builtin';
    $('syncGithubBtn').textContent = src === 'onepanel' ? '刷新 1Panel 商店索引' : src === 'github' ? '刷新 GitHub 公开展示' : '同步 GitHub 信息';
    $('storeSearch').value = '';
    $('storeSearch').placeholder = src === 'onepanel'
      ? '搜索 1Panel 应用名称、简介、标识…'
      : src === 'github' ? '在 GitHub 全站搜索公开仓库，输入后回车…' : '搜索项目名称、介绍、GitHub 仓库…';
    if (src === 'onepanel') {
      this.opDetail = null;
      this.setCategoryOptions(['全部']);
      $('storeAccelHint').textContent = '';
      $('appDetail').innerHTML = '<div class="sp-empty">选择左侧应用查看介绍与一键安装</div>';
      if (!this.opLoaded) {
        await this.syncOp(false, false);
      } else {
        this.buildOpCats();
        this.render();
        if (this.opSelected) this.selectOp(this.opSelected);
      }
    } else if (src === 'github') {
      this.ghDetail = null;
      this.ghSelected = '';
      this.setCategoryOptions(GH_CATS);
      $('storeAccelHint').textContent = '';
      $('appDetail').innerHTML = '<div class="sp-empty">选择左侧仓库查看介绍与能否一键部署</div>';
      if (!this.ghLoaded) {
        await this.searchGh(false);
      } else {
        this.renderGh();
        if (this.ghSelected) this.selectGh(this.ghSelected);
      }
    } else {
      this.setCategoryOptions(CATEGORIES);
      this.render();
      if (this.selected) this.select(this.selected);
    }
  },

  buildOpCats() {
    const counts = new Map();
    this.opItems.forEach(a => (a.tags || []).forEach(t => counts.set(t, (counts.get(t) || 0) + 1)));
    const cats = Array.from(counts.entries()).sort((a, b) => b[1] - a[1]).slice(0, 14).map(x => x[0]);
    this.opCats = ['全部'].concat(cats);
    this.setCategoryOptions(this.opCats);
  },

  async sync(force) {
    const btn = $('syncGithubBtn');
    if (force) {
      btn.disabled = true; btn.textContent = '同步中…';
      setStatus('正在通过加速线路同步 GitHub 最新 Stars 与项目信息…', 'running');
    }
    try {
      const r = await pywebview.api.store_sync(!!force);
      if (r && r.items) {
        this.items = r.items;
        const auth = r.auth || null;
        const authMsg = String((auth && auth.last && auth.last.message) || '');
        if (this.source === 'builtin') {
          this.render();
          if (this.selected) this.select(this.selected);
          const line = `GitHub 加速：已同步 ${r.updated} 项${r.failed && r.failed.length ? `，${r.failed.length} 个使用内置数据` : ''}，耗时 ${r.elapsed_ms || 0} ms` +
            (r.accel && r.accel.fastest ? `，最快线路 ${r.accel.fastest}` : '') +
            (authMsg ? `；${authMsg}` : '');
          if ($('storeAccelHint')) $('storeAccelHint').textContent = line;
        }
        if (auth) GhToken.apply({ configured: auth.configured, masked: auth.masked, valid: auth.valid, message: authMsg });
        if (force) {
          if (!r.updated && authMsg) {
            const logged = !!(auth && auth.configured);
            setStatus('GitHub 信息同步未成功：' + authMsg + (logged
              ? '（已自动携带本机保存的访问令牌重试；商店仍可使用内置数据）'
              : '（商店仍可使用内置数据；可点上方「GitHub 授权登录」自动获取并保存访问令牌）'), 'warn');
          } else setStatus(`GitHub 信息同步完成（自动加速）：更新 ${r.updated} 个项目，耗时 ${r.elapsed_ms || 0} ms` + (authMsg ? `（${authMsg}）` : ''), 'ok');
        }
      }
    } catch (e) {
      if (force) setStatus('同步失败：' + esc(String(e)), 'err');
    } finally {
      if (force) { btn.disabled = false; btn.textContent = this.source === 'onepanel' ? '刷新 1Panel 商店索引' : '同步 GitHub 信息'; }
    }
  },

  async syncOp(force, isRefresh) {
    const btn = $('syncGithubBtn');
    if (this.opLoading) return;
    this.opLoading = true;
    btn.disabled = true;
    if (isRefresh) btn.textContent = '同步中…';
    if (isRefresh) setStatus('正在同步 1Panel 应用商店（1Panel-dev/appstore）…', 'running');
    if (this.source === 'onepanel') {
      if (!isRefresh) {
        $('storeCount').textContent = '正在同步 1Panel 应用商店索引…';
        $('appList').innerHTML = '<div class="sp-empty">正在同步 1Panel 应用商店索引（约 280 个应用），首次约 20-40 秒…</div>';
      }
    }
    try {
      const r = await pywebview.api.onepanel_sync(!!force);
      this.opItems = (r && r.items) || [];
      this.opLoaded = true;
      const line = `1Panel 应用商店：共 ${r.total || this.opItems.length} 个应用，已加载介绍 ${r.meta_loaded || 0} 个` +
        (r.failed ? `，${r.failed} 个稍后重试` : '') + `，耗时 ${r.elapsed_ms || 0} ms` +
        (r.cached ? '（本地缓存）' : '（自动加速）');
      if (this.source === 'onepanel') {
        this.buildOpCats();
        this.render();
        $('storeAccelHint').textContent = line;
        if (this.opSelected) this.selectOp(this.opSelected);
        else if (this.opItems.length) this.selectOp(this.opItems[0].key);
      }
      if (isRefresh) setStatus('1Panel 应用商店同步完成：' + line, 'ok');
    } catch (e) {
      if (this.source === 'onepanel') {
        $('storeCount').textContent = '加载失败';
        $('appList').innerHTML = '<div class="sp-empty">加载 1Panel 应用商店失败，请点击「刷新 1Panel 商店索引」重试</div>';
      }
      setStatus('1Panel 应用商店同步失败：' + esc(String(e)), 'err');
    } finally {
      this.opLoading = false;
      btn.disabled = false;
      btn.textContent = this.source === 'onepanel' ? '刷新 1Panel 商店索引' : '同步 GitHub 信息';
    }
  },

  render() {
    if (this.source === 'onepanel') { this.renderOp(); return; }
    if (this.source === 'github') { this.renderGh(); return; }
    // 分类下拉为空（初始化未完成或异常）时自动补齐并按「全部」筛选，避免整个列表被筛成 0 项
    const sel = $('storeCategory');
    if (!sel.options.length) this.setCategoryOptions(CATEGORIES);
    const q = $('storeSearch').value.trim().toLowerCase();
    const cat = sel.value || '全部';
    const list = this.items.filter(a => {
      if (cat !== '全部' && a.category !== cat) return false;
      if (!q) return true;
      return [a.name, a.tagline, a.intro, a.repo, a.image, a.category]
        .join(' ').toLowerCase().includes(q);
    });
    $('storeCount').textContent = `共 ${list.length} 个 Docker 项目${q || cat !== '全部' ? `（内置 ${this.items.filter(x => x.builtin).length} 个）` : ''}`;
    $('appList').innerHTML = list.length ? list.map(a =>
      `<div class="app-card ${this.selected === a.id ? 'active' : ''}" data-app="${esc(a.id)}">
         <div class="top">
           <span class="title">${esc(a.name)}</span>
           <span class="cat">${esc(a.category)}</span>
           <span class="stars">★ ${fmtStars(a.stars)}</span>
         </div>
         <div class="desc">${esc(a.tagline || a.intro)}</div>
         <div class="meta">${esc(a.repo)} · :${a.ports ? a.ports.join(', ') : a.port}</div>
       </div>`
    ).join('') : '<div class="sp-empty">没有匹配的项目</div>';
  },

  select(id) {
    const app = this.items.find(x => x.id === id);
    if (!app) return;
    this.selected = id;
    this.render();
    this.renderDetail(app);
  },

  renderDetail(app) {
    const ports = app.ports || [app.port];
    const tags = [];
    if (app.stars) tags.push(`<span class="chip star">★ ${fmtStars(app.stars)} Stars</span>`);
    if (app.license) tags.push(`<span class="chip">${esc(app.license)}</span>`);
    if (app.language) tags.push(`<span class="chip">${esc(app.language)}</span>`);
    if (app.pushed_at) tags.push(`<span class="chip">更新 ${esc(app.pushed_at)}</span>`);
    tags.push(`<span class="chip">${app.builtin ? '精选 · 一键安装' : 'GitHub 导入'}</span>`);
    const highlights = (app.highlights || []).map(h => `<li>${esc(h)}</li>`).join('');
    const volumes = (app.volumes || []).length
      ? app.volumes.map(v => esc(v)).join('<br>')
      : (app.compose_text ? '按仓库 Compose 定义' : '无状态');
    $('appDetail').innerHTML = `
      <h3>${esc(app.name)} <span class="chip">${esc(app.category)}</span></h3>
      ${app.tagline ? `<div class="hint" style="margin:5px 0 0;font-size:13px;color:#475569">${esc(app.tagline)}</div>` : ''}
      <div class="chips">${tags.join('')}</div>
      <div class="intro">${esc(app.intro || app.tagline || '（仓库未提供简介）')}</div>
      ${highlights ? `<ul class="hl">${highlights}</ul>` : ''}
      <div class="kv">
        <span class="k">GitHub</span><span class="v"><a href="${esc('https://github.com/' + app.repo)}" target="_blank">${esc(app.repo)}</a></span>
        <span class="k">Docker 镜像</span><span class="v">${esc(app.image || '按仓库 Compose 定义')}</span>
        <span class="k">默认端口</span><span class="v">${ports.map(p => ':' + p).join(', ')}</span>
        <span class="k">数据目录</span><span class="v">${volumes}</span>
        <span class="k">官方文档</span><span class="v"><a href="${esc(app.docs || 'https://github.com/' + app.repo)}" target="_blank">${esc(app.docs || app.repo)}</a></span>
      </div>
      <div class="opts">
        ${app.builtin ? `<div class="field sm"><label>访问端口（可改）</label><input type="text" id="appPort" value="${app.port}"></div>` : ''}
        <div class="field"><label>NAS 安装目录（与部署工具共用）</label><input type="text" id="storeInstallDir" value="${esc($('installDir').value)}"></div>
      </div>
      <div class="actions">
        <button type="button" class="btn btn-primary" id="installAppBtn">一键安装</button>
        <button type="button" class="btn btn-ghost" id="previewComposeBtn">查看 Compose</button>
      </div>
      <div id="composePreview" hidden></div>`;
  },

  // ---- 1Panel 应用商店（实时同步 1Panel-dev/appstore）----

  renderOp() {
    const q = $('storeSearch').value.trim().toLowerCase();
    const sel = $('storeCategory');
    if (!sel.options.length) this.setCategoryOptions(this.opCats && this.opCats.length ? this.opCats : ['全部']);
    const cat = sel.value || '全部';
    const list = this.opItems.filter(a => {
      const tags = a.tags || [];
      if (cat !== '全部' && !tags.includes(cat) && a.category !== cat) return false;
      if (!q) return true;
      return [a.name, a.desc, a.key, tags.join(' ')].join(' ').toLowerCase().includes(q);
    });
    $('storeCount').textContent = `共 ${list.length} 个 1Panel 应用（商店共 ${this.opItems.length} 个，实时同步 1Panel-dev/appstore）`;
    $('appList').innerHTML = list.length ? list.map(a =>
      `<div class="app-card ${this.opSelected === a.key ? 'active' : ''}" data-op="${esc(a.key)}">
         <div class="top">
           <span class="title">${esc(a.name)}</span>
           ${(a.tags || []).slice(0, 2).map(t => `<span class="cat">${esc(t)}</span>`).join('')}
           <span class="stars">v${esc(a.version)}</span>
         </div>
         <div class="desc">${esc(a.desc || '暂无简介，点击查看模板与安装选项')}</div>
         <div class="meta">1Panel · ${esc(a.key)}</div>
       </div>`
    ).join('') : '<div class="sp-empty">没有匹配的应用</div>';
  },

  selectOp(key) {
    const app = this.opItems.find(x => x.key === key);
    if (!app) return;
    this.opSelected = key;
    this.opDetail = null;
    this.renderOp();
    this.renderOpDetail(app, null, true);
    this.loadOpDetail(key, app.version);
  },

  async loadOpDetail(key, version) {
    const seq = ++this.opSeq;
    try {
      const det = await pywebview.api.onepanel_detail(key, version || '');
      if (seq !== this.opSeq) return;
      this.opDetail = det;
      this.renderOpDetail(this.opItems.find(x => x.key === key), det, false);
    } catch (e) {
      if (seq !== this.opSeq) return;
      const app = this.opItems.find(x => x.key === key) || { name: key };
      $('appDetail').innerHTML = `<h3>${esc(app.name)}</h3><div class="status err" style="margin-top:10px">读取 1Panel 应用模板失败：${esc(String(e))}</div>`;
    }
  },

  renderOpDetail(app, det, loading) {
    if (!app) return;
    const head = `<h3>${esc(app.name)} <span class="chip">1Panel 应用商店</span></h3>` +
      (app.desc ? `<div class="hint" style="margin:5px 0 0;font-size:13px;color:#475569">${esc(app.desc)}</div>` : '');
    if (loading || !det) {
      $('appDetail').innerHTML = head + '<div class="sp-empty">正在读取 1Panel 应用模板与表单字段…</div>';
      return;
    }
    const ports = det.ports || [];
    const chips = (app.tags || []).map(t => `<span class="chip">${esc(t)}</span>`).join('') +
      `<span class="chip">版本 ${esc(det.version)}</span><span class="chip">1Panel 模板适配</span>`;
    const notes = (det.notes || []).map(n => `<div class="hint">· ${esc(n)}</div>`).join('');
    const secrets = (det.secrets || []).length
      ? `<div class="hint" style="margin-top:8px">自动生成并固定的凭据（重装沿用，请自行保存）：</div><div class="chips">${det.secrets.map(s => `<span class="chip secret" title="${esc(s.envKey)}">${esc(s.label)}：${esc(s.value)}</span>`).join('')}</div>`
      : '';
    const versionHtml = (det.versions || []).length > 1
      ? `<select id="opVersion" class="mini-select">${det.versions.slice().reverse().map(v => `<option value="${esc(v)}" ${v === det.version ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>`
      : esc(det.version);
    $('appDetail').innerHTML = `
      ${head}
      <div class="chips">${chips}</div>
      ${det.unsupported ? `<div class="status err" style="margin:8px 0">该应用暂不支持一键安装：${esc(det.unsupported)}</div>` : ''}
      ${det.sidecars && det.sidecars.length ? `<div class="hint" style="margin-bottom:6px">将自动随附并配置：${det.sidecars.map(s => esc(s)).join('、')}</div>` : ''}
      <div class="intro">${esc(app.desc || '（1Panel 应用商店未提供简介，可直接查看 Compose 了解镜像与端口）')}</div>
      <div class="kv">
        <span class="k">GitHub</span><span class="v"><a href="${esc(app.github)}" target="_blank">${esc(String(app.github || '').replace('https://github.com/', ''))}</a></span>
        ${app.document ? `<span class="k">官方文档</span><span class="v"><a href="${esc(app.document)}" target="_blank">${esc(app.document)}</a></span>` : ''}
        ${app.website ? `<span class="k">官网</span><span class="v"><a href="${esc(app.website)}" target="_blank">${esc(app.website)}</a></span>` : ''}
        <span class="k">Docker 镜像</span><span class="v">${esc(det.image || '按模板定义')}</span>
        <span class="k">端口</span><span class="v">${ports.length ? ports.map(p => `${esc(p.label)} :${p.default}`).join(' / ') : 'host 网络 / 无固定端口'}</span>
        <span class="k">应用版本</span><span class="v">${versionHtml}</span>
      </div>
      ${notes}${secrets}
      <div class="opts stack" style="margin-top:12px">
        ${ports.length ? `<div class="field sm"><label>访问端口（可改，默认 ${det.primary_port}）</label><input type="text" id="opPort" value="${det.primary_port}" ${det.port_editable ? '' : 'disabled'}></div>` : ''}
        ${(det.required || []).map(f => `<div class="field sm"><label>${esc(f.label)} <code>${esc(f.envKey)}</code></label><input type="${f.type === 'password' ? 'password' : 'text'}" data-op-env="${esc(f.envKey)}" placeholder="${esc(f.placeholder || f.label)}" autocomplete="off" spellcheck="false"></div>`).join('')}
        <div class="field"><label>NAS 安装目录（与部署工具共用）</label><input type="text" id="storeInstallDir" value="${esc($('installDir').value)}"></div>
      </div>
      <div class="actions">
        <button type="button" class="btn btn-primary" id="installAppBtn" ${det.unsupported ? 'disabled' : ''}>一键安装</button>
        <button type="button" class="btn btn-ghost" id="previewComposeBtn" ${det.unsupported ? 'disabled' : ''}>查看 Compose</button>
      </div>
      <div id="composePreview" hidden></div>`;
  },

  opPayload() {
    let customPort = null;
    if ($('opPort') && !$('opPort').disabled) {
      customPort = parseInt($('opPort').value.trim(), 10);
      if (!customPort || customPort < 1 || customPort > 65535) return { error: '访问端口无效（1-65535）' };
    }
    const overrides = {};
    const missing = [];
    document.querySelectorAll('#appDetail [data-op-env]').forEach(inp => {
      const v = inp.value.trim();
      if (v) overrides[inp.dataset.opEnv] = v; else missing.push(inp.dataset.opEnv);
    });
    if (missing.length) return { error: '请先填写必填参数：' + missing.join('、') };
    return { port: customPort, overrides };
  },

  async installOp() {
    const app = this.opItems.find(x => x.key === this.opSelected);
    const det = this.opDetail;
    if (!app || !det) return;
    if (det.unsupported) { setStatus('该应用暂不支持一键安装：' + esc(det.unsupported), 'err'); return; }
    const f = fields();
    if (!checkConnFields(f, false)) return;
    const dir = $('storeInstallDir') ? $('storeInstallDir').value.trim() : f.installDir;
    if (!dir.startsWith('/')) { setStatus('安装目录必须是 NAS 上的绝对路径（以 / 开头）', 'err'); return; }
    $('installDir').value = dir;
    const pay = this.opPayload();
    if (pay.error) { setStatus(pay.error, 'err'); return; }
    $('logbox').innerHTML = '';
    $('composePreview').hidden = true;
    setStatus(`正在一键安装 ${esc(app.name)}（1Panel 应用商店）到 ${esc(dir)}…`, 'running');
    showTab('deploy');
    try {
      const r = await pywebview.api.onepanel_install(f.host, f.port, f.user, f.pwd, dir, app.key, det.version, pay.port, pay.overrides);
      if (!r.ok) setStatus('无法启动安装：' + esc(r.error), 'err');
    } catch (e) { setStatus('安装调用异常：' + esc(String(e)), 'err'); }
  },

  async previewOp() {
    const app = this.opItems.find(x => x.key === this.opSelected);
    const det = this.opDetail;
    if (!app || !det) return;
    const box = $('composePreview');
    if (!box.hidden) { box.hidden = true; return; }
    const pay = this.opPayload();
    if (pay.error) { setStatus(pay.error, 'err'); return; }
    try {
      const host = $('host').value.trim();
      const text = await pywebview.api.onepanel_preview(app.key, det.version, pay.port, pay.overrides, host);
      box.innerHTML = `<div class="hint" style="margin:8px 0 4px">适配当前 NAS 后即将部署的 Compose 内容（已合并随附数据库、去掉 1Panel 专有网络与变量）</div><pre class="compose-pre">${esc(text)}</pre>`;
      box.hidden = false;
    } catch (e) { setStatus('生成 Compose 预览失败：' + esc(String(e)), 'err'); }
  },

  // ---- GitHub 公开仓库（全站展示，含暂不支持一键部署的仓库）----

  async searchGh(force) {
    if (this.ghLoading) return;
    const cat = $('storeCategory').value || GH_CATS[0];
    const typed = ($('storeSearch').value || '').trim();
    const base = GH_CAT_QUERY[cat] || GH_CAT_QUERY[GH_CATS[0]];
    // 输入框作为全站搜索词：分类为「全部 Docker」时直接按输入词查全站，否则与主题叠加
    this.ghQuery = typed ? (cat === GH_CATS[0] ? typed : `${typed} ${base}`) : base;
    this.ghPage = 1;
    await this.loadGhPage(!!force);
  },

  async loadGhPage(force) {
    if (this.ghLoading) return;
    this.ghLoading = true;
    const btn = $('syncGithubBtn');
    if (force) { btn.disabled = true; btn.textContent = '搜索中…'; setStatus('正在 GitHub 全站搜索公开仓库…', 'running'); }
    if (!this.ghLoaded) $('storeCount').textContent = '正在搜索 GitHub 公开仓库…';
    $('appList').innerHTML = '<div class="sp-empty">正在通过 GitHub 搜索接口读取公开仓库（按 Star 排序）…</div>';
    try {
      const r = await pywebview.api.github_search(this.ghQuery, this.ghPage, !!force);
      if (!r || !r.ok) throw new Error((r && r.error) || '搜索失败');
      this.ghItems = r.items || [];
      this.ghTotal = Number(r.total || this.ghItems.length) || this.ghItems.length;
      this.ghPerPage = Number(r.per_page || 20) || 20;
      this.ghLoaded = true;
      this.ghDetail = null;
      this.ghSelected = '';
      this.renderGh();
      $('appDetail').innerHTML = '<div class="sp-empty">选择左侧仓库查看介绍与能否一键部署</div>';
      const authMsg = String((r.auth && r.auth.last && r.auth.last.message) || '');
      $('storeAccelHint').textContent = `GitHub 公开仓库：关键词「${this.ghQuery}」约 ${fmtStars(this.ghTotal)} 个结果，第 ${this.ghPage} 页（按 Star 排序，全部公开展示，含暂不支持一键部署的仓库）` +
        (authMsg ? `；${authMsg}` : '');
      if (force) setStatus('GitHub 公开仓库搜索完成：约 ' + fmtStars(this.ghTotal) + ' 个结果', 'ok');
    } catch (e) {
      this.ghLoaded = true;
      $('storeCount').textContent = '搜索失败';
      $('appList').innerHTML = `<div class="sp-empty">搜索 GitHub 公开仓库失败：${esc(String(e))}</div>`;
      setStatus('GitHub 公开仓库搜索失败：' + esc(String(e)), 'err');
    } finally {
      this.ghLoading = false;
      btn.disabled = false;
      btn.textContent = this.source === 'onepanel' ? '刷新 1Panel 商店索引' : this.source === 'github' ? '刷新 GitHub 公开展示' : '同步 GitHub 信息';
    }
  },

  renderGh() {
    if (this.source !== 'github') return;
    const q = ($('storeSearch').value || '').trim().toLowerCase();
    const list = this.ghItems.filter(it => !q || [it.repo, it.description, it.language, (it.topics || []).join(' ')]
      .join(' ').toLowerCase().includes(q));
    const total = this.ghTotal || this.ghItems.length;
    $('storeCount').textContent = `GitHub 公开仓库 约 ${fmtStars(total)} 个（第 ${this.ghPage} 页 · 本页 ${list.length} 个，含暂不支持一键部署的仓库）`;
    const cards = list.length ? list.map(it =>
      `<div class="app-card ${this.ghSelected === it.repo ? 'active' : ''}" data-gh="${esc(it.repo)}">
         <div class="top">
           <span class="title">${esc(it.repo)}</span>
           ${it.archived ? '<span class="cat">已归档</span>' : (it.language ? `<span class="cat">${esc(it.language)}</span>` : '')}
           <span class="stars">★ ${fmtStars(it.stars)}</span>
         </div>
         <div class="desc">${esc(it.description || '（该仓库未填写简介）')}</div>
         <div class="meta">${esc([it.license, it.pushed_at ? '更新 ' + it.pushed_at : '', (it.topics || []).slice(0, 3).join(' ')].filter(Boolean).join(' · ') || '点击查看能否一键部署')}</div>
       </div>`
    ).join('') : '<div class="sp-empty">本页没有匹配的仓库，可在搜索框输入关键词后回车重新搜索 GitHub 全站</div>';
    const maxPage = Math.max(1, Math.min(50, Math.ceil(Math.min(total, 1000) / (this.ghPerPage || 20))));
    $('appList').innerHTML = cards + `<div class="gh-pager">
        <button type="button" class="btn btn-ghost btn-sm" id="ghPrevPage" ${this.ghPage <= 1 ? 'disabled' : ''}>上一页</button>
        <span>第 ${this.ghPage} / ${maxPage} 页</span>
        <button type="button" class="btn btn-ghost btn-sm" id="ghNextPage" ${this.ghPage >= maxPage ? 'disabled' : ''}>下一页</button>
      </div>`;
  },

  selectGh(repo) {
    const it = this.ghItems.find(x => x.repo === repo);
    if (!it) return;
    this.ghSelected = repo;
    this.ghDetail = null;
    this.renderGh();
    this.loadGhDetail(repo);
  },

  async loadGhDetail(repo) {
    const seq = ++this.ghSeq;
    $('appDetail').innerHTML = `<h3>${esc(repo)} <span class="chip">GitHub 公开仓库</span></h3>
      <div class="sp-empty">正在读取仓库介绍并探测根目录 Compose（决定能否一键部署）…</div>`;
    try {
      const info = await pywebview.api.github_repo_info(repo);
      if (seq !== this.ghSeq) return;
      if (!info || !info.ok) {
        $('appDetail').innerHTML = `<h3>${esc(repo)} <span class="chip">GitHub 公开仓库</span></h3>
          <div class="status err" style="margin-top:10px">读取仓库失败：${esc((info && info.error) || '未知错误')}</div>`;
        return;
      }
      this.ghDetail = info;
      this.renderGhDetail(info);
    } catch (e) {
      if (seq !== this.ghSeq) return;
      $('appDetail').innerHTML = `<h3>${esc(repo)} <span class="chip">GitHub 公开仓库</span></h3>
        <div class="status err" style="margin-top:10px">读取仓库失败：${esc(String(e))}</div>`;
    }
  },

  renderGhDetail(info) {
    const canDeploy = !!(info.compose_text);
    const chips = [
      '<span class="chip">GitHub 公开仓库</span>',
      info.stars ? `<span class="chip star">★ ${fmtStars(info.stars)} Stars</span>` : '',
      info.license ? `<span class="chip">${esc(info.license)}</span>` : '',
      info.language ? `<span class="chip">${esc(info.language)}</span>` : '',
      info.pushed_at ? `<span class="chip">更新 ${esc(info.pushed_at)}</span>` : '',
      canDeploy ? '<span class="chip">支持一键部署</span>' : '<span class="chip secret">暂不支持一键部署</span>'
    ].join('') + (info.topics || []).map(t => `<span class="chip">${esc(t)}</span>`).join('');
    $('appDetail').innerHTML = `
      <h3>${esc(info.name || info.repo)} <span class="chip">${esc(info.repo)}</span></h3>
      <div class="chips">${chips}</div>
      ${canDeploy ? '' : '<div class="gh-cant">该仓库根目录未找到 compose / docker-compose 文件，暂无可用的一键部署模板（仓库仍会列出并展示介绍；如需部署请参考仓库 README 的 Docker 说明，在「部署」页粘贴自写 Compose）。</div>'}
      <div class="intro">${esc(info.description || '（该仓库未填写简介）')}</div>
      <div class="kv">
        <span class="k">GitHub</span><span class="v"><a href="${esc(info.html_url)}" target="_blank">${esc(info.repo)}</a></span>
        <span class="k">Compose</span><span class="v">${canDeploy ? esc(info.compose_file) + '（已检测到，可直接一键部署）' : '根目录未找到 compose / docker-compose 文件'}</span>
        ${info.homepage ? `<span class="k">官网</span><span class="v"><a href="${esc(info.homepage)}" target="_blank">${esc(info.homepage)}</a></span>` : ''}
      </div>
      ${canDeploy ? `<div class="opts">
          <div class="field"><label>NAS 安装目录（与部署工具共用）</label><input type="text" id="storeInstallDir" value="${esc($('installDir').value)}"></div>
        </div>
        <div class="actions">
          <button type="button" class="btn btn-primary" id="installAppBtn">一键部署（按仓库 Compose）</button>
          <button type="button" class="btn btn-ghost" id="previewComposeBtn">查看 Compose</button>
        </div>
        <div id="composePreview" hidden></div>`
      : `<div class="actions">
          <button type="button" class="btn btn-primary" id="installAppBtn" disabled title="根目录无 Compose 模板，暂不支持一键部署">一键部署（不可用）</button>
          <a class="btn btn-ghost" href="${esc(info.html_url)}" target="_blank" rel="noreferrer">打开 GitHub 仓库查看 Docker 说明</a>
        </div>`}`;
  },

  async installGh() {
    const info = this.ghDetail;
    if (!info || !info.compose_text) { setStatus('该仓库未提供 Compose 模板，暂不支持一键部署', 'err'); return; }
    const f = fields();
    if (!checkConnFields(f, false)) return;
    const dir = $('storeInstallDir') ? $('storeInstallDir').value.trim() : f.installDir;
    if (!dir.startsWith('/')) { setStatus('安装目录必须是 NAS 上的绝对路径（以 / 开头）', 'err'); return; }
    $('installDir').value = dir;
    const id = 'gh-' + info.repo.replace(/[^a-zA-Z0-9]/g, '-').toLowerCase().slice(0, 45);
    $('logbox').innerHTML = '';
    $('composePreview').hidden = true;
    setStatus(`正在按仓库 Compose 一键部署 ${esc(info.repo)} 到 ${esc(dir)}…`, 'running');
    showTab('deploy');
    try {
      const r = await pywebview.api.store_install(f.host, f.port, f.user, f.pwd, dir, id, null,
        info.compose_text || '', info.compose_file || 'compose.yaml', info.repo || '');
      if (!r || !r.ok) setStatus('无法启动安装：' + esc((r && r.error) || '未知错误'), 'err');
    } catch (e) { setStatus('安装调用异常：' + esc(String(e)), 'err'); }
  },

  async previewGh() {
    const info = this.ghDetail;
    if (!info || !info.compose_text) return;
    const box = $('composePreview');
    if (!box.hidden) { box.hidden = true; return; }
    try {
      const text = await pywebview.api.store_compose_preview('', null, info.compose_text);
      box.innerHTML = `<div class="hint" style="margin:8px 0 4px">仓库根目录 ${esc(info.compose_file || 'compose.yaml')} 的原始内容（将按此部署，如含未定义变量可在部署页调整）</div><pre class="compose-pre">${esc(text)}</pre>`;
      box.hidden = false;
    } catch (e) { setStatus('生成 Compose 预览失败：' + esc(String(e)), 'err'); }
  },

  async install() {
    if (this.source === 'onepanel') { await this.installOp(); return; }
    if (this.source === 'github') { await this.installGh(); return; }
    const app = this.items.find(x => x.id === this.selected);
    if (!app) return;
    const f = fields();
    if (!checkConnFields(f, false)) return;
    const dir = $('storeInstallDir') ? $('storeInstallDir').value.trim() : f.installDir;
    if (!dir.startsWith('/')) { setStatus('安装目录必须是 NAS 上的绝对路径（以 / 开头）', 'err'); return; }
    $('installDir').value = dir;
    let customPort = null;
    if (app.builtin) {
      customPort = parseInt($('appPort').value.trim(), 10);
      if (!customPort || customPort < 1 || customPort > 65535) {
        setStatus('访问端口无效（1-65535）', 'err'); return;
      }
    }
    $('logbox').innerHTML = '';
    $('composePreview').hidden = true;
    setStatus(`正在一键安装 ${esc(app.name)} 到 ${esc(dir)}…`, 'running');
    showTab('deploy');
    try {
      const r = await pywebview.api.store_install(
        f.host, f.port, f.user, f.pwd, dir, app.id, customPort,
        app.compose_text || '', app.compose_file || 'compose.yaml', app.repo || ''
      );
      if (!r.ok) setStatus('无法启动安装：' + esc(r.error), 'err');
    } catch (e) { setStatus('安装调用异常：' + esc(String(e)), 'err'); }
  },

  async preview() {
    if (this.source === 'onepanel') { await this.previewOp(); return; }
    if (this.source === 'github') { await this.previewGh(); return; }
    const app = this.items.find(x => x.id === this.selected);
    if (!app) return;
    const box = $('composePreview');
    if (!box.hidden) { box.hidden = true; return; }
    try {
      const port = app.builtin ? parseInt($('appPort').value.trim(), 10) || app.port : null;
      const text = await pywebview.api.store_compose_preview(app.id, port, app.compose_text || '');
      box.innerHTML = `<div class="hint" style="margin:8px 0 4px">即将部署到 NAS 的 Compose 内容</div><pre class="compose-pre">${esc(text)}</pre>`;
      box.hidden = false;
    } catch (e) { setStatus('生成 Compose 预览失败：' + esc(String(e)), 'err'); }
  }
};

$('storeSearch').addEventListener('input', () => Store.render());
$('storeSearch').addEventListener('keydown', e => {
  if (e.key !== 'Enter' || Store.source !== 'github') return;
  e.preventDefault();
  Store.searchGh(false);
});
$('storeCategory').addEventListener('change', () => {
  if (Store.source === 'github') Store.searchGh(false);
  else Store.render();
});
$('storeSource').addEventListener('click', e => {
  const btn = e.target.closest('.seg-btn');
  if (btn && btn.dataset.src) Store.setSource(btn.dataset.src);
});
$('appList').addEventListener('click', e => {
  if (e.target.closest('#ghPrevPage')) {
    if (Store.ghPage > 1) { Store.ghPage -= 1; Store.loadGhPage(false); }
    return;
  }
  if (e.target.closest('#ghNextPage')) {
    Store.ghPage += 1;
    Store.loadGhPage(false);
    return;
  }
  const card = e.target.closest('.app-card');
  if (!card) return;
  if (Store.source === 'onepanel') Store.selectOp(card.dataset.op);
  else if (Store.source === 'github') Store.selectGh(card.dataset.gh);
  else Store.select(card.dataset.app);
});
$('appDetail').addEventListener('click', e => {
  if (e.target.closest('#installAppBtn')) Store.install();
  else if (e.target.closest('#previewComposeBtn')) Store.preview();
});
$('appDetail').addEventListener('change', e => {
  if (e.target.id === 'opVersion' && Store.source === 'onepanel') {
    const app = Store.opItems.find(x => x.key === Store.opSelected);
    if (app) app.version = e.target.value;
    Store.loadOpDetail(Store.opSelected, e.target.value);
  }
});
$('syncGithubBtn').addEventListener('click', () => {
  if (Store.source === 'onepanel') Store.syncOp(true, true);
  else if (Store.source === 'github') Store.loadGhPage(true);
  else Store.sync(true);
});
$('ghTokenSaveBtn').addEventListener('click', () => GhToken.save(false));
$('ghTokenClearBtn').addEventListener('click', () => GhToken.save(true));
$('ghTokenVerifyBtn').addEventListener('click', () => GhToken.verify());
$('ghTokenInput').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); GhToken.save(false); } });

const GhImport = {
  info: null,
  searchSeq: 0,
  open() {
    this.info = null;
    $('ghRepoInput').value = '';
    $('ghSearchInput').value = '';
    $('ghSearchList').innerHTML = '';
    $('ghResult').innerHTML = '<div class="hint">搜索或填入仓库后，读取真实项目介绍与根目录 Compose 文件。</div>';
    $('ghModal').classList.add('show');
    $('ghModal').setAttribute('aria-hidden', 'false');
    $('ghSearchInput').focus();
  },
  close() {
    $('ghModal').classList.remove('show');
    $('ghModal').setAttribute('aria-hidden', 'true');
  },
  async search() {
    const q = $('ghSearchInput').value.trim();
    if (!q) return;
    const seq = ++this.searchSeq;
    $('ghSearchBtn').disabled = true;
    $('ghSearchList').innerHTML = '<div class="hint">正在搜索 GitHub 公开仓库…</div>';
    try {
      const r = await pywebview.api.github_search(q);
      if (seq !== this.searchSeq) return;
      if (!r || !r.ok) {
        $('ghSearchList').innerHTML = `<div class="status err">搜索失败：${esc((r && r.error) || '未知错误')}</div>`;
        return;
      }
      const items = r.items || [];
      if (!items.length) {
        $('ghSearchList').innerHTML = '<div class="hint">没有匹配的公开仓库，换个关键词试试（可加 stars:&gt;100、topic:docker-compose 等 GitHub 语法）。</div>';
        return;
      }
      $('ghSearchList').innerHTML = `<div class="hint">匹配约 ${fmtStars(r.total)} 个仓库，按 Star 排序，点击一项即可读取其 Compose：</div>
        <div class="gh-hits">${items.map(it => `
          <button type="button" class="gh-hit" data-repo="${esc(it.repo)}">
            <div class="gh-hit-t"><b>${esc(it.repo)}</b><span>★ ${fmtStars(it.stars)}</span></div>
            <div class="gh-hit-d">${esc(it.description || '（该仓库未填写简介）')}</div>
            <div class="gh-hit-m">${esc([it.language, it.license, it.pushed_at ? '更新 ' + it.pushed_at : '', it.archived ? '已归档' : ''].filter(Boolean).join(' · '))}</div>
          </button>`).join('')}</div>`;
    } catch (e) {
      if (seq === this.searchSeq) $('ghSearchList').innerHTML = `<div class="status err">搜索异常：${esc(String(e))}</div>`;
    } finally { if (seq === this.searchSeq) $('ghSearchBtn').disabled = false; }
  },
  async query() {
    const repo = $('ghRepoInput').value.trim();
    if (!repo) return;
    $('ghQueryBtn').disabled = true;
    $('ghResult').innerHTML = '<div class="hint">正在读取 GitHub 仓库信息…</div>';
    try {
      const info = await pywebview.api.github_repo_info(repo);
      if (!info.ok) {
        $('ghResult').innerHTML = `<div class="status err">读取失败：${esc(info.error)}</div>`;
        return;
      }
      this.info = info;
      const topics = (info.topics || []).map(t => `<span class="chip">${esc(t)}</span>`).join('');
      $('ghResult').innerHTML = `
        <h3 style="margin:0 0 6px;font-size:17px">${esc(info.name)}</h3>
        <div class="chips">${info.stars ? `<span class="chip star">★ ${fmtStars(info.stars)} Stars</span>` : ''}
          ${info.license ? `<span class="chip">${esc(info.license)}</span>` : ''}
          ${info.language ? `<span class="chip">${esc(info.language)}</span>` : ''}
          ${info.pushed_at ? `<span class="chip">更新 ${esc(info.pushed_at)}</span>` : ''}${topics}</div>
        <div class="intro">${esc(info.description)}</div>
        <div class="kv">
          <span class="k">仓库地址</span><span class="v"><a href="${esc(info.html_url)}" target="_blank">${esc(info.repo)}</a></span>
          <span class="k">Compose</span><span class="v">${info.compose_file ? esc(info.compose_file) + '（已检测到，支持一键安装）' : '根目录未找到 compose / docker-compose 文件'}</span>
        </div>
        <div class="actions">
          <button type="button" class="btn btn-primary" id="ghInstallBtn" ${info.compose_text ? '' : 'disabled'}>加入商店并一键安装</button>
          ${info.compose_text ? '<button type="button" class="btn btn-ghost" id="ghPreviewBtn">查看 Compose</button>' : ''}
        </div>
        <div id="ghCompose" hidden></div>`;
    } catch (e) {
      $('ghResult').innerHTML = `<div class="status err">异常：${esc(String(e))}</div>`;
    } finally { $('ghQueryBtn').disabled = false; }
  },
  install() {
    const info = this.info;
    if (!info || !info.compose_text) return;
    const id = 'gh-' + info.repo.replace(/[^a-zA-Z0-9]/g, '-').toLowerCase().slice(0, 45);
    const item = {
      id, name: info.name, category: '开发存储', repo: info.repo, image: '',
      port: 0, ports: [], volumes: [], tagline: info.description,
      intro: info.description, highlights: info.topics || [],
      docs: info.homepage || info.html_url, stars: info.stars,
      license: info.license, language: info.language, pushed_at: info.pushed_at,
      compose_text: info.compose_text, compose_file: info.compose_file, builtin: false,
    };
    Store.source = 'builtin';
    document.querySelectorAll('#storeSource .seg-btn').forEach(b => b.classList.toggle('active', b.dataset.src === 'builtin'));
    $('importRepoBtn').hidden = false;
    $('syncGithubBtn').textContent = '同步 GitHub 信息';
    $('storeSearch').placeholder = '搜索项目名称、介绍、GitHub 仓库…';
    Store.setCategoryOptions(CATEGORIES);
    const idx = Store.items.findIndex(x => x.id === id);
    if (idx >= 0) Store.items[idx] = item; else Store.items.unshift(item);
    $('storeCategory').value = '全部';
    $('storeSearch').value = '';
    Store.select(id);
    this.close();
    Store.install();
  }
};
$('importRepoBtn').addEventListener('click', () => GhImport.open());
$('closeGhBtn').addEventListener('click', () => GhImport.close());
$('ghModal').addEventListener('click', e => { if (e.target === $('ghModal')) GhImport.close(); });
$('ghQueryBtn').addEventListener('click', () => GhImport.query());
$('ghRepoInput').addEventListener('keydown', e => { if (e.key === 'Enter') GhImport.query(); });
$('ghSearchBtn').addEventListener('click', () => GhImport.search());
$('ghSearchInput').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); GhImport.search(); } });
$('ghSearchList').addEventListener('click', e => {
  const hit = e.target.closest('.gh-hit');
  if (!hit) return;
  $('ghRepoInput').value = hit.dataset.repo || '';
  GhImport.query();
});
$('ghResult').addEventListener('click', e => {
  if (e.target.closest('#ghInstallBtn')) GhImport.install();
  else if (e.target.closest('#ghPreviewBtn')) {
    const box = $('ghCompose');
    if (box.hidden) {
      box.innerHTML = `<pre class="compose-pre">${esc(GhImport.info.compose_text)}</pre>`;
      box.hidden = false;
    } else box.hidden = true;
  }
});

const HUB_CATEGORIES = ['全部','数据库','缓存与消息','Web 与代理','开发运维','内容建站','镜像直装'];
// 脚本末尾执行时 DOM 已就绪：先填充分类下拉，避免初始化未完成时按分类筛选把列表筛成 0 项
$('hubCategory').innerHTML = HUB_CATEGORIES.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('');
const fmtPulls = n => {
  n = Number(n) || 0;
  if (n >= 1e8) return (n / 1e8).toFixed(1).replace(/\.0$/, '') + ' 亿';
  if (n >= 1e4) return (n / 1e4).toFixed(1).replace(/\.0$/, '') + ' 万';
  return String(n);
};

function fallbackCopy(text) {
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '-1000px';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch (e) { return false; }
}

function copyText(text, label) {
  const body = String(text == null ? '' : text);
  if (!body) { setStatus('没有可复制的内容', 'warn'); return; }
  const done = ok => setStatus(ok ? `已复制${label || '内容'}到剪贴板` : '复制失败，请手动选择文本后按 Ctrl+C', ok ? 'ok' : 'warn');
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(body).then(() => done(true)).catch(() => done(fallbackCopy(body)));
      return;
    }
  } catch (e) { /* 回退到 execCommand 复制 */ }
  done(fallbackCopy(body));
}

const HubAuth = {
  status: null,
  providers: [],
  apply(r) {
    if (!r || r.ok === false) return;
    this.status = r;
    const chip = $('hubAuthChip'), login = $('hubLoginBtn'), logout = $('hubLogoutBtn'), state = $('hubAuthState');
    if (r.configured) {
      chip.hidden = false;
      const kind = r.provider === 'mirror' ? '毫秒镜像' : 'Docker Hub';
      chip.textContent = '已登录 ' + kind + '：' + r.username + (r.has_token ? ' · 仓库 Token 有效' : ' · Token 待获取');
      login.hidden = true; logout.hidden = false;
      state.textContent = (r.message || '') + (r.has_token
        ? `（Token ${r.token_masked}，约 ${Math.max(1, Math.round((r.token_expires_in || 0) / 60))} 分钟内有效）`
        : '');
    } else {
      chip.hidden = true; login.hidden = false; logout.hidden = true;
      state.textContent = r.message || '无需登录即可浏览、筛选并一键安装全部 Docker Hub 镜像；登录 Docker Hub 或毫秒镜像账号仅用于自动获取仓库 Token（更高拉取配额 / 私有仓库 / 镜像站登录通道）';
    }
  },
  async refresh() {
    try {
      const r = await apiCall('hub_auth_status', 8000);
      this.apply(r);
      if (r && r.providers) this.providers = r.providers;
    } catch (e) { /* 读取登录状态失败时保持默认提示 */ }
  },
  async open() {
    $('hubLoginState').textContent = '';
    $('hubLoginState').style.color = '';
    try {
      const r = await apiCall('hub_auth_status', 8000);
      this.apply(r);
      if (r && r.providers && r.providers.length) this.providers = r.providers;
    } catch (e) { /* 忽略 */ }
    const list = (this.providers && this.providers.length) ? this.providers : [
      {id: 'mirror', name: '毫秒镜像账号（docker.1ms.run）', hint: '用户名 + Docker 密钥，国内直连'},
      {id: 'dockerhub', name: 'Docker Hub 官方账号', hint: '用户名 + 密码 / PAT'}
    ];
    $('hubLoginProvider').innerHTML = list.map(p => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('');
    this.providerChanged();
    $('hubLoginUser').value = '';
    $('hubLoginSecret').value = '';
    $('hubLoginModal').classList.add('show');
    $('hubLoginModal').setAttribute('aria-hidden', 'false');
  },
  close() {
    $('hubLoginModal').classList.remove('show');
    $('hubLoginModal').setAttribute('aria-hidden', 'true');
  },
  providerChanged() {
    const id = $('hubLoginProvider').value;
    const p = (this.providers || []).find(x => x.id === id) || {};
    $('hubLoginProviderHint').textContent = p.hint || '';
    $('hubLoginSecretLabel').textContent = id === 'dockerhub' ? '密码 / 个人访问令牌（PAT）' : 'Docker 密钥（用户中心创建）';
    $('hubLoginSecret').placeholder = id === 'dockerhub' ? 'Docker Hub 密码或个人访问令牌（PAT）' : '毫秒镜像用户中心创建的 Docker 密钥';
  },
  async submit() {
    const provider = $('hubLoginProvider').value || 'mirror';
    const username = $('hubLoginUser').value.trim();
    const secret = $('hubLoginSecret').value.trim();
    const st = $('hubLoginState');
    if (!username || !secret) { st.style.color = '#b91c1c'; st.textContent = '请填写用户名和密码 / 密钥'; return; }
    const btn = $('hubLoginSubmitBtn');
    btn.disabled = true; btn.textContent = '登录中…'; st.style.color = ''; st.textContent = '正在向仓库认证服务验证并申请仓库 Token…';
    try {
      const r = await apiCall('hub_login', 30000, provider, username, secret);
      if (r && r.ok) {
        this.apply(r);
        $('hubLoginSecret').value = '';
        setStatus(r.message || '仓库账号登录成功，已获得仓库 Token', 'ok');
        this.close();
      } else {
        st.style.color = '#b91c1c';
        st.textContent = (r && r.error) || '登录失败';
      }
    } catch (e) {
      st.style.color = '#b91c1c'; st.textContent = '登录异常：' + String(e);
    } finally { btn.disabled = false; btn.textContent = '登录并获取仓库 Token'; }
  },
  async logout() {
    try {
      const r = await apiCall('hub_logout', 10000);
      this.apply(r);
      setStatus('已退出仓库账号登录，本地保存的凭据与仓库 Token 已清除', 'ok');
    } catch (e) { setStatus('退出登录失败：' + String(e), 'err'); }
  },
};

const Hub = {
  items: [], selected: null, detail: null, resolveSeq: 0,
  mirrors: null, mirrorItems: [], preferredMirror: '',
  enabledSet: false, enabledList: [], search: null,
  dir: null, dirLoading: false, dirError: '', _catReload: false, _initSel: '', _userPicked: false,
  idx: null, sync: null, _syncTimer: 0, _syncPolling: false, _syncFails: 0, _idxTimer: 0,

  // 全量镜像索引轮询间隔（毫秒）：可用 window.__idxPollMs 覆盖，便于界面自检
  syncPollMs() { return Number(window.__idxPollMs) || 700; },

  // 单次接口的最长等待时间（毫秒）：可用 window.__catTimeoutMs 覆盖，便于界面自检模拟后端无响应
  catTimeout() { return Number(window.__catTimeoutMs) || 18000; },
  apiTimeout(ms) { return Number(window.__catTimeoutMs) || ms; },

  mirrorHosts() { return (this.mirrorItems || []).map(m => m.host); },

  checked(m) {
    if (!m || !m.pullable) return false;
    if (!this.enabledSet) return true;
    return (this.enabledList || []).includes(m.host);
  },
  checkedUsable() { return (this.mirrorItems || []).filter(m => this.checked(m)); },

  isPrefixedRepo(repo) {
    const first = String(repo || '').split('/')[0];
    return first.includes('.') || first.includes(':');
  },

  pulledImage(item, tag, host) {
    const repo = String((item && item.repo) || '');
    const t = tag || (item && item.tag) || 'latest';
    if (host && repo && !this.isPrefixedRepo(repo)) {
      const full = repo.includes('/') ? repo : ('library/' + repo);
      return `${host}/${full}:${t}`;
    }
    return `${repo}:${t}`;
  },

  mirrorOptionHtml(selected) {
    let usable = this.checkedUsable();
    if (!usable.length) usable = (this.mirrorItems || []).filter(m => m.pullable);
    const pref = selected || this.preferredMirror || '';
    const opts = ['<option value="">Docker Hub 官方（不加前缀）</option>'];
    for (const m of usable) {
      const ms = m.ms != null ? ` · ${Math.round(m.ms)}ms` : '';
      opts.push(`<option value="${esc(m.host)}">${esc(m.name)}（${esc(m.host)}）${ms}</option>`);
    }
    if (pref && !usable.some(m => m.host === pref)) opts.push(`<option value="${esc(pref)}">${esc(pref)}</option>`);
    return opts.join('');
  },

  async loadMirrors(force) {
    const sum = $('mirrorSummary');
    if (sum) sum.textContent = force ? '正在重新探测国内镜像仓库…' : '正在探测国内镜像仓库（读取镜像标签与清单）…';
    const btn = $('mirrorRefreshBtn');
    if (btn && force) btn.disabled = true;
    try {
      const r = await apiCall('hub_mirrors', this.apiTimeout(25000), !!force);
      if (!r || !r.ok) {
        if (sum) sum.textContent = '镜像仓库探测失败：' + ((r && r.error) || '未知错误') + '（不影响浏览与搜索镜像）';
        return;
      }
      this.mirrors = r;
      this.mirrorItems = r.items || [];
      this.enabledSet = !!r.enabled_set;
      this.enabledList = Array.isArray(r.enabled_hosts) ? r.enabled_hosts.slice() : [];
      if (!this.enabledSet) this.enabledList = (this.mirrorItems || []).filter(m => m.pullable).map(m => m.host);
      if (this.preferredMirror && !this.enabledList.includes(this.preferredMirror)) this.preferredMirror = '';
      this.renderMirrors();
      if (force) setStatus(`国内镜像仓库探测完成：可用 ${(r.usable || []).length} 个，已勾选 ${this.enabledList.length} 个，最快 ${String(r.fastest || '').replace(/^https?:\/\//, '') || '-'}`, 'ok');
    } catch (e) {
      if (sum) sum.textContent = '镜像仓库探测超时或异常：' + String((e && e.message) || e) + '（不影响浏览与搜索镜像，可点「重新测速」重试）';
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  renderMirrors() {
    const r = this.mirrors || {};
    const items = this.mirrorItems || [];
    const usable = items.filter(m => m.pullable);
    const checked = usable.filter(m => this.checked(m));
    const sum = $('mirrorSummary');
    if (sum) {
      const fast = String(r.fastest || '').replace(/^https?:\/\//, '');
      sum.textContent = usable.length
        ? `已探测 ${items.length} 个国内镜像仓库：${usable.length} 个可正常拉取，最快 ${fast}${r.fastest_ms != null ? '（' + Math.round(r.fastest_ms) + 'ms）' : ''}；已勾选 ${checked.length} 个仓库用于读取标签与清单（可多选），点击地址可复制`
        : `已探测 ${items.length} 个国内镜像仓库，当前网络下均不可用；仍可使用内置目录与官方镜像名`;
    }
    const list = $('mirrorList');
    if (!list) return;
    const sel = $('hubMirror');
    const cur = (sel && sel.value) || this.preferredMirror || '';
    list.innerHTML = items.map(m => {
      const ok = !!m.pullable;
      const on = this.checked(m);
      const badge = ok
        ? `<span class="mi-badge ok">可拉取${m.ms != null ? ' · ' + Math.round(m.ms) + 'ms' : ''}</span>`
        : `<span class="mi-badge ${m.reachable ? 'warn' : 'bad'}">${m.reachable ? '暂时不可用' : '不可达'}</span>`;
      const detail = ok ? (m.note || '') : [m.note || '', m.detail || ''].filter(Boolean).join('；');
      const using = ok && on && !!cur && m.host === cur;
      return `<div class="mirror-item ${using ? 'active' : ''} ${on ? '' : 'off'}" data-mirror-item="${esc(m.host)}">
        <div class="mi-top">
          <label class="mi-check ${ok ? '' : 'disabled'}" title="勾选后该镜像仓库参与读取镜像标签、清单与拉取线路选择"><input type="checkbox" data-mirror-check="${esc(m.host)}" ${on ? 'checked' : ''} ${ok ? '' : 'disabled'}> 启用</label>
          <span class="mi-name">${esc(m.name || m.host)}</span>${badge}
        </div>
        <div class="mi-url" data-mirror-copy="${esc(m.base)}" title="点击复制地址">${esc(m.base)}</div>
        <div class="mi-note">${esc(detail)}</div>
        <div class="mi-act">
          <button type="button" class="btn ${using ? 'btn-primary' : 'btn-ghost'} btn-sm" data-mirror-use="${esc(m.host)}" ${ok ? '' : 'disabled'}>${using ? '当前拉取线路（点击取消）' : '设为拉取线路'}</button>
          <button type="button" class="btn btn-ghost btn-sm" data-mirror-copy="${esc(m.base)}">复制地址</button>
        </div>
      </div>`;
    }).join('') || '<div class="hint">未获取到镜像仓库列表</div>';
    if (sel) {
      sel.innerHTML = this.mirrorOptionHtml(cur);
      const keep = (cur && [...sel.options].some(o => o.value === cur)) ? cur : '';
      sel.value = keep;
      if (keep !== cur) { this.preferredMirror = keep; }
      if (this.detail) {
        const label = $('hubImageLabel');
        if (label) label.textContent = this.pulledImage(this.detail, ($('hubTag') && $('hubTag').value) || this.detail.tag || 'latest', keep);
      }
    }
  },

  async saveEnabledMirrors(hosts) {
    try {
      const r = await apiCall('hub_set_enabled_mirrors', 10000, hosts);
      if (!r || !r.ok) { setStatus('保存镜像仓库勾选失败：' + esc((r && r.error) || '未知错误'), 'err'); return; }
      this.enabledSet = true;
      this.enabledList = r.enabled_hosts || [];
      if (this.preferredMirror && !this.enabledList.includes(this.preferredMirror)) this.preferredMirror = '';
      if (this.mirrors) { this.mirrors.enabled_set = true; this.mirrors.enabled_hosts = this.enabledList; }
      this.renderMirrors();
      this.loadCatalog(false, true);
      const n = this.enabledList.length;
      if (n) setStatus(`已勾选 ${n} 个国内镜像仓库：${this.enabledList.join('、')}；读取标签、清单与拉取线路将使用已勾选的仓库（全部镜像目录不受影响）`, 'ok');
      else setStatus('已取消勾选全部镜像仓库：仍可浏览全部镜像目录，但读取镜像标签与清单需至少勾选一个可用仓库', 'warn');
    } catch (e) { setStatus('保存镜像仓库勾选异常：' + esc(String(e)), 'err'); }
  },

  toggleMirror(host, on) {
    const usable = (this.mirrorItems || []).filter(m => m.pullable);
    const cur = new Set(usable.filter(m => this.checked(m)).map(m => m.host));
    if (on) cur.add(host); else cur.delete(host);
    const hosts = usable.map(m => m.host).filter(h => cur.has(h));
    return this.saveEnabledMirrors(hosts);
  },

  selectAllMirrors() {
    const hosts = (this.mirrorItems || []).filter(m => m.pullable).map(m => m.host);
    if (!hosts.length) { setStatus('当前没有可勾选的可用镜像仓库', 'warn'); return; }
    return this.saveEnabledMirrors(hosts);
  },

  clearMirrors() {
    return this.saveEnabledMirrors([]);
  },

  async init() {
    if (!$('hubCategory').options.length) {
      $('hubCategory').innerHTML = HUB_CATEGORIES.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('');
    }
    try {
      this.items = await apiCall('hub_catalog', 10000) || [];
    } catch (e) {
      this.items = this.items || [];
      setStatus('加载内置精选镜像失败：' + esc(String((e && e.message) || e)) + '，正在直接加载全部镜像目录…', 'warn');
    }
    this.render();
    if (this.items.length) { this._initSel = this.items[0].id; this.select(this.items[0].id); }
    this.loadMirrors(false);
    HubAuth.refresh();
    this.loadCatalog(false);
    this.startFullSync();
  },

  // ---- 全部镜像列表自动加载：后台把第三方镜像仓库的全部镜像同步成本机索引 ----
  applySyncState(st) {
    if (!st || st.ok === false) return;
    this.sync = st;
    this.updateSyncProg();
  },

  updateSyncProg() {
    const el = $('hubSyncProg');
    const st = this.sync;
    if (!el || !st) return;
    const inIdx = !!(this.idx && this.idx.ready);
    let txt = '';
    if (st.syncing) {
      const loaded = Number(st.loaded || 0), total = Number(st.total || 0);
      if (st.phase === 'enrich') {
        txt = ` · 已枚举全部 ${fmtNum(total)} 个镜像，正在补齐热门镜像的简介与拉取数…`;
      } else if (st.phase === 'sort') {
        txt = ` · 已获取全部 ${fmtNum(total)} 个镜像，正在整理索引…`;
      } else {
        const pct = st.percent ? `（${st.percent}%）` : '';
        txt = inIdx
          ? ` · 正在后台刷新全部镜像索引：已获取 ${fmtNum(loaded)}${total ? ' / ' + fmtNum(total) : ''} 个${pct}`
          : ` · 正在自动加载全部镜像列表：已获取 ${fmtNum(loaded)}${total ? ' / ' + fmtNum(total) : ''} 个${pct}`;
      }
    } else if (st.error && !inIdx) {
      txt = ` · 自动加载全部镜像列表失败：${st.error}（可继续用「加载下一页」翻页浏览）`;
    }
    el.textContent = txt;
  },

  // 切到 Docker Hub 标签页时调用：索引没就绪/过期且没在同步时补一次自动加载
  onOpen() {
    if (this._syncPolling) return;
    if (this.idx && this.idx.ready && this.sync && !this.sync.stale && !this.sync.syncing) return;
    this.startFullSync();
  },

  async startFullSync(force) {
    if (this._syncPolling) return;
    let st = null;
    try { st = await apiCall('hub_catalog_state', 8000); } catch (e) { st = null; }
    if (st && st.ok !== false) {
      this.applySyncState(st);
      if (st.ready && !st.stale && !st.syncing) return this.enterIndex();
      if (st.ready && st.stale && !(this.idx && this.idx.ready)) this.enterIndex();
    }
    let r = null;
    try { r = await apiCall('hub_catalog_sync', 8000, !!force); }
    catch (e) {
      this.sync = { ok: false, ready: false, syncing: false, phase: 'error', error: String((e && e.message) || e) };
      this.updateSyncProg();
      return;
    }
    if (!r || r.ok === false) {
      this.sync = r || { ok: false, ready: false, syncing: false, phase: 'error', error: '全量镜像目录服务不可用' };
      this.updateSyncProg();
      return;
    }
    this.applySyncState(r);
    if (r.ready && !r.syncing) return this.enterIndex();
    if (r.syncing) this.pollSync();
  },

  pollSync() {
    if (this._syncPolling) return;
    this._syncPolling = true;
    this._syncFails = 0;
    const tick = async () => {
      let st = null;
      try { st = await apiCall('hub_catalog_state', 8000); } catch (e) { st = null; }
      if (!this._syncPolling) return;
      if (st && st.ok !== false) {
        this._syncFails = 0;
        this.applySyncState(st);
        if (!st.syncing) {
          this._syncPolling = false;
          this._syncTimer = 0;
          if (st.ready) return this.enterIndex();
          this.updateSyncProg();
          return;
        }
      } else if (++this._syncFails >= 5) {
        this._syncPolling = false;
        this._syncTimer = 0;
        return;
      }
      this._syncTimer = setTimeout(tick, this.syncPollMs());
    };
    this._syncTimer = setTimeout(tick, this.syncPollMs());
  },

  // 全量索引就绪：列表切到本机索引（全部镜像，无需再等网络翻页）
  async enterIndex() {
    if (!this.sync || !this.sync.ready) return;
    if (!this.idx) this.idx = { ready: true, query: '', page: 0, items: [], total: 0, hasMore: false, loading: false };
    else this.idx.ready = true;
    return this.loadIndexPage(1, true);
  },

  idxList() {
    const list = (this.idx && this.idx.items) ? this.idx.items.slice() : [];
    if (this.selected && !list.some(x => x.id === this.selected)) {
      const sel = this.items.find(x => x.id === this.selected);
      if (sel) list.unshift(sel);
    }
    return list;
  },

  async loadIndexPage(page, quiet) {
    const idx = this.idx;
    if (!idx || !idx.ready) return;
    if (idx.loading) { idx._again = page; return; }
    const q = ($('hubSearch').value || '').trim();
    const reset = page <= 1 || !idx.page || (idx.query || '') !== q;
    const target = reset ? 1 : page;
    idx.loading = true;
    try {
      const r = await apiCall('hub_catalog_query', 20000, q, target, 60);
      if (!r || r.online === false) {
        idx.error = (r && r.error) || '本机镜像索引暂时不可用';
        idx.loading = false;
        if (!quiet) setStatus('加载全部镜像列表失败：' + esc(idx.error), 'warn');
        return;
      }
      if (r.index === false) {
        // 后端索引不见了（例如缓存目录被清理）：退回在线分页目录，并重新触发自动加载
        idx.loading = false;
        this.idx = null;
        this.sync = null;
        await this.loadCatalog(false, quiet);
        this.startFullSync(true);
        return;
      }
      const incoming = (r.items || []).map(it => {
        it.ports = it.ports || []; it.port = it.port || 0; it.volumes = it.volumes || [];
        it.env = it.env || { TZ: 'Asia/Shanghai' }; it.highlights = it.highlights || []; it.readiness = it.readiness || 'tcp';
        return it;
      });
      for (const it of incoming) {
        const i = this.items.findIndex(x => x.id === it.id);
        if (i >= 0) { if (!this.items[i].builtin) Object.assign(this.items[i], it); }
        else this.items.push(it);
      }
      if (reset) { idx.items = []; idx.page = 1; idx.query = q; }
      const seen = new Set(idx.items.map(x => x.id));
      for (const it of incoming) {
        const ref = this.items.find(x => x.id === it.id) || it;
        if (!seen.has(ref.id)) { idx.items.push(ref); seen.add(ref.id); }
      }
      idx.page = target;
      idx.total = Number(r.total || 0);
      idx.hasMore = r.has_more !== undefined ? !!r.has_more : (idx.items.length < idx.total);
      idx.error = '';
      idx.loading = false;
      if (reset && !this._userPicked && this._initSel && this.selected === this._initSel && idx.items.length) {
        this._initSel = '';
        this.select(idx.items[0].id);
      } else {
        this.render();
      }
      if (!quiet) {
        setStatus(`全部镜像列表：共 ${fmtNum(idx.total)} 个镜像${idx.query ? `（已筛选「${idx.query}」）` : ''}，已显示 ${fmtNum(idx.items.length)} 个（来源本机全量索引，免登录）`, 'ok');
      }
    } catch (e) {
      idx.error = String((e && e.message) || e);
      if (!quiet) setStatus('加载全部镜像列表失败：' + esc(idx.error), 'warn');
    } finally {
      idx.loading = false;
      if (idx._again) {
        const next = idx._again;
        idx._again = 0;
        this.loadIndexPage(next, true);
      }
    }
  },

  loadMoreIdx() {
    if (!this.idx) return;
    if (!this.idx.hasMore) { setStatus('已显示全部镜像', 'ok'); return; }
    return this.loadIndexPage(this.idx.page + 1);
  },

  dirList() {
    const list = (this.dir && this.dir.items) ? this.dir.items.slice() : [];
    if (this.selected && !list.some(x => x.id === this.selected)) {
      const sel = this.items.find(x => x.id === this.selected);
      if (sel) list.unshift(sel);
    }
    return list;
  },

  async loadCatalog(more, quiet) {
    // 正在加载时又要求重新加载第一页（如改了镜像仓库勾选）：记下来，等当前请求结束再拉一次
    if (this.dirLoading) { if (!more) this._catReload = true; return; }
    const page = (more && this.dir) ? this.dir.page + 1 : 1;
    this.dirLoading = true;
    this.dirError = '';
    const moreBtn = more ? $('hubDirMoreBtn') : null;
    if (moreBtn) { moreBtn.disabled = true; moreBtn.textContent = `正在加载第 ${page} 页…`; }
    if (!more) this.render();
    if (!quiet) setStatus(more ? `正在加载镜像目录第 ${page} 页…` : '正在加载 Docker Hub 全部镜像目录（无需登录，先显示内置精选）…', 'running');
    let ok = false;
    try {
      const r = await apiCall('hub_catalog_page', this.catTimeout(), page);
      if (!r || r.online === false) {
        this.dirError = (r && r.error) || '镜像目录服务暂时不可用';
      } else {
        const incoming = (r.items || []).map(it => {
          it.ports = it.ports || []; it.port = it.port || 0; it.volumes = it.volumes || [];
          it.env = it.env || { TZ: 'Asia/Shanghai' }; it.highlights = it.highlights || []; it.readiness = it.readiness || 'tcp';
          return it;
        });
        for (const it of incoming) {
          const idx = this.items.findIndex(x => x.id === it.id);
          if (idx >= 0) { if (!this.items[idx].builtin) Object.assign(this.items[idx], it); }
          else this.items.push(it);
        }
        if (!more || !this.dir) {
          this.dir = { items: [], total: 0, page: 1, source: '', hosts: [], mirrorHosts: [], skipped: [], hasMore: true, hint: '' };
        }
        const seen = new Set(this.dir.items.map(x => x.id));
        for (const it of incoming) {
          const ref = this.items.find(x => x.id === it.id) || it;
          if (!seen.has(ref.id)) { this.dir.items.push(ref); seen.add(ref.id); }
        }
        this.dir.page = page;
        this.dir.total = Number(r.total || 0);
        this.dir.source = r.source || '';
        this.dir.hosts = r.hosts || [];
        this.dir.mirrorHosts = r.mirror_hosts || [];
        this.dir.skipped = r.skipped || [];
        this.dir.hasMore = r.source === 'catalog' ? !!r.has_more : true;
        this.dir.hint = r.hint || '';
        ok = true;
      }
    } catch (e) {
      this.dirError = String((e && e.message) || e);
    }
    this.dirLoading = false;
    if (!ok) {
      // 失败/超时：保留已有列表（内置精选或上一次的目录），绝不停留在「正在加载…」
      if (!more && (!this.dir || !this.dir.items.length)) this.dir = null;
      this.render();
      if (!quiet) {
        setStatus((more ? `加载镜像目录第 ${page} 页失败：` : '加载全部镜像目录失败：') + esc(this.dirError)
          + '；已保留内置精选镜像，可稍后重试或直接输入镜像名点「读取镜像」', 'warn');
      }
    } else {
      if (!more && !this._userPicked && this._initSel && this.selected === this._initSel && this.dir.items.length) {
        this._initSel = '';
        this.select(this.dir.items[0].id);
      } else {
        this.render();
      }
      if (!quiet) {
        const d = this.dir;
        setStatus(`镜像目录已加载：来源 ${(d.hosts || []).join('、') || '1ms.run'}，共 ${d.total || '若干'} 个镜像，已显示 ${d.items.length} 个（第 ${page} 页）`, 'ok');
      }
    }
    if (this._catReload) {
      this._catReload = false;
      setTimeout(() => this.loadCatalog(false, true), 0);
    }
  },

  loadMoreDir() {
    if (!this.dir) return;
    if (this.dir.total && this.dir.items.length >= this.dir.total) { setStatus('已显示镜像目录中的全部镜像', 'ok'); return; }
    if (!this.dir.total && !this.dir.hasMore) { setStatus('已显示镜像目录中的全部镜像', 'ok'); return; }
    return this.loadCatalog(true);
  },

  render() {
    const rawQ = $('hubSearch').value.trim();
    const q = rawQ.toLowerCase();
    const cat = $('hubCategory').value || '全部';
    const more = $('hubMoreBar');
    const searching = !!(this.search && q === this.search.query.toLowerCase() && cat === '全部');
    const diring = !searching && !q && cat === '全部' && !!(this.dir && this.dir.items.length);
    const idxing = !searching && cat === '全部' && !!(this.idx && this.idx.ready);
    let list;
    if (searching) {
      const s = this.search;
      list = s.items.map(it => this.items.find(x => x.id === it.id) || it);
    } else if (idxing) {
      list = this.idxList();
    } else if (diring) {
      list = this.dirList();
    } else {
      list = this.items.filter(a => {
        if (cat !== '全部' && a.category !== cat) return false;
        if (!q) return true;
        return [a.name, a.tagline, a.intro, a.repo, a.image, a.category].join(' ').toLowerCase().includes(q);
      });
    }
    if (searching) {
      const s = this.search;
      const srcName = s.source === '1ms' ? '国内镜像搜索 1ms.run' : (s.source === 'dockerhub' ? 'Docker Hub 官方' : (s.source === 'mirror' ? '镜像加速站直读' : '镜像搜索'));
      $('hubCount').textContent = `镜像搜索「${s.query}」：共 ${s.total} 个结果，已显示 ${s.items.length} 个（第 ${s.page} 页，来源 ${srcName}）`;
      if (more) {
        const canMore = s.loadable && s.items.length < s.total && s.items.length > 0;
        more.hidden = !canMore;
        if (canMore) {
          more.innerHTML = `<button type="button" class="btn btn-primary btn-sm" id="hubMoreBtn">加载下一页（第 ${s.page + 1} 页）</button>
            <span class="hint">已显示 ${s.items.length} / 共 ${s.total} 个镜像；可继续翻页查看全部结果</span>`;
        }
      }
    } else if (idxing) {
      const ix = this.idx;
      const st = this.sync || {};
      const hosts = (st.hosts && st.hosts.length) ? st.hosts.join('、') : '第三方镜像仓库';
      const qq = ix.query || '';
      const head = qq
        ? `全部镜像列表（筛选「${qq}」）：共 ${fmtNum(ix.total)} 个匹配镜像`
        : `全部镜像列表：共 ${fmtNum(ix.total)} 个镜像`;
      const upd = st.updated_at ? `，索引更新于 ${st.updated_at}` : '';
      $('hubCount').innerHTML = esc(`${head}，已显示 ${fmtNum(ix.items.length)} 个（来源 ${hosts} 全量索引，免登录${upd}）`) + '<span id="hubSyncProg"></span>';
      if (more) {
        const canMore = !!ix.hasMore && ix.items.length > 0;
        more.hidden = !canMore;
        if (canMore) {
          more.innerHTML = `<button type="button" class="btn btn-primary btn-sm" id="hubIdxMoreBtn">加载下一页（第 ${ix.page + 1} 页）</button>
            <span class="hint">全部 ${fmtNum(ix.total)} 个镜像已自动加载到本机，已显示 ${fmtNum(ix.items.length)} 个；向下滚动会自动显示更多</span>`;
        }
      }
      this.updateSyncProg();
    } else if (diring) {
      const d = this.dir;
      const hosts = (d.hosts || []).join('、') || '1ms.run';
      const totalText = d.total ? `共 ${d.total} 个镜像` : '镜像数量未统计';
      const srcName = d.source === 'catalog' ? '镜像仓库 _catalog 清单' : '1ms.run 全量镜像目录（免登录）';
      $('hubCount').innerHTML = esc(`镜像目录：来源 ${hosts}，${totalText}，已显示 ${d.items.length} 个（第 ${d.page} 页，${srcName}）`) + '<span id="hubSyncProg"></span>';
      if (more) {
        const canMore = d.items.length > 0 && (d.total ? d.items.length < d.total : !!d.hasMore);
        more.hidden = !canMore;
        if (canMore) {
          more.innerHTML = `<button type="button" class="btn btn-primary btn-sm" id="hubDirMoreBtn">加载下一页（第 ${d.page + 1} 页）</button>
            <span class="hint">已显示 ${d.items.length}${d.total ? ' / 共 ' + d.total : ''} 个镜像；来源 ${esc(hosts)}，点「加载下一页」继续查看全部镜像</span>`;
        }
      }
      this.updateSyncProg();
    } else {
      const builtinN = this.items.filter(x => x.builtin).length;
      const allView = !q && cat === '全部';
      const loadingNote = (allView && this.dirLoading) ? '，正在加载全部镜像目录…' : '';
      const errNote = (allView && !this.dirLoading && this.dirError) ? '，全部镜像目录暂不可用（已显示内置精选）' : '';
      $('hubCount').innerHTML = esc(`共 ${list.length} 个 Docker Hub 镜像（内置精选 ${builtinN} 个${loadingNote}${errNote}）`) + '<span id="hubSyncProg"></span>';
      if (more) more.hidden = true;
      this.updateSyncProg();
    }
    $('hubList').innerHTML = list.length ? list.map(a => {
      const tag = (a.source === 'mirror_search' || a.source === 'search') ? '搜索结果'
        : (a.source === 'mirror_catalog' ? '镜像目录' : '');
      return `<div class="app-card ${this.selected === a.id ? 'active' : ''}" data-hub="${esc(a.id)}">
         <div class="top">
           <span class="title">${esc(a.name)}</span>
           <span class="cat">${esc(a.category)}</span>
           <span class="stars">${a.pulls ? '↓ ' + fmtPulls(a.pulls) : (a.official ? '官方' : '')}</span>
         </div>
         <div class="desc">${esc(a.tagline || a.intro)}</div>
         <div class="meta">${esc(a.repo)}:${esc(a.tag || 'latest')}${(a.ports && a.ports.length) ? ' · :' + a.ports[0] : ''}${tag ? `<span class="hub-search-tag">${tag}</span>` : ''}</div>
       </div>`;
    }).join('') : `<div class="sp-empty">${searching ? '该关键词没有匹配的镜像，可换个关键词重试' : (idxing ? '没有匹配的镜像，可换个关键词重试；或点「搜索全部镜像」在 Docker Hub 全站检索' : '没有匹配的镜像；可在上方输入镜像名后点「读取镜像」，或点「搜索全部镜像」检索 Docker Hub 全量镜像')}</div>`;
  },

  select(id) {
    const item = this.items.find(x => x.id === id);
    if (!item) return;
    this.selected = id;
    this.render();
    this.openDetail(item);
  },

  defaultVolumes(item) {
    if (item.volumes && item.volumes.length) return item.volumes;
    const meta = item.resolved && item.resolved.meta;
    if (meta && meta.volumes && meta.volumes.length) {
      return meta.volumes.map(v => `./data${v}:/${String(v).replace(/^\//, '')}`);
    }
    return [];
  },

  openDetail(item) {
    const meta = item.resolved ? item.resolved.meta : null;
    const ports = (meta && meta.ports && meta.ports.length) ? meta.ports : (item.ports || []);
    const mainPort = item.resolved && !item.port ? (ports[0] || '') : (item.port || ports[0] || '');
    const tags = [];
    tags.push(item.official ? '<span class="chip">Docker 官方镜像</span>' : '<span class="chip">社区镜像</span>');
    if (item.pulls) tags.push(`<span class="chip star">↓ ${fmtPulls(item.pulls)} 次拉取</span>`);
    if (item.stars) tags.push(`<span class="chip star">★ ${fmtStars(item.stars)} Stars</span>`);
    if (item.updated) tags.push(`<span class="chip">更新 ${esc(item.updated)}</span>`);
    if (item.builtin) tags.push('<span class="chip">精选 · 一键安装</span>');
    const highlights = (item.highlights || []).map(h => `<li>${esc(h)}</li>`).join('');
    const volumes = this.defaultVolumes(item);
    const env = item.env || { TZ: 'Asia/Shanghai' };
    const envText = Object.entries(env).map(([k, v]) => `${k}=${v}`).join('\n');
    const readinessText = item.readiness === 'http' ? '等待 HTTP 响应' : (item.readiness === 'tcp' ? '等待 TCP 端口监听' : '仅检查容器运行');
    const repoLink = `https://hub.docker.com/${item.repo.includes('/') ? 'r/' + item.repo : '_/' + item.repo}`;
    const metaVolumes = (meta && meta.volumes && meta.volumes.length) ? meta.volumes.map(esc).join('<br>') : '未声明';
    const wantMirror = item.mirror || this.preferredMirror || '';
    const effectiveMirror = (this.mirrorItems || []).some(m => m.pullable && this.checked(m) && m.host === wantMirror) ? wantMirror : '';
    $('hubDetail').innerHTML = `
      <h3>${esc(item.name)} <span class="chip">${esc(item.category)}</span></h3>
      ${item.tagline ? `<div class="hint" style="margin:5px 0 0;font-size:13px;color:#475569">${esc(item.tagline)}</div>` : ''}
      <div class="chips">${tags.join('')}</div>
      <div class="intro">${esc(item.intro || item.tagline || '（该镜像未提供简介）')}</div>
      ${highlights ? `<ul class="hl">${highlights}</ul>` : ''}
      <div class="kv">
        <span class="k">Docker Hub</span><span class="v"><a href="${esc(repoLink)}" target="_blank">${esc(item.repo)}</a></span>
        <span class="k">当前镜像</span><span class="v" id="hubImageLabel">${esc(this.pulledImage(item, item.tag || 'latest', effectiveMirror))}</span>
        <span class="k">暴露端口</span><span class="v">${ports.length ? ports.map(p => ':' + p).join(', ') : '镜像未声明端口'}</span>
        <span class="k">镜像数据卷</span><span class="v">${metaVolumes}</span>
        <span class="k">就绪检查</span><span class="v" id="hubReadinessLabel">${readinessText}</span>
      </div>
      <div class="hub-grid" style="grid-template-columns:1.4fr .8fr .8fr">
        <div class="field"><label>镜像标签（来自镜像站实时列表）</label><select id="hubTag"><option value="${esc(item.tag || 'latest')}">${esc(item.tag || 'latest')}</option></select></div>
        <div class="field"><label>主机端口</label><input type="text" id="hubHostPort" value="${esc(mainPort)}" placeholder="留空则不映射"></div>
        <div class="field"><label>容器端口</label><input type="text" id="hubContainerPort" value="${esc(mainPort)}" placeholder="留空则不映射"></div>
      </div>
      <div class="hub-grid" style="grid-template-columns:1fr">
        <div class="field"><label>拉取线路（国内镜像仓库前缀；NAS 未配置 registry-mirrors 时建议选择）</label><select id="hubMirror">${this.mirrorOptionHtml(effectiveMirror)}</select></div>
      </div>
      <div class="hub-grid" style="grid-template-columns:1fr 1fr">
        <div class="field"><label>数据卷映射（每行 主机路径:容器路径）</label><textarea id="hubVolumes" class="mini" spellcheck="false" placeholder="./data:/data">${esc(volumes.join('\n'))}</textarea></div>
        <div class="field"><label>环境变量（每行 KEY=VALUE）</label><textarea id="hubEnv" class="mini" spellcheck="false">${esc(envText)}</textarea></div>
      </div>
      <div class="field"><label>NAS 安装目录（与部署工具共用）</label><input type="text" id="hubInstallDir" value="${esc($('installDir').value)}"></div>
      <div class="actions">
        <button type="button" class="btn btn-primary" id="hubInstallBtn">一键安装</button>
        <button type="button" class="btn btn-ghost" id="hubPreviewBtn">查看 Compose</button>
        <span class="hint" id="hubTagHint">${item.resolved ? '已加载实时标签与镜像元数据' : '正在读取实时标签与镜像元数据…'}</span>
      </div>
      <div id="hubPreview" hidden></div>`;
    this.detail = item;
    const msel = $('hubMirror');
    if (msel) msel.value = [...msel.options].some(o => o.value === effectiveMirror) ? effectiveMirror : '';
    if (!item.resolved) this.enrich(item);
  },

  async enrich(item) {
    const seq = ++this.resolveSeq;
    try {
      const info = await apiCall('hub_resolve', 40000, `${item.repo}:${item.tag || 'latest'}`);
      if (seq !== this.resolveSeq) return;
      if (!info || !info.ok) {
        if (this.selected === item.id && $('hubTagHint')) $('hubTagHint').textContent = '实时信息读取失败：' + esc((info && info.error) || '未知错误');
        return;
      }
      item.resolved = info;
      if (this.selected !== item.id) return;
      const sel = $('hubTag');
      if (sel && info.tags && info.tags.length) {
        const cur = sel.value;
        sel.innerHTML = info.tags.map(t => `<option value="${esc(t)}">${esc(t)}</option>`).join('');
        sel.value = info.tags.includes(cur) ? cur : info.tags[0];
        const label = $('hubImageLabel');
        if (label) label.textContent = this.pulledImage(item, sel.value, ($('hubMirror') && $('hubMirror').value) || '');
      }
      const hint = $('hubTagHint');
      if (hint) {
        const parts = [`已读取 ${info.tags ? info.tags.length : 0} 个实时标签`];
        if (info.meta && info.meta.created) parts.push(`镜像构建于 ${info.meta.created}`);
        if (info.accel && info.accel.fastest) parts.push(`线路 ${String(info.accel.fastest).replace(/^https?:\/\//, '')}${info.accel.ms != null ? ' ' + Math.round(info.accel.ms) + 'ms' : ''}`);
        if (info.warnings && info.warnings.length) parts.push('部分实时数据不可用');
        hint.textContent = parts.join('，');
      }
      // 目录/搜索条目初始没有端口与数据卷：读到实时元数据后回填，点卡片即可直接一键安装
      const meta = info.meta || {};
      const mports = (meta.ports || []).filter(p => /^\d+$/.test(String(p))).map(p => Number(p));
      if (mports.length) {
        item.ports = mports; item.port = item.port || mports[0];
        const hp = $('hubHostPort'), cp = $('hubContainerPort');
        if (hp && cp && !hp.value.trim() && !cp.value.trim()) {
          hp.value = String(mports[0]); cp.value = String(mports[0]); item.readiness = 'tcp';
          const rl = $('hubReadinessLabel');
          if (rl) rl.textContent = '等待 TCP 端口监听';
        }
      }
      const volTa = $('hubVolumes');
      if (volTa && !volTa.value.trim()) {
        const vols = this.defaultVolumes(item);
        if (vols.length) volTa.value = vols.join('\n');
      }
    } catch (e) {
      if (this.selected === item.id && $('hubTagHint')) $('hubTagHint').textContent = '实时信息读取失败：' + String(e);
    }
  },

  collectSpec() {
    const item = this.detail;
    if (!item) return null;
    const tag = ($('hubTag') && $('hubTag').value) || item.tag || 'latest';
    const hostPort = $('hubHostPort') ? $('hubHostPort').value.trim() : '';
    const contPort = $('hubContainerPort') ? $('hubContainerPort').value.trim() : '';
    const hasPorts = !!(hostPort && contPort);
    return {
      image: `${item.repo}:${tag}`,
      mirror: ($('hubMirror') && $('hubMirror').value) || '',
      host_port: hasPorts ? hostPort : '',
      container_port: hasPorts ? contPort : '',
      volumes_text: $('hubVolumes') ? $('hubVolumes').value : '',
      env_text: $('hubEnv') ? $('hubEnv').value : '',
      command: item.command || '',
      user: item.user || '',
      readiness: hasPorts ? (item.readiness || 'tcp') : 'none',
    };
  },

  async install() {
    const item = this.detail;
    if (!item) return;
    const f = fields();
    if (!checkConnFields(f, false)) return;
    const dir = ($('hubInstallDir') && $('hubInstallDir').value.trim()) || f.installDir;
    if (!dir.startsWith('/')) { setStatus('安装目录必须是 NAS 上的绝对路径（以 / 开头）', 'err'); return; }
    $('installDir').value = dir;
    const spec = this.collectSpec();
    $('logbox').innerHTML = '';
    if ($('hubPreview')) $('hubPreview').hidden = true;
    setStatus(`正在一键安装 ${esc(item.name)}（${esc(spec.image)}）到 ${esc(dir)}…`, 'running');
    showTab('deploy');
    try {
      const r = await pywebview.api.hub_install(f.host, f.port, f.user, f.pwd, dir, spec);
      if (!r.ok) setStatus('无法启动安装：' + esc(r.error), 'err');
    } catch (e) { setStatus('安装调用异常：' + esc(String(e)), 'err'); }
  },

  async preview() {
    const spec = this.collectSpec();
    if (!spec) return;
    const box = $('hubPreview');
    if (!box) return;
    if (!box.hidden) { box.hidden = true; return; }
    try {
      const text = await apiCall('hub_preview', 15000, spec);
      box.innerHTML = `<div class="hint" style="margin:8px 0 4px">即将部署到 NAS 的 Compose 内容</div><pre class="compose-pre">${esc(text)}</pre>`;
      box.hidden = false;
    } catch (e) { setStatus('生成 Compose 预览失败：' + esc(String(e)), 'err'); }
  },

  async readImage() {
    const input = $('hubSearch');
    const ref = input.value.trim();
    if (!ref) { setStatus('请输入要读取的镜像名，例如 nginx:1.27 或 bitnami/redis', 'err'); return; }
    const btn = $('hubResolveBtn');
    btn.disabled = true; btn.textContent = '读取中…';
    setStatus(`正在读取镜像 ${esc(ref)} 的实时标签与元数据…`, 'running');
    try {
      const info = await apiCall('hub_resolve', 40000, ref);
      if (!info || !info.ok) {
        setStatus('读取镜像失败：' + esc((info && info.error) || '未知错误'), 'err');
        return;
      }
      const id = 'hubx-' + String(info.repo).replace(/[^a-z0-9]+/g, '-');
      const metaPorts = (info.meta && info.meta.ports) || [];
      const base = {
        id, name: info.name || info.repo, repo: info.repo, image: info.image, tag: info.tag,
        category: '镜像直装', port: metaPorts[0] || 0, ports: metaPorts,
        readiness: metaPorts.length ? 'tcp' : 'none',
        tagline: (info.meta && info.meta.description) || '按镜像名从 Docker Hub 解析的镜像',
        intro: (info.meta && info.meta.description) || `该镜像未提供简介，可直接安装后在容器内查看；来源：https://hub.docker.com/r/${info.repo}`,
        highlights: [], volumes: [], env: { TZ: 'Asia/Shanghai' },
        official: !!info.official, pulls: 0, stars: 0, updated: (info.meta && info.meta.created) || '',
        builtin: false, source: 'custom', resolved: info,
      };
      const old = this.items.find(x => x.id === id);
      if (old) Object.assign(old, base);
      else this.items.unshift(base);
      $('hubCategory').value = '全部';
      input.value = '';
      this._userPicked = true;
      this.selected = id;
      this.render();
      this.openDetail(old || base);
      setStatus(`已读取 ${esc(info.repo)}：${(info.tags || []).length} 个标签，暴露端口 ${metaPorts.join(', ') || '无'}`, 'ok');
    } catch (e) {
      setStatus('读取镜像异常：' + esc(String(e)), 'err');
    } finally { btn.disabled = false; btn.textContent = '读取镜像'; }
  },

  async onlineSearch(more) {
    let q;
    if (more && this.search) q = this.search.query;
    else q = $('hubSearch').value.trim();
    if (!q) { setStatus('请先输入搜索关键词（如 nginx、redis、plex），再点「搜索全部镜像」', 'err'); return; }
    const page = (more && this.search) ? this.search.page + 1 : 1;
    const btn = $('hubOnlineBtn');
    const moreBtn = $('hubMoreBtn');
    btn.disabled = true; btn.textContent = page > 1 ? '加载中…' : '搜索中…';
    if (moreBtn) moreBtn.disabled = true;
    setStatus(page > 1 ? `正在加载「${esc(q)}」第 ${page} 页镜像…` : `正在搜索 Docker Hub 全部镜像：${esc(q)}…`, 'running');
    try {
      const r = await apiCall('hub_search', 40000, q, page);
      if (!r || !r.online) {
        const reason = String((r && r.error) || '');
        const hostsBlocked = /hosts|127\.0\.0\.1/i.test(reason);
        setStatus('当前网络无法访问镜像搜索服务' + (hostsBlocked ? '（检测到本机 hosts 将其指向 127.0.0.1）' : '')
          + '；可稍后重试，或直接输入镜像名（如 nginx:1.27）点「读取镜像」。'
          + (reason ? ' 原因：' + reason : ''), 'warn');
        return;
      }
      const incoming = r.items || [];
      const added = [];
      for (const it of incoming) {
        if (it.source !== 'mirror') {
          it.ports = it.ports || []; it.port = it.port || 0; it.volumes = it.volumes || [];
          it.env = it.env || { TZ: 'Asia/Shanghai' }; it.highlights = it.highlights || []; it.readiness = it.readiness || 'tcp';
        }
        const idx = this.items.findIndex(x => x.id === it.id);
        if (idx >= 0) {
          const old = this.items[idx];
          // 内置精选条目保留原介绍与端口配置，仅合并搜索补充的拉取/星标数据
          if (!old.builtin) Object.assign(old, it);
        } else {
          this.items.push(it);
          added.push(it);
        }
      }
      const total = Number(r.total != null ? Number(r.total) : incoming.length);
      const source = r.source || (r.fallback ? 'mirror' : 'dockerhub');
      if (!more || !this.search || this.search.query.toLowerCase() !== q.toLowerCase()) {
        this.search = { query: q, items: [], total, page: 1, source, loadable: source === '1ms' || source === 'dockerhub', hint: r.hint || '' };
      }
      const seen = new Set(this.search.items.map(x => x.id));
      for (const it of incoming) {
        const ref = this.items.find(x => x.id === it.id) || it;
        if (!seen.has(ref.id)) { this.search.items.push(ref); seen.add(ref.id); }
      }
      this.search.page = page;
      this.search.total = total;
      this.search.source = source;
      this.search.loadable = source === '1ms' || source === 'dockerhub';
      this.search.hint = r.hint || '';
      this.render();
      if (r.fallback && incoming.length <= 1) {
        setStatus((r.hint || ('已通过镜像加速站读取镜像：' + q)) + '；点击结果即可配置并一键安装', 'ok');
      } else if (page > 1 && !added.length && !incoming.length) {
        setStatus(`「${q}」没有更多镜像了：已显示全部 ${this.search.items.length} / ${total} 个`, 'ok');
      } else {
        setStatus(`镜像搜索「${q}」：共 ${total} 个镜像，已显示 ${this.search.items.length} 个（第 ${page} 页）` + (added.length ? `，新增 ${added.length} 个` : ''), 'ok');
      }
    } catch (e) {
      setStatus('在线搜索异常：' + esc(String(e)), 'err');
    } finally {
      btn.disabled = false; btn.textContent = '搜索全部镜像';
      if ($('hubMoreBtn')) $('hubMoreBtn').disabled = false;
    }
  },

  loadMoreSearch() {
    if (!this.search) return;
    if (this.search.items.length >= this.search.total) { setStatus('已显示全部镜像', 'ok'); return; }
    return this.onlineSearch(true);
  }
};

$('hubSearch').addEventListener('input', () => {
  if (Hub.search && $('hubSearch').value.trim().toLowerCase() !== Hub.search.query.toLowerCase()) Hub.search = null;
  if (Hub.idx && Hub.idx.ready) {
    clearTimeout(Hub._idxTimer);
    Hub._idxTimer = setTimeout(() => Hub.loadIndexPage(1, true), 220);
  }
  Hub.render();
});
$('hubSearch').addEventListener('keydown', e => { if (e.key === 'Enter') Hub.readImage(); });
$('hubCategory').addEventListener('change', () => Hub.render());
$('hubList').addEventListener('click', e => {
  const card = e.target.closest('.app-card');
  if (card) { Hub._userPicked = true; Hub.select(card.dataset.hub); }
});
$('hubMoreBar').addEventListener('click', e => {
  if (e.target.closest('#hubMoreBtn')) Hub.loadMoreSearch();
  else if (e.target.closest('#hubDirMoreBtn')) Hub.loadMoreDir();
  else if (e.target.closest('#hubIdxMoreBtn')) Hub.loadMoreIdx();
});

// 全部镜像列表自动续载：列表滚到底部（「加载下一页」进入可视区）时自动追加下一页
if (typeof IntersectionObserver !== 'undefined') {
  const hubMoreSentinel = $('hubMoreBar');
  const hubMoreObserver = new IntersectionObserver(entries => {
    for (const en of entries) {
      if (!en.isIntersecting) continue;
      if (Hub.idx && Hub.idx.ready && Hub.idx.hasMore && !Hub.idx.loading && !hubMoreSentinel.hidden) Hub.loadMoreIdx();
    }
  }, { rootMargin: '300px' });
  hubMoreObserver.observe(hubMoreSentinel);
}
$('mirrorToggleBtn').addEventListener('click', () => {
  const box = $('mirrorBox');
  if (!box) return;
  box.hidden = !box.hidden;
  $('mirrorToggleBtn').textContent = box.hidden ? '镜像仓库设置' : '收起镜像仓库设置';
});
$('hubLoginBtn').addEventListener('click', () => HubAuth.open());
$('hubLogoutBtn').addEventListener('click', () => HubAuth.logout());
$('closeHubLoginBtn').addEventListener('click', () => HubAuth.close());
$('hubLoginSubmitBtn').addEventListener('click', () => HubAuth.submit());
$('hubLoginProvider').addEventListener('change', () => HubAuth.providerChanged());
$('hubLoginModal').addEventListener('click', e => { if (e.target === $('hubLoginModal')) HubAuth.close(); });
$('hubLoginSecret').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); HubAuth.submit(); } });
$('mirrorSelectAllBtn').addEventListener('click', () => Hub.selectAllMirrors());
$('mirrorClearBtn').addEventListener('click', () => Hub.clearMirrors());
$('mirrorList').addEventListener('change', e => {
  const chk = e.target.closest('[data-mirror-check]');
  if (chk) Hub.toggleMirror(chk.dataset.mirrorCheck, chk.checked);
});
$('hubDetail').addEventListener('click', e => {
  if (e.target.closest('#hubInstallBtn')) Hub.install();
  else if (e.target.closest('#hubPreviewBtn')) Hub.preview();
});
$('hubDetail').addEventListener('change', e => {
  if (e.target.id === 'hubTag' && Hub.detail) {
    const label = $('hubImageLabel');
    if (label) label.textContent = Hub.pulledImage(Hub.detail, e.target.value, ($('hubMirror') && $('hubMirror').value) || '');
  } else if (e.target.id === 'hubMirror' && Hub.detail) {
    Hub.preferredMirror = e.target.value || '';
    const label = $('hubImageLabel');
    if (label) label.textContent = Hub.pulledImage(Hub.detail, ($('hubTag') && $('hubTag').value) || Hub.detail.tag || 'latest', e.target.value);
    Hub.renderMirrors();
    setStatus(Hub.preferredMirror
      ? `已选择镜像仓库 ${Hub.preferredMirror}：一键安装将使用 ${Hub.preferredMirror}/... 前缀拉取镜像`
      : '已切回 Docker Hub 官方镜像名（不加镜像仓库前缀）', 'ok');
  }
});
$('hubResolveBtn').addEventListener('click', () => Hub.readImage());
$('hubOnlineBtn').addEventListener('click', () => Hub.onlineSearch());
$('hubGoDeployBtn').addEventListener('click', () => showTab('deploy'));
$('mirrorRefreshBtn').addEventListener('click', () => Hub.loadMirrors(true));
$('mirrorCopyAllBtn').addEventListener('click', () => {
  const r = Hub.mirrors || {};
  const list = (r.addresses && r.addresses.length)
    ? r.addresses
    : (Hub.mirrorItems || []).filter(m => m.pullable).map(m => m.base);
  if (!list.length) { setStatus('当前没有可复制的可用镜像仓库地址', 'warn'); return; }
  copyText(list.join('\n'), '全部镜像仓库地址');
});
$('mirrorCopyJsonBtn').addEventListener('click', () => {
  const text = (Hub.mirrors && Hub.mirrors.daemon_json) || '';
  if (!text) { setStatus('尚未探测到可用镜像仓库，无法生成 daemon.json', 'warn'); return; }
  copyText(text, ' daemon.json 配置');
});
$('mirrorList').addEventListener('click', e => {
  const use = e.target.closest('[data-mirror-use]');
  if (use) {
    const host = use.dataset.mirrorUse || '';
    const sel = $('hubMirror');
    const current = (sel && sel.value) || Hub.preferredMirror || '';
    const next = current === host ? '' : host;
    Hub.preferredMirror = next;
    if (sel) {
      sel.innerHTML = Hub.mirrorOptionHtml(next);
      sel.value = next;
    }
    Hub.renderMirrors();
    if (Hub.detail) {
      const label = $('hubImageLabel');
      if (label) label.textContent = Hub.pulledImage(Hub.detail, ($('hubTag') && $('hubTag').value) || Hub.detail.tag || 'latest', next);
    }
    setStatus(next
      ? `已选择镜像仓库 ${next}：一键安装将使用 ${next}/... 前缀拉取镜像`
      : '已取消镜像仓库前缀，使用 Docker Hub 官方镜像名', 'ok');
    return;
  }
  const cp = e.target.closest('[data-mirror-copy]');
  if (cp) copyText(cp.dataset.mirrorCopy || '', '镜像仓库地址');
});

const Accel = {
  label(base) { return String(base || '').replace(/^https?:\/\//, ''); },
  msText(v) { return v != null ? `${Math.round(v)} ms` : '不可达'; },
  async probe(force) {
    const hint = $('accelHint');
    if (force) { hint.textContent = '正在重新测速 GitHub 与 Docker 镜像线路…'; $('accelProbeBtn').disabled = true; }
    try {
      const r = await pywebview.api.accel_status(!!force);
      if (!r || !r.ok) { hint.textContent = '线路测速失败：' + String((r && r.error) || '未知错误'); return; }
      const pick = arr => (arr || []).find(x => x.ms != null) || (arr || [])[0] || {};
      const gh = pick(r.github), dm = pick(r.docker_registry || r.docker_tag);
      hint.textContent = `自动加速已启用：GitHub 线路 ${Accel.label(gh.base) || '-'}（${Accel.msText(gh.ms)}）｜Docker 镜像站 ${Accel.label(dm.base) || '-'}（${Accel.msText(dm.ms)}）`;
      const hh = $('hubAccelHint');
      if (hh) hh.textContent = `Docker Hub 自动加速：最快镜像站 ${Accel.label(dm.base) || '-'}（${Accel.msText(dm.ms)}），标签与元数据缓存 10 分钟`;
      const sh = $('storeAccelHint');
      if (sh && !sh.textContent) sh.textContent = `GitHub 自动加速：最快线路 ${Accel.label(gh.base) || '-'}（${Accel.msText(gh.ms)}），重复读取命中本地缓存`;
    } catch (e) {
      hint.textContent = '线路测速异常：' + String(e);
    } finally {
      if (force) $('accelProbeBtn').disabled = false;
    }
  }
};

const AiPanel = {
  async init() {
    try {
      const c = await pywebview.api.ai_config_get();
      if (c && c.ok) this.apply(c);
    } catch (e) { /* 配置读取失败时保持默认提示 */ }
  },
  apply(c) {
    $('aiBase').value = c.base_url || '';
    $('aiModel').value = c.model || '';
    $('aiAutoFix').checked = c.auto_fix !== false;
    $('aiKey').value = '';
    $('aiKey').placeholder = c.has_key ? `已保存：${c.key_masked}（留空不修改）` : 'sk-...';
    $('aiState').textContent = c.ready
      ? `AI 修复已启用：${c.model} @ ${c.base_url}`
      : '未配置 AI 接口时使用内置规则引擎';
  },
  payload() {
    return {
      base_url: $('aiBase').value.trim(), model: $('aiModel').value.trim(),
      api_key: $('aiKey').value.trim(), auto_fix: $('aiAutoFix').checked, enabled: true,
    };
  },
  async save() {
    try {
      const r = await pywebview.api.ai_config_save(this.payload());
      if (r && r.ok) { this.apply(r); setStatus('AI 修复设置已保存' + (r.ready ? '，Compose 异常时将自动调用 AI' : '，未填 API Key 时仅使用规则引擎'), 'ok'); }
      else setStatus('保存 AI 设置失败：' + String((r && r.error) || '未知错误'), 'err');
    } catch (e) { setStatus('保存 AI 设置异常：' + String(e), 'err'); }
  },
  async test() {
    const btn = $('aiTestBtn');
    btn.disabled = true; btn.textContent = '测试中…';
    $('aiState').textContent = '正在测试 AI 接口连接…';
    try {
      const r = await pywebview.api.ai_test(this.payload());
      if (r && r.ok) {
        $('aiState').textContent = `AI 接口可用：${r.reply || 'OK'}（${r.elapsed_ms} ms）`;
        setStatus('AI 接口测试通过', 'ok');
      } else {
        $('aiState').textContent = 'AI 接口不可用：' + String((r && r.error) || '未知错误');
        setStatus('AI 接口不可用：' + String((r && r.error) || '未知错误'), 'warn');
      }
    } catch (e) {
      $('aiState').textContent = 'AI 接口测试异常：' + String(e);
    } finally { btn.disabled = false; btn.textContent = '测试 AI 连接'; }
  },
  async fix() {
    const text = $('aiCompose').value;
    if (!text.trim()) { setStatus('请先在「Compose 源码诊断」中粘贴 Compose 内容', 'err'); return; }
    const btn = $('aiFixBtn');
    btn.disabled = true; btn.textContent = '诊断修复中…';
    setStatus('AI Compose 医生正在诊断源码并按 NAS 架构检查镜像…', 'running');
    try {
      const r = await pywebview.api.ai_fix_compose(text, $('host').value.trim(), parseInt($('port').value.trim(), 10) || 10000,
        $('user').value.trim(), $('pwd').value);
      this.renderResult(r);
      if (r && r.ok) setStatus(`Compose 诊断完成：${(r.issues || []).length} 条问题${r.ai_used ? '（AI 已参与修复）' : ''}${(r.builds || []).length ? '，已构建 ' + r.builds.length + ' 个适配镜像' : ''}`, 'ok');
      else setStatus('Compose 诊断失败：' + String((r && r.error) || '未知错误'), 'err');
    } catch (e) {
      setStatus('Compose 诊断异常：' + String(e), 'err');
    } finally { btn.disabled = false; btn.textContent = 'AI 诊断并修复 Compose'; }
  },
  renderResult(r) {
    const box = $('aiResult');
    if (!r || !r.ok) {
      box.innerHTML = `<div class="status err" style="margin-top:8px">诊断失败：${esc((r && r.error) || '未知错误')}</div>`;
      box.hidden = false;
      return;
    }
    const issues = r.issues || [];
    const items = issues.length
      ? issues.map(i => `<li>[${esc(i.level || 'info')}] ${esc(i.service ? i.service + '：' : '')}${esc(i.message || '')}</li>`).join('')
      : '<li>未发现语法、端口或镜像问题</li>';
    const warnings = (r.warnings || []).map(w => `<div class="hint warn">${esc(w)}</div>`).join('');
    const builds = (r.builds || []).map(b => `<span class="chip">已构建 ${esc(b.service)} → ${esc(b.image)}（${esc(b.platform)}）</span>`).join('');
    box.innerHTML = `
      <div class="hint" style="margin:10px 0 4px">诊断结果（${r.changed ? '已修复' : '无需修改'}${r.arch ? '，目标架构 ' + esc(r.arch) : ''}${r.ai_used ? '，AI 已参与' : ''}）</div>
      ${warnings}
      <ul class="hl">${items}</ul>
      ${builds ? `<div class="chips">${builds}</div>` : ''}
      <div class="hint" style="margin:8px 0 4px">修复后的 Compose</div>
      <pre class="compose-pre" id="aiFixedCompose">${esc(r.compose || '')}</pre>`;
    box.hidden = false;
  }
};

$('ghOauthLoginBtn').addEventListener('click', () => GhOauth.open());
$('ghOauthLogoutBtn').addEventListener('click', () => GhOauth.logout());
$('closeGhOauthBtn').addEventListener('click', () => GhOauth.close());
$('ghOauthDoneBtn').addEventListener('click', () => GhOauth.close(true));
$('ghOauthStartBtn').addEventListener('click', () => GhOauth.start());
$('ghOauthRestartBtn').addEventListener('click', () => GhOauth.start());
$('ghOauthChangeClientBtn').addEventListener('click', () => { GhOauth.stopPoll(); $('ghOauthModal').classList.remove('show'); $('ghOauthModal').setAttribute('aria-hidden', 'true'); GhOauth.open(); });
$('ghOauthCreateAppBtn').addEventListener('click', () => pywebview.api.github_oauth_open_create_app());
$('ghOauthOpenVerifyBtn').addEventListener('click', () => GhOauth.openVerify(false, !!(GhOauth.status && GhOauth.status.hosts_block)));
$('ghOauthUnblockBtn').addEventListener('click', () => GhOauth.unblock());
$('ghOauthCopyCodeBtn').addEventListener('click', () => copyText($('ghOauthCode').textContent || '', '授权码'));
$('ghOauthClientInput').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); GhOauth.start(); } });
$('ghOauthModal').addEventListener('click', e => { if (e.target === $('ghOauthModal')) GhOauth.close(); });
$('accelProbeBtn').addEventListener('click', () => Accel.probe(true));
$('aiSaveBtn').addEventListener('click', () => AiPanel.save());
$('aiTestBtn').addEventListener('click', () => AiPanel.test());
$('aiFixBtn').addEventListener('click', () => AiPanel.fix());

// 等 pywebview 注入完成后再启动各模块（此前 pywebview 不存在，直接调用会抛 ReferenceError 让所有初始化静默中断）；
// 每个模块独立启动、单独捕获异常：任一接口慢或失败都不影响其它模块
apiReady.then(() => {
  const boot = (name, fn) => {
    try {
      const p = fn();
      if (p && typeof p.catch === 'function') p.catch(err => uiError(name + '失败：' + ((err && err.message) || err)));
    } catch (err) {
      uiError(name + '失败：' + ((err && err.message) || err));
    }
  };
  boot('加载部署代码', async () => { $('deployCode').value = await pywebview.api.default_code(); });
  boot('商店初始化', () => Store.init());
  boot('Docker Hub 商店初始化', () => Hub.init());
  boot('访问令牌初始化', () => GhToken.init());
  boot('GitHub 授权状态刷新', () => GhOauth.refresh());
  boot('加速线路探测', () => Accel.probe(false));
  boot('AI 诊断面板初始化', () => AiPanel.init());
  setInterval(pollLogs, 250);
});
</script>
</body>
</html>
"""


class Backend:
    def __init__(self) -> None:
        self.logs: queue.Queue[dict] = queue.Queue()
        self.state = "idle"
        self.summary = ""
        self.result: dict = {}
        self.lock = threading.Lock()
        self.catalog: list[dict] = catalog()

    def _emit(self, msg: str, level: str = "info") -> None:
        self.logs.put({"t": time.strftime("%H:%M:%S"), "msg": str(msg), "level": level})

    def default_code(self) -> str:
        return DEFAULT_DEPLOY_CODE

    def poll_logs(self) -> dict:
        items = []
        while True:
            try:
                items.append(self.logs.get_nowait())
            except queue.Empty:
                break
        return {"logs": items}

    def get_status(self) -> dict:
        with self.lock:
            return {"state": self.state, "summary": self.summary, **self.result}

    def test_connection(self, host: str, port: int, username: str, password: str) -> dict:
        try:
            return test_connection(host, int(port), username, password)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def storage_spaces(self, host: str, port: int, username: str, password: str) -> list[dict]:
        try:
            return list_storage_spaces(host, int(port), username, password)
        except Exception as exc:
            self._emit(f"读取存储空间失败：{exc}", "err")
            raise RuntimeError(str(exc)) from exc

    def browse_dirs(self, host: str, port: int, username: str, password: str,
                    path: str = "/") -> list[dict]:
        try:
            return browse_remote_dirs(host, int(port), username, password, path)
        except Exception as exc:
            self._emit(f"读取目录失败：{exc}", "err")
            raise RuntimeError(str(exc)) from exc

    def create_dir(self, host: str, port: int, username: str, password: str,
                   parent: str, name: str) -> dict:
        try:
            return create_remote_dir(host, int(port), username, password, parent, name)
        except Exception as exc:
            self._emit(f"新建文件夹失败：{exc}", "err")
            raise RuntimeError(str(exc)) from exc

    def start_deploy(self, host: str, port: int, username: str, password: str,
                     install_dir: str, deploy_code: str) -> dict:
        with self.lock:
            if self.state == "running":
                return {"ok": False, "error": "已有部署任务正在执行"}
            self.state = "running"
            self.summary = ""
            self.result = {}
        threading.Thread(
            target=self._worker,
            args=(host, int(port), username, password, install_dir, deploy_code),
            daemon=True,
        ).start()
        return {"ok": True}

    def _worker(self, host: str, port: int, username: str, password: str,
                install_dir: str, deploy_code: str) -> None:
        try:
            result = deploy(host, port, username, password, install_dir,
                            deploy_code, PACKAGE_B64, log=self._emit)
            with self.lock:
                self.state = "done"
                self.result = result
        except (DeployError, ValueError, Exception) as exc:
            self._emit(f"错误：{exc}", "err")
            self._emit(traceback.format_exc(limit=3), "err")
            with self.lock:
                self.state = "error"
                self.summary = str(exc)

    # ---- GitHub Docker 镜像商店 ----

    def store_catalog(self) -> list[dict]:
        return self.catalog

    def store_sync(self, force: bool = False) -> dict:
        try:
            res = sync_github_info(self.catalog, timeout=7.0, force=bool(force))
            return res
        except Exception as exc:
            self._emit(f"GitHub 信息同步失败：{exc}", "warn")
            raise RuntimeError(str(exc)) from exc

    def github_token_get(self) -> dict:
        try:
            return github_token_info()
        except Exception as exc:
            return {"ok": False, "error": str(exc), "configured": False, "masked": ""}

    def github_token_save(self, token: str) -> dict:
        try:
            return save_github_token(token or "")
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def github_token_verify(self) -> dict:
        """校验本机已保存的访问令牌（OAuth 授权自动保存或手动填写），刷新配额/有效性状态。"""
        try:
            res = verify_github_token()
            if res.get("valid") is True:
                self._emit(f"GitHub 访问令牌验证通过：{res.get('masked') or ''}", "ok")
            elif res.get("valid") is False:
                self._emit(res.get("message") or "GitHub 访问令牌已失效，请重新授权登录", "warn")
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ---- GitHub OAuth 授权登录 ----

    def github_oauth_status(self) -> dict:
        try:
            return oauth_status()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def github_oauth_save_client(self, client_id: str) -> dict:
        try:
            res = save_client_id(client_id or "")
            if res.get("ok"):
                self._emit(f"GitHub OAuth Client ID 已保存：{res.get('client_id') or '（已清除）'}", "ok")
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def github_oauth_start(self, client_id: str = "") -> dict:
        try:
            res = oauth_start(client_id or "")
            if res.get("ok"):
                self._emit("已向 GitHub 申请设备授权码，等待在浏览器中确认授权", "info")
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def github_oauth_poll(self) -> dict:
        try:
            res = oauth_poll()
            if res.get("status") == "success":
                user = res.get("user") or {}
                self._emit(f"GitHub 账号 {user.get('login') or ''} 授权登录成功，已保存登录凭据", "ok")
            elif res.get("status") in ("expired", "denied", "error") and res.get("error"):
                self._emit(f"GitHub 授权未完成：{res.get('error')}", "warn")
            return res
        except Exception as exc:
            return {"ok": False, "status": "error", "error": str(exc)}

    def github_oauth_open_verify(self, prefer_proxy: bool = False) -> dict:
        try:
            return oauth_open_verify(bool(prefer_proxy))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def github_oauth_open_create_app(self, prefer_proxy: bool = False) -> dict:
        try:
            return oauth_open_create_app(bool(prefer_proxy))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def github_oauth_cancel(self) -> dict:
        try:
            return oauth_cancel()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def github_oauth_logout(self) -> dict:
        try:
            res = oauth_logout()
            self._emit("已退出 GitHub 授权登录，本地 Token 已清除", "info")
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def github_unblock_hosts(self) -> dict:
        try:
            res = unblock_github_hosts()
            if res.get("ok"):
                self._emit(res.get("message") or "hosts 屏蔽已解除", "ok")
            else:
                self._emit(f"解除 hosts 屏蔽失败：{res.get('error')}", "warn")
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def github_repo_info(self, repo: str) -> dict:
        try:
            info = github_repo_info(repo, timeout=10.0)
            return {"ok": True, **info}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def github_search(self, query: str, page: int = 1, force: bool = False, limit: int = 20) -> dict:
        try:
            return {"ok": True, **search_github_repos(query, limit=limit, force=bool(force),
                                                      timeout=12.0, page=int(page or 1))}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def store_compose_preview(self, app_id: str, custom_port: int | None,
                              custom_compose: str = "") -> str:
        if custom_compose:
            return custom_compose
        from app_store import STORE_APPS
        app = next((a for a in STORE_APPS if a.id == app_id), None)
        if app is None:
            raise RuntimeError(f"未找到项目：{app_id}")
        offset = 0
        if custom_port:
            offset = int(custom_port) - app.port
        return render_compose(app, port_offset=offset)

    def store_install(self, host: str, port: int, username: str, password: str,
                      install_dir: str, app_id: str, custom_port: int | None,
                      custom_compose: str = "", compose_filename: str = "compose.yaml",
                      repo: str = "") -> dict:
        with self.lock:
            if self.state == "running":
                return {"ok": False, "error": "已有部署任务正在执行"}
            self.state = "running"
            self.summary = ""
            self.result = {}
        threading.Thread(
            target=self._store_worker,
            args=(host, int(port), username, password, install_dir, app_id,
                  custom_port, custom_compose, compose_filename, repo),
            daemon=True,
        ).start()
        return {"ok": True}

    def _store_worker(self, host: str, port: int, username: str, password: str,
                      install_dir: str, app_id: str, custom_port: int | None,
                      custom_compose: str, compose_filename: str, repo: str = "") -> None:
        try:
            result = install_app(
                host, int(port), username, password, install_dir, app_id,
                custom_port=custom_port, custom_compose=custom_compose,
                compose_filename=compose_filename, log=self._emit, source_repo=repo,
                compose_source="github",
            )
            with self.lock:
                self.state = "done"
                self.result = result
        except (DeployError, ValueError, Exception) as exc:
            self._emit(f"安装失败：{exc}", "err")
            self._emit(traceback.format_exc(limit=3), "err")
            with self.lock:
                self.state = "error"
                self.summary = str(exc)

    # ---- 1Panel 应用商店（接入 GitHub 商店）----

    ONEPANEL_DETAIL_KEYS = ("key", "version", "versions", "ports", "primary", "primary_port",
                            "port_editable", "required", "secrets", "sidecars", "readiness",
                            "unsupported", "image", "notes", "host_net")

    def onepanel_sync(self, force: bool = False) -> dict:
        try:
            return sync_onepanel_store(force=bool(force))
        except Exception as exc:
            self._emit(f"1Panel 应用商店同步失败：{exc}", "warn")
            raise RuntimeError(str(exc)) from exc

    def onepanel_detail(self, key: str, version: str = "") -> dict:
        try:
            det = onepanel_app_detail(key, version or "")
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        out = {k: det.get(k) for k in self.ONEPANEL_DETAIL_KEYS}
        out["ok"] = True
        out["data_files"] = len(det.get("data_files") or [])
        return out

    def onepanel_preview(self, key: str, version: str, custom_port: int | None,
                         overrides: dict | None, nas_host: str = "") -> str:
        det = onepanel_app_detail(key, version or "")
        clean = {str(k): str(v) for k, v in (overrides or {}).items()}
        rendered = render_onepanel_compose(
            key, det["version"], container_name="preview",
            custom_port=custom_port, overrides=clean,
            host_ip=(nas_host or "127.0.0.1").strip(), detail=det,
        )
        return rendered["compose"]

    def onepanel_install(self, host: str, port: int, username: str, password: str,
                         install_dir: str, key: str, version: str = "",
                         custom_port: int | None = None, overrides: dict | None = None) -> dict:
        if not (install_dir or "").strip().startswith("/"):
            return {"ok": False, "error": "安装目录必须是 NAS 上的绝对路径（以 / 开头）"}
        with self.lock:
            if self.state == "running":
                return {"ok": False, "error": "已有部署任务正在执行"}
            self.state = "running"
            self.summary = ""
            self.result = {}
        clean = {str(k): str(v) for k, v in (overrides or {}).items()}
        threading.Thread(
            target=self._onepanel_worker,
            args=(host, int(port), username, password, install_dir, key, version or "",
                  custom_port, clean),
            daemon=True,
        ).start()
        return {"ok": True}

    def _onepanel_worker(self, host: str, port: int, username: str, password: str,
                         install_dir: str, key: str, version: str,
                         custom_port: int | None, overrides: dict) -> None:
        try:
            result = install_onepanel_app(
                host, port, username, password, install_dir, key, version,
                custom_port=custom_port, overrides=overrides, log=self._emit,
            )
            with self.lock:
                self.state = "done"
                self.result = result
        except (DeployError, ValueError, Exception) as exc:
            self._emit(f"安装失败：{exc}", "err")
            self._emit(traceback.format_exc(limit=3), "err")
            with self.lock:
                self.state = "error"
                self.summary = str(exc)

    # ---- Docker Hub 仓库商店 ----

    HUB_SPEC_KEYS = ("image", "host_port", "container_port", "volumes_text",
                     "env_text", "command", "container", "user", "readiness", "mirror")

    def hub_catalog(self) -> list[dict]:
        return hub_catalog()

    def hub_mirrors(self, force: bool = False) -> dict:
        """探测国内镜像仓库地址：可用状态、延迟、建议的 registry-mirrors / daemon.json。"""
        try:
            return mirror_status(force=bool(force))
        except Exception as exc:
            return {"ok": False, "error": str(exc), "items": [], "usable": [],
                    "addresses": [], "registry_mirrors": [], "daemon_json": "{\n  \"registry-mirrors\": []\n}"}

    def hub_resolve(self, ref: str) -> dict:
        try:
            info = resolve_image(ref, timeout=10.0)
            return {"ok": True, **info}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def hub_search(self, query: str, page: int = 1) -> dict:
        try:
            return search_hub(query, page=int(page or 1))
        except Exception as exc:
            return {"online": False, "items": [], "error": str(exc), "total": 0}

    def hub_catalog_page(self, page: int = 1) -> dict:
        """Docker Hub 全部镜像目录（分页，免登录）：全量索引尚未就绪时的首屏目录。"""
        try:
            return mirror_catalog(page=int(page or 1))
        except Exception as exc:
            return {"online": False, "items": [], "error": str(exc), "total": 0, "page": 1,
                    "hosts": [], "mirror_hosts": [], "skipped": [], "has_more": False}

    def hub_catalog_state(self) -> dict:
        """本机全量镜像索引状态：是否就绪、是否在后台自动同步、进度与更新时间。"""
        try:
            return catalog_sync_state()
        except Exception as exc:
            return {"ok": False, "error": str(exc), "ready": False, "syncing": False,
                    "phase": "error", "loaded": 0, "total": 0, "percent": 0}

    def hub_catalog_sync(self, force: bool = False) -> dict:
        """启动后台自动加载第三方镜像仓库的全部镜像列表（幂等；24 小时内不重复同步）。"""
        try:
            return catalog_sync_start(force=bool(force))
        except Exception as exc:
            return {"ok": False, "error": str(exc), "ready": False, "syncing": False,
                    "phase": "error", "loaded": 0, "total": 0, "percent": 0}

    def hub_catalog_query(self, query: str = "", page: int = 1, page_size: int = 60) -> dict:
        """在本机全量镜像索引里筛选并分页（毫秒级）；索引未就绪时回退在线分页目录。"""
        try:
            return catalog_query(query or "", int(page or 1), int(page_size or 60))
        except Exception as exc:
            return {"online": False, "index": False, "items": [], "error": str(exc), "total": 0,
                    "page": 1, "has_more": False, "source": "", "hosts": []}

    def hub_set_enabled_mirrors(self, hosts) -> dict:
        try:
            res = set_enabled_mirrors(hosts or [])
            self._emit("已启用国内镜像仓库：" + ("、".join(res.get("enabled_hosts") or []) or "无"), "info")
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def hub_auth_status(self) -> dict:
        try:
            return hub_auth_status()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def hub_login(self, provider: str = "mirror", username: str = "", secret: str = "") -> dict:
        try:
            res = hub_login(provider or "mirror", username or "", secret or "")
            if res.get("ok"):
                self._emit(res.get("message") or "仓库账号登录成功", "ok")
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def hub_logout(self) -> dict:
        try:
            res = hub_logout()
            self._emit("已退出仓库账号登录，本地凭据已清除", "info")
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _build_hub_spec(self, spec: dict) -> dict:
        data = dict(spec or {})
        kwargs = {k: data.get(k, "") for k in self.HUB_SPEC_KEYS if k != "image"}
        return build_image_spec(data.get("image", ""), **kwargs)

    def hub_preview(self, spec: dict) -> str:
        built = self._build_hub_spec(spec)
        return render_hub_compose(built)

    def hub_install(self, host: str, port: int, username: str, password: str,
                    install_dir: str, spec: dict) -> dict:
        try:
            built = self._build_hub_spec(spec)
        except DeployError as exc:
            return {"ok": False, "error": str(exc)}
        if not (install_dir or "").strip().startswith("/"):
            return {"ok": False, "error": "安装目录必须是 NAS 上的绝对路径（以 / 开头）"}
        with self.lock:
            if self.state == "running":
                return {"ok": False, "error": "已有部署任务正在执行"}
            self.state = "running"
            self.summary = ""
            self.result = {}
        threading.Thread(
            target=self._hub_worker,
            args=(host, int(port), username, password, install_dir, built),
            daemon=True,
        ).start()
        return {"ok": True}

    def _hub_worker(self, host: str, port: int, username: str, password: str,
                    install_dir: str, built: dict) -> None:
        try:
            result = install_hub_image(
                host, port, username, password, install_dir, built, log=self._emit,
            )
            with self.lock:
                self.state = "done"
                self.result = result
        except (DeployError, ValueError, Exception) as exc:
            self._emit(f"安装失败：{exc}", "err")
            self._emit(traceback.format_exc(limit=3), "err")
            with self.lock:
                self.state = "error"
                self.summary = str(exc)

    # ---- 自动加速 / AI Compose 医生 ----

    def accel_status(self, force: bool = False) -> dict:
        """并发测速 GitHub raw 线路，并返回国内镜像仓库的实测可用列表（来自 mirror_status）。"""
        from concurrent.futures import ThreadPoolExecutor

        def run_github():
            try:
                return net_accel.rank_bases("github_raw", RAW_BASES, probe_path="/", timeout=1.8, force=bool(force))
            except Exception as exc:  # noqa: BLE001
                return [{"base": b, "ms": None, "error": str(exc)} for b in RAW_BASES]

        def run_docker():
            try:
                data = mirror_status(force=bool(force))
                items = data.get("items") or []
                ranked = [{"base": it["base"], "ms": it.get("ms")} for it in items if it.get("pullable")]
                ranked += [{"base": it["base"], "ms": None, "error": it.get("detail") or "不可用"}
                           for it in items if not it.get("pullable")]
                return ranked or [{"base": b, "ms": None} for b in PUBLIC_MIRROR_BASES]
            except Exception as exc:  # noqa: BLE001
                return [{"base": b, "ms": None, "error": str(exc)} for b in PUBLIC_MIRROR_BASES]

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                f_github = pool.submit(run_github)
                f_docker = pool.submit(run_docker)
                return {"ok": True, "github": f_github.result(), "docker_registry": f_docker.result()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def ai_config_get(self) -> dict:
        try:
            return {"ok": True, **public_ai_config()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def ai_config_save(self, data: dict) -> dict:
        try:
            saved = save_ai_config(data or {})
            self._emit("AI 修复设置已保存" + (f"：{saved.get('model')}" if saved.get("ready") else "（未配置 API Key，将使用规则引擎）"), "ok")
            return {"ok": True, **saved}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def ai_test(self, data: dict | None = None) -> dict:
        try:
            cfg = load_ai_config()
            if data:
                merged = dict(cfg)
                for key in ("base_url", "model", "enabled", "auto_fix"):
                    if key in data and data[key] not in ("", None):
                        merged[key] = data[key]
                if str(data.get("api_key") or "").strip():
                    merged["api_key"] = str(data["api_key"]).strip()
                cfg = merged
            return ping_ai(cfg)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def ai_fix_compose(self, compose_text: str, host: str = "", port: int = 0,
                       username: str = "", password: str = "") -> dict:
        """诊断并修复 Compose：有 NAS 连接信息时同时做架构适配构建与 compose config 校验。"""
        text = compose_text or ""
        if not text.strip():
            return {"ok": False, "error": "请先粘贴 Compose 内容"}
        cfg = load_ai_config()
        ssh = None
        warnings: list[str] = []
        arch_machine = ""
        try:
            if host and username and password:
                ssh = SSHClientWrapper(host, int(port), username, password, log=self._emit, timeout=15)
                _, out, _ = ssh.run("uname -m", timeout=15, check=False, quiet=True)
                arch_machine = out.strip()
                try:
                    prepared = prepare_compose(ssh, text, log=self._emit, ai_config=cfg,
                                               nas_arch=arch_machine)
                    return {
                        "ok": True,
                        "compose": prepared["compose"],
                        "changed": prepared["changed"],
                        "issues": prepared["fixes"],
                        "builds": prepared["builds"],
                        "ai_used": prepared["ai_used"],
                        "arch": prepared["arch"],
                        "warnings": warnings,
                    }
                except DeployError as exc:
                    warnings.append(str(exc))
                    report = diagnose_compose(text, nas_arch=arch_machine or "x86_64",
                                              check_remote=True)
                    fixed = report["compose"]
                    ai_used = False
                    if llm_ready(cfg) and cfg.get("enabled", True):
                        repaired, note = ai_repair(fixed, str(exc), cfg, nas_arch=arch_machine)
                        if repaired:
                            fixed, ai_used = repaired, True
                            report["issues"].append({"code": "ai_fix", "level": "info", "service": "",
                                                     "message": note, "fixed": True})
                    return {
                        "ok": True,
                        "compose": fixed,
                        "changed": bool(report["changed"] or ai_used),
                        "issues": report["issues"],
                        "builds": [],
                        "ai_used": ai_used,
                        "arch": f"linux/{docker_arch(arch_machine)}",
                        "warnings": warnings,
                    }
            # 离线：仅规则诊断 + 可选 AI 修复
            report = diagnose_compose(text, check_remote=True)
            fixed = report["compose"]
            ai_used = False
            if llm_ready(cfg) and cfg.get("enabled", True) and not all(
                i.get("level") in ("info",) or i.get("fixed") for i in report["issues"]
            ):
                problems = "\n".join(i.get("message", "") for i in report["issues"] if not i.get("fixed"))
                repaired, note = ai_repair(fixed, problems or "请检查并优化 Compose", cfg)
                if repaired:
                    fixed, ai_used = repaired, True
                    report["issues"].append({"code": "ai_fix", "level": "info", "service": "",
                                             "message": note, "fixed": True})
            return {
                "ok": True,
                "compose": fixed,
                "changed": bool(report["changed"] or ai_used),
                "issues": report["issues"],
                "builds": [],
                "ai_used": ai_used,
                "arch": "",
                "warnings": warnings,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            if ssh is not None:
                ssh.close()


def main() -> None:
    api = Backend()
    webview.create_window(
        "NAS部署助手",
        html=HTML,
        js_api=api,
        width=1080,
        height=820,
        min_size=(820, 620),
        background_color="#f5f7fb",
    )
    webview.start(gui="edgechromium", private_mode=False)


if __name__ == "__main__":
    main()
