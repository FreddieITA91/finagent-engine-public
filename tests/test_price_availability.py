import unittest
from datetime import datetime,timezone
from discovery.price_availability import inspect_chart
class PriceAvailabilityTests(unittest.TestCase):
    def test_raw_and_adjusted_independent(self):
        e=dict(symbol="ENI.MI",venue="MIL",currency="EUR",timezone="Europe/Rome")
        chart=dict(meta=dict(symbol="ENI.MI",exchangeName="MIL",currency="EUR",exchangeTimezoneName="Europe/Rome"),
            timestamp=[datetime(2026,12,d,12,tzinfo=timezone.utc).timestamp() for d in (3,4)],
            indicators={"quote":[{"close":[10,12]}]})
        r=inspect_chart(chart,e,"2026-12-04")
        self.assertTrue(r["exact_raw"]);self.assertFalse(r["exact_adjusted"])
        chart["indicators"]["adjclose"]=[{"adjclose":[9,11]}]
        self.assertTrue(inspect_chart(chart,e,"2026-12-04")["exact_adjusted"])
        with self.assertRaises(ValueError):inspect_chart(chart,dict(e,currency="USD"),"2026-12-04")

    def test_live_etf_plus_market_label(self):
        from discovery.price_availability import registry
        import json
        from discovery.price_availability import CONFIG
        cfg=json.loads(CONFIG.read_text())
        self.assertEqual(cfg["market_aliases"]["ETP"]["ETF Plus"],"ETFP")
        # A representative public instrument, not a private position selection.
        raw=("Name;ISIN;Symbol;Market;Currency\n"
             "report\nreport\nreport\n"
             "Vanguard FTSE All-World UCITS ETF;IE00BK5BQT80;VWCE;ETF Plus;EUR\n").encode()
        def reader(url):
            return raw if "mics=ETFP&" in url else b"Name;ISIN;Symbol;Market;Currency\nreport\nreport\nreport\nx"
        rows,_=registry(cfg,reader)
        self.assertEqual(rows["VWCE.MI"]["mic"],"ETFP")
