# TestTube Milestone 0 Charter and Fanfare Traceability Ledger

**Date:** 2027-01-01  
**TestTube branch:** `feat/v0.1-core-verify` (off `main` at `3b71e3d`)  
**TestTube license:** GNU General Public License v3.0 (preserved from `openrig-host/TestTube/LICENSE`)  
**Isolated Fanfare checkout:** `C:\fanfare-testtube` on branch `qa/testtube-integration`  
**Isolated Fanfare build dir:** `C:\fanfare-testtube-build` (out-of-tree so the checkout stays clean)  
**Fanfare trunk baseline SHA:** `f34d6f685b074c7a3cb291836e2930d5fa20e5a0` (includes PR #62 Batch A1a and PR #64 roadmap refresh)

## 1. Non-Interference Boundaries

- Do not touch `Y:\Antigravity\fanfare` (active `feat/pkcubed-pianos` branch with uncommitted work).
- Do not touch `C:\Users\dwaug\.gemini\antigravity\worktrees\fanfare\roving_star_roams_08h02` (active PR #63 remediation worktree `fix/v211-grand73-persistence-and-cc-race`).
- Never terminate any running `Fanfare.exe` instance.
- Do not modify Fanfare production C++ files from TestTube integration work.
- Do not push to `openrig-host/TestTube` or `openrig-host/fanfare` or publish release tags without maintainer sign-off.

## 2. Architecture Decisions (v0.1)

1. **Language & runtime:** Python 3.10+ standard library only (verified locally on Python 3.14.3). Zero mandatory third-party runtime dependencies, zero cloud or AI credentials required.
2. **Three-component separation:**
   - `testtube.core`: discovery, environment capture, command and CTest adapters, bounded isolated execution, log capping, credential redaction, and artifact persistence.
   - `testtube.adapt`: deterministic ordered planning (`pr`, `nightly`, `release`, `all`) and `explain` output. Full git-diff impact analysis is deferred to Milestone 2 (v0.2).
   - `testtube.verify`: fail-closed policy evaluation (`FAIL > INCONCLUSIVE > DEV_EXCEPTION > PASS`), integrity hash verification, JSON/JUnit/Markdown reporting.
3. **Generic core boundary:** Generic modules never import JUCE, never know Fanfare source paths, and carry no Fanfare-specific pass criteria. Project specifics live in `qa/testtube/manifest.json` and `qa/testtube/policy.json`.
4. **Security & fail-closed defaults:**
   - Manifest `command` tests require explicit argv arrays (no shell strings, no shell wrapper executables).
   - Manifest-relative paths reject absolute paths and `..` traversal escaping project root.
   - Out-of-tree CMake build directories are passed explicitly via `--build-dir` by the operator.
   - Zero matched discovery targets, zero executed CTest cases, missing required capabilities, tampered hashes, duplicate IDs, or missing required results never report `PASS`.
   - `KNOWN_FAIL` preserves `raw_status: "FAIL"` and never becomes a clean `PASS` or `release_eligible: true`.

## 3. Verified Local Toolchain

- OS: Windows
- Python: `3.14.3`
- Git: `2.53.0`
- Compiler / Generator: Visual Studio 18 2026 Community (`MSVC 14.51.36231`, `Visual Studio 18 2026`)
- CMake / CTest: VS 2026 bundled CMake 4.3 (`C:\Program Files\Microsoft Visual Studio\18\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\`)
- JUCE: `C:\JUCE` (JUCE 8 with bundled ASIO headers at `modules/juce_audio_devices/native/asio/asio.h`)
- Existing Fanfare CTest targets on `trunk`: `selftest_unit`, `selftest_offline_render`, `audio_path_scan`

## 4. Fanfare Active Branch & PR Context (2027-01-01)

| PR | Branch | State | Scope |
|---|---|---|---|
| #59 | `codex/stage-setup-midi` | MERGED (`f5f688d`) | Shared Stage Setup MIDI controls |
| #62 | `fix/a1a-song-recall-outcome` | MERGED (`732524c`) | Batch A1a: typed/bool song recall outcome and desktop publication guards |
| #63 | `fix/v211-grand73-persistence-and-cc-race` | OPEN | Grand73 persistence across codecs and lock-free CC passthrough |
| #64 | `docs/roadmap-v2.1.x` | MERGED (`f34d6f6`) | Refreshed `ROADMAP.md` for v2.1.0 baseline and Qwen 4th-reviewer findings |

## 5. Issue-to-Test Traceability Ledger (Initial Snapshot at `f34d6f6`)

Status reflects verified repository state at `f34d6f6` compared against `Fanfare-2.1.0-Antigravity-Engineering-Handoff.md` and `TestTube-Antigravity-Build-Specification.md`. Native baseline results will be recorded here once Step 7 completes.

| Test ID | Priority | Audit Ref | Owning Contract (`Source/docs/specs/current/`) | Status at `f34d6f6` | Notes |
|---|---|---|---|---|---|
| FF-T-SONG-001 | P0 | Audit #1 | `song/transition.md` | Partial (PR #62 merged) | `applyRig` now returns `bool`; `runSongRecallOutcomeTests` present in `tools/selftest.cpp` (`selftest_unit`) |
| FF-T-SONG-002 | P0 | Audit #1 | `song/transition.md`, `song/new-song.md` | Open / follow-up | Cancel before/during apply and Clean Slate destructive failure handling |
| FF-T-PRELOAD-001 | P0 | Audit #2 | `song/setlist-and-preload.md` | Open | Generation-scoped preload publication and stale build rejection |
| FF-T-PRELOAD-002 | P0 | Audit #2 | `song/setlist-and-preload.md` | Open | Same-filename edit content revision validation |
| FF-T-PRESET-001 | P1 | Audit #3 | `host/plugin-instances.md` | Open | Blocking/failed `setStateInformation` isolation and retry |
| FF-T-LIFE-001 | P0 | Mistral #1, Audit Part II | `host/plugin-discovery.md`, `host/application-lifecycle.md` | Open | Owned scanner/preloader/build job lifetime at teardown barriers |
| FF-T-LIFE-002 | P0 | Audit Part II | `host/plugin-instances.md` | Open | Uninterruptible vendor call timeout containment in isolated process |
| FF-T-BUF-001 | P0 | Audit #10 | `audio/render-loop.md` | Open | Block/channel capacity check before bus clear or MIDI consumption |
| FF-T-BUF-002 | P0 | Gemini HALion, Audit #10 | `audio/render-loop.md`, `audio/strip-processing.md` | Open | Negotiated 66-ch instrument / wide master FX scratch preparation |
| FF-T-BUF-003 | P0 | Audit #4 | `audio/render-loop.md` | Open | Seed hardware inputs into engine-owned scratch before helper dispatch |
| FF-T-CC-001 | P0 | Gemini CC race | `control/strip-midi-assignments.md` | Remediation in open PR #63 | `ccPassthroughLock` vs `ccMappingLock` cross-lock mutation |
| FF-T-MIDI-001 | P0 | Audit #5 | `audio/notes-and-sustain.md` | Open | Wrong-channel release must not consume held note |
| FF-T-MIDI-002 | P0 | Audit #5-#7 | `audio/notes-and-sustain.md` | Open | Multi-device same-pitch bounded release ledger |
| FF-T-MIDI-003 | P0 | Audit #6 | `audio/notes-and-sustain.md` | Open | Rerouted CC64 sustain release clears original device bit |
| FF-T-MIDI-004 | P0 | Audit #7 | `audio/notes-and-sustain.md` | Open | Stall recovery uses same emitted-pitch ledger as normal router |
| FF-T-MIDI-005 | P0 | Audit #8 | `audio/notes-and-sustain.md` | Open | Quiet-window incoming note-off/pedal-up preservation |
| FF-T-MIDI-006 | P1 | Qwen | `control/midi-ingress.md` | Open | Outbound MIDI clock/note-off contention |
| FF-T-MIDI-007 | P1 | Gemini feedback | `control/controller-layouts.md` | Open | Feedback selector identifier vs display name, swap LED, dedup |
| FF-T-MIDI-008 | P1 | Qwen | `audio/strip-processing.md` | Open | Indirect real-time callbacks (harmony routing) |
| FF-T-CHAIN-001 | P0 | Gemini Grand73 | `song/documents.md`, `audio/strip-processing.md` | Remediation in open PR #63 | `Source/RigSerializer.cpp` has 0 Grand73 refs at `f34d6f6` |
| FF-T-CHAIN-002 | P0 | Gemini zombies | `audio/strip-processing.md` | Open | Single-owner replacement matrix across all built-in/VST kinds |
| FF-T-CHAIN-003 | P0 | Gemini 3-to-4 | `audio/strip-processing.md`, `song/setlist-and-preload.md` | Open | Fourth-position staging, aux restore, panic, swap, editors |
| FF-T-CHAIN-004 | P1 | Gemini pedalboard | `control/strip-midi-assignments.md` | Open | Pedalboard generic parameter list truthfulness |
| FF-T-SAVE-001 | P0 | Audit Part II | `song/documents.md` | Covered partially by `selftest_unit` | Expand matrix for full round-trip + rollback fixtures |
| FF-T-SAVE-002 | P1 | Mistral #11 | `host/plugin-discovery.md` | Open | Serialized plugin-list save and checked atomic replace |
| FF-T-CATALOG-001 | P1 | Gemini catalog, Mistral #14 | `host/plugin-discovery.md` | Open | Locked catalog snapshot getters and metadata outside `pluginLock` |
| FF-T-DSP-001 | P1 | Audit #9 | `audio/mix-and-outputs.md` | Open | Nested subgroup serial/parallel parity |
| FF-T-DSP-002 | P1 | Audit #11 | `audio/mix-and-outputs.md`, `media/click-and-clock.md` | Open | FOH/IEM offset overlap, tap points, 4096-frame click |
| FF-T-DSP-003 | P1 | Audit Part II | `audio/notes-and-sustain.md`, `audio/strip-processing.md` | Covered partially by `selftest_offline_render` | Expand panic/all-notes-off across all 4 slots |
| FF-T-DSP-004 | P1 | Audit Part II | `audio/mix-and-outputs.md` | Open | NaN/Inf/denormal sanitization and limiter bounds |
| FF-T-MEDIA-001 | P0 | Audit Part II | `media/backing-playback.md`, `control/tablet-hud.md` | Open | Remote gain/Auto-DJ vs bank folder replacement race |
| FF-T-MEDIA-002 | P1 | Gemini/Mistral #6 | `media/backing-playback.md` | Open | Audio-owned playback timeline, marker/loop accuracy |
| FF-T-MEDIA-003 | P2 | Gemini threads | `media/backing-playback.md` | Open | Lazy deck initialization and shared catalog owner |
| FF-T-UI-001 | P1 | Mistral #15 | `control/midi-ingress.md` | Open | Modal/text focus shortcut suppression (Space keeps panic) |
| FF-T-POWER-001 | P1 | Mistral #3 | `host/application-lifecycle.md` | Open | Optional Windows power scheme restore before teardown |
| FF-T-WEB-001 | P1 | Security | `control/tablet-hud.md` | Open | Web auth, token/host/origin boundaries, bounded inputs |
| FF-T-WEB-002 | P2 | Gemini mixer | `control/tablet-hud.md` | Open | Subscription-aware mixer update throttling |
| FF-T-RES-001 | P2 | Gemini embedded | `audio/strip-processing.md` | Open | Startup/idle memory & thread baseline before lazy allocation |
| FF-T-DEVICE-001 | P1 | Device lifecycle | `host/device-session.md` | Open | Reprepare, rate/block change, hotplug recovery |
| FF-T-RELEASE-001 | P0 | Release policy | `platform/build-test-release.md`, `platform/release-policy.md` | Open | Packaged artifact QA runner + physical rig checklist |

### Qualified / Rejected Historical Claims (Do Not Open False-Positive Bugs)

- **Mistral #2 (mono internal FOH/IEM OOB):** Unreachable under current prepared invariant (internal FOH/IEM buses are always stereo); the real bug is early access before buffer validation (`FF-T-BUF-001`).
- **Mistral #5 (double `setSize` heap reallocation):** `avoidReallocating=true` retains storage when shrinking logically; tracked as oversized reservation under `FF-T-RES-001`.
- **Gemini Grand73/SoundFont range:** Both set `chainIsInstrument = true`; normal range check passed.
- **Power scheme active leak by default:** `FANFARE_POWER_SCHEME_MGMT` defaults to `0` (`FF-T-POWER-001`).

## 6. Baseline Execution Results

Executed live via TestTube v0.1.0 against `C:\fanfare-testtube` (`qa/testtube-integration` @ `68cbf725550a6663fa3bc7925deb52193be5f6c6`, branched directly off `trunk` `f34d6f685b074c7a3cb291836e2930d5fa20e5a0`), built out-of-tree at `C:\fanfare-testtube-build` (`Release`, MSVC 19.51, CMake/CTest 4.3.1, JUCE 8 at `C:\JUCE` with ASIO).

- **Run ID:** `852eefca336e` (`2027-01-01T15:12:16Z` to `2027-01-01T15:13:49Z`)
- **Gate:** `PASS` (`release_eligible: true`, `tree_dirty: false`, `snapshot_changed: false`, exit `0`)
- **Hashes:** manifest `3cf1c14d9371f1d9`, policy `beae29384c706d3a`, plan `6fe73479bf7fe723`, artifact `8293b21346beea05`
- **Artifacts:** `.testtube-runs/fanfare-baseline/{receipt.json,junit.xml,report.md,logs/,native/}` (ignored by Git)

| Test ID | Native Target | Status | Cases (P/F/S) | Duration (s) |
| --- | --- | --- | --- | --- |
| `FF-CTEST-AUDIO-SCAN` | `audio_path_scan` | `PASS` | `1/0/0` | `12.563` |
| `FF-CTEST-OFFLINE-RENDER` | `selftest_offline_render` | `PASS` | `1/0/0` | `11.648` |
| `FF-CTEST-UNIT` | `selftest_unit` | `PASS` | `1/0/0` | `67.767` |

**Scope note:** Passing these three existing CTest targets establishes a green baseline for Fanfare's current headless test surface; it does not cover the open P0/P1 audit items in Section 5 above, GUI/web sweeps (`tools/run_release_qa.py`), macOS/CoreAudio, or real-rig stage checks.
