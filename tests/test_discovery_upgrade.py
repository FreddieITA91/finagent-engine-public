import json
import unittest
from datetime import datetime, timezone
from discovery import runner as d, event_sources as e
from test_discovery import chart, NOW

class UpgradeTests(unittest.TestCase):
    def test_exchange_press_table_and_date_precision(self):
        raw=b'<table><tr><th>Released</th><th>Title</th></tr><tr><td>19/11/2026</td><td><a href="/en/news/example">Example lists on Euronext</a></td></tr></table>'
        r=e.euronext(raw,NOW)[0]
        self.assertEqual(r["publication_date"],"2026-11-19")
        self.assertIsNone(r["published"])
        self.assertIn("IPO_LISTING",r["event_types"])
    def test_jpx_listing_approval_not_actual_trade(self):
        raw=b'<table><tr><th>Date of Listing (Approval)</th><th>Issue Name</th><th>Code</th></tr><tr><td>Dec. 2, 2026 (Nov. 19, 2026)</td><td>Example</td><td>123A</td></tr></table>'
        r=e.jpx(raw,NOW)[0]
        self.assertEqual(r["event_date"],"2026-12-02")
        self.assertEqual(r["publication_date"],"2026-11-19")
    def test_short_history_still_screened(self):
        start=int(datetime(2026,11,18,12,tzinfo=timezone.utc).timestamp())
        r=d.one_mover("NEW",reader=lambda _:chart("NEW",[100,103],start),now=NOW)
        self.assertTrue(r["short_history_review"])
        self.assertIsNone(r["change_5d_pct"])
    def test_fallback_and_raw_basis_review(self):
        payload=json.loads(chart("TEST",[100,101,102,103,104,105,106]))
        payload["chart"]["result"][0]["indicators"]["adjclose"][0]["adjclose"][1]=None
        def reader(url):
            if "query1" in url:raise TimeoutError()
            return json.dumps(payload).encode()
        r=d.one_mover("TEST",reader=reader,now=NOW)
        self.assertIn("query2",r["source_url"])
        self.assertEqual(r["series_basis"],"RAW_ALL_UNVERIFIED")
        self.assertTrue(r["split_or_corporate_action_review"])
    def test_same_day_unconfirmed_excluded(self):
        start=int(datetime(2026,11,18,12,tzinfo=timezone.utc).timestamp())
        r=d.one_mover("NEW",reader=lambda _:chart("NEW",[100,103,150],start),now=NOW)
        self.assertEqual(r["as_of_session"],"2026-11-19")
    def test_no_fake_losers(self):
        r=d.collect_movers("2026-11-20",["UP"],reader=lambda _:chart("UP",[100,101,102,103,104,105,106]),now=NOW)
        self.assertNotIn("LOSER",r["records"][0]["screen_tags"])
