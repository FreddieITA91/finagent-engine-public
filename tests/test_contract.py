import unittest
from public_engine.contract import validate,digest

class PublicContractTests(unittest.TestCase):
    def setUp(self):
        self.packet={"schema":"finagent-public-v1","generated_at":"2026-11-28T10:00:00+00:00","universe":[],"sources":[]}
    def test_valid(self):
        self.assertEqual(len(digest(self.packet)),64)
    def test_private_field_rejected(self):
        self.packet["universe"]=[{"ticker":"ABC","cash":100}]
        with self.assertRaisesRegex(ValueError,"PRIVATE"):validate(self.packet)
    def test_future_rejected(self):
        self.packet["generated_at"]="2099-01-01T00:00:00+00:00"
        with self.assertRaisesRegex(ValueError,"TIME"):validate(self.packet)
    def test_schema_rejected(self):
        self.packet["portfolio"]=[]
        with self.assertRaisesRegex(ValueError,"SCHEMA"):validate(self.packet)
