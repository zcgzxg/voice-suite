#!/usr/bin/env python3
"""fcitx5-vinput custom batch ASR provider entry script (stdlib only).

Execs $HOME/.local/bin/voice-stt-provider directly via os.execv to avoid double Python startup.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys


def main() -> int:
    target = Path(os.environ.get("VOICE_STT_PROVIDER_BIN") or (Path.home() / ".local" / "bin" / "voice-stt-provider"))
    if not target.is_file() or not os.access(target, os.X_OK):
        print(
            f"voice-stt-provider not found at {target}. Please run scripts/install.sh first.",
            file=sys.stderr,
            flush=True,
        )
        return 1

    os.execv(str(target), [str(target), *sys.argv[1:]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
