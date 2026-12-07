#!/usr/bin/env python3
"""Publish only one allowlisted public output, without overwriting newer output."""
import argparse,json,subprocess,tempfile,time
from pathlib import Path
from datetime import datetime
ALLOWED={"discovery/output/latest.json","discovery/output/price_availability.json","discovery/output/catalog_diagnostics.json"}
def git(*args,cwd=None,check=True):
    return subprocess.run(["git",*args],cwd=cwd,check=check,capture_output=True,text=True)
def stamp(raw):
    obj=json.loads(raw)
    if isinstance(obj,dict):
        t=obj.get("generated_utc")
        if t:return datetime.fromisoformat(t.replace("Z","+00:00"))
    return None
def publish(source,target,message):
    if target not in ALLOWED:raise ValueError("OUTPUT_PATH_DENIED")
    raw=Path(source).read_bytes()
    if not 0<len(raw)<=15_000_000:raise ValueError("OUTPUT_SIZE")
    incoming=stamp(raw)
    # Worktree starts at current remote tip, not the collector's old commit.
    git("config","user.name","finagent-discovery-bot")
    git("config","user.email","41898282+github-actions[bot]@users.noreply.github.com")
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)/"publish"
        git("fetch","--no-tags","origin","main")
        git("worktree","add","--detach",str(folder),"FETCH_HEAD")
        try:
            for attempt in range(5):
                git("fetch","--no-tags","origin","main",cwd=folder)
                git("reset","--hard","FETCH_HEAD",cwd=folder)
                dest=folder/target
                if dest.exists():
                    existing=dest.read_bytes()
                    if existing==raw:return "UNCHANGED"
                    old=stamp(existing)
                    if old is not None and (incoming is None or incoming<=old):return "NEWER_OR_EQUAL_OUTPUT_ALREADY_PRESENT"
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(raw)
                git("add","--",target,cwd=folder)
                git("commit","-m",message,cwd=folder)
                result=git("push","origin","HEAD:main",cwd=folder,check=False)
                if result.returncode==0:return "PUBLISHED"
                # Never force-push. Retry only a concurrent branch update.
                if not any(x in result.stderr.lower() for x in ("fetch first","non-fast-forward","cannot lock ref","failed to update ref")):
                    raise RuntimeError("PUBLICATION_PUSH_FAILED")
                time.sleep(attempt+1)
            raise RuntimeError("PUBLICATION_CONCURRENT_UPDATE_LIMIT")
        finally:
            git("worktree","remove","--force",str(folder),check=False)
def main():
    p=argparse.ArgumentParser()
    p.add_argument("source");p.add_argument("target");p.add_argument("message")
    a=p.parse_args()
    print(publish(a.source,a.target,a.message))
if __name__=="__main__":main()
