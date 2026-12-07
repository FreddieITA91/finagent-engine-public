"""Versioned primary-document evidence fallback; never a live retrieval claim.

Source facts are independent, dated primary-document reviews, not expected
test answers. When no eligible record is available, retain DA_VERIFICARE.
A reviewed announcement cannot certify that a future inclusion occurred.
"""
import json,hashlib
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit
from discovery import verified_events as v

PATH=Path(__file__).with_name("primary_review_cache.json")
def recover(event_key,as_of,failed,*,path=PATH):
    if failed.get("kind")!="DA_VERIFICARE":return failed
    try:
        raw=Path(path).read_bytes()
        if len(raw)>100000:raise ValueError("CACHE_SIZE")
        packet=json.loads(raw)
        if packet["schema"]!="primary-reviewed-evidence-v1":raise ValueError("CACHE_SCHEMA")
        day=date.fromisoformat(as_of);reviewed=date.fromisoformat(packet["reviewed_on"])
        if reviewed>day:raise ValueError("FUTURE_REVIEW")
        matches=[x for x in packet["records"] if x["event_key"]==event_key]
        if len(matches)!=1:raise ValueError("CACHE_IDENTITY")
        row=matches[0];f=row["facts"];url=row["source_url"]
        if not date.fromisoformat(row["publication_date"])<=reviewed<=day<=date.fromisoformat(row["valid_until"]):
            raise ValueError("CACHE_DATE")
        if not row.get("source_locator") or not row.get("issuer") or not row.get("ticker"):raise ValueError("CACHE_PROVENANCE")
        common=dict(ticker=row["ticker"],issuer=row["issuer"],venue=row["venue"],publication_date=row["publication_date"],
            source_url=url,source_locator=row["source_locator"],source_reviewed_on=packet["reviewed_on"],
            evidence_cache_sha256=hashlib.sha256(raw).hexdigest(),
            classification_status="VERIFIED_PRIMARY_REVIEW_CACHE",source_retrieved_this_run=False,
            verification_mode="DATED_PRIMARY_SOURCE_REVIEW",live_verification_gap=failed.get("verification_gap","SOURCE_GAP"),
            live_verification_attempts=failed.get("verification_attempts",[]),
            source_verification_required=True,issuer_and_ticker_verified=True,
            listing_date_verified=False,isin_verified=False,trade_recommendations=False)
        if row["source_kind"]=="SEC_PROSPECTUS":
            cik,acc=v.identity(url)
            if (cik,acc)!=(row["cik"],row["accession"]) or event_key!="sec:"+acc or failed.get("accession")!=acc or failed.get("cik")!=cik:
                raise ValueError("CACHE_SEC_IDENTITY")
            if not (f["preliminary"] is True and f["registered_for_resale"] is True
                    and f["sellers_existing_stockholders"] is True and type(f["maximum_shares"]) is int
                    and f["maximum_shares"]>0 and type(f["issuer_sale_proceeds"]) is int
                    and f["issuer_sale_proceeds"]==0 and f["currency"]=="USD"
                    and f["sales_evidenced_by_document"] is False):raise ValueError("CACHE_SEC_FACTS")
            return dict(common,cik=cik,accession=acc,filing_form=row["filing_form"],kind="RESALE_REGISTRATION",
                event_types=["RESALE_REGISTRATION"],stage="PRELIMINARY",maximum_registered_shares=f["maximum_shares"],
                issuer_proceeds=0,issuer_proceeds_currency="USD",sale_proven=False,event_date=None)
        if row["source_kind"]=="INDEX_PROVIDER_ANNOUNCEMENT":
            u=urlsplit(url)
            if u.scheme!="https" or u.hostname not in ("ir.nasdaq.com","www.nasdaq.com"):
                raise ValueError("CACHE_INDEX_SOURCE")
            effective=date.fromisoformat(f["effective_date"])
            if event_key!="index:"+row["ticker"]+":"+f["index"]+":"+f["effective_date"] or failed.get("ticker")!=row["ticker"]:
                raise ValueError("CACHE_INDEX_IDENTITY")
            if not (f["announces_new_component"] is True and f["actual_inclusion_evidenced_by_document"] is False
                and f["implementation"]=="BEFORE_MARKET_OPEN" and effective>=date.fromisoformat(row["publication_date"])):
                raise ValueError("CACHE_INDEX_FACTS")
            return dict(common,kind="INDEX_INCLUSION",event_types=["INDEX_INCLUSION"],index=f["index"],
                effective_date=f["effective_date"],event_date=f["effective_date"],
                stage="ANNOUNCED_PENDING" if day<effective else "EFFECTIVE_DATE_REACHED_UNVERIFIED",
                inclusion_completed=False)
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        pass
    return failed
