# Quota Dashboard

[![CI](https://github.com/YIQIULiam/quota-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/YIQIULiam/quota-dashboard/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/YIQIULiam/quota-dashboard?color=2563eb)](https://github.com/YIQIULiam/quota-dashboard/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-slate.svg)](LICENSE)
[![Platform: Windows 11 x64](https://img.shields.io/badge/Platform-Windows_11_x64-0078d4)](https://github.com/YIQIULiam/quota-dashboard/releases)

[简体中文](README.md) | English

A compact Windows 11 desktop floating widget for tracking quotas and usage across **Antigravity, Codex, WorkBuddy, OpenCode, and Qoder**, paired with an optional real-time system status strip (CPU, RAM, NVIDIA GPU via NVML, network throughput, and proxy latency).

When collapsed, it occupies just a **34 px translucent acrylic capsule** showing the tightest remaining quota bar for each tool. Click to expand into detailed weekly / 5-hour windows, reset countdowns, token counts, and credit balances. Three short dashes indicate that only an absolute count is available.

![Collapsed 34px capsule mode](docs/capsule.png)

![Expanded dashboard view (demo data)](docs/dashboard.png)

*All screenshots use built-in demo figures. Shorter bars mean less remaining quota. Green means above 30%, amber means above 10% through 30%, and red means 10% or less.*

## Quick Start

Upgrading from v1.0.0? Quit the old app from the tray, extract the entire v1.1.0 or later package, and start the new app. Existing settings carry over. OpenCode and Qoder are enabled by default. If you use automatic startup and move the app, enable it again from the new location.

**Option 1 — Portable Windows Build (No Python Required)**

1. Download the latest `QuotaDashboard-v*-windows-x64.zip` from [**GitHub Releases**](https://github.com/YIQIULiam/quota-dashboard/releases) and extract the entire `QuotaDashboard` folder (keep `QuotaDashboard.exe` alongside `_internal`).
2. Double-click **`QuotaDashboard.exe`**. Click the capsule to expand, click the top-right gear icon to pick data sources (or select **Demo Data** to preview), and press **Ctrl + Shift + Q** anytime to hide or summon the widget.

**Option 2 — Run from Source**

Requires 64-bit Python 3.12 on Windows 11 x64:

```powershell
.\run.cmd
```

First launch creates a local `.venv`, installs pinned dependencies (`PySide6-Essentials`, `psutil`, `PyYAML`), and launches via `pythonw.exe` without requiring administrator privileges.

## Supported Data Sources & Privacy Design

| Tool | Recommended Adapter | How It Reads Quotas |
| --- | --- | --- |
| **Antigravity** | Antigravity Auto-Detect | Invokes the signed official Google `agy.exe` CLI (verifies `Google LLC` Authenticode signature first) to read **Gemini** and **Claude & GPT** weekly + 5-hour windows—never scrapes client cookies or tokens. |
| **Codex** | Codex Local Sessions | Parses `rate_limits` from the tail (2 MiB) of up to 20 recent `.jsonl` session logs under `%CODEX_HOME%\sessions` or `%USERPROFILE%\.codex\sessions` locally. |
| **WorkBuddy** | WorkBuddy Silent Refresh | Queries an optional user-configured HTTPS JSON endpoint (DPAPI-encrypted) or passively reads visible credit controls / per-account DPAPI-encrypted snapshots without simulating clicks or exporting login tokens. |
| **OpenCode** | OpenCode Local Usage | Reads input and output tokens for the most recent active day from `opencode.db` in read-only mode. For [OpenCode Go](https://opencode.ai/docs/console/go/#usage), select Custom API, use the Go address shortcut, and enter your Go key for 5-hour, weekly, and monthly remaining quotas. |
| **Qoder** | Qoder CLI | Verifies the CLI signature and uses the signed-in [Qoder CLI](https://docs.qoder.com/zh/cli/sdk/cost-usage) to query credits online. Plan expiry, add-ons, and organization allowances are shown separately. |

Upgrading preserves existing settings. OpenCode and Qoder share the row below WorkBuddy when each has a single reading. Use the mouse wheel or `Page Up` and `Page Down` to scroll through longer lists on smaller screens.

Every card can also read from **Demo Data**, a **Local UTF-8 JSON File** (see [`examples/usage.json`](examples/usage.json)), or a **Custom HTTPS / Loopback JSON API**:

```json
{"used": 930, "total": 1000, "unit": "credits", "reset_at": "2030-01-01T00:00:00+08:00"}
```

![Settings panel (demo state)](docs/settings.png)

### Privacy & Local Security Highlights

- **No telemetry or session uploads:** Local session logs, hardware metrics, and settings stay strictly on your machine under `%LOCALAPPDATA%\QuotaDashboard\`.
- **Windows DPAPI encryption:** Custom API URLs and Bearer keys are bound together and encrypted with the current Windows user's DPAPI; changing a saved URL automatically clears its stored key.
- **Native raster Qt rendering:** Built on `PySide6-Essentials` QPainter + Windows 11 DWM backdrop blur (`DWMWA_USE_HOSTBACKDROPBRUSH`)—no embedded browser engine or local web server.
- **Optional System Status Strip:** Samples CPU, RAM, NVIDIA GPU (NVML), and local Clash/Mihomo `/traffic` (verifying loopback peer process / named pipe ownership before using any local controller secret) **only while expanded**, and pauses collection when collapsed or hidden. Turning off the status strip also disables the once-per-minute unauthenticated HTTPS latency `HEAD` probe to `api.openai.com/v1/models`.

## Controls

| Gesture / Key | Action |
| --- | --- |
| **Click capsule / card background** | Expand or collapse (automatically avoids screen edges) |
| **Drag non-button area** | Reposition widget and persist screen coordinates |
| **Hover capsule icon / card / status strip** | Inspect source details, exact reset timestamps, VRAM/GPU temperature, or up/down throughput |
| **Click Refresh or press `F5`** | Refresh all five sources immediately (every 5 minutes by default, configurable from 1 to 1,440 minutes) |
| **`Ctrl + Shift + Q` or tray click** | Show or hide the floating widget |
| **`Esc`** | Collapse expanded view, hide capsule, or cancel settings |

## Testing & Packaging

```powershell
.\run.cmd --setup-only
.\.venv\Scripts\python.exe -m unittest discover -v
.\build.cmd
```

`build.cmd` generates the application `.ico` and packages a standalone `dist\QuotaDashboard\QuotaDashboard.exe` directory via [`scripts/QuotaDashboard.spec`](scripts/QuotaDashboard.spec).

## License

Original source code is licensed under the [MIT License](LICENSE). Third-party libraries and product trademarks belong to their respective owners.
