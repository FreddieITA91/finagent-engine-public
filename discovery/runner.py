"""Public-only FinAgent discovery collectors. No portfolio access, LLM key, or trading.

Each source is fallible. These functions harvest EVIDENCE FOR REVIEW, never BUYs.
Private comparison and investment decisions are made by the 08:00 ChatGPT task.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import statistics
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

VERSION = "discovery-v1.0"
SEC = "https://www.sec.gov/cgi-bin/browse-edgar"
PODCAST = "https://feeds.megaphone.fm/RICCARDOSPADA2271908995"
ARXIV = "https://rss.arxiv.org/rss/q-fin"
READER_UA = "FinAgent-Public-Research/1.0 (https://github.com/FreddieITA91/finagent-engine-public)"
MAX_BYTES = 1_500_000
MAX_ITEMS = 35
HEADLINE = re.compile(r"\s+")
THEMES = {
    "fees_behavior": ("costi", "fees", "expense", "behavior", "comportament", "commission"),
    "risk_regime": ("crash", "recession", "volatil", "inflation", "tassi", "rates", "drawdown"),
    "valuation": ("value", "valuat", "earnings", "multipli", "cash flow", "profit"),
    "portfolio_construction": ("diversif", "allocation", "etf", "portfolio", "factor", "bond"),
    "innovation": ("artificial intelligence", "ai ", "biotech", "energy", "semiconductor"),
}
SEC_FORMS = ("S-1", "F-1", "424B4", "8-K")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def scrub(s, limit=300):
    """Remove control characters, markup and excess text; never trust feed as instructions."""
    return HEADLINE.sub(" ", re.sub(r"<[^>]+>", " ", str(s or ""))).strip()[:limit]


def fetch_bytes(url, *, user_agent=None):
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname:
        raise ValueError("ONLY_HTTPS_SOURCES")
    headers = {"User-Agent": user_agent or READER_UA, "Accept": "application/xml,application/atom+xml,application/rss+xml,application/json;q=0.8"}
    with urlopen(Request(url, headers=headers), timeout=18) as r:
        if int(r.status) != 200:
            raise ValueError(f"HTTP_{r.status}")
        cap = 14_000_000 if u.hostname == "feeds.megaphone.fm" else MAX_BYTES
        data = r.read(cap + 1)
        if len(data) > cap:
            raise ValueError("RESPONSE_TOO_LARGE")
        return data


def timestamp(value):
    """Date of the *source*, not the collection timestamp."""
    if not value:
        return None
    s = scrub(value, 90)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(s)
        except (ValueError, TypeError, IndexError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def xml_entries(data):
    """RSS 2.0 and Atom (including SEC's Atom and podcasts' RSS)."""
    root = ET.fromstring(data)
    rows = []
    for entry in root.findall(".//{http://www.w3.org/2005/Atom}entry"):
        def atom(name):
            x = entry.find("{http://www.w3.org/2005/Atom}" + name)
            return (x.text or "").strip() if x is not None else ""
        link = ""
        for a in entry.findall("{http://www.w3.org/2005/Atom}link"):
            if a.get("rel", "alternate") == "alternate":
                link = a.get("href", "")
                break
        rows.append({"title": atom("title"), "url": link or atom("id"),
                     "published": timestamp(atom("published") or atom("updated")),
                     "summary": atom("summary")})
    if rows:
        return rows
    for item in root.findall(".//item"):
        def rss(name):
            e = item.find(name)
            return (e.text or "").strip() if e is not None else ""
        rows.append({"title": rss("title"), "url": rss("link") or rss("guid"),
                     "published": timestamp(rss("pubDate") or rss("date")),
                     "summary": rss("description")})
    return rows


def signal(raw, source, kind, **extra):
    url = scrub(raw.get("url"), 600)
    if not url.startswith("https://"):
        return None
    title = scrub(raw.get("title"))
    if not title:
        return None
    key = hashlib.sha256(f"{kind}|{url}".encode()).hexdigest()[:18]
    return {"signal_id": key, "title": title, "url": url,
            "published_utc": raw.get("published"), "source": source,
            "kind": kind, "description_excerpt": scrub(raw.get("summary"), 450), **extra}


def recent_only(rows, days, *, now):
    floor = now - timedelta(days=days)
    output = []
    for row in rows:
        stamp = row.get("published")
        if stamp:
            d = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if d < floor or d > now + timedelta(days=2):
                continue
        # An undated item is discoverable but is NOT assumed new.
        output.append(row)
    return output


def base(mode, as_of):
    return {"schema": VERSION, "mode": mode, "generated_utc": utc_now(),
            "as_of": as_of, "private_data_used": False, "trade_recommendations": False,
            "records": [], "coverage": [], "status": "INCOMPLETE"}



def apple_podcast_episodes(*, reader=fetch_bytes):
    """Apple's documented iTunes lookup as RSS fallback; metadata only."""
    url = "https://itunes.apple.com/lookup?" + urlencode({
        "id": "1692088632", "entity": "podcastEpisode", "country": "it",
        "media": "podcast", "limit": "50",
    })
    payload = json.loads(reader(url))
    items = payload.get("results")
    if not isinstance(items, list):
        raise ValueError("APPLE_PODCAST_LOOKUP_SCHEMA_MISSING")
    rows = []
    for r in items:
        if r.get("wrapperType") != "podcastEpisode":
            continue
        raw = {"title": r.get("trackName"),
               "url": r.get("trackViewUrl") or r.get("collectionViewUrl"),
               "published": timestamp(r.get("releaseDate")),
               "summary": r.get("shortDescription") or r.get("description")}
        if raw["url"] and raw["title"]:
            rows.append(raw)
    if not rows:
        raise ValueError("NO_APPLE_EPISODES")
    return rows, url


def collect_learning(as_of, *, reader=fetch_bytes, now=None):
    now = now or datetime.now(timezone.utc)
    result = base("learning", as_of)
    sources = (("The Bull - Riccardo Spada", PODCAST),
               ("arXiv q-fin preprints", ARXIV))
    for name, url in sources:
        try:
            rows = recent_only(xml_entries(reader(url)), 31, now=now)[:MAX_ITEMS]
            count = 0
            for raw in rows:
                s = signal(raw, name, "RESEARCH_IDEA")
                if not s:
                    continue
                txt = (s["title"] + " " + s["description_excerpt"]).lower()
                themes = [k for k, words in THEMES.items() if any(w in txt for w in words)]
                s.update({"themes": themes, "review_status": "NOT_STUDIED",
                          "transcript_or_full_text_verified": False,
                          "claim": "UNEXTRACTED",
                          "next_action": "Retrieve full text/transcript; verify primary studies and counterevidence; define TEST only."})
                result["records"].append(s)
                count += 1
            result["coverage"].append({"source": name, "url": url, "status": "OK", "count": count})
        except Exception as e:
            result["coverage"].append({"source": name, "url": url, "status": "ERROR",
                                       "reason": type(e).__name__ + ": " + scrub(e, 80)})
    # An XML feed may be correctly fetched but contain no recent parseable
    # entries; zero RSS matches must not be mistaken for no new episodes.
    if result["coverage"][0].get("count", 0) == 0:
        try:
            rows, url = apple_podcast_episodes(reader=reader)
            count = 0
            for raw in recent_only(rows, 31, now=now)[:MAX_ITEMS]:
                s = signal(raw, "Apple Podcasts - The Bull", "RESEARCH_IDEA")
                if not s:
                    continue
                txt = (s["title"] + " " + s["description_excerpt"]).lower()
                s["themes"] = [k for k, words in THEMES.items() if any(w in txt for w in words)]
                s["review_status"] = "NOT_STUDIED"
                s["transcript_or_full_text_verified"] = False
                s["claim"] = "UNEXTRACTED"
                s["next_action"] = "Retrieve actual episode/full transcript, check primary references and opposite thesis, propose TEST only."
                result["records"].append(s)
                count += 1
            result["coverage"].append({"source": "Apple Podcasts The Bull fallback",
                                       "url": url, "count": count, "status": "OK" if count else "EMPTY"})
        except Exception as e:
            result["coverage"].append({"source": "Apple Podcasts The Bull fallback", "status": "ERROR",
                                       "reason": type(e).__name__ + ": " + scrub(e, 80)})
    return finish(result, cap=40)



def collect_nasdaq_ipo(as_of, *, reader=fetch_bytes, now=None):
    """US IPO calendar is a CANDIDATE FEED, not a confirmed exchange listing.

    Nasdaq's unofficial JSON API is subject to rate limits and format changes.
    Each candidate requires independent exchange/SEC and ISIN verification.
    """
    now = now or datetime.now(timezone.utc)
    month = as_of[:7]
    url = "https://api.nasdaq.com/api/ipo/calendar?" + urlencode({"date": month})
    data = json.loads(reader(url))
    if not isinstance(data.get("data"), dict):
        raise ValueError("NASDAQ_IPO_SCHEMA_MISSING")
    body = data["data"]
    output = []
    for stage in ("priced", "upcoming", "filed"):
        section = body.get(stage) or {}
        rows = section.get("rows", []) if isinstance(section, dict) else section
        if not isinstance(rows, list):
            raise ValueError("NASDAQ_IPO_ROWS_INVALID")
        for x in rows[:100]:
            if not isinstance(x, dict):
                continue
            name = scrub(x.get("companyName") or x.get("company_name"), 150)
            ticker = scrub(x.get("proposedTickerSymbol") or x.get("proposed_ticker_symbol"), 25)
            datevalue = scrub(x.get("pricedDate") or x.get("expectedDate")
                              or x.get("filedDate") or x.get("priced_date") or x.get("filed_date"), 30)
            if not name:
                continue
            when = None
            for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
                try:
                    when = datetime.strptime(datevalue, fmt).date()
                    break
                except ValueError:
                    pass
            # Calendar may contain old withdrawn/relisted rows. Undated item is a
            # lead but cannot be called current.
            if when and not -60 <= (when - now.date()).days <= 65:
                continue
            event_date = when.isoformat() if when else None
            title = "US IPO calendar " + stage + ": " + name
            if ticker:
                title += " (" + ticker + ")"
            s = signal({"title": title, "url": "https://www.nasdaq.com/market-activity/ipos",
                        "published": None, "summary": ""},
                       "Nasdaq IPO calendar (unofficial JSON feed)", "IPO_CALENDAR_LEAD",
                       issuer=name, proposed_ticker=ticker or None, stage=stage,
                       event_date=event_date, advertised_exchange=scrub(x.get("proposedExchange"), 90),
                       proposed_price_unverified=scrub(x.get("proposedSharePrice"), 35),
                       issuer_and_ticker_verified=False, isin_verified=False,
                       listing_date_verified=False, next_action="Verify prospectus, priced vs listed, exchange, actual ISIN/quote and risk; do not treat as an executable price.")
            if s:
                # One calendar URL represents many rows; key by candidate and date.
                s["signal_id"] = hashlib.sha256(
                    (stage + "|" + name + "|" + ticker + "|" + str(event_date)).encode()
                ).hexdigest()[:18]
                output.append(s)
    if not any(k in body for k in ("priced", "upcoming", "filed")):
        raise ValueError("NASDAQ_IPO_CATEGORIES_MISSING")
    return output[:65], url


def collect_events(as_of, *, reader=fetch_bytes, now=None, sec_user_agent=None):
    now = now or datetime.now(timezone.utc)
    result = base("events", as_of)
    ua = sec_user_agent if sec_user_agent is not None else os.getenv("SEC_USER_AGENT", "")
    for form in SEC_FORMS:
        params = urlencode({"action": "getcurrent", "type": form, "count": "100", "output": "atom"})
        url = SEC + "?" + params
        if not ua or "@" not in ua:
            result["coverage"].append({"source": "SEC EDGAR " + form, "url": url,
                "status": "NOT_CONFIGURED", "reason": "SEC_USER_AGENT must contain verifiable operator contact email"})
            continue
        try:
            rows = recent_only(xml_entries(reader(url, user_agent=ua)), 30, now=now)[:MAX_ITEMS]
            count = 0
            for raw in rows:
                typ = "IPO_PROSPECTUS_FILING" if form in ("S-1", "F-1", "424B4") else "MATERIAL_FILING_REVIEW"
                s = signal(raw, "SEC EDGAR", typ, filing_form=form,
                           issuer_and_ticker_verified=False, listing_date_verified=False,
                           isin_verified=False, eligibility="RESEARCH_ONLY",
                           next_action="Verify issuer, filing, listing status, ticker/ISIN, material financials and downside from official records before any decision.")
                if s:
                    result["records"].append(s)
                    count += 1
            result["coverage"].append({"source": "SEC EDGAR " + form, "url": url, "status": "OK", "count": count})
        except Exception as e:
            result["coverage"].append({"source": "SEC EDGAR " + form, "url": url,
                                       "status": "ERROR", "reason": type(e).__name__ + ": " + scrub(e, 80)})
    # Second independent feed: Nasdaq IPO calendar; not a substitute for SEC filings.
    nasdaq_url = "https://api.nasdaq.com/api/ipo/calendar?" + urlencode({"date": as_of[:7]})
    try:
        ipos, nasdaq_url = collect_nasdaq_ipo(as_of, reader=reader, now=now)
        result["records"].extend(ipos)
        result["coverage"].append({"source": "Nasdaq IPO calendar", "url": nasdaq_url,
                                   "status": "OK", "count": len(ipos)})
    except Exception as e:
        result["coverage"].append({"source": "Nasdaq IPO calendar", "url": nasdaq_url,
                                   "status": "ERROR", "reason": type(e).__name__ + ": " + scrub(e, 80)})
    # Broad event discovery independent of held names (SECONDARY news metadata).
    # These are questions for source verification, never confirmed corporate events.
    queries = (
        "IPO Nasdaq NYSE Euronext listing debut when:7d",
        "spin-off earnings guidance merger FDA approval major contract when:7d",
    )
    for label, query in enumerate(queries, start=1):
        news_url = "https://news.google.com/rss/search?" + urlencode({
            "q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})
        try:
            rows = recent_only(xml_entries(reader(news_url)), 10, now=now)[:22]
            count = 0
            for raw in rows:
                s = signal(raw, "Google News RSS secondary aggregator", "EVENT_NEWS_LEAD",
                           source_verification_required=True, issuer_and_ticker_verified=False,
                           isin_verified=False, event_date_verified=False, price_verified=False,
                           next_action="Open issuer/exchange/regulator primary source. Verify actual event date, listed issuer and causal earnings impact; reject unverified rumors.")
                if s:
                    result["records"].append(s)
                    count += 1
            result["coverage"].append({"source": f"Event news RSS query {label}",
                                      "url": news_url, "status": "OK" if count else "EMPTY",
                                      "count": count})
        except Exception as e:
            result["coverage"].append({"source": f"Event news RSS query {label}",
                                      "url": news_url, "status": "ERROR",
                                      "reason": type(e).__name__ + ": " + scrub(e, 80)})
    # Structured providers for global IPO calendars require separate audited adapters.
    result["coverage"].append({"source": "ex-US IPO and corporate-events calendars",
                               "status": "NOT_IMPLEMENTED", "reason": "Do not claim global coverage; requires verified exchange-specific adapters"})
    return finish(result, cap=105)


def chart_bars(payload):
    """Return dated adjusted or raw daily closes, never infer a true ATR."""
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        raise ValueError("EMPTY_CHART")
    r = result[0]
    meta = r.get("meta") or {}
    ts = r.get("timestamp") or []
    quote_data = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    raw = quote_data.get("close") or []
    adj_list = (r.get("indicators") or {}).get("adjclose") or []
    adjusted = (adj_list[0].get("adjclose") or []) if adj_list else []
    series = {}
    for i, epoch in enumerate(ts):
        p = adjusted[i] if i < len(adjusted) and adjusted[i] is not None else (raw[i] if i < len(raw) else None)
        if p is not None and 0 < float(p) < 1e8:
            day = datetime.fromtimestamp(int(epoch), timezone.utc).date().isoformat()
            series[day] = float(p)
    return meta, sorted(series.items())


def one_mover(symbol, *, reader=fetch_bytes, now=None):
    now = now or datetime.now(timezone.utc)
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe="") + "?interval=1d&range=2mo"
    payload = json.loads(reader(url))
    meta, bars = chart_bars(payload)
    if len(bars) < 7:
        raise ValueError("SHORT_HISTORY_7_BAR_MINIMUM")
    if bars[-1][0] > now.date().isoformat():
        raise ValueError("FUTURE_DATED_VENDOR_BAR")
    if (now.date() - datetime.fromisoformat(bars[-1][0]).date()).days > 7:
        raise ValueError("QUOTE_STALE_OVER_7D")
    if meta.get("symbol", "").upper() != symbol.upper() or not meta.get("currency"):
        raise ValueError("TICKER_IDENTITY_OR_CURRENCY_GAP")
    closes = [v for _, v in bars]
    daily = [(b / a - 1) * 100 for a, b in zip(closes[:-1], closes[1:])]
    prev = daily[-1]
    fiveday = (closes[-1] / closes[-6] - 1) * 100
    sigma20 = statistics.stdev(daily[-20:-1]) if len(daily) >= 21 else None
    return {"symbol": symbol, "source": "YAHOO_V8_UNOFFICIAL", "source_url": url,
            "venue": meta.get("exchangeName"), "currency": meta["currency"],
            "as_of_session": bars[-1][0], "adj_or_raw_close": round(closes[-1], 6),
            "close_basis": "ADJUSTED_IF_AVAILABLE_ELSE_RAW",
            "change_1d_pct": round(prev, 3), "change_5d_pct": round(fiveday, 3),
            "prior_20d_daily_vol_pct": round(sigma20, 3) if sigma20 is not None else None,
            "abnormal_move_z": round(prev / sigma20, 2) if sigma20 and sigma20 > 0 else None,
            "split_or_corporate_action_review": abs(prev) > 40,
            "bars": len(bars), "status": "RESEARCH_ONLY_NO_ISIN_OR_BROKER_QUOTE"}


def collect_movers(as_of, symbols, *, reader=fetch_bytes, now=None):
    now = now or datetime.now(timezone.utc)
    result = base("movers", as_of)
    if not symbols or len(symbols) > 160:
        raise ValueError("UNIVERSE_MUST_BE_1_TO_160_SYMBOLS")
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(one_mover, symbol, reader=reader, now=now): symbol for symbol in symbols}
        successes = []
        failures = []
        for future in concurrent.futures.as_completed(futures):
            sym = futures[future]
            try:
                successes.append(future.result())
            except Exception as e:
                failures.append({"symbol": sym, "error": type(e).__name__ + ": " + scrub(e, 80)})
    gainers = sorted(successes, key=lambda x: x["change_1d_pct"], reverse=True)[:12]
    losers = sorted(successes, key=lambda x: x["change_1d_pct"])[:12]
    # Include both tails without pretending to have scanned every listed stock.
    unique = {r["symbol"]: r for r in gainers + losers}
    result["records"] = list(unique.values())
    result["universe_size"] = len(symbols)
    result["valid_quotes"] = len(successes)
    result["failed_symbols"] = failures[:50]
    result["coverage"].append({"source": "Yahoo unofficial chart (bounded global cross-sector watch universe)",
                               "status": "OK" if not failures else "PARTIAL",
                               "count": len(successes), "attempted": len(symbols)})
    return finish(result, cap=24)


def finish(result, *, cap):
    dedup = {r.get("signal_id", r.get("symbol")): r for r in result["records"]}
    result["records"] = list(dedup.values())[:cap]
    stat = [r["status"] for r in result["coverage"]]
    result["status"] = "COMPLETE_WITHIN_DECLARED_SOURCES" if stat and all(s == "OK" for s in stat) else "DISCOVERY_INCOMPLETE"
    result["n_records"] = len(result["records"])
    return result


def merge(as_of, paths):
    result = base("merged", as_of)
    result["channels"] = {}
    for path in paths:
        p = Path(path)
        mode = p.stem
        try:
            item = json.loads(p.read_text(encoding="utf8"))
            if item.get("mode") != mode or item.get("schema") != VERSION or item.get("as_of") != as_of:
                raise ValueError("SCHEMA_OR_DATE_MISMATCH")
            result["channels"][mode] = item
        except Exception as e:
            result["channels"][mode] = {"mode": mode, "status": "MISSING_OR_INVALID",
                                        "reason": type(e).__name__ + ": " + scrub(e, 80), "records": []}
    expected = ("learning", "events", "movers")
    result["status"] = "READY_FOR_AI_REVIEW" if all(
        result["channels"].get(k, {}).get("status") == "COMPLETE_WITHIN_DECLARED_SOURCES"
        for k in expected) else "DISCOVERY_INCOMPLETE"
    result["coverage_counts"] = {
        k: result["channels"].get(k, {}).get("n_records", 0) for k in expected}
    result["mandatory_ai_checks"] = [
        "Read private Master live; do not upload portfolio data to GitHub",
        "Verify independently issuer, ISIN, listings, venue, dated closes, FX, company actions",
        "For events distinguish SEC filing, listing approval, actual trading, rumor and priced-in catalyst",
        "For movers reject mechanical chasing/dip buying; fundamentals, earnings revisions and valuation first",
        "For learning read full episode/paper, identify claims and counterevidence; only propose TEST with out-of-sample design",
        "Use FinAgent v2.4 phase A independent of phase B; quantify quantity EUR, risk, expiry only with evidence",
        "Write new immutable T0 research decisions to private Signals/Decisions/Watchlist/Analysis_Reports, verify readback; NEVER trade",
        "Report actual sourced N screened, NEW external names and data gaps, not universal market coverage",
    ]
    result["generated_utc"] = utc_now()
    return result


def write_json(path, payload):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf8")


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=("learning", "events", "movers", "merge"), required=True)
    p.add_argument("--as-of", required=True, help="UTC collection date YYYY-MM-DD")
    p.add_argument("--out", required=True)
    p.add_argument("--universe", default="config/discovery_universe.json")
    p.add_argument("--inputs", nargs="*")
    a = p.parse_args(argv)
    datetime.fromisoformat(a.as_of)
    if a.mode == "learning":
        output = collect_learning(a.as_of)
    elif a.mode == "events":
        output = collect_events(a.as_of)
    elif a.mode == "movers":
        symbols = json.loads(Path(a.universe).read_text(encoding="utf8"))["symbols"]
        output = collect_movers(a.as_of, symbols)
    else:
        if not a.inputs:
            p.error("--inputs required for merge")
        output = merge(a.as_of, a.inputs)
    write_json(a.out, output)
    print(json.dumps({"mode": a.mode, "status": output["status"],
                      "records": output.get("n_records", output.get("coverage_counts")),
                      "out": a.out}, sort_keys=True))


if __name__ == "__main__":
    main()
