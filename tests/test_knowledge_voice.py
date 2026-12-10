import base64
import io
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from corparius.providers import knowledge_voice

from .test_company_api import server as server  # noqa: F401
from .test_webui import _call


def _recording(rate=16000, frames=1600):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as recording:
        recording.setparams((1, 2, rate, frames, "NONE", "not compressed"))
        recording.writeframes(b"\x00\x00" * frames)
    return buffer.getvalue()


def test_local_voice_endpoints_keep_company_scope_and_temporary_files(
    server, tmp_path, monkeypatch
):
    for key in ("CORP_POCKET_TTS_PATH", "CORP_WHISPER_PATH", "CORP_WHISPER_MODEL"):
        path = tmp_path / key
        path.touch()
        monkeypatch.setenv(key, str(path))
    audio = _recording()
    temporary = []

    def run(command, *, timeout, file_output, stdin=None):
        assert timeout and file_output
        output = Path(command[-1])
        temporary.append(output.parent)
        if command[1] == "generate":
            assert stdin == "Le délai est de deux jours."
            assert command[2:8] == ["--language", "french", "--voice", "estelle", "--text", "-"]
            output.write_bytes(audio)
        else:
            assert stdin is None and command[command.index("-l") + 1] == "fr"
            assert Path(command[command.index("-f") + 1]).read_bytes() == audio
            output.with_suffix(".txt").write_text(" Quel est le délai ?\n", encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(knowledge_voice.proc, "run", run)
    _, graph = _call(server, "GET", "/api/v1/knowledge?company=acme")
    assert graph["voice"] == {"speech": True, "dictation": True}
    base = f"http://127.0.0.1:{server.server_port}/api/v1/knowledge"
    payload = {"company": "acme", "lang": "fr", "text": "Le délai est de deux jours."}
    speech = requests.post(f"{base}/speech", json=payload, timeout=5)
    assert speech.status_code == 200 and speech.headers["Content-Type"].startswith("audio/wav")
    assert speech.content == audio
    upload = {"company": "acme", "lang": "fr", "recording": base64.b64encode(audio).decode()}
    status, result = _call(server, "POST", "/api/v1/knowledge/dictation", upload)
    assert status == 200 and result["transcript"] == "Quel est le délai ?"
    assert len(temporary) == 2 and not any(directory.exists() for directory in temporary)
    for action, data in [("speech", payload), ("dictation", upload)]:
        assert (
            _call(server, "POST", f"/api/v1/knowledge/{action}", {**data, "company": "other"})[0]
            == 404
        )
        assert (
            _call(server, "POST", f"/api/v1/knowledge/{action}", {**data, "lang": "de"})[0] == 400
        )
    assert (
        _call(server, "POST", "/api/v1/knowledge/dictation", {**upload, "recording": "!!"})[0]
        == 400
    )
    assert (
        _call(server, "POST", "/api/v1/knowledge/speech", {**payload, "text": "X" * 1801})[0] == 400
    )
    for key in ("CORP_POCKET_TTS_PATH", "CORP_WHISPER_PATH"):
        monkeypatch.setenv(key, "missing")
    assert _call(server, "POST", "/api/v1/knowledge/speech", payload)[0] == 503
    assert _call(server, "POST", "/api/v1/knowledge/dictation", upload)[0] == 503


@pytest.mark.parametrize(
    "data",
    [
        b"invalid",
        _recording(rate=8000),
        _recording()[:-8],
        _recording(frames=16000 * 15 + 1),
        b"x" * (knowledge_voice.MAX_RECORDING_BYTES + 1),
    ],
)
def test_voice_rejects_bad_recording_before_creating_a_process(data):
    with pytest.raises(ValueError):
        knowledge_voice.validate_recording(data)
