import unittest
from discovery import verified_events as v
from discovery.event_sources import classify
class PrimaryEventTest(unittest.TestCase):
    def test_resale_and_ipo(self):
        for day,acc,file,form in v.AUDIT:
            raw=(b"Quantinuum Inc. SUBJECT TO COMPLETION Nasdaq QNT This prospectus relates to the resale, from time to time, of up to 126,998,257 shares by selling stockholders. We will not receive any of the proceeds." if day.endswith("12-04") else b"Quantinuum Inc. SUBJECT TO COMPLETION This is the initial public offering. There has been no public market. Nasdaq QNT.")
            x=v.audit_sec(day,acc,file,form,lambda *a,**k:raw,"test")
            self.assertEqual(x["cik"],v.QNT_CIK)
            self.assertFalse(x["sale_proven"])
            if day.endswith("12-04"):
                self.assertEqual((x["kind"],x["maximum_registered_shares"],x["issuer_proceeds"]),("RESALE_REGISTRATION",126998257,0))
            else:self.assertEqual(x["kind"],"IPO_PROSPECTUS_FILING")
            self.assertEqual(v.audit_sec(day,acc,file,form,lambda *a,**k:b"blocked","test")["kind"],"DA_VERIFICARE")
    def test_index(self):
        x=v.ant_event(b"Anthropic, PBC (Nasdaq: ANT) Nasdaq-100 Index Dec. 03, 2026 effective prior to market open on Monday, December 21, 2026.","2026-12-07")
        self.assertEqual((x["kind"],x["effective_date"],x["stage"]),("INDEX_INCLUSION","2026-12-21","ANNOUNCED_PENDING"))
        self.assertFalse(x["inclusion_completed"])
        self.assertEqual(classify("Newly listed Anthropic to join Nasdaq-100 Index"),["INDEX_INCLUSION"])

    def test_fragmented_cover(self):
        raw=b"<p>Quantinuum Inc. Nasdaq QNT</p><p>SUBJECT TO COMPLETION</p><p>This prospectus relates to the resale, from time to time, of up to <b>126,998,257</b>&nbsp;shares of Class A common stock by the Selling Stockholders.</p><p>We will not receive any of the proceeds.</p>"
        day,acc,file,form=v.AUDIT[0]
        row=v.audit_sec(day,acc,file,form,lambda *a,**k:raw,"test")
        self.assertEqual(row["kind"],"RESALE_REGISTRATION")
        self.assertEqual(row["maximum_registered_shares"],126998257)
    def test_unrelated_old_ipo_not_inferred(self):
        raw=b"Quantinuum Inc. Nasdaq QNT SUBJECT TO COMPLETION This report discusses an initial public offering in the past."
        day,acc,file,form=v.AUDIT[0]
        self.assertEqual(v.audit_sec(day,acc,file,form,lambda *a,**k:raw,"test")["kind"],"DA_VERIFICARE")

    def test_primary_review_is_not_live_and_missing_or_expired_stays_unverified(self):
        from discovery.primary_review_cache import recover
        from pathlib import Path
        import tempfile
        day="2026-12-07";acc=v.AUDIT[0][1]
        failed=v.unresolved(cik=v.QNT_CIK,accession=acc,ticker="QNT")
        row=recover("sec:"+acc,day,failed)
        self.assertEqual((row["kind"],row["maximum_registered_shares"],row["issuer_proceeds"]),("RESALE_REGISTRATION",126998257,0))
        self.assertFalse(row["source_retrieved_this_run"])
        self.assertFalse(row["sale_proven"])
        self.assertEqual(recover("sec:"+acc,"2027-02-01",failed)["kind"],"DA_VERIFICARE")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(recover("sec:"+acc,day,failed,path=Path(tmp)/"absent")["kind"],"DA_VERIFICARE")
        ant=recover("index:ANT:NASDAQ-100:2026-12-21",day,v.unresolved(ticker="ANT"))
        self.assertEqual((ant["kind"],ant["effective_date"],ant["stage"]),("INDEX_INCLUSION","2026-12-21","ANNOUNCED_PENDING"))
        self.assertFalse(ant["inclusion_completed"])
        self.assertEqual(recover("index:ANT:NASDAQ-100:2026-12-21","2026-12-22",v.unresolved(ticker="ANT"))["kind"],"DA_VERIFICARE")

    def test_resale_cover_after_large_inline_metadata(self):
        day,acc,file,form=v.AUDIT[0]
        raw=(b"Quantinuum Inc. Nasdaq QNT "+b"metadata "*5000+
            b"SUBJECT TO COMPLETION This prospectus relates to the resale of up to 126,998,257 shares. The Selling Stockholders offer them. We will not receive any of the proceeds.")
        row=v.audit_sec(day,acc,file,form,lambda *a,**k:raw,"test")
        self.assertEqual(row["kind"],"RESALE_REGISTRATION")
        self.assertEqual(row["maximum_registered_shares"],126998257)
    def test_syndicated_official_announcement_requires_publisher(self):
        raw=b"Dec. 03, 2026 Nasdaq (Nasdaq: NDAQ) today announced that Anthropic, PBC (Nasdaq: ANT) will become a component of the Nasdaq-100 Index effective prior to market open on Monday, December 21, 2026."
        row=v.ant_event(raw,"2026-12-07",source_url=v.ANT_WIRE_RSS)
        self.assertEqual(row["stage"],"ANNOUNCED_PENDING")
        with self.assertRaises(ValueError):
            v.ant_event(raw.replace(b"today announced",b"reportedly expects"),"2026-12-07",source_url=v.ANT_WIRE_RSS)
