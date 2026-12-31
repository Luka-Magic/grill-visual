#!/usr/bin/env bash
# ui-comments(画面の要素を指してコメントする道具)の専用サーバーを起こす(冪等)。serve.sh と trial.sh が呼ぶ。
#   ポート: 127.0.0.1:4320(GRILL_UI_COMMENTS_PORT)
#   保存先: このリポジトリの .ui-comments/(git に入れない)
# 道具か node が無い、または起動できないときは 1 を返す。
set -u
HERE="$(dirname "$(readlink -f "$0")")"
PORT="${GRILL_UI_COMMENTS_PORT:-4320}"
SRC="$HOME/.claude/skills/ui-comments/src/server.mjs"
up() { timeout 2 curl -fsS -o /dev/null "http://127.0.0.1:$PORT/overlay.js" 2>/dev/null; }

up && exit 0
# systemd から起動すると PATH に nvm の node が無いので、入っている中で一番新しいものを使う
NODE="$(command -v node || ls -d "$HOME"/.nvm/versions/node/*/bin/node 2>/dev/null | sort -V | tail -1)"
if [ ! -f "$SRC" ] || [ -z "$NODE" ]; then
  echo "WARN: ui-comments の道具か node が無い" >&2
  exit 1
fi
# 道具は「直接実行されたか」を実ファイルのパスで判定するので、リンクを解決してから渡す
setsid nohup "$NODE" "$(readlink -f "$SRC")" --dir "$HERE/.ui-comments" --port "$PORT" \
  --dispatch "$HERE/ui-comments-dispatch.sh" \
  >"$HERE/.ui-comments.log" 2>&1 < /dev/null &
for _ in 1 2 3 4 5 6 7 8 9 10; do
  up && { echo "started: ui-comments http://127.0.0.1:$PORT/"; exit 0; }
  sleep 0.3
done
echo "WARN: ui-comments を起動できない。$HERE/.ui-comments.log を見る" >&2
exit 1
