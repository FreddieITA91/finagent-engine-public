import copy
import json
import unittest
from datetime import datetime, timezone
from public_engine.runner import build

NOW = datetime(2026, 11, 29, 9, tzinfo=timezone.utc)
STAMP = "2026-11-28T22:42:00Z"
DAY = "2026-11-28"

def fixture():
    channels = {}
    for mode in ("learning", "events", "movers"):
        records = [] if mode != "movers" else [{
            "symbol":"ULVR.L", "venue":"LSE", "currency":"GBp",
            "as_of_session":"2026-11-27", "source":"YAHOO_V8_UNOFFICIAL",
            "status":"RESEARCH_ONLY_NO_ISIN_OR_BROKER_QUOTE",
            "close_basis":"ADJUSTED_IF_AVAILABLE_ELSE_RAW",
            "split_or_corporate_action_review":False, "adj_or_raw_close":4380,
            "change_1d_pct":-1.2}]
        channels[mode] = {"mode":mode, "schema":"discovery-v1.0",
            "as_of":DAY, "generated_utc":STAMP, "private_data_used":False,
            "trade_recommendations":False, "status":"DISCOVERY_INCOMPLETE",
            "records":records, "n_records":len(records)}
    return {"schema":"discovery-v1.0", "mode":"merged",
            "as_of":DAY, "generated_utc":STAMP, "private_data_used":False,
            "trade_recommendations":False, "status":"DISCOVERY_INCOMPLETE",
            "channels":channels,
            "coverage_counts":{k:v["n_records"] for k,v in channels.items()}}

class HandoffTests(unittest.TestCase):
    def packet(self, m, now=NOW):
        return build(json.dumps(m).encode(), now)
    def test_partial_is_visible_and_pence_preserved(self):
        p = self.packet(fixture())
        self.assertEqual(p["sources"][0]["status"], "DISCOVERY_INCOMPLETE")
        self.assertEqual(p["universe"][0]["currency"], "GBp")
        self.assertEqual(p["universe"][0]["provider_close"], 4380)
        self.assertTrue(p["sources"][0]["independent_verification_required"])
    def test_stale_does_not_emit_quotes(self):
        p = self.packet(fixture(), datetime(2026,11,30,9,tzinfo=timezone.utc))
        self.assertEqual(p["universe"], [])
        self.assertEqual(p["sources"][0]["status"], "STALE_DISCOVERY")
    def test_future_rejected(self):
        m = fixture()
        m["generated_utc"] = "2026-11-30T00:00:00Z"
        with self.assertRaisesRegex(ValueError, "MANIFEST_TIME"):
            self.packet(m)
    def test_count_mismatch_rejected(self):
        m = fixture()
        m["coverage_counts"]["movers"] = 99
        with self.assertRaisesRegex(ValueError, "CHANNEL_COUNT"):
            self.packet(m)
    def test_boundary_rejected(self):
        m = fixture()
        m["channels"]["movers"]["private_data_used"] = True
        with self.assertRaisesRegex(ValueError, "CHANNEL_BOUNDARY"):
            self.packet(m)
    def test_invalid_quote_is_not_promoted(self):
        m = fixture()
        m["channels"]["movers"]["records"][0]["adj_or_raw_close"] = float("nan")
        p = self.packet(m)
        self.assertEqual(p["universe"], [])
        self.assertEqual(p["sources"][0]["invalid_mover_rows"], 1)
    def test_source_text_not_republished(self):
        m = fixture()
        m["channels"]["movers"]["records"][0]["description_excerpt"] = "untrusted arbitrary text"
        self.assertNotIn("untrusted arbitrary text", json.dumps(self.packet(m)))
    def test_future_session_rejected(self):
        m = fixture()
        m["channels"]["movers"]["records"][0]["as_of_session"] = "2026-11-29"
        p = self.packet(m)
        self.assertEqual(p["universe"], [])
        self.assertEqual(p["sources"][0]["invalid_mover_rows"], 1)
