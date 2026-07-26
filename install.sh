#!/usr/bin/env bash
# Point Claude Code's statusLine at this checkout.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SETTINGS="${HOME}/.claude/settings.json"
PYTHON="${PYTHON:-$(command -v python3)}"

if [ ! -f "$SETTINGS" ]; then
  echo "No settings.json at $SETTINGS — start Claude Code once first." >&2
  exit 1
fi

cp "$SETTINGS" "${SETTINGS}.bak"

"$PYTHON" - "$SETTINGS" "$PYTHON" "$REPO" <<'PY'
import json, sys
settings, python, repo = sys.argv[1], sys.argv[2], sys.argv[3]
with open(settings) as fh:
    data = json.load(fh)
data["statusLine"] = {
    "type": "command",
    "command": f"{python} {repo}/statusline.py",
}
with open(settings, "w") as fh:
    json.dump(data, fh, indent=2)
print(f"statusLine -> {python} {repo}/statusline.py")
PY

echo "Backup written to ${SETTINGS}.bak"
