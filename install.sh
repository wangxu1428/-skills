#!/usr/bin/env bash
set -euo pipefail

TARGET="${1:-project}"
DEST="${2:-}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

copy_tree() {
  mkdir -p "$2"
  cp -R "$1"/. "$2"/
}

case "$TARGET" in
  antigravity)
    DEST="${DEST:-$HOME/.gemini/config/plugins/dst-mod-studio}"
    copy_tree "$REPO_ROOT" "$DEST"
    echo "[OK] Installed Antigravity plugin to $DEST"
    ;;
  claude)
    DEST="${DEST:-$HOME/.claude/skills/dst-mod-studio}"
    copy_tree "$REPO_ROOT" "$DEST"
    echo "[OK] Installed Claude Code skills bundle to $DEST"
    ;;
  codex)
    DEST="${DEST:-$HOME/.codex/skills/dst-mod-studio}"
    copy_tree "$REPO_ROOT" "$DEST"
    echo "[OK] Installed Codex skills bundle to $DEST"
    ;;
  cursor)
    DEST="${DEST:-$(pwd)}"
    mkdir -p "$DEST/.cursor/rules"
    cp "$REPO_ROOT/.cursor/rules/dst-mod-studio.mdc" "$DEST/.cursor/rules/"
    echo "[OK] Installed Cursor rule to $DEST/.cursor/rules"
    ;;
  project)
    DEST="${DEST:-$(pwd)/.dst-mod-studio}"
    copy_tree "$REPO_ROOT" "$DEST"
    echo "[OK] Installed project-local bundle to $DEST"
    ;;
  *)
    echo "Usage: ./install.sh [antigravity|claude|codex|cursor|project] [destination]" >&2
    exit 1
    ;;
esac
