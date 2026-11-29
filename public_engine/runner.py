"""Build public research-only handoff from the published discovery manifest.

No network, private inputs, trading or EUR conversion. Provider closes are
not broker marks, adjusted total-return histories or actionable prices.
"""
import argparse
import hashlib
import json
import math
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from public_engine.contract import validate, digest

CHANNELS = ("learning", "events", "movers")
COMPLETE = "COMPLETE_WITHIN_DECLARED_SOURCES"
INCOMPLETE = "DISCOVERY_INCOMPLETE"

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def instant(value):
    require(isinstance(value, str), "BAD_TIME")
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(d.tzinfo is not None, "BAD_TIME")
    return d.astimezone(timezone.utc)

def day(value):
    d = date.fromisoformat(value)
    require(d.isoformat() == value, "BAD_DATE")
    return d

def previous_weekday(d):
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d

def finite(v):
    return type(v) in (float, int) and math.isfinite(v)

def build(raw, now):
    require(now.tzinfo is not None, "BAD_CLOCK")
    now = now.astimezone(timezone.utc)
    manifest = json.loads(raw)
    require(manifest.get("schema") == "discovery-v1.0" and
            manifest.get("mode") == "merged" and
            manifest.get("private_data_used") is False and
            manifest.get("trade_recommendations") is False, "MANIFEST_BOUNDARY")
    collection = day(manifest["as_of"])
    generated = instant(manifest["generated_utc"])
    require(collection <= generated.date() <= now.date() and generated <= now,
            "MANIFEST_TIME")
    require(set(manifest["channels"]) == set(CHANNELS) and
            set(manifest["coverage_counts"]) == set(CHANNELS), "CHANNEL_SET")
    fresh = collection >= previous_weekday(now.date()) and (
        now - generated <= timedelta(days=3))
    summaries = []
    quotes = []
    rejected = 0
    seen = set()
    for mode in CHANNELS:
        c = manifest["channels"][mode]
        require(c.get("mode") == mode, "CHANNEL_MODE")
        records = c.get("records")
        require(isinstance(records, list), "CHANNEL_RECORDS")
        n = manifest["coverage_counts"][mode]
        require(type(n) is int and n == len(records), "CHANNEL_COUNT")
        state = c.get("status")
        if state == "MISSING_OR_INVALID":
            require(not records, "INVALID_CHANNEL_HAS_DATA")
        else:
            require(state in (COMPLETE, INCOMPLETE) and
                    c.get("schema") == manifest["schema"] and
                    c.get("as_of") == manifest["as_of"] and
                    c.get("private_data_used") is False and
                    c.get("trade_recommendations") is False and
                    c.get("n_records") == n, "CHANNEL_BOUNDARY")
            ts = instant(c["generated_utc"])
            require(collection <= ts.date() and ts <= generated, "CHANNEL_TIME")
        summaries.append({"channel": mode, "collection_status": state,
                          "record_count": n})
        if mode != "movers":
            continue
        for row in records:
            try:
                symbol, venue, currency = row["symbol"], row["venue"], row["currency"]
                session = day(row["as_of_session"])
                require(isinstance(symbol, str) and re.fullmatch(r"[A-Za-z0-9.^=\\-]{1,32}", symbol)
                        and isinstance(venue, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,24}", venue)
                        and isinstance(currency, str) and re.fullmatch(r"[A-Za-z]{3}", currency),
                        "QUOTE_IDENTITY")
                require(session <= collection, "QUOTE_FUTURE")
                require(row["source"] == "YAHOO_V8_UNOFFICIAL" and
                        row["status"] == "RESEARCH_ONLY_NO_ISIN_OR_BROKER_QUOTE" and
                        row["close_basis"] == "ADJUSTED_IF_AVAILABLE_ELSE_RAW" and
                        type(row["split_or_corporate_action_review"]) is bool,
                        "QUOTE_PROVENANCE")
                px = row["adj_or_raw_close"]
                change = row["change_1d_pct"]
                require(finite(px) and px > 0 and finite(change), "QUOTE_VALUE")
                require((symbol, venue) not in seen, "DUPLICATE_QUOTE")
                seen.add((symbol, venue))
                if fresh:
                    quotes.append({"symbol": symbol, "venue": venue, "currency": currency,
                                   "session": session.isoformat(), "provider_close": px,
                                   "change_1d_pct": change, "close_basis": row["close_basis"],
                                   "source": "YAHOO_V8_UNOFFICIAL",
                                   "corporate_action_review": row["split_or_corporate_action_review"],
                                   "use": "RESEARCH_ONLY_NO_ISIN_OR_BROKER_QUOTE"})
            except (ValueError, KeyError, TypeError, OverflowError):
                rejected += 1
    require(manifest.get("status") == ("READY_FOR_AI_REVIEW" if
            all(s["collection_status"] == COMPLETE for s in summaries) else INCOMPLETE),
            "MANIFEST_STATUS")
    sources = [{"kind": "DISCOVERY_MANIFEST", "collection_date": collection.isoformat(),
                "source_generated_at": generated.isoformat(),
                "manifest_sha256": hashlib.sha256(raw).hexdigest(),
                "collection_fresh": fresh,
                "status": ("STALE_DISCOVERY" if not fresh else
                           INCOMPLETE if rejected else manifest["status"]),
                "channels": summaries, "invalid_mover_rows": rejected,
                "scope": "BOUNDED_TOP_MOVERS_NOT_FULL_MARKET",
                "independent_verification_required": True,
                "trade_recommendations": False}]
    packet = {"schema": "finagent-public-v1", "generated_at": now.isoformat(),
              "universe": quotes, "sources": sources}
    return validate(packet, now=now)

def run(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", default="discovery/output/latest.json")
    p.add_argument("--out", default="market_snapshot.json")
    a = p.parse_args(argv)
    packet = build(Path(a.manifest).read_bytes(), datetime.now(timezone.utc))
    Path(a.out).write_text(json.dumps(packet, sort_keys=True, indent=2,
                                     allow_nan=False)+"\n", encoding="utf-8")
    print("PUBLIC_ENVELOPE_READY", digest(packet), "observations", len(packet["universe"]),
          "status", packet["sources"][0]["status"])

if __name__ == "__main__":
    run()
