"""Collect an INDEPENDENT fresh test set (needs internet). Run from backend.
Phishing: today's OpenPhish community feed, minus every URL in the old feed.
Legitimate: same-site links WITH PATHS from Tranco sites that were NOT used in the
original 106-homepage set or the PhiUSIIL training data (robots.txt respected).
Writes datasets/validation/fresh_phish_<date>.txt and fresh_legit_<date>.txt."""
import csv, re, sys, time, urllib.request, urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlparse
sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_url_candidate as v

VAL = Path(__file__).resolve().parent / "datasets" / "validation"
UA = "NirapodAI-research-crawler/1.0 (academic evaluation; contact jahin2019@gmail.com)"
TODAY = date.today().strftime("%Y%m%d")

def get(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(400_000).decode("utf-8", "replace")

excl = v.training_domains()
old_legit = {v.domain(u) for u in v.legitimate_urls(excl)[:106]}
old_feed = set((VAL / "openphish-feed.txt").read_text(encoding="utf-8", errors="replace").split())

feed = [u.strip() for u in get("https://openphish.com/feed.txt", 30).split() if u.strip().startswith("http")]
fresh_ph = sorted({u for u in feed if u not in old_feed})
(VAL / f"fresh_phish_{TODAY}.txt").write_text("\n".join(fresh_ph), encoding="utf-8")
print("fresh phishing URLs:", len(fresh_ph))

with open(VAL / "top-1m.csv", newline="") as f:
    ranked = [row[1] for row in csv.reader(f) if len(row) > 1]
candidates = [d for d in ranked[:3000] if d not in old_legit and d not in excl][:350]

def crawl(d):
    base = f"https://{d}/"
    try:
        rp = urllib.robotparser.RobotFileParser()
        rp.parse(get(urljoin(base, "/robots.txt"), 6).splitlines())
    except Exception:
        rp = None
    try:
        if rp and not rp.can_fetch(UA, base):
            return []
        html = get(base)
    except Exception:
        return []
    picked = []
    for href in re.findall(r'href=["\']([^"\'#]+)', html):
        u = urljoin(base, href); p = urlparse(u)
        if p.scheme == "https" and p.hostname and (p.hostname == d or p.hostname.endswith("." + d)) and len(p.path) > 1:
            if (rp is None or rp.can_fetch(UA, u)) and u not in picked:
                picked.append(u)
        if len(picked) >= 2:
            break
    return picked

with ThreadPoolExecutor(max_workers=12) as ex:
    legit = [u for lst in ex.map(crawl, candidates) for u in lst]
(VAL / f"fresh_legit_{TODAY}.txt").write_text("\n".join(legit), encoding="utf-8")
print("fresh legitimate URLs with paths:", len(legit), "from", len({v.domain(u) for u in legit}), "sites")
