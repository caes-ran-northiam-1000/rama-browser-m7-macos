# The Great Extended Master Plan — Rama Browser Desktop

*Version 1.0 · drafted 2026-11-18 · grounded in direct source review of all 66 `rama/` modules, the packaged build, the benchmark baselines, and the corrected audit (`full_audit_rama_browser.md`, incl. Verification Addendum §29).*

---

## 0. Purpose, method, and how to read this plan

Rama's mission: **a very fast, efficient, powerful, deeply productive browser with its own uniquenesses** — local-first, private by default, no accounts, no telemetry, no cloud dependency.

This plan defines the path from Rama 8.0.0 (Melbourne 7) to genuine **mastery**: every subsystem measured against explicit budgets, every corner of the product hardened, and every differentiator deepened. It is written to be executed, not admired.

**Method rules the plan obeys:**

1. **Evidence before strategy.** Every claim about the current product carries a `file:line` anchor verified on this tree (2026-11-18). Claims that could not be verified are labeled.
2. **Measurement before and after.** Nothing is declared "faster" or "safer" without a before/after number from `benchmarks/browser_benchmark.py`, `RAMA_STARTUP_TRACE_PATH`, or a test.
3. **Every phase has a gate.** A phase is done only when its acceptance criteria are demonstrably met. A gate is a table row, not a feeling.
4. **Invariant preservation.** Every phase must re-verify the non-negotiables in §2. A perf win that weakens fail-closed crypto is a regression, not a win.
5. **Honest scoping.** Effort estimates are S (< 1 day), M (≤ 1 week), L (≤ 1 month), XL (multi-month). Anything XL is broken into a spike with a kill criterion.

**Reading order:** §1 tells you where the product actually is. §2 lists what may never be violated. §3 is the honest constraint analysis — read it before believing any phase. §4 is the plan (M0–M9). §5–§9 are the instruments: metrics, matrices, risks, non-goals, sequence. §10 is the evidence appendix.

---

## 1. Verified baseline — where Rama stands today

### 1.1 Product shape

| Attribute | Value (verified) |
|---|---|
| Stack | Python 3.11 (release pin), PySide6 6.12.0 / Qt 6.12 / QtWebEngine (Chromium 140), macOS arm64 |
| Size | ~22,200 LOC across 66 modules; largest: browser.py 2,901 · backup.py 1,315 · settings_panel.py 1,088 · notes_panel.py 994 |
| Version | 8.0.0 (`rama/version.py:3`), unsigned onedir `.app` + DMG 231 MB (`Rama.spec:80-81`, `codesign_identity=None`) |
| Tests | 34 files, 221 tests, green in 12.7 s (pinned venv, offscreen) |
| Benchmark baseline | cold start / first-window paint **886.8 ms** on Apple M2 (`benchmarks/baselines/macos-arm64-qt6.12.json`, 2026-11-12) |

### 1.2 What already works well (keep and deepen)

- **Productivity core is real and rich:** 47 keyboard actions (browser.py:262-311), Rama Command palette with 9 entry kinds + fuzzy ranking + tab reuse (command_palette.py), notes with rich editor, note-to-note links, attachments, durable save/rollback transactions (notes_panel.py:314-332), reminders with repeat/snooze (tasks_panel.py:660-679, reminders.py), encrypted clipboard history with atomic image migration (stores.py:442-479), reader/docviewer/PiP/gestures, settings search (settings_panel.py:133-197).
- **Data safety engineering:** atomic tmp+`os.replace` writes everywhere, tombstones, refuses-to-overwrite-corrupt stores (stores.py:114-120), backup with strict header validation, sha256 digests, pre-restore snapshot and automatic rollback (backup.py:689-1315).
- **Lazy tabs + memory pressure discard:** `DeferredTab` placeholders, 15-min idle threshold, dirty-form check before discard (widgets.py:25-49, memory_policy.py:34-58, browser.py:1376-1433).
- **Observability groundwork:** opt-in JSONL startup trace (startup_trace.py), benchmark probe with paint/RSS/tab-sweep metrics (benchmarking.py), shared `SystemSampler` (system_monitor.py:84), protected-data lifecycle inventory (data_lifecycle.py:52-75).

### 1.3 The honest weakness list (each is addressed by a phase)

| # | Weakness | Evidence | Severity |
|---|---|---|---|
| W1 | **Unsigned, unnotarized release** → Gatekeeper friction + Keychain ACL identity churn on every rebuild (the single most user-hostile defect) | `Rama.spec:80-81`; audit F1 | Critical |
| W2 | **`rama/omnibox.py` is dead code** — arithmetic, unit and currency conversion are implemented but never wired into the address bar; README's omnibox claims are untrue today | zero imports of `omnibox` in `rama/` (grep 2026-11-18); address suggestions are bookmark+history substring matching in popups.py:203 | Critical (trust) |
| W3 | **Blocker is a 75-domain static list** — no cosmetic filtering, no scriptlets, no EasyList/ABP syntax, blocks non-main-frame only, no CNAME uncloaking | blocker.py:14-33, blocker.py:140-170 | High |
| W4 | **`browser.py` god object** — 2,901 lines, 178 methods, 2 classes; ~1,900 lines belong in 6 extractable modules (§M2) | structural census | High |
| W5 | **Most personal data is plaintext at rest** — history, bookmarks, notes(+attachments), tasks, workspaces, downloads (full URLs), session, sync tracker; only clipboard + sync-secret are app-encrypted | data_lifecycle.py:52-75 | High |
| W6 | **Startup critical path carries everything** — WebEngine imports, all stores, clipboard cipher, password store, NewsFeed fetch, SyncManager start, multiple potential modal dialogs, profile construction — all before `app.exec()` | app.py:310-432 | High |
| W7 | **Test blind spots** — settings_panel (1,088 lines) has zero tests; reader/docviewer/pip/news/tasks-UI/blocker-matching/backup-crypto/downloads-retry untested | test inventory | High |
| W8 | **Auth fallback is a click-through** — "Continue?" dialog grants autofill access when Touch ID unavailable | security.py:384-388 | Medium |
| W9 | **Sync tombstone TTL 90 days vs. eternal local tombstones** — deletes can resurrect after long offline gaps; sync_state.json holds record keys+hashes in plaintext | syncing.py:42, syncing.py:251-258 | Medium |
| W10 | **Deterministic scrypt with static salt** for clipboard sync key (`n=2¹⁴`, fixed salt) | vault.py:574-579 | Medium |
| W11 | **Profile isolation is partial** — cookies/site data/passwords are per-profile; history, bookmarks, notes, downloads, workspaces are shared globally | stores.py:276-343, workspaces.py | Medium |
| W12 | **No i18n** — zero `tr()` calls; **accessibility is thin** — ~31 accessible names app-wide, opaque `setItemWidget` cards, no audit | greps; UI report §11-12 | Medium |
| W13 | **HTTPS upgrade off by default; fingerprint protection off by default** | profiles.py:559, profiles.py:582 | Medium |
| W14 | **Downloads pipeline trusts everything** — no MIME/extension sniffing, no quarantine warning, retry blindly re-fetches the stored URL | downloads.py:77-107, downloads.py:183-194 | Medium |
| W15 | **Repository temp files not 0600** (unlike vault/credential paths); small known bugs (duplicate perf-dashboard card settings_panel.py:988-989, stray `import time` settings_panel.py:1088) | code | Low |
| W16 | **No update mechanism, no crash diagnostics, no CI** — validator + benchmark exist but nothing enforces them on every change | no `.github/` in tree | Medium |

---

## 2. Non-negotiable invariants (re-verified at every phase gate)

1. **Fail closed on protected data.** A missing/unreadable key never provisions a replacement over existing ciphertext (vault.py:246-256); undecryptable stores are preserved as `.undecryptable` and writes are refused (stores.py:210-219).
2. **Never silently overwrite.** Atomic tmp+`os.replace`; migration refuses to replace newer files and verifies copies byte-for-byte (repository.py:114-134); restore rolls back automatically on any failure (backup.py:1215-1315).
3. **No secrets in logs, traces, or memory dumps.** Privacy log stays URL-free (blocker.py:36-47); startup trace records events, not payloads.
4. **Local-first.** No account, no telemetry, no network requirement for core browsing. Network features (currency rates, news RSS) must degrade silently offline with stale-while-refresh behavior (the currency path already does this — omnibox.py:140-154).
5. **Deletion is durable and explicit.** Tombstone semantics preserved; sync merges never delete local data on conflict (edit beats delete, syncing.py:383-389).
6. **Benchmark/test environment isolation.** `RAMA_BENCHMARK_*` env knobs keep tests and benchmarks from touching real user data (config.py:60-67).
7. **Compatibility contract.** `Rama.spec` hard-fails on wrong Python/Qt; release validation must pass before any artifact ships.
8. **No secret ever enters a backup in a recoverable-off-device form** without explicit user consent (the clipboard key currently ships inside encrypted backups by design — keep it consent-gated and documented, backup.py:433-442).

---

## 3. Honest constraint analysis — the limits of this stack

These constraints shape every phase. Ignoring them is how roadmaps die.

**C1. QtWebEngine is Chromium, but a frozen snapshot.** Chromium 140 today; Qt tracks Chromium releases with a lag, and Rama cannot chase Chromium security bulletins independently. *Implication:* Rama must (a) track PySide6 releases closely, (b) treat blocker/privacy work as app-level defense (interceptor + injected scripts) rather than Chromium-level patching, and (c) keep an eye on Qt LTS cadence. **Decision: stay on QtWebEngine.** A CEF/Chromium-embedding rewrite is XL, buys no user-visible win this year, and would rewrite 100% of the UI. Re-evaluate only if a must-have feature is impossible via the interceptor/injection surface (kill criterion recorded in M8).

**C2. The interceptor sees requests; it does not see DOM.** Cosmetic filtering therefore must be delivered as injected JavaScript/CSS at `DocumentCreation` — Rama already runs 5 injected scripts with an idempotent install path (profiles.py:349-382), so the mechanism exists; the engine does not.

**C3. Python UI thread discipline is a hard ceiling.** Anything heavier than ~5 ms per frame on the main thread shows up as jank. Rules: (a) no store I/O, no crypto, no JSON parsing > 100 KB on the UI thread — the QThreadPool + QRunnable pattern already used by currency rates (omnibox.py:195-211) is the house style; (b) all new recurring work must go through shared, ref-counted owners (`SystemSampler` is the template — one timer for the whole process, system_monitor.py:84).

**C4. Keychain ACLs bind to code signature.** Unsigned rebuilds produce a different identity, making previously written Keychain items unreadable — this is the root of W1's churn and of the fallback warnings users hit. Only proper signing (M0) truly fixes it; everything else is mitigation.

**C5. Per-profile Chromium processes are Qt's business.** Rama creates one `QWebEngineProfile` per browser profile plus one off-the-record private profile (profiles.py:319-335); it cannot control Chromium's process model. Memory budgets must therefore be measured empirically, not assumed.

**C6. Extension compatibility cannot be full.** A Chrome MV3 engine (service workers, full `chrome.*` API surface, offscreen documents) is not achievable in this stack without forking Chromium. What IS achievable: a meaningful subset — declarative network filtering (via interceptor), content scripts (via QWebEngineScript injection), userscripts, and a small `chrome.storage`-like API. The plan scopes M6 to exactly that subset, honestly labeled.

**C7. Cross-platform is real but not free.** QtWebEngine runs on Windows/Linux; the macOS-specific surface is genuinely small (Keychain service calls, LocalAuthentication, macOS notifications via osascript, gesture controller, traffic-light insets). The cost is in testing matrices and platform-specific QA, not porting. M8 treats it as a gated spike, not a promise.

---

## 4. The plan — ten milestones (M0–M9)

Ordering logic: **trust before features** (an unsigned app loses every user who looks), **correctness before speed** (you can't tune what you can't verify), **speed before breadth** (fast core beats many features), then **breadth**. Dependencies are explicit; phases may overlap where marked.

---

### M0 — Trust foundations: sign, notarize, update, ship (Effort: M/L · Priority: 1)

**Objective:** every installation behaves identically on every rebuild; the app can update itself safely; CI proves it.

**Why now:** W1 + W16. The audit's live launch hit Keychain fallback churn firsthand; Gatekeeper friction kills adoption; no `.github/` workflows exist, so the validator and benchmark harness run only when someone remembers.

**Work items:**
1. **Signing + notarization.** Apple Developer ID, `codesign_identity` set in `Rama.spec`, hardened runtime + entitlements file (WebEngine needs `allow-jit`, `allow-unsigned-executable-memory` for Chromium's V8), notarytool stapling, DMG signed. Add `scripts/release.py` orchestrating: validate → build → codesign → notarize → staple → packaged smoke → DMG.
2. **Keychain identity stability.** After signing, verify across two consecutive builds that `data-encryption-key` stays readable (no `.datakey` fallback, no warning dialog) — this is the acceptance test for W1.
3. **Updates via Sparkle** (battle-tested, open source, macOS-native): EdDSA-signed appcasts, staged rollout percentages, delta updates optional later. The updater must check on launch *after* first paint (never on the critical path), be fully disable-able, and never phone home beyond the appcast request.
4. **CI pipeline** (`.github/workflows/ci.yml`): every PR runs the pinned-3.11 test suite + `release_validation.py` + benchmark with `RAMA_BENCHMARK_DATA_DIR` isolation; release tags run the packaged smoke and attach artifacts. Keep `Rama.spec`'s hard version pins.
5. **Release train:** version → tag → signed build → notarized DMG → appcast, documented in one script and one README section.

**Acceptance gate (all must hold):**
- [ ] Two consecutive signed builds read the same Keychain item with zero fallback warnings.
- [ ] `spctl -a` and `xcrun notarytool` both pass on the DMG.
- [ ] CI runs on every PR in < 10 min and blocks on red.
- [ ] An end-to-end update from the prior release installs without user data loss (tested on a clean macOS VM + a real profile).

**Risks:** Apple developer account/cost; Sparkle integration in a PyInstaller app (framework embedding is finicky — spike first, 1 day). *Rollback:* unsigned builds remain buildable until the first signed release is proven.

---

### M1 — Correctness mastery: make behavior provable (Effort: M · Priority: 1, parallel with M0)

**Objective:** every subsystem that can lose or corrupt user data, or mislead about privacy, is under test; the harness fragility (audit F5) is eliminated structurally.

**Work items:**
1. **Cover the untested core** (evidence: test inventory):
   - `settings_panel.py` — one test per tab exercising real store effects (clear-data flows, shortcut editor duplicate rejection, cache-size application to live profiles).
   - `blocker.py` — table-driven tests: first-party exemption, suffix matching, IDNA, HTTPS-upgrade skip-list, custom list parsing (comment/wildcard/invalid lines).
   - `backup.py` — direct crypto roundtrips: wrong passphrase, wrong recovery key, truncated file, decompression-bomb caps, category tamper (digest mismatch → rollback), header field fuzzing.
   - `downloads.py` — retry/delete-file/collision/ask-dir paths; URL re-fetch safety (M5 will restrict this).
   - `reader.py`, `docviewer.py` (RTF parser table tests), `pip.py` (DOM restore), `news.py` (cache/TTL), tasks UI recurrence/snooze, workspaces × profiles matrix.
   - `profiles.py` — script injection idempotence, per-profile storage paths, third-party cookie filter matrix.
2. **Property-based tests** (hypothesis, dev-only dependency): sync three-way merge commutativity/idempotence, tombstone semantics, JsonStore crash-recovery (kill process mid-write → next open refuses to corrupt), omnibox AST fuzzer against the whitelist (rejects, never crashes).
3. **Harness hardening:** the qWait-after-WebEngine-teardown segfault is eliminated by contract: a shared test base class owns the single `QApplication`, and `QTest.qWait` use requires a `@pytest.mark`-style guard (unittest equivalent: a `requires_event_loop` decorator that processes events only via a dedicated helper window). Also fix the two known nits (duplicate perf-dashboard card settings_panel.py:988-989, stray `import time` settings_panel.py:1088).
4. **Static gates:** extend `tests/test_static.py` (AST bans) with: no `time.sleep` on the UI thread, no `keyring` calls outside `vault`/`security`/`credential_store`, no `QTimer` with interval < 100 ms outside motion/animation modules, forbidden globals writes outside `state.py` owners.
5. **README↔code contract test** (exists as `test_feature_data.py`): extend it to assert each README feature claim maps to an import path — this test would have caught W2.

**Acceptance gate:**
- [ ] ≥ 380 tests, all green < 30 s; coverage (pytest-cov, dev-only) ≥ 75% of `rama/`, ≥ 90% for `vault`, `security`, `backup`, `syncing`, `stores`, `blocker`, `downloads`.
- [ ] README-claim contract test fails when a claim has no code backing.
- [ ] Property suites run in CI nightly, seed-reproduce on failure.

**Risks:** over-testing UI pixel details — keep UI tests behavioral (state after interaction), not geometric.

---

### M2 — Architecture mastery: end the god object, slim the boot path (Effort: L · Priority: 2)

**Objective:** `browser.py` becomes a coordinator, not a continent; `state.py` becomes explicit; startup imports shrink. Zero behavior change.

**Why now:** W4 + W6. Every feature added to a 2,901-line class raises regression odds; the audit identified ~1,900 extractable lines. Doing this before the big feature phases means the new phases land in small modules.

**Work items:**
1. **Extraction order** (each step: move code, run full suite + golden UI smoke, commit; no edits to logic):
   1. `rama/window_layout.py` ← §3C UI construction (~300 lines; `_build_ui` becomes a declarative function in the new module).
   2. `rama/actions.py` ← §3B action/shortcut registry (~285 lines; `A()`/`_act` table + shortcut override persistence).
   3. `rama/tab_manager.py` ← §3D tab lifecycle (~440 lines; add/close/materialize/reorder/move-to-group).
   4. `rama/tab_events.py` ← §3E webview signal → UI sync (~465 lines; load progress, title/url sync, audio state).
   5. `rama/context_menu.py` ← §3I context menu, permissions, password candidate queue (~260 lines).
   6. `rama/menu_builder.py` ← §3L profiles/unified menu/tabs dropdown (~170 lines).
   7. Target: `browser.py` ≤ 1,200 lines (window shell + wiring only), with a static test enforcing a **LOC budget per module** (new code must arrive in new modules).
2. **State surface contract:** wrap the 27 `state.py` globals behind explicit accessor functions; add the static test "no module other than the documented owner assigns `state.X`" (current mutators: `app.py`, `profiles.py`, `browser.py` — evidence in the audit's state census).
3. **Import-time reduction (feeds M3):**
   - Defer `rama.browser` import until after `QApplication` exists (already ordered) but additionally lazy-import panels inside `panel_registry` (each panel built on first `show_panel`, already lazy — extend to import time).
   - Move `NewsFeed` construction + first fetch fully off the critical path: construct on `QTimer.singleShot(1500, …)` — it already delays fetch 1.5 s (news.py:13-61); make the *construction* deferred too.
   - `SyncManager.start()` → `QTimer.singleShot(0, …)` after exec begins; write-on-quit behavior unchanged.
   - `make_profiles()`: create the persistent profile synchronously (needed by first window) but create named profiles **only on first use** (already the `get_profile` model — verify the private profile is also lazy).
   - Measure: `RAMA_STARTUP_TRACE_PATH` before/after each change; budget table in §5.
4. **Timer census:** one process-wide owner per concern. After M2's `SystemSampler` work: spinner (16 ms, animation only), session debounce (1 s), memory fallback (30 s, only when `BrowserServices` absent — keep as fallback, browser.py:219-223), password-candidate expiry (120 s). No new timers without a shared owner; static test enforces the census.

**Acceptance gate:**
- [ ] `browser.py` ≤ 1,200 lines; each extracted module ≤ 500 lines with a single responsibility; full suite green at every commit; zero user-visible behavior diffs in the golden smoke list (open/close tabs, groups, split view, panels, context menu, palette, profiles, print/PDF, devtools).
- [ ] Startup trace shows `application.modules.import` stage reduced ≥ 25% from baseline.
- [ ] Static budget test enforced in CI.

**Risks:** subtle `self`-binding bugs during extraction — mitigate by mechanical moves only (no refactoring inside the move), plus the 221-test suite and golden smoke.

---

### M3 — Speed mastery: budgets, not vibes (Effort: M/L · Priority: 3, after M2 foundations)

**Objective:** make the fastest browser on the hardware it ships for, with numbers owned per subsystem. Baseline today: cold start/paint **886.8 ms** (M2 machine) — good; interactive-readiness and steady-state memory are unmeasured.

**Work items:**
1. **Define and instrument the real metric: time-to-interactive (TTI).** Paint ≠ ready (the benchmark already says so, `interactive_time_measurement.measured=false`). Add a probe: first window shown + first `AddressBar.focus` accepted + first omnibox suggestion computed. Measure weekly in CI on the benchmark machine; publish in baselines.
2. **Startup budget table** (targets on M2-class hardware, p50):
   | Stage | Now | Target | Lever |
   |---|---|---|---|
   | Python + Qt import | measured in trace | −15% | defer `browser`/`panels` imports (M2), precompile with `python -O` |
   | Store init (10+ JSON files) | on critical path | < 25 ms | stagger non-UI stores (`history`, `bookmarks` can lazy-load on first panel/palette use) |
   | `vault.cipher()` + password store | 1 keychain read (done in 8.0.1) | keep ≤ 1 read; total < 30 ms | done; guard against regressions (test exists) |
   | `make_profiles` | synchronous | < 60 ms | lazy named profiles; keep default profile sync |
   | News + sync start | synchronous | 0 ms on critical path | deferred (M2 item 3) |
   | Dialogs before exec | up to 4 possible (legacy migration, wipe failure, clipboard errors, keychain warning, profile unlock) | ≤ 1, and only when something is actually wrong | aggregate non-blocking warnings into a single post-paint review sheet |
   | **Total TTI** | unmeasured | **≤ 1.2 s p50, ≤ 2.0 s p95** | all of the above |
3. **Session restore at scale:** restoring 50+ deferred tabs materializes on activation — add **priority materialization order** (visible tab → adjacent tabs → recently-used order) and keep `DeferredTab` placeholders for the rest; measure RSS at 50 tabs (today unmeasured): target ≤ 420 MB with 1 loaded + 49 deferred.
4. **Renderer and cache tuning (measured, each individually flag-gated):**
   - Keep DNS prefetch + back-forward cache + per-profile 300 MB cache (shipped 8.0.1, profiles.py:540-550).
   - Evaluate: `--enable-features=PartialAddressLineAndSuggestionCulling`-style Chromium experiments are off-limits (flag surface changes per Chromium version) — instead tune what Qt exposes: JS background throttling defaults, `cache_mb` default validation via benchmark sweep (128/300/512 MB → pick by cold-navigation p50).
   - Tab switch p95 ≤ 80 ms loaded-to-loaded (measure with `StartupBenchmarkProbe` tab sweep; today median recorded, enforce budget in CI).
5. **Memory policy maturation:** the discard path exists but requires 15 min idle and caps 3 tabs/check (memory_policy.py:5-9). Add a **user-visible "Tabs" memory view** (per-tab RSS estimate from the resource manager snapshot, services.py:21-63) and an "Unload background tabs now" action; tune `MIN_IDLE_SECONDS` by measurement, not folklore.
6. **Renderer crash resilience:** wire `renderProcessTerminated` → per-tab crash card with one-click reload (check current behavior in `RamaPage`; add tests).

**Acceptance gate:**
- [ ] Baselines JSON gains `tti_ms`, `rss_at_50_tabs`, `tab_switch_p95`; CI compares release builds against baselines with 10% fail threshold.
- [ ] All budget rows above hit their targets on the benchmark machine, p50 and p95 reported.
- [ ] No startup stage regresses: trace diff required in every perf-affecting PR.

**Risks:** micro-optimizing Python where Chromium dominates — the trace will show where time actually goes; follow the data.

---

### M4 — Privacy & security mastery (Effort: L/XL split into sub-phases · Priority: 4)

**Objective:** privacy that is real, explainable, and testable — without breaking the web.

**M4a. Blocker v2 — a real filter engine (the flagship privacy work).**
1. **Engine:** embed a filter-list compiler (build-time Python script) that compiles EasyList + EasyPrivacy + Rama defaults into a compact serialized matcher (domain-suffix trie + URL-pattern automaton) shipped as an asset; runtime is pure Python but runs only at request time on the IO thread — keep per-request cost ≤ 0.1 ms via precompiled match structures (measure with a 10k-request replay corpus).
2. **Scope, honestly:** request blocking for images/scripts/subdocuments/`websocket`/`ping` (interceptor sees resource types), `$third-party`/`$first-party`/`$domain=` modifiers, exception rules (`@@`), and **cosmetic filtering** via injected CSS at `DocumentCreation` using the existing script-injection pipeline (profiles.py:349-382). No scriptlet ecosystem in v2; v2.1 adds the 10 most common uBO scriptlets as hand-audited injected JS.
3. **List lifecycle:** lists bundled at build time; user-updatable via "Import filter list…" (file or URL, size-capped, validated); per-site overrides keep working through the existing `site_privacy` rules.
4. **Proof:** a replay corpus (100 recorded pages, locally stored, no network in CI) — blocked/allowed decisions must match a reference expectation set ≥ 98%; blocked-request log keeps the URL-free policy (blocker.py:36-47 stays).
5. **Keep the promise small on the surface:** the policy card in Settings must say exactly what v2 does and does not do (no promise of uBO parity).

**M4b. TLS and credential hardening.**
- HTTPS-first mode **default ON** with one-click per-site opt-out (the mechanism exists: `https_only` default False today, profiles.py:559); add a memory-only HSTS-style cache for upgraded hosts; keep localhost/LAN exemptions (blocker.py:147-154 logic reused).
- Replace `Auth._fallback` click-through: when biometrics/password auth is unavailable, autofill requires **explicit per-session opt-in** stored only in memory (never "Continue?" forever, security.py:384-388).
- Password index rows live in QSettings (`pw_index`) — move to the encrypted store or add vault wrapping (origins/usernames are personal metadata; evidence security.py:76-95).
- `Repository.write_text/write_bytes` → 0600 temp files (parity with vault/local-credential paths, W15).

**M4c. Encryption at rest — staged, honest, opt-out.**
- **v1 (shippable in one release):** encrypt `history.json`, `session.json`, `downloads.json` under the existing vault key (mechanism proven by `encrypted=True` JsonStore, stores.py:254-257); add per-store opt-out for users who want greppable history; document that WebEngine cookies/localStorage remain engine-managed (never hand-roll cookie crypto).
- **v2:** `sync_state.json` encryption (it currently leaks record keys + hashes, syncing.py:251-258); notes attachments encrypted like clipboard images (atomic migration pattern exists, stores.py:442-479).
- **Key hierarchy stays:** one vault key (Keychain primary, `.datakey` documented weaker fallback); introduce **versioned KDF envelope** for the sync key (v2: random per-device salt + `n=2¹⁷`, with v1 fallback for existing groups; migration prompt, no silent break) — addresses W10 while preserving the "same passphrase → same key" property via explicit group salt exchange (sync docs already carry device docs; add a `salt` field with integrity).

**M4d. Download safety.**
- Dangerous-type warning (dmg/pkg/app/executable bit) before open; MIME/extension sniffing on completion (first bytes, not just filename); quarantine via Finder metadata; disable blind URL retry after N failures and never retry on auth-protected URLs without re-confirmation (downloads.py:183-194).

**M4e. Isolation completion (W11).**
- Add per-profile history/bookmarks filtering **at the store layer** (add `profile_id` to records with migration; default profile reads include all — or a Settings switch "isolate browsing data per profile", default matching current behavior). Full isolation is a product decision; ship it as an explicit opt-in toggle with a data-migration tool, not silently.

**Acceptance gate:**
- [ ] Replay corpus passes ≥ 98%; per-request interceptor cost measured ≤ 0.1 ms p95.
- [ ] HTTPS-first on by default; broken-site opt-out flow tested against 20 problem sites.
- [ ] `Auth._fallback` gone; index no longer plaintext; temp files 0600.
- [ ] v1 stores encrypted with a documented, tested migration (old plaintext files upgrade in place — the legacy-upgrade path exists, stores.py:127-128).
- [ ] Threat-model doc updated: what is protected from whom (disk theft vs. malware vs. network), no overclaims.

**Risks:** cosmetic filtering false positives (mitigate: default to EasyList only; EasyPrivacy as opt-in; instant per-site disable); interceptor latency regressions (replay budget in CI); encrypting session.json interacts with restore — land it last in M4c.

---

### M5 — Productivity mastery: deepen the differentiators (Effort: L · Priority: 5, overlaps M3-M4 tail)

**Objective:** the productivity surface becomes the reason people choose Rama — and it must first be *true* (W2).

**Work items:**
1. **Wire the omnibox (fix W2):** route `AddressDropdown` through `rama/omnibox.py`: arithmetic (`calculate`), units, currency (stale-while-refresh already implemented, omnibox.py:140-154), then bookmarks/history/fuzzy title matching, then palette-style entries (tabs open → "switch", else "search"). One suggestion engine, one ranking model, shared with the palette (extract `fuzzy_score` into `rama/fuzzy.py`). Update README only after wiring is real (contract test from M1 keeps it honest).
2. **Palette v2 ("the cockpit"):** inline preview pane (selected entry → preview for notes/tabs/bookmarks), multi-step chaining (`>` filter then arithmetic ops like `sort by`), `?` mode (search within current page text via `findText`), scoring learning from selections (small local frequency map in QSettings, no network).
3. **Tab mastery:** tree tabs (child relationships via "opened from"), duplicate-tab detection on open, per-tab memory estimate row in vertical tabs panel (feeds M3 item 5), "collapse tree" behavior, keyboard-driven tab jump mode in palette (`@` already exists).
4. **Workspaces as first-class modes:** auto-workspace per profile option, workspace switcher in palette, "open set of bookmarks as workspace", per-workspace default search engine. All local, all snapshot-based (existing model, workspaces.py).
5. **Notes depth:** backlinks panel (the `rama-note://` link graph already exists — build the reverse index on note load, notes_panel.py:549-580), `[[wikilink]]` autocomplete in the editor, note templates, export folder of notes as a static HTML site (local, one command).
6. **Tasks:** generalize recurrence (interval rules beyond daily/weekly — reminders.py:10-22), import iCal/vCalendar for due dates, "today" digest notification (opt-in, local).
7. **Reader/list mastery:** reading-list panel additions (already a data category) — "read later" context-menu item with offline capture via existing `printToPdf`/save-page path, queue UI, position memory.
8. **Downloads panel:** resume support (QtWebEngine `DownloadItem` supports pause/resume — expose it), integrity summary, per-file "open in docviewer".

**Acceptance gate:**
- [ ] README omnibox claims true and contract-tested; `omnibox.py` imported by runtime code.
- [ ] Each palette v2 feature keyboard-reachable in ≤ 2 keys from Ctrl+K.
- [ ] Tree tabs + backlinks shipped with UI smoke tests; no regression in the golden list from M2.

**Risks:** suggestion-engine rewrite destabilizing the address bar — keep old `AddressDropdown` behavior behind the new engine, A/B via a Settings toggle during one release.

---

### M6 — Ecosystem: extensions-honest, userscripts, interop (Effort: XL broken into S/M slices · Priority: 6)

**Objective:** meet users where they are, within constraint C6 — labeled honestly.

**Work items:**
1. **Userscript engine (GM-lite):** injection at `DocumentCreation`/`DocumentReady` (existing `QWebEngineScript` pipeline), `GM_getValue/GM_setValue` (backed by an encrypted JsonStore per script), `GM_addStyle`, `GM_xmlhttpRequest` (routed through the interceptor with user consent per script), sandboxed in the existing isolated-world pattern used by PASSWORD_JS (security.py:391). Install from `.user.js` file or URL; script manager panel; every script's permissions shown plainly.
2. **Bookmarklets:** auto-complete in omnibox, execution via internal scheme (pattern exists: `rama://` handling in `RamaPage.acceptNavigationRequest`, widgets.py:117-128).
3. **Import/export interop:** bookmarks+history import from Chrome/Edge/Firefox (HTML bookmarks + `History` sqlite readers, dev-deps only at import time), passwords import from Chrome/Safari (Keychain-backed, read-only, explicit consent), full profile export = existing backup (extend categories: reading lists already exist; add per-profile export).
4. **Web-app install ("install site as app"):** creates a workspace-like shim — a dedicated `BrowserWindow` without chrome bound to a start URL with its own icon, backed by per-site profile data. Not a PWA engine (no service-worker install events surfaced), and the Settings copy must say so.
5. **Declarative extensions (subset) — only after userscripts prove demand:** content-script declaration via a `.ramax` manifest (name, matches, scripts, permissions), no background pages, no remote code (policy: all code local, reviewable). Keep the surface at most 10 APIs.

**Acceptance gate:**
- [ ] 20 popular userscripts from the community run correctly on a recorded test page set, with no cross-script leakage (isolated worlds).
- [ ] Import round-trips: Chrome → Rama → backup → restore yields identical bookmark/history counts.
- [ ] Policy doc: exactly which extension behaviors Rama will never support (remote code, background network daemons).

**Risks:** userscripts = arbitrary code execution — mitigate with per-script permission prompts, isolated worlds, and no `GM_*` file APIs in v1.

---

### M7 — Data & sync mastery (Effort: L · Priority: 7)

**Objective:** sync that never surprises, backup that never loses.

**Work items:**
1. **Tombstone harmony (W9):** adopt the 90-day TTL *locally* too for synced categories (or make TTL configurable per category); document resurrection risk in Settings > Sync; add "purge tombstones" maintenance action (JsonStore `purge_all` exists, stores.py:186-197).
2. **Sync doc format v2** (flagged, with v1 readers kept): per-device salt field for the derived key envelope (M4c), incremental category payloads (only changed keys per cycle — current format already stores per-key records; add a `since` cursor), explicit category-level schema version.
3. **Conflict UX:** surfacing existing conflict copies (deterministic UUIDs, syncing.py:429-442) in a small "Sync conflicts" review sheet instead of only log lines; keep edit-beats-delete (invariant 5).
4. **Backup depth:** scheduled weekly backup (user-chosen folder, prompt-free after consent), incremental backups via snapshot diff (category digests exist), auto-verify last backup on quit (digest re-read exists, data_lifecycle.py:180-215), prune policy for rollback snapshots (currently newest 5, backup.py:845-847 — expose count).
5. **Recovery paths:** sync passphrase change currently impossible with existing encrypted history (sync_ui.py:103-107) — add a documented "rotate devices" flow (fresh group, one-time re-pair) instead of leaving users stuck.

**Acceptance gate:**
- [ ] Property tests (M1) prove merge idempotence/commutativity across randomized 3-device histories incl. tombstones.
- [ ] v2 format lands behind a flag with v1 interop test; zero-data-loss drill scripted.
- [ ] Scheduled backup + verify-on-quit shipped; recovery drill documented in README.

---

### M8 — Reach: i18n, accessibility, cross-platform (Effort: XL, gated · Priority: 8)

**Objective:** Rama usable by everyone on macOS first; evidence-based decision on Windows/Linux.

**Work items:**
1. **Accessibility program:** audit every panel/popup/dialog: `setAccessibleName`/`Description` on all interactive widgets (31 today → target: 100% of tab-order participants), replace opaque `setItemWidget` cards with accessible list-item delegates or composite accessible names, keyboard-complete flows (palette, notes editor, tasks kanban), VoiceOver test scripts per core flow (browse, search, notes, reminders, settings, passwords), respect `reduce_motion` everywhere (motion.py already does — extend to new animations).
2. **i18n infrastructure:** wrap user-facing strings with `tr()` via a mechanical extraction script + AST checker (static test: no new bare string literals in UI modules beyond a whitelist); Qt `.ts` pipeline in CI; ship English + 2 pilot languages (community-translated) with the app's terminology glossary. This is XL; slice it per-module starting with panels.
3. **Cross-platform gate (not a promise):** 2-week spike building an unsigned Linux + Windows build with CI; measure: keyring backends (SecretService/Credential Manager), notifications (notify-send/toast), gesture replacements, font/theming regressions, WebEngine flags. **Kill criterion:** if Chromium-on-Windows/Linux or keyring parity needs > 3 months of continuous work, defer with a documented rationale — macOS excellence beats two mediocre ports.

**Acceptance gate:**
- [ ] VoiceOver walkthrough of 6 core flows scripted and passing; audit sheet with zero critical findings.
- [ ] `tr()` extraction complete for panels + browser chrome; 2 languages shipped.
- [ ] Spike report with go/no-go and a written rationale.

---

### M9 — Operations & observability (Effort: M · Priority: 9)

**Objective:** Rama earns trust after install, not just before it.

**Work items:**
1. **Crash + diagnostic story, privacy-preserving by default:** faulthandler + QtWebEngine crash logs written locally to `DATA_DIR/diagnostics/` (rotated, size-capped); "Export diagnostics…" button producing a redacted archive (no URLs, no secrets — reuse the blocker log's redaction discipline) for manual sharing. No network upload unless a user explicitly hosts it themselves.
2. **In-app performance dashboard maturation:** the QtQuick pilot exists (performance_dashboard.qml) — add TTI, RSS history, discard events, blocker decisions/min; fix the duplicate-card bug (W15) first.
3. **User-facing data transparency:** a "Your data" page in Settings generated from `data_lifecycle.py` (store inventory × encryption status × size × last-write) — turns W5's fix into a visible feature and keeps us honest forever.
4. **Release ops:** signed SBOM (requirements + versions), per-release benchmark diff posted as artifact, changelog automation from conventional commits.

**Acceptance gate:**
- [ ] Diagnostics export round-trips and contains zero URLs/secrets (tested).
- [ ] "Your data" page ships with the M4c encryption states live.
- [ ] Every release artifact carries a benchmark diff vs. previous release.

---

## 5. Mastery metrics — the scoreboard

Maintained in `benchmarks/baselines/` + CI artifacts. Current column measured on this tree (2026-11-18) unless noted.

| Metric | Current | Target (M-gate) |
|---|---|---|
| Cold start / first paint (M2-class) | 886.8 ms | ≤ 700 ms (M3) |
| Time-to-interactive p50 / p95 | unmeasured | ≤ 1.2 s / ≤ 2.0 s (M3) |
| Tab switch p95 (loaded) | unmeasured | ≤ 80 ms (M3) |
| RSS @ 1 loaded + 49 deferred tabs | unmeasured | ≤ 420 MB (M3) |
| Keychain reads per launch | 1 (fixed 8.0.1) | 1 (permanent test) |
| Tests | 221 / 12.7 s | ≥ 380 / < 30 s (M1) |
| `rama/` coverage | unmeasured | ≥ 75% overall, ≥ 90% security core (M1) |
| browser.py LOC | 2,901 | ≤ 1,200 (M2) |
| Startup-stage count on critical path | ~12 | ≤ 8 (M3) |
| Blocker corpus match rate | n/a | ≥ 98% (M4) |
| Interceptor per-request p95 | unmeasured | ≤ 0.1 ms (M4) |
| README↔code claims | 1 false (omnibox) | 0 (M1, enforced) |
| Accessible widgets | 31 named | 100% interactive (M8) |
| Release | unsigned | signed + notarized + updates (M0) |

---

## 6. Workstream ↔ milestone acceptance matrix (summary)

| Milestone | Ships | Gate highlights |
|---|---|---|
| M0 Trust | signing, notarization, Sparkle, CI | Keychain stable across rebuilds; CI green per PR |
| M1 Correctness | test coverage, property tests, static gates, README contract | ≥ 380 tests; false-claim test catches dead features |
| M2 Architecture | browser.py split, state contract, import diet | ≤ 1,200 LOC; golden smoke unchanged; trace −25% import |
| M3 Speed | TTI probe, budgets, restore-at-scale, dashboards | budget table green; baselines extended |
| M4 Privacy | Blocker v2, HTTPS-first, Auth fix, encryption v1/v2, download safety, isolation toggle | corpus ≥ 98%; fail-closed invariants re-verified |
| M5 Productivity | omnibox wiring, palette v2, tree tabs, backlinks, workspaces, reader list | README claims true; ≤ 2 keys to any feature |
| M6 Ecosystem | userscripts GM-lite, bookmarklets, import/export, site-as-app | 20-script corpus; isolation proven |
| M7 Data | tombstone TTL harmony, sync v2, conflicts UI, scheduled backup | property-proven merges; zero-loss drills |
| M8 Reach | a11y program, i18n, platform spike | VoiceOver flows pass; go/no-go documented |
| M9 Ops | diagnostics, dashboards, data transparency, SBOM | redacted exports proven; benchmark diff per release |

---

## 7. Risk register (top risks, with owners-by-workstream)

| # | Risk | L×I | Mitigation |
|---|---|---|---|
| R1 | Signing/Sparkle integration stalls (PyInstaller + Sparkle frameworks) | M×H | 1-day spike before M0 commitment; fallback: signed-notarized DMG without updater, updater next release |
| R2 | browser.py extraction introduces subtle regressions | M×H | mechanical-move-only policy, 221-test suite + golden smoke per step, LOC budget prevents re-bloat |
| R3 | Blocker v2 false positives break sites | M×H | default = EasyList only; instant per-site disable; corpus replay in CI; user-import lists opt-in |
| R4 | Encryption v1 migration corrupts stores | L×H | reuse proven `.undecryptable` preserve + verify paths; migration on a copy-then-swap; rollback drill |
| R5 | Keychain edge states (mismatch, locked) regress under signing | M×H | state machine already tested; add signed-build ACL drill to M0 gate |
| R6 | Interceptor latency regresses page loads | L×M | ≤ 0.1 ms replay budget in CI; fallback to v1 list engine behind flag |
| R7 | Palette/omnibox unification confuses users | M×M | old behavior behind a toggle for one release; settings search pointers |
| R8 | Sync v2 breaks v1 devices mid-rollout | M×H | version field + v1 readers kept; staged enablement; property tests |
| R9 | Scope creep into "Chrome parity" | M×M | §8 anti-roadmap is binding; M6 policy doc caps the extension surface |
| R10 | Performance work optimized for benchmark machine, not users | M×M | budgets defined as p50/p95, measured on minimum supported hardware too (Intel? — decide in M3: arm64-only today per spec) |
| R11 | i18n/A11y effort dilutes core | M×L | strictly after M0-M4 gates; module-sliced |
| R12 | Maintainer bandwidth (single-project reality) | H×H | every milestone decomposed into ≤ 1-week slices; CI carries the invariant load; doc-first handoffs |

---

## 8. Anti-roadmap — what Rama will never do (uniqueness is subtraction)

1. **No telemetry, no analytics, no crash upload** without a user-held transport they configure themselves (M9's local-diagnostics model is the ceiling).
2. **No accounts, no sign-in, no subscription, no ads, no sponsored suggestions, no search-engine deals.** The omnibox never shows paid anything.
3. **No cloud dependency for any core feature.** Sync is a folder; backup is a file; everything else is local.
4. **No remote code execution surfaces:** no extension remote code, no scriptlet auto-updates from third parties without explicit user import.
5. **No custom window chrome against platform norms** (README already commits to native frames) — except the existing deliberate macOS traffic-light inset.
6. **No page-content indexing/history scraping without an explicit, revocable, documented opt-in** (README's non-goal stays until the policy work in M8/M9 is done — semantic search remains out unless it ships local-only with the full consent UX designed first).
7. **No feature without a test and a README↔code contract entry.**

---

## 9. Sequenced roadmap (12 months, 6 release trains)

| Train | Milestones | Theme |
|---|---|---|
| 8.1 (weeks 1-4) | M0 + M1 | "Signed, tested, honest" — signing, CI, coverage, omnibox README truth (W2 wired as hotfix) |
| 8.2 (weeks 5-10) | M2 + M3 part 1 | "Fast foundations" — architecture split, TTI probe, import diet |
| 8.3 (weeks 11-16) | M3 rest + M4a | "Speed + the real blocker" — budgets green, Blocker v2 |
| 8.4 (weeks 17-24) | M4b-e + M5 | "Private + productive" — HTTPS-first, encryption v1, downloads hardening; omnibox/palette/tabs depth |
| 8.5 (weeks 25-32) | M6 + M7 | "Ecosystem + sync v2" — userscripts, import, tombstone harmony, scheduled backup |
| 8.6 (weeks 33-44) | M8 + M9 | "Everyone + trust after install" — a11y/i18n pilots, diagnostics, data transparency; platform go/no-go |

Parallel tracks throughout: perf budget CI from M3 onward; security property tests nightly from M1 onward.

---

## 10. Evidence appendix — primary anchors used above

- Startup: `rama/app.py:278-516` (stages), `rama/app.py:310-317` (critical imports), `rama/app.py:322-413` (dialogs/warnings), `rama/profiles.py:309-346` (profile creation), `rama/news.py:13-61`, `rama/startup_trace.py:24-62`.
- Performance: `rama/benchmarking.py:15-237`, `rama/performance.py:13-123`, `rama/services.py:10-87`, `rama/memory_policy.py:5-58`, `rama/system_monitor.py:84-171` (shared sampler), `benchmarks/baselines/macos-arm64-qt6.12.json`.
- Architecture: `rama/browser.py:96,175,238-311,527-829,830-1271,1272-1738,2147-2408` (census), `rama/state.py:3-26`, `rama/widgets.py:25-49` (DeferredTab), `rama/browser.py:145-169` (session debounce), `rama/browser.py:2413-2501` (snapshot/restore).
- Security/privacy: `rama/vault.py:115-195,208-278,574-579`, `rama/security.py:76-95,189-224,326-388,391-483`, `rama/local_credentials.py:20-99`, `rama/blocker.py:14-33,36-47,60-170`, `rama/downloads.py:72-225`, `rama/profiles.py:530-632` (runtime settings + privacy script), `rama/site_privacy.py:12-35`.
- Data: `rama/stores.py:39-268,276-343,409-479,490-561`, `rama/repository.py:30-134`, `rama/data_lifecycle.py:52-75,180-294`, `rama/note_assets.py`, `rama/recent_tabs.py`, `rama/workspaces.py`.
- Backup/sync: `rama/backup.py:42-76,138-165,338-388,433-442,689-848,948-958,1215-1315`, `rama/syncing.py:26-52,64-106,269-311,342-442,446-531`, `rama/sync_ui.py:97-141,263-329`.
- Productivity: `rama/browser.py:238-311` (47 actions), `rama/command_palette.py` (9 kinds, ranking, modes), `rama/globalsearch.py:19-44`, `rama/notes_panel.py:314-332,549-580,675-705`, `rama/tasks_panel.py:660-717`, `rama/settings_panel.py:133-197,926-936`, `rama/reader.py`, `rama/docviewer.py`, `rama/pip.py`, `rama/mac_gestures.py`.
- Release: `Rama.spec:17,76-81`, `scripts/validate_release.py`, `rama/release_validation.py`, `rama/version.py:3`.
- Discovery of 2026-11-18: `rama/omnibox.py` imports only from `tests/` — no runtime wiring (grep across `rama/*.py` returns zero external references; `AddressDropdown` implements its own bookmark/history matching at `rama/popups.py:183+`).

---

## 11. Competitive parity ledger — where Rama stands, what to adopt, what to reject

Honesty about rivals keeps the plan grounded. Ratings are relative to what a demanding macOS user expects in 2026.

| Pillar | Safari | Chrome | Brave | Arc-style | Rama today | Rama target (post-plan) |
|---|---|---|---|---|---|---|
| Startup speed | excellent | good | good | good | good (886 ms paint) | excellent (TTI budget) |
| Memory discipline | excellent | fair | good | fair | good (lazy tabs + discard) | excellent (budgeted) |
| Content blocking | ITP-ish | extension-dependent | excellent | extension-dependent | weak (75 domains) | strong (Blocker v2) |
| Privacy transparency | fair | weak | good | weak | good (policy docs, logs) | excellent (Your-data page, corpus-tested) |
| Productivity surface | weak | weak | fair | strong | strong (palette, notes, tasks, clips) | strongest (cockpit, §12) |
| Encryption at rest | engine-managed | engine-managed | fair | weak | fair (clipboard only) | strong (M4c) |
| Backup/restore | weak | weak | weak | weak | excellent (rollback, digests) | excellent + scheduled |
| Sync (device-to-device) | own cloud | own cloud | own cloud | own cloud | folder-based E2EE | folder E2EE v2 |
| Extensions | limited | full MV3 | full MV3 | full MV3 | none | honest subset (M6) |
| Updates/distribution | system | system | system | system | **unsigned, none** | signed + Sparkle (M0) |
| Accessibility | excellent | good | fair | fair | weak | strong (M8) |
| i18n | excellent | excellent | good | fair | none | infra + 2 pilots (M8) |

**Adopt:** Brave's *default-on* privacy posture with per-site escape hatches (M4a/b); Arc's command-first interaction model (M5, already half-built); Safari's memory and platform discipline (M3, M8); Chrome's boring reliability culture (M1/M9: CI, budgets, release trains).

**Reject:** account systems, cloud-default sync, sponsored anything, custom chrome wars, MV3 daemon extensions, page-scraping without consent (§8).

---

## 12. Uniqueness strategy — compounding the differentiators ("the cockpit browser")

Rama's differentiation is not one feature; it is a coherent thesis: **the browser is a cockpit for your information work, and everything lives on your disk.** Every milestone must strengthen one of these five compounding identities:

1. **Command-first.** Ctrl+K is the product's spine: tabs, commands, records, navigation, now page-find (`?`), macros, and eventually everything the omnibox does (M5 item 1 unifies the engines). Unique because no mainstream browser fuses tab switching + records search + commands + URL opening in one ranked, keyboard-only surface with learned frequency.
2. **Records-native.** Notes (rich text, tags, backlinks), reminders (recurrence, snooze, kanban), clipboard history (encrypted, pinned, image-aware) are *inside* the browser with searchable, palette-reachable, sync/backup-integrated data. Competitors bolt on web apps; Rama owns the data model (stores.py, repository.py) and that shows in reliability (transactions, rollback — notes_panel.py:314-332).
3. **Local-first trust.** No accounts, folder-based E2EE sync, file-based backup with recovery keys, data-lifecycle transparency as a feature (data_lifecycle.py → "Your data" page, M9). Each encryption milestone (M4c, M7) widens the moat because it is built on the existing fail-closed vault machinery, not a bolt-on.
4. **Quiet performance.** Speed as a felt property: instant loaded-tab switches, materialize-on-demand, memory pressure with a dirty-form guarantee before discard (browser.py:1376-1433) — a courtesy no competitor implements at tab level.
5. **Honest privacy.** A blocker whose policy card states exactly what it does (blocker.py:36-47 discipline scaled up to Blocker v2), per-request evidence (inspectable, URL-free), HTTPS-first with visible upgrade events, fingerprint controls with explicit trade-off copy (profiles.py:582-615).

**Compounding rule:** every new feature must enter through the cockpit (palette-reachable), store its records through the repository layer (sync/backup-visible), and state its privacy posture on the record. Features that cannot meet all three are candidate anti-roadmap.

---

## 13. Per-module disposition map (all 66 modules)

Legend: **keep** = no structural change; **extend** = planned work item; **extract** = donor/split target; **slim** = move code out; **watch** = needs measurement before change.

| Module | LOC | Disposition | Phase / notes |
|---|---|---|---|
| account_panel | 716 | extend | M9: "Your data" integration; M8: a11y + tr() |
| app | 516 | extend | M2 import diet; M3 dialog aggregation; M0 first-run + update hooks |
| appearance | 281 | extend | M8 a11y pass |
| backup | 1315 | extend | M7 scheduled + incremental; M1 crypto tests; keep rollback design as-is |
| benchmarking | 203 | extend | M3 TTI/RSS/tab-switch probes; new baselines fields |
| blocker | 170 | replace-core | M4a: engine swaps the 75-domain list for compiled matcher; API stays |
| browser | 2901 | slim | M2: six extractions → ≤ 1,200 LOC shell; M3 restore ordering; M5 tab trees |
| clipboard_panel | 130 | extend | M8 a11y; M4c inherits encrypted store |
| combo | 330 | keep | exemplar (keyboard/type-ahead/a11y) |
| command_palette | 455 | extend | M5 v2: previews, chaining, `?` mode, learning; extract `fuzzy_score` |
| config | 68 | extend | M6 import paths; M9 diagnostics dir; keep env knobs |
| credential_store | ~40 | keep | benchmark guard stays |
| data_lifecycle | ~300 | extend | M4c encryption labels; M9 data page generator |
| docviewer | 358 | extend | M1 RTF parser tests; M5 downloads integration |
| downloads | ~250 | extend | M4d hardening; M5 pause/resume; M1 path tests |
| fonts | 67 | keep | |
| globalsearch | 110 | extend | M5: merge into palette backend (single engine), keep dialog |
| history_ui | 261 | extend | M1 filter tests; M4e profile filter display |
| local_credentials | ~130 | keep | M4b index move may retire it for some users; keep as documented fallback |
| mac_gestures | 135 | keep | M8 platform spike input |
| memory_policy | ~90 | extend | M3: tuned thresholds + "unload now" action |
| motion | 161 | keep | reduced-motion already correct |
| navigation | 13 | keep | |
| navigation_ui | 189 | extend | M5: suggestion engine host |
| news | 61 | extend | M2: construction off critical path; keep 15-min cadence |
| note_assets | ~230 | keep | M4c v2 encryption target |
| notes_panel | 994 | extend | M5 backlinks/templates/wikilinks; M8 a11y |
| notify | ~40 | extend | M8 platform spike; keep osascript path |
| omnibox | 217 | wire | M5: connect to AddressDropdown (W2); M1 AST fuzz |
| panel_registry | ~25 | extend | lazy imports |
| panels | ~260 | extend | M5 reading list panel |
| passkeys | ~60 | keep | |
| performance | ~130 | keep | |
| performance_dashboard | .py/.qml | extend | M9: TTI/RSS history; fix duplicate card bug |
| pip | 131 | extend | M1 DOM-restore tests |
| popups | 905 | extend | M5: suggestion engine integration; extract dropdowns if > 600 LOC |
| profile_access | ~90 | keep | |
| profile_ui | ~200 | extend | M4e isolation toggle UI |
| profiles | 632 | extend | M1 injection tests; M4a cosmetic script; M4b/c flags; keep per-profile storage model |
| reader | 206 | extend | M1 extraction tests; M5 read-later capture |
| recent_tabs | ~115 | keep | |
| release_validation | ~120 | extend | M0: signing checks added |
| reminders | 67 | extend | M5 generalized recurrence |
| repository | ~150 | fix | M4b: 0600 temp files |
| scrollbar | 562 | watch | measure paint cost before touching |
| security | 531 | extend | M4b: kill `_fallback`, encrypt index |
| services | ~90 | keep | M3 dashboard feed |
| settings_panel | 1088 | extend | M1 test coverage (zero today); M4 toggles; M8 a11y/tr() |
| site_privacy | ~40 | keep | |
| squircle | 120 | keep | |
| startup_trace | ~65 | keep | |
| state | ~30 | refactor | M2: accessor contract + static ownership test |
| stores | 595 | extend | M4c encryption v1 targets; M7 TTL harmony; keep tombstone machinery |
| sync_ui | 926 | extend | M7 conflicts review sheet; passphrase rotation flow |
| syncing | 556 | extend | M7 v2 format; M1 property tests; encrypt state file (M4c v2) |
| system_monitor | 667 | keep | shared sampler stays |
| tab_order | 16 | keep | |
| tab_ui | 326 | extend | M5 tree tabs + per-tab memory rows |
| tasks_panel | 801 | extend | M1 UI tests; M5 recurrence import |
| themes | 558 | extend | M8 dark-mode audit only |
| util | ~200 | keep | |
| vault | 667 | extend | M4c v2 KDF envelope; keep state machine + single-read invariant |
| version | 3 | keep | |
| widgets | 515 | extend | M6 userscript injection host; M4a cosmetic script carrier |
| workspace_ui | 118 | extend | M5 workspace depth |
| workspaces | ~140 | extend | M5 auto-workspaces, site-as-app (M6) |

---

## 14. Design sketches (do not implement without the phase's tests first)

### 14.1 Blocker v2 matcher (M4a)

- **Build time** (offline script, ships in `rama/filters/compiled.bin`): parse ABP-syntax lines → rule objects → two structures: (a) domain-suffix trie for `||host^` rules with modifier keys, (b) Aho-Corasick automaton over literal pattern substrings for URL rules; exceptions compiled into the same structures with priority. Binary format versioned; rejected/unsupported rules counted and surfaced in the policy card ("1,204 of 81,000 rules unsupported — listed").
- **Runtime:** `interceptRequest` (IO thread, no Qt objects — current contract kept, blocker.py:1-4) → lazy-load matcher on first use → query: exception → block → allow; per-request cost target ≤ 0.1 ms p95 measured on a 10k-request replay in CI.
- **Cosmetic layer:** per-page CSS rules selected by domain → injected stylesheet at `DocumentCreation` via the existing idempotent script pipeline; generic rules injected once per profile; specific rules on navigation. Selector sets size-capped (memory guard).
- **Honesty surfaces:** Settings shows rule-source, counts, unsupported-rule share, and a one-click "disable on this site".

### 14.2 Sync doc format v2 (M7)

- `format: 2` adds: `salt` (random 16B per device group, exchanged in device docs with integrity binding to the passphrase-derived key), `cats.<cat>.cursor` (last-applied remote vector), optional `compression: zstd` (dev-dep, fall back zlib), and per-record `p` (payload offset for future incremental payloads). v1 readers ignore unknown fields (current strict validation is relaxed only for the version check).
- Rotation flow: passphrase change with existing encrypted history → guided "start new group" (fresh salt, tombstones carried, one-time merge of v1 group read-only). Failure at any step restores prior state (the pattern from sync_ui.py:115-138).

### 14.3 Encryption envelope v2 (M4c)

- `RAMAENC2:` prefix: `[version][kdf]{argon2id|none}[salt][nonce][ciphertext]` — `none` only for keys sourced from the Keychain (no KDF needed); user-secrets always Argon2id (params from backup.py:138-142). Reader upgrades v1 transparently; writer emits v2 only after the migration drill passes. The vault state machine, single-read invariant, and `.undecryptable` refusal paths are unchanged — v2 changes *envelopes*, never *policies*.

### 14.4 Palette v2 scoring (M5)

- Score = fuzzy (existing model, command_palette.py:61-92) + kind boost + context boost (current window, active workspace, time-of-day pattern) + learned frequency (local decayed counter per `(kind,target)` in QSettings, written debounced ≥ 60 s apart). No network, no model files; the counter is a single JSON of ≤ 2,000 entries with LRU eviction.

---

## 15. Definition of mastery — the checklist that ends this plan

Rama has "mastered all corners" when, and only when:

- [ ] **Signed, notarized, self-updating**; Keychain identity stable across every build (M0).
- [ ] **Every README claim is code-backed and contract-tested** (M1) — including the omnibox truth fixed first.
- [ ] **No module > 1,500 LOC; browser.py ≤ 1,200**; state ownership static-tested (M2).
- [ ] **TTI p50 ≤ 1.2 s, tab switch p95 ≤ 80 ms, RSS @ 50 tabs ≤ 420 MB** — measured, in CI, on min-spec (M3).
- [ ] **Blocker v2 passes the replay corpus ≥ 98%**, HTTPS-first default, no click-through auth fallback, history/session/downloads encrypted by default with opt-out, downloads hardened (M4).
- [ ] **Omnibox and palette share one engine**; tree tabs, backlinks, workspace depth shipped (M5).
- [ ] **20 real userscripts run sandboxed**; import from Chrome/Safari works; site-as-app ships (M6).
- [ ] **Sync v2 with property-proven merges, tombstone harmony, scheduled verified backups** (M7).
- [ ] **VoiceOver-complete core flows; i18n infra live; platform decision written** (M8).
- [ ] **Local diagnostics, in-app performance history, "Your data" page** (M9).
- [ ] **Zero violations of §2 across all of the above** — re-certified at every release train by the invariant test suite.

*End of the Great Extended Master Plan.*
