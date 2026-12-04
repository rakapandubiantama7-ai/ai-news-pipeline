"""Draft 10 daily news items for the Zaptrix newsroom (GitHub Actions, 07:30 WIB).

Pipeline (no hallucinated facts):
1. Collect candidates from official RSS/Atom feeds (last 72 hours).
2. Gemini selects the 16 most relevant candidates for the niche.
3. Fetch the original source page for each candidate; Gemini writes bilingual items ONLY from source text.
4. Separate fact-check pass: headline & summary must be supported by the source text.
5. Up to 10 passing items -> "drafts/Draft <date>.md" (slots 12:00=4, 15:00=3, 18:00=3) -> Telegram.
Nothing is published without checking "SETUJUI BATCH".
"""
import datetime
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from zx_common import extract_json, fetch_feed, fetch_text, gemini, resolve_url, telegram  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
NEWS_DIR = os.path.join(ROOT, os.environ.get("NEWS_DIR", "drafts"))
DRAFT_DIR = NEWS_DIR
WIB = datetime.timezone(datetime.timedelta(hours=7))
today = datetime.datetime.now(WIB)
SLOTS = ["12:00"] * 4 + ["15:00"] * 3 + ["18:00"] * 3
TAGS = ["AI Local", "AI", "AI & Industry", "Dev Tools", "Game", "Gaming", "Web"]

FEEDS = {
    "Ollama (GitHub)": "https://github.com/ollama/ollama/releases.atom",
    "ComfyUI (GitHub)": "https://github.com/comfyanonymous/ComfyUI/releases.atom",
    "n8n (GitHub)": "https://github.com/n8n-io/n8n/releases.atom",
    "Hugging Face Blog": "https://huggingface.co/blog/feed.xml",
    "The Verge AI": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
    "TechCrunch AI": "https://techcrunch.com/category/artificial-intelligence/feed/",
    "Ars Technica": "https://feeds.arstechnica.com/arstechnica/technology-lab",
    "PC Gamer": "https://www.pcgamer.com/rss/",
    "Google News: local AI": "https://news.google.com/rss/search?q=%22local+AI%22+OR+Ollama+OR+ComfyUI+when:3d&hl=en-US&gl=US&ceid=US:en",
    "Google News: indie game": "https://news.google.com/rss/search?q=indie+game+release+when:3d&hl=en-US&gl=US&ceid=US:en",
}


def niche_text():
    notes = sorted(glob.glob(os.path.join(NEWS_DIR, "Niche", "*.md")))
    if notes:
        return open(notes[-1], encoding="utf-8").read()[:3000]
    return ("Niche utama: AI local workflow (ComfyUI, Ollama, n8n, model lokal di GPU konsumen). "
            "Pendukung: rilis AI penting, dev tools AI, game & gaming (indie, rilis besar).")


def recent_titles():
    titles = []
    for p in sorted(glob.glob(os.path.join(DRAFT_DIR, "*.md")))[-7:]:
        titles += re.findall(r'"title":\s*"([^"]+)"', open(p, encoding="utf-8").read())
    return titles


def collect():
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=72)
    cands, errors = [], []
    for label, url in FEEDS.items():
        try:
            for e in fetch_feed(url):
                if e["published"] and e["published"] < cutoff:
                    continue
                cands.append({**e, "feed": label, "published": e["published"].isoformat() if e["published"] else ""})
        except Exception as ex:  # noqa: BLE001
            errors.append(f"{label}: {type(ex).__name__}")
    return cands, errors


def main():
    out_path = os.path.join(DRAFT_DIR, f"Draft {today:%Y-%m-%d}.md")
    if os.path.exists(out_path):
        print("draft hari ini sudah ada, dilewati")
        return

    cands, feed_errors = collect()
    seen = set(t.lower() for t in recent_titles())
    cands = [c for c in cands if c["title"].lower() not in seen]
    if not cands:
        raise RuntimeError(f"tidak ada kandidat dari RSS. Feed error: {feed_errors}")

    listing = "\n".join(f"{i}. [{c['feed']}] {c['title']} — {c['summary'][:160]}" for i, c in enumerate(cands[:120]))
    pick_prompt = (f"Pilih 16 kandidat berita paling menarik untuk newsroom teknologi bilingual Zaptrix.\n"
                   f"Niche:\n{niche_text()}\n\nPrioritaskan niche utama, hindari duplikasi topik, "
                   f"hindari rilis versi minor yang tidak penting.\n\nKANDIDAT:\n{listing}\n\n"
                   f"Jawab HANYA ```json array nomor kandidat``` urut dari paling menarik.")
    picks, per_feed = [], {}
    for i in extract_json(gemini(pick_prompt)[0]):
        if not (isinstance(i, int) and 0 <= i < len(cands)):
            continue
        c = cands[i]
        # GitHub releases: drop pre-releases, max 1 item per project to avoid repetition
        if "(GitHub)" in c["feed"]:
            if re.search(r"(?i)\b(rc|alpha|beta|nightly|pre)[\d.-]*\b|-rc", c["title"]) or per_feed.get(c["feed"]):
                continue
        per_feed[c["feed"]] = per_feed.get(c["feed"], 0) + 1
        picks.append(c)

    written = []
    for c in picks:
        url = resolve_url(c["link"])
        try:
            src = fetch_text(url, limit=6000)
        except Exception:  # noqa: BLE001
            continue
        if len(src) < 400:
            continue
        w_prompt = (f"Tulis satu item berita untuk newsroom Zaptrix HANYA dari TEKS SUMBER di bawah. "
                    f"Jangan menambah fakta, angka, atau klaim yang tidak ada di teks.\n"
                    f"Field: tag (salah satu {TAGS}), title (EN, maks 90 karakter), title_id (Indonesia), "
                    f"body (EN, 1-2 kalimat), body_id (Indonesia, 1-2 kalimat), sourceLabel (nama media/proyek).\n"
                    f"Jawab HANYA ```json objek```.\n\nJUDUL ASLI: {c['title']}\nURL: {url}\nTEKS SUMBER: {src}")
        try:
            item = extract_json(gemini(w_prompt)[0])
        except Exception:  # noqa: BLE001
            continue
        item["sourceUrl"] = url
        written.append((item, src))
        time.sleep(7)  # stay under free-tier requests/minute limit
        if len(written) >= 14:
            break

    v_prompt = ("Untuk tiap item, apakah JUDUL dan RINGKASAN (EN dan ID) sepenuhnya didukung TEKS SUMBER? "
                "Jawab HANYA ```json array boolean``` dengan urutan sama.\n\n")
    for i, (it, src) in enumerate(written):
        v_prompt += (f"### {i}\nJUDUL: {it.get('title')}\nRINGKASAN: {it.get('body')}\n"
                     f"RINGKASAN ID: {it.get('body_id')}\nTEKS SUMBER: {src[:3000]}\n\n")
    verdicts = extract_json(gemini(v_prompt)[0]) if written else []
    passed = [it for (it, _), ok in zip(written, verdicts) if ok is True][:10]

    os.makedirs(DRAFT_DIR, exist_ok=True)
    lines = [f"# Draft Berita {today:%Y-%m-%d}", "",
             "> Dibuat otomatis oleh GitHub Actions (`news_draft.py`) dari RSS resmi, ditulis & dicek hanya dari teks sumber.",
             "> Terbit jam 12:00 (4), 15:00 (3), 18:00 (3) **hanya jika batch disetujui**.", "",
             "- [ ] SETUJUI BATCH", "",
             "Tidak mau item tertentu? Tulis `SKIP` di akhir judul heading-nya.", "",
             f"Riset: {len(cands)} kandidat RSS → {len(picks)} dipilih → {len(written)} ditulis → {len(passed)} lolos cek fakta."]
    if feed_errors:
        lines.append(f"Feed gagal dibaca: {', '.join(feed_errors)}")
    lines.append("")
    for i, it in enumerate(passed):
        it.update({"date": today.strftime("%B %d, %Y").replace(" 0", " "), "read": "3 min read",
                   "featured": False, "image": ""})
        lines += [f"## {i + 1}. {it.get('title_id', it.get('title'))} — slot {SLOTS[i]}", "",
                  f"- EN: {it.get('title')}", f"- Sumber: {it['sourceUrl']}", "",
                  "```json", json.dumps(it, ensure_ascii=False, indent=2), "```", ""]
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    msg = [f"📰 Draft berita {today:%d %b} siap ({len(passed)}/10).",
           "Review the draft and tick APPROVE BATCH before anything is published.", ""]
    msg += [f"{i + 1}. [{SLOTS[i]}] {it.get('title_id', it.get('title'))}" for i, it in enumerate(passed)]
    if len(passed) < 10:
        msg += ["", f"⚠️ Hanya {len(passed)} item lolos cek fakta."]
    telegram("\n".join(msg))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        telegram(f"❌ Draft berita gagal: {type(e).__name__}: {e}"[:500])
        raise
