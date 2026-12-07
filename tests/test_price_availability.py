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
