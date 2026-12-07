"""Inspect only public exchange directory schema and labels, never holdings."""
import csv,io,json
from collections import Counter
from pathlib import Path
from discovery.price_availability import SOURCES,read
def main():
    report=[]
    for url,group in SOURCES:
        try:
            rows=list(csv.reader(io.StringIO(read(url).decode("utf-8-sig")),delimiter=";",strict=True))
            header=rows[0];body=rows[4:]
            row=dict(source=url,group=group,header=header,body_count=len(body),row_widths=dict(Counter(len(r) for r in body)),
                market_labels=dict(Counter(r[3].strip() for r in body if len(r)>3)),
                currency_labels=dict(Counter(r[4].strip() for r in body if len(r)>4)))
            report.append(row)
        except Exception as e:report.append(dict(source=url,group=group,status="GAP",reason=type(e).__name__))
    p=Path("discovery/output/catalog_diagnostics.json");p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
    print(json.dumps(report,sort_keys=True))
if __name__=="__main__":main()
