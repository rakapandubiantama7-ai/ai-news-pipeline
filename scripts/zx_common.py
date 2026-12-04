"""Shared helpers for cloud newsroom jobs (GitHub Actions). Stdlib only.

- gemini(prompt, search=True): call Gemini API (AI Studio free tier), optional Google Search grounding.
- resolve_url(url): follow grounding redirects to the original source URL.
- fetch_text(url): fetch source page text (for fact-checking).
- telegram(text): send a notification to the editor's Telegram.
"""
import html
import json
import os
import re
import time
import urllib.error
import urllib.request

GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
# Fallback order; free tier: Google Search grounding is unavailable (429), so research uses RSS.
GEMINI_MODELS = list(dict.fromkeys(m for m in [
    os.environ.get("GEMINI_MODEL"), "gemini-3.6-flash", "gemini-3-flash-preview", "gemini-3.7-flash",
    "gemini-3.8-flash", "gemini-3.5-flash", "gemini-flash-latest", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite"] if m))
UA = {"User-Agent": "Mozilla/5.0 (ZaptrixNewsroomBot; +https://zaptrixworldupdate.pages.dev)"}


def gemini(prompt, search=False, retries=2, rounds=3):
    """Call Gemini with model fallback (503/429/404 -> next model), up to `rounds`
    with increasing backoff if all models are busy. Returns (text, sources)."""
    for rnd in range(rounds):
        try:
            return _gemini_once(prompt, search, retries)
        except RuntimeError:
            if rnd == rounds - 1:
                raise
            time.sleep(60 * (rnd + 1))


def _gemini_once(prompt, search, retries):
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    if search:
        body["tools"] = [{"google_search": {}}]
    last = None
    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for i in range(retries):
            try:
                req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY})
                with urllib.request.urlopen(req, timeout=180) as r:
                    data = json.loads(r.read())
                cand = data["candidates"][0]
                text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
                chunks = cand.get("groundingMetadata", {}).get("groundingChunks", [])
                return text, [c["web"]["uri"] for c in chunks if "web" in c]
            except urllib.error.HTTPError as e:
                last = f"{model} HTTP {e.code}: {e.read()[:200]!r}"
                if e.code == 503 and i < retries - 1:
                    time.sleep(15)
                    continue
                break  # 429/404/403 or repeated 503 -> try next model
    raise RuntimeError(f"All Gemini models failed. Last error: {last}")


def fetch_feed(url, limit=30):
    """Parse RSS 2.0 / Atom. Returns list of dicts: title, link, published (UTC datetime or None), summary."""
    import email.utils
    import xml.etree.ElementTree as ET
    from datetime import datetime, timezone

    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        root = ET.fromstring(r.read())
    atom = "{http://www.w3.org/2005/Atom}"
    out = []

    def when(s):
        if not s:
            return None
        try:
            return email.utils.parsedate_to_datetime(s).astimezone(timezone.utc)
        except Exception:  # noqa: BLE001
            try:
                return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)
            except Exception:  # noqa: BLE001
                return None

    for it in root.iter("item"):
        out.append({"title": (it.findtext("title") or "").strip(), "link": (it.findtext("link") or "").strip(),
                    "published": when(it.findtext("pubDate")),
                    "summary": re.sub(r"<[^>]+>", " ", it.findtext("description") or "")[:400]})
    for e in root.iter(atom + "entry"):
        link = next((l.get("href") for l in e.findall(atom + "link") if l.get("rel", "alternate") == "alternate"), "")
        out.append({"title": (e.findtext(atom + "title") or "").strip(), "link": link,
                    "published": when(e.findtext(atom + "updated") or e.findtext(atom + "published")),
                    "summary": re.sub(r"<[^>]+>", " ", e.findtext(atom + "summary") or e.findtext(atom + "content") or "")[:400]})
    return [x for x in out if x["title"] and x["link"]][:limit]


def resolve_url(url):
    try:
        req = urllib.request.Request(url, headers=UA, method="GET")
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.geturl()
    except Exception:  # noqa: BLE001
        return url


def fetch_text(url, limit=12000):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        raw = r.read(600000).decode("utf-8", "ignore")
    raw = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", raw)
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def extract_json(text):
    m = re.search(r"```json\s*(.*?)```", text, re.S) or re.search(r"(\[.*\]|\{.*\})", text, re.S)
    if not m:
        raise ValueError("tidak ada JSON di jawaban model")
    return json.loads(m.group(1))


def telegram(text):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print("[telegram skipped: secret not set]\n" + text)
        return
    body = json.dumps({"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", data=body,
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=30).read()
