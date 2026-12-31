#!/usr/bin/env bash
# ui-comments のパネルの「送信」から呼ばれ、コメントに対処する Claude Code のセッションへ知らせる。
#   送り先: このリポジトリの .ui-comments-session に書いたセッション名(1 行。git に入れない)。
#           送るたびに読むので、替えてもサーバーの起動し直しは要らない
# 送り先が無い・動いていないときは 1 で終わる(コメントは「まだ送っていない」に戻り、送り直せる)。
set -euo pipefail
HERE="$(dirname "$(readlink -f "$0")")"
FILE="$HERE/.ui-comments-session"
NAME="$(head -1 "$FILE" 2>/dev/null || true)"
if [ -z "$NAME" ]; then
  echo "ERROR: 送り先のセッション名が $FILE に無い" >&2
  exit 1
fi
python3 - "$NAME" <<'PY' || { echo "ERROR: セッション「$NAME」が動いていない" >&2; exit 1; }
import json, sys
from pathlib import Path

def alive(f: Path) -> bool:
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return doc.get("name") == sys.argv[1] and Path(f"/proc/{doc.get('pid')}").exists()

sys.exit(0 if any(alive(f) for f in (Path.home() / ".claude" / "sessions").glob("*.json")) else 1)
PY
# systemd から起動すると PATH に nvm の中の claude が無い
if ! command -v claude >/dev/null; then
  CLAUDE_BIN="$(ls -d "$HOME"/.nvm/versions/node/*/bin/claude 2>/dev/null | sort -V | tail -1)"
  [ -n "$CLAUDE_BIN" ] && PATH="$(dirname "$CLAUDE_BIN"):$PATH"
fi
exec "$HOME/.claude/skills/ui-comments/scripts/dispatch-claude.sh" "$NAME"
