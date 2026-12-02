# Validation record

## Correct state routes and Windows clock-service observation

**223 tests passed** on Python 3.12/Linux. The second user-local capture shows
market/client/info HTTP 200, about 78 seconds of HTTP-Date/local-clock difference,
and HTTP 404 with an empty body for the former, incorrect
`Instrument/GetInstrumentState/{code}` route. The user confirmed Windows
Sync now had not been performed before this capture.

Public client wheel sources were downloaded for inspection only, not installed
or executed. `tsetmc` 0.70.2, `tsetmc/instruments.py` defines
`Instrument.closing_price_info` using `ClosingPrice/GetClosingPriceInfo/{code}`
and `InstrumentOnDate.states` using
`MarketData/GetInstrumentState/{code}/{YYYYMMDD}`. These route signatures and
the typed closingPriceInfo.instrumentState object are now used. Metadata
classification is retained if state validation fails. The dated fallback is
only used for HTTP 404; a malformed/current halted state never falls back to
older active history. Tests assert exact namespaces/date arguments and identity.

The diagnostic now optionally reads the Windows time service using
`w32tm /query /status /verbose`, with a five-second timeout and no resync/time
mutation. Only selected numeric observations and a source category are exported;
raw service output, private controller names and process environment are not.
This is not an independent NTP measurement. The live TSETMC routes have not
been queried from the cloud. Their actual responses and post-sync clock
comparison still require a fresh local capture. Source reference:
https://github.com/5j9/tsetmc (public client version 0.70.2).

## Captured live info/state separation and share classification

**217 tests passed** on Python 3.12/Linux. The user's local capture returned
HTTP 200 for market, clients and Folad instrument info. Local and Tehran offsets
were both +03:30; HTTP Date headers were approximately 78 seconds ahead of the
recorded local UTC receipt. These headers are a comparison, not trusted NTP
evidence or permission to shift timestamps automatically.

The actual info response has verified identity/YVal/sector data but no embedded
instrumentState. Classification now survives a missing/failed separate state
request; tradability stays unknown until validated. The separate state adapter
supports a single event or list, latest-event selection, identity/date/cache
checks, conflict/future rejection, and never falls back to an older active event.
Its actual remote response remains pending a new user-local capture; tests use
synthetic contracts, and no cloud TSETMC requests were made.

The observed 26-column MarketWatch contract provides YVal and matching common
share ID families (300/IRO1, 303/IRO3, 309/IRO7). Unsupported instruments remain
outside the default common-share scope. Parsing the supplied capture at its
original recorded local time yielded 301 fresh joined instruments, 188 classified
common shares and 39 observed sectors, with no eligible signals on a single
unwarmed snapshot and without asserting any active state. The supplied Folad
book has a ceiling bid and an ask above the current ceiling; the corrected queue
check marks it locked rather than treating that ask as executable. No claim is
made about the current order book after the capture time.

Regression tests cover classification/state separation, separate-state failures,
sector-name propagation with identity checks, latest-state ordering, unknown/
conflicting/future states, common-share ID agreement, diagnostic capture of the
separate response and HTTP clock deltas, and invalid/non-executable quotes.
Uploaded live data is not published in this repository.

## Live clock filtering and local diagnostics

**201 tests passed** on Python 3.12/Linux. Clock selection now excludes stale or
future source rows before choosing the newest matched timestamp. Synthetic
tests show a future-clock instrument cannot reject a fresh matched instrument,
while all-future/all-stale matched inputs still fail and unmatched fresh rows
cannot mask stale matches. Freshness tolerances were not widened.

One-shot diagnostic tests exercise public response capture, HTTP cache headers,
UTC/Tehran clocks, safe schema failures, stopping after rate limits, metadata
Age limits, and exclusion of Telegram secrets and cookie headers. Diagnostic
headers mirror the normal transports. Enrichment warnings now disclose safe
instrument-specific HTTP/schema reasons without request URLs.

No live TSETMC call was made from the cloud. The user's screenshot establishes
intermittent acquisition and metadata failures, but does not establish whether
the observed source-time failure is entirely explained by the fixed global
maximum-clock bug. Actual clock distribution and metadata response compatibility
remain pending the user's local `live_diagnostic.json` capture. No claim of live
signal readiness is made by this update.

## Frozen multi-symbol comparison update

**191 tests passed** on Python 3.12/Linux; `pip check` found no broken
requirements. A complete eight-symbol synthetic HTTP integration exercised
seven exact instrument searches, sixteen history requests, validated local
SQLite ingestion, two bounded retrospective comparisons, and an identical
offline cache repeat. This used MockTransport, not live market requests.

Tests verify disjoint signal windows, earlier-data warmup, censoring holding
periods at the split, no effect from later prices on earlier-window results,
per-threshold diagnostics, protocol/cost/code fingerprint checks, exact-match
resolution, explicit partial failures, host-wide cooldown propagation, and
correct event-weighted versus equal-symbol descriptive averages. The demo
evaluated 24 synthetic events in each historical window; the planned future
period remained `not_started` with no return estimate.

A separate offline check used only the user's existing Folad response files:
the result was correctly `partial` with seven unavailable symbols. No data for
the other seven symbols was acquired or invented in the cloud. Historical
windows are retrospective and partly previously inspected; this update does
not claim a genuine unseen OOS result, prospective performance, or strategy
profitability. All live acquisition and final Windows validation remain on the
user's local machine. User response files/databases/reports are not published.

## Actual daily client-type response compatibility

**176 tests passed** on Python 3.12/Linux. Both uploaded client captures contain
3,874 rows and use `buy_I_Count`, `sell_I_Count`, `buy_N_Count`, `sell_N_Count`
and numeric `recDate`. These fields now parse explicitly; the former count
aliases remain supported only when non-conflicting. Dates/counts are validated,
and client row errors carry the instrument and date.

An offline end-to-end CLI run using the uploaded price/client response pairs
completed twice: 437 price rows, 316 client rows, 315 traded price sessions,
122 non-trading price rows, and all 315 traded sessions matched to client data.
The daily v2 study completed with **zero signals** under unchanged defaults:
30 prior-window warmup sessions, 90 reference-break lookback exclusions, and
195 sessions failing the daily thresholds. Return/win-rate are null, not zero
profits. This is not evidence of strategy profitability. Response files and
generated real-data databases/reports are not published in the repository.
No TSETMC requests were made from the cloud; Windows execution remains a
user-local check.

## Reference-close and cached-import correction

**160 tests passed** on Python 3.12/Linux. Both user-supplied local API price
captures were parsed without network requests: each contained 4,672 rows,
including 437 price rows from 2025-01-01 through 2026-11-01. All 285 apparent
price-range conflicts were `pClosing` reference closes outside the actual traded
range, inside the previous-reference/traded-price envelope. No conflicting
rows fell in the requested window. Full parsing and pre-validation date
filtering now pass on both captures; their saved payload checksums also match.
The private uploaded capture files are not included in this repository.

Regression tests cover valid reference closes above/below today's traded range,
impossible prices still rejected with instrument/date context, date filtering,
offline cached-response import without constructing an HTTP client, checksum
and response-pair checks, and daily study v2 exits using last trades rather than
the non-executable reference close. The daily synthetic CLI also completed.
Actual client-type history has not yet been supplied/validated for this symbol;
matching both feeds and the real daily study remain local-machine checks.

## History and replay update

Validated on Python 3.12/Linux: **148 tests passed**, and `pip check` reported
no broken requirements. New coverage includes synthetic official daily-price,
client-type and instrument-search response contracts; retry/cooldown and proxy
isolation; daily cache upserts and provenance; completed-day filtering; daily
next-session entries, prior-only volume windows, reference-price breaks and
costs; lossless recording, replay equivalence, mixed/truncated archives and
incomplete-replay rejection. No live TSETMC requests were made.

The daily CLI demo evaluated three synthetic signals across 120 synthetic
sessions. It verifies code execution, not market performance. The intraday
record/replay test reconstructed the original generated signals and evaluated
their subsequent observations. The Streamlit demo functional test also passed.
History/search API availability and actual field compatibility still require
local-machine validation. Windows/macOS were not directly executed here.

## Initial version

Validated in the development workspace with Python 3.12 on Linux:

- `python -m pytest -q`: **106 passed**, no skipped tests.
- `python -m pip check`: no broken requirements.
- Offline CLI demo: 3 cycles, 4 stocks and 4 sectors per cycle, 3 initial
  candidates, no duplicate candidates on subsequent cycles.
- Functional Streamlit AppTest: actual demo engine → SQLite → three rendered
  dashboard tables, including signal history.
- Loopback-only Streamlit startup: `/` and `/_stcore/health` returned HTTP 200.
  The validation server was then stopped.
- Mocked direct-source integration: legacy market/client payloads → official
  instrument-info JSON → rolling analytics → persistent signal and deduplication.
- Telegram transport, throttling, retries, proxy isolation and token redaction
  were tested with HTTP mocks. No real messages were sent.

No live TSETMC request was made in the cloud development environment. Endpoint
availability, current payload schemas, source freshness and real Telegram
delivery must be checked on the user's local machine. Synthetic responses are
explicit test contracts, not evidence that today's remote endpoints match them.
Windows, macOS and Python 3.11 execution were not directly tested here.

This record verifies software behavior, not strategy profitability. There is no
backtest or execution brokerage integration.

## Optional provider clock and observed placeholder current state

241 tests passed after environment recovery. Explicit provider mode aligns source
ages using HTTP Date plus cache Age and bounded transit uncertainty; default
local mode is unchanged. Offset/response-time bounds, inconsistent feed clocks,
stale cache retention, request-bound placeholder identity, prior-price anchors,
stale/future frames and source-session closing guards are tested. Snapshot clock
descriptors persist for replay. No OS clock changes are performed.

Offline replay of the latest uploaded public responses through MockTransport
accepted the current Folad status as active without inventing a state-change
date and yielded 627 fresh joined rows in provider mode. This is validation of
captured responses, not a new live request or proof of trading profitability.
No live TSETMC requests were made in the cloud. User-local runtime confirmation
of the new optional mode remains outstanding. Uploaded captures are not published.

## Windows desktop launcher

- `START_WINDOWS.cmd` prepares the local virtual environment and opens the Tk launcher without PowerShell commands or execution-policy changes.
- Automated coverage: owned-process lifecycle, busy port/database refusal, partial startup cleanup, readiness timeout, and launcher locking.
- Full suite: 247 tests passed; pip check passed.
- Linux integration: two synthetic demo start/stop cycles with a loopback-only dashboard; stock rows increased from 4 to 8 while signals remained 3; both owned services stopped each time.
- Native Windows CMD, Tk rendering and CTRL_BREAK handling require local Windows verification; no real TSETMC calls were made during these checks.

## Supplementary volume history and transfer-pattern warning (draft)

- 261 tests passed; pip check and whitespace checks passed.
- Nine new tests cover exclusion of current/future sessions, 30-session coverage, stale history, explicit unknown results, heuristic warnings, background fetch/cache, failure cooldown, additive schema migration, signal persistence with unchanged original conditions, and per-day cache separation.
- Historical requests in tests use an injected synthetic client; demo remains network-free. No live TSETMC or Telegram request was made for this change.
- Existing SQLite rows are retained; newly added nullable columns remain NULL for historical rows. A schema file lock coordinates dashboard/engine upgrades.
- Extra history runs in a single cancellable local background task with bounded scheduling, pooled direct HTTP, retries/cooldown and daily disk cache. Native Windows execution and current API availability remain to be checked on the user's machine.
- Transfer warnings are aggregate-data heuristics, not counterparty matching, probabilities, or evidence of manipulation. Additional checks annotate candidates without changing original score/eligibility rules. No claim of improved realized returns is made.

## Essential level-one, completed-session persistence and same-clock volume (draft)

- Full suite: 314 tests passed; pip check and whitespace checks passed.
- Synthetic integration seeded five prior local same-clock sessions plus daily price/client history, then ran live-shaped snapshots through the sidecar, analyzer, SQLite and display expansion. It produced an eligible candidate with frozen confirmed level-one evidence.
- New coverage includes raw institutional field retention, exact symbol clocks, consecutive positive-volume intervals and interruption/reset handling, 3/5/10/20-session windows without silent missing-day replacement, numeric overflow safety, source/time/capital-change isolation, sidecar restart, preserved old signal rows and six-tab dashboard rendering.
- Original score and initial eligibility gates are retained. The additional level-one label requires valid institutional data, positive real net buying, configured buyer power, sustained intervals, nonnegative five-minute price return, supported multiday and exact-clock volume evidence, and no transfer-pattern warning. Missing inputs remain insufficient, not negative or confirmed.
- Historical inputs are unadjusted; reference breaks and known share-count changes are excluded rather than fabricated. Free float remains unknown without a valid source. Same-clock baselines require at least five previously recorded usable sessions by default; daily OHLC cannot reconstruct them.
- No live TSETMC/Telegram requests, GitHub push, environment publication or Windows-native GUI validation was performed for this draft. Software checks do not establish profitability or real-market data availability.

## Signal lifecycle and comparative evaluation (draft)

- Full suite: 363 tests passed. Pip dependency validation and whitespace checks passed.
- Original BuySignal evidence, eligibility gates and wave deduplication are preserved; additive state/event tables track initial, confirmed, weakened, invalidated and expired assessments with actual decision and last-observed timestamps.
- End-to-end synthetic engine coverage confirms frozen initial evidence, later confirmation events, disabled demo outboxes and local completed-session history export without network calls.
- Telegram freshness checks run immediately before delivery and each retry. Expired, invalidated, weakened, stale or superseded queued alerts are disabled; tests include state change during429 retry.
- Comparative reports use creation/upgrade decision timestamps, not earlier source timestamps. Legacy timing uncertainty is excluded; upgrades never backdate entries. Tests cover future/as-of provenance, mixed policies, daily reference breaks, queue/quality gaps, retained invalid session order, costs and incomplete excursions.
- Eight dashboard tabs render; reports are explicitly requested, bound to their source and assumptions, and downloadable asJSON. Empty/pending/skipped outcomes are not zero returns.
- Outcome history is reused from existing locally fetched completed-day responses. Evaluation opens databases read-only and has no network acquisition.
- No GitHub push/environment publication, live TSETMC/Telegram call or native Windows execution was performed in this step. These checks do not demonstrate profit, fillability, statistical confidence, genuine unseenOOS or a calibrated false-signal rate.


## VWAP, spread and independent entry quality (draft)

- Full suite: 419 tests passed; pip check and whitespace checks passed.
- Tests cover actualsessionturnover/volume VWAP, rial/toman/basis-point units, bestquote invalid/crossed/empty handling, explicitorderbudget capacities, full vs partial coverage, high numeric scores with uncompensated capacity warnings, extreme values and valid parameter bounds.
- Integration confirms unchanged original smart score/eligibility, frozen entry context in initial signals and lifecycle events, nullable legacy migration, alert formatting, nine dashboard tabs, and launcher budget propagation toownedchildren withoutmutatingtheparentenvironment.
- Individual source freshness is checked directly against analysis time; batch/source age allowances cannot accumulate intoa complete entry score. Legacy snapshots missing individual clocks remain unavailable.
- The budget is an editable nominal assumption beforefees. Best-level depth is a snapshot, not guaranteed full-book fillability. No calibrated return probability, support/resistance structure, stoploss or automaticorder was added.
- No real TSETMC/Telegram request or GitHub/environment publication occurred. Native Windows Tk rendering remains untested in this Linux environment; process/budget and offline engine/dashboard paths were tested.

## Accumulation ranges and fixed-anchor breakout engine (draft)

- Full suite: 443 tests passed; dependency and whitespace checks passed.
- Past-only 20/40 observed-session profiles use validated matched daily client/price rows. Missing coverage remains unknown, not negative/zero; current/future rows, reference breaks, stale data and incompatible policies cannot establish a valid range.
- Breakout episodes use ranges ending before the breakout session. Completed last/reference-close, prior30volume and real-demand confirmation are distinct from provisional live crosses. Frozen anchors survive later rolling-range changes; failure, retest, pressure and tracking expiry remain explicit.
- Integration reuses existing local daily-history responses with no extra acquisition. Tests cover cached context, unchanged old smart score/eligibility, immutable initial/event evidence, nullable legacy migration, lossless snapshot replay and ten dashboard tabs.
- Tests include no-lookahead, missing middle clients, limited40session coverage, false isolated inflow, wide ranges, failed attempts, price-reference changes, numeric overflow and fixed-anchor reconstruction after restart.
- Heuristic accumulation is not owner identification or proof buying finished. Live attempts are provisional; no new autonomous buy/order, calibrated probability, profit claim or independent accumulation alert stream was added.
- No live TSETMC/Telegram calls, native Windows validation, GitHub push or environment publication occurred in this step.

## On-demand historical accumulation and optional local history requests (draft)

- Full suite:453 tests passed; dependency and whitespace checks passed.
- Offline report reads HistoryStore/cache directly, works without live quotes and never rewrites original stock/signal rows. Tests cover oldunassessed rows, source isolation, datecutoff, completed failure, empty sources and dashboardbutton rendering.
- Newest observed history takes precedence over older morecomplete/positive cache; missing recent clients cannot be silently bypassed to preserve an accumulation result.
- Optional explicit acquisition uses a bounded atomic local-file mailbox and the existing single ratelimited history client in the local engine. The queue is serviced outside market hours; UI performs no HTTP. Tests inject a fake client and cover closedmarket completion, failures, idempotence, bounds and scheduling limits.
- Progress updates refresh only the requested historical report; cutoff/source/parameters are bound to sessionstate. Fresh price, tradability or presententry confirmation is never inferred from this report.
- No live TSETMC/Telegram call, GitHub push or environment publication occurred; Windows-native interaction and current endpoint availability remain for local verification.

## Automatic all-symbol historical accumulation (draft)

- Full suite:459 tests passed; dependency and whitespace checks passed.
- The default automatic mode covers every retained local instrument, including those absent from the latestbatch. Cached catalog reads are merged with current metadata so an initiallyempty catalog cannot hide newly received symbols.
- Report/request bounds now support10000 IDs without silent500-symbol truncation; mailbox sizing includes full progress arrays. Existing request rate, concurrency and retry rules are unchanged.
- UI analysis runs once per source/date/parameter universe and every5minutes while the dashboard session runs. Normalreruns do not repeat the complete study; downloadprogress refreshes only changed IDs and preserves allother rows.
- Tests cover650-symbol automatic UI/report/request coverage,6000-code mailboxprogress, active-request extension/idempotence, incremental merges, refresh caching, manualfallback and catalog metadata/initialstartup behavior. UI sends noHTTP; no real TSETMC/Telegram requests or externalpublication occurred.

## Consolidated management dashboard (draft)

- Full suite: 501 tests passed; dependency and whitespace checks passed.
- New first tab intersects existing eligibility, valid quality, level-one confirmation, full entry coverage/limits and the latest confirmed lifecycle wave. No score threshold, original signal rule, schema or alert behavior changed.
- Current results require live/running source, the trading session, matching engine/batch/lifecycle observations and fresh independent symbol timestamps. Missing, old, future, terminal or superseded evidence cannot promote a row.
- Live breakout groups distinguish preliminary crosses, completed daily confirmation and retests. Historical accumulation reports cannot supply live confirmation or bypass other checks. Existing independent flow signals do not require an accumulation pattern.
- Offline AppTest covers all eleven tabs, industry/group filters, selected-symbol evidence, disappearing invalidated candidates and removal of CSV export when inactive. Pure cases cover weak/partial/unknown entry states, timestamp boundaries, mixed batches and newest-wave precedence.
- Chromium rendered the management table and downloaded its UTF-8 CSV using temporary synthetic local data; no JavaScript errors. Browser external requests were blocked. No real TSETMC/Telegram calls, GitHub push or environment publication occurred in this step; native Windows rendering remains untested here.

## Responsive refresh and signal-issuance diagnostics

- Full suite: 508 tests passed; dependency and whitespace checks passed.
- Dashboard reads only the newest complete SQL snapshot, caches decoded data against database/WAL revisions, reuses its initialized reader, and bounds lifecycle display to 1000 rows. Management guards query the newest issued wave for the observed day without loading historical evidence JSON.
- Historical accumulation now runs in at most two local background workers. The UI never waits on an unfinished future; source/key changes cancel obsolete work cooperatively, and only matching completed results are displayed. Existing all-symbol defaults, optional local-engine acquisition and rate limits are unchanged.
- Regression holds a study deliberately blocked while normal UI reruns and a newly persisted signal appear in history. Existing issuance rows remain unchanged. Database tests cover 10005-symbol batches, 1200 historical states, terminal-wave precedence, minimal guard columns and Tehran-day aggregates.
- Visible receipt time, latest issuance, today's signal count, page-refresh time and copyable local diagnostics distinguish fresh polling without new candidates from stale data. Per-stock window readiness and current rejection counts make an informational global warm-up flag clearer. Original eligibility, score and verification rules are unchanged.
- Chromium with synthetic fresh snapshots and old issuance records verified responsive history-tab selection and an idle UI during a deliberately delayed local study; external browser requests were blocked. No real TSETMC/Telegram requests were made. Local Windows operation and live candidate availability are not proven by these offline tests.

## Additive independent-condition overview

- Full suite: 561 tests passed; dependency and whitespace checks passed.
- Management tab now starts with an OR union of independently supported evidence groups: existing full eligibility, level one, multiday, same-hour volume, complete entry quality, accumulation watch states, completed daily breakout and confirmed lifecycle. The original strict list and its filters/evidence/CSV remain separate and unchanged.
- Each symbol appears once; missing evidence, observed rejection, invalid/currentness failures and provisional accumulation stages have distinct labels. A daily breakout requires its completed-session confirmation; historical-only or stale overlays cannot promote a current cell. Counts overlap and are not a new buy score.
- Fifty-two pure tests cover group independence, deduplication, input immutability, unchanged strict membership, unknown versus negative data, latest-wave precedence, per-symbol clocks and source/session/history boundaries. Offline AppTest checks entry-only inclusion and independent condition/industry filters without changing the original list or persisted signals.
- Chromium with local synthetic data verified eight overview rows versus the same two strict candidates, correct independent CSV contents and no JavaScript errors. External browser requests were blocked; no real TSETMC/Telegram request or Windows-native verification occurred.

## After-hours stored overview and unmatched-row visibility

- Full suite: 594 tests passed; dependency and whitespace checks passed.
- Automatic overview now falls back to the newest valid DB observation when live display is unavailable (closed session, stopped/error engine or stale status). Stored components use the recorded observation day/time, retain recorded-only labels and never grant current full-buy or lifecycle flags. The strict current list and its gates are unchanged.
- Stored mode includes unmatched symbols by default. If no positive evidence exists, the latest symbols remain visible with actual missing/negative labels rather than a blank table. Source, observation time and stored/current scope accompany CSV exports; view changes reset stale filters.
- Thirty-two pure regressions cover stored mode, missing/unrelated status timestamps, weekend/date boundaries, source isolation, future/invalid clocks, terminal-wave precedence, unknown data, unchanged inputs and unchanged strict candidates. AppTest reproduces 917 unconfirmed symbols after close, verifies visibility even without any positives, explicit current-only blocking, filter fallback and no new persisted signal.
- Chromium verified 917 synthetic symbols after market close, recorded-only confirmation labels, scoped CSV content and absence of a current-buy export or JavaScript errors. External browser requests were blocked; no real TSETMC/Telegram calls or native Windows validation occurred.


## Independent opportunity routes, durable alerts and focused dashboard

- Full suite: 651 tests passed. After the final presentation/audio edits, the seven opportunity pipeline/UI tests passed again. Dependency and whitespace checks passed.
- Two additive routes detect current unusual real demand and fixed-anchor accumulation/breakout independently of legacy score, per-capita/base-volume/price-band gates, mandatory same-hour coverage and nominal order size. Mandatory identity, active status, independent symbol clocks, quality, current session and freshness remain explicit. Missing optional evidence earns no credit and is not normalized into a score.
- Analyzer entry contexts now carry explicit instrument/status verification. New-route integration tests reject an unsupported instrument even with legacy universe strictness disabled, and reject snapshot-clock fallback even when legacy quality is otherwise OK.
- Three additive SQLite tables preserve immutable initial evidence, distinct observations, state transitions, unique entry/confirmation events, bounded-pressure invalidation, terminal episodes and later new episodes after cooldown. Tests cover restarts, duplicate/out-of-order quotes, absent/stale symbols, policy/source/day isolation, read-only UI access, retention cursor IDs and optional Telegram delivery rechecks via MockTransport. Existing signal rows and calculations remain available.
- The enrichment budget/TTL are unchanged. Same-day classification can be reused independently of a fresh active-state response; failures cannot retain expired tradability. Ranked active slots reserve discovery capacity, including when the priority list itself exceeds the budget. No simultaneous full-market verification is claimed.
- Default UI has three tabs, a compact opportunity table, explicit capacity/budget warnings, optional local toast/audio, durable event history, per-cycle acceptance/rejection counts and downloadable reports. Eleven previous tabs remain behind the advanced-tools checkbox. Recorded/demo/stale/closed-session rows cannot be advertised as a current live entry.
- Chromium exercised five synthetic opportunity rows, both route exports, event/funnel views, background old/new comparison and JSON download, audio activation, and switching between three default/eleven advanced tabs. CSV/JSON downloads were parsed and checked. There were no JavaScript errors after the audio fix; external browser requests were blocked. The table widths and number formatting were reviewed visually.
- Offline old/new comparison replays a fixed recording into temporary databases, never fetches or dispatches, checks the input hash, uses first-later observations and explicit costs/slippage, and rejects invalid/gapped/queued paths. Pending/skipped outcomes remain missing returns. The deterministic flat-price fixture yields four new flow entries, zero old candidates and negative evaluated net returns after costs, illustrating that more alerts do not demonstrate better performance.
- The comparison is a software validation tool, not a calibrated probability or proof of profitability. No real TSETMC/Telegram calls, native Windows execution, actual-user session study or genuine unseen out-of-sample market validation was performed. The cloud environment was not published.

## Independent free Streamlit public profile alongside unchanged local collection

- Full suite: 662 tests passed. After the final public-view/cache changes, 18 cloud and opportunity pipeline tests passed again. Dependency and whitespace checks passed.
- `cloud_app.py` is a separate public entry with an automatic shared collector subprocess. `cloud_worker.py` explicitly selects a separate free-cloud settings profile and does not use or forge the local acknowledgement flag. Local `START_WINDOWS.cmd`, launcher, dashboard entry and Settings defaults are unchanged; local collection, recording and advanced tools remain available.
- Cloud live/demo paths are separate from each other and from local databases. Inherited local TSE paths and Telegram settings are excluded; proxy environment is preserved. Current shared settings retain original quality/freshness/strategy checks. Live access is not silently replaced with synthetic data on failure.
- Concurrency tests cover twenty simultaneous touches producing one collector, process ownership/PID startup guards, the existing engine file lock, bounded retries after failure, disabled collection and owned-child shutdown. Owner configuration bounds reject overly frequent polling and invalid values.
- Synthetic end-to-end cloud tests persist opportunities/events without copying legacy full-market raw logs or input recordings. Intraday retention defaults to 180 days locally and 45 days in the public cloud profile; opportunity retention is three days. All cloud persistence is explicitly ephemeral, not a promise of durable storage or synchronization.
- Public AppTest verifies three tabs, opportunities from the intended isolated database, no arbitrary file inputs/admin buttons or advanced-tools toggle, and no following of a path supplied in a status file. Browser testing with two independent sessions confirmed one shared demo collector PID, three public tabs, a parsed funnel JSON download, no path controls and no JavaScript errors. External browser requests were blocked.
- No real TSETMC or Telegram requests were issued for validation. Actual access from Streamlit Community Cloud, native Windows execution, deployment uptime and persistent free-host storage are not established by these tests. No paid service or external database is required or provisioned, and the managed Codex environment was not published. The owner must select `cloud_app.py` in Community Cloud; publishing source code alone does not change the running app's main file.

## Read-only advanced analytical tabs in the public cloud

- Full suite: 667 tests passed; dependency and whitespace checks passed.
- The public sidebar restores the existing advanced-tools checkbox and eleven analytical tabs. Shared table presentation is extracted without importing the executable local dashboard into the public app. Local UI and historical study controls remain available; public viewers have no file-path inputs, manual acquisition queue or custom backtest controls.
- Public cloud persistence now retains the newest complete stock/industry batch atomically, while preserving issued legacy signals and their frozen evidence/lifecycle history under existing retention. Historical raw batches are pruned only with the explicit cloud flag; default local persistence remains unchanged. An empty new industry result cannot leave old sectors alongside fresh stock data.
- New regressions cover retention bounds across batches and out-of-order input, transaction rollback, immutable issuance, default local history, a read-only complete 1205-row snapshot, lifecycle source filtering, eleven populated public tabs and return to the three-tab opportunity view. No schema initialization or status-file path following is performed by the public reader.
- Chromium exercised the sidebar toggle, eleven tabs, nine populated analytical tables and return to the default view without spawning a new collector. No JavaScript errors occurred; external browser requests were blocked and the collector used synthetic demo data.
- The public evaluation tab explicitly reports insufficient price-path coverage rather than calculating returns from a single snapshot. Full custom evaluation and on-demand historical accumulation remain local. Existing local history is not uploaded or synchronized. Owners should reboot the Streamlit app once after updating so the collector loads the new persistence behavior; cloud tables populate after its first successful market-cycle receipt.
- No real TSETMC/Telegram call, native Windows execution or Streamlit-host connectivity validation was performed in this step. Free-host storage and uptime limitations remain unchanged.
