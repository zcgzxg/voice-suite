"""Pure-asyncio cross-window TTS user daemon (voice-tts-daemon)."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import signal
import sys
from typing import Any, Awaitable, Callable

from voice_suite.config import AppConfig, XDGPaths, load_config, load_env_file, resolve_xdg_paths
from voice_suite.tts.capture import SelectionState, capture_selection
from voice_suite.tts.cleaner import clean_and_split, contains_secret
from voice_suite.tts.engines import (
    EdgeTTSEngine,
    LocalSherpaTTSEngine,
    QwenTTSEngine,
    TTSEngine,
    TTSError,
)


class VoiceTTSDaemon:
    """Manages UDS control protocol, sentence pre-synthesis, and pw-cat playback."""

    def __init__(
        self,
        config: AppConfig,
        paths: XDGPaths,
        *,
        edge_engine: TTSEngine | None = None,
        qwen_engine: TTSEngine | None = None,
        local_engine: TTSEngine | None = None,
        capture_fn: Callable[[SelectionState, int], Awaitable[str]] = capture_selection,
    ) -> None:
        self.config = config
        self.paths = paths
        self.edge_engine: TTSEngine = edge_engine or EdgeTTSEngine(config)
        self.qwen_engine: TTSEngine = qwen_engine or QwenTTSEngine(config)
        self.local_engine: TTSEngine = local_engine or LocalSherpaTTSEngine(
            config, models_dir=paths.models_dir
        )
        self._capture_fn = capture_fn

        self.selection_state = SelectionState()
        self.sentences: list[str] = []
        self.current_idx: int = 0
        self.is_speaking: bool = False
        self.session_id: int = 0
        self.force_local_session: bool = False
        self.speed: float = self._load_persisted_speed()

        self._play_task: asyncio.Task[None] | None = None
        self._prefetch_task: asyncio.Task[tuple[bytes, int]] | None = None
        self._active_proc: asyncio.subprocess.Process | None = None
        self._server: asyncio.AbstractServer | None = None

    def _load_persisted_speed(self) -> float:
        default = self.config.tts.default_speed
        state_file = self.paths.state_file
        if not state_file.is_file():
            return default
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
            speed = float(data["speed"])
            if speed > 0:
                return speed
        except Exception:
            pass
        return default

    def _persist_speed(self, speed: float) -> None:
        state_file = self.paths.state_file
        state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = state_file.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps({"speed": speed}), encoding="utf-8")
        os.replace(tmp_path, state_file)

    async def _notify_speed(self, speed: float) -> None:
        try:
            proc = await asyncio.create_subprocess_exec(
                "notify-send",
                "-a",
                "voice-suite",
                "-t",
                "1200",
                f"TTS Speed: {speed:g}x",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=1.0)
        except Exception:
            pass

    async def _terminate_active_proc(self) -> None:
        proc = self._active_proc
        self._active_proc = None
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=0.3)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        except ProcessLookupError:
            pass
        except Exception:
            pass

    async def _cancel_playback(self) -> None:
        """Preempt current playback immediately: bump session_id, cancel tasks, terminate pw-cat."""
        self.session_id += 1
        self.is_speaking = False

        prefetch = self._prefetch_task
        self._prefetch_task = None
        if prefetch is not None and not prefetch.done():
            prefetch.cancel()

        play_task = self._play_task
        self._play_task = None
        if play_task is not None and not play_task.done():
            play_task.cancel()

        await self._terminate_active_proc()

        for task in (prefetch, play_task):
            if task is not None:
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

    def _select_cloud_engine(self) -> TTSEngine | None:
        engine_name = self.config.tts.engine.strip().lower()
        if engine_name == "local":
            return None
        if engine_name == "qwen_tts":
            return self.qwen_engine
        return self.edge_engine

    async def _synthesize_sentence(self, text: str, speed: float, force_local: bool) -> tuple[bytes, int]:
        """Synthesize a sentence, retrying immediately with local engine on cloud TTS error."""
        cloud_engine = None if force_local else self._select_cloud_engine()
        if cloud_engine is not None:
            is_open = getattr(cloud_engine, "is_circuit_open", None)
            if not (callable(is_open) and is_open()):
                try:
                    pcm = await cloud_engine.synthesize(text, speed)
                    return pcm, cloud_engine.sample_rate
                except TTSError as exc:
                    if not self.config.tts.fallback_to_local:
                        raise
                    print(
                        f"[voice-suite] TTS engine '{self.config.tts.engine}' failed ({exc}); "
                        "falling back to local.",
                        file=sys.stderr,
                    )

        pcm = await self.local_engine.synthesize(text, speed)
        return pcm, self.local_engine.sample_rate

    async def _play_pcm(self, pcm: bytes, sample_rate: int, session_id: int) -> None:
        if not pcm or session_id != self.session_id:
            return

        proc = await asyncio.create_subprocess_exec(
            "pw-cat",
            "--playback",
            "--raw",
            "--format",
            "s16",
            "--rate",
            str(sample_rate),
            "--channels",
            "1",
            "-",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self._active_proc = proc
        try:
            assert proc.stdin is not None
            try:
                proc.stdin.write(pcm)
                await proc.stdin.drain()
                proc.stdin.close()
            except (BrokenPipeError, ConnectionResetError):
                pass
            await proc.wait()
        except asyncio.CancelledError:
            await self._terminate_active_proc()
            raise
        finally:
            if self._active_proc is proc:
                self._active_proc = None

    async def _playback_loop(self, start_idx: int, session_id: int) -> None:
        try:
            idx = start_idx
            next_task: asyncio.Task[tuple[bytes, int]] | None = None

            while idx < len(self.sentences) and session_id == self.session_id:
                self.current_idx = idx

                if next_task is not None:
                    try:
                        pcm, sr = await next_task
                    finally:
                        next_task = None
                        self._prefetch_task = None
                else:
                    pcm, sr = await self._synthesize_sentence(
                        self.sentences[idx], self.speed, self.force_local_session
                    )

                if session_id != self.session_id:
                    break

                # Prefetch next sentence (1-sentence lookahead)
                if idx + 1 < len(self.sentences):
                    next_task = asyncio.create_task(
                        self._synthesize_sentence(
                            self.sentences[idx + 1], self.speed, self.force_local_session
                        )
                    )
                    self._prefetch_task = next_task

                await self._play_pcm(pcm, sr, session_id)
                idx += 1

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"[voice-suite] Playback error: {type(exc).__name__}", file=sys.stderr)
        finally:
            if self._prefetch_task is not None and not self._prefetch_task.done():
                self._prefetch_task.cancel()
            self._prefetch_task = None
            if session_id == self.session_id:
                self.is_speaking = False

    def _start_session(self, raw_text: str, *, start_idx: int = 0) -> str:
        force_local = self.config.tts.secret_guard and contains_secret(raw_text)
        sentences = clean_and_split(
            raw_text,
            code_block_mode=self.config.tts.code_block_mode,
        )
        if not sentences:
            self.sentences = []
            self.current_idx = 0
            self.is_speaking = False
            return "empty"

        self.sentences = sentences
        self.current_idx = start_idx
        self.force_local_session = force_local
        self.is_speaking = True
        sid = self.session_id
        self._play_task = asyncio.create_task(self._playback_loop(start_idx, sid))
        return "playing"

    def _restart_current_session(self, start_idx: int) -> None:
        self.current_idx = start_idx
        self.is_speaking = True
        sid = self.session_id
        self._play_task = asyncio.create_task(self._playback_loop(start_idx, sid))

    async def handle_command(self, request: dict[str, Any]) -> dict[str, Any]:
        cmd = str(request.get("cmd", "")).strip()

        if cmd == "speak":
            if self.is_speaking:
                await self._cancel_playback()
                return {"ok": True, "status": "stopped", "speed": self.speed, "error": None}

            raw_text = await self._capture_fn(self.selection_state, self.config.tts.max_text_bytes)
            if not raw_text.strip():
                return {"ok": True, "status": "empty", "speed": self.speed, "error": None}

            await self._cancel_playback()
            status = self._start_session(raw_text, start_idx=0)
            return {"ok": True, "status": status, "speed": self.speed, "error": None}

        if cmd == "speak_text":
            raw_text = str(request.get("text", ""))
            raw_bytes = raw_text.encode("utf-8")
            if len(raw_bytes) > self.config.tts.max_text_bytes:
                raw_text = raw_bytes[: self.config.tts.max_text_bytes].decode("utf-8", errors="ignore")

            await self._cancel_playback()
            status = self._start_session(raw_text, start_idx=0)
            return {"ok": True, "status": status, "speed": self.speed, "error": None}

        if cmd == "next":
            if not self.is_speaking:
                return {"ok": True, "status": "idle", "speed": self.speed, "error": None}

            next_idx = self.current_idx + 1
            await self._cancel_playback()
            if next_idx >= len(self.sentences):
                return {"ok": True, "status": "stopped", "speed": self.speed, "error": None}

            self._restart_current_session(next_idx)
            return {"ok": True, "status": "skipped", "speed": self.speed, "error": None}

        if cmd == "cycle_speed":
            presets = self.config.tts.speed_presets or [1.0, 1.25, 1.5, 1.75, 2.0]
            try:
                idx = min(range(len(presets)), key=lambda i: abs(presets[i] - self.speed))
                new_speed = presets[(idx + 1) % len(presets)]
            except ValueError:
                new_speed = presets[0]

            self.speed = float(new_speed)
            self._persist_speed(self.speed)
            asyncio.create_task(self._notify_speed(self.speed))

            if self.is_speaking and self.sentences:
                resume_idx = min(self.current_idx, len(self.sentences) - 1)
                await self._cancel_playback()
                self._restart_current_session(resume_idx)

            return {"ok": True, "status": "speed_updated", "speed": self.speed, "error": None}

        return {
            "ok": False,
            "status": "error",
            "speed": self.speed,
            "error": f"Unknown command: {cmd}",
        }

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=2.0)
            if not line:
                return
            try:
                req = json.loads(line.decode("utf-8"))
                if not isinstance(req, dict):
                    raise ValueError("JSON request must be an object")
            except Exception as exc:
                resp = {
                    "ok": False,
                    "status": "error",
                    "speed": self.speed,
                    "error": f"Invalid JSON request: {exc}",
                }
            else:
                resp = await self.handle_command(req)

            writer.write((json.dumps(resp) + "\n").encode("utf-8"))
            await writer.drain()
        except Exception as exc:
            print(f"[voice-suite] Client handler error: {type(exc).__name__}", file=sys.stderr)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def start(self) -> None:
        sock_path = self.paths.tts_socket
        sock_path.parent.mkdir(parents=True, exist_ok=True)
        if sock_path.exists():
            # Probe if stale; remove if no active listener
            try:
                _, w = await asyncio.open_unix_connection(str(sock_path))
                w.close()
                await w.wait_closed()
                raise RuntimeError(f"Another voice-tts-daemon is already listening on {sock_path}")
            except (ConnectionRefusedError, FileNotFoundError, OSError):
                sock_path.unlink(missing_ok=True)

        old_umask = os.umask(0o077)
        try:
            self._server = await asyncio.start_unix_server(self._handle_client, path=str(sock_path))
        finally:
            os.umask(old_umask)
        os.chmod(sock_path, 0o600)

    async def stop(self) -> None:
        await self._cancel_playback()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self.paths.tts_socket.unlink(missing_ok=True)


async def _serve_forever() -> None:
    paths = resolve_xdg_paths()
    load_env_file(paths.env_file)
    config = load_config(paths.config_file)
    daemon = VoiceTTSDaemon(config, paths)
    await daemon.start()

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    try:
        await stop_event.wait()
    finally:
        await daemon.stop()


def main() -> int:
    try:
        asyncio.run(_serve_forever())
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print(f"[voice-suite] TTS daemon failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
