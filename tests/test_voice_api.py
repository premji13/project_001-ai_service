import base64
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient
import jwt

import app.auth as auth
import app.main as main
import app.routers.voice as voice


SECRET = "test-secret-key-with-at-least-32-bytes"


def issue_token(email: str) -> str:
    return jwt.encode(
        {
            "sub": email,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        SECRET,
        algorithm="HS256",
    )


class FakeRealtimeConnection:
    def __init__(self):
        self.sent_events = []
        self.iterations = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def send(self, event):
        self.sent_events.append(event)

    async def __aiter__(self):
        self.iterations += 1
        if self.iterations == 1:
            yield SimpleNamespace(type="session.updated")
            return

        yield SimpleNamespace(
            type="response.output_audio.delta",
            delta=base64.b64encode(b"\x00\x00").decode("ascii"),
        )
        yield SimpleNamespace(
            type="response.done",
            response=SimpleNamespace(status="completed"),
        )


class FakeAsyncOpenAI:
    def __init__(self, *, api_key):
        assert api_key == "test-openai-key"
        self.audio = SimpleNamespace(
            transcriptions=SimpleNamespace(
                create=self.create_transcription,
            )
        )
        self.realtime = SimpleNamespace(connect=self.connect_realtime)
        self.connection = FakeRealtimeConnection()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def create_transcription(self, **kwargs):
        assert kwargs["model"] == "gpt-transcribe"
        assert kwargs["file"][0] == "sample.wav"
        assert kwargs["file"][1] == b"audio"
        return SimpleNamespace(text="transcribed audio")

    def connect_realtime(self, *, model):
        assert model == "gpt-realtime-2.1-mini"
        return self.connection


def test_voice_endpoints_require_authentication_and_return_audio_and_text(monkeypatch):
    monkeypatch.setattr(auth, "SECRET_KEY", SECRET)
    monkeypatch.setattr(main, "init_db", lambda: None)
    monkeypatch.setattr(voice, "OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setattr(voice, "AsyncOpenAI", FakeAsyncOpenAI)

    with TestClient(main.app) as client:
        assert client.post(
            "/voice/transcriptions/v1",
            files={"file": ("sample.wav", b"audio", "audio/wav")},
        ).status_code == 401

        headers = {
            "Authorization": "Bearer " + issue_token("one@example.com"),
        }
        transcription = client.post(
            "/voice/transcriptions/v1",
            files={"file": ("sample.wav", b"audio", "audio/wav")},
            headers=headers,
        )
        assert transcription.status_code == 200
        assert transcription.json() == {"text": "transcribed audio"}

        speech = client.post(
            "/voice/speech/v1",
            json={"text": "Hello there"},
            headers=headers,
        )
        assert speech.status_code == 200
        assert speech.headers["content-type"] == "audio/wav"
        assert speech.headers["x-ai-generated"] == "true"
        assert speech.content.startswith(b"RIFF")
