"""Start the local review site independently of a Codex terminal session."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "evaluation/index.html"
URL = "http://127.0.0.1:8766/index.html"


def site_status(expected):
    # Ignore proxy environment variables for a loopback-only service.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(URL, timeout=2) as response:
            body = response.read()
            return "ready" if response.status == 200 and hashlib.sha256(body).digest() == expected else "occupied"
    except urllib.error.HTTPError:
        return "occupied"
    except (urllib.error.URLError, TimeoutError, OSError):
        return "unavailable"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open", action="store_true", help="Open the review page in the default browser")
    args = parser.parse_args()
    expected = hashlib.sha256(PAGE.read_bytes()).digest()
    status = site_status(expected)
    if status == "occupied":
        raise RuntimeError("Port 8766 is serving different content. Existing service was left running.")
    pid = None
    if status != "ready":
        logs = ROOT / "reports/review"
        logs.mkdir(parents=True, exist_ok=True)
        command = [sys.executable, "-u", "-m", "http.server", "8766", "--bind", "127.0.0.1",
                   "--directory", str(PAGE.parent)]
        environment = dict(os.environ, PYTHONUTF8="1")
        options = dict(cwd=ROOT, stdin=subprocess.DEVNULL, close_fds=True, env=environment)
        if os.name == "nt":
            # A detached console alone is still attached to the launcher's Job
            # Object. Explicitly break away so closing an agent terminal cannot
            # reclaim the server along with its ordinary child processes.
            options["creationflags"] = (subprocess.DETACHED_PROCESS
                                        | subprocess.CREATE_NEW_PROCESS_GROUP
                                        | subprocess.CREATE_BREAKAWAY_FROM_JOB)
        else:
            options["start_new_session"] = True
        with (logs / "annotation_site.log").open("ab") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, **options)
        pid = process.pid
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = site_status(expected)
            if status == "ready":
                break
            if process.poll() is not None:
                raise RuntimeError("Review server exited. See reports/review/annotation_site.log.")
            time.sleep(0.2)
        else:
            raise RuntimeError("Review server did not become ready. See reports/review/annotation_site.log.")
        (logs / "annotation_site_runtime.json").write_text(json.dumps({
            "url": URL, "pid": pid, "directory": str(PAGE.parent),
            "started_at_epoch": time.time(), "page_sha256": expected.hex(),
            "launch": "detached local process; restart using evaluation/启动审核站点.cmd after reboot",
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.open:
        webbrowser.open(URL)
    print(json.dumps({"status": "ready", "url": URL, "started_new_process": pid is not None,
                      "pid": pid, "page_sha256": expected.hex()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
