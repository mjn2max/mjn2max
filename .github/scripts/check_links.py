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
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BLOCKED = {401, 403, 429}
HEAD_FALLBACK = {405, 501}


def targets(text):
    found = re.findall(r'(?:href|src|srcset)="([^"]+)"', text)
    found += re.findall(r"\]\(([^)\s]+)\)", text)
    return sorted({html.unescape(t) for t in found if not t.startswith(("mailto:", "#"))})


def sanitize_detail(value):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(value)).strip()[:120]


def check_assets(readme_text):
    """Verify every <img> has integer width/height and every SVG under icons/ is valid and used."""
    issues = []
    for tag in re.findall(r"<img\b[^>]*>", readme_text):
        if not re.search(r'\bwidth="\d+"', tag) or not re.search(r'\bheight="\d+"', tag):
            issues.append(("README <img>", "missing integer width or height"))
    icons_dir = ROOT / "icons"
    if icons_dir.is_dir():
        for svg in sorted(icons_dir.rglob("*.svg")):
            rel = svg.relative_to(ROOT).as_posix()
            try:
                ET.parse(svg)
            except Exception as error:
                issues.append((rel, f"invalid XML: {sanitize_detail(error)}"))
            if f'"{rel}"' not in readme_text:
                issues.append((rel, "orphaned SVG not referenced in README.md"))
    return issues


def check(target, attempts=3, wait=5):
    """Return (status, detail), where status is ok, blocked or broken."""
    if not re.match(r"https?://", target):
        exists = (ROOT / target.lstrip("/")).is_file()
        return ("ok", "") if exists else ("broken", "file not found")
    detail = ""
    for attempt in range(attempts):
        if attempt:
            time.sleep(wait)
        for method in ("HEAD", "GET"):
            request = urllib.request.Request(target, headers={"User-Agent": "Mozilla/5.0"}, method=method)
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    if not response.geturl().startswith(("https://", "http://")):
                        return "broken", "unexpected redirect scheme"
                    return "ok", ""
            except urllib.error.HTTPError as error:
                if method == "HEAD" and error.code in HEAD_FALLBACK:
                    continue
                if error.code in BLOCKED:
                    return "blocked", f"HTTP {error.code}"
                detail = f"HTTP {error.code}"
                break
            except Exception as error:
                detail = sanitize_detail(getattr(error, "reason", error))
                break
    return "broken", detail


def main(readme):
    readme_text = readme.read_text(encoding="utf-8")
    links = targets(readme_text)
    if not links:
        sys.exit("No links found in the README")
    with ThreadPoolExecutor(8) as pool:
        results = list(zip(links, pool.map(check, links)))
    broken = [(t, d) for t, (s, d) in results if s == "broken"]
    broken += check_assets(readme_text)
    blocked = [(t, d) for t, (s, d) in results if s == "blocked"]
    if broken:
        print("These links, images, or assets in the README have issues:\n")
        print("\n".join(f"- {t} ({d})" for t, d in broken))
    else:
        print(f"No broken links or asset issues among {len(links)} checked.")
    if blocked:
        print("\nCould not verify (the site refuses automated checks):\n")
        print("\n".join(f"- {t} ({d})" for t, d in blocked))
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "README.md"))
