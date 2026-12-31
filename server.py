#!/usr/bin/env python3
"""grill-visual: 質問票の配信・回答受信・統合ページ(127.0.0.1:8787、ループバック限定)。

GET  /  /index.html   … 統合ページ(dashboard.html。スキルのディレクトリから毎回読む)
GET  /api/state       … 全題材の状態 JSON(state.scan の結果。待ち/回答済み/完了/エラー)
GET  /p/  /p/<名前>/  … プロジェクトごとの説明ページの固定のページ(pages.html。左に一覧、右で開く)
GET  /api/pages[?project=] … プロジェクトの一覧、またはそのプロジェクトのページの一覧(pages.py)
GET  /<file>.html 等  … ~/.agent/diagrams/ の静的配信(従来どおり)
POST /submit          … 質問票の回答 JSON を ~/.agent/diagrams/answers/ に保存
                        (エージェントはこのファイルの出現を監視して回答を受け取る)
POST /api/archive     … {"topic": str, "archived": bool} を .grill-dashboard.json に保存
GET  /api/chat?topic= … その題材の各問のチャット({"messages": [...]})
POST /api/chat        … {"topic": str, "q": "Q3", "text": str} をユーザーの発言として追記
                        (AI は chat.py watch で受け取り、chat.py reply で返事を書く)
GET  /ui-comments/overlay.js、/api/threads… … ui-comments の専用サーバー(127.0.0.1:GRILL_UI_COMMENTS_PORT、
                        既定 4320)への中継。GRILL_UI_COMMENTS=1 のときだけ。そのときは統合ページ・
                        説明の固定のページ(/p/…)・説明のページと質問票(直下と /p/<名前>/ の *.html)の </body> の前に道具の <script> を差し込む

環境変数(テスト用。通常は未設定でよい):
  GRILL_ROOT … 配信ルート(既定 ~/.agent/diagrams)
  GRILL_PORT … ポート(既定 8787)
  GRILL_UI_COMMENTS … 1 なら ui-comments を入れる(serve.sh と trial.sh が付ける)
"""
from __future__ import annotations

import functools
import http.client
import json
import os
import re
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import chat
import pages
import state

ROOT = state.resolve_root()
PORT = int(os.environ.get("GRILL_PORT", "8787"))
BIND = "127.0.0.1"
SKILL_DIR = Path(__file__).resolve().parent
DASHBOARD = SKILL_DIR / "dashboard.html"
PAGES_HTML = SKILL_DIR / "pages.html"
DOC_RE = re.compile(r"^/(?:p/[^/]+/)?[^/]+\.html$")  # 質問票と説明のページ(直下か /p/<名前>/ の中)
SHARED_PARTS_RE = re.compile(r"^/p/([^/]+)/(design-system/.*)$")
MAX_BODY_BYTES = 1_000_000
DRAIN_LIMIT_BYTES = 8 * MAX_BODY_BYTES  # 大きすぎる本文は読み捨ててから 400 を返す(この上限を超えたら切る)
NO_STORE = "no-store"
UI_COMMENTS_PORT = int(os.environ.get("GRILL_UI_COMMENTS_PORT", "4320"))
UI_COMMENTS_PREFIXES = ("/api/threads",)
UI_COMMENTS = os.environ.get("GRILL_UI_COMMENTS") == "1"
# ボタンの初期位置。質問票の iframe の中にも同じボタンが右下にあるので、外側のページでは上のバーの空きに置く。
# 前の初期位置から変えたときは SEED の番号を上げると、一度だけ置き直す。ドラッグで動かした位置はそのまま使われる
UI_COMMENTS_SEED = """<script>
  try {
    var key = "ui-comments:" + location.origin + ":%(project)s:pos", seeded = key + ":seed";
    if (localStorage.getItem(seeded) !== "v3") {
      localStorage.setItem(key, JSON.stringify({ x: Math.max(0, innerWidth - (innerWidth > 700 ? 300 : 60)), y: 0 }));
      localStorage.setItem(seeded, "v3");
    }
  } catch (e) { /* 保存できなければ既定の位置 */ }
</script>
"""
# board は質問票と説明のページを自分の /grill/ の下に中継し、ui-comments も自分のものを持つ。
# そこで読み込むとコメントが board の保存先に混ざるので、このサーバーから直に開いたときだけ読み込む
UI_COMMENTS_LOADER = """<script>
  if (%(direct)s.test(location.pathname)) {
    var uic = document.createElement("script");
    uic.src = "/ui-comments/overlay.js"; uic.dataset.project = "%(project)s";
    document.body.appendChild(uic);
  }
</script>
"""


def ui_comments_snippet(project: str, direct: str, *, seed: bool) -> str:
    """差し込む HTML。direct は、直に開いたときのパスに当たる JS の正規表現。"""
    values = {"project": project, "direct": direct}
    return (UI_COMMENTS_SEED % values if seed else "") + UI_COMMENTS_LOADER % values


UI_COMMENTS_DASHBOARD = ui_comments_snippet("grill-dashboard", r"/^\/(index\.html)?$/", seed=True)
UI_COMMENTS_PAGES = ui_comments_snippet("grill-pages", r"/^\/p\//", seed=True)
UI_COMMENTS_DOC = ui_comments_snippet("grill-doc", r"/^\/(p\/[^\/]+\/)?[^\/]+\.html$/", seed=False)
UI_COMMENTS_SHEET = ui_comments_snippet("grill-sheet", r"/^\/grill-/", seed=False)


def inject_before_body_end(html: bytes, snippet: str) -> bytes:
    """</body> の直前に snippet を入れる。</body> が無ければ末尾に足す。"""
    data = snippet.encode("utf-8")
    i = html.rfind(b"</body>")
    return html + data if i < 0 else html[:i] + data + html[i:]

_ARCHIVE_LOCK = threading.Lock()


class Handler(SimpleHTTPRequestHandler):
    # ブラウザが接続を掴んだままでも他のリクエストを受けられるよう
    # ThreadingHTTPServer で並行処理し、放置接続はタイムアウトで切る
    timeout = 30

    def __init__(self, *args, root: Path, **kwargs):
        self.root = root
        super().__init__(*args, directory=str(root), **kwargs)

    # ---------------------------------------------------------------- 応答ヘルパ

    def _send_bytes(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", NO_STORE)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, doc: dict, status: int = 200) -> None:
        body = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status)

    def _discard_body(self, length: int) -> None:
        remaining = min(length, DRAIN_LIMIT_BYTES)
        while remaining > 0:
            chunk = self.rfile.read(min(65536, remaining))
            if not chunk:
                break
            remaining -= len(chunk)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if length > MAX_BODY_BYTES:
            self._discard_body(length)
        if not 0 < length <= MAX_BODY_BYTES:
            raise ValueError("invalid body size")
        doc = json.loads(self.rfile.read(length))
        if not isinstance(doc, dict):
            raise ValueError("body must be a JSON object")
        return doc

    # ---------------------------------------------------------------- GET / HEAD

    def _is_ui_comments(self, path: str) -> bool:
        if not UI_COMMENTS:
            return False
        return path == "/ui-comments/overlay.js" or any(
            path == p or path.startswith(p + "/") for p in UI_COMMENTS_PREFIXES
        )

    def _proxy_ui_comments(self, path: str) -> None:
        """ui-comments の専用サーバーへそのまま渡す。Host は 127.0.0.1、Origin は渡さない
        (専用サーバーの名前の確認はループバックとして通るので、よそのサイトからの書き込みはここで断る)。"""
        length = int(self.headers.get("Content-Length", 0) or 0)
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc.lower() != self.headers.get("Host", "").lower():
            self._discard_body(length)
            self.send_error(403, "cross-origin request")
            return
        if length > MAX_BODY_BYTES:
            self._discard_body(length)
            self.send_error(413)
            return
        body = self.rfile.read(length) if length else None
        target = "/overlay.js" if path == "/ui-comments/overlay.js" else self.path
        headers = {"Content-Type": self.headers.get("Content-Type", "application/json")} if body is not None else {}
        conn = http.client.HTTPConnection("127.0.0.1", UI_COMMENTS_PORT, timeout=10)
        try:
            conn.request(self.command, target, body=body, headers=headers)
            res = conn.getresponse()
            data = res.read()
        except OSError:
            self.send_error(502, "ui-comments server is not running")
            return
        finally:
            conn.close()
        self._send_bytes(data, res.getheader("Content-Type", "application/octet-stream"), res.status)

    def _route_get(self, path: str) -> bool:
        """自前のルートなら応答して True。静的配信に任せるなら False。"""
        if self._is_ui_comments(path):
            self._proxy_ui_comments(path)
        elif path in ("/", "/index.html"):
            self._send_dashboard()
        elif UI_COMMENTS and DOC_RE.match(path):
            self._send_doc_with_comments(path)
        elif path == "/api/state":
            self._send_json(state.snapshot_to_dict(state.scan(self.root)))
        elif path == "/api/chat":
            self._get_chat()
        elif path == "/api/pages":
            self._get_pages()
        elif path in ("/p", "/p/") or (path.startswith("/p/") and path.endswith("/") and path.count("/") == 3):
            self._send_pages_html(path)
        elif path.startswith("/p/") and path.count("/") == 2 and pages.valid_project(path[3:]):
            self.send_response(301)  # /p/<名前> → /p/<名前>/(ページの中の相対リンクのため)
            self.send_header("Location", path.rsplit("/", 1)[1] + "/")  # 相対(board の中継の下でも同じ所へ)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif path.startswith("/api/"):
            self.send_error(404)
        else:
            return False
        return True

    def _send_dashboard(self) -> None:
        try:
            body = DASHBOARD.read_bytes()
        except OSError as exc:
            self.log_error("dashboard.html を読めない: %s", exc)
            self.send_error(500, "dashboard.html is missing")
            return
        if UI_COMMENTS:
            body = inject_before_body_end(body, UI_COMMENTS_DASHBOARD)
        self._send_bytes(body, "text/html; charset=utf-8")

    def _send_doc_with_comments(self, path: str) -> None:
        """質問票・説明のページに ui-comments の <script> を差し込んで返す。"""
        parts = unquote(path).split("/")  # 日本語の名前は符号化されて届く
        if len(parts) != path.count("/") + 1 or ".." in parts:
            self.send_error(404)
            return
        try:
            body = self.root.joinpath(*parts[1:]).read_bytes()
        except (OSError, ValueError):
            self.send_error(404)
            return
        snippet = UI_COMMENTS_SHEET if parts[-1].startswith("grill-") else UI_COMMENTS_DOC
        self._send_bytes(inject_before_body_end(body, snippet), "text/html; charset=utf-8")

    def _send_pages_html(self, path: str) -> None:
        name = path.strip("/")[2:]
        if name and not pages.valid_project(name):
            self.send_error(404)
            return
        try:
            body = PAGES_HTML.read_bytes()
        except OSError as exc:
            self.log_error("pages.html を読めない: %s", exc)
            self.send_error(500, "pages.html is missing")
            return
        if UI_COMMENTS:
            body = inject_before_body_end(body, UI_COMMENTS_PAGES)
        self._send_bytes(body, "text/html; charset=utf-8")

    def _get_pages(self) -> None:
        query = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        project = (query.get("project") or [""])[0]
        if not project:
            self._send_json({"projects": pages.projects(self.root)})
            return
        try:
            found = pages.project_pages(self.root, project)
        except ValueError as exc:
            self.send_error(400, str(exc))
            return
        self._send_json({"project": project, "pages": found})

    def _get_chat(self) -> None:
        query = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        topic = (query.get("topic") or [""])[0]
        try:
            messages = chat.read(self.root, topic)
        except ValueError as exc:
            self.send_error(400, str(exc))
            return
        self._send_json({"messages": messages})

    def _shared_parts(self) -> None:
        """/p/<名前>/design-system/… は共有の部品(/design-system/…)を返す。
        説明のページは ./design-system/ を相対で参照するので、プロジェクトのフォルダに置いても同じ部品を使える。"""
        m = SHARED_PARTS_RE.match(self.path)
        if m and pages.valid_project(m.group(1)):
            self.path = "/" + m.group(2)

    def do_GET(self) -> None:
        self._shared_parts()
        if not self._route_get(self.path.split("?", 1)[0]):
            super().do_GET()

    def do_HEAD(self) -> None:
        self._shared_parts()
        if not self._route_get(self.path.split("?", 1)[0]):
            super().do_HEAD()

    # ---------------------------------------------------------------- POST

    def do_PATCH(self) -> None:
        path = self.path.split("?", 1)[0]
        if self._is_ui_comments(path):
            self._proxy_ui_comments(path)
        else:
            self.send_error(405)

    def do_DELETE(self) -> None:
        self.do_PATCH()

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if self._is_ui_comments(path):
            self._proxy_ui_comments(path)
            return
        handlers = {"/submit": self._post_submit, "/api/archive": self._post_archive, "/api/chat": self._post_chat}
        handler = handlers.get(path)
        if handler is None:
            self.send_error(404)
            return
        try:
            handler(self._read_json_body())
        except (ValueError, TypeError, KeyError) as exc:  # 入力の問題。理由をブラウザ側に返す(ローカル専用)
            self.send_error(400, str(exc))
        except Exception as exc:
            self.log_error("%s %s: %s: %s", self.command, path, type(exc).__name__, exc)
            self.send_error(500, "internal error")

    def _post_submit(self, doc: dict) -> None:
        topic = state.sanitize_topic(doc.get("topic", ""))
        rnd = int(doc.get("round", 0))
        saved = {**doc, "received_at": time.strftime(state.TIME_FMT)}
        state.write_json_atomic(self.root / state.ANSWERS_DIR / f"{topic}-round-{rnd}.json", saved)
        self._send_json({"ok": True})

    def _post_archive(self, doc: dict) -> None:
        topic = doc.get("topic")
        archived = doc.get("archived")
        if not isinstance(topic, str) or not topic or state.sanitize_topic(topic) != topic:
            raise ValueError("invalid topic")
        if not isinstance(archived, bool):
            raise ValueError("archived must be a boolean")
        with _ARCHIVE_LOCK:
            current = state.set_archived(self.root, topic, archived)
        self._send_json({"ok": True, "archived": sorted(current)})

    def _post_chat(self, doc: dict) -> None:
        # 送り手はブラウザからは常に user。AI の返事は chat.py reply だけが書く
        msg = chat.append(self.root, doc["topic"], doc.get("q", ""), "user", doc.get("text", ""))
        self._send_json({"ok": True, "message": msg})

    def log_message(self, *args) -> None:
        pass  # アクセスログ不要(常駐でログ肥大させない)

    def log_error(self, fmt: str, *args) -> None:  # エラーだけは .server.log(stderr)に残す
        print(f"[{time.strftime(state.TIME_FMT)}] {self.address_string()} {fmt % args}", file=sys.stderr, flush=True)


def make_server(root: Path, port: int) -> ThreadingHTTPServer:
    """root を配信するサーバー。port=0 で空きポート(テスト用)。"""
    root.mkdir(parents=True, exist_ok=True)
    return ThreadingHTTPServer((BIND, port), functools.partial(Handler, root=root))


if __name__ == "__main__":
    make_server(ROOT, PORT).serve_forever()
