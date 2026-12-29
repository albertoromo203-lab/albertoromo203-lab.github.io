#!/usr/bin/env python3
"""Public mirror of Notion media for the Instagram and TikTok posters.

Why: since 2026-12-10 the Notion connector only gives login-gated file links
(app.notion.com/signed/...), so Meta can no longer download slides or videos
from Notion (error 9004 / 2207052 / 2207076). The routines read each file with
the Notion tool notion-get-file-content (it saves the file to disk), put it
here, and Instagram downloads it from GitHub Pages instead:

    https://albertoromo203-lab.github.io/media/<page id, no dashes>/<file name>

Usage (run from anywhere; --repo is a checkout of albertoromo203-lab.github.io):
    python3 mirror.py add   <page_id> <local file> <name>   [--repo DIR]   copy one file in
    python3 mirror.py push  [--repo DIR] [--no-wait]   commit + push media/, wait until served, prune old
    python3 mirror.py check <page_id> <name>...              HTTP check, prints JSON
    python3 mirror.py url   <page_id> <name>                 prints the public URL
    python3 mirror.py drop  <page_id>... [--repo DIR]        remove posts already published everywhere (then run push)
    python3 mirror.py size  [--repo DIR]                     site size in MB (GitHub Pages allows 1 GB; act over 800)

Rules: file names keep only [A-Za-z0-9._-]; a folder is pruned 15 days after it
was added (media/index.json keeps the dates), so the Pages site stays small.
"""
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SITE = "https://albertoromo203-lab.github.io"
KEEP_DAYS = 15


def clean_id(page_id):
    m = re.search(r"([0-9a-f]{8})-?([0-9a-f]{4})-?([0-9a-f]{4})-?([0-9a-f]{4})-?([0-9a-f]{12})", page_id.lower())
    if not m:
        sys.exit(f"STOP not a Notion page id: {page_id}")
    return "".join(m.groups())


def clean_name(name):
    name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(name).name)
    if not name or name.startswith("."):
        sys.exit(f"STOP bad file name: {name!r}")
    return name


def url(page_id, name):
    return f"{SITE}/media/{clean_id(page_id)}/{clean_name(name)}"


def repo_dir(args):
    if "--repo" in args:
        i = args.index("--repo")
        d = Path(args[i + 1])
        del args[i:i + 2]
    else:
        d = Path(__file__).resolve().parents[2]
    if not (d / ".git").exists():
        sys.exit(f"STOP {d} is not a checkout of albertoromo203-lab.github.io")
    return d


def git(repo, *a, check=True):
    r = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
    if check and r.returncode:
        sys.exit(f"STOP git {' '.join(a[:2])} failed: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def served(u):
    try:
        req = urllib.request.Request(u + "?v=" + str(int(time.time())), method="HEAD")
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def add(repo, page_id, src, name):
    src = Path(src)
    if not src.is_file() or src.stat().st_size == 0:
        sys.exit(f"STOP missing or empty file: {src}")
    head = src.read_bytes()[:16]
    looks = head.startswith(b"\xff\xd8") or head.startswith(b"\x89PNG") or head[4:8] == b"ftyp"
    if not looks:
        sys.exit(f"STOP {src} is not a JPEG, PNG or MP4 (got {head[:8]!r}); was it a login page?")
    pid = clean_id(page_id)
    dest = repo / "media" / pid / clean_name(name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    index_path = repo / "media" / "index.json"
    index = json.loads(index_path.read_text()) if index_path.exists() else {}
    index.setdefault(pid, dt.date.today().isoformat())
    index_path.write_text(json.dumps(index, indent=1, sort_keys=True))
    print(json.dumps({"added": str(dest.relative_to(repo)), "url": url(pid, name), "bytes": dest.stat().st_size}))


def prune(repo):
    index_path = repo / "media" / "index.json"
    if not index_path.exists():
        return []
    index = json.loads(index_path.read_text())
    cutoff = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
    gone = [pid for pid, day in index.items() if day < cutoff]
    for pid in gone:
        shutil.rmtree(repo / "media" / pid, ignore_errors=True)
        del index[pid]
    index_path.write_text(json.dumps(index, indent=1, sort_keys=True))
    return gone


def drop(repo, page_ids):
    """Only for posts already published on Instagram and, for Experiments, as a trial reel."""
    dropped = repo / "media" / ".dropped"
    old = dropped.read_text().split() if dropped.exists() else []
    dropped.parent.mkdir(parents=True, exist_ok=True)
    dropped.write_text("\n".join(sorted(set(old) | {clean_id(p) for p in page_ids})))
    print(json.dumps({"to_drop": len(page_ids)}))


def size(repo):
    out = git(repo, "ls-tree", "-r", "-l", "HEAD")
    mb = sum(int(line.split()[3]) for line in out.splitlines() if line.split()[3].isdigit()) / 1e6
    print(json.dumps({"site_mb": round(mb, 1), "limit_mb": 1000, "warning": mb > 800}))


def push(repo, no_wait=False):
    # Stash the new files, move onto the newest main, put them back (other routines push too).
    staging = Path("/tmp/mirror-staging")
    shutil.rmtree(staging, ignore_errors=True)
    if (repo / "media").exists():
        shutil.copytree(repo / "media", staging)
    git(repo, "fetch", "-q", "origin", "main")
    git(repo, "checkout", "-q", "-f", "-B", "media-mirror", "FETCH_HEAD")
    if staging.exists():
        remote_index = repo / "media" / "index.json"
        merged = json.loads(remote_index.read_text()) if remote_index.exists() else {}
        local = json.loads((staging / "index.json").read_text()) if (staging / "index.json").exists() else {}
        for pid, day in local.items():
            merged.setdefault(pid, day)
        shutil.copytree(staging, repo / "media", dirs_exist_ok=True)
        (repo / "media" / "index.json").write_text(json.dumps(merged, indent=1, sort_keys=True))
    gone = prune(repo)
    marker = repo / "media" / ".dropped"
    if marker.exists():
        index_path = repo / "media" / "index.json"
        index = json.loads(index_path.read_text())
        for pid in marker.read_text().split():
            shutil.rmtree(repo / "media" / pid, ignore_errors=True)
            if index.pop(pid, None):
                gone.append(pid)
        index_path.write_text(json.dumps(index, indent=1, sort_keys=True))
        marker.unlink()
    git(repo, "add", "-A", "--", "media")
    if not git(repo, "status", "--porcelain", "--", "media").strip():
        print(json.dumps({"pushed": False, "pruned": gone, "note": "nothing new"}))
        return
    names = sorted({p.split("/")[1] for p in git(repo, "diff", "--cached", "--name-only").split() if p.count("/") >= 2})
    git(repo, "-c", "user.name=Potochino media mirror", "-c", "user.email=albertoromo203-lab@users.noreply.github.com",
        "commit", "-q", "-m", f"Media mirror: {len(names)} post(s)")
    for attempt in range(2):
        r = subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", "HEAD:main"], capture_output=True, text=True)
        if not r.returncode:
            break
        git(repo, "pull", "-q", "--rebase", "origin", "main")
    else:
        sys.exit(f"STOP git push failed: {(r.stderr or r.stdout).strip()[-300:]}")
    # Wait for GitHub Pages to serve every file of this push (usually 1-3 minutes).
    files = [p for p in git(repo, "show", "--name-only", "--pretty=format:", "HEAD").split()
             if p.startswith("media/") and not p.endswith("index.json") and (repo / p).exists()]
    pending = {f"{SITE}/{p}" for p in files}
    deadline = time.time() + (0 if no_wait else 900)
    while pending and time.time() < deadline:
        pending = {u for u in pending if not served(u)}
        if pending:
            time.sleep(20)
    print(json.dumps({"pushed": True, "posts": names, "files": len(files), "pruned": gone,
                      "not_served_yet": "not checked (--no-wait)" if no_wait else sorted(pending)}))
    if pending and not no_wait:
        sys.exit(1)


def main():
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    cmd = args.pop(0)
    if cmd == "url" and len(args) == 2:
        print(url(*args))
    elif cmd == "check" and len(args) >= 2:
        pid, names = args[0], args[1:]
        res = {n: served(url(pid, n)) for n in names}
        print(json.dumps({"all_served": all(res.values()), "files": {url(pid, n): ok for n, ok in res.items()}}))
    elif cmd == "add":
        repo = repo_dir(args)
        if len(args) != 3:
            sys.exit(__doc__)
        add(repo, *args)
    elif cmd == "drop" and args:
        repo = repo_dir(args)
        drop(repo, args)
    elif cmd == "size":
        size(repo_dir(args))
    elif cmd == "push":
        no_wait = "--no-wait" in args
        if no_wait:
            args.remove("--no-wait")
        push(repo_dir(args), no_wait)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
