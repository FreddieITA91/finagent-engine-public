# ETF discovery by portfolio role

The public global-equity-core collector starts from Borsa Italiana's Equity World
benchmark choices, not from any holdings, seed ISINs, ticker or issuer names. It
recognizes broad benchmark families, follows bounded ETFplus results, deduplicates
by ISIN and verifies the listing against its own exchange page. Scope is passive
accumulating, unhedged broad equity ETFplus listings under supported benchmark
families. It is not a universal ETF catalogue or a substitute for broker availability.

```sh
python -m discovery.runner --mode etf_roles --as-of "$(date -u +%F)" --out out/etf_roles.json
python -m unittest discover -s tests -p test_etf_roles.py -v
```

The existing public scheduled workflow makes this a supplemental section of its
manifest without weakening the three historical channel checks. The private
research brief consumes this section and uses a bounded direct public scan when
the handoff lacks a usable section. All of this works before private holdings
authentication. The input date is the observation day, not a way to reconstruct
past catalogues. Paginated, empty, blocked or timed-out sources are visible gaps.

Exchange fee metadata and issuer KID evidence are different fields. The module
uses `pdftotext` on a bounded PDF from the exact ETFplus listing and verifies ISIN
before extracting the management/administration fee. It reports conflicts rather
than masking them. A missing, unsupported or ambiguous document is unverified.
The exchange reference close is dated, not a quote or spread. No personal data,
holdings, PAC availability, switch taxes, current spreads or orders are collected.
Do not promote these public research leads to a sell/buy/switch decision without
private comparison and separate validation of the unresolved costs.

Accumulation is verified against the listing's structured dividend policy,
not inferred from a search title. Distributing classes are excluded; absent
or unfamiliar policy values are recorded as uncovered. Only issuer KIDs served
from approved ETFplus document locations are used as dated fee evidence.
