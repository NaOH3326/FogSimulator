#!/usr/bin/env python3
"""Zero-dependency agent client for FogSim headless HTTP jobs.

Example:
  python3 user/examples/py/headless_agent.py \
    --base-url http://127.0.0.1:18000 --api-key "$FOGSIM_API_KEY" \
    --world national2025 --vehicle demo_car --file app.py --mode fast

Only the Python standard library is used; no Webots/SDK/Unix socket needed.
The program's stdout/stderr (printf/print) is fetched from /shell as plain text.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path


def _request(method: str, url: str, api_key: str,
             body: bytes | None = None,
             content_type: str | None = None) -> tuple[int, bytes]:
    headers = {"Authorization": f"Bearer {api_key}"}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _multipart(fields: dict[str, str], filename: str, data: bytes
               ) -> tuple[bytes, str]:
    boundary = "----fogsim" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n"
            f"{value}\r\n".encode("utf-8"))
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    chunks.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
        f"filename=\"{Path(filename).name}\"\r\nContent-Type: {ctype}\r\n\r\n"
        .encode("utf-8"))
    chunks.append(data)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base-url", default="http://127.0.0.1:18000")
    ap.add_argument("--api-key", default="")
    ap.add_argument("--world", required=True)
    ap.add_argument("--vehicle", required=True)
    ap.add_argument("--envconfig", default="")
    ap.add_argument("--file", required=True)
    ap.add_argument("--mode", choices=("realtime", "fast"), default="fast")
    ap.add_argument("--timeout", type=float, default=None,
                    help="program wall-clock timeout in seconds")
    ap.add_argument("--poll", type=float, default=0.5)
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    key = args.api_key or os.environ.get("FOGSIM_API_KEY", "")
    if not key:
        print("--api-key (or FOGSIM_API_KEY) is required", file=sys.stderr)
        return 2
    path = Path(args.file)
    if not path.is_file():
        print(f"file not found: {path}", file=sys.stderr)
        return 2
    fields = {"world": args.world, "vehicle": args.vehicle, "mode": args.mode}
    if args.envconfig:
        fields["envconfig"] = args.envconfig
    if args.timeout is not None:
        fields["timeout_s"] = str(args.timeout)
    body, ctype = _multipart(fields, path.name, path.read_bytes())
    status, raw = _request("POST", f"{base}/api/v1/headless/runs", key,
                           body, ctype)
    if status not in (200, 202):
        print(f"submit failed ({status}): {raw.decode('utf-8', 'replace')}",
              file=sys.stderr)
        return 1
    job = json.loads(raw.decode("utf-8"))
    jid = job["job_id"]
    print(f"job {jid} status={job.get('status')} sid={job.get('sid')}",
          file=sys.stderr)
    deadline = time.monotonic() + 3600.0
    while time.monotonic() < deadline:
        status, raw = _request(
            "GET", f"{base}/api/v1/headless/runs/{jid}", key)
        if status != 200:
            print(f"status failed ({status}): {raw.decode('utf-8', 'replace')}",
                  file=sys.stderr)
            return 1
        job = json.loads(raw.decode("utf-8"))
        state = job.get("status")
        if state not in ("queued", "running", "preparing"):
            break
        time.sleep(max(0.05, args.poll))
    else:
        print("timed out waiting for job", file=sys.stderr)
        return 1
    shell_status, shell_raw = _request(
        "GET", f"{base}/api/v1/headless/runs/{jid}/shell", key)
    shell_text = shell_raw.decode("utf-8", "replace") if shell_status == 200 else ""
    sys.stdout.write(shell_text)
    if shell_text and not shell_text.endswith("\n"):
        sys.stdout.write("\n")
    print(json.dumps(job, ensure_ascii=False, indent=2))
    return 0 if job.get("status") == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
