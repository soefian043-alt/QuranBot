#!/usr/bin/env python3
"""
Virale wachtrij via Apify
=========================

Zoekt op TikTok welke Quran-stukken de afgelopen 3 maanden het meest bekeken
zijn, haalt daar de verwijzing (surah:ayah) uit en zet de beste in
wachtrij.json. quran_shorts.py pakt die als eerste.

BELANGRIJK: van de virale video's gebruiken we ALLEEN het nummer van de
ayah. De tekst en audio komen altijd uit de gecontroleerde bronnen in
quran_shorts.py, nooit uit TikTok.

Gebruik:
    APIFY_TOKEN=... python viraal.py            # zoeken en wachtrij vullen
    APIFY_TOKEN=... python viraal.py --droog    # alleen laten zien

Kosten: ongeveer 300 resultaten per run, ca. 1-2 dollar bij Apify.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
from collections import defaultdict

import requests

import quran_shorts as q

ACTOR = "clockworks~tiktok-scraper"
ZOEKTERMEN = [
    "quran recitation", "quran verse", "beautiful quran", "quran english translation",
    "surah", "quran shorts", "quran tilawat", "islamic reminder quran",
]
PER_ZOEKTERM = 40
MAX_AYAHS = 10            # langere stukken passen niet in een Short
WACHTRIJ_GROOTTE = 10


def haal_tiktoks(token: str) -> list[dict]:
    invoer = {
        "searchQueries": ZOEKTERMEN,
        "resultsPerPage": PER_ZOEKTERM,
        "searchSection": "/video",
        "videoSearchDateFilter": "LAST_3_MONTHS",
        "videoSearchSorting": "MOST_LIKED",
        "shouldDownloadVideos": False,
        "shouldDownloadCovers": False,
    }
    r = requests.post(
        f"https://api.apify.com/v2/acts/{ACTOR}/run-sync-get-dataset-items",
        params={"token": token, "timeout": 600}, json=invoer, timeout=700)
    r.raise_for_status()
    return r.json()


def surah_namen() -> dict[str, int]:
    """'ar rahman', 'rahman', 'yaseen', 'mulk', ... -> surahnummer"""
    data = q._get_json(f"{q.API}/surah")["data"]
    namen: dict[str, int] = {}
    for s in data:
        n = re.sub(r"[^a-z ]", " ", s["englishName"].lower().replace("-", " ")).split()
        if n and n[0] in ("al", "an", "ar", "as", "ash", "at", "az", "ad", "adh"):
            namen[" ".join(n[1:])] = s["number"]
        namen[" ".join(n)] = s["number"]
    namen.update({"yasin": 36, "yaseen": 36, "rahman": 55, "kahf": 18, "mulk": 67,
                  "baqarah": 2, "baqara": 2, "fatiha": 1, "ikhlas": 112, "waqiah": 56,
                  "maryam": 19, "yusuf": 12, "taha": 20, "duha": 93, "inshirah": 94})
    return namen


def vind_verwijzingen(tekst: str, namen: dict[str, int], aantallen: dict[int, int]):
    tekst = tekst.lower()
    gevonden = set()
    # 1) "67:1-5", "2:255", "(94:5)"
    for m in re.finditer(r"\b(\d{1,3})\s*[:.]\s*(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?\b(?!\s*(?:am|pm|uur|h\b|min))", tekst):
        s, a = int(m[1]), int(m[2])
        b = int(m[3]) if m[3] else a
        gevonden.add((s, a, b))
    # 2) "surah mulk ayah 1-5", "surah ar rahman verse 13"
    for m in re.finditer(r"sur[ae]h?\s+([a-z' -]{3,20}?)\s*[,:]?\s*(?:ayah|ayat|aya|verse|v)\s*(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?", tekst):
        naam = re.sub(r"[^a-z ]", " ", m[1].replace("-", " ")).split()
        if naam and naam[0] in ("al", "an", "ar", "as", "ash", "at", "az", "ad"):
            naam = naam[1:]
        s = namen.get(" ".join(naam))
        if s:
            a = int(m[2])
            gevonden.add((s, a, int(m[3]) if m[3] else a))
    for s, a, b in gevonden:
        if 1 <= s <= 114 and 1 <= a <= b <= aantallen[s] and b - a < MAX_AYAHS:
            yield s, a, b


def past_in_short(s: int, a: int, b: int) -> bool:
    """Tekstcontrole en past elke ayah op één scherm?"""
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            _, ayahs = q.haal_ayah_data(s, a, b, q.RECITEURS[0]["edition"])
        q.WERKMAP.mkdir(exist_ok=True)
        for ay in ayahs:
            q.render_overlay(ay, s, "test", q.WERKMAP / "viraal_test.png")
        return True
    except Exception as e:
        print(f"    {s}:{a}-{b} afgewezen: {e}")
        return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--droog", action="store_true", help="niets wegschrijven")
    args = ap.parse_args()
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise SystemExit("APIFY_TOKEN ontbreekt.")

    print("TikTok doorzoeken via Apify (laatste 3 maanden)...")
    items = haal_tiktoks(token)
    print(f"  {len(items)} video's gevonden")

    namen = surah_namen()
    aantallen = {s["number"]: s["numberOfAyahs"] for s in q._get_json(f"{q.API}/surah")["data"]}
    score: dict[tuple, int] = defaultdict(int)
    keer: dict[tuple, int] = defaultdict(int)
    for it in items:
        tekst = " ".join([it.get("text") or ""] + [h.get("name", "") for h in it.get("hashtags") or []])
        for ref in vind_verwijzingen(tekst, namen, aantallen):
            score[ref] += int(it.get("playCount") or 0)
            keer[ref] += 1
    # Een stuk moet in minstens 2 video's genoemd worden: zo vallen toevallige
    # getallen (tijden, datums) weg.
    score = {k: v for k, v in score.items() if keer[k] >= 2}

    vg = q.laad(q.VOORTGANG, {"gedaan": []})
    bestaand = q.laad(q.WACHTRIJ, [])
    al = {f"{x['surah']}:{x['start']}-{x['eind']}" for x in bestaand} | set(vg.get("gedaan", []))

    nieuw = []
    for (s, a, b), views in sorted(score.items(), key=lambda x: -x[1]):
        sleutel = f"{s}:{a}-{b}"
        if sleutel in al:
            continue
        if past_in_short(s, a, b):
            nieuw.append({"surah": s, "start": a, "eind": b, "views": views, "bron": "tiktok"})
            print(f"  + {sleutel:<10} {views:>12,} views")
        if len(bestaand) + len(nieuw) >= WACHTRIJ_GROOTTE:
            break

    if args.droog:
        print("Droog: wachtrij niet aangepast.")
        return
    q.bewaar(q.WACHTRIJ, bestaand + nieuw)
    print(f"Wachtrij: {len(bestaand) + len(nieuw)} stukken ({len(nieuw)} nieuw).")


if __name__ == "__main__":
    main()
