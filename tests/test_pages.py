"""プロジェクトごとの説明ページの一覧(pages.py)と、固定のページ /p/<名前>/ の配信。"""
from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import pages
import server
from conftest import write_topic


def page(path: Path, title: str, mtime: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"<html><head><title>{title}</title></head><body></body></html>", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


@pytest.fixture
def filled(root: Path) -> Path:
    page(root / "p" / "birdlog" / "20261219-plan-12-trip.html", "旅の画面の説明", 300)
    page(root / "p" / "birdlog" / "map-tour.html", "地図の案内 &amp; 使い方", 200)
    page(root / "20261120-old-explain.html", "前の説明", 100)
    page(root / "grill-birdlog-5-empty.html", "質問票", 50)
    write_topic(root, "birdlog-5-empty", [], project="birdlog")
    page(root / "20261121-other.html", "ほかの説明", 400)
    (root / "pages.json").write_text(json.dumps({"assign": {"20261120-old-explain.html": "birdlog",
                                                            "20261121-other.html": "ueki_ai",
                                                            "../etc.html": "birdlog",
                                                            "missing.html": "birdlog"}}), encoding="utf-8")
    return root


def test_a_project_lists_its_folder_its_assigned_pages_and_its_sheets_newest_first(filled: Path):
    got = pages.project_pages(filled, "birdlog")

    assert [(e["title"], e["url"], e["kind"]) for e in got] == [
        ("旅の画面の説明", "/p/birdlog/20261219-plan-12-trip.html", "実装前の説明"),
        ("地図の案内 & 使い方", "/p/birdlog/map-tour.html", "画面の案内"),
        ("前の説明", "/20261120-old-explain.html", "説明"),
        ("質問票", "/grill-birdlog-5-empty.html", "質問票"),
    ]
    assert got[0]["date"] == "2026-12-19" and got[1]["date"] is None


def test_projects_are_listed_with_counts_newest_first(filled: Path):
    assert [(p["name"], p["count"]) for p in pages.projects(filled)] == [("ueki_ai", 1), ("birdlog", 4)]


def test_bad_names_are_refused(filled: Path):
    with pytest.raises(ValueError):
        pages.project_pages(filled, "../x")
    assert pages.project_pages(filled, "nothing") == []


def test_a_broken_assign_file_is_ignored(root: Path):
    (root / "pages.json").write_text("{", encoding="utf-8")

    assert pages.read_assign(root) == {}


@pytest.fixture
def base(filled: Path):
    httpd = server.make_server(filled, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url: str):
    try:
        with urllib.request.build_opener(NoRedirect).open(url, timeout=5) as res:
            return res.status, dict(res.headers), res.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read()


def test_the_fixed_page_and_the_api_are_served(base: str):
    status, headers, body = fetch(base + "/p/birdlog/")
    assert status == 200 and headers["Content-Type"].startswith("text/html") and b'id="list"' in body

    status, _, body = fetch(base + "/api/pages?project=birdlog")
    assert status == 200 and len(json.loads(body)["pages"]) == 4

    status, _, body = fetch(base + "/api/pages")
    assert [p["name"] for p in json.loads(body)["projects"]] == ["ueki_ai", "birdlog"]


def test_the_page_without_a_slash_moves_and_files_in_the_folder_are_served(base: str):
    status, headers, _ = fetch(base + "/p/birdlog")
    assert status == 301 and headers["Location"] == "birdlog/"

    status, _, body = fetch(base + "/p/birdlog/map-tour.html")
    assert status == 200 and "地図の案内".encode() in body


def test_pages_in_a_project_folder_reach_the_shared_design_system(base: str, filled: Path):
    (filled / "design-system").mkdir()
    (filled / "design-system" / "document.css").write_text("body{}", encoding="utf-8")

    status, _, body = fetch(base + "/p/birdlog/design-system/document.css")

    assert status == 200 and body == b"body{}"


def test_bad_names_get_errors(base: str):
    assert fetch(base + "/api/pages?project=..")[0] == 400
    assert fetch(base + "/p/bad%20name/")[0] == 404
