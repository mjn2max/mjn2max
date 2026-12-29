"""Check every link and image in the README. Prints a Markdown report.

Exits 1 if something is broken. Sites that answer but refuse automated
requests (401, 403, 429) are listed as unverified, not broken.
"""
import html
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BLOCKED = {401, 403, 429}


def targets(text):
    found = re.findall(r'(?:href|src|srcset)="([^"]+)"', text)
    found += re.findall(r"\]\(([^)\s]+)\)", text)
    return sorted({html.unescape(t) for t in found if not t.startswith(("mailto:", "#"))})


def sanitize_detail(value):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(value)).strip()[:120]


def check(target, attempts=3, wait=5):
    """Return (status, detail), where status is ok, blocked or broken."""
    if not re.match(r"https?://", target):
        exists = (ROOT / target.lstrip("/")).is_file()
        return ("ok", "") if exists else ("broken", "file not found")
    detail = ""
    for attempt in range(attempts):
        if attempt:
            time.sleep(wait)
        request = urllib.request.Request(target, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                if not response.geturl().startswith(("https://", "http://")):
                    return "broken", "unexpected redirect scheme"
                return "ok", ""
        except urllib.error.HTTPError as error:
            if error.code in BLOCKED:
                return "blocked", f"HTTP {error.code}"
            detail = f"HTTP {error.code}"
        except Exception as error:
            detail = sanitize_detail(getattr(error, "reason", error))
    return "broken", detail


def main(readme):
    links = targets(readme.read_text(encoding="utf-8"))
    if not links:
        sys.exit("No links found in the README")
    with ThreadPoolExecutor(8) as pool:
        results = list(zip(links, pool.map(check, links)))
    broken = [(t, d) for t, (s, d) in results if s == "broken"]
    blocked = [(t, d) for t, (s, d) in results if s == "blocked"]
    if broken:
        print("These links or images in the README are broken:\n")
        print("\n".join(f"- {t} ({d})" for t, d in broken))
    else:
        print(f"No broken links among {len(links)} checked.")
    if blocked:
        print("\nCould not verify (the site refuses automated checks):\n")
        print("\n".join(f"- {t} ({d})" for t, d in blocked))
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "README.md"))
