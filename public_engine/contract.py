"""Strict validation for publishable, generic public market snapshots."""
from datetime import datetime,timezone
import hashlib
import json

FORBIDDEN={"account","account_id","portfolio","positions","holdings","cash","balance",
           "quantity","cost_basis","broker","client","email","token","secret",
           "api_key","authorization","cookie","private"}

def _scan(obj):
    if isinstance(obj,dict):
        for key,value in obj.items():
            if not isinstance(key,str) or key.lower() in FORBIDDEN:
                raise ValueError("PRIVATE_OR_INVALID_FIELD")
            _scan(value)
    elif isinstance(obj,list):
        for value in obj:_scan(value)
    elif obj is None or isinstance(obj,(str,int,float,bool)):
        if isinstance(obj,float) and (obj!=obj or abs(obj)==float("inf")):
            raise ValueError("NONFINITE_VALUE")
    else:
        raise ValueError("UNSUPPORTED_VALUE")

def validate(snapshot, *, now=None):
    now = datetime.now(timezone.utc) if now is None else now
    if now.tzinfo is None:
        raise ValueError("INVALID_CLOCK")
    if not isinstance(snapshot,dict) or set(snapshot)!={"schema","generated_at","universe","sources"}:
        raise ValueError("PUBLIC_SCHEMA_GAP")
    if snapshot["schema"]!="finagent-public-v1":
        raise ValueError("SCHEMA_VERSION_GAP")
    stamp=datetime.fromisoformat(snapshot["generated_at"].replace("Z","+00:00"))
    if stamp.tzinfo is None or stamp>now:
        raise ValueError("INVALID_GENERATION_TIME")
    if not isinstance(snapshot["universe"],list) or not isinstance(snapshot["sources"],list):
        raise ValueError("PUBLIC_LIST_SCHEMA_GAP")
    _scan(snapshot)
    return snapshot

def digest(snapshot):
    validate(snapshot)
    return hashlib.sha256(json.dumps(snapshot,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
