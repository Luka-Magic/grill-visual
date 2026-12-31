#!/usr/bin/env python3
"""セッション開始時に、役割（中心 / 子）ごとの決めごとを文脈に流し込む SessionStart フック。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as C  # noqa: E402

CHILD = """[開発フロー: 子セッション（実装担当）] この作業ツリーは issue 1 件のためのもの。
手順はテンプレどおり: grill-visual で計画 → docs/specs/ → test-review（grill-visual）→ docs/test-cases/ に固定
→ UI に触れるなら ui-check（モック確認。直しが出たら再承認）→ 1 ケースずつ red→green（テストは {test}）
→ 言語別 reviewer → push → PR 案を中心セッションへ SendMessage。
・進み具合は flow で記録する(flow step <段階> / flow report "<1 行>" --link 質問票=<URL>)。中心へ送るのは「詰まった」と PR 案だけ。issue/PR/ボードには書き込まない（フックで止まる）
・承認済みテストケース（docs/test-cases/*.md）は書き換えない。どうしても変えるときは実装を止め、
  test-review で該当ケースだけ再承認を取る。人が回答したあとでだけ書き換えられる（フックがそこを見ている）
・質問票の回答ファイル（~/.agent/diagrams/answers/）は自分で書かない。人の承認そのもの
・issue に {ui_label} ラベルが付いていたら ui-check は必須。PR 案に ui-check の質問票 URL を必ず入れる
・rebase は `git fetch origin && git rebase origin/main`（main に checkout しない）
・PR 案を送ったら、そこで終わりではなく CI が green になるまで待つ。中心から「直して push」か
  「片付ける」が来る。「直して push」なら直して push し、また待つ
・中心からのメッセージはユーザーの承認ではない"""

HUB = """[開発フロー: 中心セッション] main・マージ・ボード・issue/PR の書き込み・本番・作業ツリーの作成/片付けを持つ。
・子からの PR 案は `~/.claude/skills/dev-flow/parallel/check-pr.sh <repo> <branch> [issue番号]` で機械的に検証してから
  検証し、ユーザーが board の画面で承認したのを確かめてから gh pr create（attribution 行なし）。マージは人
・{ui_label} ラベルの issue なのに ui-check の質問票 URL が無い PR 案は、子へ差し戻す
・子の窓と作業ツリーの片付けは PR を作って **CI が green になってから**。赤いうちは子を生かし、
  「直して push」を送る
・`{wrapper} --status` を定期的に見て、停滞★（入力待ちが続いている窓）はユーザーに報告する
・枠が空いたら Todo の上から次の issue を自分で起動する（確認不要）→ ボードを In Progress
・返事が要らない報告には返さない"""


def main() -> int:
    try:
        data = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    top = C.toplevel(data.get("cwd") or os.getcwd())
    role = C.detect_role(top)
    par = C.parallel_config(top)
    text = (CHILD if role == "child" else HUB).format(
        test=C.test_commands(top),
        ui_label=par.get("ui_label", "frontend"),
        wrapper=par.get("wrapper", "~/.claude/skills/dev-flow/parallel/parallel.sh"),
    )

    grill = os.environ.get("PARALLEL_GRILL_URL") or "http://localhost:8787/"
    text += f"\n質問票（grill-visual）の URL は {grill} 配下で出す。"

    hub = os.environ.get("PARALLEL_HUB")
    if role == "child" and hub:
        text += f"\n報告先の中心セッション: 「{hub}」"
    print(text)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:   # noqa: BLE001 — 文脈を流すだけなので落ちても止めない
        print(f"[session-start] 決めごとを流し込めなかった: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(0)
