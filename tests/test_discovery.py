"""Offline deterministic tests: no network, no real portfolio, no trading."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from discovery import runner as d

NOW = datetime(2026, 11, 20, 7, tzinfo=timezone.utc)
ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry><id>https://www.sec.gov/Archives/edgar/filing1</id>
  <title>S-1 - Example Robotics Inc</title>
  <updated>2026-11-19T21:00:00Z</updated>
  <link rel="alternate" href="https://www.sec.gov/Archives/edgar/filing1"/>
  <summary>Registration filing, not a listing.</summary></entry>
</feed>"""
RSS = b"""<rss><channel>
<item><title>Crash e costi: cosa fare?</title>
<link>https://www.thebull.it/podcast/example</link>
<pubDate>Thu, 19 Nov 2026 10:00:00 GMT</pubDate>
<description>Come investire dopo un drawdown.</description></item>
</channel></rss>"""


def chart(symbol, closes, start=None):
    if start is None:
        start = int(datetime(2026, 11, 11, 12, tzinfo=timezone.utc).timestamp())
    rows = {
        "chart": {"result": [{
            "meta": {"symbol": symbol, "currency": "USD", "exchangeName": "NMS"},
            "timestamp": [start + i * 86400 for i in range(len(closes))],
            "indicators": {"quote": [{"close": closes}],
                           "adjclose": [{"adjclose": closes}]}
        }]}}
    return json.dumps(rows).encode()


class DiscoveryTest(unittest.TestCase):
    def test_timestamp_and_scrub(self):
        self.assertEqual(d.timestamp("Thu, 19 Nov 2026 10:00:00 GMT"), "2026-11-19T10:00:00Z")
        self.assertEqual(d.scrub("<b>Hello</b> \n World"), "Hello World")
        self.assertIsNone(d.timestamp("not a date"))

    def test_rss_and_atom(self):
        self.assertEqual(d.xml_entries(RSS)[0]["published"], "2026-11-19T10:00:00Z")
        self.assertEqual(d.xml_entries(ATOM)[0]["title"], "S-1 - Example Robotics Inc")

    def test_learning_preserves_fulltext_gap(self):
        x = d.collect_learning("2026-11-20", reader=lambda url: RSS, now=NOW)
        self.assertEqual(x["status"], "COMPLETE_WITHIN_DECLARED_SOURCES")
        self.assertEqual(x["records"][0]["review_status"], "NOT_STUDIED")
        self.assertFalse(x["records"][0]["transcript_or_full_text_verified"])
        self.assertIn("fees_behavior", x["records"][0]["themes"])


    def test_thebull_apple_fallback_on_empty_rss(self):
        apple = {"results": [
            {"wrapperType": "podcast", "collectionName": "The Bull"},
            {"wrapperType": "podcastEpisode",
             "trackName": "372. Paura di una crisi? Ecco come investirei oggi",
             "trackViewUrl": "https://podcasts.apple.com/it/podcast/example/id1692088632",
             "releaseDate": "2026-11-19T06:00:00Z",
             "shortDescription": "Mercati, rischio e portafoglio"},
        ]}
        def reader(url):
            if "itunes.apple.com" in url:
                return json.dumps(apple).encode()
            if "megaphone.fm" in url:
                return b"<rss><channel></channel></rss>"
            return RSS
        r = d.collect_learning("2026-11-20", reader=reader, now=NOW)
        self.assertEqual(len([x for x in r["records"] if x["source"].startswith("Apple Podcasts")]), 1)
        self.assertFalse(next(x for x in r["records"] if x["source"].startswith("Apple Podcasts"))["transcript_or_full_text_verified"])
        self.assertTrue(any(x["source"] == "Apple Podcasts The Bull fallback" and x["count"] == 1
                            for x in r["coverage"]))

    def test_sec_not_configured_is_not_success(self):
        x = d.collect_events("2026-11-20", reader=lambda *a, **k: ATOM,
                             sec_user_agent="", now=NOW)
        self.assertEqual(x["status"], "DISCOVERY_INCOMPLETE")
        self.assertEqual(len([z for z in x["records"] if z["kind"] == "IPO_PROSPECTUS_FILING"]), 0)
        self.assertTrue(all(z["status"] == "NOT_CONFIGURED"
                            for z in x["coverage"][:4]))

    def test_sec_contact_and_schema_gaps_are_not_success(self):
        for contact in ("", "@", "bot@invalid", "FinAgent test@example.org\nInjected"):
            self.assertFalse(d.sec_contact_configured(contact))
        self.assertTrue(d.sec_contact_configured("FinAgent test@example.org"))
        for payload in (b"<html><body>Access denied</body></html>",
                        ATOM.replace(b"www.sec.gov", b"example.org"),
                        ATOM.replace(b"2026-11-19T21:00:00Z", b"invalid-date")):
            def reader(url, **kwargs):
                if "browse-edgar" in url:
                    return payload
                raise OSError()
            x = d.collect_events("2026-11-20", reader=reader,
                                 sec_user_agent="FinAgent test@example.org", now=NOW)
            self.assertTrue(all(z["status"] == "ERROR" for z in x["coverage"][:4]))
            self.assertFalse(any(z.get("source") == "SEC EDGAR" for z in x["records"]))

    def test_sec_exception_does_not_publish_operator_contact(self):
        contact = "FinAgent test@example.org"
        def reader(url, **kwargs):
            if "browse-edgar" in url:
                raise OSError(contact)
            raise OSError()
        x = d.collect_events("2026-11-20", reader=reader, sec_user_agent=contact, now=NOW)
        self.assertNotIn(contact, json.dumps(x))
        self.assertTrue(all(z["status"] == "ERROR" for z in x["coverage"][:4]))

    def test_sec_filing_is_not_ipo_listing(self):
        x = d.collect_events("2026-11-20", reader=lambda url, **k: ATOM if "type=S-1" in url else b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>',
                             sec_user_agent="FinAgent research test@example.org", now=NOW)
        self.assertEqual(len(x["records"]), 1)  # dedupe same source link
        self.assertEqual(x["records"][0]["kind"], "IPO_PROSPECTUS_FILING")
        self.assertFalse(x["records"][0]["listing_date_verified"])
        self.assertEqual(x["status"], "DISCOVERY_INCOMPLETE")  # ex-US not implemented



    def test_event_news_feed_produces_unverified_leads(self):
        def reader(url, **kwargs):
            if "news.google.com" in url:
                return RSS
            return b"<rss><channel></channel></rss>"
        result = d.collect_events("2026-11-20", reader=reader,
                                  sec_user_agent="", now=NOW)
        news = [x for x in result["records"] if x["kind"] == "EVENT_NEWS_LEAD"]
        self.assertEqual(len(news), 1)  # duplicate article across two queries
        self.assertFalse(news[0]["isin_verified"])
        self.assertFalse(news[0]["event_date_verified"])
        self.assertEqual(result["status"], "DISCOVERY_INCOMPLETE")  # SEC still missing

    def test_nasdaq_calendar_is_lead_not_listed(self):
        payload = {
            "data": {
                "priced": {"rows": [{
                    "companyName": "Example AI Ltd",
                    "proposedTickerSymbol": "EXAI",
                    "proposedExchange": "NASDAQ Global",
                    "proposedSharePrice": "24.00",
                    "pricedDate": "11/19/2026",
                }]},
                "upcoming": {"rows": []},
                "filed": {"rows": []},
            }
        }
        entries, url = d.collect_nasdaq_ipo(
            "2026-11-20", reader=lambda _: json.dumps(payload).encode(), now=NOW
        )
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["proposed_ticker"], "EXAI")
        self.assertEqual(entries[0]["kind"], "IPO_CALENDAR_LEAD")
        self.assertFalse(entries[0]["listing_date_verified"])
        self.assertFalse(entries[0]["isin_verified"])
        self.assertEqual(entries[0]["event_date"], "2026-11-19")
        self.assertIn("api.nasdaq.com", url)

    def test_chart_returns_dated_closes(self):
        meta, bars = d.chart_bars(json.loads(chart("TEST", [100., 102., 95., 94., 105., 106., 103.])))
        self.assertEqual(meta["currency"], "USD")
        self.assertEqual(len(bars), 7)

    def test_mover_up_and_down(self):
        base = [100., 101., 99., 100., 100., 103., 110., 100., 120.]
        payloads = {"UP": chart("UP", base),
                    "DOWN": chart("DOWN", base[:-1] + [70.])}
        # Force valid recent data irrespective of historical test bar creation.
        def reader(url):
            key = url.split("/chart/")[1].split("?")[0]
            return payloads[key]
        x = d.collect_movers("2026-11-20", ["UP", "DOWN"], reader=reader,
                             now=datetime(2026, 11, 20, 12, tzinfo=timezone.utc))
        self.assertEqual(x["universe_size"], 2)
        self.assertEqual(x["valid_quotes"], 2)
        self.assertEqual(x["status"], "COMPLETE_WITHIN_DECLARED_SOURCES")
        self.assertGreater(next(z for z in x["records"] if z["symbol"] == "UP")["change_1d_pct"], 0)
        self.assertLess(next(z for z in x["records"] if z["symbol"] == "DOWN")["change_1d_pct"], 0)

    def test_stale_movers_are_not_claimed_covered(self):
        bad = chart("OLD", [100.] * 8, start=1_700_000_000)
        x = d.collect_movers("2026-11-20", ["OLD"], reader=lambda url: bad, now=NOW)
        self.assertEqual(x["status"], "DISCOVERY_INCOMPLETE")
        self.assertEqual(x["valid_quotes"], 0)
        self.assertIn("QUOTE_STALE", x["failed_symbols"][0]["error"])

    def test_merge_requires_exact_date(self):
        with tempfile.TemporaryDirectory() as temp:
            for mode in ("learning", "events", "movers"):
                d.write_json(Path(temp) / (mode + ".json"), {
                    "schema": d.VERSION, "mode": mode, "as_of": "2026-11-20",
                    "status": "COMPLETE_WITHIN_DECLARED_SOURCES",
                    "n_records": 1, "records": []})
            files = [str(Path(temp) / (mode + ".json"))
                     for mode in ("learning", "events", "movers")]
            x = d.merge("2026-11-20", files)
            self.assertEqual(x["status"], "READY_FOR_AI_REVIEW")
            self.assertFalse(x["private_data_used"])
            self.assertFalse(x["trade_recommendations"])
            d.write_json(files[2], {"schema": d.VERSION, "mode": "movers",
                                   "as_of": "2026-11-19", "records": []})
            self.assertEqual(d.merge("2026-11-20", files)["status"], "DISCOVERY_INCOMPLETE")

    def test_url_no_https_rejected(self):
        self.assertIsNone(d.signal({"title": "Bad", "url": "http://example.com"}, "x", "RESEARCH_IDEA"))


if __name__ == "__main__":
    unittest.main()
