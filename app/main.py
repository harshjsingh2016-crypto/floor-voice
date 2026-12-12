"""Web server: serves the screen and carries audio between the browser and Gemini Live.

One WebSocket per visitor. Binary frames up are microphone audio (16 kHz PCM);
binary frames down are the agent's voice (24 kHz PCM). Text frames are JSON events.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from google.adk.agents import LiveRequestQueue  # noqa: E402
from google.adk.agents.run_config import RunConfig, StreamingMode  # noqa: E402
from google.adk.runners import Runner  # noqa: E402
from google.adk.sessions import InMemorySessionService  # noqa: E402
from google.genai import types  # noqa: E402

from .agent import MODEL, SESSIONS, build_agent  # noqa: E402
from .session import DemoSession  # noqa: E402

log = logging.getLogger("floor")
logging.basicConfig(level=logging.INFO)

APP_NAME = "factory-floor-voice"
STATIC = Path(__file__).parent / "static"
VOICE_READY = bool(os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GOOGLE_API_KEY"))
DIRECT_TOOLS = os.getenv("DEMO_DIRECT") == "1"  # lets the screen call tools without the model, for testing
MAX_SESSION_SECONDS = int(os.getenv("MAX_SESSION_SECONDS", "600"))  # one voice session ends after this long

app = FastAPI(title="Factory Floor Voice Agent")
sessions = InMemorySessionService()
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
async def health():
    return {"ok": True, "model": MODEL, "voice_ready": VOICE_READY}


def run_config() -> RunConfig:
    voice = os.getenv("VOICE_NAME")
    speech = types.SpeechConfig(voice_config=types.VoiceConfig(
        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))) if voice else None
    return RunConfig(
        streaming_mode=StreamingMode.BIDI,
        response_modalities=["AUDIO"],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        speech_config=speech,
    )


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    sid = uuid.uuid4().hex
    outbox: asyncio.Queue = asyncio.Queue()
    demo = DemoSession(emit=outbox.put_nowait)
    SESSIONS[sid] = demo
    live: dict = {"queue": None, "task": None}

    async def send_events():
        while True:
            await websocket.send_text(json.dumps(await outbox.get()))

    async def run_live():
        """Stream the agent's audio, transcripts and turn signals down to the browser."""
        queue = live["queue"]
        adk_session = f"{sid}-{uuid.uuid4().hex[:6]}"
        await sessions.create_session(app_name=APP_NAME, user_id=sid, session_id=adk_session, state={"sid": sid})
        runner = Runner(app_name=APP_NAME, agent=build_agent(demo.state.today), session_service=sessions)
        try:
            async with asyncio.timeout(MAX_SESSION_SECONDS):
                async for event in runner.run_live(user_id=sid, session_id=adk_session, live_request_queue=queue,
                                                   run_config=run_config()):
                    if event.content and event.content.parts:
                        for part in event.content.parts:
                            if part.inline_data and part.inline_data.data:
                                demo.agent_spoke()
                                await websocket.send_bytes(part.inline_data.data)
                    for role, tr in (("user", event.input_transcription), ("agent", event.output_transcription)):
                        if tr and tr.text:
                            outbox.put_nowait({"type": "transcript", "role": role, "text": tr.text,
                                               "final": bool(tr.finished)})
                    if event.interrupted:
                        demo.agent_turn_ended(interrupted=True)
                        outbox.put_nowait({"type": "interrupted"})
                    if event.turn_complete:
                        demo.agent_turn_ended()
                        outbox.put_nowait({"type": "turn_complete"})
                    if event.error_message:
                        outbox.put_nowait({"type": "error", "message": event.error_message})
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            outbox.put_nowait({"type": "error", "message": f"This voice session reached its {MAX_SESSION_SECONDS // 60}-minute "
                               "limit. Your saved work is still here: tap Start talking to carry on."})
        except Exception as exc:  # surface model or credential problems on screen
            log.exception("live session failed")
            outbox.put_nowait({"type": "error", "message": f"Voice session ended: {type(exc).__name__}: {exc}"[:300]})
        finally:
            queue.close()
            if live["queue"] is queue:
                live["queue"] = live["task"] = None
            outbox.put_nowait({"type": "voice", "on": False})

    async def stop_live():
        if live["queue"]:
            live["queue"].close()
        if live["task"]:
            live["task"].cancel()
        live["queue"] = live["task"] = None

    def say(text: str) -> bool:
        """Send typed or tapped input to the model as if it were spoken."""
        if not live["queue"]:
            return False
        demo.user_replied()
        live["queue"].send_content(types.Content(role="user", parts=[types.Part(text=text)]))
        return True

    sender = asyncio.create_task(send_events())
    outbox.put_nowait({"type": "hello", "voice_ready": VOICE_READY, "model": MODEL, "direct": DIRECT_TOOLS})
    demo.push_state()
    try:
        while True:
            msg = await websocket.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes"):
                if live["queue"]:
                    live["queue"].send_realtime(types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
                continue
            data = json.loads(msg.get("text") or "{}")
            kind = data.get("type")
            if kind == "start":
                if not VOICE_READY:
                    outbox.put_nowait({"type": "error", "message": "Voice is not set up on this server."})
                elif not live["task"]:
                    live["queue"] = LiveRequestQueue()
                    live["task"] = asyncio.create_task(run_live())
                    outbox.put_nowait({"type": "voice", "on": True})
            elif kind == "stop":
                await stop_live()
            elif kind == "text":
                if not say(str(data.get("text", ""))[:500]):
                    outbox.put_nowait({"type": "error", "message": "Tap Start first, then speak or type."})
            elif kind == "do":  # buttons on cards
                action = str(data.get("do", ""))
                if action in ("confirm", "cancel"):
                    if not say("Confirm." if action == "confirm" else "Cancel that entry."):
                        demo.confirm_update(by_button=True) if action == "confirm" else demo.cancel_update()
                elif action.startswith(("approve:", "reject:")):
                    verb, _, num = action.partition(":")
                    demo.decide(int(num), verb == "approve")
            elif kind == "reset":
                await stop_live()
                demo = DemoSession(emit=outbox.put_nowait)
                SESSIONS[sid] = demo
                outbox.put_nowait({"type": "reset"})
                demo.push_state()
            elif kind == "direct" and DIRECT_TOOLS:
                fn = getattr(demo, str(data.get("tool")), None)
                if fn and not str(data.get("tool")).startswith("_"):
                    outbox.put_nowait({"type": "tool", "name": data["tool"], "args": json.dumps(data.get("args", {}))})
                    outbox.put_nowait({"type": "direct_result", "result": fn(**data.get("args", {}))})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        await stop_live()
        sender.cancel()
        SESSIONS.pop(sid, None)
