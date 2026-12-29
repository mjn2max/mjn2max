"""Save the README's activity cards into icons/cards.

A card is replaced only by a complete, valid SVG with no scripts or outside
links, so if a service is down or misbehaves the last good copy stays. Exits 1
if any card could not be refreshed.
"""
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

USER = "mjn2max"
OUT = Path(__file__).resolve().parents[2] / "icons" / "cards"
ACTIVITY = "https://github-profile-summary-cards.vercel.app/api/cards/profile-details?"
STREAK = "https://github-readme-streak-stats.herokuapp.com/?"
MAX_BYTES = 256 * 1024
BLOCKED_TAGS = {
    "script", "foreignobject", "iframe", "embed", "object",
    "meta", "link", "a", "animate", "set", "animatetransform", "animatemotion",
}


def streak(background, line, accent, text, dates):
    return STREAK + urlencode({
        "user": USER, "background": background, "border": line, "stroke": line,
        "ring": accent, "fire": accent, "currStreakLabel": accent,
        "currStreakNum": text, "sideNums": text, "sideLabels": text, "dates": dates,
    })


# File name: (URL, text that a complete card contains)
CARDS = {
    "activity-light.svg": (ACTIVITY + urlencode({"username": USER, "theme": "github"}), "Contributions on GitHub"),
    "activity-dark.svg": (ACTIVITY + urlencode({"username": USER, "theme": "github_dark"}), "Contributions on GitHub"),
    "streak-light.svg": (streak("FFFFFF", "D0D7DE", "0969DA", "24292F", "57606A"), "Longest Streak"),
    "streak-dark.svg": (streak("0D1117", "30363D", "58A6FF", "E6EDF3", "8B949E"), "Longest Streak"),
}


def check_safe(root):
    """Raise ValueError if the SVG has scripts, event handlers, or external/unsafe refs."""
    for element in root.iter():
        name = str(element.tag).rpartition("}")[2].lower()
        if name in BLOCKED_TAGS:
            raise ValueError(f"the card contains <{name}>")
        for key, value in element.attrib.items():
            key = key.rpartition("}")[2].lower()
            val = value.strip()
            if key.startswith("on"):
                raise ValueError(f"the card contains an {key} handler")
            if re.search(r"^\s*(?:javascript|vbscript|data):", val, re.I):
                raise ValueError(f"the card contains an unsafe URI in {key}")
            if key in {"href", "src"} and not val.startswith("#"):
                raise ValueError("the card links outside itself")
        styles = " ".join([element.text or "" if name == "style" else "", *element.attrib.values()])
        if re.search(r"@import|url\((?!\s*['\"]?#)|javascript:|vbscript:|expression\(", styles, re.I):
            raise ValueError("the card loads something from outside itself")


def minify_svg(body):
    """Strip XML comments and inter-tag whitespace safely without altering text nodes."""
    text = body.decode("utf-8")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r">\s+<", "><", text.strip())
    return text.encode("utf-8")


def fetch(url, expected):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        if not response.geturl().startswith("https://"):
            raise ValueError("redirected to a non-HTTPS URL")
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("the card exceeds maximum allowed size")
    if re.search(rb"<!(?:DOCTYPE|ENTITY)\b", body, re.I):
        raise ValueError("the card contains XML DOCTYPE/ENTITY declarations")
    root = ET.fromstring(body)
    if not root.tag.endswith("svg") or expected not in "".join(root.itertext()):
        raise ValueError("the response is not a complete card")
    check_safe(root)
    return minify_svg(body)


def update(item, attempts=3, wait=5):
    name, (url, expected) = item
    for attempt in range(attempts):
        if attempt:
            time.sleep(wait)
        try:
            body = fetch(url, expected)
        except Exception as error:
            problem = error
            continue
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / name).write_bytes(body)
        print(f"updated {name}")
        return True
    safe_problem = re.sub(r"[\r\n]+", " ", str(problem))[:200]
    print(f"::error::kept the old {name}: {safe_problem}")
    return False


if __name__ == "__main__":
    with ThreadPoolExecutor() as pool:
        results = list(pool.map(update, CARDS.items()))
    sys.exit(0 if all(results) else 1)
