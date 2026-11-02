# Validation record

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
