"""Refresh the "Videos" block in index.html from the channel's public YouTube feeds.

usage:  python .github/scripts/update_videos.py [index.html]            (old one-file site)
        python .github/scripts/update_videos.py --json site/src/data/videos.json --thumbs site/public/assets/photos/videos
The first fills the HTML between <!-- videos:start --> and <!-- videos:end -->; the second writes the Astro
site's data file. Both keep the thumbnail folder down to the thumbnails in use. Hand overrides live in
.github/scripts/videos.json (exclude ids, force a category).
Needs Pillow (Shorts thumbnails are centre-cropped to 9:16).
"""
import html
import io
import json
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
THUMBS = ROOT / "assets" / "photos" / "videos"
CHANNEL = "fSZ56iceI4yobnJ1k7806A"          # UC + this; UULV/UULF/UUSH are YouTube's own lists
HANDLE = "https://www.youtube.com/@michaelvelasquez34"
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}
TEST = re.compile(r"\b(benchmarks?|fps|frame ?times?|cpu|gpu|ryzen|radeon|geforce|nvidia|intel)\b", re.I)   # benchmark series
TUTORIAL = re.compile(r"\b(how to|why|settings?|setup|guide|tips?|assists?|explained|understeer\w*|oversteer\w*|"
                      r"braking|trail brak\w*)\b", re.I)
STREAM = re.compile(r"\b(full stream|stream vod|vod|livestream|live stream)\b", re.I)   # stream uploads that are not YouTube lives
MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

CATS = [  # key, tab label, how many, "see all" link
    ("streams", "Live streams", 3, HANDLE + "/streams", "All live streams on YouTube"),
    ("tutorials", "Tutorials", 4, HANDLE + "/videos", "All videos on YouTube"),
    ("tests", "Tests", 4, HANDLE + "/search?query=benchmark", "All tests on YouTube"),
    ("highlights", "Race moments", 5, HANDLE + "/shorts", "All Shorts on YouTube"),
]


def get(url, tries=4):
    """GET with retries: YouTube's feeds now and then answer 5xx, 429 or time out."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404 or n == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if n == tries - 1:
                raise
        time.sleep(10 * (n + 1))


class FeedDown(Exception):
    pass


def feed(prefix):
    url = f"https://www.youtube.com/feeds/videos.xml?playlist_id={prefix}{CHANNEL}"
    try:
        root = ET.fromstring(get(url))
    except (urllib.error.URLError, TimeoutError, ConnectionError, ET.ParseError) as e:
        raise FeedDown(f"{prefix} feed: {e}") from e
    out = []
    for e in root.findall("a:entry", NS):
        stats = e.find("media:group/media:community/media:statistics", NS)
        out.append(dict(
            id=e.find("yt:videoId", NS).text,
            title=e.find("a:title", NS).text or "",
            published=e.find("a:published", NS).text[:10],
            views=int(stats.get("views", 0)) if stats is not None else 0,
            short=prefix == "UUSH",
            live=prefix == "UULV",
        ))
    return out


def clean_title(t):
    t = re.sub(r"\s*#\S+", "", t)                 # hashtags
    t = re.sub(r"\s*\|\s*[^|]*$", "", t) if "|" in t else t   # "... | Assetto Corsa" tails
    return re.sub(r"\s+", " ", t).strip()


def when(iso):
    d = datetime.strptime(iso, "%Y-%m-%d")
    s = f"{d.day} {MON[d.month - 1]}"
    return s if d.year == datetime.now().year else f"{s} {d.year}"


def thumb(v):
    """Write assets/photos/videos/<id>.jpg once; returns (w, h)."""
    w, h = (360, 640) if v["short"] else (640, 360)
    path = THUMBS / f"{v['id']}.jpg"
    if path.exists():
        return w, h
    im = None
    for name in ("maxresdefault", "hq720", "hqdefault"):
        try:
            im = Image.open(io.BytesIO(get(f"https://i.ytimg.com/vi/{v['id']}/{name}.jpg"))).convert("RGB")
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            continue
    if im is None:
        raise RuntimeError("no thumbnail for " + v["id"])
    iw, ih = im.size
    if ih * 16 > iw * 9 + 2:                       # 4:3 hqdefault: drop the letterbox bars
        bar = (ih - iw * 9 // 16) // 2
        im = im.crop((0, bar, iw, ih - bar))
        iw, ih = im.size
    if v["short"]:
        cw = ih * 9 // 16
        im = im.crop(((iw - cw) // 2, 0, (iw + cw) // 2, ih))
    im.resize((w, h), Image.LANCZOS).save(path, quality=82, optimize=True, progressive=True)
    return w, h


def card(v, extra):
    """One video as data; the same dict goes to videos.json (Astro) and to the old index.html block."""
    url = f"https://www.youtube.com/shorts/{v['id']}" if v["short"] else f"https://www.youtube.com/watch?v={v['id']}"
    w, h = thumb(v)
    return {"short": v["short"], "extra": extra, "url": url, "img": f"assets/photos/videos/{v['id']}.jpg",
            "w": w, "h": h, "title": clean_title(v["title"]),
            "meta": ("Streamed " if v["live"] else "") + when(v["published"])}


def build():
    """Returns {"tabs": [...], "panels": [...]}, the shape of src/data/videos.json."""
    cfg = json.loads((Path(__file__).with_name("videos.json")).read_text(encoding="utf-8"))
    exclude, force = set(cfg.get("exclude", [])), cfg.get("category", {})
    seen, items = {}, []
    for prefix in ("UULV", "UULF", "UUSH"):
        for v in feed(prefix):
            if v["id"] in exclude or v["id"] in {x["id"] for x in items}:
                continue
            key = clean_title(v["title"]).lower()
            if key in seen:                          # same title twice (re-upload, Short + long): keep most viewed
                if v["views"] > seen[key]["views"]:
                    items.remove(seen[key])
                else:
                    continue
            seen[key] = v
            items.append(v)
    for v in items:
        v["cat"] = force.get(v["id"]) or ("streams" if v["live"] or STREAM.search(v["title"]) else
                                          "tests" if TEST.search(v["title"]) else
                                          "tutorials" if TUTORIAL.search(v["title"]) else "highlights")
    items.sort(key=lambda v: v["published"], reverse=True)

    tabs, panels = [], []
    for key, label, count, link, link_text in CATS:
        cols, budget, cards = [], 4, []              # phones: a wide card costs 2 of 4 slots, a Short 1
        for v in (v for v in items if v["cat"] == key):
            if len(cards) == count:
                break
            cost = 1 if v["short"] else 2
            try:
                cards.append(card(v, budget < cost))
            except RuntimeError as e:                # no thumbnail yet: skip this video, take the next
                print("skipped:", e)
                continue
            budget -= cost if budget >= cost else 0
            cols.append("minmax(0, 5.0625fr)" if v["short"] else "minmax(0, 16fr)")
        if not cards:
            continue
        fr = sum(5.0625 if "5.0625" in c else 16 for c in cols)
        if fr < 48:                                  # few cards: keep them the size of a 3-stream row
            cols.append(f"minmax(0, {48 - fr:g}fr)")
        tabs.append({"key": key, "label": label})
        panels.append({"key": key, "cols": " ".join(cols), "cards": cards, "link": link, "linkText": link_text})

    used = {Path(c["img"]).name for p in panels for c in p["cards"]}
    for f in THUMBS.glob("*.jpg"):
        if f.name not in used:
            f.unlink()
    return {"tabs": tabs, "panels": panels}


def render_html(data):
    """The old one-file site: the block between the videos markers in index.html."""
    tabs = "".join(f'<button type="button" data-cat="{t["key"]}" aria-pressed="{"true" if i == 0 else "false"}">{t["label"]}</button>'
                   for i, t in enumerate(data["tabs"]))
    panels = []
    for p in data["panels"]:
        cards = "".join(
            f'<li class="vid {"vid-short" if c["short"] else "vid-wide"}{" vid-extra" if c["extra"] else ""}"><a href="{c["url"]}">'
            f'<span class="vid-thumb"><img src="{c["img"]}" width="{c["w"]}" height="{c["h"]}" loading="lazy" decoding="async" alt="">'
            f'<span class="play" aria-hidden="true"></span></span><span class="vid-title">{html.escape(c["title"])}</span>'
            f'<span class="vid-meta">{c["meta"]}</span></a></li>' for c in p["cards"])
        panels.append(f'<div class="vid-panel" data-cat="{p["key"]}"><ul class="vid-row" style="--cols: {p["cols"]}">'
                      + cards + f'</ul><a class="vid-all" href="{p["link"]}">{p["linkText"]}</a></div>')
    return '<div class="vid-tabs" role="group" aria-label="Kind of video">' + tabs + "</div>\n" + "\n".join(panels)


def write_if_changed(path, text):
    if path.exists() and path.read_text(encoding="utf-8") == text:
        print("no change")
    else:
        path.write_text(text, encoding="utf-8")
        print("updated", path)


def main():
    global THUMBS
    args = sys.argv[1:]
    if "--thumbs" in args:
        THUMBS = Path(args[args.index("--thumbs") + 1]).resolve()
    THUMBS.mkdir(parents=True, exist_ok=True)
    try:
        data = build()
    except FeedDown as e:                            # YouTube down: keep the site as it is, try next run
        print("YouTube feed unavailable, nothing changed:", e)
        return
    if "--json" in args:                             # Astro site: src/data/videos.json
        write_if_changed(Path(args[args.index("--json") + 1]), json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        return
    page = Path(args[0]) if args else ROOT / "index.html"
    src = page.read_text(encoding="utf-8")
    a, b = "<!-- videos:start -->", "<!-- videos:end -->"
    assert src.count(a) == 1 and src.count(b) == 1, "markers missing"
    i, j = src.index(a) + len(a), src.index(b)
    write_if_changed(page, src[:i] + "\n" + render_html(data) + "\n" + src[j:])


if __name__ == "__main__":
    main()
