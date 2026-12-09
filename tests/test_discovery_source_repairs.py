"""Regression tests for the 2026-12 source repairs (NYSE JSON feed, Nasdaq Trader
http links, Stock Analysis empty calendar). Offline, no network."""
import json
import unittest
from datetime import datetime, timezone
from discovery import runner as d, event_sources as e

NOW = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
NO_DATE = -62135596800000   # NYSE "no date" sentinel (year 0001)


def ms(y, m, day):
    return int(datetime(y, m, day, tzinfo=timezone.utc).timestamp() * 1000)


def nyse(rows, updated=None):
    return json.dumps({"lastUpdated": updated if updated is not None else ms(2026, 12, 9),
                       "calendarList": rows}).encode()


def deal(**kw):
    row = {"issuer_nm": "Example Corp", "symbol": "EXM", "deal_status_flg": "E",
           "expected_dt_report": "w/k of 12/14/2026", "price_dt": NO_DATE,
           "withdrawn_postponed_dt": NO_DATE, "custom_group_exchange_nm": "NASDAQ",
           "current_file_price_range_usd": "4.00 - 6.00"}
    row.update(kw)
    return row


class NyseCalendarTests(unittest.TestCase):
    def test_expected_deal_is_unverified_week(self):
        r = e.nyse_ipo_calendar(nyse([deal()]), NOW)
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]["stage"], "EXPECTED_WEEK_UNVERIFIED")
        self.assertEqual(r[0]["event_date"], "2026-12-14")
        self.assertEqual(r[0]["advertised_exchange"], "NASDAQ")
        self.assertIsNone(r[0]["publication_date"])
        self.assertTrue(r[0]["url"].startswith("https://www.nyse.com/"))

    def test_priced_deal_uses_price_date_within_30_days(self):
        rows = [deal(deal_status_flg="P", price_dt=ms(2026, 12, 2), symbol="NEW"),
                deal(deal_status_flg="P", price_dt=ms(2026, 9, 1), symbol="OLD")]
        r = e.nyse_ipo_calendar(nyse(rows), NOW)
        self.assertEqual([x["proposed_ticker"] for x in r], ["NEW"])
        self.assertEqual(r[0]["stage"], "PRICED_DEAL")
        self.assertEqual(r[0]["event_date"], "2026-12-02")

    def test_withdrawn_and_undated_rows_skipped(self):
        rows = [deal(withdrawn_postponed_dt=ms(2026, 12, 1)), deal(expected_dt_report="TBA")]
        self.assertEqual(e.nyse_ipo_calendar(nyse(rows), NOW), [])

    def test_fresh_empty_calendar_is_valid(self):
        self.assertEqual(e.nyse_ipo_calendar(nyse([]), NOW), [])

    def test_stale_or_malformed_feed_is_gap(self):
        with self.assertRaises(ValueError):
            e.nyse_ipo_calendar(nyse([deal()], updated=ms(2026, 11, 1)), NOW)
        for raw in (b'{"calendarList": []}', b'{"lastUpdated": 1}', b"[]"):
            with self.assertRaises(ValueError):
                e.nyse_ipo_calendar(raw, NOW)


class NasdaqTraderLinkTests(unittest.TestCase):
    def test_only_nasdaqtrader_http_is_upgraded(self):
        self.assertEqual(e.nasdaqtrader_https("http://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2026-76"),
                         "https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2026-76")
        self.assertEqual(e.nasdaqtrader_https("http://example.com/x"), "http://example.com/x")
        self.assertEqual(e.nasdaqtrader_https(None), "")

    def test_archive_http_links_are_kept(self):
        raw = (b'<table><tr><td><strong>Nov 11, 2026</strong></td><td>NASDAQ</td><td>#2026-28</td>'
               b'<td><a href="http://www.nasdaqtrader.com/TraderNews.aspx?id=DTN2026-28">'
               b'Example Inc Initial Public Offering on Nasdaq</a></td></tr></table>')
        r = e.nasdaq_archive(raw, NOW)
        self.assertEqual(r[0]["url"], "https://www.nasdaqtrader.com/TraderNews.aspx?id=DTN2026-28")

    def test_rss_http_link_counted(self):
        rss = (b'<rss><channel><item><title>ETA2026-76 - Revised Launch Process for Newly Listed IPO</title>'
               b'<link>http://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2026-76</link>'
               b'<pubDate>Fri, 04 Dec 2026 00:00:00 GMT</pubDate></item></channel></rss>')
        def reader(url, **kw):
            return rss if "nasdaqtrader.com/rss.aspx" in url else b"<rss><channel></channel></rss>"
        r = d.collect_events("2026-12-09", reader=reader, now=NOW, sec_user_agent="")
        cov = {c["source"]: c for c in r["coverage"]}
        self.assertEqual(cov["Nasdaq equity trader alerts"]["status"], "OK")
        self.assertTrue(any(x["url"].startswith("https://www.nasdaqtrader.com/") for x in r["records"]))

    def test_blocked_sources_no_longer_queried(self):
        seen = []
        def reader(url, **kw):
            seen.append(url)
            return b"<rss><channel></channel></rss>"
        d.collect_events("2026-12-09", reader=reader, now=NOW, sec_user_agent="")
        self.assertFalse(any("api.nasdaq.com" in u for u in seen))
        self.assertNotIn(e.NASDAQ_ARCHIVE, seen)
        self.assertIn(e.NYSE_IPO_API, seen)


class SecondaryEmptyCalendarTests(unittest.TestCase):
    PAGE = (b'<h2>This Week \xc2\xb7 0 IPOs</h2><p>There are no upcoming IPOs remaining for this week.</p>'
            b'<script>kit.start(app,el,{data:[{type:"data",data:{thisWeekData:[],nextWeekQuery:{},'
            b'nextWeekData:[],laterQuery:{},laterData:[],dataPoints:{}}}]})</script>')

    def test_declared_empty_calendar_is_valid(self):
        self.assertEqual(e.secondary_ipo(self.PAGE, NOW), [])

    def test_non_empty_data_without_table_is_still_gap(self):
        raw = self.PAGE.replace(b"laterData:[]", b'laterData:[{s:"AAA"}]')
        with self.assertRaises(ValueError):
            e.secondary_ipo(raw, NOW)

    def test_recent_page_never_uses_empty_shortcut(self):
        with self.assertRaises(ValueError):
            e.secondary_ipo(self.PAGE, NOW, recent=True)


if __name__ == "__main__":
    unittest.main()
