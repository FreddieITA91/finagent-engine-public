import tempfile,unittest,subprocess,json
from pathlib import Path
from discovery.publish_output import publish
class PublishTests(unittest.TestCase):
    def test_denied_path(self):
        with self.assertRaises(ValueError):publish("missing","private.json","test")
    def test_stale_output_does_not_replace_newer(self):
        from discovery.publish_output import stamp
        self.assertLess(stamp(b'{"generated_utc":"2026-12-07T10:00:00Z"}'),stamp(b'{"generated_utc":"2026-12-07T11:00:00Z"}'))

    def test_publisher_against_real_git_remote(self):
        import os
        from unittest.mock import patch
        from discovery.publish_output import git
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); remote=root/"remote.git"; checkout=root/"checkout"
            git("init","--bare",str(remote))
            git("init","-b","main",str(checkout))
            git("config","user.name","test",cwd=checkout)
            git("config","user.email","test@example.invalid",cwd=checkout)
            git("commit","--allow-empty","-m","init",cwd=checkout)
            git("remote","add","origin",str(remote),cwd=checkout)
            git("push","origin","main",cwd=checkout)
            source=root/"new.json"
            source.write_text('{"generated_utc":"2026-12-07T11:00:00Z"}')
            here=Path.cwd()
            try:
                os.chdir(checkout)
                self.assertEqual(publish(source,"discovery/output/latest.json","new"),"PUBLISHED")
                self.assertEqual(publish(source,"discovery/output/latest.json","same"),"UNCHANGED")
                source.write_text('{"generated_utc":"2026-12-07T10:00:00Z"}')
                self.assertEqual(publish(source,"discovery/output/latest.json","old"),"NEWER_OR_EQUAL_OUTPUT_ALREADY_PRESENT")
                self.assertIn("11:00:00",git("--git-dir="+str(remote),"show","main:discovery/output/latest.json").stdout)
            finally:os.chdir(here)
