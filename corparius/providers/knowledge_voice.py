"""Local Pocket TTS and whisper.cpp adapters for knowledge conversations."""

from __future__ import annotations

import io
import os
import shutil
import struct
import tempfile
import wave
from pathlib import Path
from threading import Lock

from ..kernel import proc

RECORD_SECONDS = 15
SAMPLE_RATE = 16000
MAX_RECORDING_BYTES = SAMPLE_RATE * RECORD_SECONDS * 2 + 4096
MAX_SPEECH_CHARS = 1800
MAX_SPEECH_BYTES = 16 * 1024 * 1024
VOICES = {"fr": ("french", "estelle"), "en": ("english", "alba")}
_speech = Lock()
_microphone = Lock()


class Unavailable(RuntimeError):
    """A local voice tool is missing, busy, or could not complete its work."""


def _executable(variable: str, name: str) -> str:
    configured = os.environ.get(variable, "")
    if configured:
        path = Path(configured)
        return str(path) if path.is_absolute() and path.is_file() else ""
    return shutil.which(name) or ""


def _recognizer() -> tuple[str, str]:
    executable = _executable("CORP_WHISPER_PATH", "whisper-cli")
    model = os.environ.get("CORP_WHISPER_MODEL", "")
    path = Path(model)
    if not path.is_absolute() or not path.is_file():
        return executable, ""
    return executable, model


def capabilities() -> dict[str, bool]:
    executable, model = _recognizer()
    return {
        "speech": bool(_executable("CORP_POCKET_TTS_PATH", "pocket-tts")),
        "dictation": bool(executable and model),
    }


def synthesize(text: str, language: str) -> bytes:
    model, voice = VOICES[language]
    executable = _executable("CORP_POCKET_TTS_PATH", "pocket-tts")
    if not executable or not _speech.acquire(blocking=False):
        raise Unavailable("Pocket TTS is unavailable or busy")
    try:
        with tempfile.TemporaryDirectory(prefix="corparius-speech-") as directory:
            path = Path(directory) / "answer.wav"
            command = [
                executable,
                "generate",
                "--language",
                model,
                "--voice",
                voice,
                "--text",
                "-",
                "--output-path",
                str(path),
            ]
            result = proc.run(command, stdin=text, timeout=120, file_output=True)
            if result.returncode or not 44 < path.stat().st_size <= MAX_SPEECH_BYTES:
                raise Unavailable("Pocket TTS did not produce audio")
            data = path.read_bytes()
            if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
                raise Unavailable("Pocket TTS did not return a WAV file")
            return data
    except (OSError, proc.ProcError) as exc:
        raise Unavailable("Pocket TTS could not complete") from exc
    finally:
        _speech.release()


def validate_recording(data: bytes) -> None:
    if len(data) > MAX_RECORDING_BYTES:
        raise ValueError("Recording is too large")
    try:
        with wave.open(io.BytesIO(data), "rb") as audio:
            frames = audio.getnframes()
            if (
                audio.getnchannels() != 1
                or audio.getsampwidth() != 2
                or audio.getframerate() != SAMPLE_RATE
                or not 0 < frames <= SAMPLE_RATE * RECORD_SECONDS
                or len(audio.readframes(frames)) != frames * 2
            ):
                raise ValueError("Expected up to 15 seconds of mono PCM16 WAV at 16 kHz")
    except (wave.Error, EOFError, struct.error) as exc:
        raise ValueError("Expected a complete WAV recording") from exc


def transcribe(data: bytes, language: str) -> str:
    validate_recording(data)
    executable, model = _recognizer()
    if not executable or not model or not _microphone.acquire(blocking=False):
        raise Unavailable("Local transcription is unavailable or busy")
    try:
        with tempfile.TemporaryDirectory(prefix="corparius-dictation-") as directory:
            root = Path(directory)
            recording, transcript = root / "question.wav", root / "transcript"
            recording.write_bytes(data)
            command = [
                executable,
                "-m",
                model,
                "-f",
                str(recording),
                "-l",
                language,
                "-ng",
                "-np",
                "-nt",
                "-otxt",
                "-of",
                str(transcript),
            ]
            result = proc.run(command, timeout=60, file_output=True)
            if result.returncode:
                raise Unavailable("Whisper did not produce a transcript")
            raw = transcript.with_suffix(".txt").read_text(encoding="utf-8-sig")
            return " ".join(raw.split())[:400]
    except (OSError, UnicodeError, proc.ProcError) as exc:
        raise Unavailable("Whisper could not complete") from exc
    finally:
        _microphone.release()
