#!/usr/bin/env python3
"""Build the XMLTV guide that Dispatcharr imports for the Japanese live channels.

- Starts from the japanterebi XMLTV guide.
- Copies each programme's non-standard <image> into a standard <icon src>,
  so Jellyfin shows programme thumbnails (it only reads <icon>).
- Adds hourly placeholder programmes, using the channel logo as the thumbnail,
  for channels with no useful listings upstream.

Writes appdata/dispatcharr/epgs/japan-free.xml; Dispatcharr re-imports it
automatically when it changes. Run from the user crontab every 6 hours.
"""
import os
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

UPSTREAM = "https://animenosekai.github.io/japanterebi-xmltv/guide.xml"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "appdata", "dispatcharr", "epgs", "japan-free.xml")
LOGOS = "https://channel.rakuten.co.jp/service/img/logo/chlogo-with-number"

# Channels given hourly placeholder listings (replacing any upstream ones):
# id -> (name, logo, category). NTVNEWS24.jp is upstream only as generic 8-hour
# "日テレNEWS24" blocks, mostly without images.
PLACEHOLDERS = {
    "NTVNEWS24.jp": ("日テレNEWS", f"{LOGOS}/104_ntvnews.png", "ニュース／報道"),
    "rch_45": ("ウェザーニュースLiVE", f"{LOGOS}/106_whethernews.png", "天気 / Weather"),
    "rch_108": ("FNNプライムオンライン", f"{LOGOS}/105_fnn.png", "ニュース／報道"),
    "rch_115": ("MBSニュース", f"{LOGOS}/106_mbs.png", "ニュース／報道"),
}
DAYS = 7


def main():
    req = urllib.request.Request(UPSTREAM, headers={"User-Agent": "Mozilla/5.0"})
    root = ET.fromstring(urllib.request.urlopen(req, timeout=120).read())

    added_icons = 0
    for prog in root.iter("programme"):
        if prog.find("icon") is None:
            img = prog.find("image")
            if img is not None and (img.text or "").strip():
                ET.SubElement(prog, "icon", src=img.text.strip())
                added_icons += 1

    for prog in [p for p in root.findall("programme") if p.get("channel") in PLACEHOLDERS]:
        root.remove(prog)

    existing = {c.get("id") for c in root.iter("channel")}
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    # Channels must precede programmes in XMLTV
    insert_at = len(root.findall("channel"))
    for cid, (name, logo, category) in PLACEHOLDERS.items():
        if cid not in existing:
            ch = ET.Element("channel", id=cid)
            ET.SubElement(ch, "display-name").text = name
            ET.SubElement(ch, "icon", src=logo)
            root.insert(insert_at, ch)
            insert_at += 1
        for h in range(-2, DAYS * 24):
            start, stop = now + timedelta(hours=h), now + timedelta(hours=h + 1)
            p = ET.SubElement(root, "programme", channel=cid,
                              start=start.strftime("%Y%m%d%H%M%S +0000"),
                              stop=stop.strftime("%Y%m%d%H%M%S +0000"))
            ET.SubElement(p, "title", lang="ja").text = name
            ET.SubElement(p, "desc", lang="ja").text = f"{name}（ライブ配信）"
            ET.SubElement(p, "category", lang="ja").text = category
            ET.SubElement(p, "icon", src=logo)

    data = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")
    out = os.path.normpath(OUT)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.dirname(out)), prefix=".japan-free.", suffix=".tmp")  # outside the watched folder
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(tmp, 0o644)
    os.replace(tmp, out)  # atomic, so Dispatcharr never reads a half-written file
    print(f"wrote {out}: {added_icons} programme icons added, {len(PLACEHOLDERS)} placeholder channels")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"build-japan-epg failed: {e}", file=sys.stderr)
        sys.exit(1)
