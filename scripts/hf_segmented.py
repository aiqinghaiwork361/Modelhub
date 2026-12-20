"""Segmented parallel downloader for HuggingFace Xet/CDN files behind a slow link.

The 302 Location of a /resolve/main/<file> request is a signed CDN URL that honours
HTTP Range, so the file is fetched in N parallel range requests and stitched.
The signed URL expires, so it is refreshed from the mirror before each retry.

Usage:
  python hf_segmented.py --repo SC117/Qwen4-35B-A3B-abliterated-Basalt \
      --file delta/basalt-p3-delta.bin --out delta/basalt-p3-delta.bin \
      [--jobs 12] [--expect-sha256 HEX] [--endpoint https://hf-mirror.com]
"""
import argparse
import hashlib
import os
import sys
import threading
import time
import urllib.error
import urllib.request

LOCK = threading.Lock()
STATE = {"done": 0, "t0": time.time(), "errors": []}


def resolve_url(endpoint, repo, path):
    """Ask the mirror where the file really lives; return (url, size).

    The mirror answers 302 to a signed CDN URL that honours Range; urllib
    follows it, so the final URL is what the range requests go to.
    """
    url = "{0}/{1}/resolve/main/{2}".format(endpoint.rstrip("/"), repo, path)
    req = urllib.request.Request(url, method="HEAD")
    with urllib.request.urlopen(req, timeout=45) as res:
        final = res.geturl()
        size = res.headers.get("X-Linked-Size") or res.headers.get("Content-Length")
    if not size or int(size) <= 0:
        raise RuntimeError("could not read the size of " + path)
    return final, int(size)


def fetch_range(url, start, end, path, part_path, job_id):
    want = end - start + 1
    for attempt in range(6):
        have = os.path.getsize(part_path) if os.path.exists(part_path) else 0
        if have >= want:
            return True
        try:
            req = urllib.request.Request(url, headers={"Range": "bytes={0}-{1}".format(start + have, end)})
            with urllib.request.urlopen(req, timeout=60) as res:
                if res.status not in (200, 206):
                    raise RuntimeError("HTTP " + str(res.status))
                with open(part_path, "ab") as fh:
                    while True:
                        chunk = res.read(1 << 20)
                        if not chunk:
                            break
                        fh.write(chunk)
                        with LOCK:
                            STATE["done"] += len(chunk)
            have = os.path.getsize(part_path)
            if have >= want:
                return True
        except Exception as exc:  # noqa: BLE001 - retried below
            with LOCK:
                STATE["errors"].append("seg{0}: {1}".format(job_id, exc))
            time.sleep(2 + attempt * 3)
    return os.path.getsize(part_path) >= want if os.path.exists(part_path) else False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--file", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=12)
    ap.add_argument("--segment-mb", type=int, default=64)
    ap.add_argument("--endpoint", default="https://hf-mirror.com")
    ap.add_argument("--expect-sha256")
    args = ap.parse_args()

    url, size = resolve_url(args.endpoint, args.repo, args.file)
    print("size {0:,} bytes".format(size))
    if os.path.exists(args.out) and os.path.getsize(args.out) == size:
        print("already complete")
        return 0

    out_dir = os.path.dirname(os.path.abspath(args.out)) or "."
    part_dir = os.path.join(out_dir, ".parts-" + os.path.basename(args.out))
    os.makedirs(part_dir, exist_ok=True)

    seg = args.segment_mb * 1024 * 1024
    spans = []
    pos = 0
    while pos < size:
        end = min(pos + seg, size) - 1
        spans.append((pos, end))
        pos = end + 1
    print("{0} segments of {1} MiB, {2} jobs".format(len(spans), args.segment_mb, args.jobs))

    url_box = {"url": url}
    queue = list(enumerate(spans))
    queue_lock = threading.Lock()
    results = {}

    def worker():
        while True:
            with queue_lock:
                if not queue:
                    return
                job_id, (start, end) = queue.pop(0)
            part = os.path.join(part_dir, "{0:05d}.part".format(job_id))
            ok = fetch_range(url_box["url"], start, end, args.out, part, job_id)
            if not ok:
                # the signed URL may have expired mid-run: refresh and retry once
                try:
                    url_box["url"], _ = resolve_url(args.endpoint, args.repo, args.file)
                    ok = fetch_range(url_box["url"], start, end, args.out, part, job_id)
                except Exception as exc:  # noqa: BLE001
                    with LOCK:
                        STATE["errors"].append("refresh: " + str(exc))
            results[job_id] = ok

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(args.jobs)]
    for t in threads:
        t.start()

    while any(t.is_alive() for t in threads):
        time.sleep(20)
        done = STATE["done"]
        el = time.time() - STATE["t0"]
        rate = done / el if el else 0
        left = (size - done) / rate if rate else 0
        sys.stdout.write(
            "\r{0:.1f}%  {1:.0f} KB/s  left {2:.0f} min   ".format(done / size * 100, rate / 1024, left / 60)
        )
        sys.stdout.flush()
    for t in threads:
        t.join()
    print()

    bad = [j for j, ok in results.items() if not ok]
    if bad:
        print("FAILED segments: " + ", ".join(str(b) for b in sorted(bad)))
        for line in STATE["errors"][-5:]:
            print("  " + line)
        return 2

    tmp = args.out + ".stitch"
    digest = hashlib.sha256()
    with open(tmp, "wb") as out:
        for job_id in range(len(spans)):
            part = os.path.join(part_dir, "{0:05d}.part".format(job_id))
            with open(part, "rb") as fh:
                while True:
                    chunk = fh.read(1 << 22)
                    if not chunk:
                        break
                    out.write(chunk)
                    digest.update(chunk)
    got = digest.hexdigest()
    print("sha256 " + got)
    if os.path.getsize(tmp) != size:
        print("SIZE MISMATCH {0} != {1}".format(os.path.getsize(tmp), size))
        return 3
    if args.expect_sha256 and got != args.expect_sha256.lower():
        print("SHA256 MISMATCH, expected " + args.expect_sha256)
        return 4
    os.replace(tmp, args.out)
    for job_id in range(len(spans)):
        try:
            os.remove(os.path.join(part_dir, "{0:05d}.part".format(job_id)))
        except OSError:
            pass
    try:
        os.rmdir(part_dir)
    except OSError:
        pass
    print("done -> " + args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
