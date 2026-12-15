#!/usr/bin/env bash
set -euo pipefail

APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
CTL_BIN="$HOME/.local/bin/voice-tts-ctl"

mkdir -p "$APPS_DIR"

write_desktop() {
  local id="$1"
  local name="$2"
  local subcmd="$3"
  local key="$4"
  cat > "$APPS_DIR/${id}.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=${name}
Exec=${CTL_BIN} ${subcmd}
NoDisplay=true
StartupNotify=false
X-KDE-GlobalAccel-CommandShortcut=true
X-KDE-Shortcuts=${key}
EOF
}

write_desktop "voice-tts-speak" "Voice TTS Speak/Stop" "speak" "Meta+Shift+U"
write_desktop "voice-tts-ocr" "Voice TTS Region OCR" "ocr" "Meta+Shift+O"
write_desktop "voice-tts-next" "Voice TTS Next Sentence" "next" "Meta+Shift+J"
write_desktop "voice-tts-speed" "Voice TTS Cycle Speed" "cycle-speed" "Meta+Shift+L"

if command -v kbuildsycoca6 >/dev/null 2>&1; then
  kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
fi

if command -v kwriteconfig6 >/dev/null 2>&1; then
  kwriteconfig6 --file kglobalshortcutsrc --group services --group voice-tts-speak.desktop --key _launch "Meta+Shift+U,none,Voice TTS Speak/Stop"
  kwriteconfig6 --file kglobalshortcutsrc --group services --group voice-tts-ocr.desktop --key _launch "Meta+Shift+O,none,Voice TTS Region OCR"
  kwriteconfig6 --file kglobalshortcutsrc --group services --group voice-tts-next.desktop --key _launch "Meta+Shift+J,none,Voice TTS Next Sentence"
  kwriteconfig6 --file kglobalshortcutsrc --group services --group voice-tts-speed.desktop --key _launch "Meta+Shift+L,none,Voice TTS Cycle Speed"
  systemctl --user restart plasma-kglobalaccel.service || true

  # On Plasma 6 Wayland, kglobalaccel is embedded inside kwin_wayland and does not
  # reload kglobalshortcutsrc on disk until re-login; push live bindings over D-Bus.
  if command -v busctl >/dev/null 2>&1; then
    busctl --user call org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel setForeignShortcut asai 4 "voice-tts-speak.desktop" "_launch" "Voice TTS Speak/Stop" "Voice TTS Speak/Stop" 1 301989973 >/dev/null 2>&1 || true
    busctl --user call org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel setForeignShortcut asai 4 "voice-tts-ocr.desktop" "_launch" "Voice TTS Region OCR" "Voice TTS Region OCR" 1 301989967 >/dev/null 2>&1 || true
    busctl --user call org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel setForeignShortcut asai 4 "voice-tts-next.desktop" "_launch" "Voice TTS Next Sentence" "Voice TTS Next Sentence" 1 301989962 >/dev/null 2>&1 || true
    busctl --user call org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel setForeignShortcut asai 4 "voice-tts-speed.desktop" "_launch" "Voice TTS Cycle Speed" "Voice TTS Cycle Speed" 1 301989964 >/dev/null 2>&1 || true
  fi
  echo "[voice-suite] KDE Plasma 6 global shortcuts installed."
else
  echo "[voice-suite] kwriteconfig6 not found; skipped KDE shortcut registration." >&2
fi
