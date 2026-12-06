import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError

from discovery.etf_roles import HOST, INDICES, ROLE, breadth, brief, collect, kid_cost
from discovery.runner import base, merge

A, B = 'IE000VAHT5T0','IE00B3YLTY66'
DAY='2026-12-06'
INDEX_A='Ftse Global All Cap Net Tax Index'
INDEX_B='Msci All Country World Investable Market Ntr'
KID=HOST+'/CAETF/2026-abc-KID-a.pdf'

def anchor(isin, typename, mic='ETFP'):
    return f'<a href="/borsa/etf/scheda/{isin}-{mic}.html?lang=it" title="Accedi alla scheda strumento {typename}">{typename}</a>'

def reader(url):
    if url==INDICES:
        return f'<option value="91">{INDEX_A}</option><option value="307">{INDEX_B}</option><option value="2">FTSE All World ESG</option>'
    if 'indexBenchmark=91' in url:
        return anchor(A,'Provider A Global All-Cap UCITS ETF')*2+anchor(A,'Provider A Global All-Cap UCITS ETF','XAMS')
    if 'indexBenchmark=307' in url:
        return anchor(B,'Provider B All Country World Investable Market UCITS ETF')
    if f'/{A}-ETFP' in url:
        i,t,e,f=A,'VALL','Issuer A','0,19%'
    elif f'/{B}-ETFP' in url:
        i,t,e,f=B,'IMIE','Issuer B','0,17%'
    else:
        raise AssertionError('unexpected URL '+url)
    rows=[('Codice Isin',i),('Tipo strumento','ETF'),('Codice Alfanumerico',t),('Emittente',e),
          ('Commissioni totali annue',f),('Dividendi','CAPITALIZED'),('Prezzo di riferimento','10,01 - 04/12/26 17.55.00')]
    url=KID if i==A else KID.replace('-a.pdf','-b.pdf')
    return '<table>'+''.join(f'<tr><td><strong>{k}</strong></td><td>{v}</td></tr>' for k,v in rows)+f'</table><a href="{url}">KID</a>'

def pdf(url):
    return f'{A}\nCommissioni di gestione e altri costi 0.07% del valore' if url==KID else f'{B}\nManagement fees and other 0.17% of the value'

class TestRole(unittest.TestCase):
    def collect(self,read=reader,pdf_read=pdf):
        return collect(DAY,reader=read,kid_reader=pdf_read,concurrent=False)

    def test_blind_role_discovery_and_kid_conflict(self):
        seen=[]
        def logged(url):
            seen.append(url);return reader(url)
        p=self.collect(logged)
        self.assertEqual(p['status'],'COMPLETE_DECLARED')
        self.assertEqual({r['isin'] for r in p['records']},{A,B})
        self.assertEqual(len({r['issuer'] for r in p['records']}),2)
        self.assertTrue(all(A not in x and B not in x for x in seen[:3]))
        self.assertTrue(all(r['breadth']=='DEVELOPED_EMERGING_LARGE_MID_SMALL' for r in p['records']))
        self.assertEqual(p['kid_exchange_conflict_count'],1)
        self.assertEqual(p['records'][0]['kid_annual_charge_pct'],.07)
        self.assertFalse(brief(p,DAY)['trade_recommendations'])

    def test_source_denial_fails_closed(self):
        called=[]
        def deny(url):
            called.append(url);raise HTTPError(url,429,'rate limited',None,None)
        self.assertEqual(self.collect(deny)['status'],'GAP')
        self.assertEqual(called,[INDICES])
        self.assertIsNone(breadth('MSCI ACWI Climate Paris Aligned Index'))

    def test_parse_kid_exact_id_and_cost(self):
        self.assertEqual(kid_cost(pdf(KID),A),.07)
        with self.assertRaises(ValueError):kid_cost(pdf(KID),B)
        with self.assertRaises(ValueError):kid_cost(pdf(KID)+'\nManagement fees and other 0.98%',A)

    def test_blind_second_pair_from_ordinary_exchange_titles(self):
        webb,fwra="IE0003XJA0J9","IE000716YHJ7"
        seen=[]
        def tape(url):
            seen.append(url)
            if url==INDICES:
                return ('<option value="45151">Solactive Gbs Global Markets Large &amp; Mid Cap</option>'
                    '<option value="20951">Ftse All World Index Usd Net Of Tax</option>')
            if 'indexBenchmark=45151' in url:return anchor(webb,'Amundi Prime All Country World Ucits Etf')
            if 'indexBenchmark=20951' in url:return anchor(fwra,'Invesco Ftse-All World Ucits Etf')
            if webb in url:
                return reader(HOST+f'/{A}-ETFP').replace(A,webb).replace('VALL','WEBN')
            if fwra in url:
                return reader(HOST+f'/{B}-ETFP').replace(B,fwra).replace('IMIE','FWRA')
            raise AssertionError('unexpected URL '+url)
        p=self.collect(tape,None)
        self.assertEqual({r['symbol'] for r in p['records']},{'WEBN','FWRA'})
        self.assertTrue(all(r['distribution_policy']=='ACCUMULATING_VERIFIED_EXCHANGE' for r in p['records']))
        self.assertFalse(any(i in u for i in (webb,fwra) for u in seen[:3]))

    def test_structured_distribution_overrides_title(self):
        def mismatched(url):
            html=reader(url)
            if '/' + A + '-ETFP' in url:return html.replace("CAPITALIZED","DISTRIBUTED")
            if 'indexBenchmark=91' in url:return html.replace("UCITS ETF","UCITS ETF Acc")
            return html
        result=self.collect(mismatched)
        self.assertEqual({r['isin'] for r in result["records"]},{B})
        self.assertEqual(result["distributing_classes_excluded"],1)

    def test_missing_distribution_not_guessed(self):
        def missing(url):
            html=reader(url)
            return html.replace("CAPITALIZED","") if '/' + A + '-ETFP' in url else html
        self.assertEqual(self.collect(missing)["status"],"PARTIAL")

    def test_bad_kid_not_turned_into_verified_cost(self):
        p=self.collect(pdf_read=lambda _: 'Missing identity')
        self.assertFalse(p['charge_validation_complete'])
        self.assertIsNone(p['records'][0]['kid_annual_charge_pct'])

    def test_gap_and_legacy_safe(self):
        p=self.collect()
        p['records'][0]['listing_url']='https://example.org'
        self.assertEqual(brief(p,DAY)['status'],'GAP')
        self.assertEqual(brief(None,DAY)['records'],[])

    def test_supplement_does_not_change_legacy_channels(self):
        p=self.collect()
        with tempfile.TemporaryDirectory() as d:
            paths=[]
            for name in ('learning','movers','events','etf_roles'):
                path=Path(d)/f'{name}.json'
                payload=p if name=='etf_roles' else base(name,DAY)
                path.write_text(json.dumps(payload))
                paths.append(str(path))
            joined=merge(DAY,paths)
        self.assertEqual(set(joined['channels']),{'learning','events','movers'})
        self.assertEqual(joined['instrument_alternatives']['n_records'],2)

if __name__=='__main__':unittest.main()
