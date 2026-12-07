import tempfile,unittest,subprocess,json
from pathlib import Path
from discovery.publish_output import publish
class PublishTests(unittest.TestCase):
    def test_denied_path(self):
        with self.assertRaises(ValueError):publish("missing","private.json","test")
    def test_stale_output_does_not_replace_newer(self):
        from discovery.publish_output import stamp
        self.assertLess(stamp(b'{"generated_utc":"2026-12-07T10:00:00Z"}'),stamp(b'{"generated_utc":"2026-12-07T11:00:00Z"}'))
