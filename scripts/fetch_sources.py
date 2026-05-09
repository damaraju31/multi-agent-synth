"""Download and hash-verify CrowdStrike corpus sources.

Idempotent: re-running skips files whose SHA-256 matches the manifest.
Sends a browser User-Agent on every request (homeland.house.gov and
cisa.gov return 403 to bare HTTP clients — verified 2026-05-08).
Falls back to Internet Archive for any URL that still 403s or fails.
"""

import hashlib
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx
import trafilatura

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stderr,
)
log = logging.getLogger(__name__)

SOURCES_DIR = Path("data/sources")
MANIFEST_PATH = SOURCES_DIR / "manifest.json"

# Browser-mimicking User-Agent for sites that block automated clients
BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# Internet Archive prefix for fallbacks
IA_PREFIX = "https://web.archive.org/web/2024*/"

# Corpus definition
# fmt: off
SOURCES: list[dict] = [
    # PDFs
    {
        "id": "M1",
        "kind": "pdf",
        "url": "https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf",
        "filename": "crowdstrike-rca-full.pdf",
        "ia_fallback": True,
    },
    {
        "id": "M2",
        "kind": "pdf",
        "url": "https://www.crowdstrike.com/wp-content/uploads/2024/08/Executive-Summary_Root-Cause-Analysis_Channel-File-291.pdf",
        "filename": "crowdstrike-rca-executive-summary.pdf",
        # Fallback to CrowdStrike Tech Alert PDF if M2 is just a stub (2 pages per verification-D)
        "fallback_url": "https://www.crowdstrike.com/wp-content/uploads/2024/07/Tech-Alert-Windows-crashes-related-to-Falcon-Sensor-2024-07-19.pdf",
        "ia_fallback": True,
    },
    {
        "id": "M3",
        "kind": "pdf",
        "url": "https://homeland.house.gov/wp-content/uploads/2024/09/2024-09-24-HRG-CIP-Testimony-Meyers.pdf",
        "filename": "meyers-testimony-homeland-security.pdf",
        # homeland.house.gov returns 403 to bare clients — IA fallback required
        "ia_fallback": True,
    },
    # Web pages (save raw HTML for the web adapter)
    {
        "id": "M4",
        "kind": "web",
        "url": "https://www.microsoft.com/en-us/security/blog/2024/07/27/windows-security-best-practices-for-integrating-and-managing-security-tools/",
        "filename": "microsoft-security-blog-weston.html",
        "ia_fallback": True,
    },
    {
        "id": "M5",
        "kind": "web",
        "url": "https://www.cisa.gov/news-events/alerts/2024/07/19/widespread-it-outage-due-crowdstrike-update",
        "filename": "cisa-advisory.html",
        # cisa.gov returns 403 to bare clients — IA fallback required
        "ia_fallback": True,
    },
    {
        "id": "M6",
        "kind": "web",
        "url": "https://en.wikipedia.org/wiki/2024_CrowdStrike-related_IT_outages",
        "filename": "wikipedia-crowdstrike-outages.html",
        "ia_fallback": False,
    },
    {
        "id": "M7",
        "kind": "web",
        "url": "https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/",
        "filename": "crowdstrike-preliminary-pir.html",
        "ia_fallback": True,
    },
    {
        "id": "M8",
        "kind": "web",
        "url": "https://www.techtarget.com/whatis/feature/Explaining-the-largest-IT-outage-in-history-and-whats-next",
        "filename": "techtarget-crowdstrike-retrospective.html",
        "ia_fallback": True,
    },
]
# fmt: on


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def load_manifest() -> dict:
    if MANIFEST_PATH.exists():
        with MANIFEST_PATH.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    return {"fetched_at": "", "sources": []}


def save_manifest(manifest: dict) -> None:
    manifest["fetched_at"] = datetime.now(UTC).isoformat()
    with MANIFEST_PATH.open("w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    log.info("Manifest saved to %s", MANIFEST_PATH)


def already_fetched(manifest: dict, source_id: str, dest_path: Path) -> tuple[bool, str]:
    """Return (is_current, existing_sha256) if file is present and hash matches manifest."""
    if not dest_path.exists():
        return False, ""
    existing_sha = sha256_file(dest_path)
    for entry in manifest.get("sources", []):
        if entry["id"] == source_id and entry.get("sha256") == existing_sha:
            return True, existing_sha
    return False, existing_sha


def fetch_pdf(url: str, dest_path: Path, ia_fallback: bool) -> tuple[bytes | None, str]:
    """Download a PDF with browser UA. Returns (bytes, fetched_via)."""
    headers = {"User-Agent": BROWSER_UA}

    for attempt_url, via in [(url, "direct"), (IA_PREFIX + url if ia_fallback else None, "internet_archive")]:
        if attempt_url is None:
            continue
        try:
            log.info("Fetching PDF %s via %s", attempt_url, via)
            resp = httpx.get(attempt_url, headers=headers, follow_redirects=True, timeout=60)
            if resp.status_code == 200 and len(resp.content) > 1000:
                return resp.content, via
            log.warning("PDF fetch %s → HTTP %d (size=%d)", attempt_url, resp.status_code, len(resp.content))
        except Exception as exc:
            log.warning("PDF fetch %s failed: %s", attempt_url, exc)

    return None, "failed"


def fetch_web(url: str, dest_path: Path, ia_fallback: bool) -> tuple[str | None, str]:
    """Download a web page. Uses trafilatura.fetch_url (sets compliant UA). Returns (html, fetched_via)."""
    for attempt_url, via in [(url, "direct"), (IA_PREFIX + url if ia_fallback else None, "internet_archive")]:
        if attempt_url is None:
            continue
        try:
            log.info("Fetching web %s via %s", attempt_url, via)
            # trafilatura.fetch_url sets a compliant UA automatically
            html = trafilatura.fetch_url(attempt_url)
            if html and len(html) > 500:
                return html, via
            # Try httpx with browser UA as fallback within the same URL
            resp = httpx.get(attempt_url, headers={"User-Agent": BROWSER_UA}, follow_redirects=True, timeout=60)
            if resp.status_code == 200 and len(resp.text) > 500:
                return resp.text, via
            log.warning("Web fetch %s → HTTP %d", attempt_url, resp.status_code)
        except Exception as exc:
            log.warning("Web fetch %s failed: %s", attempt_url, exc)

    return None, "failed"


def main() -> None:
    manifest = load_manifest()
    existing_ids = {e["id"] for e in manifest.get("sources", [])}  # noqa: F841

    for source in SOURCES:
        source_id = source["id"]
        kind = source["kind"]
        url = source["url"]
        filename = source["filename"]
        ia_fallback = source.get("ia_fallback", False)

        dest_dir = SOURCES_DIR / kind
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / filename

        # Check idempotency
        is_current, existing_sha = already_fetched(manifest, source_id, dest_path)
        if is_current:
            log.info("SKIP %s — already present with matching hash", source_id)
            continue

        log.info("Fetching %s (%s)...", source_id, kind)

        fetched_via = "failed"
        content_bytes: bytes | None = None
        content_str: str | None = None

        if kind == "pdf":
            data, fetched_via = fetch_pdf(url, dest_path, ia_fallback)
            if data is None and "fallback_url" in source:
                log.info("Trying fallback PDF URL for %s", source_id)
                data, fetched_via = fetch_pdf(source["fallback_url"], dest_path, ia_fallback)
            content_bytes = data
        elif kind == "web":
            html, fetched_via = fetch_web(url, dest_path, ia_fallback)
            content_str = html
        else:
            log.warning("Unknown kind %r for %s — skipping", kind, source_id)
            continue

        if content_bytes is None and content_str is None:
            log.error("FAILED to fetch %s from %s (and fallbacks) — skipping", source_id, url)
            continue

        # Write to disk
        if content_bytes is not None:
            dest_path.write_bytes(content_bytes)
            file_bytes = len(content_bytes)
        else:
            dest_path.write_text(content_str, encoding="utf-8")  # type: ignore[arg-type]
            file_bytes = len(content_str.encode("utf-8"))  # type: ignore[union-attr]

        sha = sha256_file(dest_path)
        log.info("Saved %s → %s (%d bytes, sha256=%s...)", source_id, dest_path, file_bytes, sha[:12])

        # Update manifest entry
        new_entry = {
            "id": source_id,
            "kind": kind,
            "url": url,
            "filename": filename,
            "sha256": sha,
            "fetched_via": fetched_via,
            "bytes": file_bytes,
        }

        # Replace or append
        manifest["sources"] = [e for e in manifest.get("sources", []) if e["id"] != source_id]
        manifest["sources"].append(new_entry)

        save_manifest(manifest)

    # Register the synthetic JSON log if it exists
    jsonlog_path = SOURCES_DIR / "jsonlog" / "falcon-events.json"
    if jsonlog_path.exists():
        jsonlog_sha = sha256_file(jsonlog_path)
        already_registered = any(
            e["id"] == "L1" and e.get("sha256") == jsonlog_sha
            for e in manifest.get("sources", [])
        )
        if not already_registered:
            jsonlog_entry = {
                "id": "L1",
                "kind": "jsonlog",
                "url": "",
                "filename": "falcon-events.json",
                "sha256": jsonlog_sha,
                "fetched_via": "synthetic",
                "bytes": jsonlog_path.stat().st_size,
            }
            manifest["sources"] = [e for e in manifest.get("sources", []) if e["id"] != "L1"]
            manifest["sources"].append(jsonlog_entry)
            log.info("Registered synthetic JSON log as L1 in manifest")
    else:
        log.warning("Synthetic JSON log not found at %s — run generate_synthetic_log.py first", jsonlog_path)

    # Sort manifest by id for determinism
    manifest["sources"].sort(key=lambda e: e["id"])
    save_manifest(manifest)

    # Summary
    counts_by_kind: dict[str, int] = {}
    for entry in manifest.get("sources", []):
        counts_by_kind[entry["kind"]] = counts_by_kind.get(entry["kind"], 0) + 1

    print("\n=== Fetch complete ===")
    for k, v in sorted(counts_by_kind.items()):
        print(f"  {k}: {v} sources")
    print(f"  manifest: {MANIFEST_PATH}")


if __name__ == "__main__":
    main()
