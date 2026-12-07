"""Public acquisition availability audit. No private inputs, no stored market prices."""
import argparse,csv,hashlib,io,json,math,re
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from urllib.parse import quote,urlencode
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor

CONFIG=Path(__file__).resolve().parents[1]/"config/public_market_universe.json"
ROOT="https://live.euronext.com/en/pd_es/data/"
SOURCES=tuple((ROOT+kind+"/download?mics="+mic+"&initialLetter=&fe_type=csv&fe_decimal_separator=.&fe_date_format=d%2Fm%2FY",group) for kind,mic,group in (
    ("stocks","dm_all_stock","EQUITY"),("track","ETFP","ETP"),("track","XPAR","ETP"),("track","XAMS","ETP")))
def canonical(x):return json.dumps(x,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def digest(x):return hashlib.sha256(canonical(x)).hexdigest()
def valid_isin(s):
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]",s):return False
    digits="".join(str(ord(c)-55) if c.isalpha() else c for c in s)
    return sum((n*2//10+n*2%10) if i%2 else n for i,n in enumerate(map(int,reversed(digits))))%10==0
def read(url,cap=6_000_000):
    accept="text/csv,application/octet-stream;q=0.9,*/*;q=0.5" if url.startswith(ROOT) else "application/json"
    req=Request(url,headers={"User-Agent":"Mozilla/5.0 FinAgent public availability audit","Accept":accept})
    with urlopen(req,timeout=12) as res:
        raw=res.read(cap+1)
        if res.status!=200 or len(raw)>cap:raise ValueError("HTTP_OR_SIZE_GAP")
    return raw
def registry(cfg,reader=read):
    by={};conflicts=set();sources=[]
    for url,group in SOURCES:
        try:
            raw=reader(url);rows=list(csv.reader(io.StringIO(raw.decode("utf-8-sig")),delimiter=";",strict=True))
            if len(rows)<5 or rows[0][:5]!=["Name","ISIN","Symbol","Market","Currency"]:raise ValueError("DIRECTORY_SCHEMA_GAP")
            n=0
            for row in rows[4:]:
                if len(row)<5:continue
                _,isin,symbol,label,currency=(x.strip() for x in row[:5])
                mic=cfg.get("market_aliases",{}).get(group,{}).get(label,label)
                if mic not in cfg["markets"] or currency!="EUR" or not valid_isin(isin):continue
                suffix,venue,tz=cfg["markets"][mic];ticker=symbol+suffix
                if ticker not in cfg["symbols"]:continue
                entry=dict(isin=isin,mic=mic,currency=currency,symbol=ticker,venue=venue,timezone=tz)
                if ticker in by and by[ticker]!=entry:conflicts.add(ticker)
                else:by[ticker]=entry
                n+=1
            sources.append(dict(url=url,status="OK" if n else "NO_MATCHING_LISTINGS",matches=n,sha256=hashlib.sha256(raw).hexdigest()))
        except Exception as e:sources.append(dict(url=url,status="DIRECTORY_GAP",reason=type(e).__name__,http_status=getattr(e,"code",None)))
    for s in conflicts:by.pop(s,None)
    return by,sources
def epoch(d):return int(datetime(d.year,d.month,d.day,tzinfo=timezone.utc).timestamp())
def vendor(symbol,start,stop,reader=read):
    q=urlencode(dict(period1=epoch(start),period2=epoch(stop),interval="1d",events="div,splits"))
    for host in ("query1.finance.yahoo.com","query2.finance.yahoo.com"):
        url="https://"+host+"/v8/finance/chart/"+quote(symbol,safe="")+"?"+q
        try:
            raw=reader(url);obj=json.loads(raw);rows=obj["chart"]["result"]
            if len(rows)!=1:raise ValueError("CHART_SCHEMA_GAP")
            return rows[0],hashlib.sha256(raw).hexdigest()
        except HTTPError as e:
            if e.code==429:raise
            error=e
        except Exception as e:error=e
    raise error
def positive(v):return type(v) in (int,float) and math.isfinite(v) and 0<v<1e12
def inspect_chart(chart,entry,session):
    m=chart["meta"]
    if (m.get("symbol"),m.get("exchangeName"),m.get("currency"),m.get("exchangeTimezoneName"))!=(entry["symbol"],entry["venue"],entry["currency"],entry["timezone"]):
        raise ValueError("QUOTE_IDENTITY_GAP")
    ts=chart["timestamp"];ind=chart["indicators"];raw=ind["quote"][0]["close"]
    if len(ts)!=len(raw):raise ValueError("RAW_ARRAY_GAP")
    adj=(ind.get("adjclose") or [{}])[0].get("adjclose") or []
    aligned=len(adj)==len(ts);tz=ZoneInfo(entry["timezone"]);seen=set();exact_raw=False;exact_adj=False;n=0
    for j,t in enumerate(ts):
        if type(t) not in (int,float):raise ValueError("TIMESTAMP_GAP")
        d=datetime.fromtimestamp(t,timezone.utc).astimezone(tz).date().isoformat()
        if d>session:continue
        if d in seen:raise ValueError("DUPLICATE_SESSION")
        seen.add(d)
        if d==session:exact_raw=positive(raw[j])
        if aligned and positive(raw[j]) and positive(adj[j]):
            n+=1
            if d==session:exact_adj=True
    return dict(exact_raw=exact_raw,exact_adjusted=exact_adj and n>=2,adjusted_observations=n if aligned else 0)
def collect(cfg,session,*,reader=read):
    d=date.fromisoformat(session)
    if d>=datetime.now(timezone.utc).date() or d.weekday()>=5:raise ValueError("PRIOR_SESSION_REQUIRED")
    symbols=sorted(cfg["symbols"])
    if not symbols or len(symbols)!=len(set(symbols)) or len(symbols)>200:raise ValueError("UNIVERSE_GAP")
    start=d-timedelta(days=cfg["history_days"]);stop=d+timedelta(days=1)
    plan=[(s,start.isoformat(),stop.isoformat()) for s in symbols]
    by,sources=registry(cfg,reader);rows=[];attempted=[];stopped=False
    def one(s):
        entry=by.get(s)
        row=dict(symbol=s,session=session,identity=entry,exact_raw=False,exact_adjusted=False,adjusted_observations=0)
        try:
            chart,h=vendor(s,start,stop,reader)
            row["source_sha256"]=h
            if entry is None:row["status"]="PUBLIC_LISTING_IDENTITY_GAP";return row
            row.update(inspect_chart(chart,entry,session));row["status"]="ACQUIRED" if row["exact_raw"] and row["exact_adjusted"] else "PARTIAL"
        except Exception as e:
            row.update(status="PROVIDER_GAP",reason=type(e).__name__,http_status=getattr(e,"code",None))
        return row
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i in range(0,len(symbols),6):
            batch=symbols[i:i+6]
            if stopped:
                rows.extend(dict(symbol=s,session=session,identity=by.get(s),exact_raw=False,exact_adjusted=False,adjusted_observations=0,status="PROVIDER_STOP") for s in batch)
                continue
            attempted.extend(batch);part=list(pool.map(one,batch));rows.extend(part)
            if any(r.get("http_status")==429 for r in part):stopped=True
    return dict(schema="public-price-availability-v1",generated_utc=datetime.now(timezone.utc).isoformat(),
        session=session,universe_version=cfg["version"],universe_sha256=digest(cfg),
        request_plan_sha256=digest(plan),attempted_symbols_sha256=digest(attempted),
        configured_symbols=len(symbols),mapped_listings=len(by),attempted_count=len(attempted),
        exact_raw_count=sum(r["exact_raw"] for r in rows),exact_adjusted_count=sum(r["exact_adjusted"] for r in rows),
        directory_sources=sources,rows=rows,private_data_used=False,prices_published=False,
        historical_prices_published=False,trade_recommendations=False,provider_stop=stopped)
def main():
    p=argparse.ArgumentParser();p.add_argument("--session");p.add_argument("--out",required=True);a=p.parse_args()
    d=datetime.now(ZoneInfo("Europe/Rome")).date()-timedelta(days=1)
    while d.weekday()>=5:d-=timedelta(days=1)
    cfg=json.loads(CONFIG.read_text());report=collect(cfg,a.session or d.isoformat())
    dest=Path(a.out);dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_text(json.dumps(report,indent=2,sort_keys=True,allow_nan=False)+"\n")
    print(json.dumps({k:report[k] for k in ("session","configured_symbols","mapped_listings","attempted_count","exact_raw_count","exact_adjusted_count","provider_stop")},sort_keys=True))
if __name__=="__main__":main()
