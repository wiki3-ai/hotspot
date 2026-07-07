#!/usr/bin/env python3
"""
Scans the Squid cache directory for duplicate Hugging Face / Xet objects
and generates learned StoreID rules.

A "duplicate" is two or more cache files referencing the same Xet bridge_id
and content SHA-256 but stored under different signed URLs.

Safety checks:
- If ETags are present in the stored objects, they must agree with the SHA.
- Objects must be >= 100 MB (small objects are metadata, not model blobs).

Output:
- Prints each object group found (single or duplicate).
- Appends new rules to squid/storeid/rules.tsv.
"""

import os
import re
import subprocess
from collections import defaultdict

CACHE_ROOT = os.path.join(os.path.dirname(__file__), "cache")
RULES_PATH = os.path.join(os.path.dirname(__file__), "storeid", "rules.tsv")

# Minimum file size to consider (100 MB).  Smaller objects are metadata,
# redirect responses, or non-model content.
MIN_FILE_SIZE = 100_000_000  # 100 MB

# Look for Xet CDN URLs embedded in cached response headers/body.
URL_RE = re.compile(
    r"https://[^ \t\r\n]+cdn\.hf\.co/xet-bridge-[^/]+/([^/?#]+)/([0-9a-fA-F]{64})\?[^ \t\r\n]*"
)

ETAG_RE = re.compile(r'ETag:\s*"([0-9a-fA-F]{64})"', re.IGNORECASE)
LENGTH_RE = re.compile(r"Content-Length:\s*(\d+)", re.IGNORECASE)


def strings(path):
    """Extract printable strings from a (potentially binary) cache file."""
    try:
        out = subprocess.check_output(
            ["strings", path],
            stderr=subprocess.DEVNULL,
            text=True,
            errors="ignore",
            timeout=20,
        )
        return out
    except Exception:
        return ""


def main():
    if not os.path.isdir(CACHE_ROOT):
        print(f"Cache directory not found: {CACHE_ROOT}")
        return

    # Group cache objects by (bridge_id, content_sha).
    objects = defaultdict(list)

    for root, dirs, files in os.walk(CACHE_ROOT):
        for name in files:
            path = os.path.join(root, name)

            try:
                size = os.path.getsize(path)
            except OSError:
                continue

            if size < MIN_FILE_SIZE:
                continue

            s = strings(path)
            url_match = URL_RE.search(s)
            if not url_match:
                continue

            bridge_id = url_match.group(1).lower()
            content_sha = url_match.group(2).lower()

            etag_match = ETAG_RE.search(s)
            etag = etag_match.group(1).lower() if etag_match else ""

            length_match = LENGTH_RE.search(s)
            content_length = int(length_match.group(1)) if length_match else 0

            objects[(bridge_id, content_sha)].append({
                "path": path,
                "file_size": size,
                "etag": etag,
                "content_length": content_length,
            })

    if not objects:
        print("No Xet cache objects found (>= 100 MB).")
        return

    # Load existing rules to avoid duplicates.
    existing = set()
    if os.path.exists(RULES_PATH):
        with open(RULES_PATH, "r", encoding="utf-8") as f:
            for line in f:
                existing.add(line.rstrip("\n"))

    new_lines = []
    total_duplicates = 0
    total_wasted_bytes = 0

    for (bridge_id, content_sha), entries in sorted(objects.items()):
        # Safety: if ETags are present, they must agree with the path SHA.
        etags = {e["etag"] for e in entries if e["etag"]}
        if etags and etags != {content_sha}:
            print(f"SKIP: etag mismatch for {bridge_id}/{content_sha}  etags={etags}")
            continue

        is_duplicate = len(entries) > 1
        if is_duplicate:
            total_duplicates += 1
            # Wasted space = sum of all but the first copy.
            sizes = sorted(e["file_size"] for e in entries)
            total_wasted_bytes += sum(sizes[1:])

        status = "DUPLICATE" if is_duplicate else "single"
        store_id = f"hf-xet://{bridge_id}/{content_sha}"
        line = f"hf-xet\t{bridge_id}\t{content_sha}\t{store_id}"

        if line not in existing:
            new_lines.append(line)

        print(f"{status}: {store_id}")
        for e in entries:
            print(f"  {e['file_size']:>14,} bytes  content-length={e['content_length']:>14,}  etag={e['etag']}  {e['path']}")

    # Write new rules.
    if new_lines:
        os.makedirs(os.path.dirname(RULES_PATH), exist_ok=True)
        with open(RULES_PATH, "a", encoding="utf-8") as f:
            for line in new_lines:
                f.write(line + "\n")
        print(f"\nAppended {len(new_lines)} new rule(s) to {RULES_PATH}")
    else:
        print("\nNo new rules to add (all already present).")

    # Summary.
    if total_duplicates > 0:
        print(f"\nFound {total_duplicates} duplicate group(s) wasting {total_wasted_bytes:,} bytes "
              f"({total_wasted_bytes / (1024**3):.1f} GB)")

    print("\nAfter updating squid.conf with StoreID, restart squid to enable deduplication.")
    print("Future requests for these blobs will share a single cache object.")


if __name__ == "__main__":
    main()
