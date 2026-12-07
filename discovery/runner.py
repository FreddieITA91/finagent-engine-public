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
import math
from discovery import event_sources, verified_events, primary_review_cache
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
    # Negotiate the actual public representation. XML-only Accept caused
    # HTTP 406 on official plain-text/HTML exchange resources.
    if url == verified_events.ANT_PDF:
        accept = "application/pdf"
    elif u.path.lower().endswith(".txt"):
        accept = "text/plain,*/*;q=0.5"
    elif url in (verified_events.ANT_URL,verified_events.ANT_PDF,verified_events.ANT_IR,verified_events.ANT_WIRE,verified_events.ANT_WIRE_RSS,event_sources.EURONEXT,event_sources.JPX,event_sources.NYSE_IPO,event_sources.NASDAQ_ARCHIVE,event_sources.US_IPO_SECONDARY,event_sources.US_IPO_RECENT):
        accept = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"
    else:
        accept = "application/xml,application/atom+xml,application/rss+xml,application/json;q=0.9,*/*;q=0.5"
    headers = {"User-Agent": user_agent or READER_UA, "Accept": accept}
    with urlopen(Request(url, headers=headers), timeout=18) as r:
        if int(r.status) != 200:
            raise ValueError(f"HTTP_{r.status}")
        cap = (14_000_000 if u.hostname == "feeds.megaphone.fm" else 12_000_000 if u.hostname in ("www.sec.gov","sec.gov","www.nasdaq.com") else MAX_BYTES)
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
            if d < floor or d > now:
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



def collect_nasdaq_ipo(as_of, *, reader=fetch_bytes, now=None, month=None):
    """US IPO calendar is a CANDIDATE FEED, not a confirmed exchange listing.

    Nasdaq's unofficial JSON API is subject to rate limits and format changes.
    Each candidate requires independent exchange/SEC and ISIN verification.
    """
    now = now or datetime.now(timezone.utc)
    month = month or as_of[:7]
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
            datevalue = scrub(x.get("pricedDate") or x.get("expectedDate") or x.get("expectedPriceDate") or x.get("expected_price_date")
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
                       event_date=event_date, observed_at=now.isoformat(timespec="seconds"), event_types=["IPO_LISTING"], advertised_exchange=scrub(x.get("proposedExchange"), 90),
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


def sec_contact_configured(value):
    """Require a plausible declared contact; never synthesize or log it."""
    return (isinstance(value, str) and len(value) <= 200
            and value.isascii() and not any(ord(x) < 32 or ord(x) == 127 for x in value)
            and re.search(r"(?:^|\s)[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:$|\s)", value) is not None)


def sec_entries(raw):
    """Reject HTTP-200 error pages and invalid or undated filing links."""
    ns = "{http://www.w3.org/2005/Atom}"
    root = ET.fromstring(raw)
    if root.tag != ns + "feed":
        raise ValueError("SEC_ATOM_SCHEMA_GAP")
    rows = xml_entries(raw)
    for row in rows:
        u = urlparse(row["url"])
        if (u.scheme != "https" or u.netloc not in ("www.sec.gov", "sec.gov")
                or not u.path.startswith("/Archives/edgar/")
                or not row["published"] or not row["title"]):
            raise ValueError("SEC_FILING_PROVENANCE_GAP")
    return rows


def collect_events(as_of, *, reader=fetch_bytes, now=None, sec_user_agent=None):
    now = now or datetime.now(timezone.utc)
    result = base("events", as_of)
    ua = sec_user_agent if sec_user_agent is not None else os.getenv("SEC_USER_AGENT", "")
    for form in SEC_FORMS:
        params = urlencode({"action": "getcurrent", "type": form, "count": "100", "output": "atom"})
        url = SEC + "?" + params
        if not sec_contact_configured(ua):
            result["coverage"].append({"source": "SEC EDGAR " + form, "url": url,
                "status": "NOT_CONFIGURED", "reason": "SEC_USER_AGENT must contain verifiable operator contact email"})
            continue
        try:
            rows = recent_only(sec_entries(reader(url, user_agent=ua)), 30, now=now)[:MAX_ITEMS]
            count = 0
            for raw in rows:
                typ = "DA_VERIFICARE" if form in ("S-1", "F-1", "424B4") else "MATERIAL_FILING_REVIEW"
                s = signal(raw, "SEC EDGAR", typ, filing_form=form,
                           issuer_and_ticker_verified=False, listing_date_verified=False,
                           isin_verified=False, eligibility="RESEARCH_ONLY",
                           next_action="Verify issuer, filing, listing status, ticker/ISIN, material financials and downside from official records before any decision.")
                if s:
                    if typ == "DA_VERIFICARE":
                        s.update(verified_events.verify_filing(raw,form,reader,ua))
                    result["records"].append(s)
                    count += 1
            result["coverage"].append({"source": "SEC EDGAR " + form, "url": url, "status": "OK", "count": count})
        except Exception as e:
            # Exceptions may include request headers; the public manifest must not expose contact data.
            code = str(e) if isinstance(e, ValueError) and str(e) in ("SEC_ATOM_SCHEMA_GAP", "SEC_FILING_PROVENANCE_GAP") else type(e).__name__
            result["coverage"].append({"source": "SEC EDGAR " + form, "url": url,
                                       "status": "ERROR", "reason": code})
    # Second independent feed: Nasdaq IPO calendar; not a substitute for SEC filings.
    months = list(dict.fromkeys([as_of[:7], (now.date().replace(day=28)+timedelta(days=4)).strftime("%Y-%m")]))
    for month in months:
        nasdaq_url = "https://api.nasdaq.com/api/ipo/calendar?" + urlencode({"date": month})
        try:
            ipos, nasdaq_url = collect_nasdaq_ipo(as_of, reader=reader, now=now, month=month)
            result["records"].extend(ipos)
            result["coverage"].append({"source": "Nasdaq IPO calendar "+month, "url": nasdaq_url,
                                       "status": "OK", "count": len(ipos)})
        except Exception as e:
            result["coverage"].append({"source": "Nasdaq IPO calendar "+month, "url": nasdaq_url,
                                       "status": "ERROR", "reason": type(e).__name__})
    for name, url, parser in (("Euronext official press releases",event_sources.EURONEXT,event_sources.euronext),
                              ("JPX official listings",event_sources.JPX,event_sources.jpx),
                              ("NYSE IPO Center priced deals",event_sources.NYSE_IPO,event_sources.nyse_ipo),
                              ("Nasdaq data technical archive",event_sources.NASDAQ_ARCHIVE,event_sources.nasdaq_archive),
                              ("US official trading system changes",event_sources.US_SYSTEM_CHANGES,event_sources.us_system_changes)):
        try:
            raw_rows=parser(reader(url),now)
            count=0
            for raw in raw_rows:
                extra={k:v for k,v in raw.items() if k not in ("title","url","published","summary")}
                lead=signal(raw,name,"EXCHANGE_EVENT_LEAD",**extra,
                    observed_at=now.isoformat(),issuer_and_ticker_verified=False,
                    isin_verified=False,event_date_verified=False,price_verified=False,
                    listing_date_verified=False,source_verification_required=True,
                    next_action="Read exchange announcement and issuer filing; verify actual listing, economics and tradeability.")
                if lead:
                    lead["signal_id"]=hashlib.sha256((name+"|"+raw["title"]+"|"+str(raw.get("event_date"))).encode()).hexdigest()[:18]
                    result["records"].append(lead);count+=1
            result["coverage"].append(dict(source=name,url=url,status="OK",count=count))
        except Exception as exc:
            result["coverage"].append(dict(source=name,url=url,status="ERROR",reason=type(exc).__name__+": "+scrub(exc,80)))
    # Secondary fallback: calendar estimates and reported recent deals are
    # never exchange attestations. Keep primary-source errors visible.
    for name,url,recent in (("Stock Analysis upcoming IPOs",event_sources.US_IPO_SECONDARY,False),
                            ("Stock Analysis recent IPOs",event_sources.US_IPO_RECENT,True)):
        try:
            raw_rows=event_sources.secondary_ipo(reader(url),now,recent=recent)
            count=0
            for raw in raw_rows:
                extra={k:v for k,v in raw.items() if k not in ("title","url","published","summary")}
                lead=signal(raw,name,"IPO_CALENDAR_LEAD",**extra,
                    observed_at=now.isoformat(),issuer_and_ticker_verified=False,
                    isin_verified=False,event_date_verified=False,price_verified=False,
                    listing_date_verified=False,source_verification_required=True,
                    next_action="Verify issuer prospectus and actual exchange listing; secondary calendar date is not a confirmed event.")
                if lead:
                    lead["signal_id"]=hashlib.sha256((name+"|"+raw["title"]+"|"+raw["event_date"]).encode()).hexdigest()[:18]
                    result["records"].append(lead);count+=1
            result["coverage"].append(dict(source=name,url=url,status="OK",count=count))
        except Exception as exc:
            result["coverage"].append(dict(source=name,url=url,status="ERROR",reason=type(exc).__name__))
    # Exchange-published trader alerts remain separate from SEC filings and IPO calendar.
    for name,url in event_sources.NASDAQ_TRADER:
        try:
            raw=reader(url)
            root=ET.fromstring(raw)
            if root.tag not in ("rss","{http://www.w3.org/2005/Atom}feed"):
                raise ValueError("NASDAQ_ALERT_SCHEMA_GAP")
            count=0
            for row in recent_only(xml_entries(raw),14,now=now):
                u=urlparse(row.get("url") or "")
                if u.scheme!="https" or u.hostname not in ("www.nasdaqtrader.com","nasdaqtrader.com","classic.nasdaqtrader.com") or not row.get("published"):continue
                tags=event_sources.classify(row["title"])
                # Trading infrastructure announcements are not investment events.
                if tags==["UNCLASSIFIED"]:continue
                lead=signal(row,name,"EXCHANGE_EVENT_LEAD",source_origin="EXCHANGE",
                    event_types=tags,source_verification_required=True,
                    issuer_and_ticker_verified=False,isin_verified=False,
                    event_date_verified=False,listing_date_verified=False,price_verified=False,
                    next_action="Verify issuer-specific impact and the full official exchange notice.")
                if lead:result["records"].append(lead);count+=1
            result["coverage"].append(dict(source=name,url=url,status="OK" if count else "EMPTY",count=count))
        except Exception as exc:
            result["coverage"].append(dict(source=name,url=url,status="ERROR",reason=type(exc).__name__))
    # Broad event discovery independent of held names (SECONDARY news metadata).
    # These are questions for source verification, never confirmed corporate events.
    queries = (
        "(IPO OR initial public offering OR direct listing) (Nasdaq OR NYSE) when:7d",
        "earnings guidance profit warning when:7d",
        "merger OR acquisition OR spin-off when:7d",
        "FDA OR EMA approval clinical trial results when:7d",
        "major contract OR order award OR capital expenditure when:7d",
        "buyback OR dividend OR rights issue OR stock split when:7d",
        "bankruptcy OR restructuring OR delisting OR fraud when:7d",
        "product launch OR semiconductor breakthrough OR patent when:7d",
        "tariffs OR export restrictions OR sanctions listed companies when:7d",
        "(IPO OR new listing) (Tokyo OR Hong Kong OR London OR Euronext OR India) when:7d",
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
                    s["event_types"]=event_sources.classify(s["title"])
                    result["records"].append(s)
                    count += 1
            result["coverage"].append({"source": f"Event news RSS query {label}",
                                      "url": news_url, "status": "OK" if count else "EMPTY",
                                      "count": count})
        except Exception as e:
            result["coverage"].append({"source": f"Event news RSS query {label}",
                                      "url": news_url, "status": "ERROR",
                                      "reason": type(e).__name__ + ": " + scrub(e, 80)})
    # Reconcile dated official regression sources without treating historical IPOs as new.
    if "2026-12-04" <= as_of <= "2027-01-03":
        for day,acc,filename,form in verified_events.AUDIT:
            detail=verified_events.audit_sec(day,acc,filename,form,reader,ua if sec_contact_configured(ua) else "")
            detail=primary_review_cache.recover("sec:"+acc,as_of,detail)
            result["records"]=[r for r in result["records"] if r.get("accession")!=acc]
            detail.update(title="Quantinuum prospectus "+acc, url=detail["source_url"], source="SEC EDGAR",
                signal_id="sec:"+acc, historical_reference=(day!= "2026-12-04"), published=None, summary="")
            result["records"].insert(0,detail)
            result["coverage"].append(dict(source="SEC prospectus "+acc,url=detail["source_url"],
                status="OK" if detail["classification_status"]=="VERIFIED_PROSPECTUS" else "PARTIAL",count=1,classification_status=detail["classification_status"]))
    if "2026-12-03" <= as_of <= "2027-01-20":
        ant=verified_events.unresolved(ticker="ANT",source_url=verified_events.ANT_URL)
        attempts=[]
        for source in (verified_events.ANT_URL,verified_events.ANT_PDF,verified_events.ANT_IR,verified_events.ANT_WIRE,verified_events.ANT_WIRE_RSS):
            try:
                ant=verified_events.ant_event(reader(source),as_of,source_url=source)
                break
            except Exception as exc:
                ant["verification_gap"]=str(exc) if type(exc) is ValueError and str(exc).isupper() else type(exc).__name__
                attempts.append(dict(source=source,error=ant["verification_gap"],http_status=getattr(exc,"code",None)))
        if ant["kind"]=="DA_VERIFICARE":
            ant["verification_attempts"]=attempts
            ant=primary_review_cache.recover("index:ANT:NASDAQ-100:2026-12-21",as_of,ant)
        result["records"]=[r for r in result["records"] if not verified_events.ant_related(r)]
        ant.update(title="Anthropic Nasdaq-100 inclusion announcement",url=verified_events.ANT_URL,
            source="Nasdaq official announcement",signal_id="index:ANT:NASDAQ-100:2026-12-21",
            published=None,summary="")
        result["records"].insert(0,ant)
        result["coverage"].append(dict(source="Nasdaq official index announcement",url=verified_events.ANT_URL,
            status="OK" if ant.get("classification_status")=="VERIFIED_ANNOUNCEMENT" else "PARTIAL",count=1,classification_status=ant["classification_status"]))
    result["scope"]="BOUNDED_US_EURONEXT_JPX_PLUS_GLOBAL_SECONDARY_NEWS"
    result["global_market_complete"]=False
    for row in result["records"]:
        row.setdefault("event_types",event_sources.classify(row["title"]))
        row.setdefault("observed_at",now.isoformat(timespec="seconds"))
        row["investment_status"]="RESEARCH_ONLY"
        row["required_investment_checks"]=["issuer_ISIN_venue","event_date_and_stage","earnings_cashflow_impact","valuation_and_priced_in","counterthesis","liquidity_and_costs","adjusted_trend","risk"]
    return finish(result, cap=420)


def chart_bars(payload):
    """Use one price basis across the series; never mix adjusted and raw."""
    result = (payload.get("chart") or {}).get("result") or []
    if not result: raise ValueError("EMPTY_CHART")
    r = result[0]
    meta = dict(r.get("meta") or {})
    ts = r.get("timestamp") or []
    raw = ((r.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    adj = (r.get("indicators") or {}).get("adjclose") or []
    adjusted = (adj[0].get("adjclose") or []) if adj else []
    def good(p):return type(p) in (int,float) and math.isfinite(p) and 0<p<1e8
    raw_indices=[i for i in range(min(len(ts),len(raw))) if good(raw[i])]
    if not raw_indices:raise ValueError("EMPTY_VALID_CLOSES")
    use_adjusted=all(i<len(adjusted) and good(adjusted[i]) for i in raw_indices)
    meta["_series_basis"]="ADJUSTED_ALL" if use_adjusted else "RAW_ALL_UNVERIFIED"
    from zoneinfo import ZoneInfo
    tz=ZoneInfo(meta["exchangeTimezoneName"]) if meta.get("exchangeTimezoneName") else timezone.utc
    series={}
    for i in raw_indices:
        day=datetime.fromtimestamp(int(ts[i]),tz).date().isoformat()
        if day in series:raise ValueError("DUPLICATE_SESSION")
        series[day]=float(adjusted[i] if use_adjusted else raw[i])
    return meta,sorted(series.items())

def one_mover(symbol, *, reader=fetch_bytes, now=None):
    now=now or datetime.now(timezone.utc)
    last=None
    for host in ("query1.finance.yahoo.com","query2.finance.yahoo.com"):
        url="https://"+host+"/v8/finance/chart/"+quote(symbol,safe="")+"?interval=1d&range=6mo"
        try:
            meta,bars=chart_bars(json.loads(reader(url)))
            if meta.get("symbol","").upper()!=symbol.upper() or not meta.get("currency") or not meta.get("exchangeName"):
                raise ValueError("TICKER_IDENTITY_OR_CURRENCY_GAP")
            from zoneinfo import ZoneInfo
            tz=ZoneInfo(meta["exchangeTimezoneName"]) if meta.get("exchangeTimezoneName") else timezone.utc
            local_day=now.astimezone(tz).date().isoformat()
            if bars[-1][0]>local_day:raise ValueError("FUTURE_DATED_VENDOR_BAR")
            end=(meta.get("currentTradingPeriod") or {}).get("regular",{}).get("end")
            # Do not rank an unfinished session; lack of close metadata is not evidence.
            if bars[-1][0]==local_day and not (type(end) is int and
                datetime.fromtimestamp(end,tz).date().isoformat()==local_day and now.timestamp()>=end):
                bars=bars[:-1]
            if len(bars)<2:raise ValueError("SHORT_HISTORY_2_BAR_MINIMUM")
            if (now.astimezone(tz).date()-datetime.fromisoformat(bars[-1][0]).date()).days>4:
                raise ValueError("QUOTE_STALE_OVER_4D")
            closes=[v for _,v in bars]
            daily=[(b/a-1)*100 for a,b in zip(closes[:-1],closes[1:])]
            prior=daily[-21:-1]
            sigma=statistics.stdev(prior) if len(prior)==20 else None
            z=(daily[-1]-statistics.mean(prior))/sigma if sigma and sigma>0 else None
            def ret(n):return round((closes[-1]/closes[-n-1]-1)*100,3) if len(closes)>n else None
            review=abs(daily[-1])>40 or meta["_series_basis"]!="ADJUSTED_ALL"
            return dict(symbol=symbol,source="YAHOO_V8_UNOFFICIAL",source_url=url,
                venue=meta["exchangeName"],currency=meta["currency"],as_of_session=bars[-1][0],
                adj_or_raw_close=round(closes[-1],6),close_basis="ADJUSTED_IF_AVAILABLE_ELSE_RAW",
                series_basis=meta["_series_basis"],change_1d_pct=ret(1),change_5d_pct=ret(5),
                change_20d_pct=ret(20),change_60d_pct=ret(60),change_126d_pct=ret(126),
                prior_20d_daily_vol_pct=round(sigma,3) if sigma is not None else None,
                abnormal_move_z=round(z,2) if z is not None else None,
                split_or_corporate_action_review=review,bars=len(bars),
                short_history_review=len(bars)<21,session_certified=False,
                status="RESEARCH_ONLY_NO_ISIN_OR_BROKER_QUOTE")
        except Exception as exc:last=exc
    raise last

def collect_movers(as_of, symbols, *, reader=fetch_bytes, now=None):
    now=now or datetime.now(timezone.utc)
    result=base("movers",as_of)
    if not symbols or len(symbols)>160 or len(set(symbols))!=len(symbols):
        raise ValueError("UNIVERSE_MUST_BE_1_TO_160_UNIQUE_SYMBOLS")
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures={pool.submit(one_mover,symbol,reader=reader,now=now):symbol for symbol in symbols}
        successes=[];failures=[]
        for future in concurrent.futures.as_completed(futures):
            try:successes.append(future.result())
            except Exception as e:failures.append(dict(symbol=futures[future],error=type(e).__name__+": "+scrub(e,80)))
    # Same reference date per venue; don't rank older or ambiguous adjusted/raw rows.
    latest={}
    for r in successes:latest[r["venue"]]=max(latest.get(r["venue"],""),r["as_of_session"])
    eligible=[r for r in successes if r["as_of_session"]==latest[r["venue"]]
              and not r["split_or_corporate_action_review"]]
    review=[r for r in successes if r not in eligible]
    gainers=sorted((r for r in eligible if r["change_1d_pct"]>0),key=lambda r:(-r["change_1d_pct"],r["symbol"]))[:12]
    losers=sorted((r for r in eligible if r["change_1d_pct"]<0),key=lambda r:(r["change_1d_pct"],r["symbol"]))[:12]
    abnormal=sorted((r for r in eligible if r["abnormal_move_z"] is not None and abs(r["abnormal_move_z"])>=2),
                    key=lambda r:(-abs(r["abnormal_move_z"]),r["symbol"]))[:12]
    short=sorted((r for r in successes if r["short_history_review"]),key=lambda r:r["symbol"])
    unique={}
    for label,rows in (("GAINER",gainers),("LOSER",losers),("ABNORMAL",abnormal),("SHORT_HISTORY",short),("PRICE_BASIS_OR_SESSION_REVIEW",review)):
        for r in rows:
            rec=unique.setdefault(r["symbol"],dict(r,screen_tags=[]))
            rec["screen_tags"].append(label)
    result["records"]=list(unique.values())
    result.update(universe_size=len(symbols),valid_quotes=len(successes),rank_eligible_count=len(eligible),
        quote_review_count=len(review),short_history_count=len(short),failed_symbols=sorted(failures,key=lambda r:r["symbol"]),
        latest_vendor_session_by_venue=latest,global_market_complete=False)
    result["coverage"].append(dict(source="Yahoo unofficial chart (bounded global cross-sector watch universe)",
        status="OK" if not failures and not review else "PARTIAL",count=len(successes),attempted=len(symbols),
        rank_eligible=len(eligible)))
    return finish(result,cap=160)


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
        if mode == "etf_roles":
            from discovery.etf_roles import brief
            try:
                payload = json.loads(p.read_text(encoding="utf8"))
                if brief(payload, as_of)["status"] != "GAP" or (payload.get("status") == "GAP"
                        and payload.get("as_of") == as_of and payload.get("private_data_used") is False
                        and payload.get("trade_recommendations") is False and payload.get("records") == []):
                    result["instrument_alternatives"] = payload
            except (OSError, ValueError, TypeError, AttributeError):
                pass  # do not change the legacy three-channel contract
            continue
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
    p.add_argument("--mode", choices=("learning", "events", "movers", "etf_roles", "merge"), required=True)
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
    elif a.mode == "etf_roles":
        from discovery.etf_roles import collect
        output = collect(a.as_of)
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
