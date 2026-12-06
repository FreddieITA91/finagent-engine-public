"""Public ETFplus discovery by investment role, without candidate ISIN inputs."""
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

HOST = "https://www.borsaitaliana.it"
INDICES = HOST + "/borsa/etfplus/benchmark-indices/ETF/49.html?lang=it"
ROLE, SCHEMA = "GLOBAL_EQUITY_CORE", "etf-role-v1"
MAX_BENCHMARKS, MAX_PAGES, MAX_DETAILS = 12, 3, 32
ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
DETAIL = re.compile(r"/borsa/etf/scheda/([A-Z0-9]{12})-ETFP\.html")

def words(v):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", v.lower()).split())

def breadth(index):
    if not isinstance(index,str):return None
    n = words(index)
    if re.search(r"\b(esg|hedged|choice|select|dividend|climate|screened|small|quality|sri|ex|equal|capped|factor)\b", n):
        return None
    if n.startswith(("ftse global all cap", "msci all country world investable market", "msci acwi imi")):
        return "DEVELOPED_EMERGING_LARGE_MID_SMALL"
    if n.startswith(("ftse all world", "msci all country world", "msci acwi", "solactive gbs global markets large mid cap")):
        return "DEVELOPED_EMERGING_LARGE_MID"
    if n.startswith(("ftse developed world", "msci world index", "msci world ntr", "msci world usd")):
        return "DEVELOPED_LARGE_MID"
    return None

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def kid_url(url):
    if not isinstance(url,str):return False
    u=urlsplit(url)
    return (u.scheme=="https" and u.netloc=="www.borsaitaliana.it" and not u.query and not u.fragment
        and bool(re.fullmatch(r"/(?:CAETF/[\w-]+(?:KID|KIID)[\w-]*|etp-listing/[\w-]+-(?:KID|KIID)-[A-Za-z0-9_=-]+)\.pdf",u.path,re.I)))

def _request(url, pdf=False):
    u = urlsplit(url)
    if u.scheme != 'https' or u.netloc != 'www.borsaitaliana.it' or not (kid_url(url) if pdf else u.path.startswith('/borsa/etf')):
        raise ValueError("SOURCE_URL_REJECTED")
    req = Request(url, headers={"User-Agent": "FinAgent-public-research/1.0", "Accept": "application/pdf" if pdf else "text/html"})
    with build_opener(_NoRedirect()).open(req, timeout=7) as res:
        raw = res.read(1_500_001)
        if len(raw) > 1_500_000:
            raise ValueError("SOURCE_SIZE_LIMIT")
        return raw

def fetch(url):
    return _request(url).decode("utf-8", errors="replace")

def fetch_kid(url):
    raw=_request(url,pdf=True)
    if not raw.startswith(b"%PDF-"):
        raise ValueError("KID_NOT_PDF")
    return subprocess.run(["pdftotext","-layout","-","-"],input=raw,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,timeout=5,check=True).stdout.decode("utf-8",errors="replace")

def kid_cost(text,isin):
    if not re.search(r"\b"+re.escape(isin)+r"\b",text.split("\f",1)[0]):
        raise ValueError("KID_IDENTITY_GAP")
    line=r"(?:commissioni di gestione e altri(?: costi)?|management fees and other)\s+(\d{1,2}[.,]\d{1,4})\s*%"
    values={float(v.replace(",", ".")) for v in re.findall(line,text,re.I)}
    if len(values)!=1 or not 0<=next(iter(values))<5:
        raise ValueError("KID_COST_MISSING_OR_AMBIGUOUS")
    return next(iter(values))

class Html(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.options=[]; self.cells=[]; self.links=[]; self._option=None; self._cell=None
        self.feed(source)
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if tag=="option": self._option=(a.get("value",""), [])
        elif tag=="td": self._cell=[]
        elif tag=="a": self.links.append((a.get("href",""), a.get("title","")))
    def handle_endtag(self, tag):
        if tag=="option" and self._option is not None:
            v,t=self._option; self.options.append((v," ".join("".join(t).split()))); self._option=None
        elif tag=="td" and self._cell is not None:
            self.cells.append(" ".join("".join(self._cell).split())); self._cell=None
    def handle_data(self, data):
        if self._option is not None:self._option[1].append(data)
        if self._cell is not None:self._cell.append(data)

def eligible_title(title):
    t = words(title)
    return bool("ucits etf" in t
                and not re.search(r"\b(short|leveraged|inverse|hedged|active|swap|income)\b",t))

def listing(html):
    rows = {}
    next_page = False
    for url,title in Html(html).links:
        m=DETAIL.fullmatch(urlsplit(url).path) if url.startswith("/borsa/etf/scheda/") else None
        if m and ISIN.fullmatch(m[1]):
            name=re.sub(r"^Accedi alla scheda strumento\s*", "", title).strip()
            rows[m[1]]=name[:240]
        if title=="Successiva" and "/borsa/etf/search.html?" in url:
            next_page=True
    return rows,next_page

def quote(source, isin):
    h=Html(source)
    fields=dict(zip(h.cells,h.cells[1:]))
    if fields.get("Codice Isin")!=isin or fields.get("Tipo strumento")!="ETF":
        raise ValueError("DETAIL_IDENTITY_MISMATCH")
    symbol,issuer=fields["Codice Alfanumerico"],fields["Emittente"]
    if not re.fullmatch(r"[A-Z0-9.\-]{1,16}",symbol) or not 1<=len(issuer)<=150:
        raise ValueError("DETAIL_METADATA_MISSING")
    fee=re.fullmatch(r"(\d{1,2}[,.]\d{1,4})\s*%",fields.get("Commissioni totali annue",""))
    px=re.fullmatch(r"([\d.,]+)\s*-\s*(\d{2}/\d{2}/\d{2})\s+\d{2}[.:]\d{2}[.:]\d{2}",fields.get("Prezzo di riferimento",""))
    docs=[]
    for href,_ in h.links:
        if kid_url(href):
            docs.append(href)
    return dict(symbol=symbol,issuer=issuer,listing_currency="EUR",
        fund_currency=fields.get("Valuta di Denominazione"),
        distributions=words(fields.get("Dividendi","")),
        exchange_annual_charge_pct=float(fee[1].replace(",",".")) if fee else None,
        charge_status="EXCHANGE_VALUE_CHECK_LATEST_ISSUER_KID" if fee else "CHARGE_NOT_FOUND",
        reference_close_eur=float(px[1].replace(".","").replace(",",".")) if px else None,
        reference_close_date=datetime.strptime(px[2],"%d/%m/%y").date().isoformat() if px else None,
        kid_urls=sorted(set(docs))[:3])

def catalog_url(idx,page):
    return HOST+"/borsa/etf/search.html?"+urlencode(dict(comparto="ETF",idBenchmarkStyle=4,idBenchmark=49,
        indexBenchmark=idx,sectorization="",lang="it",page=page))

def collect(as_of, *, reader=fetch, kid_reader=fetch_kid, concurrent=True):
    cut=date.fromisoformat(as_of)
    out=dict(schema=SCHEMA,role=ROLE,as_of=as_of,generated_utc=datetime.now(timezone.utc).isoformat(),
        private_data_used=False,trade_recommendations=False,records=[],coverage=[],
        scope="BORSA_ITALIANA_ETFPLUS_BROAD_GLOBAL_EQUITY_ACCUMULATING_ONLY",
        switch_costs_status="BROKER_SPREAD_TAX_AND_PAC_NOT_VERIFIED")
    stopped=False
    deadline=time.monotonic()+35
    def note_stop():
        nonlocal stopped
        stopped=True
    def get(url):
        nonlocal stopped
        if stopped or time.monotonic()>deadline: raise ValueError("SOURCE_STOPPED_OR_DEADLINE")
        try:return reader(url)
        except Exception as e:
            if getattr(e,'code',None) in (403,429):stopped=True
            raise
    def reason(e):
        return str(e) if isinstance(e, ValueError) and re.fullmatch(r"[A-Z_]{4,60}",str(e)) else type(e).__name__
    def coverage(source,status,**kw):
        out["coverage"].append(dict(source=source,status=status,**kw))
    try:
        labels=Html(get(INDICES)).options
        choices=[(n,t,breadth(t)) for n,t in labels if n.isdecimal() and breadth(t)]
        if not choices:raise ValueError("NO_BROAD_GLOBAL_BENCHMARKS")
        coverage(INDICES,"OK",count=len(choices))
    except Exception as e:
        coverage(INDICES,"ERROR",reason=reason(e))
        choices=[]
    if len(choices)>MAX_BENCHMARKS:
        coverage("benchmark_bound","PARTIAL",count=len(choices))
    # Broadest first so the candidate budget cannot be consumed by developed-only peers.
    choices.sort(key=lambda x:(0 if x[2].endswith("SMALL") else 1 if x[2].startswith("DEVELOPED_EMERGING") else 2,x[1].lower()))
    def group(group_spec):
        idx,name,size=group_spec; found={}; audits=[]
        for page in range(1,MAX_PAGES+1):
            url=catalog_url(idx,page)
            try:
                rows,more=listing(get(url))
                if not rows or rows.keys()<=found.keys():raise ValueError("EMPTY_OR_REPEATED_CATALOG")
                found.update(rows)
                audits.append(dict(source=url,status="OK",count=len(rows),benchmark=name))
                if not more:break
            except Exception as e:
                audits.append(dict(source=url,status="ERROR",reason=reason(e),benchmark=name));break
        else:audits.append(dict(source=url,status="PARTIAL",reason="PAGE_LIMIT",benchmark=name))
        return group_spec,found,audits
    def run(fn,seq):
        if not concurrent:return list(map(fn,seq))
        with ThreadPoolExecutor(max_workers=3) as pool:return list(pool.map(fn,seq))
    hits={}
    for (idx,name,size),rows,audits in run(group,choices[:MAX_BENCHMARKS]):
        out["coverage"].extend(audits)
        for i,title in sorted(rows.items()):
            if eligible_title(title):hits.setdefault(i,(i,title,idx,name,size))
    if len(hits)>MAX_DETAILS:coverage("detail_bound","PARTIAL",count=len(hits))
    def detail(row):
        i,title,idx,name,size=row
        url=HOST+f"/borsa/etf/scheda/{i}-ETFP.html?lang=it"
        try:
            q=quote(get(url),i)
            distribution=q.pop("distributions")
            if distribution in {"distributed","distributing","distribuzione","distribuiti","semiannual","quaterly","quarterly","annual","monthly"}:
                return None,dict(source=url,status="OK",excluded="DISTRIBUTING_CLASS")
            if distribution not in {"capitalized","capitalised","accumulating","accumulazione","capitalizzati"}:
                return None,dict(source=url,status="PARTIAL",reason="DISTRIBUTION_POLICY_UNVERIFIED")
            q["distribution_policy"]="ACCUMULATING_VERIFIED_EXCHANGE"
            # Do not backfill a future quote into a dated scan.
            if q['reference_close_date'] and date.fromisoformat(q['reference_close_date'])>cut:
                q.update(reference_close_eur=None,reference_close_date=None)
            q.update(kid_annual_charge_pct=None,kid_charge_source=None)
            if kid_reader and len(q['kid_urls'])==1 and not stopped and time.monotonic()<deadline:
                kid=q['kid_urls'][0]
                try:
                    ocf=kid_cost(kid_reader(kid),i)
                    q.update(kid_annual_charge_pct=ocf,kid_charge_source=kid,
                        charge_status="KID_EXCHANGE_CONFLICT" if q['exchange_annual_charge_pct'] not in (ocf,None) else "KID_DOCUMENTED")
                except Exception as e:
                    # Do not retry rate-limited sources; published exchange value remains unconfirmed.
                    if getattr(e,'code',None) in (403,429):
                        note_stop()
                    q.update(charge_status="KID_UNVERIFIED",kid_gap=type(e).__name__)
            return dict(isin=i,title=title,role=ROLE,breadth=size,benchmark=name,listing_url=url,
                record_status="RESEARCH_ONLY_NO_SWITCH",**q),dict(source=url,status="OK")
        except Exception as e:
            return None,dict(source=url,status="ERROR",reason=reason(e))
    for record,audit in run(detail,list(hits.values())[:MAX_DETAILS]):
        out["coverage"].append(audit)
        if record: out["records"].append(record)
    if not hits:coverage("role_candidates","EMPTY",count=0)
    out["records"].sort(key=lambda row:(row["breadth"],row["issuer"].casefold(),row["isin"]))
    out["n_records"]=len(out["records"])
    out["distributing_classes_excluded"]=sum(v.get("excluded")=="DISTRIBUTING_CLASS" for v in out["coverage"])
    out["kid_verified_count"]=sum(r["kid_annual_charge_pct"] is not None for r in out["records"])
    out["kid_exchange_conflict_count"]=sum(r["charge_status"]=="KID_EXCHANGE_CONFLICT" for r in out["records"])
    out["charge_validation_complete"]=out["n_records"]>0 and out["n_records"]==out["kid_verified_count"]
    out["status"]="COMPLETE_DECLARED" if out["records"] and all(a["status"]=="OK" for a in out["coverage"]) else "PARTIAL" if out["records"] else "GAP"
    return out

def brief(payload, collection):
    """Project only bounded, verified-shape public research fields. Legacy manifests stay valid."""
    gap=dict(status="GAP",role=ROLE,records=[],reason="ROLE_SCAN_MISSING_OR_INVALID",trade_recommendations=False)
    if not isinstance(payload,dict) or payload.get("schema")!=SCHEMA or payload.get("role")!=ROLE:
        return gap
    if (payload.get("as_of")!=collection or payload.get("private_data_used") is not False
            or payload.get("trade_recommendations") is not False
            or payload.get("status") not in {"COMPLETE_DECLARED","PARTIAL","GAP"}):
        return gap
    rows=payload.get("records")
    if not isinstance(rows,list) or len(rows)>MAX_DETAILS or payload.get("n_records")!=len(rows):
        return gap
    now=date.fromisoformat(collection)
    candidates=[];seen=set()
    for r in rows:
        if not isinstance(r,dict):return gap
        i=r.get("isin")
        if (not isinstance(i,str) or not ISIN.fullmatch(i) or i in seen or r.get("role")!=ROLE
                or r.get("record_status")!="RESEARCH_ONLY_NO_SWITCH"
                or r.get("listing_url")!=HOST+f"/borsa/etf/scheda/{i}-ETFP.html?lang=it"
                or breadth(r.get("benchmark")) is None
                or r.get("breadth")!=breadth(r.get("benchmark"))):
            return gap
        seen.add(i)
        if not all(isinstance(r.get(k),str) and 1<=len(r[k])<=240 for k in ("symbol","issuer","title","benchmark")):
            return gap
        cost=r.get("kid_annual_charge_pct")
        if cost is not None and (type(cost) not in (int,float) or not 0<=cost<5):return gap
        kid=r.get("kid_charge_source")
        if cost is not None and not kid_url(kid):
            return gap
        close=r.get("reference_close_date")
        try:
            if close is not None and date.fromisoformat(close)>now:return gap
        except (TypeError,ValueError):return gap
        fields=("isin","title","symbol","issuer","breadth","benchmark","listing_url","record_status",
                "kid_annual_charge_pct","kid_charge_source","exchange_annual_charge_pct",
                "charge_status","reference_close_eur","reference_close_date","distribution_policy")
        candidates.append({k:r.get(k) for k in fields})
    sources=payload.get("coverage",[])
    if not isinstance(sources,list) or len(sources)>100 or any(not isinstance(s,dict) for s in sources):
        return gap
    return dict(status=payload["status"],role=ROLE,records=candidates,
        n_records=len(candidates),scope=payload.get("scope"),
        source_gaps=[{"source":s.get("source"),"status":s.get("status")} for s in sources if s.get("status")!="OK"],
        charge_validation_complete=payload.get("charge_validation_complete") is True,
        switch_costs_status="BROKER_SPREAD_TAX_AND_PAC_NOT_VERIFIED",trade_recommendations=False)
