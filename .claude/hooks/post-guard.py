#!/usr/bin/env python3
"""ツール実行の「あと」に、守るべきファイルが変わっていたら戻す PostToolUse フック。

PreToolUse（guard.py）はコマンド文字列を読んで止めるが、シェルは何でもできるので
取りこぼしはある。ここは結果を見る側の担保:

  ・この仕組み自体（.claude/settings*.json・hooks・agents・rules・commands・githooks）
  ・承認済みテストケース（docs/test-cases/*.md）

が HEAD から変わっていたら `git checkout HEAD -- <file>` で戻し、exit 2 で Claude に伝える。
承認済みテストケースは、最新の回答ファイル（~/.agent/diagrams/answers/tr-<stem>-round-*.json）が
最終コミットより新しいときだけ、変更をそのまま通す（= 人が再承認した）。

追跡していない新しいファイルには触らない。変更が無ければ何も言わない。
確かめられなかったとき・戻せなかったときは黙って通さず、必ず exit 2 で報告する（fail-closed）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as C  # noqa: E402

TARGET_TOOLS = {"Bash", "Edit", "Write", "MultiEdit", "NotebookEdit"}


def changed_paths(top: Path) -> list[str] | None:
    """守る対象のパスに絞って、作業ツリー/索引の変更を集める。git が使えなければ None。"""
    res = C.git_run(top, "status", "--porcelain", "-z", "--", *C.WATCHED_PATHSPECS, timeout=10)
    if res is None or res[0] != 0:
        return None
    tokens = res[1].split("\0")
    paths: list[str] = []
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if code == "??":
            continue           # まだ git に入っていない新規は触らない
        if "R" in code or "C" in code:
            i += 1             # 名前替えは「移動元」が次のトークンに来る
        paths.append(path)
    return paths


def in_head(top: Path, rel: str) -> bool | None:
    """HEAD にそのファイルがあるか。True / False / None（確かめられなかった）。"""
    res = C.git_run(top, "ls-tree", "--name-only", "HEAD", "--", rel)
    if res is None or res[0] != 0:
        return None
    return bool(res[1].strip())


def restore(top: Path, rel: str) -> str | None:
    """戻した方法（"HEAD の内容" / "索引の内容"）を返す。戻せなければ None。"""
    if C.git(top, "checkout", "HEAD", "--", rel) is not None:
        return "HEAD の内容"
    if C.git(top, "checkout", "--", rel) is not None:
        return "索引の内容"
    return None


def git_operation_in_progress(top: Path) -> bool:
    """merge / rebase / cherry-pick / revert が進行中なら True。"""
    out = subprocess.run(
        ["git", "-C", str(top), "rev-parse", "--git-path", "MERGE_HEAD", "--git-path", "rebase-merge",
         "--git-path", "rebase-apply", "--git-path", "CHERRY_PICK_HEAD", "--git-path", "REVERT_HEAD"],
        capture_output=True, text=True, timeout=5,
    )
    if out.returncode != 0:
        return False  # git が読めないときは changed_paths 側で止める（fail-closed）
    paths = [Path(line.strip()) for line in out.stdout.splitlines() if line.strip()]
    return any((p if p.is_absolute() else top / p).exists() for p in paths)


def main() -> int:
    raw = sys.stdin.read()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("入力 JSON がオブジェクトではない")
    if data.get("tool_name", "") not in TARGET_TOOLS:
        return 0

    top = C.toplevel(data.get("cwd") or os.getcwd())
    if git_operation_in_progress(top):
        # merge / rebase / cherry-pick の途中は、main から入ってくる正当な変更と
        # 子の書き換えを区別できないので手を出さない（終わった直後の実行で改めて見る）
        return 0
    paths = changed_paths(top)
    if paths is None:
        print(
            f"[post-guard] git status が読めず、守るべきファイルが変わっていないか確かめられなかった（{top}）。"
            " リポジトリの状態を直してからやり直す。",
            file=sys.stderr,
        )
        return 2

    reverted_infra: list[str] = []
    reverted_frozen: list[tuple[str, str]] = []
    problems: list[str] = []

    for rel in paths:
        head = in_head(top, rel)
        if head is None:
            problems.append(f"{rel}: HEAD にあるか確かめられなかった")
            continue
        if not head:
            continue           # このリポジトリで追跡されていない新規ファイル
        if C.is_protected(rel) and not C.maintenance():
            how = restore(top, rel)
            if how:
                reverted_infra.append(f"{rel}（{how}に戻した）")
            else:
                problems.append(f"{rel}: 戻せなかった。手で `git checkout HEAD -- {rel}` する")
            continue
        stem = C.frozen_stem(rel)
        if stem:
            allowed, why = C.frozen_verdict(top, top / rel, stem)
            if allowed:
                continue
            how = restore(top, rel)
            if how:
                reverted_frozen.append((f"{rel}（{how}に戻した）", why))
            else:
                problems.append(f"{rel}: {why} 戻せなかったので手で `git checkout HEAD -- {rel}` する")

    if not reverted_infra and not reverted_frozen and not problems:
        return 0

    lines = []
    if reverted_infra or reverted_frozen:
        lines.append("[post-guard] 変更を戻した。")
    else:
        lines.append("[post-guard] 守るべきファイルの確認に失敗した。")
    if reverted_infra:
        lines.append(
            "・開発フローの仕組みは書き換えない: " + " / ".join(reverted_infra) +
            "（直すなら WORKFLOW_MAINTENANCE=1 の保守セッションで）"
        )
    for rel, why in reverted_frozen:
        lines.append(f"・{rel}: {why}")
    for pr in problems:
        lines.append(f"・要対応 {pr}")
    if reverted_frozen:
        lines.append(
            "再承認の取り方: 実装を止め、test-review スキルで変えたいケースだけ質問票にかける →"
            " 人が送信して ~/.agent/diagrams/answers/tr-<stem>-round-N.json が出る →"
            " そのあとで docs/test-cases/ を書き換える。"
        )
    print("\n".join(lines), file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:   # noqa: BLE001
        print(f"[post-guard] 確認できなかった（{type(exc).__name__}: {exc}）。", file=sys.stderr)
        sys.exit(2)
