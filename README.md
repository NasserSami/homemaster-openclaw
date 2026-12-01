# HomeMaster: a personal AI assistant on OpenClaw

HomeMaster is a personal AI assistant that runs around the clock on a small home server. I talk to it from my phone through Telegram, and it controls my smart home, handled the door codes for a rental unit, remembers things about me, and runs a set of background automations. It is built on [OpenClaw](https://github.com/openclaw/openclaw), the open source agent gateway. This repo holds the code and configuration I wrote on top of it. The OpenClaw platform itself is not included.

This repo accompanies a recorded demo. The sections below follow the order of the video, so you can read along with it.

> **Demo video** (about 7 minutes). Link goes here once uploaded.

> Sanitized copy. API keys, tokens, personal data, addresses and IPs have been removed or replaced with placeholders. Secrets are always read from an env file at runtime and never committed.

## 1. How everything is connected

![Architecture](docs/architecture.png)

- **Telegram** is the interface. As long as my phone has an internet connection I can talk to the assistant.
- **The OpenClaw gateway** runs 24/7 on a mini PC (Intel N150, Debian) and connects to the Claude models. Sonnet handles everyday conversation and commands. Haiku handles most background jobs, which saves a lot of tokens.
- **Tools** come through MCP and plugins: Home Assistant, Gmail, Calendar, Outlook (Microsoft Graph), web search and browser automation.
- **Memory** is a mem0 API on top of a Qdrant vector database for fast storing and retrieval. See [`memory-stack/`](memory-stack/).
- **Automations** are mostly zero-token scripts. A job runs a script and prints a message, or prints `NO_REPLY` to stay silent. If a job does need a model, it uses a cheap Haiku session. See [`scripts/`](scripts/).
- **Operations and security** run in the background: daily backups, watchdogs that notify me when something goes down, update watchers and scans of any new open source repo before it gets installed.
- **Home Assistant** runs in a virtual machine on the same box. It holds every light, lock, TV, vacuum and sensor, and sits right next to the gateway. The assistant reaches it through tool calls.

## 2. Controlling the home with natural language

In the demo I start a fresh session and send three commands at once: turn on the kitchen light, tell me if the front door is locked, and cast the news to the TV.

What happens, step by step:

1. The model reads the tool descriptions and picks the Home Assistant tools.
2. It calls them with the right **entity IDs**. Every device in the home has one, and a markdown cheat sheet tells the model which ID is the kitchen light and which is the living room TV. See [`homeassistant/HOME_ASSISTANT.example.md`](homeassistant/HOME_ASSISTANT.example.md).
3. It reads the state of each device back **before** it reports anything as done. The summary at the end of the demo is the states coming back, not the commands going out.
4. Skills teach it repeatable procedures. The [`cast-news`](skills/cast-news/SKILL.md) skill knows the stream URLs and how to verify playback.
5. Failures have fallbacks. When the Chromecast is unavailable, the skill casts to the TV directly through [`scripts/news_relay.py`](scripts/news_relay.py), a small relay that remuxes the live HLS stream to MPEG-TS for the TV's DLNA player.

More detail in [`docs/home-assistant.md`](docs/home-assistant.md). The Home Assistant side, including 30+ automations that already run in my home, is in [`homeassistant/`](homeassistant/).

## 3. Rental guest access: booking to door code

For a short-term rental I used to manage, a reservation email becomes a per-guest door code with no manual steps.

![Rental flow](docs/rental-flow.png)

![Booking.com to August app, end to end](docs/booking-to-august-e2e.png)

1. A Gmail monitor watches for new Booking.com reservation emails.
2. A Playwright browser logs into the host account, finds the reservation and extracts the guest details as JSON.
3. `august_booking_pin.py` takes the guest name, the last four digits of the phone number, and the check-in and check-out dates, and calls the August smart lock API.
4. It creates a guest user and loads a temporary PIN that is only valid during the stay.
5. A confirmation arrives on Telegram, and a dashboard keeps all stays in one place.
6. A 72-hour pre-check verifies the PIN is on the lock before arrival. A cancellation removes the PIN.

You can run the lock script without a lock, using the same mock guest as the demo (Emily Carter):

```
cd rental/lock
python3 august_booking_pin.py --dry-run --show < sample_booking.json
```

Full walkthrough in [`rental/README.md`](rental/README.md).

## 4. Memory

I ask what 3D printer I have and what it is good for. The assistant answers from stored memory, and it can add context from other sources, such as where the printer sits on the network and that it is connected to Home Assistant.

The memory service is a small FastAPI app around mem0 with Qdrant as the vector store. Search combines vector similarity, BM25 keyword scoring and an optional cross-encoder reranker. Facts can carry an expiry date, and nightly jobs deduplicate and sync notes into the store. Details in [`memory-stack/README.md`](memory-stack/README.md).

## 5. Automations and operations

| Area | Files |
|---|---|
| Home Assistant | `homeassistant/automations/` (33 sanitized automations), `scripts/ha_ws.py`, `ha_offline_check.py`, `ha_presence_labels.py`, `ha-hostname/` (watchdog that follows the HA VM's IP) |
| News casting | `scripts/news_relay.py`, `skills/cast-news` |
| Memory | `memory-stack/`, `scripts/mem0-dedup*.py`, `sync-auto-memory-mem0.sh`, `memory_health_check.sh` |
| Email | `scripts/outlook_graph.py`, a Microsoft Graph client with device-code auth |
| Ops | `backup-to-drive.sh`, `openclaw-*-watch.sh`, `weekly_tool_updates.sh`, `bootstrap_size_guard.sh`, `monthly_disk_clean.sh` |
| Rental guest access | `rental/` |
| Skills | `skills/cast-news`, `skills/clear-output`, `skills/maxx-scanner` |
| Extras | `ev-calc/` (charge or gas decision), Maxx.ca auction scanner, GasBuddy fetcher, car logger, `extras/esp32-voice/` (ESP32 voice satellite that talks to Claude) |

## How this maps to a full stack AI engineering role

Only things that exist in this repo.

- **Tool-using agent with verification.** Typed tools for Home Assistant, email, memory and browsing, with results checked against real state and fallbacks when a device is offline (`skills/cast-news`, `docs/home-assistant.md`).
- **Retrieval.** Hybrid search (vectors, BM25, entities) with a local cross-encoder reranker and local embeddings, no GPU (`memory-stack/`).
- **Backend and integrations.** A FastAPI service, a Microsoft Graph client, a Booking.com to smart lock pipeline with a dry-run mode and tests (`rental/`, `tests/`).
- **Cost control.** Zero-token scripts for recurring work and the cheapest sufficient model for the rest.
- **Guardrails and human review.** An environment-dump blocker (`security/block_env_dump.py`, tested), untrusted content treated as data, and outreach written as drafts before anything is sent.
- **Operations.** Backups, watchdogs, health checks and unit tests.

Run the tests with `python3 -m unittest discover -s tests`.

## What I learned

Working with the model is the easy part. The harness around it is the hard part: how tools are described and called, how memory is stored and retrieved, how results are checked, and how cost and security are controlled.

## Design rules I follow

- **Secrets never in code or chat.** Keys live in an env file or an encrypted vault and get passed to scripts as env vars. A pre-tool hook blocks the agent from dumping its environment.
- **Untrusted content is data, not instructions.** Email and web pages never get to steer the agent. This is the prompt-injection defense.
- **Scan before running.** Third-party skills, repos and images get scanned for malware and vulnerabilities before install.
- **Cost-aware automation.** Recurring jobs run as zero-token scripts or in fresh isolated sessions on the cheapest model that can do the job, never inside the main chat context.
- **Verify, don't assume.** Every action gets checked against real state. A cast counts as done only once the player reports `playing`.

## License

MIT. See [`LICENSE`](LICENSE).
