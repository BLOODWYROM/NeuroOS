# Validation and benchmark

The v1 runtime has a deterministic headless test suite, separate from the repository's earlier interactive examples.

## Validated in the development workspace

- End-to-end virtual tasks: note editing and saving, calculator results, focus mode changes.
- Runtime: step/recovery budgets, stopping, replanning, already-active session guard.
- Policy: malformed action fields, unknown targets, disallowed keyboard keys, non-finite waits, input limits, no live input before per-action approval.
- Recovery: re-approval after stale-screen refusal; no retry of potentially dispatched input.
- Perception adapter: Retina mapping, screenshot difference and ambiguous target rejection.
- SQLite: no persistent user goal or typed content.
- Model adapter: JSON schema and optional image payload with a mocked local model.
- HTTP integration: simulator workflow, PNG output, host/origin/token validation, malformed requests.

Run `python -m unittest discover -s neuroos_tests -v`.

## v1.1 supervised desktop controller checks

The desktop dashboard is tested with a simulated physical-input adapter. Checks cover no capture on initial load/poll, distinct approvals for multiple model actions, rejecting expired approvals, cancellation during capture/dispatch countdowns, reset, rejection of unapproved Step requests, foreground-app mismatch, changed-target rejection, cloud-tagged model rejection, and an end-to-end HTTP approval flow (including CSRF rejection). These are not physical Mac tests.

## v1.2 single-authorization automatic workflows

56 headless tests pass, including 18 additional tests for exact-text routing, safe app launch, bounded arithmetic keyboard input, foreground mismatch, new draft creation without editing previous files, private file permissions, partial draft recovery, structured local-model draft validation, cancellation, and automatic HTTP start/finish without per-action approvals. OS launches, real Calculator input, and local model inference require local testing on the target Mac. In the tests, native app launch and physical input are mocked.

## Simulator benchmark

Run `python -m neuroos.benchmark --repetitions 10`.

One development-workspace run, Python 3.12, no native desktop input or model inference:

| Goal | Verified trials | Median total runtime | P95 total runtime | Mean steps |
|---|---:|---:|---:|---:|
| Create a note | 10/10 | 133.09 ms | 139.41 ms | 5 |
| Calculate | 10/10 | 143.56 ms | 155.03 ms | 5 |
| Enable focus mode | 10/10 | 83.74 ms | 90.62 ms | 3 |

Total: 30/30 verified simulated missions. This is a synthetic workload with a rule-based planner, not a general AI success rate or a measurement of real-world performance. Results vary by machine; rerun locally to report your own results.

## Unverified

Real Mac desktop permissions, native screenshot and click behavior, live Ollama model quality, latency and memory use require validation on target hardware. The HTTP API is tested end-to-end and frontend JavaScript syntax is checked. A browser-rendering smoke test could not run in the development environment because its Chromium binary was unavailable.

## v1.3 voice and navigation

Headless tests exercise final-only push-to-talk dispatch, cancellation, timeout, microphone denial, network failure, duplicate events, and dictation mode, plus native app and URL routing without shell arguments. Browser speech recognition, microphone prompts and physical Mac launches need target-machine validation. Website dispatch does not prove the page loaded.

## v1.4 conversation and launch batches

Headless tests cover question/command routing, genuine reply generation with mocked Ollama responses, echo/paraphrase recovery, bounded conversation context, model errors and cancellation, no dispatch from model-generated text, validation of the full launch batch, multiple browser URLs in one native call, partial outcomes, and voice-response rendering/deduplication with a mocked browser. Model answer quality, real Chrome tab behavior, and voice synthesis on the target Mac still need local validation.

## v1.4.1 permission-aware startup

Mocked macOS tests verify automatic startup with denied or unknown permissions, question and website dispatch without screen capture, arithmetic without synthetic input, and unchanged supervised permission checks. The real macOS permission state must still be tested locally.

## v1.5 website discovery

Tests cover exact directory label and official-site extraction, rank selection, unsafe/malformed/ambiguous URLs, timeouts, cancellation, fixed HTTPS endpoint, search fallback, native installed-app priority, explicit browser selection, and grouping dynamically resolved sites. Directory responses and native launches are mocked; live lookups and browser behavior require Mac validation.

## v2.0 local companion and multi-tool planning

106 Python tests and 10 JavaScript tests pass in the development workspace.
New coverage includes structured tool validation, invented URL rejection,
intent selection, escaped and verified generated files, multi-step execution,
one-time plan authorization, artifact retrieval, failure stopping, mocked
Windows installed-app enumeration/dispatch, Linux desktop-entry parsing and
dispatch, and the absence of synthetic input on portable platforms.
Actual launches and live local model planning still need physical-device
validation. The test count is not a general task success rate.

## v2.1 WhatsApp and opt-in automatic plans

11 new headless tests cover explicit message-command parsing, persistent local
contact aliases, exact recipient matching, encoded draft links, prevention of
model-generated Business sends, allowlist/config checks, mocked API dispatch,
unknown send outcomes and cancellation, one-review Business sending,
declining generated messages, opt-in exact-command sending and automatic
routine plans. Total: 117 Python tests plus 10 JavaScript tests. No real account
or recipient was contacted in testing; device/browser UX and live Business
credentials still require local validation.


## v2.2 Native Accessibility and personal WhatsApp

17 additional mocked unit/integration tests exercise scoped AX snapshots,
credential-field exclusion, native presses and text entry, modal detection,
window/process/permission changes, stale controls, no overwrites, model action
validation, multi-step operation, cancellation, exact personal-send intent,
phone matching, outgoing evidence, no retry on uncertainty, and dashboard
routing with one authorization. The optional Chromium fixture tests exercise
DOM contact-info/composer/Send controls with intercepted offline pages. The
local Chromium wrapper was present but its browser executable was missing,
so these two fixture tests were skipped locally; the CI browser-fixture job
installs a real Chromium binary and requires the fixture tests to run.
Physical Mac accessibility, real account login, real WhatsApp UI, and live
delivery have not been tested. Test counts are not a general task success rate.


## v2.3 Multi-task coordinator

Headless regressions cover website shopping URLs and encoded terms, browser
selection, one launch request per destination, partial launch failure, stopping
a queue, domain-scoped search, named-app routing, combined local-AI/native
missions, literal-message boundaries, and the validated planner search tool.
These mock desktop adapters: live tab creation, site layouts, and local-model
Accessibility success still need validation on a Mac.


## v2.4 In-app workflows and app switching

Regressions exercise the actual controller -> scoped native executor -> mocked
Accessibility API path for Notes -> Calendar -> Notes; explicit app validation
in model-generated plans; post-action same-process window transitions; rejecting
unexpected app changes and modal windows; menu policy; selection and navigation
capability checks; verified text with mission-owned appends; and failed readback
without duplicate writes. Live app layouts, focus behavior and on-device model
quality still require macOS testing.


## v2.5 Personal messaging intent routing

Regressions cover natural spoken send formats, local alias vs exact name
lookup intent, explicit phone formatting, incomplete or disabled sending
guidance, generated-content review/decline and exact-message dispatch.
Browser fixtures additionally cover visible name search, duplicate matches,
one-to-one Contact info and single-send verification. Real account access and
the current WhatsApp interface require local validation; no messages were
sent to real people during development.
