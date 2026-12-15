#!/usr/bin/env bash
set -euo pipefail

PURGE=false
for arg in "$@"; do
  if [ "$arg" = "--purge" ]; then
    PURGE=true
  fi
done

XDG_CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
XDG_CACHE="${XDG_CACHE_HOME:-$HOME/.cache}"
XDG_STATE="${XDG_STATE_HOME:-$HOME/.local/state}"
XDG_DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_DIR="$HOME/.local/bin"
SYSTEMD_USER_DIR="$XDG_CONFIG/systemd/user"
APPS_DIR="$XDG_DATA/applications"
VINPUT_PROVIDER_DIR="$XDG_DATA/vinput/providers/voice-suite"

echo "[voice-suite] Stopping and removing voice-tts.service..."
systemctl --user disable --now voice-tts.service 2>/dev/null || true
rm -f "$SYSTEMD_USER_DIR/voice-tts.service"
systemctl --user daemon-reload 2>/dev/null || true

echo "[voice-suite] Removing KDE Plasma 6 shortcuts and .desktop entries..."
for id in voice-tts-speak voice-tts-ocr voice-tts-next voice-tts-speed; do
  rm -f "$APPS_DIR/${id}.desktop"
  if command -v kwriteconfig6 >/dev/null 2>&1; then
    kwriteconfig6 --file kglobalshortcutsrc --group services --group "${id}.desktop" --key _launch --delete 2>/dev/null || true
  fi
done
systemctl --user restart plasma-kglobalaccel.service 2>/dev/null || true

echo "[voice-suite] Removing CLI symlinks and fcitx5-vinput provider..."
for bin_name in voice-stt-provider voice-tts-daemon voice-tts-ctl voice-benchmark-stt voice-prepare-models; do
  rm -f "$BIN_DIR/$bin_name"
done
rm -rf "$VINPUT_PROVIDER_DIR"

if [ "$PURGE" = true ]; then
  echo "[voice-suite] Purging XDG config, cache, and state directories..."
  rm -rf "$XDG_CONFIG/voice-suite" "$XDG_CACHE/voice-suite" "$XDG_STATE/voice-suite"
else
  echo "[voice-suite] Preserved user config and model cache (pass --purge to remove them)."
fi

echo "[voice-suite] Uninstall complete."
