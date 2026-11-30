from datetime import datetime, timezone
import unittest
from discovery.event_sources import secondary_ipo

NOW=datetime(2026,11,30,tzinfo=timezone.utc)

def html(rows):
    return ("<table>"+"".join("<tr>"+"".join("<td>"+c+"</td>" for c in row)+"</tr>" for row in rows)+"</table>").encode()

class SecondaryIPOTests(unittest.TestCase):
    def test_upcoming_secondary_unverified(self):
        raw=html([["IPO Date","Symbol","Company Name","Exchange"],["Dec 3, 2026","AAA","Example Corp","NYSE"]])
        r=secondary_ipo(raw,NOW)[0]
        self.assertEqual(r["stage"],"EXPECTED_DATE_UNVERIFIED")
        self.assertEqual(r["source_origin"],"SECONDARY")
        self.assertIsNone(r["publication_date"])
        self.assertEqual(r["event_date"],"2026-12-03")

    def test_recent_secondary_no_exchange_inference(self):
        raw=html([["IPO Date","Symbol","Company Name","IPO Price"],["Nov 27, 2026","BBB","Example Inc","$10"]])
        r=secondary_ipo(raw,NOW,recent=True)[0]
        self.assertEqual(r["stage"],"REPORTED_RECENT_UNVERIFIED")
        self.assertIsNone(r["advertised_exchange"])

    def test_stale_or_unrecognized_is_gap(self):
        for raw in [html([["IPO Date","Symbol","Company Name","Exchange"],["Aug 12, 2026","AAA","Example","NYSE"]]),b"<html>blocked</html>"]:
            with self.assertRaises(ValueError):
                secondary_ipo(raw,NOW)
