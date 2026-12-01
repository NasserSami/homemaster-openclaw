# HomeMaster Voice Satellite

ESP32-S3 voice assistant that talks directly to Claude (HomeMaster) — no cloud, no HA voice pipeline.

## Architecture

```
ESP32 mic → wake word → Wyoming protocol
     ↓
Beelink (<server-ip>:10700)
     ↓
faster-whisper STT → Claude claude-sonnet-4-6 → Piper TTS
     ↓
ESP32 speaker
```

Claude has access to Home Assistant and general knowledge — one brain for everything.

## Hardware

| Part | GPIO |
|------|------|
| INMP441 SD (mic data) | 4 |
| INMP441 WS (mic word select) | 7 |
| INMP441 SCK (mic clock) | 6 |
| MAX98357A DIN (amp data) | 8 |
| MAX98357A BCLK (amp clock) | 10 |
| MAX98357A LRC (amp word select) | 9 |
| WS2812B LED ring | 21 |
| KY-040 CLK (encoder) | 16 |
| KY-040 DT (encoder) | 18 |
| Encoder centre button | 0 |
| Mute switch | 20 |

## Setup

### 1. Beelink server
```bash
cd esp32-voice/
chmod +x install.sh
export ANTHROPIC_API_KEY=sk-ant-...
export HA_TOKEN=your_ha_token
./install.sh
sudo systemctl start homemaster-voice
```

### 2. ESPHome firmware
1. Install ESPHome: `pip install esphome`
2. Edit `secrets.yaml` with your WiFi credentials
3. Generate API key: `python3 -c "import secrets,base64; print(base64.b64encode(secrets.token_bytes(32)).decode())"`
4. Add Wyoming server to `esp32_voice.yaml` voice_assistant section: `<server-ip>:10700`
5. Flash: `esphome run esp32_voice.yaml`

### 3. Wake word
Say **"Hey Jarvis"** — LED ring spins cyan while listening, orange while thinking, green while speaking.

## LED States

| Color | Meaning |
|-------|---------|
| Blue pulse | Idle, waiting for wake word |
| Cyan spin | Listening |
| Orange pulse | Processing (thinking) |
| Green solid | Speaking |
| Red pulse | Error |
| Red solid | Muted |

## Voice commands (examples)

- "Hey Jarvis, turn off the kitchen lights"
- "Hey Jarvis, what's the weather tomorrow?"
- "Hey Jarvis, is the front door locked?"
- "Hey Jarvis, set a reminder for 3pm"
- "Hey Jarvis, what's on my calendar today?"
