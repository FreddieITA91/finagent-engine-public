"""Emit a validated public-only envelope; no personal portfolio reads."""
import json
from datetime import datetime,timezone
from pathlib import Path
from public_engine.contract import validate,digest

def run():
    packet={"schema":"finagent-public-v1",
            "generated_at":datetime.now(timezone.utc).isoformat(),
            "universe":[],"sources":[]}
    validate(packet)
    target=Path("market_snapshot.json")
    target.write_text(json.dumps(packet,sort_keys=True,indent=2)+"\n",encoding="utf-8")
    print("PUBLIC_ENVELOPE_READY",digest(packet),"observations",len(packet["universe"]))

if __name__=="__main__":run()
