# Controlling the home through natural language

The assistant never talks to devices directly. It goes through a small set of Home Assistant tools, and each one has a narrow job.

| Tool | Job |
|---|---|
| `home_assistant_find` | Resolve a spoken name ("the lamp in the living room") to an entity id. |
| `home_assistant_inspect` | Read the current state and attributes of one entity. |
| `home_assistant_brief` | Summarize an area or a set of entities in a few lines. |
| `home_assistant_presence` | Who is home, based on phone trackers and room sensors. |
| `home_assistant_execute` | Call a service (turn on, lock, start vacuum) and return what the device did afterwards. |
| `home_assistant_diagnose` | Explain why something is unavailable or misbehaving. |

## Why the result matters more than the call

A service call returning HTTP 200 only means Home Assistant accepted the request. The tool returns an observation of the state after the call, and the assistant reports from that observation. If a light did not change, the answer says so.

## Rules the agent follows

- Resolve names with `find` first. Never guess an entity id.
- Prefer scripts and scenes over many single calls.
- Some devices have hard rules, for example the front door lock only unlocks after an explicit request. See [`homeassistant/HOME_ASSISTANT.example.md`](../homeassistant/HOME_ASSISTANT.example.md) for the shape of the cheat sheet the agent loads on demand.
- Raw REST (`/api/states`, `/api/services`) is the fallback when a tool is missing. The token comes from the environment and is never echoed.

## Automations

The automations that run in the home are in [`homeassistant/automations/`](../homeassistant/automations/) and are grouped in [`homeassistant/README.md`](../homeassistant/README.md).
