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

## SEC fair-access configuration

To enable the four EDGAR current-filings feeds, set the repository Actions secret
`SEC_USER_AGENT` to an operator-approved organization/name and monitored contact
email, as required by the SEC fair-access guidance. The legacy repository
variable remains supported. Only the events collector receives this contact;
it is not an API key and is never included in the public manifest. No contact is
automatically invented. Missing/invalid configuration or invalid filing response
leaves explicit coverage gaps. Public GitHub-hosted standard runners only;
no private workflow is required. See https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data.
