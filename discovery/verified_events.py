"""Primary-source event verification. A filing form is not an event type."""
import hashlib
import re
import unicodedata
import subprocess
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin

SEC_ROOT="https://www.sec.gov"
ANT_URL="https://www.nasdaq.com/press-release/anthropic-pbc-join-nasdaq-100-indexr-inclusion-coincide-annual-december"
# Public, reproducible audit sources; never derived from private holdings.
QNT_CIK="0002110105"
AUDIT=(
 ("2026-12-04","0001628280-26-077513","qnt-20261204.htm","S-1"),
 ("2026-06-01","0001628280-26-039286","quantinuum-sx1a2.htm","S-1/A"),
)
ANT_IR="https://ir.nasdaq.com/news-releases/news-release-details/anthropic-pbc-join-nasdaq-100-indexr-inclusion-coincide-annual"
ANT_PDF="https://ir.nasdaq.com/node/111401/pdf"
ANT_WIRE="https://www.globenewswire.com/news-release/2026/12/04/3415341/6948/en/anthropic-pbc-to-join-the-nasdaq-100-index-inclusion-to-coincide-with-annual-december-reconstitution.html"
ANT_WIRE_RSS="https://rss.globenewswire.com/fr/news-release/2026/12/04/3415341/6948/en/anthropic-pbc-to-join-the-nasdaq-100-index-inclusion-to-coincide-with-annual-december-reconstitution.html"
class Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]; self.skip=0; self.links=[]
    def handle_starttag(self,tag,attrs):
        if tag in ("script","style"):self.skip+=1
        if tag=="a":
            href=dict(attrs).get("href")
            if href:self.links.append(href)
        if tag in ("p","div","tr","br","td","h1","h2"):self.parts.append(" ")
    def handle_endtag(self,tag):
        if tag in ("script","style") and self.skip:self.skip-=1
        if tag in ("p","div","tr","td","h1","h2"):self.parts.append(" ")
    def handle_data(self,data):
        if not self.skip:self.parts.append(data)
def document(raw):
    if not isinstance(raw,bytes) or not 0<len(raw)<=12_000_000:raise ValueError("DOCUMENT_GAP")
    p=Document();p.feed(raw.decode("utf-8",errors="replace"));p.close()
    return p,re.sub(r"\s+"," ",unicodedata.normalize("NFKC","".join(p.parts)).replace("\u00ad","").replace("\u200b","")).strip()
def identity(url):
    u=urlsplit(url)
    m=re.fullmatch(r"/Archives/edgar/data/(\d+)/(\d{18})/[^/]+",u.path)
    if u.scheme!="https" or u.netloc not in ("www.sec.gov","sec.gov") or not m:raise ValueError("SEC_IDENTITY_GAP")
    n=m[2];return m[1].zfill(10),n[:10]+"-"+n[10:12]+"-"+n[12:]
def classify_prospectus(raw,*,cik,accession,ticker,issuer,venue,url,filing_form,publication_date):
    actual_cik,actual_accession=identity(url)
    if (actual_cik,actual_accession)!=(cik,accession):raise ValueError("SEC_IDENTITY_GAP")
    _,text=document(raw)
    # Cover rather than risk factors: old IPOs often recur in the body.
    cover=text[:35000].lower()
    if issuer.lower() not in cover or not re.search(r"\b"+re.escape(ticker.lower())+r"\b",cover):
        raise ValueError("ISSUER_TICKER_GAP")
    # Limit classification to text around the preliminary/final cover.
    start=cover.find("subject to completion")
    if start>=0:cover=cover[start:start+16000]
    else:cover=cover[:16000]
    common=dict(cik=cik,accession=accession,ticker=ticker,issuer=issuer,venue=venue,
       filing_form=filing_form,publication_date=publication_date,event_date=None,
       issuer_and_ticker_verified=True,listing_date_verified=False,isin_verified=False,
       source_verification_required=False,classification_status="VERIFIED_PROSPECTUS",
       source_url=url,document_sha256=hashlib.sha256(raw).hexdigest(),
       sale_proven=False)
    # Normalize inline XBRL/layout punctuation while retaining digits.
    compact=re.sub(r"[^a-z0-9]","",cover)
    all_cover=re.sub(r"[^a-z0-9]","",text[:200000].lower())
    # Search a bounded, contiguous offering statement rather than accepting
    # a number from unrelated risk factors or an earlier IPO in the document.
    candidates=set()
    for m in re.finditer(r"thisprospectusrelatestotheresale.{0,240}?upto(\d+)shares",all_cover):
        window=all_cover[max(0,m.start()-2500):m.end()+3500]
        if "sellingstockholders" in window and re.search(r"(?:wewill|wewould|we)notreceive(?:any)?(?:of)?(?:the)?proceeds",window):
            candidates.add(int(m[1]))
    # An offering-summary table is additional evidence, not proof of a sale.
    if not candidates:
        for m in re.finditer(r"registeredforresaleby(?:the)?sellingstockholders(\d+)shares",all_cover):
            window=all_cover[m.start():m.end()+3500]
            if re.search(r"(?:wewill|wewould|we)notreceive(?:any)?(?:of)?(?:the)?proceeds",window):
                candidates.add(int(m[1]))
    if len(candidates)==1 and next(iter(candidates))>0:
        return dict(common,kind="RESALE_REGISTRATION",event_types=["RESALE_REGISTRATION"],
                    stage="PRELIMINARY" if "subjecttocompletion" in all_cover or "preliminaryprospectus" in all_cover else "REGISTRATION",
                    maximum_registered_shares=next(iter(candidates)),issuer_proceeds=0,issuer_proceeds_currency="USD")
    if len(candidates)>1:raise ValueError("RESALE_CAP_CONFLICT")
    if re.search(r"\bthis is the initial public offering\b",cover) and re.search(r"no public market",cover):
        return dict(common,kind="IPO_PROSPECTUS_FILING",event_types=["IPO_PROSPECTUS_FILING"],
                    stage="PRELIMINARY" if start>=0 else "PROSPECTUS")
    raise ValueError("OFFERING_TYPE_UNVERIFIED")
def unresolved(**fields):
    return dict(fields,kind="DA_VERIFICARE",event_types=["DA_VERIFICARE"],
        classification_status="DA_VERIFICARE",source_verification_required=True,
        issuer_and_ticker_verified=False,listing_date_verified=False,isin_verified=False,sale_proven=False)
def audit_sec(day,accession,filename,form,reader,ua):
    url=SEC_ROOT+"/Archives/edgar/data/2110105/"+accession.replace("-","")+"/"+filename
    try:
        if not ua:raise ValueError("SEC_CONTACT_GAP")
        return classify_prospectus(reader(url,user_agent=ua),cik=QNT_CIK,accession=accession,
           ticker="QNT",issuer="Quantinuum Inc.",venue="Nasdaq",url=url,
           filing_form=form,publication_date=day)
    except Exception as exc:
        return unresolved(cik=QNT_CIK,accession=accession,ticker="QNT",issuer="Quantinuum Inc.",
                          filing_form=form,publication_date=day,source_url=url,verification_gap=str(exc) if type(exc) is ValueError and str(exc).isupper() else type(exc).__name__)
def verify_filing(raw,form,reader,ua):
    url=raw["url"]
    try:cik,accession=identity(url)
    except ValueError:return unresolved(filing_form=form,source_url=url)
    for day,acc,filename,actual_form in AUDIT:
        if cik==QNT_CIK and accession==acc:
            return audit_sec(day,acc,filename,actual_form,reader,ua)
    # SEC ticker/exchange reference is keyed by CIK, not by headline spelling.
    try:
        import json
        mapping=json.loads(reader(SEC_ROOT+"/files/company_tickers_exchange.json",user_agent=ua))
        fields=mapping["fields"]
        matches=[dict(zip(fields,x)) for x in mapping["data"] if str(x[fields.index("cik")]).zfill(10)==cik]
        if len(matches)!=1:raise ValueError("SEC_LISTING_AMBIGUOUS")
        info=matches[0]
        if not info.get("ticker") or not info.get("exchange"):raise ValueError("SEC_LISTING_GAP")
        parser,_=document(reader(url,user_agent=ua))
        for href in parser.links:
            target=urljoin(url,href)
            try:
                if identity(target)!=(cik,accession):continue
            except ValueError:continue
            name=urlsplit(target).path.rsplit("/",1)[-1].lower()
            if not name.endswith((".htm",".html")) or "index" in name or name.startswith("ex"):continue
            return classify_prospectus(reader(target,user_agent=ua),cik=cik,accession=accession,
                ticker=info["ticker"],issuer=info["name"],venue=info["exchange"],url=target,
                filing_form=form,publication_date=raw["published"][:10])
    except Exception:pass
    return unresolved(cik=cik,accession=accession,filing_form=form,source_url=url)
def ant_event(raw,as_of,source_url=ANT_URL):
    if raw.startswith(b"%PDF-"):
        text=subprocess.run(["pdftotext","-","-"],input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=10,check=True).stdout.decode("utf-8",errors="strict")
    else:
        _,text=document(raw)
    lower=re.sub(r"\s+"," ",unicodedata.normalize("NFKC",text)).lower()
    if not all(re.search(p,lower) for p in (r"anthropic,\s*pbc",r"nasdaq\s*:\s*ant\b",
        r"nasdaq\s*[-–]\s*100\s+index",r"dec(?:ember|\.)\s*0?3,\s*2026",
        r"effective prior to market open on monday,\s*december 21,\s*2026")):
        raise ValueError("INDEX_SOURCE_GAP")
    if source_url==ANT_WIRE_RSS and not re.search(r"nasdaq\s*\(\s*nasdaq\s*:\s*ndaq\s*\)\s*today announced",lower):
        raise ValueError("INDEX_PUBLISHER_GAP")
    return dict(kind="INDEX_INCLUSION",event_types=["INDEX_INCLUSION"],ticker="ANT",
        issuer="Anthropic, PBC",venue="Nasdaq",index="NASDAQ-100",publication_date="2026-12-03",
        effective_date="2026-12-21",event_date="2026-12-21",
        stage="ANNOUNCED_PENDING" if date.fromisoformat(as_of)<date(2026,12,21) else "EFFECTIVE_DATE_REACHED_UNVERIFIED",
        inclusion_completed=False,classification_status="VERIFIED_ANNOUNCEMENT",
        issuer_and_ticker_verified=True,listing_date_verified=False,isin_verified=False,
        source_url=source_url,document_sha256=hashlib.sha256(raw).hexdigest())
def ant_related(row):
    t=(row.get("title","")+" "+row.get("summary","")).lower()
    return ("anthropic" in t or re.search(r"\bant\b",t)) and bool(re.search(r"nasdaq[\s-]*100",t)) and bool(re.search(r"join|inclusion|add|reconstitut|component|entry|head[s]? for|set to|will become",t))
