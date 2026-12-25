# Changelog

## 2026-12-25

### Added
- Add `--native` flag (alias for `--max-edge 0`) in `llmadb screen` to preserve full native device resolution without downscaling

### Fixed
- Fix `llmadb ui --raw` appending trailing `UI hierchary dumped to: /dev/tty` after `</hierarchy>`, ensuring stdout is valid parseable XML
- Fix broken-pipe (`EPIPE` / Windows closed pipe) exiting with code `1` when piping `llmadb` output to `head` or `Select-Object -First N` (now exits cleanly with code `0`)

### Changed
- Document `--native`, `--max-edge 0`, and valid XML `--raw` output in `README.md` and CLI help
- Bump version to `0.2.2`

## 2026-12-24

### Added
- Add dirty-cache tracking (`snap.json` `dirty` flag) for `--no-ui`, `launch`, and `open` actions

### Fixed
- Fix `llmadb tap --text/--id` and `llmadb slide --text/--id` failing on stale cached snapshots after dialogs open or `--no-ui` actions by auto-refreshing live UI on dirty cache or cache miss (while respecting explicit `--snap N` and preserving OCR snapshots on busy screens)

### Changed
- Document automatic live-UI fallback for `--text`/`--id` targeting in `README.md`
- Bump version to `0.2.1`

## 2026-12-22

### Added
- Add `llmadb slide <idx|--text X|--id Y> <0..100%>` for direct slider/SeekBar track positioning without `--bounds` math
- Add `llmadb wake [--stay-awake ...]` and `llmadb unlock [PIN] [--stay-awake ...]` for display wake, keyguard dismissal, PIN entry, and stay-awake control
- Add `llmadb launch --stop <pkg>` for single-call cold restarts and `llmadb open <url|uri> [--pkg P]` for URLs, App Links, and OAuth/deep-link URIs
- Add `llmadb scroll-to <--text X|--id Y> [--dir up|down|left|right] [--max-swipes 8]` with early end-of-list content-hash stop
- Add ephemeral Toast capture (`! toast "..." (pkg=...)`) on settled UI dumps (`ui`, `tap`, `type`, `swipe`, `key`)
- Add `llmadb notifications [--pkg P] [--json] [--full]` to read active notification titles, text, and actions without pulling down the shade
- Add `llmadb clipboard [get|set "<text>"]` and Unicode/multiline auto-paste (`llmadb type --paste` / automatic fallback via zero-install `app_process` helper + `KEYCODE_PASTE` fallback)
- Add `cut`, `copy`, and `paste` key aliases in `llmadb key`
- Add per-subcommand `--help` / `-h` usage output for all owned commands
- Add shared `llmadb/output.py` output helper (`--max-lines` support across all commands including `wait-for`)
- Add `--` separator in `llmadb type` to support typing text starting with `-`

### Fixed
- Fix `llmadb screen` validating options after device resolution and reject invalid negative `--max-edge`, `--grid`, `--element`, and `tap --settle-timeout` values
- Fix `llmadb launch` shell-quoting for inner-class activity names containing `$` and invalidate stale snapshots on `llmadb unlock`
- Fix `llmadb swipe` falling back to hardcoded `1080x1920` when `snap.json` is missing (now queries live display dimensions)
- Fix `format_snapshot_diff` (`--diff`) ignoring element flag changes (`[checked]`, `[focused]`, `[-enabled]`)
- Fix `llmadb screen --region` grid drawing crop-relative `0,100...` labels instead of true device coordinates
- Fix `llmadb screen -o` saving PNG bytes into `.jpg`/`.webp` files instead of matching format
- Fix `llmadb screen --element N` resolving against a newly re-dumped snapshot instead of the inspected cache (and allow `--no-ui --element N`)
- Fix `llmadb screen --no-ui --ocr` hardcoding `rotation=0` in landscape
- Fix `llmadb clear-cache` ignoring `LLMADB_SERIAL` / `ANDROID_SERIAL` env vars
- Fix `llmadb current` truncating inner-class activity names containing `$`
- Fix shell quoting and Android 8+ `ps -A` PID fallback in `info` and `log`
- Fix `hardware` `df -k /data` wrapped-line parsing and `su` timeout guard
- Fix unguarded int/float parsing and silently ignored unknown flags across `type`, `swipe`, `key`, `wait-for`, `ui`, `current`, `devices`, `info`, `launch`, `stop`, `clear`, and `mark`

### Changed
- Align `README.md` documentation for `0.2.0` commands, `status`, `rotate`, `clear-cache`, `tap --wait-settle`, `log --level`, exit codes, and standalone binary OCR note
- Remove unused dead code (`extract_first_descendant_text` and unused imports/variables)
- Bump version to `0.2.0`

## 2026-11-20

### Added
- Add full Flutter support: `Semantics(identifier:)` extraction, `hint` attribute fallback & targeting, `SeekBar` -> `slider` mapping, cold-start `AccessibilityBridge` wakeup retry, and warnings for `CustomPaint`/`ExcludeSemantics` regions and unlabeled icon controls
- Add busy-screen OCR snapshot retention across `tap`/`input` settle dumps and whitespace-collapsed `--text` matching for OCR space drops
- Add Flutter regression suite in `tests/test_flutter.py`

### Fixed
- Fix `parse_window_state()` preferring physical `init=` over active override `cur=` resolution (fixes 2x OCR coordinate skew on scaled Android 7 devices)
- Fix `type --clear` on Flutter `TextField` (remove Ctrl+A `keycombination` modifier conflict) and Android 7 API 24 timeouts via chunked `123` + `67` keyevents with scaled timeout
- Fix landscape `StatusBar` overlay false positive and stale snapshot coordinates after `llmadb rotate`
- Report full device dimensions plus `region=x1,y1,x2,y2` in `llmadb screen --region` header

### Changed
- Persist snapshot `warnings` and element `hint` metadata in `snap.json` for accurate busy-screen hints and hint-based `tap`/`wait-for` targeting
- Bump version to `0.1.3`

## 2026-11-03

### Added
- Add screenshot output path routing via `-o` / `--output` and `LLMADB_SCREENSHOT_OUTDIR` env var
- Add multi-quick-tap support via `llmadb tap --count N [--interval MS]` (default 100ms)
- Add optional OCR module (`llmadb[ocr]`) and `llmadb screen --ocr` for text-only traversal
- Add Scenario 2 local agent benchmark results in docs/TEXT_MODELS_TESTS.md

### Fixed
- Support `@idx` prefix syntax in `llmadb tap` target resolution
- Fix stale orientation dimensions on `llmadb screen --no-ui` after device rotation

### Changed
- Update CLI help, README documentation, and non-idle/webview warning hints with `llmadb screen --ocr`, `screen -o`, and `tap --count`
- Bump version to `0.1.2`

## 2026-10-27

### Added
- Add `CHANGELOG.md` to track project changes
- Add regression tests for `type --clear` on 40+ character inputs and `E_UNSUPPORTED` exit code
- Auto-sync package version from git tag (`v*` / `V*`) in GitHub Actions release and PyPI workflows

### Fixed
- Fix `type --clear` leaving residual characters on inputs over 40 characters
- Fix `E_UNSUPPORTED` returning exit code `1` instead of documented exit code `2` (`EXIT_USAGE`)
- Fix PyPI workflow building static `0.1.0` version when triggered by new git tags

### Changed
- Use `Ctrl+A` (`input keycombination 113 29`) selection delete with dynamic `100+` backspace fallback in `type --clear`
- Bump version to `0.1.1`
