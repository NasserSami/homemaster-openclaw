#!/usr/bin/env python3
"""
HomeMaster Voice Pipeline Server
Runs on Beelink (<server-ip>), listens for Wyoming protocol connections from ESP32.

Pipeline: ESP32 audio → Whisper STT → Claude (HomeMaster) → Piper TTS → ESP32 speaker

Usage: python3 voice_server.py
"""

import asyncio
import io
import json
import logging
import os
import tempfile
import wave
from pathlib import Path

import anthropic
import numpy as np
import requests
from faster_whisper import WhisperModel
from wyoming.audio import AudioChunk, AudioChunkConverter, AudioStart, AudioStop
from wyoming.event import Event
from wyoming.info import AsrModel, AsrProgram, Attribution, Info, TtsProgram, TtsVoice
from wyoming.server import AsyncServer, AsyncEventHandler
from wyoming.asr import Transcribe, Transcript
from wyoming.tts import Synthesize, SynthesizeVoice
from wyoming.pipeline import RunPipeline, PipelineStage

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

# ─── Config ──────────────────────────────────────────────────────
HOST = "0.0.0.0"
PORT = 10700
WHISPER_MODEL = "small.en"        # or "medium.en" for better accuracy (slower)
PIPER_MODEL = "en_US-lessac-medium"
HA_URL = "http://ha:8123"
HA_TOKEN = os.environ.get("HA_TOKEN", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")

SYSTEM_PROMPT = """You are HomeMaster, a personal AI voice assistant for the owner in their home.
You have full access to his smart home via Home Assistant and answer general questions too.

Home Assistant is at http://ha:8123. Use the HA REST API when needed.

Rules:
- Keep voice responses SHORT and natural. 1-3 sentences max. No markdown, no bullet points.
- For home control: call HA directly and confirm what you did.
- For questions: answer directly, conversationally.
- You are speaking out loud — write as if you're talking, not typing.
- If you need to control a device, use the ha_control tool.
"""

# ─── Whisper (lazy loaded) ────────────────────────────────────────
_whisper: WhisperModel | None = None

def get_whisper() -> WhisperModel:
    global _whisper
    if _whisper is None:
        log.info(f"Loading Whisper model: {WHISPER_MODEL}")
        _whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
        log.info("Whisper ready")
    return _whisper

# ─── Claude client ───────────────────────────────────────────────
_claude = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

# Per-session conversation history (keyed by client addr)
_conversations: dict[str, list[dict]] = {}

HA_CONTROL_TOOL = {
    "name": "ha_control",
    "description": "Control a Home Assistant device or query its state.",
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["turn_on", "turn_off", "toggle", "get_state"],
                "description": "Action to perform"
            },
            "entity_id": {
                "type": "string",
                "description": "HA entity ID e.g. light.kitchen, switch.fan"
            }
        },
        "required": ["action", "entity_id"]
    }
}

def ha_call(action: str, entity_id: str) -> str:
    headers = {
        "Authorization": f"Bearer {HA_TOKEN}",
        "Content-Type": "application/json"
    }
    if action == "get_state":
        r = requests.get(f"{HA_URL}/api/states/{entity_id}", headers=headers, timeout=5)
        r.raise_for_status()
        state = r.json()
        return f"{entity_id} is {state['state']}"
    else:
        domain = entity_id.split(".")[0]
        r = requests.post(
            f"{HA_URL}/api/services/{domain}/{action}",
            headers=headers,
            json={"entity_id": entity_id},
            timeout=5
        )
        r.raise_for_status()
        return f"Done — {entity_id} {action.replace('_', ' ')}"

def ask_claude(session_id: str, text: str) -> str:
    history = _conversations.setdefault(session_id, [])
    history.append({"role": "user", "content": text})

    # Keep last 10 turns to avoid token bloat
    if len(history) > 20:
        history[:] = history[-20:]

    messages = history.copy()

    while True:
        response = _claude.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=512,
            system=SYSTEM_PROMPT,
            tools=[HA_CONTROL_TOOL],
            messages=messages
        )

        if response.stop_reason == "tool_use":
            # Handle tool calls
            tool_results = []
            assistant_content = response.content

            for block in response.content:
                if block.type == "tool_use":
                    log.info(f"Tool call: {block.name}({block.input})")
                    try:
                        result = ha_call(block.input["action"], block.input["entity_id"])
                    except Exception as e:
                        result = f"Error: {e}"
                    log.info(f"Tool result: {result}")
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result
                    })

            messages.append({"role": "assistant", "content": assistant_content})
            messages.append({"role": "user", "content": tool_results})
        else:
            # Final text response
            reply = ""
            for block in response.content:
                if hasattr(block, "text"):
                    reply += block.text
            reply = reply.strip()
            history.append({"role": "assistant", "content": reply})
            return reply

# ─── Piper TTS ───────────────────────────────────────────────────
_piper_process = None

async def synthesize_speech(text: str) -> bytes:
    """Run piper TTS, return raw WAV bytes."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        out_path = f.name

    try:
        proc = await asyncio.create_subprocess_exec(
            "piper",
            "--model", PIPER_MODEL,
            "--output_file", out_path,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL
        )
        await proc.communicate(input=text.encode())

        with open(out_path, "rb") as f:
            return f.read()
    finally:
        Path(out_path).unlink(missing_ok=True)

# ─── Wyoming Event Handler ────────────────────────────────────────
class VoiceHandler(AsyncEventHandler):
    def __init__(self, reader, writer):
        super().__init__(reader, writer)
        self.client_addr = writer.get_extra_info("peername", ("unknown", 0))
        self.session_id = f"{self.client_addr[0]}:{self.client_addr[1]}"
        self._audio_buffer: list[bytes] = []
        self._sample_rate = 16000
        self._sample_width = 2
        self._channels = 1
        log.info(f"Client connected: {self.session_id}")

    async def handle_event(self, event: Event) -> bool:
        if AudioStart.is_type(event.type):
            audio_start = AudioStart.from_event(event)
            self._sample_rate = audio_start.rate
            self._sample_width = audio_start.width
            self._channels = audio_start.channels
            self._audio_buffer = []
            log.info(f"Audio stream started ({self._sample_rate}Hz)")

        elif AudioChunk.is_type(event.type):
            chunk = AudioChunk.from_event(event)
            self._audio_buffer.append(chunk.audio)

        elif AudioStop.is_type(event.type):
            log.info("Audio stream ended — processing...")
            await self._process_audio()

        elif RunPipeline.is_type(event.type):
            # ESPHome sends this to start a pipeline session
            log.info("Pipeline start requested")

        return True

    async def _process_audio(self):
        if not self._audio_buffer:
            log.warning("Empty audio buffer, skipping")
            return

        # Combine all audio chunks
        raw_audio = b"".join(self._audio_buffer)

        # Write to temp WAV for Whisper
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            wav_path = f.name
            with wave.open(f, "wb") as wf:
                wf.setnchannels(self._channels)
                wf.setsampwidth(self._sample_width)
                wf.setframerate(self._sample_rate)
                wf.writeframes(raw_audio)

        try:
            # STT
            log.info("Running Whisper STT...")
            whisper = get_whisper()
            segments, _ = whisper.transcribe(wav_path, beam_size=5, language="en")
            transcript = " ".join(s.text.strip() for s in segments).strip()
            log.info(f"Transcript: {transcript!r}")

            if not transcript:
                log.warning("Empty transcript, skipping")
                return

            # Send transcript back so ESP32 can show it (optional)
            await self.write_event(Transcript(text=transcript).event())

            # LLM
            log.info("Asking Claude...")
            reply = await asyncio.get_event_loop().run_in_executor(
                None, ask_claude, self.session_id, transcript
            )
            log.info(f"Claude reply: {reply!r}")

            # TTS
            log.info("Synthesizing speech...")
            wav_bytes = await synthesize_speech(reply)

            # Stream audio back to ESP32
            with wave.open(io.BytesIO(wav_bytes)) as wf:
                rate = wf.getframerate()
                width = wf.getsampwidth()
                channels = wf.getnchannels()
                audio_data = wf.readframes(wf.getnframes())

            await self.write_event(
                AudioStart(rate=rate, width=width, channels=channels).event()
            )

            # Send in 512ms chunks
            chunk_size = rate * width * channels // 2
            for i in range(0, len(audio_data), chunk_size):
                chunk = audio_data[i:i + chunk_size]
                await self.write_event(
                    AudioChunk(rate=rate, width=width, channels=channels, audio=chunk).event()
                )

            await self.write_event(AudioStop().event())
            log.info("Response sent to ESP32")

        except Exception as e:
            log.error(f"Pipeline error: {e}", exc_info=True)
        finally:
            Path(wav_path).unlink(missing_ok=True)

# ─── Server entry point ───────────────────────────────────────────
async def main():
    log.info(f"HomeMaster Voice Server starting on {HOST}:{PORT}")
    log.info(f"Whisper model: {WHISPER_MODEL}")
    log.info(f"HA: {HA_URL}")

    if not ANTHROPIC_API_KEY:
        log.error("ANTHROPIC_API_KEY not set!")
        return
    if not HA_TOKEN:
        log.warning("HA_TOKEN not set — home control won't work")

    # Pre-load Whisper at startup
    get_whisper()

    server = AsyncServer.from_uri(f"tcp://{HOST}:{PORT}")
    log.info(f"Listening for ESP32 connections on port {PORT}...")
    await server.run(VoiceHandler)

if __name__ == "__main__":
    asyncio.run(main())
