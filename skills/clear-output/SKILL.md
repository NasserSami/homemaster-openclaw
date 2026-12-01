---
name: clear-output
description: "Use when Sami says /ste, /diagram, /html, /explainer, 'explain in STE', 'make a diagram/page/explainer of X'. Produces clearer AI output in 4 formats: ASD-STE-100 prose, diagram, HTML page, narrated explainer video."
---

# clear-output

Four output modes from @felixreedai's reel (four prompting tricks credited to Andrej Karpathy). Pick the mode from the command; if none is given, use `/ste`.

## Commands

- `/ste <topic>`: explain in ASD-STE-100 at ~80%
- `/diagram <topic>`: explain as a diagram
- `/html <idea>`: build a working single-file web page
- `/explainer <topic>`: build a 3Blue1Brown-style animated explainer video

## /ste — controlled-language explanation

Write the answer following ASD-STE-100 (Simplified Technical English, the aerospace maintenance-manual spec) about 80% of the way:
- Short sentences: max ~20 words for descriptions, ~15 for steps.
- One idea per sentence. Active voice. Present tense.
- One word = one meaning; use the same term every time.
- Steps as numbered imperatives ("Open the valve.").
- Relax the remaining ~20%: allow natural connectors and a little warmth so it does not read robotic.

Done when every paragraph passes a skim and no sentence needs re-reading.

## /diagram — visual explanation

1. Choose the form: flowchart (process), sequence (interactions), architecture/boxes (systems), mind map (concepts).
2. Telegram: render to PNG (write Mermaid, render with `npx -y @mermaid-js/mermaid-cli -i in.mmd -o out.png`, or use the `diagram-maker` skill for SVG/Excalidraw), then attach with `MEDIA:<path>`. CLI: Mermaid source is fine.
3. Add a 1–3 line caption in STE style.

Done when the image renders and is attached.

## /html — working web page

1. Build one self-contained `index.html` (inline CSS/JS, no build step) under `~/.openclaw/workspace/artifacts/<slug>/`.
2. Make it interactive: sliders/inputs, live recompute, light animation. Example: SIP calculator with year-by-year compounding table and chart.
3. Serve it: `portal` action=open, then `python3 -m http.server $PORT` in that dir (background). Send the URL. Also offer the file as `MEDIA:`.

Done when the page loads through the portal without console errors.

## /explainer — narrated explainer video

1. Write a short STE-style script (60–120 s), split into 4–8 scenes.
2. Animate with Manim (3Blue1Brown's library), installed via `uv tool install --python 3.12 manim` (needs system pkgs `libcairo2-dev libpango1.0-dev pkg-config`). One Scene per script section; render `manim -qm`.
3. Narration (free, local): `piper -m ~/.local/share/piper/en_US-lessac-medium.onnx -f voice.wav < script.txt`. ElevenLabs only if Sami adds `ELEVENLABS_API_KEY` to the vault.
4. Mux with ffmpeg (`-i video.mp4 -i voice.mp3 -c:v copy -af apad -c:a aac -shortest out.mp4`) and send as `MEDIA:`.

Done when the final mp4 plays with audio in sync. Expect 5–15 min; send a progress note.

## Note
The reel claims Karpathy "trains Claude at Anthropic" — unverified, don't repeat it as fact.
