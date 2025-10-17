# Codex Bridge: Live Geometry Nodes Collaborator

Codex Bridge lets you collaborate with a Codex assistant to edit Geometry Nodes in a running Blender session. This repository contains both the Blender add-on and a CLI helper that exchanges node-operation plans with Codex.

---

## Requirements
- Blender 3.3+ (tested with 4.0–4.1)
- Python 3.8+ (system Python is enough; no extra packages required)
- Codex CLI (`pip install openai-codex` or equivalent) configured with access to a Codex-enabled account

---

## Repository Layout
- `bridge_addon.py` — Blender add-on that watches `watch/inbox/ops.json`, applies Geometry Nodes operations, writes results and snapshots.
- `tools/codex_change.py` — CLI helper that calls Codex, validates the JSON plan, and writes `ops.json`.
- `prompts/` — System and wrapper prompts used by the CLI.
- `watch/`
  - `inbox/` — where pending `ops.json` files go
  - `results/` — contains `report.json`, `gn_snapshot.json`, `last_view.png`
  - `ref/` — drop reference images for Codex to consider

---

## Installation

### 1. Clone and prepare
```bash
git clone https://github.com/your-org/codex-bridge.git
cd codex-bridge
```
Make sure the `codex` command runs inside this directory (`codex --help` should work).

### 2. Install the Blender add-on
1. Open Blender.
2. Go to **Edit → Preferences → Add-ons → Install…**, choose `bridge_addon.py` from the cloned repo, then enable “Codex Bridge”.
3. In the 3D Viewport, open the right-hand sidebar (`N` key) and select the **Codex Bridge** tab.
4. Set **Watch Folder** to the absolute path of this repo’s `watch` directory.
5. Optional toggles:
   - **Auto Apply** — polls `ops.json` every `Poll Seconds` (default 1.0) and applies automatically.
   - **Screenshot After Apply** — captures `watch/results/last_view.png` after each apply.

---

## Working With Codex
1. Start a Codex session (like this one) in the repository root so the assistant can access `prompts/`, `tools/`, and `watch/`.
2. Discuss geometry changes in natural language. Once a plan is finalized, you have two options:
   - Let the assistant write to `watch/inbox/ops.json` directly.
   - Run `python tools/codex_change.py "describe your geometry nodes change"` yourself. The script reads prompts, attaches any images in `watch/ref/`, calls Codex, validates the JSON response, and writes the ops file.
3. When Auto Apply is enabled, the add-on consumes `ops.json`, applies the operations, refreshes the viewport, and produces:
   - `watch/results/report.json` — per-operation status plus screenshot info.
   - `watch/results/gn_snapshot.json` — full node layout, including sockets and links.
   - `watch/results/last_view.png` — optional viewport screenshot if enabled.
4. To review or share reference imagery, place PNG/JPG/JPEG/WebP files in `watch/ref/` before invoking Codex.

---

## Manual Controls in Blender
- **Apply Pending ops.json** — run the apply cycle once when Auto Apply is off.
- **Write GN Snapshot** — dump `gn_snapshot.json` for the active object’s first Geometry Nodes modifier without applying ops (use after manual node edits).

---

## Notes and Tips
- `watch/inbox/ops.json` is deleted after each apply; check `report.json` for results and errors.
- Keep the target object selected if the plan omits `target_object`; otherwise name it explicitly (`BézierCurve.003`, etc.).
- Screenshot capture fails if no 3D View is visible; the add-on records the failure message in `report.json`.
- `gn_snapshot.json` keeps Codex aware of your node graph between requests; you can inspect it yourself for a serialized view of the current setup.
