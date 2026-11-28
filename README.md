# FinAgent Public Engine

Portfolio-independent public research infrastructure. No private holdings, cash, credentials or broker data.

## Current state
The initial public workflow runs privacy/schema tests and publishes a **valid but empty** market-data envelope. This is an integration scaffold, **not** a market-data collector and not an investment decision engine.

## Data boundary
The private FinAgent repository retains personal positions, risk limits, decisions and audit. Public workflows must never accept private holdings or secret credentials.

Run locally: `python -m unittest discover -s tests -v`.
