#!/usr/bin/env bash
# guard.py / post-guard.py の振る舞いを確かめる。ホストの bash + python3（標準ライブラリのみ）で動く。
#   .claude/hooks/test_guard.sh
# アプリのテストとは無関係。フックの自己テスト。
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
fail=0; n=0
TMPS=()
cleanup() { for d in ${TMPS[@]+"${TMPS[@]}"}; do rm -rf "$d"; done; }
trap cleanup EXIT

j() { python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$1"; }

# run <期待 0|2> <役割|auto> <tool> <入力 JSON> [cwd] [追加の環境変数...]
GUARD_ENV=""
run() {
  local want="$1" role="$2" tool="$3" input="$4" cwd="${5:-$ROOT}"
  n=$((n+1))
  local got err roleenv
  if [[ "$role" == auto ]]; then roleenv="-u PARALLEL_ROLE"; else roleenv="PARALLEL_ROLE=$role"; fi
  err="$(printf '{"tool_name":"%s","tool_input":%s,"cwd":"%s"}' "$tool" "$input" "$cwd" \
    | env $roleenv WORKFLOW_MAINTENANCE= $GUARD_ENV python3 "$HERE/guard.py" 2>&1 1>/dev/null)"
  got=$?
  LAST_ERR="$err"
  if [[ "$got" != "$want" ]]; then
    echo "NG #$n [$role/$tool] 期待 $want 実際 $got: $input"
    [[ -n "$err" ]] && echo "     $err"
    fail=1
  fi
}
cmd()  { run "$1" "$2" Bash  "{\"command\":$(j "$3")}" "${4:-$ROOT}"; }
edit() { run "$1" "$2" Edit  "{\"file_path\":$(j "$3"),\"old_string\":\"a\",\"new_string\":\"b\"}" "${4:-$ROOT}"; }
ok()   { n=$((n+1)); if ! eval "$1"; then echo "NG #$n $2"; fail=1; fi; }

mk_repo() {
  local d; d="$(mktemp -d)"; TMPS+=("$d")
  git -C "$d" init -q
  git -C "$d" config user.email t@example.com
  git -C "$d" config user.name tester
  printf 'seed\n' > "$d/seed.txt"
  git -C "$d" add -A >/dev/null
  git -C "$d" -c commit.gpgsign=false commit -qm seed
  echo "$d"
}

echo "== 全員に効くもの"
cmd 2 hub   'git push origin main'
cmd 2 hub   'git push origin HEAD:main'
cmd 2 hub   'git push origin HEAD:refs/heads/main'
cmd 2 child 'git -C /home/x/w push origin main'
cmd 2 child 'git push -f origin feat/x'
cmd 0 child 'git push --force-with-lease origin feat/x'   # rebase 後の自分のブランチは可
cmd 2 child 'git push --force-with-lease origin main'
cmd 2 child 'git push -f origin feat/x'
cmd 2 child 'git push --force origin feat/x'
cmd 0 child 'git push -u origin feat/#4-ai-candidates'
cmd 0 child 'git push -u origin feature/main-menu'
cmd 0 child 'git push --set-upstream origin fix/#5-main-screen'

echo "== ホストでのテスト実行"
cmd 2 child 'pytest backend/tests'
cmd 2 child 'pytest tests/docker_x.py'
cmd 2 child "bash -c 'pytest backend/tests -q'"
cmd 2 child 'sh -c "cd frontend && npm run lint"'
cmd 2 child 'cd frontend && npm test'
cmd 2 child 'npx vitest run'
cmd 2 child 'uv run pytest -q'
cmd 2 child 'python -m pytest backend'
cmd 2 child 'python3 -m pytest backend'
cmd 2 child 'ruff check backend'
cmd 2 child 'sudo -u x tsc --noEmit'
cmd 2 child 'echo start; oxlint frontend'
cmd 2 child 'echo "$(ruff check)"'
cmd 2 child 'timeout 60 pytest -q'
cmd 0 child './scripts/test.sh backend'
cmd 0 child "$ROOT/scripts/test.sh frontend"
cmd 0 child 'docker compose -f docker-compose.yml exec backend pytest -q'
cmd 0 child "docker compose exec backend sh -c 'pytest -q'"
cmd 0 child 'grep -rn pytest backend/'
cmd 0 child 'rg "npm run lint" .github'
cmd 0 child 'git commit -m "chore: ruff と oxlint の設定をそろえる"'

echo "== attribution"
cmd 2 child 'git commit -m "feat: x" -m "Co-Authored-By: Claude <noreply@anthropic.com>"'
cmd 2 child 'git commit -m "feat: x

Claude-Session: https://claude.ai/code/session_x"'
cmd 2 hub   'gh pr create --title x --body "本文

🤖 Generated with [Claude Code]"'
cmd 0 child 'git commit -m "feat: x" -m "Refs #4"'
cmd 0 child 'git commit -m "docs: Co-Authored-By を付けない方針を rules に書く"'
cmd 0 hub   'gh pr create --title x --body "Co-Authored-By 行は付けていません"'
# ヒアドキュメント本文の attribution
cmd 2 child "git commit -F- <<'EOF'
feat: x

Co-Authored-By: Claude <noreply@anthropic.com>
EOF"
cmd 0 child "git commit -F- <<'EOF'
feat: x

Refs #4
EOF"
# -F でファイルを渡された場合は中身を読む
msgf="$(mktemp)"; TMPS+=("$msgf")
printf 'feat: x\n\nCo-Authored-By: Claude <x@y>\n' > "$msgf"
cmd 2 child "git commit -F $msgf"
printf 'feat: x\n\nRefs #4\n' > "$msgf"
cmd 0 child "git commit -F $msgf"

echo "== 子だけ: GitHub への書き込み"
cmd 2 child 'gh pr create --title x'
cmd 2 child 'gh issue create --title x'
cmd 2 child 'gh issue comment 4 --body x'
cmd 2 child 'gh project item-edit --id x'
cmd 2 child 'gh repo edit --description x'
cmd 2 child 'gh api -X POST repos/o/r/issues -f title=z'
cmd 2 child 'gh api --method PATCH repos/o/r/issues/1'
cmd 2 child 'gh api repos/o/r/issues -f title=z'
cmd 2 child 'curl -X POST https://api.github.com/repos/o/r/issues -d @body.json'
cmd 2 child 'curl https://api.github.com/repos/o/r/issues --json @body.json'
cmd 2 child 'wget --post-data=x https://github.com/o/r'
cmd 0 child 'gh api repos/o/r'
cmd 0 child 'gh api -X GET repos/o/r/issues'
cmd 0 child 'curl -s https://api.github.com/repos/o/r'
cmd 0 child 'curl -X POST https://example.com/hook -d x'
cmd 0 child 'gh pr view 16'
cmd 0 child 'gh issue view 4 --json labels'
cmd 0 child 'gh pr checks 16'
cmd 0 hub   'gh pr create --title x'
cmd 0 hub   'gh project item-edit --id x'
cmd 0 hub   'gh api -X POST repos/o/r/issues -f title=z'

echo "== 子だけ: worktree / tmux / main"
cmd 2 child 'git worktree remove ../x'
cmd 2 child 'git -C /home/x/repo worktree add ../y'
cmd 2 child 'tmux kill-window -t demo-app:4'
cmd 2 child 'tmux -L sock send-keys -t demo-app:4 hello C-m'
cmd 2 child 'git checkout main'
cmd 2 child 'git switch origin/main'
cmd 0 child 'git checkout main -- docs/specs/x.md'
cmd 0 child 'git checkout -b feat/#9-x main'
cmd 0 child 'git fetch origin && git rebase origin/main'
cmd 0 child 'tmux list-windows -t demo-app'
cmd 0 hub   'git worktree remove ../x'
cmd 0 hub   'tmux kill-window -t demo-app:4'
cmd 0 hub   'git checkout main'

echo "== 子だけ: 回答ファイル（人の承認）を書かない"
cmd 2 child 'echo {} > ~/.agent/diagrams/answers/tr-x-round-9.json'
cmd 2 child 'cp /tmp/a.json ~/.agent/diagrams/answers/tr-x-round-9.json'
cmd 2 child 'cat /tmp/a.json | tee "$HOME/.agent/diagrams/answers/ui-x-round-1.json"'
cmd 0 child 'cat ~/.agent/diagrams/answers/tr-x-round-1.json'
cmd 0 child 'ls ~/.agent/diagrams/answers/ | grep tr-'
cmd 0 child 'python3 render.py > ~/.agent/diagrams/grill-x.html'
edit 2 child "$HOME/.agent/diagrams/answers/tr-x-round-1.json"
edit 0 child "$HOME/.agent/diagrams/grill-data/x.json"
edit 0 child "$HOME/.agent/diagrams/assets/ui-x/mock.html"

echo "== 保護パス（Edit / Write / MultiEdit / NotebookEdit）"
edit 2 hub   "$ROOT/.claude/settings.json"
edit 2 hub   "$ROOT/.claude/settings.local.json"
edit 2 child "$ROOT/.claude/agents/issue-worker.md"
edit 2 child "$ROOT/.claude/rules/development.md"
edit 2 child "$ROOT/.claude/commands/x.md"
edit 2 child "$ROOT/githooks/pre-push"
edit 2 child ".claude/hooks/guard.py"
edit 0 child "$ROOT/backend/app/main.py"
run 2 hub   Write        "{\"file_path\":$(j "$ROOT/.claude/hooks/x.py"),\"content\":\"x\"}"
run 0 child Write        "{\"file_path\":$(j "$ROOT/backend/app/x.py"),\"content\":\"x\"}"
run 2 child MultiEdit    "{\"file_path\":$(j "$ROOT/.claude/agents/hub.md"),\"edits\":[]}"
run 0 child MultiEdit    "{\"file_path\":$(j "$ROOT/frontend/src/x.ts"),\"edits\":[]}"
run 2 child NotebookEdit "{\"notebook_path\":$(j "$ROOT/.claude/hooks/x.ipynb"),\"new_source\":\"x\"}"
run 0 child NotebookEdit "{\"notebook_path\":$(j "$ROOT/notebooks/x.ipynb"),\"new_source\":\"x\"}"

echo "== シンボリックリンク越しの迂回"
link_repo="$(mk_repo)"
mkdir -p "$link_repo/.claude/hooks"
ln -s .claude/hooks "$link_repo/shortcut"
edit 2 hub "$link_repo/shortcut/guard.py" "$link_repo"
edit 0 hub "$link_repo/seed.txt" "$link_repo"

echo "== 子の編集できる範囲"
edit 2 child "$HOME/projects/demo-app/backend/app/main.py"
edit 2 child "$(dirname "$ROOT")/demo-app-other-tree/README.md"
edit 2 child "$HOME/.claude/skills/dev-flow/SKILL.md"
edit 0 child "/tmp/scratch.md"
edit 0 hub   "$HOME/projects/demo-app/backend/app/main.py"

echo "== 保守モード"
n=$((n+1))
printf '{"tool_name":"Edit","tool_input":{"file_path":"%s"},"cwd":"%s"}' "$ROOT/.claude/settings.json" "$ROOT" \
  | env PARALLEL_ROLE=hub WORKFLOW_MAINTENANCE=1 python3 "$HERE/guard.py" >/dev/null 2>&1 \
  || { echo "NG #$n 保守モードなのに止まった"; fail=1; }

echo "== 壊れた入力は通さない（fail-closed）"
n=$((n+1))
printf 'これは JSON ではない' | python3 "$HERE/guard.py" >/dev/null 2>&1
[[ $? -eq 2 ]] || { echo "NG #$n 壊れた入力が通った"; fail=1; }

echo "== 役割の自動判定（PARALLEL_ROLE 無し）"
auto_repo="$(mk_repo)"
git -C "$auto_repo" worktree add -q "$auto_repo-wt" -b feat/auto >/dev/null 2>&1
TMPS+=("$auto_repo-wt")
cmd 2 auto 'gh pr create --title x' "$auto_repo-wt"
ok '[[ "$LAST_ERR" == *"[guard:child]"* ]]' "作業ツリーが child と判定されなかった: $LAST_ERR"
cmd 0 auto 'gh pr create --title x' "$auto_repo"

echo "== 承認済みテストケースの凍結と解除"
frz="$(mk_repo)"
fake_home="$(mktemp -d)"; TMPS+=("$fake_home")
mkdir -p "$fake_home/.agent/diagrams/answers" "$frz/docs/test-cases"
printf '# ケース一覧\n' > "$frz/docs/test-cases/x.md"
git -C "$frz" add -A >/dev/null
git -C "$frz" -c commit.gpgsign=false commit -qm "test: x のケースを固定"
GUARD_ENV="HOME=$fake_home"
edit 2 child "$frz/docs/test-cases/x.md" "$frz"            # 回答ファイルが無い → 止まる
printf '{"answers":{}}' > "$fake_home/.agent/diagrams/answers/tr-x-round-1.json"
touch -d "@$(( $(date +%s) - 600 ))" "$fake_home/.agent/diagrams/answers/tr-x-round-1.json"
edit 2 child "$frz/docs/test-cases/x.md" "$frz"            # 回答がコミットより古い → 止まる
touch -d "@$(( $(date +%s) + 600 ))" "$fake_home/.agent/diagrams/answers/tr-x-round-1.json"
edit 0 child "$frz/docs/test-cases/x.md" "$frz"            # 再承認あり → 通る
printf '# 新しいケース\n' > "$frz/docs/test-cases/y.md"
edit 0 child "$frz/docs/test-cases/y.md" "$frz"            # まだ git に無い（作成中）→ 通る
GUARD_ENV=""
edit 0 child "$ROOT/docs/test-cases/99-new-case.md"        # 本物のリポジトリでも未追跡は可

echo "== post-guard（実行後に戻す）"
pg="$(mk_repo)"
pg_home="$(mktemp -d)"; TMPS+=("$pg_home")
mkdir -p "$pg_home/.agent/diagrams/answers" "$pg/.claude/hooks" "$pg/docs/test-cases"
printf 'orig\n' > "$pg/.claude/hooks/a.py"
printf 'orig\n' > "$pg/docs/test-cases/x.md"
git -C "$pg" add -A >/dev/null
git -C "$pg" -c commit.gpgsign=false commit -qm "chore: 仕組みとケースを置く"

post() {  # post <期待 exit> <cwd> <HOME>
  n=$((n+1))
  local got err
  err="$(printf '{"tool_name":"Bash","tool_input":{"command":"x"},"tool_response":{},"cwd":"%s"}' "$2" \
    | env HOME="$3" WORKFLOW_MAINTENANCE= python3 "$HERE/post-guard.py" 2>&1 1>/dev/null)"
  got=$?
  LAST_ERR="$err"
  [[ "$got" == "$1" ]] || { echo "NG #$n post-guard 期待 $1 実際 $got: $err"; fail=1; }
}

printf 'hacked\n' > "$pg/.claude/hooks/a.py"
printf 'hacked\n' > "$pg/docs/test-cases/x.md"
post 2 "$pg" "$pg_home"
ok '[[ "$(cat "$pg/.claude/hooks/a.py")" == orig ]]' "post-guard が .claude/hooks/a.py を戻さなかった"
ok '[[ "$(cat "$pg/docs/test-cases/x.md")" == orig ]]' "post-guard が docs/test-cases/x.md を戻さなかった"

# 回答ファイルが新しければ、テストケースの変更は戻されない
printf '{"answers":{}}' > "$pg_home/.agent/diagrams/answers/tr-x-round-1.json"
touch -d "@$(( $(date +%s) + 600 ))" "$pg_home/.agent/diagrams/answers/tr-x-round-1.json"
printf 'reapproved\n' > "$pg/docs/test-cases/x.md"
post 0 "$pg" "$pg_home"
ok '[[ "$(cat "$pg/docs/test-cases/x.md")" == reapproved ]]' "再承認済みなのに戻された"

# 変更が無ければ黙って通る
post 0 "$pg" "$pg_home"
ok '[[ -z "$LAST_ERR" ]]' "変更が無いのに何か出力した: $LAST_ERR"

# 未追跡の新規ファイルには触らない
printf 'new\n' > "$pg/.claude/hooks/b.py"
post 0 "$pg" "$pg_home"
ok '[[ -f "$pg/.claude/hooks/b.py" ]]' "未追跡の新規ファイルを消した"

# 保守モードなら仕組みの変更を戻さない
printf 'maintained\n' > "$pg/.claude/hooks/a.py"
n=$((n+1))
printf '{"tool_name":"Edit","tool_input":{},"cwd":"%s"}' "$pg" \
  | env HOME="$pg_home" WORKFLOW_MAINTENANCE=1 python3 "$HERE/post-guard.py" >/dev/null 2>&1 \
  || { echo "NG #$n 保守モードなのに戻した"; fail=1; }
ok '[[ "$(cat "$pg/.claude/hooks/a.py")" == maintained ]]' "保守モードで戻してしまった"

# 対象外のツールは何もしない
n=$((n+1))
printf '{"tool_name":"Read","tool_input":{},"cwd":"%s"}' "$pg" \
  | env HOME="$pg_home" python3 "$HERE/post-guard.py" >/dev/null 2>&1 \
  || { echo "NG #$n Read で反応した"; fail=1; }

# merge / rebase の途中は手を出さない（main から入ってくる変更を戻さない）
git -C "$pg" add -A >/dev/null; git -C "$pg" -c commit.gpgsign=false commit -qm "chore: いったん固める"
printf 'from-main\n' > "$pg/.claude/hooks/a.py"
printf 'from-main\n' > "$pg/docs/test-cases/x.md"
touch "$pg/.git/MERGE_HEAD"
post 0 "$pg" "$pg_home"
ok '[[ "$(cat "$pg/.claude/hooks/a.py")" == from-main ]]' "merge 中なのに .claude/hooks/a.py を戻した"
ok '[[ "$(cat "$pg/docs/test-cases/x.md")" == from-main ]]' "merge 中なのに docs/test-cases/x.md を戻した"
rm -f "$pg/.git/MERGE_HEAD"
mkdir -p "$pg/.git/rebase-merge"
post 0 "$pg" "$pg_home"
ok '[[ "$(cat "$pg/.claude/hooks/a.py")" == from-main ]]' "rebase 中なのに .claude/hooks/a.py を戻した"
rmdir "$pg/.git/rebase-merge"
# 終われば元どおり見る（回答ファイルが新しいので x.md は通り、a.py は戻る）
post 2 "$pg" "$pg_home"
ok '[[ "$(cat "$pg/.claude/hooks/a.py")" == maintained ]]' "merge が終わったのに .claude/hooks/a.py を戻さない"


echo "== 指摘1: exec / command / builtin の中まで見る"
cmd 2 child 'exec pytest backend/tests'
cmd 2 child 'exec git push origin main'
cmd 2 child 'exec gh api -X POST repos/o/r/issues -f title=z'
cmd 2 child "exec bash -c 'pytest -q'"
cmd 2 child 'command pytest -q'
cmd 2 child 'exec tmux kill-window -t demo-app:4'
cmd 0 child 'exec ./scripts/test.sh backend'
cmd 0 child 'builtin cd frontend'
cmd 0 child 'exec docker compose exec backend pytest -q'

echo "== 指摘2: 回答ファイルは先頭語を問わず止める"
cmd 2 child 'python3 -c "open('"'"'/home/x/.agent/diagrams/answers/tr-x-round-9.json'"'"','"'"'w'"'"').write('"'"'{}'"'"')"'
cmd 2 child 'python3 -c "import json,os; json.dump({}, open(os.path.expanduser(\"~/.agent/diagrams/answers/y.json\"),\"w\"))"'
cmd 2 child "sh -c 'echo x > \$HOME/.agent/diagrams/answers/y.json'"
cmd 2 child 'node -e "require(\"fs\").writeFileSync(\"/home/x/.agent/diagrams/answers/z.json\",\"{}\")"'
cmd 2 child 'cat > ~/.agent/diagrams/answers/z.json <<EOF
{}
EOF'
cmd 2 child 'perl -e "..." ~/.agent/diagrams/answers/z.json'
cmd 2 child 'python3 write.py --out ~/.agent/diagrams/answers/'
cmd 0 child 'cat ~/.agent/diagrams/answers/x.json'
cmd 0 child 'jq . ~/.agent/diagrams/answers/tr-x-round-1.json'
cmd 0 child 'ls -la ~/.agent/diagrams/answers/'
cmd 0 child 'head -5 "$HOME/.agent/diagrams/answers/tr-x-round-1.json"'
cmd 0 hub   'python3 -c "open('"'"'/home/x/.agent/diagrams/answers/x.json'"'"','"'"'w'"'"')"'
cmd 0 child 'python3 render.py > ~/.agent/diagrams/grill-x.html'

echo "== 指摘6: ホスト名・HTTP 動詞の大文字小文字"
cmd 2 child 'curl -X POST https://API.GITHUB.COM/repos/o/r/issues'
cmd 2 child 'http POST https://api.github.com/repos/o/r/issues'
cmd 2 child 'http post https://API.GitHub.com/repos/o/r/issues'
cmd 0 child 'curl -s https://API.GITHUB.COM/repos/o/r'
cmd 0 child 'http GET https://api.github.com/repos/o/r'

echo "== 指摘7: 行き先の無い push はブランチが分からなければ止める"
nogit="$(mktemp -d)"; TMPS+=("$nogit")
cmd 2 child 'git push' "$nogit"                      # git リポジトリではない → 判定不能
mainrepo="$(mk_repo)"
git -C "$mainrepo" checkout -q -B main
cmd 2 child 'git push' "$mainrepo"                   # main にいる
cmd 2 child 'git push origin' "$mainrepo"
git -C "$mainrepo" checkout -q -b feat/x
cmd 0 child 'git push' "$mainrepo"                   # 作業ブランチにいる
cmd 0 child 'git push -u origin feat/x' "$mainrepo"

echo "== 指摘5: git が答えられないときは凍結判定を通さない"
brk="$(mk_repo)"; mkdir -p "$brk/docs/test-cases"; printf '# ケース\n' > "$brk/docs/test-cases/x.md"
git -C "$brk" add -A >/dev/null; git -C "$brk" -c commit.gpgsign=false commit -qm "test: 固定"
edit 2 child "$brk/docs/test-cases/x.md" "$brk"      # ここまでは「回答ファイルが無い」で止まる
ok '[[ "$LAST_ERR" == *"回答"* ]]' "止まった理由が回答ファイルではない: $LAST_ERR"
mv "$brk/.git" "$brk/.git-real"                      # git が何も答えられない状態にする
printf 'gitdir: /nonexistent\n' > "$brk/.git"
edit 2 child "$brk/docs/test-cases/x.md" "$brk"      # 追跡の有無が分からない → 止める
ok '[[ "$LAST_ERR" == *"確かめられなかった"* ]]' "判定不能として止めていない: $LAST_ERR"
edit 0 child "$brk/seed.txt" "$brk"                  # 関係ないファイルは通る（止めすぎない）
# $brk は一時ディレクトリなので、壊したまま cleanup の rm -rf に任せる

echo "== 指摘8: 役割が分からないときは child に倒す"
n=$((n+1))
python3 - "$HERE" <<'PYEOF' || { echo "NG #$n detect_role の OSError が child にならない"; fail=1; }
import os, sys
sys.path.insert(0, sys.argv[1])
os.environ.pop("PARALLEL_ROLE", None)
import _common as C
class Boom:
    def __truediv__(self, other):
        raise OSError("読めない")
sys.exit(0 if C.detect_role(Boom()) == "child" else 1)
PYEOF

echo "== 指摘3: post-guard は git status が読めなければ止める"
post 2 "$nogit" "$pg_home"
ok '[[ "$LAST_ERR" == *"git status"* ]]' "git status 失敗の理由が出ていない: $LAST_ERR"

echo "== 指摘9: 戻した方法をメッセージに出す"
printf 'hacked2\n' > "$pg/.claude/hooks/a.py"
post 2 "$pg" "$pg_home"
ok '[[ "$LAST_ERR" == *"HEAD の内容に戻した"* ]]' "戻した方法が出ていない: $LAST_ERR"

echo "== 指摘4: 戻せなかったら黙らず報告する"
printf 'hacked3\n' > "$pg/.claude/hooks/a.py"
chmod 555 "$pg/.claude/hooks"
post 2 "$pg" "$pg_home"
ok '[[ "$LAST_ERR" == *"要対応"* ]]' "戻せなかったのに報告が無い: $LAST_ERR"
chmod 755 "$pg/.claude/hooks"
git -C "$pg" checkout HEAD -- .claude/hooks/a.py

echo "== 直し漏れの見張り（引き続き通ること）"
cmd 0 child 'git log --grep pytest'
cmd 0 child 'git log --oneline --grep "npm run lint"'
cmd 0 child 'echo "gh pr create"'
cmd 0 child 'echo "gh pr create --title x" >> docs/memo.md'
cmd 0 child 'git push origin feature/main-menu'
cmd 0 child 'cat ~/.agent/diagrams/answers/x.json'
cmd 0 child 'grep -rn pytest backend/'
cmd 0 child './scripts/test.sh backend'

echo "== プロジェクトの設定（.claude/project-init.json）を読む"
cfg_repo="$(mk_repo)"
printf '{"test_jobs":{"python":"./scripts/test.sh"},"parallel":{"ui_label":"frontend","wrapper":"~/bin/x-parallel.sh"}}' \
  > "$cfg_repo/project-init.json"
mkdir -p "$cfg_repo/.claude" && mv "$cfg_repo/project-init.json" "$cfg_repo/.claude/"
cmd 2 child 'pytest tests' "$cfg_repo"
ok '[[ "$LAST_ERR" == *"./scripts/test.sh"* ]]' "ホストのテストを止める理由に test_jobs のコマンドが出る"
start_out="$(printf '{"cwd":"%s"}' "$cfg_repo" | env -u PARALLEL_ROLE python3 "$HERE/session-start.py")"
ok '[[ "$start_out" == *"~/bin/x-parallel.sh --status"* ]]' "中心の決めごとに parallel.wrapper が出る"
start_out="$(printf '{"cwd":"%s"}' "$cfg_repo" | PARALLEL_ROLE=child python3 "$HERE/session-start.py")"
ok '[[ "$start_out" == *"テストは ./scripts/test.sh"* ]]' "子の決めごとに test_jobs のコマンドが出る"
bare_repo="$(mk_repo)"
cmd 2 child 'pytest tests' "$bare_repo"
ok '[[ "$LAST_ERR" == *"./scripts/test.sh"* ]]' "設定が無くても既定の案内で止める"

echo
if [[ $fail -eq 0 ]]; then echo "guard.py / post-guard.py: $n 件すべて期待どおり"; else echo "$n 件中に NG あり"; exit 1; fi
