from datetime import datetime, timezone
import pytest
from discovery.event_sources import secondary_ipo

NOW=datetime(2026,11,30,tzinfo=timezone.utc)

def html(rows):
    return ("<table>"+"".join("<tr>"+"".join("<td>"+c+"</td>" for c in row)+"</tr>" for row in rows)+"</table>").encode()

def test_upcoming_secondary_unverified():
    raw=html([["IPO Date","Symbol","Company Name","Exchange"],["Dec 3, 2026","AAA","Example Corp","NYSE"]])
    r=secondary_ipo(raw,NOW)[0]
    assert r["stage"]=="EXPECTED_DATE_UNVERIFIED" and r["source_origin"]=="SECONDARY"
    assert r["publication_date"] is None and r["event_date"]=="2026-12-03"

def test_recent_secondary_no_exchange_inference():
    raw=html([["IPO Date","Symbol","Company Name","IPO Price"],["Nov 27, 2026","BBB","Example Inc","$10"]])
    r=secondary_ipo(raw,NOW,recent=True)[0]
    assert r["stage"]=="REPORTED_RECENT_UNVERIFIED" and r["advertised_exchange"] is None

def test_stale_or_unrecognized_is_gap():
    for raw in [html([["IPO Date","Symbol","Company Name","Exchange"],["Aug 12, 2026","AAA","Example","NYSE"]]),b"<html>blocked</html>"]:
        with pytest.raises(ValueError):
            secondary_ipo(raw,NOW)
