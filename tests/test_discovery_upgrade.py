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

    def test_nyse_price_date_is_not_listing_date(self):
        raw=b'<table><tr><th>Price Date</th><th>Issuer</th><th>Ticker</th><th>Industry</th><th>Bookrunner</th><th>Exchange</th></tr><tr><td>11/19/2026</td><td>Example</td><td>EX</td><td>Tech</td><td>Bank</td><td>NYSE</td></tr></table>'
        r=e.nyse_ipo(raw,NOW)[0]
        self.assertEqual(r["stage"],"PRICED_DEAL")
        self.assertEqual(r["event_date"],"2026-11-19")
        self.assertIsNone(r["published"])

    def test_nasdaq_alerts_are_not_sec_filings(self):
        raw=b'<rss><channel><item><title>Example IPO listing notice</title><link>https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2026-99</link><pubDate>Thu, 19 Nov 2026 10:00:00 GMT</pubDate></item></channel></rss>'
        def reader(url,**kwargs):
            return raw if "nasdaqtrader.com/rss.aspx" in url else b'<rss><channel></channel></rss>'
        r=d.collect_events("2026-11-20",reader=reader,now=NOW,sec_user_agent="")
        rows=[x for x in r["records"] if x["source_origin"]=="EXCHANGE"] if all("source_origin" in x for x in r["records"]) else [x for x in r["records"] if x.get("source_origin")=="EXCHANGE"]
        self.assertEqual(len(rows),1)
        self.assertFalse(rows[0]["listing_date_verified"])
        self.assertEqual(r["status"],"DISCOVERY_INCOMPLETE")

    def test_nasdaq_archive_has_date_only_not_fake_publication_time(self):
        raw=b'<table><tr><td>Nov 17, 2026</td><td>NASDAQ</td><td><a href="/TraderNews.aspx?id=DTN2026-28">Example initial public offering (IPO)</a></td></tr></table>'
        r=e.nasdaq_archive(raw,NOW)[0]
        self.assertEqual(r["publication_date"],"2026-11-17")
        self.assertIsNone(r["published"])
        self.assertEqual(r["event_types"],["IPO_LISTING"])

    def test_us_system_changes_not_ipo_and_freshness(self):
        raw=b"Symbol|Company Name|NASDAQ Action|BX Action|PSX Action|Effective Date|Primary Listing Market\nEX|Example|Add|Add|Add|11/20/2026|N\nFile Creation Time: 1119202621:33|||||"
        r=e.us_system_changes(raw,NOW)[0]
        self.assertEqual(r["stage"],"SYSTEM_CHANGE_NOT_IPO")
        self.assertEqual(r["event_types"],["TRADING_SYSTEM_CHANGE"])
        self.assertEqual(r["primary_listing_market_code"],"N")
        self.assertIsNone(r["published"])
        for bad in (raw.replace(b"11192026",b"11012026"),raw.replace(b"|Add|",b"|Fake|",1),raw.split(b"File Creation Time")[0]):
            with self.assertRaises(ValueError):e.us_system_changes(bad,NOW)
    def test_us_system_changes_empty_valid_file(self):
        raw=b"Symbol|Company Name|NASDAQ Action|BX Action|PSX Action|Effective Date|Primary Listing Market\nFile Creation Time: 1119202621:33|||||"
        self.assertEqual(e.us_system_changes(raw,NOW),[])

    def test_public_exchange_content_negotiation(self):
        from unittest.mock import patch, MagicMock
        response=MagicMock()
        response.__enter__.return_value.status=200
        response.__enter__.return_value.read.return_value=b"fixture"
        with patch.object(d,"urlopen",return_value=response) as request:
            d.fetch_bytes(e.US_SYSTEM_CHANGES)
            self.assertTrue(request.call_args.args[0].get_header("Accept").startswith("text/plain"))
            d.fetch_bytes(e.NYSE_IPO)
            self.assertTrue(request.call_args.args[0].get_header("Accept").startswith("text/html"))
