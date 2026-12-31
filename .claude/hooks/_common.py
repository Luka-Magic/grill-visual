#!/usr/bin/env python3
"""guard.py（PreToolUse）・post-guard.py（PostToolUse）・session-start.py が共有する判定。

ここには「役割の見分け」「守るパスの見分け」「承認済みテストケースの凍結/解除」
「Bash コマンドの構造解析」だけを置く。個々の禁止事項は guard.py 側にある。
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from pathlib import Path

# ---------------------------------------------------------------- パスの決めごと

# この仕組み自体。書き換えは保守モード（WORKFLOW_MAINTENANCE=1）でだけ許す
PROTECTED_RE = re.compile(
    r"(^|/)(\.claude/(settings[^/]*\.json$|hooks/|agents/|rules/|commands/)|githooks/)"
)
# 承認済みテストケース。解除の鍵は grill-visual の回答ファイル
FROZEN_RE = re.compile(r"(^|/)docs/test-cases/([^/]+)\.md$")

# git status を絞るための pathspec（post-guard.py が使う）
WATCHED_PATHSPECS = (
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".claude/hooks",
    ".claude/agents",
    ".claude/rules",
    ".claude/commands",
    "githooks",
    "docs/test-cases",
)

ANSWERS_SUBPATH = ".agent/diagrams/answers"
DIAGRAMS_SUBPATH = ".agent/diagrams"


def maintenance() -> bool:
    return bool(os.environ.get("WORKFLOW_MAINTENANCE"))


def is_protected(posix_path: str) -> bool:
    return bool(PROTECTED_RE.search(posix_path))


def frozen_stem(posix_path: str) -> str | None:
    m = FROZEN_RE.search(posix_path)
    return m.group(2) if m else None


def answers_dir() -> Path:
    return Path.home() / ANSWERS_SUBPATH


def diagrams_dir() -> Path:
    return Path.home() / DIAGRAMS_SUBPATH


def under(path: Path, root: Path) -> bool:
    """path が root そのものか、その下にあるか。"""
    try:
        path = Path(os.path.normpath(str(path)))
        root = Path(os.path.normpath(str(root)))
    except (OSError, ValueError):
        return False
    return path == root or root in path.parents


# ---------------------------------------------------------------- プロジェクトの設定

PROJECT_CONFIG = ".claude/project-init.json"


def project_config(top: Path) -> dict:
    """.claude/project-init.json を読む。無い・壊れているときは空の dict（既定値で動かす）。"""
    try:
        data = json.loads((top / PROJECT_CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def parallel_config(top: Path) -> dict:
    """project-init.json の parallel 節。無ければ空の dict。"""
    sec = project_config(top).get("parallel")
    return sec if isinstance(sec, dict) else {}


def test_commands(top: Path) -> str:
    """テストの実行方法（project-init.json の test_jobs）を人に読める 1 行にする。"""
    jobs = project_config(top).get("test_jobs")
    if isinstance(jobs, dict) and jobs:
        return " / ".join(str(v) for v in jobs.values())
    return "./scripts/test.sh"


# ---------------------------------------------------------------- git

def git_run(top: Path | str, *args: str, timeout: float = 5.0) -> tuple[int, str] | None:
    """(終了コード, 標準出力) を返す。git を起動すらできなければ None。

    「終了コード 1 で見つからなかった」と「git が壊れていて判定できない」を
    呼び出し側が区別できるように、素の結果をそのまま返す。
    """
    try:
        out = subprocess.run(
            ["git", "-C", str(top), *args], capture_output=True, text=True, timeout=timeout
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.returncode, out.stdout


def git(top: Path | str, *args: str, timeout: float = 5.0) -> str | None:
    """git の出力を返す。失敗・例外なら None（呼び出し側が意味を決める）。"""
    res = git_run(top, *args, timeout=timeout)
    if res is None or res[0] != 0:
        return None
    return res[1]


def toplevel(cwd: str) -> Path:
    out = git(cwd, "rev-parse", "--show-toplevel")
    if out and out.strip():
        return Path(out.strip())
    return Path(cwd)


def detect_role(top: Path) -> str:
    """PARALLEL_ROLE が最優先。無ければ「作業ツリー（.git がファイル）なら子」。"""
    forced = os.environ.get("PARALLEL_ROLE")
    if forced in ("child", "hub"):
        return forced
    try:
        return "child" if (top / ".git").is_file() else "hub"
    except OSError:
        return "child"   # 分からないときは厳しい側に倒す


def rel_to_top(top: Path, path: Path) -> str | None:
    try:
        real_top = Path(os.path.realpath(str(top)))
        real_path = Path(os.path.realpath(str(path)))
        return real_path.relative_to(real_top).as_posix()
    except (OSError, ValueError):
        return None


def is_tracked(top: Path, path: Path) -> bool | None:
    """True=追跡済み / False=未追跡 / None=判定できなかった（git が使えない等）。"""
    rel = rel_to_top(top, path)
    if rel is None:
        return False          # そもそもこのリポジトリの下に無い
    res = git_run(top, "ls-files", "--error-unmatch", "--", rel)
    if res is None:
        return None
    code = res[0]
    if code == 0:
        return True
    if code == 1:
        return False          # git がはっきり「無い」と言った
    return None               # 128 など。リポジトリが壊れている等


def current_branch(top: Path) -> str | None:
    out = git(top, "branch", "--show-current")
    return out.strip() if out and out.strip() else None


# ---------------------------------------------------------------- 凍結と解除

def last_commit_time(top: Path, rel: str) -> tuple[bool, int | None]:
    """(判定できたか, 最終コミット時刻) を返す。コミットがまだ無ければ (True, None)。"""
    res = git_run(top, "log", "-1", "--format=%ct", "--", rel)
    if res is None or res[0] != 0:
        return False, None
    out = res[1].strip()
    if not out:
        return True, None     # 追跡はされているがコミットはまだ（作成中）
    try:
        return True, int(out.splitlines()[0])
    except ValueError:
        return False, None


def newest_answer_time(stem: str) -> float | None:
    """~/.agent/diagrams/answers/tr-<stem>-round-*.json のうち一番新しいものの mtime。"""
    try:
        files = sorted(answers_dir().glob(f"tr-{stem}-round-*.json"))
    except OSError:
        return None
    times = []
    for f in files:
        try:
            times.append(f.stat().st_mtime)
        except OSError:
            continue
    return max(times) if times else None


def frozen_verdict(top: Path, path: Path, stem: str) -> tuple[bool, str]:
    """承認済みテストケースを書き換えてよいか。(通す?, 理由) を返す。

    判定に必要な情報が取れなかったときは通さない（fail-closed）。
    """
    tracked = is_tracked(top, path)
    if tracked is None:
        return False, (
            f"{path.name} が git 管理下かどうか確かめられなかったので止めた。"
            " リポジトリの状態を直してからやり直す。"
        )
    if not tracked:
        return True, "まだ git 管理下にない（作成中）"
    rel = rel_to_top(top, path) or path.name
    known, committed = last_commit_time(top, rel)
    if not known:
        return False, f"{rel} の最終コミット時刻を確かめられなかったので止めた。"
    if committed is None:
        return True, "コミットがまだ無い（作成中）"
    answered = newest_answer_time(stem)
    if answered is None:
        return False, (
            f"承認済みテストケース {rel} は固定。"
            f" 解除には test-review をやり直し、~/{ANSWERS_SUBPATH}/tr-{stem}-round-*.json"
            " に新しい回答（人の承認）が要る。今は 1 件も無い。"
        )
    if answered <= committed:
        return False, (
            f"承認済みテストケース {rel} は固定。"
            f" 一番新しい回答 tr-{stem}-round-*.json は前回のコミットより古いので、"
            " この変更はまだ承認されていない。実装を止め、test-review スキルで"
            " 変えたいケースだけ質問票にかけて再承認を取ってから書き換える。"
        )
    return True, "再承認あり（回答ファイルが最終コミットより新しい）"


# ---------------------------------------------------------------- Bash の構造解析

_STR_WRAPPERS = {"bash", "sh", "zsh", "dash", "ksh"}
_ARGV_WRAPPERS = {
    "sudo", "doas", "nohup", "time", "command", "builtin", "exec", "stdbuf",
    "nice", "ionice", "setsid", "timeout", "xargs", "script",
}
_VALUE_OPTS = {
    "-u", "--unset", "-I", "-n", "-P", "-d", "-a", "-E", "-L", "-s", "--replace",
    "--max-args", "--max-procs", "--delimiter", "--arg-file", "--eof",
    "-k", "--kill-after", "-o", "--output",
}
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z_0-9]*=")
_DURATION_RE = re.compile(r"^\d+(\.\d+)?[smhd]?$")
_SEPARATORS = ";|&\n(){}"


def _read_until(text: str, start: int, open_ch: str | None, close_ch: str) -> tuple[str, int]:
    depth = 1
    buf: list[str] = []
    i, n = start, len(text)
    sq = False
    while i < n:
        c = text[i]
        if sq:
            buf.append(c)
            if c == "'":
                sq = False
            i += 1
            continue
        if c == "'":
            sq = True
            buf.append(c)
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            buf.append(c)
            buf.append(text[i + 1])
            i += 2
            continue
        if open_ch and c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return "".join(buf), i + 1
        buf.append(c)
        i += 1
    return "".join(buf), n


def _strip_substitutions(text: str) -> tuple[str, list[str]]:
    """$(...) と `...` の中身を取り出し、本体からは取り除く。単一引用符の中では効かない。"""
    bodies: list[str] = []
    out: list[str] = []
    i, n = 0, len(text)
    sq = False
    while i < n:
        c = text[i]
        if sq:
            out.append(c)
            if c == "'":
                sq = False
            i += 1
            continue
        if c == "'":
            sq = True
            out.append(c)
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            out.append(c)
            out.append(text[i + 1])
            i += 2
            continue
        if c == "$" and i + 1 < n and text[i + 1] == "(":
            body, i = _read_until(text, i + 2, "(", ")")
            bodies.append(body)
            out.append(" ")
            continue
        if c == "`":
            body, i = _read_until(text, i + 1, None, "`")
            bodies.append(body)
            out.append(" ")
            continue
        out.append(c)
        i += 1
    return "".join(out), bodies


def split_segments(text: str) -> list[str]:
    """; && || | 改行 ( ) { } で「1 つのコマンド」に切り分ける（引用符の中は切らない）。"""
    segs: list[str] = []
    buf: list[str] = []
    i, n = 0, len(text)
    quote: str | None = None
    while i < n:
        c = text[i]
        if quote:
            buf.append(c)
            if c == "\\" and quote == '"' and i + 1 < n:
                buf.append(text[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in ("'", '"'):
            quote = c
            buf.append(c)
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            buf.append(c)
            buf.append(text[i + 1])
            i += 2
            continue
        if c in _SEPARATORS:
            segs.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(c)
        i += 1
    segs.append("".join(buf))
    return [s for s in (x.strip() for x in segs) if s]


def _safe_split(seg: str) -> list[str]:
    try:
        return shlex.split(seg, comments=False, posix=True)
    except ValueError:
        return seg.split()


def _drop_assignments(argv: list[str]) -> list[str]:
    i = 0
    while i < len(argv) and _ASSIGN_RE.match(argv[i]):
        i += 1
    return argv[i:]


def _skip_opts(args: list[str], value_opts: set[str] | None = None) -> list[str]:
    value_opts = value_opts or _VALUE_OPTS
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            return args[i + 1:]
        if not a.startswith("-") or a == "-":
            return args[i:]
        if a in value_opts:
            i += 2
        else:
            i += 1
    return []


def opt_value(args: list[str], names: tuple[str, ...]) -> str | None:
    for i, a in enumerate(args):
        if a in names and i + 1 < len(args):
            return args[i + 1]
        for name in names:
            if a.startswith(name + "="):
                return a[len(name) + 1:]
    return None


def opt_values(args: list[str], names: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    for i, a in enumerate(args):
        if a in names and i + 1 < len(args):
            found.append(args[i + 1])
            continue
        for name in names:
            if a.startswith(name + "="):
                found.append(a[len(name) + 1:])
    return found


def _expand(argv: list[str], depth: int):
    argv = _drop_assignments(argv)
    if not argv:
        return
    base = argv[0].rsplit("/", 1)[-1]
    if base in _STR_WRAPPERS:
        yield argv
        inner = opt_value(argv[1:], ("-c",))
        if inner:
            yield from iter_commands(inner, depth + 1)
        return
    if base == "eval":
        yield argv
        yield from iter_commands(" ".join(argv[1:]), depth + 1)
        return
    if base == "env":
        rest = _skip_opts(argv[1:], {"-u", "--unset", "-C", "--chdir", "-S"})
        if rest:
            yield from _expand(rest, depth)
        return
    if base in _ARGV_WRAPPERS:
        rest = _skip_opts(argv[1:])
        if base == "timeout" and rest and _DURATION_RE.match(rest[0]):
            rest = rest[1:]
        if rest:
            yield from _expand(rest, depth)
        return
    yield argv


def iter_commands(text: str, depth: int = 0):
    """シェルの 1 行から、実際に走る個々のコマンドを argv の並びとして取り出す。

    ; && || | 改行 で区切り、$( ) ` ` の中も見る。bash -c / eval / sudo / xargs
    などのラッパーは中身まで潜る。
    """
    if not text or depth > 6:
        return
    cleaned, bodies = _strip_substitutions(text)
    for seg in split_segments(cleaned):
        yield from _expand(_safe_split(seg), depth)
    for body in bodies:
        yield from iter_commands(body, depth + 1)


def git_args(argv: list[str]) -> list[str]:
    """git の全体オプション（-C path 等）を落として、サブコマンド以降を返す。"""
    value_opts = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix"}
    return _skip_opts(argv[1:], value_opts)


def tmux_args(argv: list[str]) -> list[str]:
    value_opts = {"-L", "-S", "-f", "-c", "-T"}
    return _skip_opts(argv[1:], value_opts)
