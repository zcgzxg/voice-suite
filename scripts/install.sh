#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
XDG_CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
XDG_DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_DIR="$HOME/.local/bin"
CONFIG_DIR="$XDG_CONFIG/voice-suite"
VINPUT_PROVIDER_DIR="$XDG_DATA/vinput/providers/voice-suite"
VINPUT_CONFIG_FILE="$XDG_CONFIG/vinput/config.json"
SYSTEMD_USER_DIR="$XDG_CONFIG/systemd/user"

echo "[voice-suite] 1/5 Syncing Python virtual environment via uv..."
(cd "$REPO_ROOT" && uv sync)

echo "[voice-suite] 2/5 Symlinking CLI entrypoints into $BIN_DIR..."
mkdir -p "$BIN_DIR"
for bin_name in voice-stt-provider voice-tts-daemon voice-tts-ctl voice-benchmark-stt voice-prepare-models; do
  ln -sfn "$REPO_ROOT/.venv/bin/$bin_name" "$BIN_DIR/$bin_name"
done

echo "[voice-suite] 3/5 Initializing XDG config files (non-destructive)..."
mkdir -p "$CONFIG_DIR"
if [ ! -e "$CONFIG_DIR/config.yaml" ]; then
  cp "$REPO_ROOT/examples/config.example.yaml" "$CONFIG_DIR/config.yaml"
fi
if [ ! -e "$CONFIG_DIR/env" ]; then
  cp "$REPO_ROOT/examples/env.example" "$CONFIG_DIR/env"
  chmod 600 "$CONFIG_DIR/env"
fi

echo "[voice-suite] 4/5 Installing fcitx5-vinput custom batch provider..."
mkdir -p "$VINPUT_PROVIDER_DIR"
cp "$REPO_ROOT/providers/fcitx5-vinput/voice-suite/entry.py" "$VINPUT_PROVIDER_DIR/entry.py"
cp "$REPO_ROOT/providers/fcitx5-vinput/voice-suite/README.md" "$VINPUT_PROVIDER_DIR/README.md"
cp "$REPO_ROOT/providers/fcitx5-vinput/voice-suite/provider.json" "$VINPUT_PROVIDER_DIR/provider.json"
chmod +x "$VINPUT_PROVIDER_DIR/entry.py"

# Initialize ~/.config/vinput/config.json from system default if fcitx5-vinput is installed
if [ ! -f "$VINPUT_CONFIG_FILE" ] && [ -f /usr/share/vinput/default-config.json ]; then
  mkdir -p "$(dirname "$VINPUT_CONFIG_FILE")"
  cp /usr/share/vinput/default-config.json "$VINPUT_CONFIG_FILE"
fi

# Register voice-suite provider entry into ~/.config/vinput/config.json if it exists
if [ -f "$VINPUT_CONFIG_FILE" ]; then
  python3 - "$VINPUT_CONFIG_FILE" "$VINPUT_PROVIDER_DIR/entry.py" <<'PY'
import json, pathlib, sys
cfg_path = pathlib.Path(sys.argv[1])
entry_path = sys.argv[2]
data = json.loads(cfg_path.read_text(encoding="utf-8"))
asr = data.setdefault("asr", {})
providers = asr.setdefault("providers", [])
entry = {
    "id": "voice-suite",
    "type": "command",
    "command": "python3",
    "args": [entry_path],
    "env": {},
    "stream": False,
    "timeout_ms": 15000,
}
replaced = False
for i, item in enumerate(providers):
    if isinstance(item, dict) and item.get("id") == "voice-suite":
        providers[i] = entry
        replaced = True
        break
if not replaced:
    providers.append(entry)
cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PY
  echo "[voice-suite] Registered provider 'voice-suite' in $VINPUT_CONFIG_FILE (activate via: vinput provider use voice-suite)."
else
  echo "[voice-suite] Note: $VINPUT_CONFIG_FILE not found yet. Install fcitx5-vinput and run install.sh again or merge $VINPUT_PROVIDER_DIR/provider.json."
fi

echo "[voice-suite] 5/5 Deploying systemd user service and KDE Plasma 6 shortcuts..."
mkdir -p "$SYSTEMD_USER_DIR"
cp "$REPO_ROOT/systemd/voice-tts.service" "$SYSTEMD_USER_DIR/voice-tts.service"
systemctl --user daemon-reload || true
systemctl --user enable --now voice-tts.service || true

bash "$REPO_ROOT/scripts/install_kde_shortcuts.sh"

echo "[voice-suite] Installation complete."
echo "Next steps:"
echo "  1. Fill API keys in $CONFIG_DIR/env"
echo "  2. Run: voice-prepare-models"
echo "  3. Activate provider in fcitx5-vinput: vinput provider use voice-suite"
