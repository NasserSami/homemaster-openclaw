# Home Assistant

Everything here is exported from a running Home Assistant and sanitized. Names, addresses and coordinates are removed. Entity ids stay, so the logic is readable.

## Automations (`automations/`)

**Lighting and presence**
- `motion-lighting-kitchen`, `motion-lighting-kitchen-dining-off`, `motion-lighting-dining-living-room`, `motion-lighting-hallway`: presence sensors turn lights on only when room lux is under a threshold, and off after a timeout.
- `living-room-lamp-*` (four files): low-light on, off when daylight returns, detect a manual off so the automation stops fighting the person, clear the override when the room is empty.
- `morning-re-enable-presence-lighting-06-00`: re-enables presence lighting each morning after it was paused.
- `front-door-unlock-turn-on-lights`: lights follow the door lock.

**Media**
- `ps5-on-*`, `ps5-off-turn-off-tv`, `tv-on-turn-off-living-room-lamp-backlight`: console and TV choreography.
- `webhook-cast-citynews-to-chromecast`, `webhook-stop-chromecast-cast`: webhook endpoints the assistant calls to cast a news stream.

**Cleaning**
- `start-vacuum-when-going-to-sleep`, `ad-hoc-mop-after-roomba`, `ecovacs-resume-after-tangled-brush-error`, `bin-full-alert-domestique`.

**3D printer**
- `x1c-printing-light`, `x1c-door-open-light`, `x1c-print-completion-alert`, `ams-desiccant-alert`.

**Climate**
- `hallway-thermostat-turn-on-when-below-20-c`, `pre-heat-when-the-owner-is-heading-home`.

**System**
- `low-battery-alert-all-devices-auto-discover`, `battery-status-refresh`, `notify-on-new-ha-repair-issue`, `auto-install-ha-updates`, `restart-ha-for-pending-updates-3-5-am`, `bedtime-late-night-no-presence-wireless-charging`, `system-notify-if-ai-suggester-disconnects`.

## Config (`config/`)

Template sensors and a dashboard card used by the automations.

## Cheat sheet

[`HOME_ASSISTANT.example.md`](HOME_ASSISTANT.example.md) shows the format the agent loads before touching any entity.
