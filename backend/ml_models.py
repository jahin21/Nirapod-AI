import ipaddress
import math
import os
import re
import socket
import json
from pathlib import Path
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from difflib import SequenceMatcher
from urllib.error import HTTPError, URLError
import threat_intel
from urllib.parse import urlencode
from urllib.request import urlopen
from urllib.parse import urlparse

from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

try:
    import joblib
except ImportError:  # scikit-learn currently installs joblib transitively.
    joblib = None


MODEL_DIR = Path(__file__).resolve().parent / "models"
MODEL_MANIFEST = MODEL_DIR / "model_manifest.json"

SUSPICIOUS_WORDS = (
    "login",
    "verify",
    "secure",
    "account",
    "update",
    "bank",
    "password",
    "wallet",
    "confirm",
)

SHORTENERS = (
    "bit.ly", "bitly.com", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "v.gd", "cutt.ly", "rb.gy",
    "shorturl.at", "shorturl.asia", "tiny.cc", "t.ly", "s.id", "rebrand.ly", "bl.ink", "buff.ly", "lnkd.in",
    "u.to", "clck.ru", "qrco.de", "short.io", "shorte.st", "adf.ly", "tiny.one", "surl.li", "urlz.fr",
    "shrtco.de", "x.gd", "inx.lv", "l.ead.me", "s.free.fr", "chilp.it", "soo.gd", "cli.re", "kutt.it",
)

# Brands phished often enough to check by name (exact word match only, no fuzzy match), with the
# domains each brand really uses. A brand's name on any other domain is treated as impersonation.
PHISHED_BRANDS = {
    "roblox": {"roblox.com", "rbxcdn.com", "rbx.com"},
    "netflix": {"netflix.com", "netflix.net", "nflxvideo.net", "nflxext.com", "nflximg.net"},
    "steam": {"steampowered.com", "steamcommunity.com", "steamstatic.com", "steamgames.com"},
    "binance": {"binance.com", "binance.us", "bnbstatic.com"},
    "coinbase": {"coinbase.com", "cbhq.net"},
    "metamask": {"metamask.io"},
    "docusign": {"docusign.com", "docusign.net"},
    "dropbox": {"dropbox.com", "dropboxusercontent.com", "db.tt"},
    "linkedin": {"linkedin.com", "licdn.com", "lnkd.in"},
    "icloud": {"icloud.com", "apple.com"},
    "outlook": {"outlook.com", "live.com", "microsoft.com", "office.com"},
    "office365": {"office.com", "microsoft.com", "office365.com"},
    "onedrive": {"onedrive.com", "live.com", "microsoft.com"},
    "sharepoint": {"sharepoint.com", "microsoft.com"},
    "nubank": {"nubank.com.br"},
    "shopee": {"shopee.com", "shopee.com.my", "shopee.co.id", "shopee.sg", "shopee.ph", "shopee.vn", "shopee.co.th", "shopee.tw", "shopee.com.br"},
    "lazada": {"lazada.com", "lazada.com.my", "lazada.sg", "lazada.co.id", "lazada.co.th", "lazada.com.ph", "lazada.vn"},
    "tiktok": {"tiktok.com", "tiktokcdn.com", "tiktokv.com"},
    "telegram": {"telegram.org", "telegram.me", "t.me"},
}
# Short or ambiguous bank and service names: matched as a whole word only, in a subdomain or path.
PATH_BRAND_WORDS = set(PHISHED_BRANDS) | {
    "paypal", "facebook", "instagram", "whatsapp", "amazon", "apple", "microsoft", "google", "maybank",
    "bnp", "bnpp", "dkb", "ubs", "hsbc", "cimb", "santander", "barclays", "chase", "wellsfargo", "citibank",
    "adobe", "dhl", "fedex", "usps", "poslaju", "netbank", "ameli", "sparkasse", "postbank", "commbank",
}
CREDENTIAL_WORDS = {
    "login", "log-in", "logon", "signin", "sign-in", "secure", "account", "verify", "verification", "auth",
    "sso", "connexion", "update", "confirm", "password", "passwd", "wallet", "recovery", "unlock", "validate",
    "billing", "payment", "otp", "2fa", "suspended", "identity", "kyc", "seed", "mnemonic",
}

TRUSTED_DOMAINS = {
    "google.com",
    "microsoft.com",
    "apple.com",
    "github.com",
    "wikipedia.org",
    "flutter.dev",
    "upm.edu.my",
    "maybank2u.com.my",
    # Banks and payment providers (their own subdomains such as secure.<bank> are legitimate).
    "maybank.com", "cimb.com.my", "cimbclicks.com.my", "cimb.com", "publicbank.com.my", "pbebank.com",
    "rhbgroup.com", "hlb.com.my", "ambank.com.my", "ambankgroup.com", "bankislam.com", "bankrakyat.com.my",
    "bsn.com.my", "affinbank.com.my", "alliancebank.com.my", "uob.com.my", "ocbc.com.my", "hsbc.com.my",
    "bnm.gov.my", "paynet.my", "duitnow.my", "touchngo.com.my", "boost.com.my", "grab.com",
    "dbs.com.sg", "dbs.com", "ocbc.com", "uob.com.sg", "mas.gov.sg", "hit-pay.com", "paynow.sg",
    "bankofamerica.com", "chase.com", "wellsfargo.com", "citi.com", "capitalone.com", "usbank.com",
    "hsbc.com", "barclays.co.uk", "paypal.com", "stripe.com", "wise.com", "venmo.com", "cash.app",
    "shopee.com.my", "lazada.com.my", "amazon.com",
}

KNOWN_BRANDS = {
    "google": "google.com",
    "microsoft": "microsoft.com",
    "apple": "apple.com",
    "amazon": "amazon.com",
    "paypal": "paypal.com",
    "maybank": "maybank2u.com.my",
    "facebook": "facebook.com",
    "instagram": "instagram.com",
    "whatsapp": "whatsapp.com",
}

# Domains and brand top-level domains operated by the brands themselves. Without
# this list the look-alike rule flagged the brands' own infrastructure
# (for example googlevideo.com or microsoftonline.com) as impersonation.
BRAND_OWNED_DOMAINS = {
    "google": {"google.com", "googlevideo.com", "googleapis.com", "googleusercontent.com",
               "google-analytics.com", "googlesyndication.com", "googledomains.com",
               "googletagmanager.com", "googleadservices.com", "gstatic.com", "youtube.com"},
    "microsoft": {"microsoft.com", "microsoftonline.com", "live.com", "office.com",
                  "outlook.com", "azure.com", "windowsupdate.com", "bing.com"},
    "apple": {"apple.com", "apple-dns.net", "icloud.com", "mzstatic.com", "apple-cloudkit.com"},
    "amazon": {"amazon.com", "amazonaws.com", "amazonvideo.com", "amazon-adsystem.com",
               "amazon.dev", "media-amazon.com", "ssl-images-amazon.com"},
    "paypal": {"paypal.com", "paypalobjects.com"},
    "maybank": {"maybank2u.com.my", "maybank.com"},
    "facebook": {"facebook.com", "facebook.net", "fbcdn.net", "fb.com"},
    "instagram": {"instagram.com", "cdninstagram.com"},
    "whatsapp": {"whatsapp.com", "whatsapp.net"},
}

# Every domain that a listed brand itself operates (login.microsoftonline.com, help.netflix.com).
BRAND_INFRASTRUCTURE = set().union(*BRAND_OWNED_DOMAINS.values(), *PHISHED_BRANDS.values()) - {"t.me", "lnkd.in", "db.tt"}


HIGH_RISK_TLDS = {
    "click", "top", "xyz", "zip", "mov", "work", "support", "country",
    "gq", "tk", "ml", "cf", "ga",
}


def normalize_url(value):
    value = value.strip()
    if not value.startswith(("http://", "https://")):
        value = f"https://{value}"
    return value


def canonical_url(value):
    """Remove formatting artefacts ("www.", trailing slashes, host case) that a
    model can learn as a dataset shortcut. Used only with promoted models that
    were trained on canonicalised URLs (manifest flag url_canonicalisation)."""
    parsed = urlparse(normalize_url(value))
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    query = ("?" + parsed.query) if parsed.query else ""
    return f"{parsed.scheme.lower()}://{host}{parsed.path.rstrip('/')}{query}"


def host_url(value):
    """Website address only (scheme + host). PhiUSIIL's legitimate URLs never
    contain a path, so a model trained on full URLs learns "has a path =
    phishing". Path-level warning signs are handled by the rules instead."""
    parsed = urlparse(canonical_url(value))
    return f"{parsed.scheme}://{(parsed.hostname or '').lower()}"


def url_features(value):
    value = normalize_url(value)
    parsed = urlparse(value)
    host = parsed.hostname or ""
    lowered = value.lower()
    try:
        ipaddress.ip_address(host)
        uses_ip = 1
    except ValueError:
        uses_ip = 0
    return [
        len(value),
        len(host),
        value.count("."),
        value.count("-"),
        value.count("@"),
        value.count("="),
        value.count("%"),
        value.count("/"),
        host.count("."),
        uses_ip,
        int(parsed.scheme != "https"),
        sum(word in lowered for word in SUSPICIOUS_WORDS),
        int(any(shortener in host for shortener in SHORTENERS)),
        int("xn--" in host),
        int(len(parsed.query) > 40),
    ]


# Second-level registry labels under country codes (example.gov.my, example.com.au,
# example.co.uk, example.gc.ca). A production deployment should use the Public Suffix List.
SECOND_LEVEL_LABELS = {
    "com", "net", "org", "edu", "gov", "co", "ac", "mil", "sch", "nic", "biz", "or", "ne", "go",
    "gob", "govt", "gc", "info", "name", "per", "nhs", "police", "ltd", "plc", "asn", "id", "web",
}


# Government, academic and military second levels: registration is restricted, so scammers cannot buy them.
RESTRICTED_SECOND_LEVEL = {"gov", "edu", "ac", "mil", "gc", "go", "govt", "gob", "nhs", "police", "sch"}
REPUTABLE_SECOND_LEVEL = {
    "com.au", "net.au", "org.au", "co.uk", "org.uk", "co.jp", "ne.jp", "or.jp", "com.my", "net.my", "org.my",
    "com.sg", "net.sg", "org.sg", "co.nz", "com.hk", "co.in", "com.cn", "co.za", "co.kr", "com.tw",
    "com.bd", "co.id", "com.ph", "co.th", "com.vn",
}


def registered_domain(host):
    parts = host.lower().strip(".").split(".")
    if len(parts) <= 2:
        return ".".join(parts)
    # Covers the common country-code pattern used by this project (for example,
    # example.com.my). A production deployment should use the Public Suffix List.
    if len(parts[-1]) == 2 and parts[-2] in SECOND_LEVEL_LABELS:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def shannon_entropy(value):
    if not value:
        return 0.0
    return -sum(
        (value.count(character) / len(value))
        * math.log2(value.count(character) / len(value))
        for character in set(value)
    )


@lru_cache(maxsize=1024)
def domain_resolves(host):
    if not host:
        return False
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(socket.getaddrinfo, host, 443)
    try:
        future.result(timeout=0.8)
        return True
    except (socket.gaierror, OSError, TimeoutError):
        return False
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def google_safe_browsing_check(url):
    api_key = os.getenv("GOOGLE_SAFE_BROWSING_API_KEY", "").strip()
    if not api_key:
        return None
    query = urlencode([("urls", url), ("key", api_key)])
    try:
        with urlopen(
            f"https://safebrowsing.googleapis.com/v5/urls:search?{query}",
            timeout=4,
        ) as response:
            data = json.loads(response.read().decode("utf-8"))
        return data.get("threats", [])
    except (HTTPError, URLError, TimeoutError, ValueError):
        return None


URL_SAMPLES = [
    ("https://google.com", 0),
    ("https://wikipedia.org/wiki/Phishing", 0),
    ("https://www.microsoft.com/en-us/security", 0),
    ("https://github.com/openai", 0),
    ("https://upm.edu.my", 0),
    ("https://maybank2u.com.my", 0),
    ("https://apple.com/my", 0),
    ("https://amazon.com/orders", 0),
    ("https://support.google.com/accounts", 0),
    ("https://docs.flutter.dev", 0),
    ("http://192.168.1.8/bank/login", 1),
    ("http://verify-account-now.example.net/login", 1),
    ("https://secure-paypal-confirm.example.org", 1),
    ("http://amaz0n-account-update.example.com", 1),
    ("https://bit.ly/free-bank-reward", 1),
    ("http://185.199.110.153/verify/password", 1),
    ("https://xn--microsft-5za.example/login", 1),
    ("http://account-security-alert.example.xyz", 1),
    ("https://bank-wallet-confirm.example.top/?session=reset-password", 1),
    ("http://free-prize-now.example.click/login", 1),
]

MESSAGE_SAMPLES = [
    ("Your parcel will arrive tomorrow between 2 PM and 5 PM.", 0),
    ("Your appointment is confirmed for Monday.", 0),
    ("The meeting room has changed to Block B.", 0),
    ("Your verification code is 392104. Do not share it.", 0),
    ("Thank you for your payment. View your receipt in the official app.", 0),
    ("Class is cancelled today due to heavy rain.", 0),
    ("Your account is locked! Verify now using this link.", 1),
    ("URGENT: Send your OTP immediately to prevent suspension.", 1),
    ("Congratulations, you won an iPhone. Claim your prize now!", 1),
    ("Police case registered against you. Pay today to avoid arrest.", 1),
    ("Bank security alert: confirm password and card information.", 1),
    ("Your parcel failed. Pay a small redelivery fee at this link.", 1),
    ("Investment guaranteed 300% return. Join our WhatsApp group.", 1),
    ("Final warning! Your wallet will be disabled within one hour.", 1),
    ("Click here to receive your government cash assistance.", 1),
    ("We detected unusual activity. Login at secure-account-update now.", 1),
]


SCAM_RULES = os.environ.get("NIRAPOD_SCAM_RULES", "on").lower() not in ("0", "off", "false", "no")
_MONEY = r"(?:(?:rm|\$|usd|us\$|€|£|৳|tk|bdt|rs\.?|inr)\s?\d[\d,.]*k?|\d[\d,.]*\s?(?:rm|usd|dollars?|ringgit|taka|টাকা))"
SCAM_RETURNS = (
    r"\bguarantee(?:d)?\s+(?:profits?|returns?|income|shares|payouts?|earnings|wins?|winnings)\b|"
    r"\brisk[- ]free\s+(?:investment|profits?|returns?|trading)\b|"
    r"\bdouble\s+your\s+(?:money|investment|crypto|bitcoin|btc|deposit)\b|"
    r"\b\d{1,3}\s?%\s+(?:daily|weekly|monthly|per day|per week|a day|a week)\s+(?:returns?|profits?|interest)\b|"
    r"\b(?:invest|deposit|send)\s+" + _MONEY + r".{0,80}?\b(?:get|receive|make|earn|return|back)\b.{0,30}?" + _MONEY + r"|"
    r"\b(?:make|earn)\s+" + _MONEY + r"\s+(?:in|within)\s+(?:just\s+)?\d+\s+(?:hours?|days?|weeks?|months?)\b|"
    r"\binvestment\s+(?:offer|opportunity|plan|package)\b|"
    r"\bpulangan\s+(?:dijamin|tinggi|lumayan)\b|\bkeuntungan\s+dijamin\b|\buntung\s+(?:dijamin|besar)\b|"
    r"\bpelaburan\s+(?:dijamin|tanpa\s+risiko)\b|\bgandakan\s+(?:wang|duit)\b|"
    r"(?:নিশ্চিত\s*(?:লাভ|মুনাফা|আয়|আয়)|টাকা\s*দ্বিগুণ|দ্বিগুণ\s*(?:লাভ|টাকা)|বিনিয়োগে\s*নিশ্চিত)"
)
SCAM_JOB = (
    r"\b(?:earn|make|gaji|dapat)\s+" + _MONEY + r"(?:\s?-\s?" + _MONEY + r")?\s+(?:daily|per day|a day|every day|sehari|setiap hari)\b|"
    r"\b(?:like|rate|review)\s+(?:videos?|posts?|products?|hotels?)\b.{0,60}\b(?:earn|commission|paid|rm|\$)|"
    r"\btask\s+commission\b|\bkerja\s+(?:sambilan|dari\s+rumah)\b.{0,60}\b(?:gaji|rm|bayaran)|"
    r"\b(?:work|kerja)\s+from\s+home\b.{0,60}\b(?:earn|rm|\$|income|daily)|"
    r"(?:ঘরে\s*বসে\s*(?:আয়|আয়|ইনকাম)|দৈনিক\s*(?:আয়|আয়|ইনকাম)\s*\d)"
)
SCAM_PAYMENT = (
    r"\b(?:cash\s?app|venmo|zelle|western\s+union|moneygram|gift\s?cards?|itunes\s+cards?|google\s+play\s+cards?|"
    r"steam\s+cards?|usdt|bitcoin|btc|crypto(?:currency)?\s+wallet|wallet\s+address|binance|touch\s?'?n\s?go|duitnow)\b|"
    r"(?:বিকাশ|নগদ|রকেট)"
)

# Unlicensed online gambling / betting promotions (illegal in Malaysia and Singapore and a common
# lead-in to deposit scams). Two separate signals are required so that sports news is not flagged.
SCAM_GAMBLING_TERM = (
    r"\b(?:sports?\s?book|live\s+casino|online\s+casino|casino|slots?\s+(?:game|machine)s?|jackpot|baccarat|"
    r"sic\s?bo|roulette|betting|bet\s+(?:now|online)|odds|toto|4d|lottery|togel|judi(?:\s+online)?|"
    r"mega888|918\s?kiss|scr888|pussy888|xe88|lucky\s?palace)\b|(?:জুয়া|বাজি|ক্যাসিনো)"
)
SCAM_GAMBLING_LURE = (
    r"\b(?:welcome|deposit|sign[- ]?up|first\s+deposit|reload|referral)\s+bonus\b|\bbonus\s+(?:up\s+to\s+)?\d{1,3}\s?%|"
    r"\bfree\s+(?:credit|kredit|bet|spins?)\b|\bkredit\s+percuma\b|\bguarantee(?:d)?\s+(?:payout|win|withdraw\w*)\b|"
    r"\b(?:fast|instant|easy)\s+(?:payout|withdraw\w*|cash\s?out)\b|\bmin(?:imum)?\.?\s+deposit\b|"
    r"\b(?:click|contact|whatsapp|chat|add)\b.{0,40}?\b(?:wa\.me|t\.me|telegram|whatsapp)\b"
)

# Fake marketplace "payment on hold - activate/verify to receive the buyer's money" scams
# (Whatnot, Carousell, Facebook Marketplace, Shopee, eBay sellers).
SCAM_PAYMENT_HOLD = (
    r"\b(?:payments?|funds?|money|transactions?|transfers?)\b.{0,40}?\b(?:on\s+hold|held|pending|declined|frozen|suspended|"
    r"blocked|not\s+(?:released|activated|verified))\b|"
    r"\b(?:declined|processing|pending)\s*/?\s*(?:processing\s+)?payments?\b|"
    r"\bbayaran\b.{0,30}?\b(?:ditahan|tertangguh|disekat)\b"
)
SCAM_PAYMENT_ACTIVATE = (
    r"\b(?:activate|verify|upgrade|unlock|enable)\b.{0,40}?\b(?:instant\s*payment|seller\s+account|business\s+account|"
    r"merchant\s+account|premium\s+account|receiv\w*)\b|"
    r"\binstant\s*payment\s+(?:verification|activation)\b|"
    r"\bto\s+receive\b.{0,40}?\b(?:payments?|funds?|money)\b|"
    r"\b(?:aktifkan|sahkan|naik\s+taraf)\b.{0,30}?\b(?:akaun\s+penjual|terima\s+bayaran)\b"
)
# A company's "support" writing from a free mailbox (support.brand@outlook.com, ...@onmail.com).
FREE_MAIL_SUPPORT = (
    r"\b[\w.+-]*(?:support|help|service|team|admin|security|verif\w*|billing|payments?|authority|official|claims?)"
    r"[\w.+-]*@(?:gmail|googlemail|outlook|hotmail|live|msn|yahoo|ymail|aol|onmail|proton(?:mail)?|pm|gmx|mail|"
    r"yandex|icloud|zoho|tutanota|[\w-]+\.onmicrosoft)\.[a-z.]{2,6}\b"
)

# "Hi Mum, my phone broke, this is my new number, please transfer RM..." impersonation scams.
SCAM_NEW_NUMBER = (
    r"\b(?:new\s+(?:phone\s+)?number|my\s+phone\s+(?:broke|is\s+broken|was\s+stolen|fell|is\s+lost|died)|"
    r"lost\s+my\s+phone|changed\s+my\s+number|nombor\s+baru|telefon\s+(?:rosak|hilang)|"
    r"tukar\s+nombor)\b|(?:নতুন\s*নম্বর|ফোন\s*নষ্ট)"
)
SCAM_MONEY_REQUEST = (
    r"\b(?:transfer|send|bank\s?in|pay|lend|pinjam(?:kan)?|pindah(?:kan)?|hantar(?:kan)?|bayar(?:kan)?|"
    r"masukkan)\b.{0,40}?(?:" + _MONEY + r"|\bmoney\b|\bduit\b|\bwang\b|\baccount\b|\bakaun\b)"
    r"|(?:টাকা\s*(?:পাঠাও|পাঠান|দাও))"
)
SCAM_FAMILY_ADDRESS = (
    r"^\W*(?:hi\s+|hey\s+|hello\s+)?(?:mum|mom|mommy|mother|dad|daddy|father|mak|mama|ibu|ayah|abah|papa|"
    r"bro|sis|uncle|auntie|aunty|grandma|grandpa|nenek|atuk|ammu|abbu|আম্মু|আব্বু)\b"
)

# Fake bill / toll / fine / parcel-fee messages ("smishing"), common in the US, UK and Malaysia.
SCAM_BILL_SUBJECT = (
    r"\b(?:unpaid|outstanding|overdue|pending|unsettled)\s+(?:\w+\s+){0,2}?"
    r"(?:tolls?|bills?|fines?|tickets?|invoices?|fees?|charges?|balance|payment|customs|duty|duties|summons)\b|"
    r"\btoll\s+(?:evasion|violation|bill|notice|balance|charges?|fees?)\b|"
    r"\b(?:e-?z\s?pass|fastrak|sunpass|txtag|peach\s?pass|i-?pass|the\s+toll\s+roads|toll\s+services?)\b|"
    r"\b(?:parcel|package|shipment|delivery)\b.{0,80}?\b(?:customs|redelivery|shipping|delivery|handling)\s+(?:fee|charge|payment)\b|"
    r"\b(?:parcel|package|shipment)\b.{0,60}?\b(?:could\s+not|cannot|can't|was\s+not|unable\s+to)\s+be\s+delivered\b|"
    r"\b(?:traffic|parking|speeding)\s+(?:fine|ticket|violation|summons)\b|"
    r"\b(?:saman|bil|denda)\s+(?:tertunggak|belum\s+(?:dibayar|dijelaskan))\b|"
    r"\b(?:bungkusan|parsel|pakej|barang(?:an)?)\b.{0,60}?\b(?:tertahan|ditahan|disekat|gagal\s+dihantar)\b|"
    r"\bcaj\s+(?:kastam|penghantaran|cukai|penghantaran\s+semula)\b|\b(?:held|stuck|detained)\s+(?:at|in|by)\s+customs\b|"
    r"(?:বকেয়া|বকেয়া)\s*(?:বিল|টোল|জরিমানা)"
)
SCAM_BILL_PRESSURE = (
    r"\blate\s+(?:fees?|charges?|penalt(?:y|ies))\b|\bpenalt(?:y|ies)\b|"
    r"\breported\s+to\s+(?:the\s+)?(?:dmv|credit\s+bureaus?|collections?|police|authorities)\b|"
    r"\b(?:licen[cs]e|registration|vehicle|road\s+tax)\b.{0,40}?\b(?:suspended|revoked|blocked|cancelled|canceled)\b|"
    r"\b(?:within|in\s+the\s+next)\s+\d{1,2}\s*(?:hours?|hrs?|h)\b|\b(?:today|tonight)\s+only\b|"
    r"\bsebelum\s+(?:esok|hari\s+ini|tengah\s+malam|\d)|\bdalam\s+(?:masa\s+)?\d{1,2}\s*jam\b|\bhari\s+ini\s+(?:sahaja|juga)\b|"
    r"\bbefore\s+(?:tomorrow|midnight|tonight)\b|"
    r"\blegal\s+action\b|\bdebt\s+collect\w*|\bdikenakan\s+(?:denda|tindakan)\b|\btindakan\s+undang-undang\b"
)
# "Reply Y, then reopen the message to activate the link" is a known trick to get
# around iMessage/RCS disabling links from unknown senders. Legitimate senders do not do this.
SCAM_LINK_ACTIVATION = (
    r"\breply\s+(?:with\s+)?[\"'“‘]?y(?:es)?[\"'”’]?\b.{0,120}?\b(?:activate|enable|open|click|access)\b.{0,20}?\blink\b|"
    r"\b(?:copy|paste)\s+(?:the\s+|this\s+)?link\s+(?:to|into|in)\s+(?:your\s+)?(?:safari|chrome|browser)\b|"
    r"\b(?:exit|close)\s+(?:the|this)\s+(?:text\s+)?message\s+and\s+(?:open|reopen)\s+it\s+again\b"
)
# Host labels such as "com-" in "getipass.com-ticketot.world" make a site look like a .com address.
FAKE_TLD_LABEL = r"^(?:com|net|org|gov)-[a-z0-9]"
_BARE_TLDS = (
    "com|net|org|info|biz|world|xyz|top|live|shop|click|site|online|icu|vip|cc|io|me|co|us|uk|my|bd|"
    "link|app|store|support|help|services?|cfd|sbs|bond|win|lat|today|life|pro|one|cyou|buzz|rest|monster"
)
BARE_DOMAIN = (
    r"(?<![@\w.-])((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){1,4}(?:" + _BARE_TLDS + r"))"
    r"(/[^\s<>\"']*)?(?![\w@-])"
)


def repair_ocr_urls(text):
    """Re-join links that screen-text reading (OCR) split across lines, e.g.
    'https://getipass.com-' + newline + 'ticketot.world/vip'."""
    previous = None
    while previous != text:
        previous = text
        text = re.sub(
            r"((?:https?://|www\.)[^\s<>\"']*[-./_])[ \t]*\r?\n[ \t]*([A-Za-z0-9])",
            r"\1\2",
            text,
            flags=re.IGNORECASE,
        )
        # Same split when the lines were joined with a space: "https://site.com- rest.world/x".
        text = re.sub(
            r"((?:https?://|www\.)[^\s<>\"']*[-.])[ \t]+([a-z0-9][a-z0-9-]*\.[a-z]{2,}[^\s<>\"']*)",
            r"\1\2",
            text,
            flags=re.IGNORECASE,
        )
    return text


def find_links(text):
    """Return explicit links plus bare domains written without https:// (OCR often drops it)."""
    links = [u.rstrip(".,);]!?:") for u in re.findall(r"https?://[^\s<>\"']+", text, flags=re.IGNORECASE)]
    links += ["https://" + u.rstrip(".,);]!?:") for u in re.findall(r"(?<![/\w])www\.[^\s<>\"']+", text, flags=re.IGNORECASE)]
    stripped = re.sub(r"(?:https?://|www\.)[^\s<>\"']+", " ", text, flags=re.IGNORECASE)
    for host, path in re.findall(BARE_DOMAIN, stripped.lower()):
        # A bare word with a path ("site.world/vip") or a hyphenated host is a link;
        # a plain "example.com" mention is also checked but needs a dot-separated host.
        links.append("https://" + host + (path or "").rstrip(".,);]!?:"))
    seen, out = set(), []
    for link in links:
        if link.lower() not in seen:
            seen.add(link.lower())
            out.append(link)
    return out

class DetectionModels:
    def __init__(self):
        self.model_version = "embedded-baseline-v1"
        self.model_source = "embedded_fallback"
        self.url_canonicalisation = False
        self.url_input = "full"
        self.url_model_floor = 0
        self.url_threshold = 1.01
        self.message_model_floor = 0
        self.message_threshold = 1.01
        self.url_model = RandomForestClassifier(
            n_estimators=160,
            max_depth=8,
            random_state=42,
            class_weight="balanced",
        )
        self.url_model.fit(
            [url_features(url) for url, _ in URL_SAMPLES],
            [label for _, label in URL_SAMPLES],
        )
        self.message_model = Pipeline(
            [
                (
                    "tfidf",
                    TfidfVectorizer(
                        lowercase=True,
                        ngram_range=(1, 2),
                        min_df=1,
                        sublinear_tf=True,
                    ),
                ),
                (
                    "classifier",
                    LogisticRegression(
                        random_state=42,
                        class_weight="balanced",
                    ),
                ),
            ]
        )
        self.message_model.fit(
            [text for text, _ in MESSAGE_SAMPLES],
            [label for _, label in MESSAGE_SAMPLES],
        )
        self._load_candidate_models()

    def _load_candidate_models(self):
        """Load validated offline artifacts while preserving baseline fallback."""
        if joblib is None or not MODEL_MANIFEST.exists():
            return
        try:
            manifest = json.loads(MODEL_MANIFEST.read_text(encoding="utf-8"))
            if manifest.get("status") != "promoted":
                return
            loaded_models = {}
            for key, attribute in (
                ("url_model", "url_model"),
                ("message_model", "message_model"),
            ):
                relative = manifest.get(key)
                if not relative:
                    continue
                artifact = (MODEL_DIR / relative).resolve()
                if MODEL_DIR.resolve() not in artifact.parents:
                    raise ValueError("Model artifact must remain inside the models directory")
                loaded_models[attribute] = joblib.load(artifact)
            if not loaded_models:
                return
            for attribute, model in loaded_models.items():
                setattr(self, attribute, model)
            self.model_version = str(manifest["model_version"])
            self.url_canonicalisation = bool(manifest.get("url_canonicalisation", False))
            self.url_input = str(manifest.get("url_input", "full"))
            self.url_model_floor = int(manifest.get("url_model_floor", 0))
            self.url_threshold = float(manifest.get("decision_threshold", 1.01))
            self.message_model_floor = int(manifest.get("message_model_floor", 0))
            self.message_threshold = float(manifest.get("message_threshold", 1.01))
            self.model_source = "offline_validated_artifact:" + ",".join(
                loaded_models
            )
        except Exception:
            # A corrupt or incompatible candidate must never prevent startup.
            self.model_version = "embedded-baseline-v1"
            self.model_source = "embedded_fallback"
            self.url_canonicalisation = False
            self.url_input = "full"
            self.url_model_floor = 0
            self.url_threshold = 1.01
            self.message_model_floor = 0
            self.message_threshold = 1.01

    @staticmethod
    def _classification(risk):
        if risk >= 70:
            return "dangerous"
        if risk >= 35:
            return "suspicious"
        return "safe"

    def predict_url(self, value):
        normalized = normalize_url(value)
        if self.url_input == "host":
            model_input = host_url(normalized)
        elif self.url_canonicalisation:
            model_input = canonical_url(normalized)
        else:
            model_input = normalized
        probability = float(self.url_model.predict_proba([url_features(model_input)])[0][1])
        parsed = urlparse(normalized)
        host = (parsed.hostname or "").lower().strip(".")
        domain = registered_domain(host)
        primary_label = domain.split(".")[0] if domain else ""
        host_labels = [label for label in host.split(".") if label]
        lowered = normalized.lower()
        reasons = []
        # This model is trained from a deliberately small teaching dataset.
        # Its probability is supporting evidence, not an authoritative
        # reputation verdict. Never let it mark an otherwise ordinary URL as
        # suspicious without an observable risk indicator.
        risk_floors = [min(round(probability * 100), 20)]
        verified_safe = domain in TRUSTED_DOMAINS or domain in BRAND_INFRASTRUCTURE

        try:
            ipaddress.ip_address(host)
            host_is_ip = True
        except ValueError:
            host_is_ip = False
        valid_public_domain = bool(
            host
            and "." in host
            and re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
            host,
            )
        )
        try:
            parsed.port
        except ValueError:
            valid_public_domain = False
        if not valid_public_domain and not host_is_ip:
            return (
                "inconclusive",
                0,
                0.0,
                ["The destination is not a valid public website address"],
            )
        if parsed.username or parsed.password:
            risk_floors.append(75)
            reasons.append("The link hides a username or password before the real website address")
        if parsed.scheme != "https":
            risk_floors.append(45)
            reasons.append("The website does not use an encrypted HTTPS connection")
        if host_is_ip:
            risk_floors.append(75)
            reasons.append("The link uses an IP address instead of a recognizable domain")
        matched = [word for word in SUSPICIOUS_WORDS if word in lowered]
        # Count labels in front of the registered domain, ignoring "www"/"m", so that
        # www.kwap.gov.my or www.choice.com.au are not treated as deep subdomains.
        # Only under well-run country registries (gov.my, com.au, co.uk, ...); obscure
        # ccTLD second levels such as com.et or com.ss are abused by phishing kits and keep the old count.
        subdomain_labels = host_labels[: max(0, len(host_labels) - len(domain.split(".")))]
        subdomain_labels = [label for label in subdomain_labels if label not in ("www", "m")]
        domain_suffix = ".".join(domain.split(".")[1:])
        reputable_suffix = (
            domain_suffix in REPUTABLE_SECOND_LEVEL
            or (len(domain.split(".")) == 3 and domain.split(".")[1] in RESTRICTED_SECOND_LEVEL)
            or len(domain.split(".")) == 2
        )
        deep_subdomains = len(subdomain_labels) >= 2 if reputable_suffix else host.count(".") >= 3
        if deep_subdomains and not verified_safe:
            risk_floors.append(45)
            reasons.append("The domain contains an unusually high number of subdomains")
        # Match the shortener's own domain exactly. A substring test matched
        # "t.co" inside "microsoft.com" and similar legitimate hosts.
        is_shortener = any(host == s or host.endswith("." + s) for s in SHORTENERS)
        path_token = parsed.path.strip("/")
        # A one- to three-letter domain name with a single short random code as its whole path
        # (u.to/JrXhIg, e.vg/seurcorr) is the shape of a link-shortening service.
        if (
            not is_shortener
            and not verified_safe
            and len(primary_label) <= 3
            and re.fullmatch(r"[A-Za-z0-9_-]{4,14}", path_token or "")
            # A random code mixes digits or upper and lower case; plain words (/feed, /data) do not.
            and re.search(r"[A-Za-z]", path_token)
            and (re.search(r"\d", path_token) or (re.search(r"[a-z]", path_token) and re.search(r"[A-Z]", path_token)))
            and not parsed.query
        ):
            is_shortener = True
        if is_shortener and path_token:
            risk_floors.append(55)
            reasons.append("The destination is hidden behind a URL-shortening service")
        if host.startswith("xn--") or ".xn--" in host:
            risk_floors.append(75)
            reasons.append("The domain uses internationalized encoding that can hide look-alike characters")
        # Only when a subdomain sits in front ("getipass.com-ticketot.world"): the
        # registered name then starts with "com-" so the address reads as getipass.com.
        fake_tld = (
            primary_label
            if re.match(FAKE_TLD_LABEL, primary_label)
            and len(host_labels) >= len(domain.split(".")) + 1
            and any(label not in ("www", "m") for label in host_labels[: len(host_labels) - len(domain.split("."))])
            else None
        )
        if fake_tld:
            risk_floors.append(80)
            reasons.append(
                f"The address is disguised: '{fake_tld.split('-')[0]}-' makes it look like a .{fake_tld.split('-')[0]} "
                f"website, but the real domain is {domain}"
            )
        if domain.rsplit(".", 1)[-1] in HIGH_RISK_TLDS:
            risk_floors.append(48)
            reasons.append("The domain uses a top-level domain frequently abused by disposable sites")

        label_entropy = shannon_entropy(primary_label)
        longest_consonants = max(
            (len(group) for group in re.findall(r"[^aeiou\d\W]+", primary_label)),
            default=0,
        )
        if (
            len(primary_label) >= 11
            and label_entropy >= 3.1
            and longest_consonants >= 4
        ):
            risk_floors.append(52)
            reasons.append("The domain name has a highly random, machine-generated pattern")

        for brand, official_domain in KNOWN_BRANDS.items():
            candidate_labels = [
                part.translate(str.maketrans({"0": "o", "1": "l", "3": "e", "5": "s"}))
                for label in host_labels
                for part in {label, *label.split("-")}
                if part
            ]
            suspicious_label = next(
                (
                    label
                    for label in candidate_labels
                    if brand in label
                    or (
                        len(label) >= 5
                        and SequenceMatcher(None, label, brand).ratio() >= 0.78
                    )
                ),
                None,
            )
            owned = BRAND_OWNED_DOMAINS.get(brand, {official_domain})
            brand_tld = host == brand or host.endswith("." + brand)
            # A brand's own country domains (google.de, google.com.hk) are not
            # impersonation; abused free TLDs (for example .tk) stay suspicious.
            domain_labels = domain.split(".")
            country_domain = (
                domain_labels[0] == brand
                and len(domain_labels[-1]) == 2
                and domain_labels[-1] not in HIGH_RISK_TLDS
                and (len(domain_labels) == 2 or domain_labels[1] in ("com", "co"))
            )
            brand_tld = brand_tld or country_domain
            if domain != official_domain and domain not in owned and not brand_tld and suspicious_label:
                risk_floors.append(78)
                reasons.append(
                    f"The domain resembles {brand.title()} but is not its official domain"
                )
                break

        if not verified_safe and not any("resembles" in r for r in reasons):
            labels_and_parts = {part for label in host_labels for part in {label, *label.split("-")} if part}
            for brand, owned_domains in PHISHED_BRANDS.items():
                if domain in owned_domains or any(host == d or host.endswith("." + d) for d in owned_domains):
                    continue
                # Whole label or hyphen part, optionally followed by digits (roblox.ly, nubank01.netlify.app);
                # longer words that merely start with the brand (steamcharts, netflixtechblog) are not matched.
                if any(part == brand or re.fullmatch(re.escape(brand) + r"\d{1,4}", part) for part in labels_and_parts):
                    risk_floors.append(75)
                    reasons.append(f"The address uses the name {brand.title()} but is not a {brand.title()} website")
                    break

        # A brand name in a subdomain or in the path, together with a sign-in or account word, on a
        # domain that does not belong to that brand (sso-auth.com/.../facebook_secure_account).
        if not verified_safe:
            sub_labels = host_labels[: max(0, len(host_labels) - len(domain.split(".")))]
            path_text = (parsed.path or "") + " " + (parsed.query or "")
            sub_tokens = [t for t in re.split(r"[^a-z0-9]+", " ".join(sub_labels).lower()) if t]
            path_tokens = [t for t in re.split(r"[^a-z0-9]+", path_text.lower()) if t]
            tokens = sub_tokens + path_tokens
            host_tokens = [t for t in re.split(r"[^a-z0-9]+", host.lower()) if t]
            article_like = any(len(seg.split("-")) >= 5 for seg in (parsed.path or "").split("/"))
            brand_hit = next(
                (b for b in PATH_BRAND_WORDS for t in tokens
                 if t == b or (len(b) >= 4 and t.startswith(b) and len(t) <= len(b) + 6)),
                None,
            )
            owned = BRAND_OWNED_DOMAINS.get(brand_hit, set()) | PHISHED_BRANDS.get(brand_hit, set())
            if brand_hit and KNOWN_BRANDS.get(brand_hit):
                owned = owned | {KNOWN_BRANDS[brand_hit]}
            brand_domain = brand_hit and (domain in owned or brand_hit in domain.split(".")[0])
            credential_hit = any(
                t in CREDENTIAL_WORDS or any(t.startswith(w) and len(t) <= len(w) + 4 for w in CREDENTIAL_WORDS if len(w) >= 5)
                for t in tokens + host_tokens
            )
            # In a path, a brand and a sign-in word also appear in articles and forum questions
            # (/questions/1/paypal-login-api), so a path mention counts only on a script page
            # (.php, .html) or when the host itself carries sign-in words (sso-auth.com).
            def _brand_in(ts):
                return any(t == brand_hit or (len(brand_hit) >= 4 and t.startswith(brand_hit) and len(t) <= len(brand_hit) + 6) for t in ts)
            script_page = bool(re.search(r"\.(php|html?|aspx?|jsp)$", (parsed.path or "").lower()))
            host_credential = any(t in CREDENTIAL_WORDS for t in host_tokens)
            placed = brand_hit and (_brand_in(sub_tokens) or (_brand_in(path_tokens) and (script_page or host_credential)))
            if placed and credential_hit and not brand_domain and not article_like:
                risk_floors.append(62)
                reasons.append(
                    f"The address puts the name {brand_hit.upper() if len(brand_hit) <= 4 else brand_hit.title()} next to "
                    "sign-in or account words on a website that does not belong to it"
                )
            # Free website builders: a brand or sign-in page there is rarely genuine.
            if threat_intel.on_platform(normalized) and (brand_hit or credential_hit):
                risk_floors.append(58)
                reasons.append(
                    "The page is hosted on a free website-building service and uses a brand name or sign-in words"
                )

        # Words such as "login" or "update" appear on many legitimate pages.
        # On their own they are reported but do not raise a warning; together
        # with another structural indicator they do.
        if matched and not verified_safe:
            risk_floors.append(42 if reasons else 30)
            reasons.append(f"Suspicious terms detected: {', '.join(matched[:3])}")

        # A promoted, externally validated model may raise a warning when its
        # score passes the threshold fixed on validation data.
        if self.url_model_floor and probability >= self.url_threshold and not verified_safe:
            risk_floors.append(self.url_model_floor)
            reasons.append("The validated URL model rates this website address as likely phishing")

        resolves = domain_resolves(host) if host and "." in host else False
        if not resolves:
            risk_floors.append(62)
            reasons.append("The domain has no reachable DNS record and could not be verified")

        google_threats = google_safe_browsing_check(normalized)
        if google_threats:
            risk_floors.append(98)
            threat_types = sorted({
                threat
                for item in google_threats
                for threat in item.get("threatTypes", [])
            })
            reasons.append(
                "Google Safe Browsing reports this URL as "
                + (", ".join(threat_types) if threat_types else "unsafe")
            )
        elif google_threats == []:
            reasons.append("No match was found in Google Safe Browsing threat lists")

        # Threat intelligence (fails open; a missing source is never a safe signal).
        if not verified_safe and not host_is_ip:
            if threat_intel.in_phishing_feed(normalized):
                risk_floors.append(98)
                reasons.append("This link is listed in the live OpenPhish phishing feed")
            age = threat_intel.domain_age_days(normalized)
            if age is not None and age <= 30:
                risk_floors.append(72)
                reasons.append(f"The website address was registered only {age} day{'s' if age != 1 else ''} ago")
            elif age is not None and age <= 365:
                risk_floors.append(50)
                months = max(1, round(age / 30))
                reasons.append(f"The website address is new (registered about {months} month{'s' if months != 1 else ''} ago)")

        # Being unknown is also not evidence of phishing. Report the limits of
        # the scan without manufacturing a warning-level score.
        if not verified_safe and not reasons:
            risk_floors.append(18)
            reasons.extend([
                "The URL uses an encrypted HTTPS connection",
                "The public domain resolves successfully through DNS",
                "No high-risk structural phishing indicators were detected",
            ])
        elif verified_safe and not reasons:
            reasons.append("The registered domain matches a locally verified trusted service")

        risk = min(100, max(risk_floors))
        classification = self._classification(risk)
        confidence = risk / 100 if classification != "safe" else 1 - (risk / 100)
        return classification, risk, round(confidence, 4), reasons

    def predict_message(self, value):
        value = repair_ocr_urls(value)
        normalized = " ".join(value.split()).strip()
        tokens = re.findall(r"[^\W_]+", normalized, flags=re.UNICODE)
        has_url = bool(re.search(r"https?://|www\.", normalized, re.IGNORECASE)) or bool(find_links(normalized))
        has_digit = bool(re.search(r"\d", normalized))
        # Random or content-free input is not evidence of safety or danger.
        # Return an honest uncertainty result instead of a confident guess.
        if (
            not normalized
            or len(normalized) < 4
            or (
                len(tokens) <= 1
                and not has_url
                and not has_digit
                and len(normalized) < 32
            )
        ):
            return (
                "inconclusive",
                0,
                0.0,
                ["Insufficient meaningful information was supplied for assessment"],
            )
        probability = float(self.message_model.predict_proba([normalized])[0][1])
        lowered = value.lower()
        reasons = []
        patterns = {
            "urgent or threatening language": (
                r"\b(urgent|warning|suspend(?:ed)?|locked|arrest|immediately|"
                r"segera|amaran|digantung|dikunci|tangkap)\b|"
                r"(জরুরি|সতর্কতা|বন্ধ|লক|গ্রেফতার)"
            ),
            "requests for passwords, OTPs, PINs, card numbers, or banking details": (
                r"\b(password|otp|pin|card number|bank(?:ing)? details|"
                r"kata laluan|nombor kad|butiran bank)\b|"
                r"(পাসওয়ার্ড|ওটিপি|পিন|কার্ড নম্বর|ব্যাংক তথ্য)"
            ),
            "prize or reward language": (
                r"\b(prize|winner|won|reward|free gift|claim reward|"
                r"hadiah|pemenang|percuma|tuntut hadiah)\b|"
                r"(পুরস্কার|বিজয়ী|উপহার|ফ্রি|দাবি করুন)"
            ),
            "a request to click, verify, or sign in": (
                r"\b(click|verify|confirm|login|sign in|follow (?:this )?link|"
                r"klik|sahkan|log masuk|pautan)\b|"
                r"(ক্লিক|যাচাই|নিশ্চিত|লগইন|লিংক)"
            ),
        }
        # "Reply YES to confirm" (appointments, bookings, deliveries) is a normal SMS
        # reply request, not a request to click or verify, unless a link is also present.
        pattern_text = lowered if has_url else re.sub(
            r"\b(?:reply|balas|text|sms)\s+[\"'\u201c]?(?:yes|y|ok|1|ya)[\"'\u201d]?\s+(?:to|untuk)\s+(?:confirm|sahkan)\b",
            " ", lowered)
        for reason, pattern in patterns.items():
            if re.search(pattern, pattern_text):
                reasons.append(f"The message contains {reason}")
        risk_floors = [min(round(probability * 100), 25)]
        indicator_count = len(reasons)
        if indicator_count == 1:
            risk_floors.append(45)
        elif indicator_count == 2:
            risk_floors.append(65)
        elif indicator_count >= 3:
            risk_floors.append(85)

        # A promoted message model validated on phishing-specific data may
        # raise a warning once its score passes the validation threshold.
        if self.message_model_floor and probability >= self.message_threshold:
            risk_floors.append(self.message_model_floor)
            reasons.append("The validated message model rates this text as likely phishing")

        # Investment, payment and job scams (common in social-media and chat messages)
        # rarely use the urgency/prize/click wording above, so they get their own checks.
        if SCAM_RULES:
            returns = re.search(SCAM_RETURNS, lowered)
            job = re.search(SCAM_JOB, lowered)
            payment = re.search(SCAM_PAYMENT, lowered)
            if returns:
                reasons.append("The message promises unrealistic or guaranteed financial returns")
                risk_floors.append(55)
            if job:
                reasons.append("The message offers easy money for simple online tasks or part-time work")
                risk_floors.append(50)
            if payment and (returns or job or indicator_count):
                reasons.append(
                    "The message asks for money through a payment method that is hard to reverse "
                    "(for example Cash App, Zelle, crypto or gift cards)"
                )
                risk_floors.append(75)
            if returns and job:
                risk_floors.append(75)

        if SCAM_RULES:
            gamble_terms = set(m.group(0) for m in re.finditer(SCAM_GAMBLING_TERM, lowered))
            gamble_lure = re.search(SCAM_GAMBLING_LURE, lowered)
            if gamble_terms and gamble_lure:
                reasons.append(
                    "The message promotes online gambling or betting with bonuses or 'guaranteed' payouts "
                    "(unlicensed betting promotions are illegal in Malaysia and Singapore and often lead to deposit scams)"
                )
                risk_floors.append(75)
            new_number = re.search(SCAM_NEW_NUMBER, lowered)
            money_request = re.search(SCAM_MONEY_REQUEST, lowered)
            if new_number and money_request:
                family = re.search(SCAM_FAMILY_ADDRESS, lowered)
                reasons.append(
                    "The sender claims to be someone you know on a new number and asks for money "
                    "(a common impersonation scam; call the person on their old number first)"
                )
                risk_floors.append(85 if family else 75)
            hold = re.search(SCAM_PAYMENT_HOLD, lowered)
            activate = re.search(SCAM_PAYMENT_ACTIVATE, lowered)
            free_support = re.search(FREE_MAIL_SUPPORT, lowered)
            if hold and activate:
                reasons.append(
                    "The message says a payment is on hold and asks you to activate, verify or upgrade "
                    "your account to receive it (a common scam against online sellers)"
                )
                risk_floors.append(80)
            if free_support:
                reasons.append(
                    "Someone claiming to be official support asks you to write to a free email address "
                    f"({free_support.group(0)}); real companies use their own domain"
                )
                risk_floors.append(70 if (hold or activate) else 50)

        if SCAM_RULES:
            bill = re.search(SCAM_BILL_SUBJECT, lowered)
            pressure = re.search(SCAM_BILL_PRESSURE, lowered)
            activation = re.search(SCAM_LINK_ACTIVATION, lowered)
            asks_payment = re.search(r"\b(?:pay|payment|settle|bayar|পরিশোধ)\b", lowered)
            if bill and (pressure or asks_payment):
                reasons.append(
                    "The message claims you owe a toll, fine, bill or delivery fee and pressures you to pay "
                    "(a common text-message scam)"
                )
                risk_floors.append(72 if pressure and asks_payment else 60)
            if activation:
                reasons.append(
                    "The message tells you to reply or copy the link into a browser to 'activate' it, "
                    "a trick used to get around the phone's protection against links from unknown senders"
                )
                risk_floors.append(80)
            if bill and activation:
                risk_floors.append(90)

        credential_request = any("passwords, OTPs" in reason for reason in reasons)
        action_request = any("click, verify" in reason for reason in reasons)
        if credential_request and action_request:
            risk_floors.append(88)

        embedded_urls = find_links(value)
        for embedded_url in embedded_urls[:3]:
            url_result = self.predict_url(embedded_url)
            if url_result[1] >= 70:
                risk_floors.append(92)
                reasons.append("The message contains a high-risk URL")
                break
            if url_result[1] >= 35:
                risk_floors.append(68)
                reasons.append("The message contains a suspicious URL")
                break

        if not reasons:
            reasons.extend([
                "No common social-engineering phrases were detected",
                "No suspicious link was detected in the supplied content",
            ])
        risk = min(100, max(risk_floors))
        classification = self._classification(risk)
        confidence = risk / 100 if classification != "safe" else 1 - (risk / 100)
        return classification, risk, round(confidence, 4), reasons
