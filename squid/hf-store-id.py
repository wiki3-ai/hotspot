#!/usr/bin/env python3
"""
Squid StoreID helper for OwnersClub gateway.

Normalizes Hugging Face / Xet public content-addressed CDN URLs into stable
canonical cache keys so that the same model blob served under different
signed URLs is stored only once.

Also supports stable Hugging Face resolve URLs and GitHub release asset URLs.

Protocol (concurrency=0): Squid sends one URL per line on stdin.
Respond with "OK store-id=..." to normalize, or "ERR" to leave unchanged.
"""

import os
import re
import sys
from urllib.parse import urlsplit, parse_qs

RULES_PATH = os.environ.get("STOREID_RULES", "/etc/squid/storeid/rules.tsv")

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

# HF/Xet content-addressed CDN:
#   https://<host>.cdn.hf.co/xet-bridge-<region>/<bridge_id>/<sha256>?...
XET_RE = re.compile(
    r"^https?://([^/]*cdn\.hf\.co)/xet-bridge-[^/]+/([^/?#]+)/([0-9a-fA-F]{64})(?:\?|$)"
)

# Stable HF resolve URL (pre-redirect):
#   https://huggingface.co/<org>/<repo>/resolve/<rev>/<path>
HF_RESOLVE_RE = re.compile(
    r"^https?://huggingface\.co/([^/?#]+)/([^/?#]+)/resolve/([^/?#]+)/(.+)$"
)

# GitHub release asset download:
#   https://github.com/<owner>/<repo>/releases/download/<tag>/<filename>
GITHUB_RELEASE_RE = re.compile(
    r"^https?://github\.com/([^/?#]+)/([^/?#]+)/releases/download/([^/?#]+)/(.+)$"
)

# GitHub release asset redirect target:
#   https://objects.githubusercontent.com/...
#   Often contains a stable path component; we extract what we can.
GITHUB_OBJECTS_RE = re.compile(
    r"^https?://objects\.githubusercontent\.com/(.+)$"
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_rules():
    """Load learned rules from TSV file. Returns dict of (bridge_id, sha) -> store_id."""
    rules = {}
    try:
        with open(RULES_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) != 4:
                    continue
                kind, bridge_id, content_sha, store_id = parts
                if kind == "hf-xet":
                    rules[(bridge_id.lower(), content_sha.lower())] = store_id
    except FileNotFoundError:
        pass
    return rules


def is_public_xet(parsed):
    """Return True if the URL is a public (unauthenticated) Xet request."""
    qs = parse_qs(parsed.query)
    user_id = qs.get("user_id", [""])[0]
    xet_uid = qs.get("X-Xet-Cas-Uid", [""])[0]
    return user_id == "public" and xet_uid == "public"


def store_id_for_url(url):
    """Return a canonical StoreID for the given URL, or None."""
    parsed = urlsplit(url)

    # --- HF/Xet public content-addressed CDN ---
    m = XET_RE.match(url)
    if m:
        bridge_id = m.group(2).lower()
        content_sha = m.group(3).lower()

        # All URLs here are already filtered by Squid's ACLs
        # (cache_connect / cache_sni), so no need to re-check auth.

        # Check learned rules first (they may have a preferred key format).
        rules = load_rules()
        learned = rules.get((bridge_id, content_sha))
        if learned:
            return learned

        return f"hf-xet://{bridge_id}/{content_sha}"

    # --- Stable HF resolve URL ---
    m = HF_RESOLVE_RE.match(url)
    if m:
        org, repo, rev, path = m.groups()
        return f"hf-resolve://{org}/{repo}/{rev}/{path}"

    # --- GitHub release asset ---
    m = GITHUB_RELEASE_RE.match(url)
    if m:
        owner, repo, tag, filename = m.groups()
        return f"github-release://{owner}/{repo}/{tag}/{filename}"

    # --- GitHub objects redirect target ---
    m = GITHUB_OBJECTS_RE.match(url)
    if m:
        # Keep the stable path portion; discard query string (signatures).
        stable_path = m.group(1).split("?")[0]
        return f"github-objects://{stable_path}"

    return None


# ---------------------------------------------------------------------------
# Main loop (concurrency=0: one URL per line)
# ---------------------------------------------------------------------------

def main():
    for line in sys.stdin:
        try:
            raw = line.strip()
            if not raw:
                print("ERR", flush=True)
                continue

            # Squid sends the URL as the first whitespace-delimited token.
            url = raw.split()[0]

            sid = store_id_for_url(url)
            if sid:
                print(f"OK store-id={sid}", flush=True)
            else:
                print("ERR", flush=True)
        except Exception:
            # Log the error to stderr (Squid captures this in cache.log)
            # and return ERR so the request proceeds without a cache key rewrite.
            import traceback
            traceback.print_exc(file=sys.stderr)
            print("ERR", flush=True)


if __name__ == "__main__":
    main()
