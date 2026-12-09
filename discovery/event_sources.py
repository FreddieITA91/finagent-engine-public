"""Bounded official exchange event leads and classification, not investment advice."""
import json
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

EURONEXT = "https://www.euronext.com/en/about/media-centre/euronext-press-releases"
JPX = "https://www.jpx.co.jp/english/listing/stocks/new/index.html"
TOPICS = {
    "IPO_LISTING": r"\b(?:ipo|initial public offering|lists on|listing|admission|debut)\b",
    "M_AND_A": r"\b(?:merger|acquisition|takeover|spin.off|divestiture)\b",
    "EARNINGS_GUIDANCE": r"\b(?:earnings|guidance|profit warning|results|forecast)\b",
    "REGULATORY_CLINICAL": r"\b(?:fda|ema|approval|clinical trial|phase [123]|regulatory)\b",
    "CONTRACT_CAPEX": r"\b(?:contract|order|award|capex|factory|investment)\b",
    "CAPITAL_ACTION": r"\b(?:buyback|repurchase|dividend|rights issue|capital raise|split)\b",
    "DISTRESS": r"\b(?:bankruptcy|restructuring|default|delisting|layoffs|fraud)\b",
    "PRODUCT_TECH": r"\b(?:launch|product|patent|breakthrough|chip|drug)\b",
    "MACRO_POLICY": r"\b(?:tariff|sanction|subsidy|export control|interest rate)\b",
}

def classify(title):
    if re.search(r"\b(?:index|nasdaq[\s-]*100|s&p\s*500)\b",title,re.I) and re.search(r"\b(?:join|inclusion|addition|reconstitution|added|entry)\w*\b",title,re.I):
        return ["INDEX_INCLUSION"]
    tags = [k for k, pattern in TOPICS.items() if re.search(pattern, title, re.I)]
    return tags or ["UNCLASSIFIED"]

class Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows=[]; self.row=None; self.cell=None
    def handle_starttag(self, tag, attrs):
        if tag=="tr": self.row=[]
        elif tag in ("td","th") and self.row is not None: self.cell=[[],[]]
        elif tag=="a" and self.cell is not None:
            href=dict(attrs).get("href")
            if href:self.cell[1].append(href)
        elif tag=="br" and self.cell is not None:self.cell[0].append(" ")
    def handle_data(self, data):
        if self.cell is not None:self.cell[0].append(data)
    def handle_endtag(self, tag):
        if tag in ("td","th") and self.cell is not None and self.row is not None:
            self.row.append((" ".join(" ".join(self.cell[0]).split()), self.cell[1]))
            self.cell=None
        elif tag=="tr" and self.row is not None:
            self.rows.append(self.row);self.row=None;self.cell=None

def table_rows(raw):
    p=Tables();p.feed(raw.decode("utf-8"));p.close()
    return p.rows

def euronext(raw, now):
    rows=table_rows(raw); header=False; output=[]; parsed=0
    for row in rows:
        if len(row)>=2 and row[0][0].lower()=="released" and row[1][0].lower()=="title":
            header=True;continue
        if not header or len(row)<2:continue
        try: day=datetime.strptime(row[0][0],"%d/%m/%Y").date()
        except ValueError:continue
        parsed+=1
        if not 0<=(now.date()-day).days<=30:continue
        title,links=row[1]
        if not links or not title:continue
        url=urljoin(EURONEXT,links[0])
        if urlsplit(url).scheme!="https" or urlsplit(url).hostname!="www.euronext.com":continue
        output.append(dict(title=title,url=url,published=None,summary="",
                           publication_date=day.isoformat(),event_date=None,
                           event_types=classify(title),source_origin="EXCHANGE"))
    if not header or not parsed:raise ValueError("EURONEXT_TABLE_SCHEMA_GAP")
    return output

def jpx(raw, now):
    rows=table_rows(raw); header=False; output=[];parsed=0
    date_re=r"([A-Za-z]{3,9}\.?\s*\d{1,2},\s*\d{4})"
    def date_value(s):
        for fmt in ("%b %d, %Y","%B %d, %Y"):
            try:return datetime.strptime(s.replace(".",""),fmt).date()
            except ValueError:pass
        raise ValueError("JPX_DATE_GAP")
    for row in rows:
        if len(row)>=3 and "Listing" in row[0][0] and "Issue Name" in row[1][0] and "Code" in row[2][0]:
            header=True;continue
        if not header or len(row)<3:continue
        matches=re.findall(date_re,row[0][0])
        code=row[2][0].strip()
        if len(matches)<2 or not re.fullmatch(r"[0-9][0-9A-Z]{3}",code):continue
        try: listing,approval=map(date_value,matches[:2])
        except ValueError:continue
        parsed+=1
        if approval>now.date() or not -30<=(listing-now.date()).days<=65:continue
        name=row[1][0]
        if not name:continue
        output.append(dict(title="JPX listing calendar: "+name+" ("+code+")",
            url=JPX,published=None,summary="",publication_date=approval.isoformat(),
            event_date=listing.isoformat(),issuer=name,proposed_ticker=code,
            event_types=["IPO_LISTING"],source_origin="EXCHANGE"))
    if not header or not parsed:raise ValueError("JPX_TABLE_SCHEMA_GAP")
    return output

# Official public exchange feeds (published by Nasdaq Trader and NYSE).
NASDAQ_TRADER = (
    ("Nasdaq equity trader alerts","https://www.nasdaqtrader.com/rss.aspx?categorylist=2&feed=currentheadlines"),
    ("Nasdaq regulatory alerts","https://www.nasdaqtrader.com/rss.aspx?categorylist=6&feed=currentheadlines"),
    ("Nasdaq data technical alerts","https://www.nasdaqtrader.com/rss.aspx?categorylist=48&feed=currentheadlines"),
)
NYSE_IPO = "https://www.nyse.com/ipo-center/recent-ipo"
# Since late 2026 the IPO Center page ships an empty table and loads its rows from
# this JSON endpoint (S&P Global data). It lists priced (P) and expected (E) deals
# for all US exchanges, not only NYSE.
NYSE_IPO_API = "https://www.nyse.com/api/ipo-center/calendar"
_EPOCH_SENTINEL_MS = 0   # NYSE uses year-0001 (negative) timestamps for "no date"

def nasdaqtrader_https(url):
    """Nasdaq Trader publishes its own links as http://; upgrade only that host."""
    return re.sub(r"^http://((?:www\.|classic\.)?nasdaqtrader\.com/)", r"https://\1", url or "", flags=re.I)

def _ms_date(value):
    if not isinstance(value, (int, float)) or value <= _EPOCH_SENTINEL_MS:
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date()

def nyse_ipo_calendar(raw, now):
    """Priced and expected US deals from the NYSE IPO Center JSON feed.

    An empty calendar is a valid answer (no deals this period) only when the feed is
    well-formed and freshly updated; a stale or malformed feed stays a gap.
    """
    data = json.loads(raw)
    rows = data.get("calendarList") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("NYSE_IPO_JSON_SCHEMA_GAP")
    updated = data.get("lastUpdated")
    if not isinstance(updated, (int, float)):
        raise ValueError("NYSE_IPO_JSON_SCHEMA_GAP")
    age = now - datetime.fromtimestamp(updated / 1000, tz=timezone.utc)
    if not -timedelta(hours=6) <= age <= timedelta(days=5):
        raise ValueError("NYSE_IPO_STALE_OR_FUTURE")
    out = []
    for x in rows:
        if not isinstance(x, dict):
            raise ValueError("NYSE_IPO_JSON_ROW_GAP")
        name = " ".join(str(x.get("issuer_nm") or "").split())
        ticker = str(x.get("symbol") or "").strip()
        flag = str(x.get("deal_status_flg") or "").strip().upper()
        if not name or not re.fullmatch(r"[A-Za-z0-9.\-]{1,20}", ticker):
            continue
        if _ms_date(x.get("withdrawn_postponed_dt")):
            continue
        exchange = " ".join(str(x.get("custom_group_exchange_nm") or "").split()) or None
        if flag == "P":
            day = _ms_date(x.get("price_dt"))
            if not day or not 0 <= (now.date() - day).days <= 30:
                continue
            title, stage = "NYSE IPO Center priced deal: ", "PRICED_DEAL"
        elif flag == "E":
            m = re.search(r"(\d{1,2}/\d{1,2}/\d{4})", str(x.get("expected_dt_report") or ""))
            if not m:
                continue
            day = datetime.strptime(m.group(1), "%m/%d/%Y").date()
            if not -7 <= (day - now.date()).days <= 65:
                continue
            title, stage = "NYSE IPO Center expected deal: ", "EXPECTED_WEEK_UNVERIFIED"
        else:
            continue
        out.append(dict(title=title + name + " (" + ticker + ")",
            url=NYSE_IPO, published=None, summary="", event_date=day.isoformat(),
            publication_date=None, issuer=name, proposed_ticker=ticker,
            event_types=["IPO_LISTING"], source_origin="EXCHANGE",
            stage=stage, advertised_exchange=exchange,
            proposed_price_range_unverified=(str(x.get("current_file_price_range_usd") or "").strip() or None)))
    return out

def nyse_ipo(raw, now):
    """Priced deals only: price date is not an actual listing or publication time."""
    rows=table_rows(raw); header=False; parsed=0; out=[]
    for row in rows:
        cells=[x[0] for x in row]
        if len(cells)>=3 and cells[:3]==["Price Date","Issuer","Ticker"]:
            header=True;continue
        if not header or len(cells)<6:continue
        day=None
        for fmt in ("%m/%d/%Y","%Y-%m-%d","%b %d, %Y","%B %d, %Y","%m/%d/%y"):
            try:day=datetime.strptime(cells[0],fmt).date();break
            except ValueError:pass
        if day is None or day>now.date():continue
        parsed+=1
        if not 0<=(now.date()-day).days<=30:continue
        name,ticker=cells[1:3]
        if not name or not re.fullmatch(r"[A-Za-z0-9.\-]{1,20}",ticker):continue
        out.append(dict(title="NYSE IPO Center priced deal: "+name+" ("+ticker+")",
            url=NYSE_IPO,published=None,summary="",event_date=day.isoformat(),
            publication_date=None,issuer=name,proposed_ticker=ticker,
            event_types=["IPO_LISTING"],source_origin="EXCHANGE",
            stage="PRICED_DEAL",advertised_exchange=cells[5]))
    if not header or not parsed:raise ValueError("NYSE_IPO_TABLE_SCHEMA_GAP")
    if not out:raise ValueError("NYSE_IPO_NO_RECENT_DATED_ROWS")
    return out

NASDAQ_ARCHIVE = "https://www.nasdaqtrader.com/Trader.aspx?cat_id=48&id=archiveheadlines"

def nasdaq_archive(raw, now):
    """Official dated index, not the individual issuer announcement.

    Since 2026-12 the public page no longer contains the table (it is filled by a
    restricted RPC call), so the collector no longer queries it; the same category-48
    notices arrive through the official "Nasdaq data technical alerts" RSS feed.
    The parser is kept for saved copies of the table.
    """
    out=[]; dated=0
    for row in table_rows(raw):
        if len(row)<2:continue
        day=None
        for fmt in ("%b %d, %Y","%B %d, %Y","%m/%d/%Y","%Y-%m-%d"):
            try:day=datetime.strptime(row[0][0],fmt).date();break
            except ValueError:pass
        if not day or day>now.date():continue
        dated+=1
        if (now.date()-day).days>30:continue
        title=" ".join(cell[0] for cell in row[1:])
        if "IPO_LISTING" not in classify(title):continue
        for cell in row[1:]:
            for href in cell[1]:
                url=nasdaqtrader_https(urljoin(NASDAQ_ARCHIVE,href))
                u=urlsplit(url)
                if u.scheme=="https" and u.hostname in ("www.nasdaqtrader.com","nasdaqtrader.com") and u.path.lower().endswith("tradernews.aspx") and u.query.startswith("id="):
                    out.append(dict(title=title,url=url,published=None,summary="",
                        publication_date=day.isoformat(),event_date=None,
                        event_types=["IPO_LISTING"],source_origin="EXCHANGE"))
                    break
            else:continue
            break
    if not dated:raise ValueError("NASDAQ_ARCHIVE_SCHEMA_GAP")
    return out

# Official Nasdaq Trader cross-market trading system changes; not an IPO calendar.
US_SYSTEM_CHANGES = "https://www.nasdaqtrader.com/dynamic/SymDir/TradingSystemAddsDeletes.txt"

def us_system_changes(raw, now):
    from zoneinfo import ZoneInfo
    lines=raw.decode("utf-8-sig").splitlines()
    header=["Symbol","Company Name","NASDAQ Action","BX Action","PSX Action","Effective Date","Primary Listing Market"]
    if len(lines)<2 or lines[0].split("|")!=header:
        raise ValueError("US_SYSTEM_HEADER_GAP")
    footer=re.fullmatch(r"File Creation Time: (\d{8}\d{2}:\d{2})\|*",lines[-1].strip())
    if not footer:raise ValueError("US_SYSTEM_TIMESTAMP_GAP")
    stamp=datetime.strptime(footer.group(1),"%m%d%Y%H:%M").replace(tzinfo=ZoneInfo("America/New_York"))
    age=now-stamp
    if not -timedelta(minutes=5)<=age<=timedelta(days=4):
        raise ValueError("US_SYSTEM_STALE_OR_FUTURE")
    seen=set();out=[]
    for line in lines[1:-1]:
        fields=line.split("|")
        if len(fields)!=7:raise ValueError("US_SYSTEM_ROW_GAP")
        symbol,name,a,b,c,when,market=fields
        if not re.fullmatch(r"[A-Za-z0-9.=$+\-]{1,20}",symbol) or not name or not re.fullmatch(r"[A-Z]",market):
            raise ValueError("US_SYSTEM_IDENTITY_GAP")
        actions=[a,b,c]
        if any(x not in ("Add","Delete","") for x in actions) or not any(actions):
            raise ValueError("US_SYSTEM_ACTION_GAP")
        day=datetime.strptime(when,"%m/%d/%Y").date()
        if not -30<=(day-now.astimezone(ZoneInfo("America/New_York")).date()).days<=30:
            raise ValueError("US_SYSTEM_EFFECTIVE_DATE_GAP")
        key=(symbol,when,market,tuple(actions))
        if key in seen:raise ValueError("US_SYSTEM_DUPLICATE")
        seen.add(key)
        out.append(dict(title="US trading system change: "+symbol+" ("+name+") "+"/".join(actions),
            url=US_SYSTEM_CHANGES,published=None,summary="",issuer=name,proposed_ticker=symbol,
            event_date=day.isoformat(),publication_date=None,primary_listing_market_code=market,
            event_types=["TRADING_SYSTEM_CHANGE"],source_origin="EXCHANGE",
            stage="SYSTEM_CHANGE_NOT_IPO",system_actions=dict(NASDAQ=a,BX=b,PSX=c),
            source_file_created_at=stamp.isoformat()))
    return out

# Secondary public calendar; estimated dates, never confirmed listings.
US_IPO_SECONDARY = "https://stockanalysis.com/ipos/calendar/"
US_IPO_RECENT = "https://stockanalysis.com/ipos/"

def secondary_ipo(raw, now, *, recent=False):
    """Bounded public HTML table; an empty/unrecognized table stays a gap.

    Exception: the upcoming calendar renders no table at all when nothing is
    scheduled. If its embedded page data shows all three windows empty, that is a
    verified "no upcoming IPOs" answer, not a gap.
    """
    if not recent and b"<table" not in raw and all(
            re.search(rb"\b" + key + rb":\s*\[\s*\]", raw) for key in (b"thisWeekData", b"nextWeekData", b"laterData")):
        return []
    out=[]; seen=set(); header=False; parsed=0
    for row in table_rows(raw):
        cells=[c[0] for c in row]
        expected=["IPO Date","Symbol","Company Name","IPO Price" if recent else "Exchange"]
        if cells[:4]==expected:
            header=True
            continue
        if not header or len(cells)<4:
            continue
        try:
            day=datetime.strptime(cells[0],"%b %d, %Y").date()
        except ValueError:
            continue
        ticker,name=cells[1:3]
        if not re.fullmatch(r"[A-Za-z0-9.\-]{1,20}",ticker) or not name:
            raise ValueError("SECONDARY_IPO_ROW_GAP")
        parsed+=1
        delta=(day-now.date()).days
        if (recent and not -30<=delta<=0) or (not recent and not 0<=delta<=65):
            continue
        market=None if recent else cells[3]
        if not recent and not market:
            raise ValueError("SECONDARY_IPO_MARKET_GAP")
        key=(day,ticker,name)
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(title="US IPO secondary calendar: "+name+" ("+ticker+")",
            url=US_IPO_RECENT if recent else US_IPO_SECONDARY,published=None,summary="",
            publication_date=None,event_date=day.isoformat(),issuer=name,proposed_ticker=ticker,
            advertised_exchange=market,event_types=["IPO_LISTING"],source_origin="SECONDARY",
            stage="REPORTED_RECENT_UNVERIFIED" if recent else "EXPECTED_DATE_UNVERIFIED"))
    if not header or not parsed or not out:
        raise ValueError("SECONDARY_IPO_DATED_COVERAGE_GAP")
    return out
