"""プロジェクトごとの説明ページの一覧(固定のページ /p/<プロジェクト>/ の中身)。読むだけ。

一覧に入るもの(新しい順):
  1. <配信ルート>/p/<プロジェクト>/*.html   … これから作る説明のページの置き場所
  2. <配信ルート>/pages.json の assign      … 置き場所を決める前に作ったページ(ファイル名 → プロジェクト)
  3. 質問票(grill-data/<topic>.json の project が同じもの)

プロジェクトの名前は、リポジトリ本体のフォルダ名(worktree の中でも本体の名前)。
"""
from __future__ import annotations

import html
import json
import re
import threading
from pathlib import Path

PAGES_DIR = "p"
ASSIGN_FILE = "pages.json"
DATA_DIR = "grill-data"
PROJECT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,160}\.html")
DATE_RE = re.compile(r"(?:^|-)(20\d{6})(?:-|\.html$)")
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
HEAD_BYTES = 64 * 1024
KINDS = (("grill-", "質問票"), ("plan-", "実装前の説明"), ("tour", "画面の案内"))

_TITLES: dict[tuple[str, int], str] = {}
_LOCK = threading.Lock()


def valid_project(name: object) -> bool:
    return isinstance(name, str) and bool(PROJECT_RE.fullmatch(name)) and name not in (".", "..")


def kind_of(name: str) -> str:
    stem = DATE_RE.sub("-", name).lstrip("-")
    return next((label for key, label in KINDS if stem.startswith(key) or (key == "tour" and key in stem)), "説明")


def title_of(path: Path) -> str:
    """ページの <title>。読めなければファイル名。変わっていないページは読み直さない。"""
    try:
        st = path.stat()
    except OSError:
        return path.stem
    key = (str(path), st.st_mtime_ns)
    with _LOCK:
        hit = _TITLES.get(key)
    if hit is not None:
        return hit
    try:
        with path.open("rb") as f:
            head = f.read(HEAD_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return path.stem
    m = TITLE_RE.search(head)
    title = " ".join(html.unescape(m.group(1)).split())[:200] if m else ""
    with _LOCK:
        if len(_TITLES) > 4096:
            _TITLES.clear()
        _TITLES[key] = title or path.stem
    return title or path.stem


def read_assign(root: Path) -> dict[str, str]:
    """pages.json の assign(ファイル名 → プロジェクト)。壊れていれば空。"""
    try:
        doc = json.loads((root / ASSIGN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    assign = doc.get("assign") if isinstance(doc, dict) else None
    if not isinstance(assign, dict):
        return {}
    return {f: p for f, p in assign.items() if isinstance(f, str) and FILE_RE.fullmatch(f) and valid_project(p)}


def _sheet_projects(root: Path) -> dict[str, str]:
    """質問票のファイル名 → プロジェクト(grill-data の project から)。"""
    out: dict[str, str] = {}
    for f in sorted((root / DATA_DIR).glob("*.json")):
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        project = doc.get("project") if isinstance(doc, dict) else None
        if valid_project(project):
            out[f"grill-{f.stem}.html"] = project
    return out


def _entry(path: Path, url: str) -> dict | None:
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    m = DATE_RE.search(path.name)
    date = f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:]}" if m else None
    return {"id": path.stem, "url": url, "title": title_of(path), "kind": kind_of(path.name), "date": date,
            "updated": mtime}


def _owned(root: Path) -> dict[str, list[tuple[Path, str]]]:
    """プロジェクト → (ファイル, URL) の一覧。"""
    out: dict[str, list[tuple[Path, str]]] = {}
    base = root / PAGES_DIR
    for folder in sorted(base.iterdir()) if base.is_dir() else []:
        if folder.is_dir() and valid_project(folder.name):
            for f in sorted(folder.glob("*.html")):
                out.setdefault(folder.name, []).append((f, f"/{PAGES_DIR}/{folder.name}/{f.name}"))
    for name, project in {**_sheet_projects(root), **read_assign(root)}.items():
        f = root / name
        if f.is_file():
            out.setdefault(project, []).append((f, f"/{name}"))
    return out


def project_pages(root: Path, project: str) -> list[dict]:
    """そのプロジェクトのページ。新しく更新された順。"""
    if not valid_project(project):
        raise ValueError("invalid project")
    found = [e for f, url in _owned(root).get(project, []) if (e := _entry(f, url))]
    return sorted(found, key=lambda e: -e["updated"])


def projects(root: Path) -> list[dict]:
    """ページのあるプロジェクトと、その数・いちばん新しい更新時刻。新しい順。"""
    out = []
    for name, files in _owned(root).items():
        times = [f.stat().st_mtime for f, _ in files if f.exists()]
        out.append({"name": name, "count": len(files), "updated": max(times, default=0.0)})
    return sorted(out, key=lambda p: -p["updated"])
