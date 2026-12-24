# -*- coding: utf-8 -*-
"""NAS 文件整理工具 —— 本地 Web 服务（Python 标准库，零依赖）。

两个模块：
  1. 去编号前缀（音乐/任意文件，目录与扩展名可配）
  2. 重复文件清理（精确哈希 + 音乐近重复，目录与扩展名可配，隔离可回滚）

环境变量：
  DATA_ROOT   数据根挂载路径（默认 /data）
  MUSIC_ROOT  音乐库路径（默认 /data/music）
  DB_PATH     极音乐 sqlite3 路径（默认 /db/zmusic.sqlite3）
  DATA_DIR    会话/备份数据目录（默认 /app/data）
  PORT        监听端口（默认 8000）
"""
import json
import os
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import core
import db as dbmod
import dedup
import renamer

DATA_ROOT = os.environ.get("DATA_ROOT", "/data")
MUSIC_ROOT = os.environ.get("MUSIC_ROOT", "/data/music")
DB_PATH = os.environ.get("DB_PATH", "/db/zmusic.sqlite3")
DATA_DIR = os.environ.get("DATA_DIR", "/app/data")
PORT = int(os.environ.get("PORT", "8000"))
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

SESS_DIR = os.path.join(DATA_DIR, "sessions")
BACKUP_DIR = os.path.join(DATA_DIR, "db-backups")


def _parse_min_size_mb(raw) -> float:
    """严格解析最小文件大小（MB），非法值抛出 ValueError。"""
    if raw is None or str(raw).strip() == "":
        return 0.0
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("最小文件大小必须是数字") from exc
    if value != value or value in (float("inf"), float("-inf")) or value < 0:
        raise ValueError("最小文件大小不能为负数或非有限数")
    return value


def _db_index():
    if not os.path.exists(DB_PATH):
        return {}
    return dbmod.load_index(DB_PATH)


def _resolve_roots(root_text: str) -> list[str]:
    """把多路径文本解析为容器内绝对路径列表，越界/不存在的跳过。"""
    roots = []
    for r in core.split_paths(root_text):
        try:
            roots.append(dedup.safe_join(DATA_ROOT, r))
        except ValueError:
            continue
    return roots


def _precheck_conflicts(entries: list[dict], db_index: dict) -> None:
    """预判 DB 唯一索引冲突：新 hash 被其他记录占用 → 标 conflict。"""
    if not os.path.exists(DB_PATH):
        return
    conn = dbmod.connect(DB_PATH)
    try:
        for item in entries:
            if item["status"] != "ready" or item["db_row"] is None:
                continue
            new_path = dbmod.DB_PREFIX + "/" + item["rel_new"]
            new_hash = dbmod.md5(new_path)
            clash = conn.execute(
                "SELECT id FROM song WHERE user_name=? AND song_path_hash=? AND id<>?",
                (item["db_row"]["user_name"], new_hash, item["db_row"]["id"]),
            ).fetchone()
            if clash:
                item["status"] = "conflict"
                item["reason"] = "DB 路径哈希冲突，已跳过"
    finally:
        conn.close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send(self, code, payload, ctype="application/json; charset=utf-8"):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

    def _query(self):
        q = self.path.split("?")[1] if "?" in self.path else ""
        return dict(p.split("=", 1) for p in q.split("&") if "=" in p)

    def do_GET(self):
        try:
            self._route_get()
        except ValueError as exc:
            self._send(400, {"error": str(exc)})
        except Exception as exc:
            self._send(500, {"error": "服务内部错误：" + str(exc)})

    def _route_get(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            self._page()
        elif path == "/api/scan":
            self._rename_scan()
        elif path == "/api/dedup/scan":
            self._dedup_scan()
        elif path == "/api/sessions":
            self._sessions()
        elif path.startswith("/api/session/"):
            self._session_detail(path.rsplit("/", 1)[-1])
        elif path == "/api/presets":
            self._presets()
        elif path == "/api/browse":
            self._browse()
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        try:
            self._route_post()
        except ValueError as exc:
            self._send(400, {"error": str(exc)})
        except Exception as exc:
            self._send(500, {"error": "服务内部错误：" + str(exc)})

    def _route_post(self):
        path = self.path.split("?")[0]
        if path == "/api/execute":
            self._rename_execute()
        elif path == "/api/dedup/execute":
            self._dedup_execute()
        elif path == "/api/rollback":
            self._rollback()
        elif path == "/api/dedup/rollback":
            self._rollback()
        else:
            self._send(404, {"error": "not found"})

    def _page(self):
        try:
            with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except OSError as e:
            self._send(500, {"error": str(e)})

    # ---------- 去前缀 ----------

    def _rename_scan(self):
        params = self._query()
        root_text = urllib.parse.unquote(params.get("root", "music"))
        sub = urllib.parse.unquote(params.get("sub", "")).strip("/")
        exts = core.parse_exts(urllib.parse.unquote(params.get("exts", "")))
        apply_lrc = params.get("lrc", "1") != "0"
        roots = _resolve_roots(root_text)
        idx = _db_index()
        result = renamer.scan(roots, sub, idx, apply_lrc, exts)
        _precheck_conflicts(result["entries"], idx)
        for e in result["entries"]:
            if e["db_row"]:
                e["db_id"] = e["db_row"]["id"]
            e.pop("db_row", None)
        self._send(200, result)

    def _rename_execute(self):
        body = self._body()
        root_text = body.get("root") or "music"
        sub = (body.get("sub") or "").strip("/")
        exts = core.parse_exts(body.get("exts", ""))
        apply_lrc = body.get("lrc", True)
        sync_db = body.get("sync_db", True)
        only_ids = set(body.get("ids") or [])

        roots = _resolve_roots(root_text)
        idx = _db_index()
        result = renamer.scan(roots, sub, idx, apply_lrc, exts)
        entries = result["entries"]
        _precheck_conflicts(entries, idx)

        if only_ids:
            for e in entries:
                if e["rel_old"] not in only_ids:
                    e["status"] = "skip"

        ready = [e for e in entries if e["status"] == "ready"]
        ts = time.strftime("%Y%m%d-%H%M%S")
        session_dir = os.path.join(SESS_DIR, ts)
        disk, session = renamer.execute_plan(ready, session_dir)

        db_stats = {"updated": 0, "skipped": 0, "no_db": 0, "conflicts": [], "backup": None}
        if sync_db and ready:
            db_stats = dbmod.apply_plan(DB_PATH, ready, BACKUP_DIR)

        session["db_stats"] = db_stats
        session["sync_db"] = sync_db
        session["root"] = root_text
        with open(os.path.join(session_dir, "plan.json"), "w", encoding="utf-8") as f:
            json.dump(session, f, ensure_ascii=False, indent=1)

        self._send(200, {"session": ts, "disk": disk, "db": db_stats, "stats": result["stats"]})

    # ---------- 去重 ----------

    def _dedup_scan(self):
        params = self._query()
        root_text = urllib.parse.unquote(params.get("root", "music"))
        exts = core.parse_exts(urllib.parse.unquote(params.get("exts", "")))
        min_mb = _parse_min_size_mb(params.get("min_size", "0.5"))
        min_size = int(min_mb * 1024 * 1024)
        include_near = params.get("near", "1") != "0"
        roots_rel = core.split_paths(root_text) or ["music"]
        idx = _db_index()
        groups, stats = dedup.scan(roots_rel, exts, min_size, include_near, idx)
        # 剥离 db_row 大字段，仅保留标记
        out_groups = []
        for g in groups:
            keep = g["keep"]
            dups = []
            for d in g["duplicates"]:
                dups.append({
                    "path": d["path"], "rel": d["rel"], "size": d["size"],
                    "ext": d["ext"], "duration": d.get("duration"),
                    "has_db": d.get("db_row") is not None,
                })
            out_groups.append({
                "kind": g["kind"], "hash": g.get("hash"), "wasted": g["wasted"],
                "keep": {"path": keep["path"], "rel": keep["rel"], "size": keep["size"],
                         "ext": keep["ext"], "duration": keep.get("duration")},
                "duplicates": dups,
            })
        self._send(200, {"groups": out_groups, "stats": stats})

    def _dedup_execute(self):
        body = self._body()
        root_text = body.get("root") or "music"
        exts = core.parse_exts(body.get("exts", ""))
        min_mb = _parse_min_size_mb(body.get("min_size", 0.5))
        min_size = int(min_mb * 1024 * 1024)
        include_near = body.get("near", True)
        sync_db = body.get("sync_db", True)
        selected = set(body.get("selected") or [])

        roots_rel = core.split_paths(root_text) or ["music"]
        idx = _db_index()
        groups, stats = dedup.scan(roots_rel, exts, min_size, include_near, idx)

        # 只保留勾选的副本（selected 为空 = 全部）
        if selected:
            for g in groups:
                g["duplicates"] = [d for d in g["duplicates"] if d["path"] in selected]
            groups = [g for g in groups if g["duplicates"]]

        ts = time.strftime("%Y%m%d-%H%M%S")
        session_dir = os.path.join(SESS_DIR, ts)
        session, disk = dedup.execute(groups, roots_rel, session_dir, sync_db, DB_PATH, BACKUP_DIR)
        session["root"] = root_text
        with open(os.path.join(session_dir, "plan.json"), "w", encoding="utf-8") as f:
            json.dump(session, f, ensure_ascii=False, indent=1)
        self._send(200, {"session": ts, "disk": disk, "db": session["db_stats"], "stats": stats})

    # ---------- 会话 / 回滚 ----------

    def _sessions(self):
        out = []
        if os.path.isdir(SESS_DIR):
            for name in sorted(os.listdir(SESS_DIR), reverse=True):
                p = os.path.join(SESS_DIR, name, "plan.json")
                if os.path.exists(p):
                    try:
                        sess = json.load(open(p, encoding="utf-8"))
                        out.append({
                            "id": name,
                            "mode": sess.get("mode", "rename"),
                            "created_on": sess.get("created_on"),
                            "count": len(sess.get("plan", [])),
                            "root": sess.get("root"),
                            "db_stats": sess.get("db_stats"),
                        })
                    except OSError:
                        pass
        self._send(200, {"sessions": out})

    def _session_detail(self, sid):
        p = os.path.join(SESS_DIR, sid, "plan.json")
        if not os.path.exists(p):
            self._send(404, {"error": "session not found"})
            return
        sess = json.load(open(p, encoding="utf-8"))
        self._send(200, sess)

    def _rollback(self):
        body = self._body()
        sid = body.get("session")
        p = os.path.join(SESS_DIR, sid, "plan.json")
        if not os.path.exists(p):
            self._send(404, {"error": "session not found"})
            return
        sess = json.load(open(p, encoding="utf-8"))
        mode = sess.get("mode", "rename")

        if mode == "dedup":
            disk = dedup.rollback(sess)
            db_stats = dbmod.restore_removed(DB_PATH, sess) if os.path.exists(DB_PATH) else {"restored": 0}
        else:
            roots = [dedup.safe_join(DATA_ROOT, r) for r in
                     core.split_paths(sess.get("root", "music"))]
            disk = renamer.rollback_disk(roots, sess)
            db_stats = {"restored": 0}
            if any(i.get("db_row") for i in sess["plan"]):
                db_stats = dbmod.rollback(DB_PATH, sess)
        self._send(200, {"session": sid, "disk": disk, "db": db_stats})

    def _browse(self):
        q = self._query()
        rel = urllib.parse.unquote(q.get("dir", "")).strip("/")
        try:
            base = dedup.safe_join(DATA_ROOT, rel)
        except ValueError:
            self._send(400, {"error": "路径越界"})
            return
        if not os.path.isdir(base):
            self._send(404, {"error": "目录不存在"})
            return
        dirs = []
        skip = {"备份", "renamer-data", "docker", "ollama", "songloft",
                "downloads", ".thumbnails", ".git",
                # 容器/服务应用目录，避免被选入文件整理范围
                "data", "emulatorjs", "emulatorjsdata", "go-music", "mcsmanager",
                "music-tag-web", "nas-cab", "SPlayer", "x9", "PD2301",
                "日志文件", "迅雷下载"}
        for name in sorted(os.listdir(base)):
            if name.startswith(".") or name in skip:
                continue
            p = os.path.join(base, name)
            if not os.path.isdir(p):
                continue
            dirs.append({"name": name,
                         "rel": os.path.relpath(p, DATA_ROOT).replace("\\", "/")})
        if os.path.normpath(base) == os.path.normpath(DATA_ROOT):
            parent = None
        else:
            parent = os.path.relpath(os.path.dirname(base), DATA_ROOT).replace("\\", "/")
            parent = "" if parent in (".", "..") else parent
        self._send(200, {"current": rel, "parent": parent, "dirs": dirs})

    def _presets(self):
        self._send(200, {"presets": core.EXT_PRESETS})


def main():
    os.makedirs(SESS_DIR, exist_ok=True)
    os.makedirs(BACKUP_DIR, exist_ok=True)
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[nas-tool] listening on :{PORT}  data={DATA_ROOT}  music={MUSIC_ROOT}  db={DB_PATH}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
