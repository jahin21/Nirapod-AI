"""Nirapod AI threat-intelligence layer (no API keys needed).

Signals added on top of the model and rules:
  * Domain age from public RDAP registration records (newly registered domains are a strong phishing signal).
  * Live OpenPhish community feed lookup (refreshed every 6 hours in the background).
  * Shared-hosting platform awareness (age is not meaningful for x.pages.dev, x.vercel.app, ...).

Every lookup is cached, time-limited and fails open: if a source is unreachable the scan continues without it
and never treats the missing check as a safe signal.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlparse

UA = "NirapodAI/1.1 (+https://github.com/jahin21/Nirapod-AI)"
RDAP_TIMEOUT = float(os.environ.get("NIRAPOD_RDAP_TIMEOUT", "4"))
FEED_URL = "https://openphish.com/feed.txt"
FEED_REFRESH_SECONDS = 6 * 3600
ENABLED = os.environ.get("NIRAPOD_THREAT_INTEL", "on").lower() not in ("0", "off", "false", "no")

PLATFORMS = (
    "github.io", "vercel.app", "netlify.app", "pages.dev", "workers.dev", "web.app", "firebaseapp.com", "weebly.com",
    "wixsite.com", "blogspot.com", "glitch.me", "herokuapp.com", "onrender.com", "replit.dev", "repl.co", "square.site",
    "godaddysites.com", "webflow.io", "framer.app", "framer.website", "carrd.co", "ipfs.io", "dweb.link", "r2.dev",
    "amazonaws.com", "azurewebsites.net", "windows.net", "cloudfront.net", "appspot.com", "wordpress.com",
    "000webhostapp.com", "mystrikingly.com", "jimdosite.com", "notion.site", "canva.site", "gitbook.io",
    "mailchimpsites.com", "sharepoint.com", "translate.goog", "googleapis.com", "surge.sh", "fly.dev", "railway.app",
    "deno.dev", "ngrok.io", "ngrok-free.app", "trycloudflare.com", "yolasite.com", "site123.me", "webnode.page",
    "tilda.ws", "start.page", "linktr.ee", "telegra.ph", "typedream.app", "ukit.me", "lovable.app", "bolt.host",
    # More free hosting and website-builder services seen hosting phishing kits.
    "amplifyapp.com", "amplify.app", "beget.app", "uber.space", "wpdns.site", "fwh.is", "webdirecto.com",
    "wcomhost.com", "rf.gd", "epizy.com", "infinityfreeapp.com", "free.nf", "great-site.net", "42web.io",
    "byethost.com", "weeblysite.com", "wixstudio.com", "my.canva.site", "codesandbox.io", "csb.app",
    "stackblitz.io", "pantheonsite.io", "kinsta.cloud", "myshopify.com", "hostingersite.com", "webcindario.com",
    "altervista.org", "tripod.com", "freehostia.com", "ucoz.net", "github.dev", "gitlab.io", "bitbucket.io",
    "pythonanywhere.com", "vercel.sh", "cyclic.app", "render.com", "qrcodechimp.page", "sites.google.com",
)


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().strip(".")


def on_platform(url: str) -> bool:
    host = host_of(url)
    return any(host == p or host.endswith("." + p) for p in PLATFORMS)


def registered_domain(host: str) -> str:
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    if len(parts[-1]) == 2 and parts[-2] in {"com", "net", "org", "edu", "gov", "co", "ac", "or", "go", "gen"}:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


# ---------------- domain age (RDAP) ----------------
# Registry RDAP servers are found through the IANA bootstrap file and queried directly
# (faster than a redirector, and not subject to its shared rate limit).
_bootstrap: dict[str, str] = {}
_bootstrap_at = 0.0


def _rdap_base(tld: str) -> str | None:
    global _bootstrap, _bootstrap_at
    if not _bootstrap or time.time() - _bootstrap_at > 24 * 3600:
        try:
            req = urllib.request.Request("https://data.iana.org/rdap/dns.json", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.loads(r.read().decode("utf-8"))
            mapping = {}
            for tlds, urls in data.get("services", []):
                base = next((u for u in urls if u.startswith("https://")), urls[0] if urls else None)
                for t in tlds:
                    mapping[t.lower()] = base
            if mapping:
                _bootstrap, _bootstrap_at = mapping, time.time()
        except Exception:
            _bootstrap_at = time.time() - 23 * 3600  # retry within the hour
    return _bootstrap.get(tld)

_age_cache: dict[str, tuple[float, int | None]] = {}
_age_lock = threading.Lock()
AGE_TTL = 24 * 3600


def domain_age_days(url: str) -> int | None:
    """Days since the registered domain was created, or None when unknown/not applicable."""
    if not ENABLED or on_platform(url):
        return None
    host = host_of(url)
    if not host or host.replace(".", "").isdigit() or ":" in host:
        return None
    dom = registered_domain(host)
    now = time.time()
    with _age_lock:
        hit = _age_cache.get(dom)
        if hit and now - hit[0] < AGE_TTL:
            return hit[1]
    age = None
    try:
        base = _rdap_base(dom.rsplit(".", 1)[-1]) or "https://rdap.org/"
        req = urllib.request.Request(base.rstrip("/") + f"/domain/{dom}",
                                     headers={"User-Agent": UA, "Accept": "application/rdap+json"})
        with urllib.request.urlopen(req, timeout=RDAP_TIMEOUT) as r:
            data = json.loads(r.read(300_000).decode("utf-8", "replace"))
        reg = next((e.get("eventDate") for e in data.get("events", []) if e.get("eventAction") == "registration"), None)
        if reg:
            created = datetime.fromisoformat(reg.replace("Z", "+00:00"))
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            age = max(0, (datetime.now(timezone.utc) - created).days)
    except Exception:
        age = None
    with _age_lock:
        _age_cache[dom] = (now, age)
        if len(_age_cache) > 20_000:
            _age_cache.clear()
    return age


# ---------------- OpenPhish live feed ----------------
_feed_urls: set[str] = set()
_feed_hosts: set[str] = set()
_feed_loaded_at = 0.0
_feed_lock = threading.Lock()


def _refresh_feed() -> None:
    global _feed_urls, _feed_hosts, _feed_loaded_at
    try:
        req = urllib.request.Request(FEED_URL, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            lines = [l.strip() for l in r.read(5_000_000).decode("utf-8", "replace").splitlines() if l.strip().startswith("http")]
        urls = {l.rstrip("/").lower() for l in lines}
        hosts = {host_of(l) for l in lines if not on_platform(l)}  # never block a whole shared platform
        with _feed_lock:
            _feed_urls, _feed_hosts, _feed_loaded_at = urls, hosts, time.time()
    except Exception:
        with _feed_lock:
            _feed_loaded_at = time.time() - FEED_REFRESH_SECONDS + 600  # retry in 10 minutes


def _feed_worker() -> None:
    while True:
        _refresh_feed()
        time.sleep(60)
        while time.time() - _feed_loaded_at < FEED_REFRESH_SECONDS:
            time.sleep(300)


def start_background_feed() -> None:
    if ENABLED and os.environ.get("NIRAPOD_OPENPHISH", "on").lower() not in ("0", "off", "false", "no"):
        threading.Thread(target=_feed_worker, name="openphish-feed", daemon=True).start()


def in_phishing_feed(url: str) -> bool:
    if not ENABLED:
        return False
    with _feed_lock:
        if not _feed_urls:
            return False
        if url.rstrip("/").lower() in _feed_urls:
            return True
        host = host_of(url)
        return bool(host) and host in _feed_hosts


def feed_status() -> str:
    with _feed_lock:
        return f"loaded ({len(_feed_urls)} URLs)" if _feed_urls else "not loaded"
