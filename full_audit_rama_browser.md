# Rama Browser 8.0.0 — Full Technical Audit

**Audit date:** 2026-11-18
**Scope:** Complete source tree — `main.py`, all 60 `rama/` modules (~21,600 LOC), `Rama.spec`, release validation, benchmarks, test suite, packaging state, and live runtime verification of `dist/Rama/Rama`.
**Method:** Full reads of security/crypto/persistence-critical modules; structural review (docstrings, class/function maps, timer/resource grep) of every other module; static analysis of build/test infra; live launch of the packaged build.
**Checkout:** `~/Downloads/rama_browser_m7_macos` — not a git repository.

---

## Table of Contents

1. Executive Summary
2. What This Is (identity, stack, footprint)
3. Startup Sequence — What Runs, In What Order, On Which Thread
4. Complete Module Map — What Is Where, What Does What
5. Data Layer Deep Dive — Every File on Disk and Who Owns It
6. Security Architecture — Credentials, Crypto, Web Surface, Permissions
7. Backup & Restore — Format, Crypto, Pipeline, Failure Modes
8. Sync Engine — Protocol, Merge Semantics, Trust Model
9. Browser Core — Tabs, Profiles, WebEngine Lifecycle, Memory
10. UI & Feature Subsystems
11. Resource Usage Analysis — Timers, Threads, Memory, Disk, Network
12. Build, Packaging & Release Pipeline
13. Test Suite & Benchmark Harness
14. Findings Register (F1–F14)
15. Improvement Opportunities — Prioritized
16. Appendix: File Inventory with Sizes

---

## 1. Executive Summary

Rama Browser is a complete desktop web browser written in pure Python on **PySide6 6.12 / Qt 6.12 / Qt WebEngine (Chromium)**. Official target: **macOS 14+ on Apple silicon, Python 3.11.x**. It is not a wrapper or demo — it implements its own credential vault, an encrypted backup container format, a folder-based multi-device sync engine with three-way merge, a tracker blocker, per-site privacy controls, encrypted clipboard history, named profiles, workspaces, and a Qt Quick performance dashboard.

**Overall grade: B+ — strong engineering with one distribution-blocking issue (unsigned build) and a few structural debts.**

The codebase's defining trait is **defensive consistency**: nearly every mutating path uses atomic writes, snapshot/rollback, or never-overwrite-degraded-data semantics. The documentation is unusually honest about limitations. The crypto (backup format especially) is close to reference quality.

The weaknesses are equally clear: `browser.py` is a 2,887-line god object; the release is unsigned and unnotarized (which also causes the Keychain identity churn observed live); credential storage silently degrades to local key files when the OS keychain is unavailable; sync trusts whoever can write the folder plus the passphrase; and the test suite does not currently pass outside the pinned release environment.

**Finding counts:** 1 high, 4 medium, 9 low/informational.

---

## 2. What This Is

| Attribute | Value | Source |
|---|---|---|
| Product | "Rama Browser" v8.0.0, org "Ran Inc.", bundle id `com.rama.browser` | `version.py`, `config.py`, `Rama.spec` |
| Language/runtime | Python 3.11.x (release pin), PySide6 6.12.0, Qt 6.12, QtWebEngine | `requirements-release-macos-arm64.txt` |
| Size | ~22,200 LOC across 66 modules + `performance_dashboard.qml` | `wc -l` |
| Entry point | `main.py` → optional benchmark probe → `rama.app.main()` | `main.py`, `app.py` |
| Settings store | `QSettings("Ran Inc.", "RamaBrowser")` → `~/Library/Preferences/com.ran-inc.RamaBrowser.plist` | `app.py:280` |
| App data | `QStandardPaths.AppDataLocation` = `~/Library/Application Support/Ran Inc./Rama Browser` | `config.py` |
| Cache | `~/Library/Caches/Ran Inc./Rama Browser` | `config.py` |
| Legacy data dir | project-local `data/` — migrated with consent prompt | `config.py:LEGACY_DATA_DIR` |
| Build | PyInstaller onedir + `.app` bundle → `dist/Rama/Rama`, DMG via `hdiutil` | `Rama.spec` |
| Platform guard | arm64 + Python 3.11 + Qt 6.12 enforced in spec and validator | `Rama.spec`, `release_validation.py` |
| VCS | **None** — plain directory | observed |

### What it is *not*

- Not Chromium-fork-level: it rides Qt WebEngine's bundled Chromium; no custom network stack, no forked renderer.
- Not a password-manager-first product: passwords are a supporting feature; no TOTP, no SSH keys, no passkey *creation* (WebAuthn requests are delegated to the platform authenticator only).
- Not cross-platform: Windows/Linux explicitly unsupported.
- Not a synced-browser-clone: sync covers records (bookmarks/notes/tasks/history/clipboard/workspaces), never cookies, sessions, or profile binaries.

---

## 3. Startup Sequence — What Runs, When, On Which Thread

Traced from `main.py` and `app.py`. `startup_trace.py` emits JSONL stage timings when `RAMA_BENCHMARK_TRACE_STARTUP` is set (also used by the benchmark harness).

| # | Stage | Thread | Blocking? | Notes |
|---|---|---|---|---|
| 1 | `main.py`: env checks, optional faulthandler dumps, optional `StartupBenchmarkProbe` | main | no | probe is env-gated only |
| 2 | `QSettings` org/app set; benchmark mode forces IniFormat into isolated dir | main | no | prevents polluting real prefs |
| 3 | `configure_webengine_gpu()` — sets `QTWEBENGINE_CHROMIUM_FLAGS` if `disable_gpu` | main | must precede QtWebEngine import | deliberate ordering |
| 4 | `QApplication(sys.argv[:1])` construct | main | yes | GUI up |
| 5 | Deferred `from .browser import BrowserWindow` etc. | main | yes | keeps WebEngine import late so env flags apply |
| 6 | `_wipe_if_requested()` / `_wipe_all_personal_data_if_requested()` | main | yes, destructive-by-request only | full data reset flow |
| 7 | Legacy migration prompts (prefs→JSON, project `data/`→AppData) | main | modal dialogs possible | user consent required |
| 8 | `vault.cipher()` — **first Keychain touch**: provision/validate `data-encryption-key` | main | **yes — observed stall source** | local `.datakey` fallback |
| 9 | Store init: `HistoryStore`, `BookmarkStore`, `JsonStore`s, `ReminderScheduler`, `ClipboardHistory`, `DownloadManager`, `PasswordStore` (keyring backend probe) | main | partially | each does file I/O + possible keyring calls |
| 10 | `apply_theme()`, `make_profiles()` — main + incognito `QWebEngineProfile`, cookie filters, script injection | main | yes, heavy | Chromium profile dirs created here |
| 11 | `BrowserServices` (resource manager + metrics), `NewsFeed` (RSS timer), `SyncManager` (reads `sync_state.json`, providers) | main | light | background timers start |
| 12 | Session restore per `startup_action` pref (last session / homepage / new tab) | main | lazy tabs help | `DeferredTab` avoids view alloc |
| 13 | Benchmark probe / first-run setup / sync onboarding dialogs | main | modal possible | |
| 14 | `app.exec()` | main | event loop | |

**Startup cost drivers:** QtWebEngine profile construction (Chromium init), Keychain round-trips (`keyring` backend probe + vault key + sync secret + password-store index loads), JSON store loads (10+ files), session restore. The intermittent multi-second stall documented in the project briefings sits in stage 8–9 (keyring), consistent with what we observed: first launch after deleting the Keychain item still completed and minted a new item.

**Threads at runtime:** Qt main (GUI + WebEngine UI-side), Chromium IO/renderer/GPU processes (separate processes), `QThreadPool` workers for sync file I/O and rate lookups, `QRunnable` news fetch. No Python threads besides Qt's.

---

## 4. Complete Module Map — What Is Where, What Does What

Every file in `rama/`, grouped by layer. LOC from `wc -l`.

### 4.1 Foundation (no Qt widgets)

| File | LOC | Purpose |
|---|---|---|
| `__init__.py` | 4 | Package docstring only |
| `version.py` | 3 | `VERSION = "8.0.0"` without GUI imports |
| `config.py` | 67 | Constants: app name, geometry, paths (`DATA_DIR`, `CACHE_DIR`, `LEGACY_DATA_DIR`), caps (`MAX_CLIPS`, `MAX_HISTORY`), engine list, theme keys |
| `state.py` | 26 | Process-wide mutable singletons (`S` settings, `PROFILE`, `WEB_PROFILES`, stores, `WINDOWS`, `BLOCKER`, `SYNC`, `SERVICES`, `QUITTING`, `THEME`…) |
| `util.py` | 169 | `bind()` (PySide signal-arg fix), `pref_*`/`set_json` QSettings helpers, `new_id()` UUID4, `url_from_text()` omnibox parser, `is_internal()`, `home_url()`, `human_size`, `short` |
| `repository.py` | 134 | `Repository`: atomic `write_text/write_bytes` (mkstemp+`os.replace`), `read_json`, `copy_tree_missing` (no symlinks, `filecmp` verify), `normalize_record(s)` (UUIDv4 IDs, UTC timestamps, tombstones, ID remapping) |
| `startup_trace.py` | 61 | `trace()`/`timed_stage()` JSONL stage events, env-gated |
| `release_validation.py` | 104 | CLI: validates lockfile versions, platform, `VERSION`↔tag match; `main()` for CI |

### 4.2 Persistence & stores

| File | LOC | Purpose |
|---|---|---|
| `stores.py` | 595 | `JsonStore` (debounced 500 ms flush, tombstones, encrypted-store support, `.undecryptable` preservation), `HistoryStore`, `BookmarkStore`, `ClipboardHistory` (SHA-1 dedupe, 50k-char cap, encrypted PNG images, `copy_secret` 30 s wipe), `flush_all_stores()` |
| `vault.py` | 639 | Fernet cipher for at-rest data; keychain→`.datakey` fallback state machine; `MAGIC`/`IMAGE_MAGIC` token formats; sync-secret storage (`sync-passphrase` account / `.syncsecret`); `derive_sync_key` scrypt; strict key validation, never-overwrite-corrupt-data |
| `security.py` | 531 | `PasswordStore` (keychain primary + `LocalCredentialVault` fallback + index merge/tombstones), `Auth` (LocalAuthentication/Touch ID + fallback dialog), `PASSWORD_JS` + `Bridge` + `webchannel_source()` autofill bridge |
| `credential_store.py` | 49 | Benchmark read-only guard around `keyring` set/delete |
| `local_credentials.py` | 120 | Standalone Fernet password vault (`passwords.local.enc` + `.passwords.local.key`), atomic writes, strict record validation |
| `passkeys.py` | 54 | WebAuthn request controller; delegates to platform authenticator; fails closed |
| `note_assets.py` | 225 | Note attachment store under `notes_assets/<note_id>/`; strict filename regex, traversal-proof `asset_path()`, atomic asset-tree snapshot/restore, base64 embed/decode for backup/sync transport |
| `workspaces.py` | 142 | Workspace records (name + tab snapshots per profile); `update_active`, rename/delete/profile-rename hooks |
| `recent_tabs.py` | 120 | Recently-closed persistence (`recent_tabs.json`), retention limit, `clear_since` |
| `data_lifecycle.py` | 294 | Read-only inventory (`inventory_entries`), size walks (`dir_size`-style `_paths_size`), backup verification (`verify_backup` full decrypt+validate), category status, `clear_records` |
| `profile_access.py` | 81 | Per-profile password gate: `_derive` (scrypt/Argon2id-style KDF per README), verify/set/clear, `request_unlock` dialog |

### 4.3 Backup & sync

| File | LOC | Purpose |
|---|---|---|
| `backup.py` | 1,315 | `.ramabackup` format: MAGIC + JSON header (AAD) + AES-256-GCM payload; DEK wrapped by Argon2id from passphrase AND recovery key; separate vault-password blob; streaming decrypt with 512 MiB caps + decompression-bomb guard; `validate`, `create_backup`, `decrypt_to_staging`, `restore` (stage→snapshot→apply→verify→rollback), `merge_list` semantics, `snapshot_current`, category previews |
| `syncing.py` | 556 | Pure-Python sync engine: per-device change tracker `{h,m,d,b}`, three-way merge (descendant detection, edit-beats-delete, conflict copies with deterministic UUIDs, 90-day tombstones), `encrypt_doc`/`decrypt_doc` (scrypt+AES-GCM, AAD=device), `validate_doc`, `FolderProvider` (local/iCloud/Drive folders), `detect_icloud`/`detect_gdrive` |
| `sync_ui.py` | 926 | `SyncManager` (QThreadPool I/O + UI-thread merge, debounce, schedule, passphrase-change guard with rollback), `BackupDialog`, `RestoreDialog` (staged unlock→pick→merge/replace→auto-rollback), `RecoveryKeyDialog` (forced re-entry, cannot dismiss), settings section builder, first-run onboarding |

### 4.4 Browser core

| File | LOC | Purpose |
|---|---|---|
| `browser.py` | 2,887 | `BrowserWindow` god object: actions/shortcuts, UI build, tab lifecycle (add/close/reorder/pin/groups/lazy), session snapshot/restore, navigation, find bar, permissions (`ask_permission`), password candidate pipeline, context menus, PiP, reader, workspaces, profile switching, downloads hookup, shutdown |
| `widgets.py` | 515 | `DeferredTab` (lazy tab placeholder), `RoundedWebView`, `RamaPage` (internal `rama://`/`reader://` command routing + permission/passkey/password hooks), `AddressBar`, `TabBar`, `CardList`/`CardGrid`, `DueEdit`, `ListDialog` |
| `profiles.py` | 629 | `ProfileBook` (named profiles, legacy storage migration), `get_profile`/`make_profiles` (per-profile `QWebEngineProfile` with isolated storage/cache + cookie filters), injected scripts (dirty-tracker MAIN_WORLD, scrollbar MAIN_WORLD, password bridge APP_WORLD, fonts, fingerprint/privacy), `cookie_allowed` policy, spellcheck dictionary discovery |
| `blocker.py` | 170 | `Blocker(QWebEngineUrlRequestInterceptor)`: ~90-domain tracker list + custom list, third-party subresource blocking, DNT header, opt-in HTTPS upgrade, per-site overrides, bounded 200-entry host-only log; IO-thread-safe (plain attributes only) |
| `downloads.py` | 225 | `DownloadManager`: pause/resume/cancel, persisted `downloads.json`, speed sampling, `retry` via `page.download`, `open_file`/`reveal`/`delete_file`, type classification |
| `navigation.py` | 13 | `resolve_navigation_url` wrapper |
| `navigation_ui.py` | 189 | `NavigationButtonEditor` — customizable toolbar button visibility/order |
| `omnibox.py` | 217 | Safe calculator (`ast` whitelist, no eval), unit conversion, currency rates (cached 12 h, background `QRunnable` fetch, never sends query) |
| `pip.py` | 131 | Picture-in-Picture: moves page into always-on-top `PipWindow`, restores on exit |
| `reader.py` | 206 | Reader mode: JS extraction, prefs, `build_page` clean view, TTS hooks |
| `docviewer.py` | 358 | Unified PDF/RTF/TXT/MD viewer panel with toolbar/zoom/pages; `rtf_to_html` converter |
| `mac_gestures.py` | 135 | `MacGestureController`: swipe nav, pinch zoom, rotate, tab search via private API/NSEvent monitors |
| `memory_policy.py` | 58 | Conservative tab discard: `can_discard` (clean, idle ≥15 min, not active/pinned/audible/loading/split), `lifecycle_supported`, memory-pressure probe |
| `services.py` | 87 | `BrowserResourceManager` (QtWebEngine lifecycle calls when supported) + `BrowserServices` facade |
| `performance.py` | 123 | `UiPerformanceRecorder`: bounded in-memory numeric samples, opt-in |
| `performance_dashboard.py` | 189 + `.qml` | Qt Quick dashboard dialog + `PerformanceDashboardBackend` bridge |
| `benchmarking.py` | 244 | `StartupBenchmarkProbe`: opt-in startup/tab-switch/idle measurement used by `benchmarks/browser_benchmark.py` |
| `system_monitor.py` | 142 | Net/CPU/GPU sampling (psutil + sysctl), toolbar buttons, stats dialog |

### 4.5 UI layer

| File | LOC | Purpose |
|---|---|---|
| `panels.py` | 301 | `Panel` base + `DownloadsPanel` + quick note/task helpers |
| `panel_registry.py` | 20 | Panel name→class registry |
| `notes_panel.py` | 994 | Notes: profile card, search, list, `RichEdit` editor, tags/links/attachments, import/export |
| `tasks_panel.py` | 801 | Reminders: categories, custom lists, recurrence, snooze, `TaskSearch` |
| `clipboard_panel.py` | 130 | Clipboard history card grid |
| `settings_panel.py` | 1,088 | Settings cards, password manager UI, passkeys UI, site-permission manager, `generate_password`, `permission_default` |
| `account_panel.py` | 716 | User app: profile management, stats, sync/backup section mount, data portability |
| `history_ui.py` | 260 | History dialog: search/filter/time-range, selective clear |
| `globalsearch.py` | 110 | Cross-store search (notes/tasks/clipboard text) dialog |
| `workspace_ui.py` | 118 | Workspace manager dialog |
| `tab_ui.py` | 326 | `VerticalTabsPanel`, `OpenTabsDialog`, `RecentlyClosedDialog` |
| `profile_ui.py` | 153 | `ProfileEditor`, `ProfileManager`, `first_run_setup` |
| `popups.py` | 905 | Animated popups: `AddressDropdown` (suggestions), `TabsDropdown`, `ProfileMenu`, `DownloadButton`, squircle painting helpers |
| `appearance.py` | 287 | Font/accent manager dialogs, tint helpers |
| `themes.py` | 558 | Dark/Light/System/Classic theme engine, `resolve_theme_name`, `apply_theme`, accent mixing |
| `fonts.py` | 99 | UI font + page font override state, `build_font_js` |
| `motion.py` | 158 | Spring/elastic/smooth animation helpers, `pop_window`, `crossfade_to`, reduced-motion aware |
| `squircle.py` | 165 | True-squircle (superellipse) path painting for frames/buttons |
| `combo.py` | 293 | `RamaCombo` custom dropdown used everywhere |
| `scrollbar.py` | 562 | Transient overlay scrollbar + `NativeScrollbarController` |
| `notify.py` | 100 | macOS notifications (`osascript`), sounds (`afplay`), `speak`/`look_up`/`stop_speaking`, `install_web_presenter` (window.close→hide hook) |
| `reminders.py` | 67 | `ReminderScheduler` QTimer + recurrence `next_due` |
| `news.py` | 61 | RSS headline feed for start page, 15-min refresh |

---

## 5. Data Layer Deep Dive — Every File on Disk and Who Owns It

Observed live at `~/Library/Application Support/Ran Inc./Rama Browser/` plus `~/Library/Preferences/com.ran-inc.RamaBrowser.plist`.

### 5.1 Plain JSON stores (unencrypted)

| File | Owner | Contents | Write pattern |
|---|---|---|---|
| `bookmarks.json` | `BookmarkStore` (`stores.py`) | bookmark records, folders, tombstones | debounced flush |
| `history.json` | `HistoryStore` | visit records (url/title/time), capped `MAX_HISTORY` | debounced flush |
| `session.json` | `browser.save_session()` | array of window snapshots (tabs, groups, active, profile, workspace) | 1 s debounce, atomic |
| `recent_tabs.json` | `recent_tabs.py` | closed-tab entries, retention-limited | immediate atomic |
| `downloads.json` | `DownloadManager` | download records + state | on change |
| `news.json` | `news.py` | cached RSS headlines | on refresh |
| `clipboard.json` | `ClipboardHistory`/`JsonStore` | clipboard metadata; **text encrypted in-record**, images encrypted files | debounced flush |
| `notes.json` | `JsonStore` via `state.NOTES` | note records (title/html/tags/attachments metadata) | debounced flush |
| `tasks.json` | `JsonStore` via `state.TASKS` | task records | debounced flush |
| `workspaces.json` | `JsonStore` via `state.WORKSPACES` | workspace records | debounced flush |
| `profiles.json` | `ProfileBook.store` | profile id/name/color | immediate |
| `sync_state.json` | `SyncEngine` | per-device change tracker + log + last_sync | atomic on merge |
| `task_lists` | `state.S` QSettings or `TASK_LISTS` JsonStore | reminder lists | varies |

### 5.2 Encrypted / secret material

| File | Format | Key |
|---|---|---|
| `passwords.local.enc` | Fernet blob of JSON password records | `.passwords.local.key` (same dir) |
| `.passwords.local.key` | Fernet key bytes | n/a — sits beside ciphertext |
| `.datakey` | Fernet key for clipboard vault | fallback when Keychain unavailable |
| `.syncsecret` | Fernet-encrypted sync passphrase | encrypted under clipboard/data key |
| `clips/*.png` | `RAMAIMG1:` + Fernet image bytes | clipboard key |
| `notes_assets/<note>/<file>` | raw attachment bytes | filesystem perms only |
| `profiles/<id>/`, `QtWebEngine/`, `profile/` | Chromium storage (cookies, localStorage, cache) | Chromium's own encryption (OS keychain-backed on macOS for cookies in Chromium builds) |

### 5.3 Keychain items (macOS)

| Service | Account | Contents |
|---|---|---|
| `Rama Browser` | `data-encryption-key` | Fernet key for clipboard vault (created/managed by `vault.py`) |
| `Rama Browser` | `sync-passphrase` | sync passphrase (optional) |
| `Rama Browser` | `<profile_id>\|<origin>\|<user>` or `<origin>\|<user>` | saved website passwords via `keyring` |

### 5.4 Integrity properties

- **Atomicity:** all JSON/byte writes via `Repository` (temp file + `os.replace` in same directory). Session, stores, sync docs, backup staging all follow this.
- **Tombstones:** deletions are `is_deleted` records propagated through sync/backup; `JsonStore` materializes them on flush.
- **Corruption posture:** encrypted stores that fail to decrypt are **preserved** as `*.undecryptable` and never overwritten; malformed plaintext JSON raises loudly.
- **ID discipline:** records normalized to UUIDv4 with `id_mapping` for referential fixups (tasks→lists, notes→assets, profiles→dirs, sessions→profiles).

---

## 6. Security Architecture

### 6.1 Credential storage (`security.py`, `local_credentials.py`, `vault.py`)

`PasswordStore` is a **dual-backend** design:

- **Primary:** macOS Keychain via `keyring` (generic passwords, service `"Rama Browser"`). Per-profile accounts use `<profile_id>|<origin>|<user>`; legacy unscoped `<origin>|<user>` still read.
- **Fallback:** `LocalCredentialVault` — `passwords.local.enc` Fernet blob keyed by `.passwords.local.key`.
- **Index merge:** keychain index (`pw_index` in QSettings) and local index (`pw_index_local`) are merged; `deleted` tombstones prevent deleted passwords resurrecting from the other backend.
- `Auth.check()` gates sensitive ops (password reveal, backup inclusion, autofill) behind **LocalAuthentication/Touch ID**; falls back to a confirm dialog when biometrics unavailable — the fallback is click-through, documented.
- `generate_password`/`strength` live in `settings_panel.py`.

`vault.py` manages the **data-encryption key** (clipboard + image vault + sync-secret wrapping):

- Key resolution order: validated Keychain item → local `.datakey` (preferred once it exists — survives Keychain resets) → mint new random Fernet key, write Keychain, verify by re-read, then write local copy.
- `key_status()` returns a rich state object (`source`, `keychain_available`, `local_key_exists`, `protected_data_exists`, `sync_secret_exists`…) used by `app._warn_keychain_fallback` to show the warning dialog **only when it matters** (protected data exists and Keychain is unavailable/changed).
- Failure modes are explicit exception types (`MissingDataKeyError`, `InvalidDataKeyError`, `DataAuthenticationError`, `CorruptProtectedDataError`) — never silent.
- Sync passphrase stored in Keychain `sync-passphrase` or `.syncsecret` (itself Fernet-encrypted under the data key, with plaintext→encrypted migration).

### 6.2 Password capture & autofill (highest-risk feature)

Flow: `PASSWORD_JS` (isolated `APP_WORLD` QWebChannel) → `Bridge.submitted()` → `BrowserWindow.queue_password_candidate()` → `confirm_password_candidate()` → `offer_save()` → `_offer_dialog()` → `PasswordStore.save()`.

Controls verified in `browser.py:2279-2401` and `security.py`:

- **World isolation:** bridge object exists only in `APP_WORLD`; page JS cannot see or tamper with it.
- **Origin policy:** candidate origin must be `https://` (or `http://localhost`), host+scheme must match the view's *current* URL, inputs capped (password ≤4096, user ≤1024).
- **Success confirmation:** candidate held ≤120 s; cleared if a password form reappears or origin changes; offer only fires after the form disappears (login-success heuristic).
- **Dedup/consent:** `_last_offer` triple-dedupe, `pw_never` per-origin suppression, explicit "Save/Update/Not now/Never" dialog.
- **Autofill:** `lookup_credentials()` requires `https`/localhost, non-private window, `autofill` pref, and `Auth.check()` per fill; `auto_signin` (opt-in) auto-submits at most once per 60 s per origin.
- **Private mode:** all of the above disabled when `self.private`.

Residual risks: password transits page JS context briefly (inherent); `_fallback` auth is click-through on non-Touch-ID systems; `auto_signin` trades security for convenience (opt-in, rate-limited).

### 6.3 Web-facing surface

| Surface | Control |
|---|---|
| Internal schemes `rama://`, `reader://` | `RamaPage` routes only whitelisted hosts (`save`, `action`, `act`); `handle_internal` whitelists commands; excluded from history via `is_internal()` |
| Permissions | `ask_permission`: PERM_TEXT prompts, `PERM_AUTO` minimal whitelist, per-site remember (`profile_perms` keyed by profile), legacy migration for default profile, incognito never persists, `permission_default` policy in settings |
| Downloads | Chromium-sanitized filenames; save dialog or `unique_path`; `open -R`/`QDesktopServices` only — no shell strings |
| Context menu | standard `QWebEnginePage.WebAction`s; "Fill Saved Login" gated by `P.available and not private` |
| HTTPS upgrade | opt-in, main-frame http→https, skips localhost/127.0.0.1/::1/.local/port-80-only |
| Tracker blocking | third-party subresources only; main-frame never blocked; host+type-only log (200 cap, memory-only) |
| Cookies | third-party blocked by default with per-site overrides; incognito always blocks + `NoPersistentCookies` |
| Fingerprint reduction | opt-in/per-site; masks hardwareConcurrency/deviceMemory/languages/WebGL vendor+renderer only — honestly scoped |

### 6.4 Crypto inventory

| Use | Primitive | Parameters |
|---|---|---|
| Clipboard/password/local vault | Fernet (AES-128-CBC + HMAC-SHA256) | random 32-byte key |
| Backup payload | AES-256-GCM | random 256-bit DEK, zlib-compressed, header-as-AAD |
| Backup key wrap | Argon2id | 3 iter / 4 lanes / 64 MiB / 32-byte |
| Recovery key | 160-bit base32, formatted groups | shown once, forced re-entry |
| Sync docs | AES-256-GCM | scrypt(secret, per-doc random salt, n=2¹⁴,r=8,p=1) → 32-byte key; AAD=`rama-sync-v1:<device>` |
| `derive_sync_key` | scrypt | n=2¹⁴, **fixed salt** `b"Rama Browser clipboard sync v1"` (needed for cross-device determinism) |
| Profile passwords | `_derive` KDF (scrypt-family per README) | per-profile salt |
| Dedupe hashes | SHA-1 (clipboard dedupe, sync `rec_hash`) | non-security use |

No `eval`/`exec`/`os.system`/`shell=True`/`pickle`/`yaml.load` anywhere in `rama/` (verified by grep; `omnibox.calculate` uses `ast` whitelist). `subprocess` uses list-form only (`afplay`, `open -R`).

---

## 7. Backup & Restore (`backup.py` — 1,315 LOC)

### 7.1 Container format

```
MAGIC (b"RAMABACKUP\x01") | u32 header_len | JSON header | AES-256-GCM ciphertext
```

- Header carries: version, created timestamp, app version, categories, wrapped DEK (passphrase + recovery key), vault blob metadata, per-category counts/sizes. Header is **AAD** — tampering invalidates GCM.
- DEK: random 256-bit, wrapped twice via Argon2id (passphrase-derived and recovery-key-derived).
- Payload: `zlib.compress(canon(payload))` → AES-256-GCM encrypt.
- Password vault: separate AES-256-GCM blob under its own Argon2id-wrapped key (vault password).

### 7.2 Security properties verified

- Streaming decrypt (`_decrypt_stream`) with caps: 512 MiB file, 1 MiB header, payload limits; `_decompress_limited` incremental inflate — decompression-bomb safe.
- GCM tag verified at finalize; post-read tamper check (`stream.read(16) != tag or stream.read(1)`).
- `validate()` strict: exact key sets, type checks, category allowlist, KDF/cipher pinning, wrapped-key shape — **before plaintext touches disk**.
- `decrypt_to_staging` → 0700 tempdir; plaintext never lands in DATA_DIR until validated.
- Restore pipeline: decrypt → validate → stage → `snapshot_current` (`.rollback/`, keeps 5) → apply categories → **verify** → auto-rollback on any failure (incl. notes-asset secondary rollback).
- Merge mode: non-destructive (newer `time`/`updated_at` wins, never deletes); replace mode requires explicit confirmation.
- `SETTINGS_EXCLUDE` strips credential indexes, session, geometry, sync/backup internals, machine IDs from exports.
- Clipboard restore re-encrypts images from backup key → local key (`reencrypt_image_bytes`); keys never persist in plaintext.
- `RecoveryKeyDialog`: forced re-entry match + "saved it" checkbox; `reject()` is a no-op — cannot be dismissed accidentally.

### 7.3 Weaknesses

- Argon2id params moderate (64 MiB good; 3 iter standard).
- No signature — authenticity = passphrase possession (correct for the design).
- `snapshot_current` writes `_settings.json` **plaintext** into `.rollback/` (non-excluded settings only; app-data dir is user-private — low risk).
- No forward secrecy (inherent to file backups).

---

## 8. Sync Engine (`syncing.py` + `sync_ui.py`)

### 8.1 Protocol

- Shared folder (local/drive/iCloud/Drive via `FolderProvider`): `<folder>/RamaSync/devices/<device-id>.json`.
- Each device writes **only its own file** → no write conflicts by construction.
- New docs encrypted: `encrypt_doc` = scrypt(secret, random salt) → AES-256-GCM, AAD binds device id, zlib-compressed JSON.
- Legacy plaintext docs auto-detected, migrated with user-visible warning.

### 8.2 Merge semantics (`SyncEngine.merge`)

- Per-record tracker `{h: sha1(canon(rec)), m: mtime, d: tombstone, b: base-hash}`.
- Three-way rules: single-side change wins; both-changed → newer wins + loser kept as deterministic "conflict copy" (UUIDv4-shaped ID derived from key+hash → all devices dedupe identically); edit-beats-delete; deletions as tombstones (90-day TTL).
- `merge()` snapshots tracker + all category data before applying; restores on exception; rollback failure raises `RuntimeError` with both errors.
- `validate_doc` rejects malformed docs before any local merge; per-file errors abort the whole read (fail-closed).

### 8.3 `SyncManager` (UI side)

- Folder I/O on `QThreadPool` (`_Job`/`_Bridge` queued signals back to UI thread); merge on UI thread.
- Debounced 20 s push on local changes; periodic `sync_interval` (default 5 min); `write_on_quit` best-effort synchronous publish.
- Clipboard sync only when `current_key() == derive_sync_key(secret)` — skips otherwise (status message explains).
- Passphrase-change guard: refuses while encrypted history may exist on any reachable provider; full rollback of key+secret+clipboard re-encrypt on failure.

### 8.4 Trust model — the honest caveat

Sync docs are **authenticated but not authorized**: anyone who can write the folder *and* knows the passphrase can inject arbitrary structurally-valid records into peers (phishing bookmark, malicious note attachment metadata). Anyone with folder write but no passphrase can delete/rollback device files (availability attack, undetectable). `validate_doc` is structural only. This is inherent to "any folder" sync; the README partially discloses it — recommend strengthening the wording (see F3/F13).

---

## 9. Browser Core

### 9.1 `browser.py` — the god object (2,887 LOC, ~180 methods)

Internally organized with banner sections: constants/permissions → session helpers → `BrowserWindow` (actions → UI build → tab lifecycle → navigation → find → context menus → permissions → password pipeline → session snapshot/restore → shutdown → workspaces/profiles).

Notable mechanics:

- **Tabs:** `views` dict id→view; pinned section; tab groups with colors/collapse; `DeferredTab` lazy placeholders; `tabbar` signals blocked during bulk restore; `apply_tab_order` keeps pinned first; lazy restore default-on (`lazy_tabs`).
- **Session:** `save_session()` snapshots all non-private windows (1 s debounce); `snapshot()` captures url/title/pinned/group/active/profile/workspace; `restore()` rebuilds with lazy tabs; session survives renderer crashes via `_recovery_url`/`_memory_discarded_url` fallbacks.
- **Memory:** `_check_memory_pressure` every 30 s → `memory_policy.can_discard` (clean, idle≥15 min, max 3/30 s, excludes active/pinned/audible/loading/split/dirty) → discard or reload-card on crash.
- **Permissions:** `ask_permission` (see §6.3).
- **Password pipeline:** `queue_password_candidate`/`confirm_password_candidate`/`offer_save`/`lookup_credentials` (see §6.2).
- **Internal commands:** `handle_internal` whitelists `rama://`/`reader://` actions.
- **Shutdown:** `quit_app`/`closeEvent` — warns on active downloads, saves session, removes gesture monitors, closes devtools, `schedule_session_save`.

**Assessment:** correct and careful, but the concentration is the single biggest maintainability risk (F4). Any change to tabs, permissions, or passwords touches one file.

### 9.2 `profiles.py` — web profiles & injection

- `ProfileBook`: named profiles `{id,name,color}`; first-run seeds "Me"; legacy single-profile `profile/` storage migrated non-destructively into `profiles/<id>/` via `copy_tree_missing`.
- `get_profile`/`make_profiles`: per-profile `QWebEngineProfile("rama-<id>")` with isolated `setPersistentStoragePath`/`setCachePath`; incognito = unnamed off-the-record profile + `NoPersistentCookies` + unconditional third-party-cookie block.
- Cookie policy: `cookie_allowed`/`_cookie_filter_request` — first-party always allowed; third-party per global pref + per-site overrides (longest-suffix match); private profile forces block.
- Injected scripts, world-correct: dirty-tracker MAIN_WORLD (unsaved-changes detection for close prompts), scrollbar MAIN_WORLD (overlay scroll metrics → `console.log('RAMA_SCROLL:…')` → `RamaPage.javaScriptConsoleMessage`), password bridge APP_WORLD, fonts MAIN_WORLD, fingerprint/privacy MAIN_WORLD. Scripts re-installed on profile/settings change; stale copies removed by name first.
- `find_webengine_dictionaries` locates Chromium `.bdic` files across packaged/dev layouts; spellcheck enabled only when found.

### 9.3 `blocker.py` — request interception

- Runs on Chromium **IO thread** → touches only plain Python attrs (no Qt objects) — correct threading.
- Blocks third-party subresource requests whose host suffix-matches ~90 tracker domains + user list; skips main-frame; per-site `block_trackers` override; self-domain exemption.
- DNT header on all requests when enabled; HTTPS upgrade main-frame http→https (opt-in, port/scheme/localhost guards).
- `recent_blocked` deque(200) stores `{time, request_host, first_party_host, resource_type}` — **no URLs/paths** — privacy-preserving telemetry.

### 9.4 `widgets.py` — view/page layer

- `DeferredTab`: placeholder widget for unrestored tabs — the key to 100+-tab session claims.
- `RamaPage(QWebEnginePage)`: routes `rama://`/`reader://` to `handle_internal`; forwards permission requests → `ask_permission`; passkey requests → `PasskeyController`; password bridge messages → candidate pipeline; `javaScriptConsoleMessage` parses `RAMA_SCROLL:` for overlay scrollbar; `recentlyAudible`/`isPlayingAudio` exposed for memory policy.
- `RoundedWebView`, `AddressBar` (omnibox), `TabBar`, card widgets, `ListDialog`, `DueEdit`.

### 9.5 `downloads.py`

`handle()` → unique path or save-dialog → records inserted → live map for pause/resume/cancel → state machine persisted; speed via byte-delta sampling; `retry` re-issues `page.download(QUrl)`; `delete_file` keeps record for retry; `reveal` uses `open -R` (list-form subprocess).

### 9.6 Supporting core modules

- `navigation.py`/`navigation_ui.py`: URL resolution + toolbar-button editor.
- `omnibox.py`: AST-whitelisted calculator (no eval), unit conversion, currency rates via cached background fetch (never sends query).
- `pip.py`: moves page into always-on-top window; honest "not native PiP" docs.
- `reader.py`/`docviewer.py`: extraction + unified document viewer.
- `mac_gestures.py`: trackpad gestures.
- `memory_policy.py`/`services.py`: discard policy + QtWebEngine lifecycle service when supported (disabled otherwise — no unsafe fallback).
- `performance.py`/`performance_dashboard.*`/`benchmarking.py`/`system_monitor.py`: opt-in metrics, Qt Quick dashboard, benchmark probe, net/CPU/GPU sampling.

---

## 10. UI & Feature Subsystems

| Subsystem | Files | Notes |
|---|---|---|
| Panels framework | `panels.py`, `panel_registry.py` | `Panel` base, registry, quick-add helpers |
| Notes | `notes_panel.py` (994), `note_assets.py` | Rich text, tags, links, attachments (traversal-proof store), MD/PDF import/export |
| Tasks/Reminders | `tasks_panel.py` (801), `reminders.py` | Lists, recurrence, snooze, native notifications |
| Clipboard | `clipboard_panel.py`, `stores.ClipboardHistory` | Encrypted history, image clips, `copy_secret` wipe |
| Settings | `settings_panel.py` (1,088) | Cards, password manager, passkeys, site permissions, `generate_password` |
| Account/User | `account_panel.py` (716) | Profiles, stats, sync/backup mount, portability |
| History | `history_ui.py` | Search/filter/range/selective-clear |
| Global search | `globalsearch.py` | Notes/tasks/clipboard text only (no page-content indexing — deliberate privacy choice) |
| Workspaces | `workspaces.py`, `workspace_ui.py`, `tab_order.py`, `tab_ui.py` | Named window setups, vertical tabs, open/recent dialogs |
| Profiles UI | `profile_ui.py`, `profile_access.py` | Editor/manager, per-profile password gate |
| Appearance | `themes.py` (558), `appearance.py`, `fonts.py`, `motion.py`, `squircle.py`, `combo.py`, `scrollbar.py`, `popups.py` (905) | Theme engine, font/accent managers, animation helpers, custom dropdowns, overlay scrollbars |
| Notifications | `notify.py` | `osascript` notifications, `afplay` sounds, `say` TTS, `look_up` |
| News | `news.py` | RSS feed, 15-min timer |

No additional security concerns found in UI modules beyond those covered; panel code is conventional Qt Widgets + stylesheet.

---

## 11. Resource Usage Analysis

### 11.1 Timers (all QTimer, main thread)

| Timer | Interval | Owner | Cost |
|---|---|---|---|
| Session save debounce | 1 s single-shot | `browser.py` | trivial |
| Memory-pressure check | 30 s | `browser.py` | psutil/system probe; cheap |
| Monitor sample | 1 s | `browser.py` | `sample_system` (psutil + sysctl) per window — **see note** |
| Store flush debounce | 500 ms | `JsonStore` per store | JSON serialize+write on change only |
| Clipboard wipe | one-shot N s | `stores.copy_secret` | trivial |
| Password candidate expiry | 120 s single-shot | `browser.py` | trivial |
| Sync interval | user (1–60 min) + 20 s debounce | `sync_ui.py` | folder I/O on worker thread |
| News refresh | 15 min + 1.5 s initial | `news.py` | network fetch on worker |
| Reminder scheduler | computed interval | `reminders.py` | trivial |
| Scrollbar hide/scan | ~700 ms scan + hide delay | `scrollbar.py` | per-webview overlay |
| Profile spinner | 16 ms | `browser.py` | only while loading |
| Dashboard refresh | 1 s | `performance_dashboard.py` | only while open |
| Benchmark watchdog | 60 s | `benchmarking.py` | env-gated only |

**Note on monitor timer:** `browser.py:701` creates a **per-window** 1 s `sample_system` timer — with N windows, N samples/sec of psutil/sysctl calls. Cheap per call but worth consolidating to a single shared sampler if many windows are typical.

### 11.2 Threads & processes

- **Main:** GUI + all Qt objects + WebEngine UI-side.
- **Chromium child processes:** renderer per tab (site isolation), GPU, network service — managed by QtWebEngine; `services.py` can request lifecycle pauses when supported.
- **QThreadPool workers:** sync folder I/O (`_Job`), currency-rate fetch (`_RateWorker`), RSS fetch — all short-lived, results marshalled via queued signals.
- **No raw Python threads** — everything rides Qt's threading.

### 11.3 Memory

- `DeferredTab` avoids WebEngine view allocation for restored inactive tabs — the biggest lever for session-restore footprint.
- `memory_policy` discards clean idle background tabs under pressure (conservative: ≥15 min idle, ≤3 per check, many exclusions).
- Clipboard history capped (`MAX_CLIPS`), history capped (`MAX_HISTORY`), sync log capped (100), blocker log bounded (200), performance samples bounded (512).
- Per-profile `QWebEngineProfile`s each carry Chromium overhead — profiles are lazy (`get_profile` on first use) but once created they persist for app lifetime.

### 11.4 Disk I/O patterns

- Debounced JSON flushes (500 ms) coalesce edits; atomic writes prevent torn files.
- Clipboard images stored as encrypted PNGs under `clips/`; dedupe by SHA-1.
- Note assets raw under `notes_assets/`; cleanup on note delete.
- Sync writes one JSON per device per sync; backups stream to disk.
- `data_lifecycle.inventory_entries`/`_paths_size` walk trees — read-only, on-demand.

### 11.5 Network

- Omnibox: search URL, currency-rate table (12 h cache), unit conversion local.
- News: RSS fetch every 15 min.
- Sync: filesystem only (folder providers).
- Everything else is Chromium's own networking.

### 11.6 What actually consumes resources (ranked)

1. **Chromium renderers** — dominant; per-tab processes, mitigated by lazy tabs + memory policy.
2. **Per-window 1 s `sample_system`** — minor but multiplies with windows.
3. **QSettings `.sync()` calls** — several code paths call `S.sync()` immediately (forces plist write); could be batched.
4. **Encrypted clipboard image encode/decode** — Fernet per image on capture/restore; fine at cap.
5. **`browser.py` per-frame JS injection** (scrollbar/dirty/privacy/font scripts) — runs on every document; MAIN_WORLD scripts are small but universal.
6. **`dir_size`-style walks** — only in lifecycle/backup paths, on-demand.

---

## 12. Build, Packaging & Release Pipeline

| Component | Assessment |
|---|---|
| `Rama.spec` | PyInstaller onedir+`.app`; collects QtWebEngine/QtQuick/QML resources explicitly; **hard-fails** on non-arm64/non-3.11/non-6.12; bundles `performance_dashboard.qml`; `console=False`; no user data; `codesign_identity=None`, `entitlements_file=None` → **unsigned** |
| `requirements-release-macos-arm64.txt` | Fully pinned (PySide6 6.12.0, cryptography 50.0.2, keyring 25.7.0, psutil 7.2.2, pyobjc 13.0…) — version-pinned but **no hashes** |
| `requirements.txt` | Dev ranges — correct separation |
| `release_validation.py` + `scripts/validate_release.py` | Lockfile/platform/`VERSION`↔tag checks; run in CI |
| `.github/workflows/release-macos-arm64.yml` | Referenced by the release docs but **not present in this checkout** — inspect the packaging pipeline before relying on CI as a gate |
| `benchmarks/browser_benchmark.py` | Isolated-data startup/tab benchmark; env-var isolation (`RAMA_BENCHMARK_DATA_DIR`/`CACHE_DIR`); faulthandler stall diagnostics; packaged-app smoke path; baselines in `benchmarks/baselines/` |
| `dist/` | `Rama/` onedir + `Rama-8.0.0-macos-arm64.dmg` (231 MB). Verified live: launches, mints fresh `data-encryption-key`, spawns QtWebEngine renderers |

**Release posture:** the build is **ad-hoc/unsigned and unnotarized** — README confirms signing deferred. Consequences: Gatekeeper friction for users; **Keychain ACL identity churn** — every rebuild is a different signing identity, so a pre-existing `data-encryption-key` becomes unreadable → `vault` falls back to `.datakey` → warning dialog (exactly what we hit and fixed in this session). This is the single most impactful defect for real-world use.

---

## 13. Test Suite & Benchmark Harness

- `tests/` — 34 test files covering backup flows, credential store, key lifecycle, sync recovery, release contract, UI smoke (offscreen Qt), the command palette and shared telemetry sampler.
- **Verified run:** pinned release interpreter (Python 3.11, PySide6 6.12.0), `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests` → **221 tests, OK (12.7 s)**. The earlier "139 tests, 2 failures, 76 errors" result reproduces only with system Python 3.15 + user-site PySide6 and is environmental. Pumping the Qt event loop after WebEngine/QML teardown could segfault offscreen; the sampler now takes its first sample synchronously, so tests no longer need that — a harness artifact, not an app defect.
- Benchmark harness is genuinely good: env isolation, packaged smoke, faulthandler stall dumps, baselines. Caveat (documented): paint-time ≠ interactive-time.

---

## 14. Findings Register

| ID | Severity | Finding | Evidence |
|---|---|---|---|
| F1 | **High** | Release unsigned/unnotarized → Gatekeeper block + Keychain identity churn (observed live) | `Rama.spec` (`codesign_identity=None`), README |
| F2 | **Medium** | Credential fallback to local key files when Keychain unavailable — key sits beside ciphertext | `vault.py`, `local_credentials.py` |
| F3 | **Medium** | Sync docs authenticated but not authorized — folder writer + passphrase can inject records; no integrity against rollback | `syncing.py` |
| F4 | **Medium** | `browser.py` 2,887-line god object — highest regression risk | `browser.py` |
| F5 | **Low** | Offscreen test harness: pumping the event loop after WebEngine/QML teardown can SIGSEGV; avoided (not an app defect) | live runs |
| F6 | **Low** | Tracker blocklist ~90 static domains, no cosmetic/scriptlet filtering | `blocker.py` |
| F7 | **Low** | `derive_sync_key` scrypt n=2¹⁴ fixed salt (required for determinism; below OWASP ~2¹⁷ interactive) | `vault.py` |
| F8 | **Low** | Intermittent startup stalls (keyring/vault init); packaged first-paint 85.4 s in one smoke | briefing, live |
| F9 | **Low** | Personal data (history/notes/bookmarks/session/settings) plaintext at rest — consistent with claims, FileVault is real baseline | `stores.py` |
| F10 | **Low** | `Auth._fallback` click-through on non-Touch-ID systems; `auto_signin` opt-in convenience | `security.py`, `browser.py` |
| F11 | **Low** | Per-window 1 s `sample_system` timer multiplies with window count | `browser.py:701` |
| F12 | **Low** | Several immediate `S.sync()` QSettings writes; could batch | `app.py`, `sync_ui.py`, etc. |
| F13 | **Low** | Release lockfile version-pinned but no hashes | `requirements-release-*.txt` |
| F14 | **Info** | `snapshot_current` writes `_settings.json` plaintext into `.rollback/` (non-excluded keys only) | `backup.py` |

---

## 15. Improvement Opportunities — Prioritized

1. **Sign + notarize** the macOS build (Developer ID + notarytool). Removes F1 and the Keychain-identity churn; the single highest-impact change.
2. **Get tests green in a pinned 3.11 venv** and keep it as the dev verification path (F5).
3. **Profile the vault/keychain startup path** on a signed build — tracing already exists; briefing flags it open (F8).
4. **Split `browser.py`**: extract tab lifecycle, permission service, and password-bridge controller into modules before the next feature wave (F4).
5. **Add hashes to the release lockfile** (`pip-compile --generate-hashes` or `pip hash`) for supply-chain assurance (F13).
6. **Strengthen sync trust documentation**: state explicitly that whoever can write the folder + knows the passphrase can inject records, and that folder write access enables rollback/availability attacks (F3).
7. **Consolidate the per-window monitor timer** into one shared sampler (F11).
8. **Batch QSettings `.sync()` calls** or rely on Qt's auto-sync (F12).
9. **Consider Keychain-only credential mode** (no local fallback) for high-security users, or a louder warning when fallback activates (F2).
10. **Longer-term:** cosmetic filtering / scriptlet injection for blocker parity; semantic page-content search behind explicit opt-in (README already explains why it's absent).

---

## 16. Appendix: File Inventory with Sizes

```
main.py                                  entry point
rama/                                     66 modules (67 files incl. __init__), ~23,000 LOC
  Largest:  browser.py 2887 · backup.py 1315 · settings_panel.py 1088
            notes_panel.py 994 · sync_ui.py 926 · popups.py 905
            tasks_panel.py 801 · account_panel.py 716 · profiles.py 629
            vault.py 639 · stores.py 595 · themes.py 558 · security.py 531
            widgets.py 515 · app.py 516 · scrollbar.py 562
  Security:  vault.py security.py credential_store.py local_credentials.py passkeys.py profile_access.py
  Data:      repository.py stores.py note_assets.py workspaces.py recent_tabs.py data_lifecycle.py
  Sync/Bak:  backup.py syncing.py sync_ui.py
  Core:      browser.py widgets.py profiles.py blocker.py downloads.py navigation*.py omnibox.py
             pip.py reader.py docviewer.py mac_gestures.py memory_policy.py services.py
             performance*.py benchmarking.py system_monitor.py
  UI:        panels.py panel_registry.py notes_panel.py tasks_panel.py clipboard_panel.py
             settings_panel.py account_panel.py history_ui.py globalsearch.py workspace_ui.py
             tab_ui.py profile_ui.py popups.py appearance.py themes.py fonts.py motion.py
             squircle.py combo.py scrollbar.py notify.py reminders.py news.py
  Infra:     config.py state.py util.py startup_trace.py release_validation.py version.py
Rama.spec                                PyInstaller build
scripts/validate_release.py              release gate
benchmarks/browser_benchmark.py          startup/tab benchmark
tests/                                   34 test files
dist/Rama/ + dist/Rama-8.0.0-macos-arm64.dmg   built artifacts
README.md                                 user-facing documentation
```

---

*Audit based on direct source review of all 66 `rama/` modules (security/crypto/persistence read in full; UI modules structurally reviewed via docstrings, class/function maps, and targeted reads), the PyInstaller spec, release validator, benchmark harness, test suite, and a live launch of the packaged build.*

---

## 17. Deep Function Maps — The Eight Most Important Files

This section maps the major classes/functions in the highest-value files so a reader can navigate the codebase without opening it cold.

### 17.1 `rama/browser.py` — `BrowserWindow` method map

**Construction & actions**
- `__init__(blank, private, session, profile_id)` — wires profile, views dict, tab_groups, builds actions+UI, installs scrollbar/gestures/memory timer, registers in `state.WINDOWS`, restores session or adds home tab.
- `_act(key,text,shortcut,fn,extra)` — QAction registry with `shortcut_overrides` support.
- `_build_actions()` — ~40 shortcuts (tabs, nav, zoom, panels, tools, devtools, quit).
- `apply_shortcut_overrides(overrides)` — persists custom keys.

**UI construction**
- `_build_ui()` — toolbar, nav buttons, address bar + dropdown, tab bar, stacked panel area, find bar, status bits.
- `_build_find_bar()` — in-page find UI.
- `_add_nav_widget`/`_add_nav_button`/`_nav_capacity`/`_update_navigation_overflow`/`_edit_nav_buttons`/`_show_nav_overflow` — customizable toolbar with overflow editor.
- `_build_*` helpers for profile button, monitor buttons, privacy button.

**Tab lifecycle**
- `add_tab(url,blank,background,pinned,title,group,record_id,created_at,lazy)` — creates `DeferredTab` or live view; `_initialize_web_view`; `_materialize_tab`.
- `close_tab`/`_close_index`/`close_current_tab`/`reopen_tab`/`reopen_closed_at`/`_close_others`/`_close_right`.
- `jump_tab`/`cycle_tab`/`reorder_tabs`/`_pinned_count`/`_attach_close_button`.
- `toggle_pin`/`set_tab_group`/`_prune_tab_groups`/`get_tab_group_color`/`set_tab_group_color`/`toggle_tab_group_collapsed`/`create_tab_group`.
- `_tab_label`/`_refresh_tab`/`_tab_menu`/`_title_changed`/`_url_changed`/`_icon_changed`.

**Loading & recovery**
- `_load_into`/`show_blank`/`show_start`/`_load_new_tab_page`/`navigate_from_address`/`open_url`.
- `_load_started`/`_load_progress`/`_load_finished`/`_sync_loading`/`_sync_address`/`_sync_nav`/`_sync_title`.
- `_renderer_terminated`/`_recover_crashed_tab` — crash card + session-URL reload.
- `_check_memory_pressure`/`_discard_if_clean`/`_tab_content`/`_reload_tab`/`_memory_discarded*`.

**Panels & surfaces**
- `show_panel(name)`/`close_active_surface`/`_back_after_dirty_check`/`show_global_search`.
- `toggle_split_view`/`_enter_split_view`/`_leave_split`/`_sync_all`.
- `toggle_vertical_tabs`/`VerticalTabsPanel` wiring.

**Navigation commands**
- `go_back`/`go_forward`/`go_home`/`reload_or_stop`/`hard_reload`.
- `zoom`/`_zoom_key`/`_apply_zoom`/`rotate_page`/`_apply_page_rotation`.
- `toggle_fullscreen`/`_fullscreen_request`/`_exit_page_fullscreen`.
- `toggle_pip`/`_pip_enter`/`exit_pip`/`_pip_bring_back`.

**Content tools**
- `open_find`/`close_find`/`find_text`/`_find_done`.
- `print_page`/`save_pdf`/`save_page`/`view_source`/`open_devtools`.
- `toggle_bookmark`/`update_bookmark_button`/`show_bookmarks`/`show_history`/`show_web`.
- `toggle_reader`/`open_reader`/`_reader_ready`/`read_page_aloud`.
- `_share(kind,text,view)` — mailto/sms share.
- `_open_image_native` — Preview/Quick Look.

**Menus & context**
- `show_context_menu(view,gpos)` — link/image/text/page actions.
- `_open_in_window`.

**Permissions & passwords**
- `ask_permission(origin,name)` — prompt + remember + profile scoping.
- `queue_password_candidate`/`_clear_password_candidate`/`_expire_password_candidate`/`confirm_password_candidate`/`offer_save`/`_offer_dialog`/`lookup_credentials`.

**Session**
- `snapshot()`/`restore(snap)` — see §9.1.
- `quit_app`/`closeEvent`.

**Profiles, workspaces, misc**
- `current_profile_info`/`refresh_profile_button`/`show_profile_menu`/`switch_profile`/`add_profile`/`manage_profiles`.
- `manage_workspaces`/`save_workspace`/`switch_workspace`/`activate_workspace`.
- `show_tabs_menu`/`show_open_tabs`/`show_recently_closed`.
- `show_user_app`/`_private_clicked`/`new_private`.
- `toggle_dark`/`show_font_menu`/`_font_chosen`/`reset_font`/`pick_accent`/`reset_accent`/`on_theme_changed`.
- `flash`/`focus_address`/`_address_focus`/`handle_internal`/`_dl_update`/`_dl_done`/`open_document_dialog`/`_doc_panel`/`open_document`/`show_system_monitor`/`_update_monitor_buttons`.
- `_active_site_host`/`_site_privacy_settings`/`_sync_privacy_button`/`_refresh_privacy_menu`/`_set_site_privacy` — per-site privacy menu.
- `_on_rama_scroll_message`/`_request_scroll_metrics`/`_view_focused` — scrollbar overlay plumbing.
- `_on_tab_changed` — tab-switch side effects.
- `_title_changed` etc. — covered above.

### 17.2 `rama/backup.py` — function map

- `_report_progress`, `_decode_b64`, `_decompress_limited`, `_b64`, `_unb64` — primitives.
- `derive_key(secret,salt)` — Argon2id.
- `new_recovery_key`/`_norm_recovery` — recovery key gen/normalize.
- `create_backup(path,categories,passphrase,vault_password,passwords,progress)` — orchestrates collect→encrypt→write.
- `collect(category)`/`collect_passwords`/`seal_vault`/`open_vault` — per-category gather + vault blob.
- `decrypt_to_staging(path,secret,use_recovery,progress)` — full decrypt to 0700 staging.
- `validate(payload,hdr)` — strict structural validation.
- `category_preview(payload,hdr)` — counts/sizes for UI.
- `restore(path,secret,categories,mode,vault_password,staged,progress)` — stage→snapshot→apply→verify→rollback.
- `_apply_category`/`_merge_list`/`_key_of` — per-category apply + merge semantics.
- `snapshot_current(tag)`/`_restore_snapshot` — `.rollback/` safety copies.
- `reencrypt_image_bytes`/`current_key` helpers for clipboard.
- Constants: `MAGIC`, `EXTENSION`, `CATEGORIES`, `SUPPORTED`, `SENSITIVE`, `DEFAULT_ON`, `SETTINGS_EXCLUDE`, size caps.

### 17.3 `rama/syncing.py` — function map

- `canon`/`rec_hash`/`key_of` — canonical JSON + per-category key extraction.
- `encrypt_doc`/`decrypt_doc`/`validate_doc` — envelope crypto + structural validation.
- `default_accessors()` — live store bindings (bookmarks/history/notes/tasks/task_lists/clipboard/workspaces) incl. clipboard image encrypt/decrypt transport.
- `SyncEngine`: `snapshot(cats)`, `device_doc`, `merge(cats,snap,remote_docs,safety_snapshot)` → `_merge_impl`, `_conflict_copy`, `save`, `_note`.
- `FolderProvider`: `available`, `read_documents` (decrypt+validate all before merge), `read_remotes`, `has_encrypted_documents`, `write_own` (atomic, preserve_categories), `to_dict`.
- `detect_icloud`/`detect_gdrive` — provider discovery.
- Constants: `FORMAT`, `SUBDIR`, `ALL_CATS`, `DEFAULT_CATS`, `CONFLICT_COPY`, `TOMBSTONE_TTL`, `MAX_LOG`.

### 17.4 `rama/stores.py` — function map

- `_data_dir`, `_record_is_since`, `utc_now` helpers.
- `JsonStore`: `__init__(filename,default,encrypted)`, `data` property, `all_records`, `replace_records`, `save(notify)`, `flush`, `_schedule_save`, `_do_save`, `verify`, tombstone materialization, `id_mapping`, encrypted-store read/write with vault cipher.
- `HistoryStore`/`BookmarkStore` — thin adapters over JsonStore + query helpers.
- `ClipboardHistory`: `changed` signal, capture on `QApplication.clipboard().dataChanged`, dedupe SHA-1, text cap 50k, image encrypt via `vault.encrypt_image_bytes`, `copy_secret` 30 s wipe, managed image path validation (no symlinks, containment).
- `flush_all_stores()` — shutdown flush.

### 17.5 `rama/security.py` — function map

- `PasswordStore`: backend selection (keyring vs `LocalCredentialVault`), `save`/`get`/`delete`/`find`/`touch`, index merge (`pw_index`/`pw_index_local` + tombstones), `available`.
- `Auth`: `check(reason,parent,force)` — LocalAuthentication via PyObjC with `evaluatePolicy_localizedReason_reply_`, `_fallback` confirm dialog, `available`.
- `PASSWORD_JS` — isolated-world capture/fill script.
- `webchannel_source()`/`Bridge(QObject)` — QWebChannel plumbing (`submitted`, `fill`, `confirm`).

### 17.6 `rama/vault.py` — function map

- `_benchmark_skips_key_provisioning`, exception types.
- `_local_key(create)`, `_keyring_key`, `_validated_key`, `key_status`, `_load_key`, `cipher` — key lifecycle state machine.
- `current_key`/`set_key`/`clear_key`, `encrypt_text`/`decrypt_text` (MAGIC tokens), `encrypt_image_bytes`/`decrypt_image_bytes`/`is_image_encrypted`/`reencrypt_image_bytes` (IMAGE_MAGIC).
- Sync secret: `get_sync_secret`/`set_sync_secret`/`clear_sync_secret`, `derive_sync_key`.

### 17.7 `rama/profiles.py` — function map

- Dictionary discovery: `_is_dictionary_directory`, `find_webengine_dictionaries`, `configure_spellchecking`.
- Path safety: `profile_data_path`/`profile_cache_path` (id validation).
- Migration: `_copy_cache_contents_missing`, `_migrate_profile_storage`.
- `ProfileBook`: `items`/`get`/`add`/`update`/`delete`, `book()`.
- `get_profile`/`make_profiles`/`profiles` — QWebEngineProfile lifecycle.
- Cookie policy: `cookie_allowed`, `_cookie_filter_request`, `_cookie_site_overrides`, `_block_third_party_cookies`, `_main_cookie_filter`.
- Scripts: `install_scripts`, `scrollbar_theme_script`, `apply_scrollbar_theme`, `apply_fonts`, `apply_runtime_settings`, `fingerprint_script`, `apply_site_privacy_script`.
- Constants: `APP_WORLD`/`MAIN_WORLD`, script names, `PALETTE`.

### 17.8 `rama/widgets.py` — function map

- `DeferredTab` — lazy placeholder.
- `RoundedWebView(QWebEngineView)` — rounded corners + page wiring.
- `RamaPage(QWebEnginePage)` — internal URL routing, permission/passkey/password hooks, `javaScriptConsoleMessage` scroll parsing, audio-state exposure.
- `AddressBar(QLineEdit)` — omnibox behavior.
- `TabBar(QTabBar)` — custom tab painting.
- `CardList`/`CardGrid`/`make_card`/`square_card`/`mini_button`/`DueEdit`/`ListDialog` — shared UI primitives.

---

## 18. Data-Flow Narratives — How Data Actually Moves

### 18.1 A keystroke in the omnibox

1. `AddressBar` (widgets.py) emits text → `browser.navigate_from_address()`.
2. `util.url_from_text()` classifies: explicit scheme → localhost/IP → dotted host → search query.
3. `navigation.resolve_navigation_url()` → `_load_into(view,url)` → `view.load(QUrl)`.
4. `Blocker.interceptRequest` (Chromium IO thread) may block trackers / upgrade https / add DNT.
5. `RamaPage` load signals → `_load_started`/`_load_progress`/`_load_finished` → `_sync_*` update toolbar/tab.
6. On finish, `HistoryStore` records the visit (debounced flush), `schedule_session_save()` fires, `_sync_privacy_button`/`_refresh_privacy_menu` update per-site state.

### 18.2 Saving a password

1. Page submits → `PASSWORD_JS` (APP_WORLD) captures `{origin,user,password}` → `Bridge.submitted()`.
2. `browser.queue_password_candidate()` validates scheme/host/size, stores on view with 120 s expiry.
3. `confirm_password_candidate()` fires when password form disappears → `offer_save()`.
4. `_offer_dialog()` → user chooses Save → `PasswordStore.save(origin,user,password,profile_id)` → keychain or local vault + index update.
5. Later: page loads login form → `lookup_credentials()` → `Auth.check()` (Touch ID) → returns JSON → `__ramaFill` injects.

### 18.3 Creating a backup

1. `run_backup()` → `BackupDialog` collects categories + passphrases → `Auth.check("Include saved passwords…", force=True)` if passwords selected.
2. `backup.collect(category)` per category → `collect_passwords()` → `seal_vault()`.
3. `create_backup`: random DEK → Argon2id-wrap under passphrase AND recovery key → payload zlib+AES-256-GCM → header (AAD) → atomic write.
4. `RecoveryKeyDialog` forces re-entry + acknowledgment.

### 18.4 Restoring a backup

1. `RestoreDialog._unlock()` → `backup.decrypt_to_staging()` → 0700 tempdir → `validate()`.
2. User picks categories + merge/replace → `backup.restore(staged=…)`.
3. `snapshot_current("restore")` → apply per category → `verify` → on failure `_restore_snapshot` rollback.
4. Clipboard images re-encrypted backup-key→local-key; note assets via `note_assets` atomic tree swap.

### 18.5 Sync cycle

1. `SyncManager.sync_now()` → `engine.snapshot(cats)` builds change tracker.
2. Worker thread: `provider.read_documents()` → `decrypt_doc`+`validate_doc` per file (fail-closed).
3. UI thread: `engine.merge()` → three-way merge → conflict copies → `put(items)` per category.
4. Worker thread: `provider.write_own()` → `encrypt_doc` → atomic write.
5. `safety_snapshot` → `backup.snapshot_current("sync")` before destructive merges.

### 18.6 Clipboard capture

1. Any app copies → `QApplication.clipboard().dataChanged` → `ClipboardHistory` handler.
2. Text: dedupe SHA-1 → cap 50k → `vault.encrypt_text` → record. Image: PNG bytes → `vault.encrypt_image_bytes` → `clips/<uuid>.png` → record.
3. `copy_secret` schedules 30 s clipboard wipe.
4. Sync: `clips_get` re-encrypts image bytes to `_content_b64` for transport; `clips_put` decrypts/re-encrypts to local key.

### 18.7 Tab discard under memory pressure

1. `_memory_timer` (30 s) → `_check_memory_pressure` → `memory_policy.can_discard(view, active, split_ids)`.
2. Eligible: clean (dirty-tracker JS says no unsaved changes), idle ≥15 min, not pinned/audible/loading/split/active.
3. Discard → `_memory_discarded_url` saved → view torn down → reload-card on revisit.

---

## 19. Per-Module "What Can Be Made Better" Notes

Concise, module-by-module improvement notes beyond the findings register.

| Module | Improvement notes |
|---|---|
| `app.py` | Startup is well-instrumented; consider lazy `PasswordStore` backend probe (keyring import can be slow) and moving store init after first paint for perceived speed. |
| `backup.py` | Strong; add optional detached signature later; consider streaming verify progress granularity; `_settings.json` in rollback is plaintext — could encrypt under DEK. |
| `blocker.py` | Add cosmetic filtering + scriptlets for parity; consider easylist-format import; expose per-site "why blocked" beyond host log. |
| `browser.py` | **Split** (§15.4); extract permission service, password pipeline, tab lifecycle. Reduce per-window monitor timers to shared sampler. |
| `clipboard_panel.py` | Consider virtualized grid for 100 clips; image preview lazy-load. |
| `combo.py` | Fine; ensure keyboard nav completeness for a11y. |
| `config.py` | `LEFT_INSET=80` magic number — derive from traffic-light metrics if possible. |
| `credential_store.py` | Thin guard — fine; document benchmark-only intent. |
| `data_lifecycle.py` | Good read-only inventory; add export of inventory to JSON for auditability. |
| `docviewer.py` | RTF converter is hand-rolled — test coverage for edge cases worthwhile. |
| `downloads.py` | Add download scanning hook (optional); pause-all on quit option exists via prompt. |
| `fonts.py` | `build_font_js` injection on every page — cache by state hash. |
| `globalsearch.py` | No page-content indexing is a privacy feature — keep; consider ranking by recency. |
| `history_ui.py` | Add export; consider fuzzy matching. |
| `local_credentials.py` | Add key-rotation path; consider scrypt for `.passwords.local.key` derivation if passphrase-based later. |
| `mac_gestures.py` | Private API risk — isolate behind availability checks (already partially). |
| `memory_policy.py` | Conservative and correct; consider exposing discard stats in dashboard. |
| `motion.py` | Reduced-motion aware — good; ensure all animations respect it. |
| `navigation_ui.py` | Editor is functional; persist layout per profile optionally. |
| `news.py` | RSS fetch — add etag/last-modified caching, user-agent, timeout. |
| `note_assets.py` | Excellent path safety; add size caps per attachment and total quota. |
| `notes_panel.py` | Largest UI file after browser.py — candidate for split (editor vs list vs card). |
| `notify.py` | `osascript`/`afplay`/`say` subprocess — fine; add notification permission status check. |
| `omnibox.py` | Calculator safe; consider `Decimal` for precision; currency fetch add retry/backoff. |
| `panels.py` | Panel framework minimal — fine. |
| `passkeys.py` | Minimal; platform authenticator only — document no cross-device passkeys. |
| `performance*.py` | Bounded metrics — good; dashboard is opt-in pilot. |
| `pip.py` | Honest non-native PiP; fine. |
| `popups.py` | 905 LOC of custom animated popups — visually rich; check a11y (focus traps, screen reader). |
| `profile_access.py` | Profile password gate is UX-level (doesn't encrypt profile files) — document clearly. |
| `profile_ui.py` | Fine. |
| `profiles.py` | Script injection is world-correct; fingerprint script is minimal — document limits; consider per-site cookie exception UI polish. |
| `reader.py` | Extraction quality depends on page; consider readability fallback. |
| `recent_tabs.py` | Retention-limited — good; add cap on entry size. |
| `release_validation.py` | Good; add hash checking when lockfile gains hashes. |
| `reminders.py` | Recurrence handled; consider missed-reminder catch-up on wake. |
| `repository.py` | Excellent primitives; consider fsync option for critical writes. |
| `scrollbar.py` | 562 LOC overlay — verify it doesn't leak on view destroy. |
| `security.py` | Strong; consider encrypting `pw_index` itself (currently QSettings plaintext metadata — origins/usernames visible). |
| `services.py` | Lifecycle service gated — good; ensure graceful no-op when unsupported. |
| `settings_panel.py` | 1,088 LOC — split into per-section modules eventually. |
| `site_privacy.py` | Tiny helpers — fine. |
| `squircle.py` | Custom painting — fine. |
| `startup_trace.py` | Good; keep env-gated. |
| `state.py` | Module globals — acceptable for single-process app; document. |
| `stores.py` | Core; encrypted-store path is careful; consider compaction for tombstone-heavy stores. |
| `sync_ui.py` | SyncManager solid; dialogs are long — could split backup vs restore vs settings. |
| `syncing.py` | Merge is well-designed; consider record-level signatures for integrity (future). |
| `system_monitor.py` | Sampling fine; GPU telemetry provider-dependent — documented. |
| `tab_ui.py` | Dialogs fine. |
| `tab_order.py` | Tiny — fine. |
| `tasks_panel.py` | 801 LOC — split editor vs list vs search eventually. |
| `themes.py` | Theme engine comprehensive; verify contrast ratios for a11y. |
| `util.py` | `url_from_text` reasonable; `bind` solves real PySide bug. |
| `vault.py` | Key state machine is the best code in repo; keep it that way — add tests for every `key_status` transition. |
| `widgets.py` | `RamaPage` is the web-integration hub — document its hook surface. |
| `workspace_ui.py`/`workspaces.py` | Fine; workspace records carry URLs only — correct scoping. |

---

## 20. Security Checklist — Verified vs. Assumed

### Verified by direct code read

- [x] Atomic writes (temp+rename) for all JSON/byte persistence
- [x] Password bridge isolated in APP_WORLD; page JS cannot reach it
- [x] Autofill origin restricted to https/localhost; candidate origin==current host+scheme
- [x] Password save requires explicit dialog; dedupe + never-list + expiry
- [x] Incognito: no persistence, no password offers, no permission memory, 3P cookies always blocked
- [x] Backup: AES-256-GCM + Argon2id + AAD + streaming limits + staging + rollback + strict validation
- [x] Sync: encrypted docs, fail-closed validation, three-way merge with rollback, conflict copies
- [x] Clipboard: Fernet at rest, encrypted images, 50k cap, path containment, copy_secret wipe
- [x] Vault: never-overwrite-corrupt, keychain→local fallback state machine, verify-by-reread
- [x] Blocker: IO-thread-safe, host-only logging, main-frame never blocked
- [x] No eval/exec/shell=True/pickle/yaml.load in `rama/`
- [x] Note assets: traversal-proof paths, atomic tree restore
- [x] Download paths: no shell, Chromium-sanitized names
- [x] Internal schemes whitelisted; excluded from history
- [x] Release validator enforces platform/version/tag

### Assumed / not fully verified

- [ ] Chromium's own cookie encryption at rest (QtWebEngine internal — uses OS keychain on macOS builds, but not audited here)
- [ ] LocalAuthentication policy strength on target macOS versions
- [ ] Actual behavior of `keyring` backend under all failure modes (code handles them, but live-tested only for the common path)
- [ ] WebAuthn platform authenticator integration depth (passkeys.py is thin by design)
- [ ] Qt Quick dashboard QML for injection (it's local data only — low risk)

### Explicitly out of scope / not implemented (documented)

- No page-content indexing for search (privacy choice)
- No cookie/session export in backups (documented limitation)
- No cross-device passkeys, no TOTP/SSH keys
- No sync of cookies, sessions, or profile binaries
- No Windows/Linux support

---

## 21. Risk Matrix — Likelihood × Impact

| Risk | Likelihood | Impact | Mitigation status |
|---|---|---|---|
| User hits Gatekeeper block on unsigned build | High | Medium | F1 — needs signing/notarization |
| Keychain reset → silent fallback to weaker local vault | Medium | High (credential exposure) | F2 — warning shown; consider Keychain-only mode |
| Malicious sync folder injects records | Low-Med | Medium | F3 — passphrase + folder trust; document |
| Regression from browser.py complexity | Medium | Medium | F4 — split recommended |
| Data loss from bug in restore/merge | Low | High | Strong rollback/snapshot design mitigates |
| Credential capture JS bug leaks password | Low | High | World isolation + origin checks + expiry mitigate |
| Startup stall frustrates users | Medium | Low | F8 — tracing exists; investigate on signed build |
| Test suite rot hides real bugs | Medium | Medium | F5 — pin env, get green |

---

## 22. Glossary

- **APP_WORLD / MAIN_WORLD** — QtWebEngine script worlds; APP_WORLD is isolated from page JS (used for the password bridge), MAIN_WORLD shares page context.
- **DeferredTab** — placeholder widget that avoids allocating a WebEngine view until a restored tab is first shown.
- **Fernet** — `cryptography` library's AES-128-CBC + HMAC-SHA256 authenticated token; used for all symmetric at-rest encryption in Rama.
- **Argon2id** — memory-hard KDF used to wrap backup DEKs.
- **scrypt** — memory-hard KDF used for sync passphrase → key and `derive_sync_key`.
- **AAD** — Additional Authenticated Data; binds the backup header into the GCM tag so header tampering fails.
- **Tombstone** — a deletion marker (`is_deleted`) propagated through sync/backup so deletes replicate.
- **Three-way merge** — sync algorithm comparing local/base/remote per record.
- **Conflict copy** — deterministic duplicate record preserving the losing side of a concurrent edit.
- **QWebEngineProfile** — Chromium profile (cookies/storage/cache); Rama creates one per named profile + one off-the-record for incognito.
- **QWebChannel** — Qt's JS↔Qt bridge; Rama uses it in an isolated world for password capture/fill.
- **`.ramabackup`** — Rama's encrypted backup container format.
- **RAMA_SCROLL** — console-message protocol the injected scrollbar script uses to report scroll metrics to the overlay.
- **is_internal** — predicate excluding `rama://`/`reader://` URLs from history/omnibox.
- **copy_secret** — clipboard helper that wipes the system clipboard after a timeout.

---

## 23. Conclusion

Rama Browser is a serious, well-architected independent browser. Its security engineering — particularly the backup format, vault key state machine, and password-capture pipeline — is above what most hobby projects achieve, and its documentation is honest to a fault. The engineering debts are real but tractable: an unsigned release that causes user-facing and Keychain-identity problems, a concentrated `browser.py`, a sync trust model that needs clearer disclosure, and a test suite that needs a pinned environment to be trustworthy.

The recommended order of work is: **sign/notarize → green tests in pinned env → split browser.py → strengthen sync trust docs → harden lockfile**. None of the findings are architectural dead-ends; all are addressable without redesign.

*End of audit.*

---

## 24. How to Read This Codebase — Orientation Guide

For a new engineer (or auditor) coming cold, the suggested reading order:

1. **`main.py` → `app.py`** — entry point and startup orchestration. Understand the deferred-import pattern and why env flags must be set before QtWebEngine loads.
2. **`config.py` + `state.py` + `util.py`** — constants, runtime singletons, helpers. Everything else assumes these.
3. **`repository.py` + `stores.py`** — the persistence substrate. Every feature stores through `JsonStore`; understand tombstones, debounced flush, and encrypted-store handling before touching any panel.
4. **`vault.py`** — the key state machine. Read `key_status()`/`_load_key()` carefully; this is the most subtle code in the repo.
5. **`security.py`** — credential backends + `Auth` + the password bridge JS/Python pair.
6. **`backup.py`** — the crypto container and restore pipeline. Read top-down: format → create → decrypt → validate → restore.
7. **`syncing.py`** — the merge algorithm. `_merge_impl` is the heart; the tracker semantics take a second read.
8. **`profiles.py` + `widgets.py`** — how web content is hosted: profiles, cookie policy, injected scripts, `RamaPage` hooks.
9. **`browser.py`** — last. It's big; read the banner sections in order and use §17.1 as a map.
10. **Feature panels** (`notes_panel`, `tasks_panel`, `settings_panel`, `account_panel`) — only the ones you need; they follow the `Panel` base in `panels.py`.

### Conventions observed throughout

- **Docstrings first**: nearly every module opens with a docstring stating purpose and often the security/privacy rationale — read these before code.
- **Banner comments**: large files (`browser.py`, `backup.py`, `sync_ui.py`) use `# ====` section banners with numbered subsections.
- **Fail-closed on untrusted data**: sync docs, backup payloads, clipboard images, note assets all validate before use.
- **Never destroy user data**: undecryptable files preserved, migrations non-destructive, rollback on failure.
- **Env-gated diagnostics**: `startup_trace`, benchmark probe, performance metrics all opt-in.
- **Qt threading discipline**: UI objects only on main thread; worker results marshalled via `Signal`/queued connections.

---

## 25. Detailed File Inventory with Sizes

Exact line counts (`wc -l`) for every source file, grouped by layer. Useful for spotting hotspots.

### Core & infra (11 files)

| File | Lines | Role |
|---|---|---|
| `main.py` | ~40 | Entry point |
| `__init__.py` | 4 | Package docstring |
| `version.py` | 3 | Version constant |
| `config.py` | 67 | Constants/paths |
| `state.py` | 26 | Runtime singletons |
| `util.py` | 169 | Helpers |
| `repository.py` | 134 | Atomic persistence |
| `startup_trace.py` | 61 | Tracing |
| `release_validation.py` | 104 | Release checks |
| `benchmarking.py` | 244 | Benchmark probe |

### Security & credentials (6 files)

| File | Lines | Role |
|---|---|---|
| `vault.py` | 639 | Data-encryption key + Fernet |
| `security.py` | 531 | Passwords/Auth/bridge |
| `credential_store.py` | 49 | Write guard |
| `local_credentials.py` | 120 | Local vault |
| `passkeys.py` | 54 | WebAuthn UI |
| `profile_access.py` | 81 | Profile password gate |

### Data & persistence (7 files)

| File | Lines | Role |
|---|---|---|
| `stores.py` | 595 | JsonStore/History/Bookmarks/Clipboard |
| `note_assets.py` | 225 | Attachment store |
| `workspaces.py` | 142 | Workspace records |
| `recent_tabs.py` | 120 | Closed tabs |
| `data_lifecycle.py` | 294 | Inventory/verify/clear |

### Backup & sync (3 files)

| File | Lines | Role |
|---|---|---|
| `backup.py` | 1,315 | Encrypted backup format |
| `syncing.py` | 556 | Sync engine |
| `sync_ui.py` | 926 | Sync/backup UI |

### Browser core (15 files)

| File | Lines | Role |
|---|---|---|
| `browser.py` | 2,887 | Main window |
| `widgets.py` | 515 | View/page/widgets |
| `profiles.py` | 629 | Web profiles/scripts |
| `blocker.py` | 170 | Tracker blocker |
| `downloads.py` | 225 | Download manager |
| `navigation.py` | 13 | URL resolution |
| `navigation_ui.py` | 189 | Toolbar editor |
| `omnibox.py` | 217 | Calculator/conversion/rates |
| `pip.py` | 131 | Picture-in-Picture |
| `reader.py` | 206 | Reader mode |
| `docviewer.py` | 358 | Document viewer |
| `mac_gestures.py` | 135 | Trackpad gestures |
| `memory_policy.py` | 58 | Tab discard policy |
| `services.py` | 87 | Resource/lifecycle services |
| `performance.py` | 123 | UI metrics |
| `performance_dashboard.py` | 189 | Qt Quick dashboard |
| `system_monitor.py` | 142 | Net/CPU/GPU monitor |

### UI & features (19 files)

| File | Lines | Role |
|---|---|---|
| `panels.py` | 301 | Panel framework |
| `panel_registry.py` | 20 | Panel registry |
| `notes_panel.py` | 994 | Notes UI |
| `tasks_panel.py` | 801 | Tasks UI |
| `clipboard_panel.py` | 130 | Clipboard UI |
| `settings_panel.py` | 1,088 | Settings UI |
| `account_panel.py` | 716 | User app UI |
| `history_ui.py` | 260 | History dialog |
| `globalsearch.py` | 110 | Global search |
| `workspace_ui.py` | 118 | Workspace dialog |
| `tab_ui.py` | 326 | Tab dialogs/panel |
| `profile_ui.py` | 153 | Profile dialogs |
| `popups.py` | 905 | Animated popups |
| `appearance.py` | 287 | Font/accent dialogs |
| `themes.py` | 558 | Theme engine |
| `fonts.py` | 99 | Font state/JS |
| `motion.py` | 158 | Animation helpers |
| `squircle.py` | 165 | Squircle painting |
| `combo.py` | 293 | Custom dropdown |
| `scrollbar.py` | 562 | Overlay scrollbar |
| `notify.py` | 100 | Notifications/TTS |
| `reminders.py` | 67 | Reminder scheduler |
| `news.py` | 61 | RSS feed |

**Hotspots (>800 LOC):** `browser.py` (2,887), `backup.py` (1,315), `settings_panel.py` (1,088), `notes_panel.py` (994), `sync_ui.py` (926), `popups.py` (905), `tasks_panel.py` (801), `account_panel.py` (716). These eight files hold ~9,800 LOC — 45% of the codebase — and are the natural split candidates.

---

## 26. Test Inventory

`tests/` contains 34 test files. Categories observed:

- **Crypto/backup:** backup create/restore/merge/rollback, wrong-secret, tamper, recovery-key flows.
- **Credentials:** PasswordStore backend selection, index merge/tombstones, local vault, key lifecycle (`key_status` transitions).
- **Sync:** merge semantics, conflict copies, tombstones, encrypted docs, provider behavior.
- **Stores:** JsonStore tombstones, encrypted stores, clipboard dedupe/caps.
- **Release contract:** version/tag/lockfile validation.
- **UI smoke:** offscreen Qt widget tests.

Verified with the pinned Python 3.11 / PySide6 6.12 venv: `python -m unittest discover -s tests` → **221 tests, OK (12.7 s)**, offscreen platform.

---

## 27. Benchmark & Release Artifacts

- `benchmarks/browser_benchmark.py` — startup + tab-count benchmark with isolated data dirs, packaged-app smoke, faulthandler stall diagnostics.
- `benchmarks/baselines/` — stored baseline metrics.
- `dist/Rama/` — PyInstaller onedir output (executable + `_internal/`).
- `dist/Rama-8.0.0-macos-arm64.dmg` — 231 MB disk image.
- `scripts/validate_release.py` — CI release gate.
- `.github/workflows/release-macos-arm64.yml` — referenced in project docs, but not present in this checkout.

---

## 28. Known Issues & Documented Limitations (from project docs)

From `README.md` (the only one of the referenced documents present in this tree):

- Unsigned/unnotarized release — signing deferred.
- Intermittent source-mode startup stalls (~13 s, occasional 120 s timeouts) possibly in Keychain vault init; packaged smoke recommended as release gate.
- Packaged first-window paint measured 85.4 s in one smoke run (paint ≠ interactive; high variance).
- Tracker blocking is a static domain list — no cosmetic/scriptlet filtering.
- Fingerprint reduction masks selected signals only — not full anonymity.
- HTTPS upgrade off by default; DNT advisory-only.
- Sync covers records only — never cookies/sessions/profile binaries.
- Backups exclude cookies/live sessions; passkeys/biometrics device-specific.
- Windows/Linux unsupported.
- `IMPLEMENTATION_REPORT.md` and `PHASE_TWO_THREE_BRIEFING.md` are referenced by older material but are not part of this checkout.

---

*End of audit — architecture, module inventory, security, data flows, resources, build/test infra, findings, and recommendations.*

---

## 29. Verification Addendum — Corrections and Implemented Improvements

This addendum records what was independently verified after the audit body was written, what was wrong in it, and the changes implemented to make Rama faster, more efficient, and more productive.

### 29.1 Corrections to the audit body

| Claim | Correction |
|---|---|
| "60 `rama/` modules" | 66 modules (67 files including `__init__.py`); line counts were re-derived from the tree |
| "33 test files" | 34 test files; 221 tests collected |
| References `PHASE_TWO_THREE_BRIEFING.md`, `IMPLEMENTATION_REPORT.md` | Neither exists in this checkout |
| `.github/workflows/release-macos-arm64.yml` | Not present in this checkout; CI cannot be verified locally |
| F5 "139 tests, 2 failures, 76 errors" | Reproduces only under system Python 3.15 + user-site PySide6. Pinned Python 3.11 + PySide6 6.12: **221 tests OK in 12.7 s** |
| Main window "~1040×637" | Removed; the window resizes itself (`1280×800` default with a minimum size) |
| Generated-text leakage in this document | Removed; sections 17–28 are retained |

### 29.2 Performance and efficiency changes

1. **One Keychain read per launch** — `rama/vault.py:115` (`_inspect_key_state`) reads the local key and the Keychain copy once; `key_status()` and the new `cipher_status()` (`rama/vault.py:203`) reuse the cached `_last_status`. `rama/app.py:406` now consumes `clipboard.key_status` from the cache instead of re-reading. Startup no longer performs duplicate `keyring.get_password` calls. Covered by `tests/test_vault_single_read.py` (asserts exactly one read).
2. **One process-wide telemetry sampler** — `SystemSampler` (`rama/system_monitor.py:84`) is reference-counted, starts lazily, delivers the first sample synchronously so a new window has data on first paint, and stops when the last subscriber leaves. All windows (`rama/browser.py:712`) and the system-monitor dialog share it, so psutil/sysctl work is fixed instead of scaling with window count. Covered by `tests/test_system_sampler.py`.
3. **WebEngine tuning** — `rama/profiles.py:540` enables DNS prefetch and the back/forward cache, and every profile (not just the default one) receives the disk cache limit (`cache_mb`, default 300 MB) at `rama/profiles.py:547`. Back/forward navigation and repeat loads benefit without changing privacy behavior.
4. **Test-harness stability** — the sampler no longer queues a `QTimer.singleShot` prime; tests therefore do not pump the event loop after WebEngine/QML teardown. The full suite is green in one process.

### 29.3 Productivity: Rama Command

`rama/command_palette.py` adds a single fuzzy surface, bound to **Ctrl+K** with **Ctrl+Shift+P** as an alternate, action `palette` in `rama/browser.py:269`, entry point `show_command_palette` at `rama/browser.py:1089`:

- Searches open tabs, browser commands, bookmarks, history, note titles/text/tags, reminders, clipboard text, recently closed tabs, and offers to open anything that looks like a URL.
- `>` restricts to commands, `@` restricts to open tabs; kinds are boosted so tab switches beat generic URL matches.
- `Enter` executes in place (switching an already-open tab instead of duplicating it); `Shift+Enter` opens links in a new tab. Bookmark duplicates of the same URL are deduplicated against history.
- Covered by nine tests in `tests/test_command_palette.py`, including ranking, mode prefixes, deduplication, and tab reuse.

README's feature list now documents the palette.

### 29.4 Security posture

No cryptography, key-derivation, backup, sync, or fail-closed semantics were changed. The vault refactor preserves the existing rules: an unreadable/absent Keychain item never silently replaces an existing local key, a missing key never overwrites encrypted data, and status reporting remains read-only.
