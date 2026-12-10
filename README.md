# Rama Browser 8.0.0

A compact desktop browser built with **PySide6 + Qt WebEngine** — your original
single-file `ss.py`, rebuilt as a proper project and extended.

## Supported platform

Official releases support **macOS 14 or later on Apple silicon (arm64)** only.
The release runtime is Python 3.11.x with PySide6 / Qt 6.12. Windows and Linux
are not supported release targets; `run.bat` and `run.sh` are best-effort
development launchers, not platform support promises.

macOS Keychain is used for saved credentials. Build the release on Apple silicon
with the pinned release lock; do not use a cross-compiled or Intel build as an
official artifact.

## Development setup

The developer requirements are version ranges for source work. They are separate
from the fully pinned macOS arm64 release environment in
`requirements-release-macos-arm64.txt`.

```bash
python3.11 -m venv .venv
source .venv/bin/activate       # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python main.py [optional urls...]
```

The Windows and Linux commands above are for local development only and are not
validated release configurations. `keyring` enables saved passwords through the
operating system credential service. macOS device authentication uses
`pyobjc-framework-LocalAuthentication`.

## Build a macOS release

The release build requires an Apple-silicon Mac, Python 3.11.x, and the pinned
release lock. It creates `dist/Rama.app` and a compressed
`dist/Rama-<version>-macos-arm64.dmg`:

```bash
python3.11 -m venv .venv-release
source .venv-release/bin/activate
python -m pip install --upgrade pip==26.3
python -m pip install -r requirements-release-macos-arm64.txt
python scripts/validate_release.py
python -m unittest discover tests
pyinstaller --clean --noconfirm Rama.spec
hdiutil create -volname "Rama Browser" \
  -srcfolder dist/Rama.app -ov -format UDZO \
  "dist/Rama-$(.venv-release/bin/python -c 'from rama.config import VERSION; print(VERSION)')-macos-arm64.dmg"
```

GitHub Actions runs the release build on an arm64 macOS runner and uploads the
DMG as a workflow artifact. Signing and notarization are deferred, so the DMG is
an unsigned build and is not ready for unrestricted Gatekeeper distribution.
Test the packaged app on a clean macOS 14+ Apple-silicon account before release.

## Layout

Window chrome is provided by `rama-shell` (`BrowserWindow` subclasses
`rama_shell.AppShell`; see `rama/browser.py` hooks `setup`,
`build_drawer_body`, `build_main_page`, `on_ready`). Title bar holds the
browsing cluster, the left rail keeps three icons (tabs, apps menu,
downloads), and the drawer hosts the tab list. All secondary features live
in the apps/profile menus.

```
main.py               launcher
rama/
  config.py           constants (sizes, search engines, paths)
  state.py            shared runtime objects
  services.py        process-scoped performance and resource services
  performance.py     opt-in bounded UI timing instrumentation
  performance_dashboard.py  focused Qt Quick performance dashboard
  performance_dashboard.qml  Qt Quick dashboard interface
  release_validation.py exact release-environment and tag checks
  util.py             helpers, URL parsing, bind() for safe signal hookups
  themes.py           Light / Dark / Classic / System + stylesheet
  repository.py       pure-Python atomic file and record persistence
  stores.py           Qt store adapters, history, bookmarks, clipboard history
  downloads.py        download manager (pause / resume / cancel)
  note_assets.py     portable note attachment files for backup and sync
  fonts.py            UI font + page font override
  security.py         keychain passwords, Touch ID gate, autofill bridge
  blocker.py          tracker/ad blocker, DNT, optional HTTPS upgrade
  profiles.py         web profiles, injected scripts, runtime settings
  widgets.py          web view/page, tab bar, address bar, cards, dialogs
  tab_ui.py           searchable open tabs and recently-closed dialogs
  tab_order.py        pinned-aware tab reordering
  navigation.py       typed URL resolution for navigation
  panel_registry.py   browser panel registry
  panels.py           Notes, Tasks, Clipboard, Downloads, Settings
  browser.py          main window (tabs, find, menus, session, permissions)
  app.py              start-up
```

### App files and your data

| Kind | What it contains | Where it belongs |
|---|---|---|
| App source | Python modules, launchers, and build configuration | This project folder; included in the build process, not copied as browser data |
| Required runtime resources | Qt WebEngine/Chromium libraries, dictionaries, and platform plugins | Bundled with the installed app; these are intrinsic engine resources |
| User-created browser data | Profiles, cookies, history, bookmarks, notes, clipboard, downloads metadata, and settings | OS-managed Rama app-data location, created at runtime |
| Cache | Chromium cache files | OS-managed cache location, separate from persistent user data |
| QA fixtures | Benchmark baselines and tests | Project-only; not included by `Rama.spec` |
| Build output | Packaged executable/app bundle | `dist/`, generated by compiling; safe to delete and recreate |

The distributable does not include browser profiles, preferences, history,
bookmarks, clipboard contents, credentials, notes, or sync state. These are
created at runtime under Qt's `QStandardPaths.AppDataLocation`; cache files use
`CacheLocation`, and preferences remain in `QSettings`. On upgrade, files from a
previous project-local `data/` folder trigger a first-start migration prompt.
Accepting copies only missing files and leaves the original intact; skipping
leaves it untouched. New persistence and schema migrations are handled by the
repository layer; widgets use store/repository APIs instead of reading app-data
files directly. QtWebEngine runtime resources are required and remain bundled
with the app.

Each browser profile has its own persistent WebEngine storage and HTTP cache
under profile-ID directories. Existing default-profile storage and cache are
copied into the new locations without overwriting newer files; the old files
remain in place. Website passwords and remembered site permissions are scoped
to the browser profile. Bookmarks, history, notes, tasks, and global privacy
policy settings remain shared across profiles. Profile passwords gate access
but do not encrypt profile files.

WebEngine spellchecking is enabled only when Qt's Chromium dictionary resources
are present. If the PySide6 installation does not include `.bdic` files,
spellchecking stays off without asking Chromium to search a missing path.

QtWebEngine uses Chromium's multi-process architecture, including renderer and
GPU processes. Chromium may share or split renderer processes according to site
isolation and engine policy; Rama does not promise one process per tab. A
renderer failure is isolated to its tab where Chromium permits it, and Rama
offers that tab a reload action while retaining its last URL in the session
snapshot.

GPU acceleration is enabled by default on supported platforms. Use **Settings →
Performance → Disable GPU acceleration** and restart as a rendering diagnostic
or workaround. The setting reports configuration only; it does not prove that
the graphics hardware is active.

## What's new compared with the original

- **Complete app** – the pasted file stopped after `ListDialog`; `BrowserWindow`,
  all panels and `main()` were missing, so it could not start.
- **Tracker / ad blocker** (third-party requests to a built-in domain set + your
  own list), third-party cookie blocking, Do-Not-Track header, optional HTTPS-only
  upgrade, live "🛡 N blocked".
- **Pinned tabs, mute tab, duplicate, close others / to the right**, middle-click
  close, `Ctrl+1…9`, and restored inactive tabs that do not allocate a WebEngine
  view or navigate until selected.
- **Tab management** – search open tabs with `Ctrl+Shift+A`, drag rows to reorder,
  assign tabs to named groups from the Tabs menu, and browse recently closed tabs.
- **Workspaces** – save named tab/group/order/active-tab setups from the profile
  menu and switch them in the current window. Workspaces stay tied to a profile
  identity; create or restore that profile on another device before opening its
  workspace. They do not copy cookies, history, settings, or profile data.
  Workspaces can be included in encrypted backups and selected for encrypted sync.
- **Per-site zoom** remembered, default zoom setting.
- **macOS trackpad gestures** – swipe left to go Forward, swipe right to go
  Back, pinch to zoom, rotate to rotate the active page, and Command + two-finger
  swipe up to search open tabs. Smart Zoom resets page zoom.
- **Site permission prompts** (camera, mic, location, …) with remembered choices.
- **HTTP auth dialog**, print, save as PDF, view source, DevTools, full-screen video.
- **Bookmarks** moved to their own file (old QSettings bookmarks are migrated).
- **Context menu extras**: add selection to Notes / Tasks, fill saved login.
- **Home and New Tab** directly open the homepage of the search engine selected
  in Settings; searching from the address bar still uses that engine's results.
- **Responsive navigation toolbar** – the down-arrow sits about 96 px to the
  right of its former 80%-width position. Its menu can activate browser apps
  and functions or switch between open Rama windows. The left navigation
  controls stay fixed; no more than eight controls, including Tabs, appear to
  the right of the address bar. A neighboring × button returns from panels,
  dismisses search/find popups, or navigates back from the active page. It warns
  only when website form/content edits or pending Notes and Reminders entries
  need attention. The navigation-button manager opens as a full window with
  separate horizontal rows for Apps and Functions.
- **Accent colors** – solid and gradient accents tint controls and selected
  objects without recoloring the app's base window, panel, or toolbar surfaces.
- **Rama scrollbar** – website and app scrollbars are replaced by a 58-pixel
  overlay with a 51-pixel thumb and a 490-pixel maximum track height. While a
  surface is scrollable, its position is marked by a small dot; hovering expands
  it to the full thumb, and dragging scrolls vertically or repositions it
  horizontally. After scrolling stops, it waits 0.5 seconds before shrinking
  back to the dot over 440 ms (60% less collapse time than the former 1.1 s).
  The thumb uses a solid, opaque gray in both themes.
- **System monitor** – optional toolbar widgets report network throughput and
  CPU load, with a live detail window for interface totals and memory. GPU load
  is shown when a compatible GPU telemetry provider is available.
- **Privacy tools**: clear history / cookies / cache / permissions, clear on quit.
- **Privacy controls**: clear history, recently closed tabs, and clipboard entries
  by time range. Cookies and cache currently support all-time clearing only because
  Qt WebEngine does not expose cookie creation times or time-scoped cache clearing.
- **Site controls**: permission decisions and per-site privacy overrides are
  managed together; remembered permission decisions are profile-scoped, while
  tracker, cookie, and fingerprinting policy overrides are shared.
- **Fingerprint reduction**: optional per-site overrides standardize selected
  navigator and WebGL renderer signals; this is not full fingerprint anonymity.
- **Protection policy v1**: tracker filtering matches a maintained domain list
  and optional custom domains on third-party subresources, not main-frame
  navigation. Third-party cookies are blocked by default and always blocked in
  Incognito. Do Not Track is advisory; HTTPS-only upgrades are opt-in. Fingerprint
  reduction is opt-in and limited to selected signals. The bounded in-memory
  activity log stores hosts and resource types, not full URLs, and is discarded
  on exit.
- Passwords are saved only after a submitted login form disappears on the same
  origin; pending candidates are transient, expire after two minutes, and are
  stored in the OS credential service under a profile-specific account. Autofill
  remains limited to `https://` (or localhost) origins.
- M7 has no OAuth-connected provider or OAuth callback flow; folder-based sync
  does not sign in to a remote service. System-browser OAuth routing requires a
  concrete provider and callback contract before it can be implemented safely.

## Fixes to the original code

- Signals like `triggered`/`clicked` pass a `checked` bool that PySide forwards
  into optional parameters (`new_tab(url=None)` would get `url=False`). Every
  connection now goes through `bind()`.
- `QFontDatabase.weight/italic` replaced with a portable lookup.
- Password/Touch-ID code no longer relies on module globals; data paths come
  from `config.py`.
- Cookies/cache "clear on exit" is done at next start (deleting while Chromium
  runs is unreliable).

## Notes

- Saved website passwords use Python `keyring` with the operating system's
  credential service: macOS Keychain, Windows Credential Manager, or a supported
  Linux Secret Service backend. If that service is unavailable, Rama creates or
  reuses a separate encrypted local vault for new logins; it does not copy or
  delete existing system-Keychain logins. The fallback is less protected, but
  never stores passwords in plaintext or passes them as process arguments.
  Its separate, permission-restricted key is not equivalent to an OS vault;
  losing that key makes fallback logins unrecoverable. Use encrypted backups
  for recovery and configure a system credential provider (such as GNOME
  Keyring or KWallet on Linux) for stronger protection.
- Clipboard and sync keys use the OS credential service when available. If that
  service is unavailable, Rama uses a local key file with restrictive permissions
  where supported; this fallback is not equivalent to an OS credential vault.
  On macOS, Rama warns at launch when it cannot use the existing Keychain and
  never replaces the system-wide default Keychain. If encrypted clipboard data
  exists but its key is missing, Rama preserves the encrypted file and reports
  the key as unavailable rather than silently making a replacement key.
  Restoring the clipboard category from an encrypted backup can restore its key
  and data. The local password vault does not replace the macOS login Keychain;
  old system-Keychain logins are shown again when access is restored.
- If the traffic lights overlap the toolbar, raise `LEFT_INSET` in `config.py`.
- Use the app's data-management controls to reset stored data; app data and cache
  are no longer located beside the project.
- Clipboard history is encrypted with a local key. Losing that key makes the
  encrypted clipboard history unrecoverable; include the key in an encrypted
  backup and retain its recovery material.

## 3.1 additions
Reader Mode (Ctrl+Alt+R, or right-click selected text), native macOS notifications
(`osascript` / `terminal-notifier`, also for web Notification API), spring-physics motion
(`motion.py`), unified profile+menu
panel, multiple profiles (separate cookies/logins/cache), "Tabs ▾" squircle dropdown,
address-bar history dropdown, dark/font/window-colour buttons, native context-menu
actions (Read Aloud, Look Up, Share, Preview/Quick Look), animated download button + sound.
Bookmarks/history/notes are still shared between profiles.

## 3.2 additions
- **Passwords / passkeys / permissions** (`settings_panel.py`, `passkeys.py`): searchable password manager (add, edit, generate, reveal/copy only after Touch ID / device password), passkey settings + WebAuthn prompt handling, full site-permission manager (per-type defaults, per-site Allow/Block/Reset). Settings are now stacked, left-aligned cards.
- **Picture-in-Picture** (`pip.py`, Ctrl+Alt+P or right-click): floating always-on-top window. **Full-screen** from a web page now stays inside the page area; window padding, toolbar and navigation bar stay visible (Esc exits).
- **Document viewer** (`docviewer.py`, Ctrl+O): PDF / RTF / TXT / Markdown with one theme, font, width and zoom control set. Local `file://` documents and finished downloads open there.
- **Incognito**: private profile, accent-tinted "I" button, and third-party cookies blocked.
- **Reminders** (`tasks_panel.py`): a compact top control bar and a
  horizontally scrollable board with a wide, word-wrapping stack for Inbox and
  each custom list. Stacks have quick-add fields and context menus; recurrence,
  snooze, archive, and completion controls remain available.
- **Notes** (`notes_panel.py`): profile card, rich-text toolbar, note-to-note
  links and file attachments; each note card contains its own actions menu,
  and pasted images are stored as files.
- **Clipboard** (5 per row) and **Tabs** (4 per row) as rounded squares; **Home** button before Reload; **Downloads** button pulses while active and shows a green check when done.

## Sync, Backup & Restore (rama/backup.py, rama/syncing.py, rama/sync_ui.py)

* **Encrypted backups** – versioned `.ramabackup` files with bounded streaming I/O
  (512 MiB backup and expanded-payload limits), strict header/schema validation before
  staging, Argon2id-derived keys, AES-256-GCM,
  random data key wrapped by both a passphrase and a generated recovery key. Passwords (optional)
  live in a separately encrypted vault with their own password. Biometrics/passkeys, caches,
  locks, temp files and machine-specific settings are never exported. Saved Workspaces are an
  optional category, enabled in the default selection; their tab URLs and group layout are
  included, but not cookies or browsing profile data.
* **Restore** – decrypts into a private temp staging dir, validates format version, structure and
  checksums, snapshots current data (`.rollback/` in app data), applies (merge = keep newer, or replace),
  previews category counts and serialized sizes, verifies, and rolls back automatically on
  cancellation or any failure. The standalone backup verification screen is non-destructive;
  category coverage and freshness are shown only for an unlocked, validated backup. Recovery
  keys must be re-entered and explicitly confirmed after creation. Available in User & Account > Sync & Backup and in
  first-run onboarding.
* **Sync** – per-device change journals in `<folder>/RamaSync/devices/`; three-way merge with
  tombstones, edit-beats-delete, deterministic conflict copies and a safety snapshot before local data
  is changed. Works with any folder (external drive, network share, iCloud Drive, Google Drive
  desktop folder). Runs in the background; everything stays usable offline.

## User & Account

The User app is available from the navigation app manager and the profile menu. It combines
profile switching and editing, per-profile password access, account data counts, local storage
usage, sync configuration, and encrypted backup / restore. Profile passwords are stored as
Argon2id verifiers and gate future opens inside Rama; they do not encrypt profile files already
stored on the device. Profile password settings remain local and are not included in backups.
The Overview page also provides a full local-data reset. It requires the active profile name and
passwords for any password-protected profiles, closes Rama, then removes local app data before the
next launch. On macOS, the reset removes every generic-password item under Rama's exact Keychain
service, including entries missing from its settings index; passkeys, biometrics, and unrelated
Keychain items are excluded. It retains downloaded files, remote sync-provider copies, and backup files
saved outside Rama's app-data folder; deleting those requires a separate explicit action in the
download folder or provider. Backup files saved inside Rama's app-data folder are deleted by reset.
Backup locations are user-selected and are not tracked by Rama. If the selected download folder is
inside Rama's data folder, that folder and its path setting are retained.
Cookies and other profile site data can be cleared for all profiles independently of the cache.

## Melbourne 7 changes
- True squircle shapes (`rama/squircle.py`) on buttons and the dropdown.
- Accessible dropdown (`rama/combo.py`): keyboard, type-ahead, focus ring, filter box for long lists.
- Clipboard history encrypted at rest (`rama/vault.py`); legacy plain files migrate automatically.
- Note tags (`Edit Tags…`, search with `#tag`), Markdown/PDF export, Markdown import.
- Global search (Ctrl+Alt+F) across notes, reminders and clipboard.
- Tests: `python -m unittest discover tests` (panel smoke tests need PySide6: `QT_QPA_PLATFORM=offscreen`).

## Browser feature updates

- **Rama Command** (`Ctrl+K` or `Ctrl+Shift+P`): one fuzzy search across open tabs, browser commands, bookmarks, history, notes, reminders, clipboard history, and recently closed tabs. Prefix `>` shows commands only, `@` shows open tabs only; Enter opens in the current tab, `Shift+Enter` opens links in a new tab.
- **Tabs** (`Ctrl+Shift+A`): search and reorder open tabs, assign named groups, and browse recently closed tabs.
- **Phase 2 interface**: optionally show a vertical tab sidebar grouped by pinned state and existing tab groups; use Split View to keep the current page beside a selected open tab. Switching between already-loaded tabs is immediate (without a fade); restored lazy tabs still load on first activation.
- **Omnibox**: matches bookmarks as well as local history, safely evaluates basic arithmetic, and converts common length, mass, volume, and temperature units (for example `5 km to mi`). Currency expressions such as `10 EUR to USD` fetch a public rate table only when requested, cache it in app data for 12 hours, show the provider update time, and can display a stale cached result while refreshing. The typed query itself is not sent to the rate provider.
- **Shortcuts**: remap browser actions in Settings > Shortcuts. Duplicate sequences are rejected and defaults can be restored.
- **PiP and Reader Mode**: the floating PiP window has play/pause, return-to-tab, and close controls. If Reader Mode extracts little text, Rama asks before opening the simplified view. PiP remains Rama's floating window, not platform-native media PiP.
- **Reminders**: repeat daily or weekly, snooze, and receive a native notification when due.
- **Downloads**: search, filter by file type and status, and clear finished items by type.
- **Privacy**: set tracker-blocking and fingerprint-protection overrides per site; settings search jumps to matching controls.
- **Backup and sync**: note tags and file attachments travel with notes. Clipboard history and its encryption key can be included in encrypted backups. Sync files are encrypted with a shared passphrase; set the same passphrase on each device and keep it safe. If the clipboard encryption key is lost and no encrypted backup is available, clipboard history cannot be recovered.

Semantic page-content history search is not enabled: Rama continues to store/search history by title and URL only. Indexing page text needs an explicit opt-in and clear local-only, deletion, backup, and sync policies. Rama keeps the native OS window frame rather than replacing it with custom chrome. The macOS toolbar reserves space for traffic lights; other platforms do not inherit that inset and retain their native window controls and snapping behavior.

## Data recovery and encryption keys

- Save each encrypted backup's recovery key somewhere separate from the backup file. The recovery key can decrypt that backup if its passphrase is forgotten; losing both means the backup cannot be opened.
- Sync devices must use the same sync passphrase. Keep it before changing devices or reinstalling; encrypted remote data cannot be re-encrypted or recovered without the passphrase that encrypted it.
- Clipboard history has its own encryption key. Include clipboard history in an encrypted backup and keep that backup's recovery key safe. If the clipboard key is lost and no usable encrypted backup contains it, that clipboard history is unrecoverable.
- Legacy unencrypted sync documents contain readable data. Upgrade/migration should be done only after confirming the shared folder and local backup are safe.

## Performance and release validation

The on-demand dashboard is available at **Settings → Performance → Open
performance & resources dashboard**. This focused Qt Quick pilot reports
process-tree RSS, system-available memory, tab lifecycle counts, widget paint
intervals, interaction-to-next-paint latency, and Qt Quick frame-swap intervals.
Capture starts only while the dashboard is open and can be paused or cleared.
Only bounded numeric samples are kept in memory (up to 512 per measure); no
URLs, page text, input values, or widget names are captured. A widget paint
interval is not a display refresh measurement, and interaction-to-paint is not
proof that a frame was presented.

One process-scoped resource manager samples memory and tab counts. When the
existing lifecycle policy detects memory pressure, it continues to discard only
eligible clean, inactive pages; it does not kill processes or claim per-tab RSS.
QtWebEngine owns renderer scheduling and process sharing.

Run the local startup baseline from the repository root with:

```bash
python benchmarks/browser_benchmark.py --tabs 1 20 100 --output benchmark.json
```

The harness starts isolated sessions against a local test page and reports
startup/first-window-paint time, process RSS and process-tree RSS at first paint,
RSS sampled during the tab-activation sweep, tab-switch latency, initial and
repeat-load timing,
and a five-second idle CPU/battery sample. It records OS, CPU, PySide6,
Qt/QtWebEngine/Chromium versions, display refresh rate, and the configured GPU
setting. A window paint is not proof that input/navigation is ready; the report
marks interactive time as unmeasured. GPU configuration is not proof of
hardware activity; the report marks acceleration as unverified. The scenario
process-tree peak spans startup, activation, initial/repeat local loads and the
idle sample; it is not the memory footprint immediately after restore. Run on
each target OS/device and compare under the same display, power, and build
conditions. The harness uses HTTP/1.1 localhost pages and does not validate
HTTP/3/QUIC fallback, IPv6, TLS, proxy/PAC/VPN behavior, or packaged cache
reuse. `benchmarks/baselines/macos-arm64-qt6.12.json` is a local 1/20/100-tab
reference, not a cross-device performance guarantee. Once the isolated app
writes its complete report, the harness stops its process tree; this avoids
counting QtWebEngine shutdown lifetime as browser startup or user-facing work.

Restored inactive tabs are lightweight metadata placeholders. Their WebEngine
views and navigation are created on selection; pinned status, group, tab order,
active selection, and URLs remain in session snapshots. When system available
memory falls below the greater of 10% or 512 MiB (capped at 2 GiB), Rama checks
for background tabs idle at least 15 minutes and discards up to three per
30-second check using QtWebEngine lifecycle controls. Active, pinned, audible,
loading, split, internal, and detected-dirty pages are excluded. The setting is
available under **Settings → Performance**. A discarded tab reloads from its
saved URL when selected. The dirty tracker covers standard form controls and
contenteditable changes; site-specific unsaved JavaScript state may not be
detectable, so users should disable automatic cleanup for sites where that
state matters. QtWebEngine versions without lifecycle controls disable the
setting rather than falling back to an unsafe unload.

Renderer crashes preserve the affected tab's last URL and the active-tab
snapshot through the existing atomic session write. The recovery card warns
that unsaved website state may have been lost. The benchmark cannot substitute
for target-device checks of GPU rendering, high-refresh scrolling/video,
battery drain, or release-build networking and cache reuse. Hardware
acceleration remains enabled by default; validate actual GPU use, rendering
stability, and energy impact on supported Mac and Windows devices rather than
inferring them from the setting.

Light mode uses an off-white canvas, clear light cards and near-black text with
one restrained accent; dark mode uses lighter gray card/control surfaces over a
deeper canvas. Rama surfaces, toolbars, popups, scroll thumbs, and reader
controls are opaque; alpha fades, glass blur, and hover shadows are removed.
The existing **Reduce motion in Rama's interface** preference disables the
remaining geometry and position animations. On macOS, Rama also honors the
system Reduce Motion setting when Qt/AppKit exposes it.

`scripts/validate_release.py` checks the macOS arm64/Python 3.11 target, every
exact version in the release dependency lock, and tag-to-app version matching;
the same script runs in GitHub Actions before the build. The lock pins versions
but does not pin package hashes, and the PyInstaller output is not claimed to be
bit-for-bit reproducible. Release builds remain unsigned and unnotarized.

The benchmark and offscreen tests do not replace supported-device checks of
actual GPU use, high-refresh scrolling/video, battery impact, packaged cache
reuse, IPv6, TLS, HTTP/3 fallback, system proxy/PAC, or VPN behavior. The
benchmark baseline is a local reference, not a cross-device performance
guarantee; renderer recovery remains page-level best effort because Chromium
can share processes across tabs.
