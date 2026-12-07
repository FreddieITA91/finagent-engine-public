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
