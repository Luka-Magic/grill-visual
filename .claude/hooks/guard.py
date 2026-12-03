#!/usr/bin/env python3
"""このリポジトリの開発の決めごとを、ツール実行の手前で機械的に止める PreToolUse フック。

役割の見分け方（環境変数 PARALLEL_ROLE が最優先。無ければ作業ツリーかどうかで決める）:
  child … issue ごとの git worktree（.git がファイル）で動く実装担当
  hub   … リポジトリ本体で動く中心セッション

止めるもの:
  全員  main への直接 push・force push / ホストでのテスト実行 / attribution 行 /
        承認済みテストケース（docs/test-cases、git 管理下）の書き換え /
        この仕組み自体（.claude/settings*.json・hooks・agents・rules・commands・githooks）の書き換え
  child 上に加えて issue・PR・ボードへの書き込み（gh・curl 経由も）/ 自分の作業ツリーの外の編集 /
        worktree・tmux の操作 / main への切り替え / 質問票の回答ファイルの捏造

Bash は正規表現の単語一致ではなく、コマンドの構造（区切り・引用符・置換・ラッパー）を
解析してから先頭コマンド語で判定する（_common.iter_commands）。

保守で仕組みを直すときは WORKFLOW_MAINTENANCE=1 を付けて claude を起動する。
入力は stdin の JSON、止めるときは exit 2 + stderr（Claude に理由が伝わる）。
判定の途中で何かが壊れたときは通さない（fail-closed）。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as C  # noqa: E402

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}

# --- ホストで直接動かしてはいけないテスト・lint ランナー
HOST_TEST_HEADS = {"pytest", "vitest", "ruff", "oxlint", "tsc"}
NPM_LIKE = {"npm", "pnpm", "yarn"}
NPM_SCRIPTS = {"test", "lint", "typecheck"}

# --- GitHub への書き込み
GH_WRITE_VERBS = {
    "create", "edit", "close", "merge", "reopen", "delete", "comment", "review",
    "ready", "lock", "unlock", "pin", "unpin", "transfer", "develop",
}
GH_API_DATA_FLAGS = {"-f", "-F", "--field", "--raw-field", "--input"}
NET_HEADS = {"curl", "wget", "http", "https", "xh"}
GH_HOSTS = ("api.github.com", "github.com")   # 比較は小文字にそろえてから
CURL_DATA_FLAGS = {
    "-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--json",
    "-F", "--form", "--form-string", "-T", "--upload-file",
    "--post-data", "--post-file", "--body",
}
HTTP_VERBS = {"POST", "PUT", "PATCH", "DELETE"}

# --- 回答ファイル（人の承認そのもの）を子が書くのを止める
# コマンドの先頭語を問わず、文字列のどこかに回答ディレクトリが出てきたら疑う。
# 読むだけだとはっきり分かるコマンドだけ通す（迷ったら止める）。
ANSWERS_MARK = ".agent/diagrams/answers"
READ_ONLY_CMDS = {
    "cat", "bat", "less", "more", "head", "tail", "ls", "ll", "stat", "file", "wc",
    "grep", "egrep", "fgrep", "rg", "ug", "ugrep", "jq", "yq", "find", "fd", "du",
    "realpath", "readlink", "basename", "dirname", "cmp", "diff", "md5sum",
    "sha1sum", "sha256sum", "test", "[", "echo", "printf", "tree",
}
REDIR_ANSWERS = re.compile(r">{1,2}\s*[\"']?[^\s\"';|&]*\.agent/diagrams/answers")

ATTRIBUTION_LINE = re.compile(r"(?m)^[ \t>]*(Co-Authored-By:|Claude-Session:)")
ATTRIBUTION_TEXT = re.compile(r"Generated with \[Claude Code\]")

REF_MAIN = re.compile(r"^(refs/heads/)?(main|master)$")
CHECKOUT_MAIN = re.compile(r"^(origin/)?(main|master)$")

def msg_host_test(top: Path) -> str:
    return (
        f"テストや lint はホストで直接動かさない。{C.test_commands(top)}"
        "（compose のコンテナ内）を使う。"
    )
MSG_PUSH_MAIN = "main への直接 push と force push は禁止。作業ブランチを push して PR にする（rebase 後の自分のブランチは --force-with-lease）。"
MSG_GH_WRITE = (
    "issue・PR・ボードへの書き込みは中心セッションが行う。"
    "PR を出したいときは push して、タイトル・本文・変更ファイル・テスト結果を中心へ SendMessage する。"
)
MSG_CHILD_FORBIDDEN = "作業ツリー・tmux・main の操作は中心セッションの持ち物。自分のブランチだけで作業する。"
MSG_ATTRIBUTION = (
    "コミットや PR に Co-Authored-By / Claude-Session / Generated with [Claude Code] は付けない"
    "（.claude/rules/git-workflow.md）。"
)
MSG_INFRA = (
    "開発フローの仕組み（.claude/settings*.json・hooks・agents・rules・commands・githooks）は"
    "このセッションでは書き換えない。直すなら WORKFLOW_MAINTENANCE=1 の保守セッションで。"
)
MSG_ANSWERS = (
    "質問票の回答（~/.agent/diagrams/answers/）は人の承認そのもの。子は書けない。"
    "質問票を出して URL を中心へ送り、人の回答を待つ。"
)


# ---------------------------------------------------------------- 小道具

def _read_text(path_str: str, top: Path) -> str:
    try:
        p = Path(path_str).expanduser()
        if not p.is_absolute():
            p = top / p
        if p.is_file() and p.stat().st_size < 1_000_000:
            return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return ""


def has_attribution(text: str) -> bool:
    return bool(text) and bool(ATTRIBUTION_LINE.search(text) or ATTRIBUTION_TEXT.search(text))


def _positional(args: list[str]) -> list[str]:
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            out.extend(args[i + 1:])
            break
        if a.startswith("-") and a != "-":
            i += 1
            continue
        out.append(a)
        i += 1
    return out


# ---------------------------------------------------------------- 個別の判定

def _host_test(base: str, args: list[str]) -> bool:
    if base in HOST_TEST_HEADS:
        return True
    if base in NPM_LIKE:
        pos = _positional(args)
        if pos and pos[0] in NPM_SCRIPTS:
            return True
        if pos and pos[0] == "run" and len(pos) > 1 and pos[1] in NPM_SCRIPTS:
            return True
        return False
    if base in ("npx", "pnpx", "bunx"):
        pos = _positional(args)
        return bool(pos) and pos[0].rsplit("/", 1)[-1] in HOST_TEST_HEADS
    if base == "uv":
        pos = _positional(args)
        if pos and pos[0] == "run" and len(pos) > 1:
            rest = pos[1:]
            if rest[0] in HOST_TEST_HEADS:
                return True
            if rest[0].startswith("python") and "-m" in rest:
                return C.opt_value(rest, ("-m",)) in HOST_TEST_HEADS
        return False
    if base.startswith("python"):
        return C.opt_value(args, ("-m",)) in HOST_TEST_HEADS
    return False


def _push_reason(args: list[str]) -> str | None:
    """git push の引数を読んで、止めるべきなら理由を返す。"""
    refs: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            continue
        if a.startswith("-") and a != "-":
            if a in ("-f", "--force"):
                return MSG_PUSH_MAIN
            # --force-with-lease / --force-if-includes は、行き先が main でなければ通す
            # （自分のブランチを rebase したあとの push に必要）
            if a in ("--repo", "-o", "--push-option", "--receive-pack", "--exec"):
                i += 2
                continue
            i += 1
            continue
        refs.append(a)
        i += 1
    for spec in refs[1:]:
        dst = spec.split(":")[-1].lstrip("+")
        if REF_MAIN.match(dst):
            return MSG_PUSH_MAIN
    return None


def _gh_reason(args: list[str]) -> str | None:
    sub = _positional(args)
    if not sub:
        return None
    head = sub[0]
    if head in ("pr", "issue"):
        if len(sub) > 1 and sub[1] in GH_WRITE_VERBS:
            return MSG_GH_WRITE
        return None
    if head in ("project", "repo", "release", "label", "workflow", "secret", "variable"):
        return MSG_GH_WRITE
    if head == "api":
        method = C.opt_value(args, ("-X", "--method"))
        if method and method.upper() != "GET":
            return MSG_GH_WRITE
        for a in args:
            if a in GH_API_DATA_FLAGS or any(a.startswith(f + "=") for f in GH_API_DATA_FLAGS):
                return MSG_GH_WRITE
        return None
    return None


def _net_reason(base: str, args: list[str]) -> str | None:
    lowered = [a.lower() for a in args]
    if not any(host in a for a in lowered for host in GH_HOSTS):
        return None
    method = C.opt_value(args, ("-X", "--request", "--method"))
    if method and method.upper() != "GET":
        return MSG_GH_WRITE
    if base.lower() in ("http", "https", "xh"):
        if any(p.upper() in HTTP_VERBS for p in _positional(args)):
            return MSG_GH_WRITE
    for a in args:
        flag = a.split("=", 1)[0]
        if a in CURL_DATA_FLAGS or flag in CURL_DATA_FLAGS:
            return MSG_GH_WRITE
    return None


def _checkout_main(sub: list[str]) -> bool:
    args = sub[1:]
    if "--" in args:
        return False   # git checkout main -- path は復元なので通す
    if any(a in ("-b", "-B", "-c", "-C", "--orphan", "--detach") for a in args):
        return False
    pos = _positional(args)
    return len(pos) == 1 and bool(CHECKOUT_MAIN.match(pos[0]))


def _attribution_reason(base: str, argv: list[str], top: Path) -> str | None:
    args = argv[1:]
    texts: list[str] = []
    if base == "git":
        sub = C.git_args(argv)
        if sub and sub[0] == "commit":
            rest = sub[1:]
            texts += C.opt_values(rest, ("-m", "--message"))
            for f in C.opt_values(rest, ("-F", "--file")):
                texts.append(_read_text(f, top))
    elif base == "gh":
        pos = _positional(args)
        if len(pos) >= 2 and pos[0] in ("pr", "issue") and pos[1] in ("create", "edit", "comment"):
            texts += C.opt_values(args, ("--body", "-b"))
            for f in C.opt_values(args, ("--body-file", "-F")):
                texts.append(_read_text(f, top))
    for t in texts:
        if has_attribution(t):
            return MSG_ATTRIBUTION
    return None


def _check_one(argv: list[str], role: str, top: Path) -> str | None:
    base = argv[0].rsplit("/", 1)[-1]
    args = argv[1:]
    low = base.lower()

    if _host_test(base, args):
        return msg_host_test(top)

    if base == "git":
        sub = C.git_args(argv)
        if sub:
            if sub[0] == "push":
                r = _push_reason(sub[1:])
                if r:
                    return r
            if role == "child":
                if sub[0] == "worktree":
                    return MSG_CHILD_FORBIDDEN
                if sub[0] in ("checkout", "switch") and _checkout_main(sub):
                    return MSG_CHILD_FORBIDDEN

    if base == "tmux" and role == "child":
        sub = C.tmux_args(argv)
        if sub and (sub[0].startswith("kill") or sub[0] == "send-keys"):
            return MSG_CHILD_FORBIDDEN

    r = _attribution_reason(base, argv, top)
    if r:
        return r

    if role == "child":
        if base == "gh":
            r = _gh_reason(args)
            if r:
                return r
        if low in NET_HEADS:
            r = _net_reason(base, args)
            if r:
                return r
    return None


def _answers_regex() -> "re.Pattern[str]":
    """回答ディレクトリを指す書き方（~ / $HOME / 絶対パス / 実体パス）をまとめて拾う。"""
    pats = [re.escape(ANSWERS_MARK)]
    try:
        real = os.path.realpath(str(C.answers_dir()))
        if real:
            pats.append(re.escape(real))
    except OSError:
        pass
    return re.compile("|".join(pats))


def _answers_reason(cmd: str, commands: list) -> str | None:
    """子が回答ファイルに手を出していないか。先頭語ではなく「出てきたかどうか」で見る。"""
    rx = _answers_regex()
    if not rx.search(cmd):
        return None
    if REDIR_ANSWERS.search(cmd):
        return MSG_ANSWERS
    mentioned = False
    for argv in commands:
        if not argv or not any(rx.search(a) for a in argv):
            continue
        mentioned = True
        if argv[0].rsplit("/", 1)[-1].lower() not in READ_ONLY_CMDS:
            return MSG_ANSWERS          # 書ける可能性があるなら止める
    if not mentioned:
        return MSG_ANSWERS              # ヒアドキュメント等、どのコマンドにも紐づかない
    return None


def check_bash(cmd: str, role: str, top: Path) -> str | None:
    commands = list(C.iter_commands(cmd))
    for argv in commands:
        if not argv:
            continue
        reason = _check_one(argv, role, top)
        if reason:
            return reason

    # ヒアドキュメントの本文は argv に載らないので、そのときだけ生の文を見る
    if "<<" in cmd and has_attribution(cmd):
        for argv in commands:
            base = argv[0].rsplit("/", 1)[-1] if argv else ""
            if base == "git" and C.git_args(argv)[:1] == ["commit"]:
                return MSG_ATTRIBUTION
            if base == "gh" and _positional(argv[1:])[:1] in (["pr"], ["issue"]):
                return MSG_ATTRIBUTION

    if role == "child":
        answers = _answers_reason(cmd, commands)
        if answers:
            return answers

    # 未実行の git push（refspec 無し）で今いるブランチが main のとき
    for argv in commands:
        if argv and argv[0].rsplit("/", 1)[-1] == "git":
            sub = C.git_args(argv)
            if sub[:1] == ["push"] and len(_positional(sub[1:])) <= 1:
                branch = C.current_branch(top)
                if branch is None:
                    return (
                        "今いるブランチが分からないので、行き先の書いていない git push は止めた。"
                        "`git push origin <ブランチ名>` のように行き先を書く。"
                    )
                if REF_MAIN.match(branch):
                    return MSG_PUSH_MAIN
    return None


def check_edit(path_str: str, role: str, top: Path) -> str | None:
    path = Path(path_str).expanduser()
    if not path.is_absolute():
        path = top / path
    try:
        path = Path(os.path.realpath(str(path)))   # シンボリックリンク越しの迂回を潰す
    except OSError:
        return "編集先のパスを解決できなかったので止めた。"
    text = path.as_posix()

    if C.is_protected(text) and not C.maintenance():
        return MSG_INFRA

    stem = C.frozen_stem(text)
    if stem:
        ok, why = C.frozen_verdict(top, path, stem)
        if not ok:
            return why

    if role == "child":
        answers = Path(os.path.realpath(str(C.answers_dir())))
        if C.under(path, answers):
            return MSG_ANSWERS
        roots = [Path(os.path.realpath(str(top))), Path(os.path.realpath(str(C.diagrams_dir())))]
        for tmp in ("/tmp", os.environ.get("TMPDIR") or ""):
            if tmp:
                try:
                    roots.append(Path(os.path.realpath(tmp)))
                except OSError:
                    pass
        if not any(C.under(path, r) for r in roots):
            return (
                f"自分の作業ツリー（{top}）の外は編集しない。"
                "ほかの作業ツリーや本体は中心セッションの持ち物。"
            )
    return None


def main() -> int:
    raw = sys.stdin.read()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("入力 JSON がオブジェクトではない")
    tool = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    top = C.toplevel(data.get("cwd") or os.getcwd())
    role = C.detect_role(top)

    reason = None
    if tool == "Bash":
        reason = check_bash(str(tool_input.get("command", "")), role, top)
    elif tool in EDIT_TOOLS:
        target = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        if target:
            reason = check_edit(str(target), role, top)

    if reason:
        print(f"[guard:{role}] {reason}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:   # noqa: BLE001 — 判定できないものは通さない
        print(
            f"[guard] 判定できなかったので止めた（{type(exc).__name__}: {exc}）。"
            "コマンドを短く分けて出し直すか、仕組みの不具合なら保守セッションで直す。",
            file=sys.stderr,
        )
        sys.exit(2)
