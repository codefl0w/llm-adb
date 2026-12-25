<div align="center">

<img src="assets/logo.svg" alt="llm-adb logo" width="160" height="160">

# llm-adb

**Token-efficient ADB wrapper for LLM agents - built for near-humanless app development and the "Phone-as-the-API" era.**

<p>
  <img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-FF8FF5?style=flat-square&labelColor=0f1620&logo=python&logoColor=white">
  <img alt="Android 7 to 17" src="https://img.shields.io/badge/android-7%20to%2017-FF8FF5?style=flat-square&labelColor=0f1620&logo=android&logoColor=white">
  <img alt="Requires adb" src="https://img.shields.io/badge/requires-adb-FF8FF5?style=flat-square&labelColor=0f1620">
  <img alt="Built for LLM agents" src="https://img.shields.io/badge/built%20for-LLM%20agents-FF8FF5?style=flat-square&labelColor=0f1620">
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/github/license/codefl0w/llm-adb?style=flat-square&labelColor=0f1620&color=FF8FF5"></a>
  <a href="https://github.com/codefl0w/llm-adb/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/codefl0w/llm-adb?style=flat-square&labelColor=0f1620&color=FF8FF5"></a>
 <img alt="Version" src="https://img.shields.io/github/v/tag/codefl0w/llm-adb?style=flat-square&include_prereleases&label=version&labelColor=0f1620&color=FF8FF5">
</p>

<p>
  <a href="#why-llm-adb">Why</a> &nbsp;·&nbsp;
  <a href="#what-you-can-do-with-llm-adb">Use cases</a> &nbsp;·&nbsp;
  <a href="#performance--benchmark-results">Benchmarks</a> &nbsp;·&nbsp;
  <a href="#installation">Install</a> &nbsp;·&nbsp;
  <a href="#quick-start-for-llm-agents">Quick start</a> &nbsp;·&nbsp;
  <a href="#command-reference">Commands</a> &nbsp;·&nbsp;
  <a href="#structured-error-model--exit-codes">Errors</a>
</p>

</div>

---

`llm-adb` (CLI binary: `llmadb`) is a drop-in command-line wrapper around Android Debug Bridge (`adb`) built specifically for autonomous LLM coding and testing agents. Instead of forcing models to chain raw `adb shell` commands, parse multi-thousand-line `uiautomator` XML dumps, guess screen coordinates from full-resolution screenshots, or hang on 60fps animations, `llm-adb` collapses multi-step device interactions into single, deterministic calls with compact line-based output.

Any subcommand not owned by `llm-adb` passes through transparently to `adb` (`llmadb shell ...`, `llmadb install ...`, `llmadb logcat ...`), allowing agents to use `llmadb` as a complete replacement for `adb`.

### At a glance

| | Raw `adb` | `llm-adb` |
|---|---|---|
| **Reading the screen** | 15,000–50,000 byte XML dump | 15–40 line indexed tree (~100–250 tokens) |
| **Custom views, Flutter, WebViews, games** | Guessing coordinates from full-resolution screenshots | Downscaled 100px grid + `--ocr` text coordinates + `CustomPaint`/`ExcludeSemantics` warnings |
| **Animations, overlays, toasts, OTPs** | Dump hangs; overlays & toasts missed; drag shade for OTPs | Fails fast, surfaces `! overlay` & `! toast`, reads active alerts via `llmadb notifications` |
| **Actions & Unicode input** | `input tap` returns nothing; ASCII-only `input text`; 6-turn scroll loops | Settled UI on every action, 1-call `scroll-to` & `slide`, full UTF-8/emoji auto-paste & `clipboard` |
| **24/7 device & app control** | Manual `keyevent`, `force-stop`, fragile `am start` quoting | `wake` / `unlock [PIN] --stay-awake`, `launch --stop`, shell-safe `open <url\|uri>` |
| **Everything else** | `adb` | Transparent passthrough to `adb` |

---

## Why `llm-adb`?

When controlling an Android device with raw `adb`, LLM agents waste 30–60% of their tokens and turns on boilerplate plumbing:
- **Massive XML Dumps:** A single `adb shell uiautomator dump` produces 15,000–50,000 bytes of deeply nested XML. `llmadb ui` filters out invisible/zero-area containers, merges redundant single-child wrappers, strips repetitive package prefixes, and emits a 15–40 line indexed accessibility tree (~100–250 tokens).
- **Blind Coordinate Guessing:** When elements live inside custom Canvas views, games, or unexposed WebViews, models fail to guess pixel coordinates on `1080x2400` screenshots. `llmadb screen` downscales screenshots (default max-edge `960px`) while burning a crisp **100px device-coordinate grid** with interior `+` crosshairs directly onto the image so vision models can read exact device coordinates (`llmadb tap x,y`) in one shot. Text-only models can pass `llmadb screen --ocr` (`pip install "llm-adb[ocr]"`) to extract on-screen text directly into indexed `idx ocr "label" @cx,cy` coordinates that work seamlessly with `llmadb tap`.
- **Animation & Overlay Blindness:** Standard `uiautomator dump` hangs for up to 30 seconds or fails with `could not get idle state` when a countdown timer, progress spinner, or 60fps animation is active. Furthermore, floating system overlays (incoming calls, heads-up notifications, OxygenOS Dynamic Island / `SeedlingCard` capsules) are omitted when another window holds input focus. `llm-adb` fails fast on non-idle trees, cross-checks `dumpsys window` across Android 7 through Android 17 (`InputWindowHandle` and `InputDispatcher`) to surface `! overlay window="..." @cx,cy` warnings automatically, and lets agents inspect busy/animating screens via `llmadb screen --ocr`.
- **Multi-Turn Action Loops:** Raw `adb shell input tap` returns nothing, requiring extra turns to sleep and re-dump the screen. Every `llmadb` action (`tap`, `type`, `swipe`, `key`) automatically waits for the UI to settle and returns the updated UI snapshot in a single tool call.

---

## What You Can Do With `llm-adb`

`llm-adb` turns any tool-using LLM (Claude Code, Codex, Antigravity CLI, Cursor, or tiny local models down to 1.7B) into an autonomous Android operator - unlocking two workflows that used to require brittle scripts or a human tapping the glass:

### Near-Humanless App Development (Native, Compose, & Flutter)
Give your coding agent a phone or emulator and let it close the entire build-test-fix loop on its own. Instead of stopping after `gradle assembleDebug` and asking you to test it, the agent installs the APK, launches the app, walks every screen, verifies state and layout changes, catches crashes in logcat, patches the bug, rebuilds, and re-tests - **including full Flutter support** (`Semantics(identifier:)`, `TextField` hints, `CustomPaint` / `ExcludeSemantics` region detection, and live animated screens via `--ocr`).

### The "Phone-as-the-API" Era
Have an old Android phone sitting in a drawer? Plug it in over USB (even an **Android 7** device works out of the box) and turn it into a real-device API gateway for your AI agent. Wake and unlock it unattended (`llmadb unlock 1234 --stay-awake`), pull 2FA/OTP codes or incoming alerts in one call without opening the shade (`llmadb notifications`), post full Unicode/emoji/multi-paragraph content (`llmadb type` / `llmadb clipboard`), trigger deep links and OAuth callbacks (`llmadb open`), or even play mobile games using the 100px coordinate grid and `--ocr` - no developer APIs, no brittle browser scraping, no OAuth hoops.

### Built for Autonomous Engineering & QA

1. **End-to-End UI & Feature Verification:**
   After building and installing an APK (`llmadb install -r app-debug.apk`), an agent launches the app (`llmadb launch com.example.app`), navigates onboarding flows (`llmadb tap --text "Get Started"`), fills and clears forms (`llmadb type "user@example.com" --clear --enter`), triggers rapid multi-taps (`llmadb tap --text "Build number" --count 8`), and tests long-press context menus (`llmadb tap --text "Item" --hold`).
2. **Deterministic Crash Reproduction & Log Triage:**
   Instead of sifting through thousands of noisy system logcat lines, agents run a tight reproduction loop:
   ```bash
   llmadb mark                                      # Save current device timestamp
   llmadb tap --id submit_btn                       # Trigger the bug
   llmadb log --pkg com.example.app --since-mark    # Inspect deduplicated app logs (xN)
   llmadb log --crash --since-mark                  # Extract fatal exception stack traces
   ```
3. **Orientation & Responsive Layout Testing:**
   Agents can toggle or lock screen orientation (`llmadb rotate landscape`, `llmadb rotate portrait`, or `llmadb rotate` to flip the current state) and immediately inspect `llmadb ui` or `llmadb screen` to verify that state survives configuration changes without layout clipping.
4. **Device Environment & Connectivity Auditing:**
   With `llmadb status` and `llmadb hardware`, agents instantly verify battery levels, Wi-Fi/Cellular connectivity, Bluetooth/NFC/Airplane states, DPI scaling, available RAM/storage, and SELinux/root status before running integration tests.
5. **Cross-Generation Compatibility (Android 7 to Android 17):**
   Battle-tested across legacy hardware (Samsung Galaxy Note5 on Android 7.0 with display scaling overrides), modern OEM skins (OnePlus OxygenOS 16 / Android 16), and stock AOSP (Google Pixel / Android 17) - covering Native Views, Jetpack Compose, and Flutter apps alike.

---

## Performance & Benchmark Results

`llm-adb` was evaluated in a **Zero-Context ("Clueless") Autonomous Agent Benchmark** on a physical Android 16 device (`1080x2412`, 480 DPI) across frontier multimodal models and local models (1.7B to 35B). Agents were given zero prior documentation - learning `llm-adb` strictly via `llmadb --help-llm` at runtime - and compared against an unassisted **Raw `adb`** baseline under strict on-device UI rules (no host web scraping or deep-link shortcuts).

### 1. End-to-End Agent Benchmark Summary

| Task | Model | Raw `adb` Baseline | `llm-adb` (`llmadb`) | Improvement with `llm-adb` |
|---|---|---|---|---|
| **Launcher Navigation & Web Search (`TC-02`)** | **Local 35B-A3B MoE** (Text-Only) | `208.8s` (25 turns)<br>`12,545` uncached tokens<br>`166,071` total context | **`110.3s`** (17 turns)<br>**`8,565`** uncached tokens<br>**`103,056`** total context | **47.2% faster**<br>**31.7% fewer uncached tokens**<br>**50.5% fewer output tokens** |
| **Launcher Navigation & Web Search (`TC-02`)** | **Claude Sonnet 5.5** | `40.6s`<br>`106,764` total context<br>`1,875` output tokens | **`31.3s`**<br>**`83,376`** total context<br>**`1,224`** output tokens | **22.9% faster**<br>**21.9% fewer total tokens**<br>**34.7% fewer output tokens** |
| **Launcher Navigation & Web Search (`TC-02`)** | **Gemini 3.8 Flash** | `66.6s`<br>`221,262` total context<br>`1,251` output tokens | **`63.2s`**<br>**`159,175`** total context<br>**`635`** output tokens | **28.1% fewer total tokens**<br>**49.2% fewer output tokens** |
| **7-Stage Multi-App Flow (`TC-06`)**<br>*(Quick Settings -> Web Search -> APK Download & Install -> 20s Timer -> Dynamic Island Dismiss)* | **Gemini 3.8 Flash** | **FAILED** (`723.2s` T/O)<br>`364,506` uncached tokens<br>*(Mis-tapped link without grid; hung on Play Protect)* | **PASSED (7/7 stages)**<br>**`441.3s`**<br>**`254,405`** uncached tokens | **Passed vs. Failed**<br>**39.0% faster**<br>**30.2% fewer uncached tokens**<br>**65.3% fewer output tokens** |
| **7-Stage Multi-App Flow (`TC-06`)** | **Claude Sonnet 5.5** | **PASSED** (`695.4s`)<br>`163,746` uncached tokens<br>*(2 failed `pm install` calls + mis-tap)* | **PASSED (7/7 stages)**<br>**`498.8s`**<br>**`109,023`** uncached tokens | **28.3% faster (`-3m 16s`)**<br>**33.4% fewer uncached tokens**<br>**34.8% fewer input tokens** |

> Each cell is a single trial (`TC-02` was run 1–3 times per model and `TC-06` 1–2 times, against one Raw `adb` baseline run), so treat the percentages as indicative, not statistical. Every run, including the ones not shown here, is logged in [`AGENT_TESTS.md`](docs/AGENT_TESTS.md) and [`TEXT_MODELS_TESTS.md`](docs/TEXT_MODELS_TESTS.md). Every test can be found at [`TEST_SUITE.md`](docs/TEST_SUITE.md).

### 2. Host CLI Execution Latency

`llm-adb` batches multiple shell queries into single delimited `adb shell` invocations, keeping host-side command overhead minimal:

| Command | Operation | Typical Latency |
|---|---|---|
| `llmadb current` | Batched focus, activity, rotation, and keyboard visibility | `~180–350 ms` |
| `llmadb rotate` | Read/toggle system rotation and verify orientation | `~200–400 ms` |
| `llmadb status` | Batched battery, Wi-Fi, cellular, BT, NFC, and airplane status | `~250–450 ms` |
| `llmadb info <pkg>` | Package version, SDK, permissions, launcher, and PID | `~250–500 ms` |
| `llmadb log --since-mark` | Timestamp mark lookup + deduplicated PID logcat | `~200–450 ms` |
| `llmadb list apps` | Package path classification (`user`, `system`, `vendor`, `product`) | `~400–800 ms` |
| `llmadb screen` | Screencap + 960px downscale + 100px coordinate grid | `~800–1400 ms` |
| `llmadb screen --ocr` | Screencap + RapidOCR text coordinate extraction + snapshot merge | `~2.5–3.5 s` |
| `llmadb ui` | Accessibility dump + reduction + overlay check + cache | `~1.0–2.2 s` |
| `llmadb tap <target>` | Input tap/hold + animation pause + settled UI dump | `~1.2–2.4 s` |

---

## Installation

Requires `adb` on your system `PATH` (or set via the `LLMADB_ADB` environment variable).

### From PyPI (Python 3.9+)

```bash
pip install llm-adb

# Optional: include RapidOCR (ONNX Runtime) support for `llmadb screen --ocr`
pip install "llm-adb[ocr]"

# Or install globally in an isolated environment via pipx
pipx install llm-adb
```

### Standalone Binaries

Prebuilt standalone executables (`llmadb`) for Windows (`x86_64`, `arm64`), Linux (`x86_64`, `arm64`), and macOS (`arm64`, `x86_64`) are available on the [Releases](https://github.com/codefl0w/llm-adb/releases) page - no Python runtime required. *(Note: standalone binaries exclude optional OCR weights to stay lightweight; install from PyPI via `pip install "llm-adb[ocr]"` for `llmadb screen --ocr`.)*

### From Source

```bash
git clone https://github.com/codefl0w/llm-adb.git
cd llm-adb
pip install .

# Install with optional OCR and test dependencies
pip install -e ".[ocr,dev]"
```

Verify installation:
```bash
llmadb --version
llmadb devices
```

---

## Quick Start for LLM Agents

Add the output of `llmadb --help-llm` to your agent's system prompt or `CLAUDE.md` / `AGENTS.md`, or instruct your agent to run `llmadb --help-llm` at the start of a session:

```bash
llmadb --help-llm
```

### Typical Agent Workflow

```bash
# 1. Wake/unlock a drawer phone and inspect device state
llmadb unlock 1234 --stay-awake             # Wake screen, dismiss keyguard/PIN, keep awake
llmadb devices
llmadb status

# 2. Launch or cold-restart an app, or open a URL / deep link
llmadb launch --stop com.example.app        # Force-stop + fresh launch in 1 call
llmadb open "https://example.com/?a=1&b=2"  # Shell-safe ACTION_VIEW opener

# 3. Dump compact UI hierarchy & scroll straight to targets
llmadb ui
llmadb scroll-to --text "About phone"       # Collapses multi-turn swipe loops into 1 call

# 4. Tap, multi-tap, hold, or slide exact percentages
llmadb tap 3                                # Tap element #3 and print settled UI (+ active toasts)
llmadb tap --text "Build number" --count 8  # Rapidly tap 8 times (default 100ms interval)
llmadb tap --text "YouTube" --hold 1000     # Long-press for 1000ms
llmadb slide --text "Media volume" 75%      # Drag SeekBar/Slider to exact track percentage

# 5. Type ASCII, Unicode/emoji, or multi-paragraph text
llmadb type "Merhaba dünya 🚀" --clear --enter
llmadb clipboard get                        # Read full UTF-8 device clipboard

# 6. Read OTP/2FA notifications without pulling down the shade
llmadb notifications --json

# 7. Capture screenshot with 100px device coordinate grid or OCR (for WebViews/Canvas/busy screens)
llmadb screen
llmadb screen --ocr                         # Extract visual text coordinates for text-only models
llmadb screen -o ./screenshots              # Save screenshot to custom file or directory
```

---

## Command Reference

### Global Options
```text
llmadb [--device SERIAL] [--timeout SECONDS] [--max-lines N] <command> [args...]
llmadb -- <adb-command> [args...]
```
- `-s, --device SERIAL`: Target device serial (also reads `LLMADB_SERIAL` or `ANDROID_SERIAL`).
- `--timeout SECONDS`: Command execution timeout in seconds.
- `--max-lines N`: Truncate stdout to `N` lines (appends `[truncated: M more lines]`).
- `--help-llm`: Print compact rules and command cheat-sheet for LLM context windows.
- `-h, --help`: Show CLI help (also supported per subcommand: `llmadb <command> --help`).
- `-v, --version`: Show version.

---

### Device & System State

#### `llmadb devices`
List connected devices in clean TSV format (`serial`, `state`, `model`, `transport`).

#### `llmadb hardware [--json]`
Single-call batched hardware specification report: manufacturer, model, Android version, SDK level, security patch, CPU ABIs, SoC/platform, physical and effective resolution, DPI, RAM (`total_mb`, `available_mb`), `/data` storage, SELinux state, and root availability. Outputs compact `key: value` lines by default; pass `--json` for structured JSON.

#### `llmadb status [--json]`
Single-call device connectivity and power status report:
- `battery`: percentage and charging state (e.g. `85% (charging)`)
- `wifi`: enabled/connected state and SSID
- `cellular`: mobile data enabled and connection state
- `bluetooth`: `on` / `off` (and connected status)
- `nfc`: `on` / `off` / `unsupported`
- `airplane_mode`: `on` / `off`

#### `llmadb current`
Report foreground package/activity, display rotation (`0`–`3`), and software keyboard state (`visible` or `hidden`):
```text
com.android.chrome/com.google.android.apps.chrome.Main rot=0 keyboard=hidden
```

#### `llmadb rotate [0|1|2|3|portrait|landscape|reverse-portrait|reverse-landscape|auto|off]`
Control screen orientation and return the current rotation state (e.g. `rot=0 (portrait) auto_rotate=off`):
- `llmadb rotate` (no args): Check current rotation and toggle to the opposite orientation (`0 <-> 1`), disabling `accelerometer_rotation`.
- `llmadb rotate 0` / `portrait` (`1`/`landscape`, `2`/`reverse-portrait`, `3`/`reverse-landscape`): Lock orientation (`accelerometer_rotation=0`, `user_rotation=N`).
- `llmadb rotate auto` / `on` / `off`: Enable or disable sensor auto-rotation.

#### `llmadb wake [--stay-awake [on|off|usb|ac|wireless|dock]]` & `llmadb unlock [PIN] [--stay-awake ...]`
Built for 24/7 drawer-phone ("Phone-as-the-API") setups:
- `llmadb wake`: Send `KEYCODE_WAKEUP` (`224`), optionally configure stay-awake (`svc power stayon`), and report `wakefulness=... locked=... stay_awake=...`.
- `llmadb unlock [PIN]`: Wake the display, dismiss the keyguard (`wm dismiss-keyguard` with swipe-up fallback), optionally enter an ASCII PIN/password + `ENTER`, and fail cleanly with `E_DEVICE_STATE` (exit `4`) if the device remains locked.

#### `llmadb clear-cache [--all]`
Delete cached screenshots (`screens/*.png`) stored in the host user cache directory (`~/.cache/llmadb` or `%LOCALAPPDATA%\llmadb`). Pass `--all` to also remove cached UI snapshots (`snap.json`) and logcat marks (preserving monotonic `last_snap_id`). Respects `-s SERIAL` / `LLMADB_SERIAL` / `ANDROID_SERIAL`; when no serial is specified, cleans across all cached devices.

---

### Perception (`ui` & `screen`)

#### `llmadb ui [--full] [--bounds] [--compressed] [--raw]`
Dump and reduce the current accessibility hierarchy into indexed interactive/labeled elements, along with active overlay, WebView, canvas, and toast warnings (`! toast "..." (pkg=...)`):
```text
screen 1080x2400 app=com.android.settings rot=0 snap=4
! overlay window="NotificationShade" bounds=[42,96][1038,348] @540,222
! toast "You are now 3 steps away from being a developer." (pkg=com.android.settings)
1 text "Network & internet" @412,560
2 switch "Wi-Fi" id=switchWidget [checked] @948,560
```
- `--full`: Do not truncate long element labels at 120 characters.
- `--bounds`: Display full `[x1,y1][x2,y2]` bounding boxes instead of `@cx,cy` centers.
- `--compressed`: Pass `--compressed` to `uiautomator dump`.
- `--raw`: Output clean raw XML (trimmed to `<hierarchy>...</hierarchy>` without trailing `uiautomator` status text) for direct XML parsing or debugging.

#### `llmadb screen [options]`
Capture a downscaled screenshot with a **100px device-coordinate grid** by default:
- `-o, --output PATH`: Save screenshot to a specific file or directory path (also configurable globally via the `LLMADB_SCREENSHOT_OUTDIR` environment variable).
- `--ocr`: Run optical character recognition (requires `pip install "llm-adb[ocr]"`), deduplicate against existing UI elements, merge detected text into the cached snapshot (`snap.json`), and print `idx ocr "label" @cx,cy` lines in device coordinates so `llmadb tap <idx>` and `llmadb tap --text "..."` work on WebViews, Canvas views, and busy/animating screens.
- `--grid N`: Draw device-pixel coordinate grid every `N` pixels (default: `100`).
- `--no-grid`: Disable grid overlay and draw numbered element bounding boxes from the UI tree instead.
- `--max-edge N`: Maximum long-edge resolution in pixels (default: `960`; pass `0` to disable downscaling).
- `--native`: Keep full native device resolution without downscaling (alias for `--max-edge 0`, useful with `--raw` for pixel-exact template extraction).
- `--element N`: Crop around element index `N` from the latest snapshot.
- `--region x1,y1,x2,y2`: Crop a specific device-coordinate rectangle (when combined with `--ocr`, detected coordinates are automatically mapped back to full-device screen coordinates).
- `--raw`: Save downscaled screenshot without any annotations or UI dump.
- `--no-ui`: Skip refreshing the UI snapshot before annotating or running `--ocr`.

#### `llmadb notifications [--pkg P] [--json] [--full]`
Read active notification titles, text, bigText, actions, and flags directly from `NotificationManager` without dragging down the notification shade - ideal for OTP/2FA codes, incoming mail, and DMs:
```text
1 [com.android.shell] "OTP Verification" - "Your code is 847291."
2 [com.android.systemui] "Virtual SD card" - "For storing photos, videos, music and more" [ongoing actions=Explore,Eject]
```
- `--pkg P`: Filter notifications by package name (case-insensitive substring).
- `--json`: Output structured JSON array with `pkg`, `id`, `tag`, `key`, `title`, `text`, `big_text`, `sub_text`, `category`, `ongoing`, `post_time_ms`, and `actions`.
- `--full`: Do not truncate long notification titles or bodies.

#### `llmadb clipboard [get|set "<text>"]`
Read or write full UTF-8 device clipboard text (including emoji, non-Latin scripts, and multi-paragraph strings) via a zero-install on-device `app_process` helper (with `cmd clipboard` fallback):
- `llmadb clipboard` / `llmadb clipboard get`: Print current plain-text clipboard content.
- `llmadb clipboard set [--] "<text>"`: Write UTF-8 text to the device clipboard.

---

### Interaction (`tap`, `type`, `swipe`, `slide`, `scroll-to`, `key`, `wait-for`)

All interaction commands wait for the UI to settle after execution and print the updated `ui` output (including active `! toast "..."` warnings) automatically (pass `--no-ui` to suppress, or `--diff` to print only `+` added and `-` removed elements).

#### `llmadb tap <target> [--count N] [--interval MS] [--hold [TIME]] [--snap N] [--diff] [--no-ui] [--wait-settle]`
Tap, multi-tap, or long-press a target element:
- `llmadb tap 5` (or `llmadb tap @5`): Tap element `#5` from the latest cached UI or OCR snapshot.
- `llmadb tap --text "Sign in"`: Match element by exact text first, then case-insensitive substring (automatically refreshes live UI when the cache is missing, dirty after `--no-ui`/`launch`/`open`, or misses a newly opened dialog, unless `--snap N` is specified).
- `llmadb tap --id login_button`: Match element by resource ID (`short_id` or full `pkg:id/name`), with the same automatic stale-cache refresh as `--text`.
- `llmadb tap 540,1200`: Tap explicit device pixel coordinates (always device space, never scaled image space).
- `-n, --count N`: Tap the resolved coordinates `N` times in a single batched shell loop (e.g., `llmadb tap --text "Build number" --count 8` to unlock Developer options).
- `--interval MS`: Delay in milliseconds between multi-taps when `--count N` is used (default: `100` ms).
- `--hold [TIME]`: Perform a long-press at the target coordinates (`input swipe x y x y <ms>`). `TIME` is optional and specified in milliseconds (defaults to `500` ms when omitted).
- `--snap N`: Guard against stale state by failing if the cached snapshot ID is not `N`.
- `--wait-settle`: Poll up to 2s after tapping (configurable via `--settle-timeout`) until consecutive UI dumps stabilize.

#### `llmadb type [--] "<text>" [--clear] [--enter] [--paste] [--diff] [--no-ui]`
Enter text into the focused input field (use `--` before text starting with `-`, e.g. `llmadb type -- "-50%"`). Pure single-line ASCII uses fast `input text` escaping; non-ASCII (`çğıöşü`, emoji, CJK), multi-line text, or `--paste` automatically write the text to the device clipboard and paste cleanly across Native `EditText`, Jetpack Compose, WebView, and Flutter `TextField`:
- `--clear`: Move cursor to end and delete existing text in the focused field before typing.
- `--enter`: Send `KEYCODE_ENTER` (`66`) after typing.
- `--paste`: Force clipboard paste even for plain ASCII text.

#### `llmadb swipe <up|down|left|right|x1,y1 x2,y2> [--dist F] [--dur MS] [--diff] [--no-ui]`
Perform a directional or coordinate swipe gesture. Directional swipes automatically clamp start/end coordinates away from Android 10–17 system gesture insets.

#### `llmadb slide <idx|--text X|--id Y> <0..100%> [--dur MS] [--snap N] [--diff] [--no-ui]`
Drag a `SeekBar` or Flutter/Compose `Slider` element across its cached track bounds to an exact percentage (`0%`–`100%`) in one call - avoiding `--bounds` re-dumps and manual coordinate arithmetic. Supports horizontal and vertical sliders.

#### `llmadb scroll-to <--text X|--id Y> [--dir up|down|left|right] [--max-swipes 8] [--dist F] [--dur MS] [--bounds]`
Collapse multi-turn swipe-and-check loops into one call: checks the current screen first, then swipes in `--dir` (default: `up`) up to `--max-swipes` (default: `8`) until `--text` or `--id` appears, returning the matched UI snapshot. Automatically stops early with `E_NOT_FOUND` when consecutive snapshots have identical content hashes (end of scrollable area reached).

#### `llmadb key <name|code> [--diff] [--no-ui]`
Send a hardware or navigation keyevent (`home`, `back`, `enter`, `tab`, `menu`, `power`, `volup`, `voldown`, `recents`, `delete`, `cut`, `copy`, `paste`, or numeric Android keycode).

#### `llmadb wait-for <--text X|--id Y|--gone X> [--timeout S]`
Poll the UI hierarchy every 500ms until matching text/ID appears or `--gone` text disappears (default timeout: `10s`).

---

### App Management & Logcat

#### `llmadb list apps [user|system|vendor|product|all] [--grep S] [--disabled] [--enabled]`
List installed packages classified by partition path (default scope: `user`).

#### `llmadb info <pkg>`
Condensed package metadata: version name/code, `minSdk`/`targetSdk`, installer, debuggable flag, enabled state, running status with PID, main launcher component, and granted/denied runtime permissions.

#### `llmadb launch [--stop] <pkg>` | `llmadb open <url|uri> [--pkg P]` | `llmadb stop <pkg>` | `llmadb clear <pkg>`
- `llmadb launch [--stop] <pkg>`: Start an app's main launcher activity and report foreground state. Pass `--stop` to force-stop first for a single-call cold restart.
- `llmadb open <url|uri> [--pkg P]`: Open a URL, Android App Link, or custom-scheme deep link (`am start -a android.intent.action.VIEW -d <uri>`) with shell-safe query quoting (`&`, `?`, `=`) and optional `--pkg` targeting.
- `llmadb stop <pkg>` / `llmadb clear <pkg>`: Force-stop a package (`am force-stop`) or wipe app data (`pm clear`).

#### `llmadb mark` & `llmadb log [--pkg P] [--level V|D|I|W|E|F] [-n 200] [--since-mark] [--crash] [--full]`
- `llmadb mark`: Record the device's current timestamp in the host cache.
- `llmadb log`: Query `logcat` with consecutive duplicate collapsing (`... x37`), PID filtering (`--pkg`), minimum severity (`--level`, default `V`), `--since-mark` filtering, and `--crash` buffer inspection.

---

### Transparent `adb` Passthrough

Any subcommand not listed above is forwarded directly to `adb` with automatic device serial resolution:
```bash
llmadb shell getprop ro.build.version.release
llmadb install -r app-debug.apk
llmadb pull /sdcard/Download/report.json .
llmadb -- devices   # Force raw 'adb devices' via '--' escape hatch
```

---

## Structured Error Model & Exit Codes

Errors are written exclusively to `stderr` in a single-line machine-parseable format with an actionable recovery hint:
```text
error: <CODE> <message> | hint: <recovery hint>
```

| Exit Code | Error Code(s) | Meaning |
|---|---|---|
| `0` | - | Success |
| `1` | `E_GENERIC` | Unexpected internal error |
| `2` | `E_USAGE`, `E_UNSUPPORTED` | Invalid CLI arguments or unsupported device/optional feature (e.g., missing `[ocr]` extras, blocked clipboard helper, non-ASCII lockscreen PIN) |
| `3` | `E_NO_DEVICE`, `E_MULTI_DEVICE` | No device connected, or multiple devices connected without `-s` |
| `4` | `E_DEVICE_STATE` | Device is `unauthorized`, `offline`, or remained locked during `unlock` |
| `5` | `E_TIMEOUT` | Command or `wait-for` condition timed out |
| `6` | `E_NOT_FOUND`, `E_AMBIGUOUS` | Target UI element, `scroll-to` target, package, or `open` URI handler not found, or multiple elements matched |
| `7` | `E_SECURE_OR_EMPTY` | `FLAG_SECURE` window or empty accessibility hierarchy |
| `8` | `E_ADB` | Underlying `adb` binary missing or failed |

---

## Running Tests

```bash
pytest
```

## License

See [LICENSE](LICENSE) for details.

## Donate

If my tools have been useful to you, please consider supporting their development via Buy Me a Coffee or GitHub Sponsors.

<a href="https://buymeacoffee.com/fl0w" target="_blank" rel="noopener noreferrer">
  <img width="350" alt="yellow-button" src="https://github.com/user-attachments/assets/2e6d44c8-9640-4cb3-bcc8-989595d6b7e9"/>
</a>
