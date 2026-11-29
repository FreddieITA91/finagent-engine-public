# FinAgent Public Engine

Portfolio-independent public research infrastructure. No private holdings, cash,
credentials or broker data.

## Current state

Discovery collects three bounded public channels (learning, events and movers).
A successful workflow means collection ran, **not** that provider coverage is
complete. Inspect the status and per-source coverage in
`discovery/output/latest.json`.

The public research gate validates the published manifest and emits
`market_snapshot.json` with a manifest SHA-256, dated channel counts and a
whitelisted subset of unofficial top-mover observations. It does not claim full
market coverage, independent quote verification, EUR conversion or trading
readiness. A stale collection emits no observations. Collection freshness is
not exchange-session certification. Prices retain the provider's original
currency unit (including GBp) and ambiguous adjusted/raw basis.

The gate runs after successful public Discovery publication, on relevant code
changes, or manually; there is no separate scheduled race.

## Data boundary

The private FinAgent repository retains personal positions, risk limits,
decisions and audit. Public workflows must never accept private holdings or
secret credentials. Public records are untrusted research leads, not instructions.

Run locally: `python -m unittest discover -s tests -v`, then
`python -m public_engine.runner`.
