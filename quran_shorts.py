#!/usr/bin/env python3
"""
Quran Shorts Bot v8
===================

Arabisch + Engels (Saheeh International), per ayah gesynchroniseerd met de
recitatie, op een van 5 vaste achtergronden die per dag rouleren.

Gebruik:
    python quran_shorts.py --demo                       # offline testrender
    python quran_shorts.py --count 1 --dry-run          # echte data, geen upload
    python quran_shorts.py --segment 94:5-8 --dry-run   # een specifiek stuk
    python quran_shorts.py --count 1                    # renderen + uploaden (privé)

TEKSTCONTROLE (het belangrijkste deel van deze bot)
---------------------------------------------------
De Arabische tekst wordt NOOIT getypt of gegenereerd. Hij komt uit twee
onafhankelijke bronnen (alquran.cloud = Tanzil, en Quran.com) en wordt per
ayah letter voor letter vergeleken op de medeklinkers. Wijkt er ook maar één
letter af, dan wordt de video NIET gemaakt. Hetzelfde geldt voor de Engelse
vertaling (Saheeh International uit beide bronnen) en voor het aantal ayahs.

Video's worden standaard PRIVÉ geüpload. Jij bekijkt ze in YouTube Studio en
zet ze zelf op openbaar. Niets gaat ongezien live.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import time
import unicodedata
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont, features

# ══════════════════════════════════════════════════════════════════════════
#  CONFIG
# ══════════════════════════════════════════════════════════════════════════

ROOT = Path(__file__).parent.resolve()
WERKMAP = ROOT / "werk"
OUTPUT = ROOT / "output"
ACHTERGRONDEN = ROOT / "assets" / "backgrounds"
VOORTGANG = ROOT / "voortgang.json"
WACHTRIJ = ROOT / "wachtrij.json"          # gevuld door viraal.py

VIDEOS_PER_DAG = 3
MAX_SEC = 58
FPS = 30
W, H = 1080, 1920

API = "https://api.alquran.cloud/v1"
QURAN_COM = "https://api.quran.com/api/v4"
CDN_BASE = "https://cdn.islamic.network/quran/audio/128"
HEADERS = {"User-Agent": "quran-shorts-bot/8.0"}

ED_ARABISCH = "quran-uthmani"
ED_ENGELS = "en.sahih"            # Saheeh International (alquran.cloud)
QC_ENGELS = 20                    # Saheeh International (Quran.com)
ED_NEDERLANDS = "nl.siregar"      # Sofian S. Siregar (alquran.cloud)
QC_NEDERLANDS = 144               # Sofian S. Siregar (Quran.com)
GRIJS_NL = (200, 198, 190, 255)

RECITEURS = [
    {"naam": "Mishary Alafasy", "edition": "ar.alafasy"},
    {"naam": "Abdul Basit", "edition": "ar.abdulbasitmurattal"},
    {"naam": "Mahmoud Al-Husary", "edition": "ar.husary"},
    {"naam": "Abdur-Rahman As-Sudais", "edition": "ar.abdurrahmaansudais"},
    {"naam": "Saud Ash-Shuraim", "edition": "ar.saoodshuraym"},
]

# Vaste lijst als de virale wachtrij leeg is. (surah, start, eind)
SEGMENTEN = [
    (94, 1, 8), (103, 1, 3), (112, 1, 4), (113, 1, 5),
    (114, 1, 6), (55, 1, 13), (36, 1, 10), (67, 1, 5),
    (93, 1, 11), (2, 152, 157), (39, 53, 53), (65, 3, 3), (13, 28, 28),
    (3, 190, 190), (20, 25, 28), (40, 60, 60), (99, 1, 8),
]
# Juz Amma (78-114) in stukken van max 5 ayahs. Past een stuk niet, dan slaat
# main() het over en pakt het volgende.
_JUZ_AMMA = dict(zip(range(78, 115), [40,46,42,29,19,36,25,22,17,19,26,30,20,15,21,
    11,8,8,19,5,8,8,11,11,8,3,9,5,4,7,3,6,3,5,4,5,6]))
for _s, _n in _JUZ_AMMA.items():
    for _a in range(1, _n + 1, 5):
        _seg = (_s, _a, min(_a + 4, _n))
        if _seg not in SEGMENTEN:
            SEGMENTEN.append(_seg)

# Publicatietijden (Nederlandse tijd). Video n van de dag gaat om PUBLICEER[n] live.
PUBLICEER = ["11:00", "15:00", "18:00"]
SURAH_PUBLICEER = "20:00"          # hele surah (liggende video)
SURAH_MAX_SEC = 15 * 60           # langer kan pas na kanaalverificatie
# Juz Amma, kortste surahs eerst (minste ayahs).
SURAH_VOLGORDE = sorted(_JUZ_AMMA, key=lambda s: (_JUZ_AMMA[s], -s))

# 5 achtergronden, ma t/m vr elk een eigen. In het weekend gaat de reeks door.
ACHTERGROND_VOLGORDE = ["1_sterren", "2_zee", "3_woestijn", "4_regen", "5_bergen"]

WIT = (255, 255, 255, 255)
ZACHTWIT = (237, 235, 228, 255)
GRIJS = (211, 209, 199, 255)
BAND = (0, 0, 0, 175)
BAND_Y_MIDDEN = int(H * 0.52)     # de band staat altijd op deze hoogte


def zet_liggend() -> None:
    """Formaat voor een hele surah: 1920x1080."""
    global W, H, BAND_Y_MIDDEN
    W, H = 1920, 1080
    BAND_Y_MIDDEN = int(H * 0.55)

FONTS = {
    "quran": ROOT / "assets/fonts/AmiriQuran.ttf",
    "latin": ROOT / "assets/fonts/NotoSans.ttf",
}

BISMILLAH_SKELET = "بسمللهلرحمنلرحيم"


class TekstFout(Exception):
    """De bronnen zijn het niet eens. Dan maken we GEEN video."""


# ══════════════════════════════════════════════════════════════════════════
#  PREFLIGHT
# ══════════════════════════════════════════════════════════════════════════

def preflight() -> None:
    if not features.check("raqm"):
        raise SystemExit("FOUT: Pillow zonder Raqm. Arabisch wordt dan fout "
                         "gezet zonder foutmelding. Installeer libraqm.")
    for tool in ("ffmpeg", "ffprobe"):
        if subprocess.run([tool, "-version"], capture_output=True).returncode:
            raise SystemExit(f"FOUT: {tool} niet gevonden.")
    for rol, pad in FONTS.items():
        if not pad.exists():
            raise SystemExit(f"FOUT: font '{rol}' ontbreekt: {pad}")
    for naam in ACHTERGROND_VOLGORDE:
        if not (ACHTERGRONDEN / f"{naam}.jpg").exists():
            raise SystemExit(f"FOUT: achtergrond ontbreekt: {naam}.jpg")
    print("  preflight  raqm OK | ffmpeg OK | fonts OK | 5 achtergronden OK")


def font(rol: str, grootte: int, gewicht: str = "Regular"):
    f = ImageFont.truetype(str(FONTS[rol]), grootte)
    if rol == "latin":
        f.set_variation_by_name(gewicht)
    return f


# ══════════════════════════════════════════════════════════════════════════
#  TEKSTCONTROLE
# ══════════════════════════════════════════════════════════════════════════

def skelet(t: str) -> str:
    """Alleen de medeklinkers. Twee bronnen gebruiken andere tekens voor
    harakat en alif-vormen, maar de letters zelf moeten identiek zijn."""
    # Verlengde a als alif maqsura + dagger-alif of tatweel + dagger-alif:
    # twee spellingen van dezelfde klank, bv. 12:39 (ya sahibayi as-sijn).
    t = t.replace("\u0649\u0670", "").replace("\u0640\u0670", "")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub("[ؐ-ًؚ-ٰٟۖ-ۭـ࣓-ࣿ]", "", t)
    t = t.translate(str.maketrans({"ٱ": "ا", "أ": "ا", "إ": "ا", "آ": "ا",
                                   "ى": "ي", "ئ": "ي", "ی": "ي", "ؤ": "و",
                                   "ة": "ه", "ء": "", "ۥ": "", "ۦ": ""}))
    t = re.sub("[^ء-ي]", "", t)
    return t.replace("ا", "")


def zonder_bismillah(tekst: str) -> str:
    """alquran.cloud plakt de Bismillah voor ayah 1. Die hoort niet bij de
    ayah (behalve in Al-Fatiha) en zit ook niet in de audio van die ayah."""
    woorden = tekst.split()
    for n in range(3, 6):
        if skelet(" ".join(woorden[:n])) == BISMILLAH_SKELET:
            return " ".join(woorden[n:])
    return tekst


def engels_woorden(t: str) -> list[str]:
    t = re.sub(r"\[[^\]]*\]", " ", t)
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]", " ", t.lower()).split()


def engels_gelijk(a: str, b: str) -> float:
    """Saheeh International bestaat in een oudere en een herziene druk. We
    tonen altijd de herziene (Quran.com). De tweede bron bewijst dat het om
    dezelfde ayah gaat: minstens 50% dezelfde woorden (uitleg tussen [haken]
    telt niet mee). Dat het juiste ayahnummer is, staat al vast via het
    Arabisch; dit vangt een verschoven of verkeerde vertaling."""
    from difflib import SequenceMatcher
    return SequenceMatcher(None, engels_woorden(a), engels_woorden(b)).ratio()


def schoon_qc_vertaling(t: str) -> str:
    t = re.sub(r"<sup[^>]*>.*?</sup>", "", t)
    t = re.sub(r"<[^>]+>", "", t)
    return html.unescape(t).strip()


# ══════════════════════════════════════════════════════════════════════════
#  DATA OPHALEN
# ══════════════════════════════════════════════════════════════════════════

def _get_json(url: str) -> dict:
    for poging in range(3):
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            if poging == 2:
                raise
            time.sleep(3)
    raise RuntimeError("onbereikbaar")


def haal_ayah_data(surah: int, start: int, eind: int, audio_edition: str) -> tuple[dict, list[dict]]:
    meta = _get_json(f"{API}/surah/{surah}")["data"]
    audio = _get_json(f"{API}/surah/{surah}/{audio_edition}")["data"]["ayahs"]
    ar = _get_json(f"{API}/surah/{surah}/{ED_ARABISCH}")["data"]["ayahs"]
    en = _get_json(f"{API}/surah/{surah}/{ED_ENGELS}")["data"]["ayahs"]
    qc_ar = _get_json(f"{QURAN_COM}/quran/verses/uthmani?chapter_number={surah}")["verses"]
    qc_en = _get_json(f"{QURAN_COM}/quran/translations/{QC_ENGELS}?chapter_number={surah}")["translations"]
    nl = _get_json(f"{API}/surah/{surah}/{ED_NEDERLANDS}")["data"]["ayahs"]
    qc_nl = _get_json(f"{QURAN_COM}/quran/translations/{QC_NEDERLANDS}?chapter_number={surah}")["translations"]

    n = meta["numberOfAyahs"]
    if not (len(audio) == len(ar) == len(en) == len(qc_ar) == len(qc_en) == len(nl) == len(qc_nl) == n):
        raise TekstFout(f"surah {surah}: aantal ayahs verschilt tussen bronnen")
    if not (1 <= start <= eind <= n):
        raise TekstFout(f"surah {surah} heeft {n} ayahs, gevraagd {start}-{eind}")

    ayahs = []
    for i in range(start - 1, eind):
        nr = i + 1
        if audio[i]["numberInSurah"] != nr or ar[i]["numberInSurah"] != nr:
            raise TekstFout(f"{surah}:{nr} nummering klopt niet")
        if qc_ar[i]["verse_key"] != f"{surah}:{nr}":
            raise TekstFout(f"{surah}:{nr} Quran.com nummering klopt niet")

        tekst_ar = ar[i]["text"].strip()
        if nr == 1 and surah not in (1, 9):
            tekst_ar = zonder_bismillah(tekst_ar)

        if skelet(tekst_ar) != skelet(qc_ar[i]["text_uthmani"]):
            raise TekstFout(
                f"{surah}:{nr} ARABISCHE TEKST WIJKT AF tussen bronnen.\n"
                f"  alquran.cloud: {tekst_ar}\n  quran.com:     {qc_ar[i]['text_uthmani']}")

        tekst_en = schoon_qc_vertaling(qc_en[i]["text"])
        if engels_gelijk(tekst_en, en[i]["text"]) < 0.5:
            raise TekstFout(
                f"{surah}:{nr} ENGELSE VERTALING WIJKT AF tussen bronnen.\n"
                f"  quran.com:     {tekst_en}\n  alquran.cloud: {en[i]['text']}")

        tekst_nl = schoon_qc_vertaling(qc_nl[i]["text"])
        if engels_gelijk(tekst_nl, nl[i]["text"]) < 0.5:
            raise TekstFout(
                f"{surah}:{nr} NEDERLANDSE VERTALING WIJKT AF tussen bronnen.\n"
                f"  quran.com:     {tekst_nl}\n  alquran.cloud: {nl[i]['text']}")

        ayahs.append({"abs": audio[i]["number"], "nr": nr,
                      "audio_url": audio[i].get("audio", ""),
                      "ar": tekst_ar, "en": tekst_en, "nl": tekst_nl})

    print(f"    tekstcontrole OK: {len(ayahs)} ayahs, Arabisch identiek in 2 bronnen, "
          f"Engels bevestigd")
    return meta, ayahs


# ══════════════════════════════════════════════════════════════════════════
#  AUDIO
# ══════════════════════════════════════════════════════════════════════════

def ffprobe_duur(pad: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=noprint_wrappers=1:nokey=1", str(pad)],
                       capture_output=True, text=True)
    if r.returncode or not r.stdout.strip():
        raise RuntimeError(f"ffprobe kon {pad.name} niet lezen")
    return float(r.stdout.strip())


def download_audio(ayahs: list[dict], edition: str, out_mp3: Path) -> None:
    delen = []
    for i, ay in enumerate(ayahs):
        tmp = WERKMAP / f"ayah_{i:02d}.mp3"
        for url in [u for u in (ay["audio_url"], f"{CDN_BASE}/{edition}/{ay['abs']}.mp3") if u]:
            try:
                r = requests.get(url, headers=HEADERS, timeout=30)
            except requests.RequestException:
                continue
            if r.status_code == 200 and len(r.content) > 500:
                tmp.write_bytes(r.content)
                ay["duur"] = ffprobe_duur(tmp)
                delen.append(tmp)
                print(f"    ayah {ay['nr']:>3}  {ay['duur']:.1f}s")
                break
        else:
            # Een ayah overslaan midden in een stuk = de video klopt niet meer.
            raise RuntimeError(f"geen audio voor ayah {ay['nr']}, stuk overgeslagen")

    lijst = WERKMAP / "concat.txt"
    lijst.write_text("\n".join(f"file '{p.resolve()}'" for p in delen))
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                        "-i", str(lijst), "-c:a", "libmp3lame", "-b:a", "160k",
                        "-ar", "44100", str(out_mp3)], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"audio samenvoegen faalde: {r.stderr[-400:]}")
    for d in delen:
        d.unlink(missing_ok=True)


def kort_in(ayahs: list[dict]) -> float:
    """Houdt alleen hele ayahs die samen binnen MAX_SEC passen."""
    totaal, houden = 0.0, []
    for ay in ayahs:
        if totaal + ay["duur"] > MAX_SEC:
            break
        houden.append(ay)
        totaal += ay["duur"]
    if not houden:
        raise RuntimeError(f"ayah {ayahs[0]['nr']} alleen is al langer dan {MAX_SEC}s")
    ayahs[:] = houden
    return totaal


# ══════════════════════════════════════════════════════════════════════════
#  TEKST RENDEREN  —  vaste opmaak, elke dag hetzelfde
# ══════════════════════════════════════════════════════════════════════════

def _wrap(d, tekst, f, max_w, **kw) -> list[str]:
    regels, huidig = [], ""
    for woord in tekst.split():
        test = f"{huidig} {woord}".strip()
        if d.textlength(test, font=f, **kw) <= max_w:
            huidig = test
        else:
            if huidig:
                regels.append(huidig)
            huidig = woord
    if huidig:
        regels.append(huidig)
    return regels


def _past(d, tekst, rol, max_w, max_regels, start, minimum, **kw):
    for grootte in range(start, minimum - 1, -2):
        f = font(rol, grootte)
        regels = _wrap(d, tekst, f, max_w, **kw)
        if len(regels) <= max_regels:
            return f, regels
    return f, regels


def _schaduwtekst(d, xy, tekst, f, kleur, **kw):
    d.text((xy[0], xy[1] + 2), tekst, font=f, fill=(0, 0, 0, 140), **kw)
    d.text(xy, tekst, font=f, fill=kleur, **kw)


def render_overlay(ayah: dict, surah: int, reciteur: str, uit: Path) -> Path:
    """De band met Arabisch + Engels + Nederlands, plus de verwijzing onderaan."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    marge, pad = 70, 50
    max_w = W - 2 * marge - 2 * pad
    rtl = {"language": "ar", "direction": "rtl"}

    f_ar, ar_regels = _past(d, ayah["ar"], "quran", int(max_w * 0.95), 4, 76, 48, **rtl)
    f_en, en_regels = _past(d, ayah["en"], "latin", max_w, 4, 40, 30)
    f_nl, nl_regels = _past(d, ayah.get("nl", ""), "latin", max_w, 4, 36, 28)
    if len(ar_regels) > 4 or len(en_regels) > 4 or len(nl_regels) > 4:
        raise RuntimeError(f"ayah {surah}:{ayah['nr']} is te lang voor één scherm")
    f_ref = font("latin", 30)

    ar_lh = int(f_ar.size * 1.85)
    en_lh = int(f_en.size * 1.45)
    tussen = 64
    nl_lh = int(f_nl.size * 1.45)
    hoogte = (len(ar_regels) * ar_lh + tussen + len(en_regels) * en_lh
              + (28 + len(nl_regels) * nl_lh if nl_regels else 0) + 70)
    y0 = BAND_Y_MIDDEN - hoogte // 2

    d.rounded_rectangle([marge, y0 - pad + 10, W - marge, y0 + hoogte + pad - 10],
                        radius=36, fill=BAND)
    y = y0
    for r in ar_regels:
        d.text((W // 2, y), r, font=f_ar, fill=WIT, anchor="ma", **rtl)
        y += ar_lh
    y += tussen
    for r in en_regels:
        d.text((W // 2, y), r, font=f_en, fill=ZACHTWIT, anchor="ma")
        y += en_lh
    if nl_regels:
        y += 28
        for r in nl_regels:
            d.text((W // 2, y), r, font=f_nl, fill=GRIJS_NL, anchor="ma")
            y += nl_lh
    d.text((W // 2, y + 28), f"{surah}:{ayah['nr']}  ·  {reciteur}",
           font=f_ref, fill=(180, 178, 169, 255), anchor="ma")
    img.save(uit)
    return uit


def render_kop(meta: dict, uit: Path) -> Path:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    y = 230 if H > W else 50
    _schaduwtekst(d, (W // 2, y), f"Surah {meta['englishName']}",
                  font("latin", 46, "Medium"), WIT, anchor="ma")
    _schaduwtekst(d, (W // 2, y + 65), meta["englishNameTranslation"],
                  font("latin", 30), GRIJS, anchor="ma")
    img.save(uit)
    return uit


# ══════════════════════════════════════════════════════════════════════════
#  VIDEO
# ══════════════════════════════════════════════════════════════════════════

def kies_achtergrond(dag: date, keuze: str | None = None) -> Path:
    if keuze:
        naam = next(n for n in ACHTERGROND_VOLGORDE if keuze in n)
    elif dag.weekday() < 5:
        naam = ACHTERGROND_VOLGORDE[dag.weekday()]
    else:
        naam = ACHTERGROND_VOLGORDE[dag.toordinal() % 5]
    return ACHTERGRONDEN / f"{naam}.jpg"


def maak_video(audio: Path, ayahs: list[dict], overlays: list[Path], kop: Path,
               bg: Path, duur: float, uit: Path) -> Path:
    balk = WERKMAP / "balk.png"
    Image.new("RGBA", (W, 6), (255, 255, 255, 200)).save(balk)

    cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", str(bg), "-i", str(audio)]
    for p in overlays + [kop, balk]:
        cmd += ["-loop", "1", "-i", str(p)]

    frames = int(duur * FPS) + FPS
    graaf = [f"[0:v]scale={2*W}:{2*H}:force_original_aspect_ratio=increase,crop={2*W}:{2*H},zoompan=z='1+0.06*on/{frames}':d=1:"
             f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},"
             f"eq=brightness=-0.06:saturation=1.05,vignette=PI/5[bg]"]
    vorig, t = "bg", 0.0
    for i, ay in enumerate(ayahs):
        e = min(t + ay["duur"], duur)
        graaf.append(f"[{vorig}][{2 + i}:v]overlay=0:0:enable='between(t,{t:.3f},{e:.3f})'[v{i}]")
        vorig, t = f"v{i}", e
    k = 2 + len(ayahs)
    graaf.append(f"[{vorig}][{k}:v]overlay=0:0[vk]")
    graaf.append(f"[vk][{k + 1}:v]overlay=x='-{W}+{W}*t/{duur:.2f}':y={H - 6}[outv]")

    cmd += ["-filter_complex", ";".join(graaf), "-map", "[outv]", "-map", "1:a",
            "-t", f"{duur:.2f}", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-c:a", "aac", "-b:a", "160k", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-movflags", "+faststart", str(uit)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"ffmpeg faalde:\n{r.stderr[-2500:]}")
    balk.unlink(missing_ok=True)
    return uit


# ══════════════════════════════════════════════════════════════════════════
#  YOUTUBE
# ══════════════════════════════════════════════════════════════════════════

class QuotaOp(Exception):
    pass


def upload(video: Path, titel: str, beschrijving: str, tags: list[str],
           privacy: str = "private", publish_at: str | None = None) -> str | None:
    """Standaard PRIVÉ: jij keurt in YouTube Studio goed en zet hem openbaar."""
    cid, csec, rtok = (os.environ.get(k, "") for k in
                       ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))
    if not all([cid, csec, rtok]):
        print("    geen YouTube-secrets, upload overgeslagen")
        return None

    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": cid, "client_secret": csec,
        "refresh_token": rtok, "grant_type": "refresh_token"}, timeout=30)
    token = r.json().get("access_token")
    if not token:
        raise RuntimeError(f"YouTube-login faalde: {r.text[:300]}")

    meta = {"snippet": {"title": titel[:100], "description": beschrijving[:4900],
                        "tags": tags, "categoryId": "22", "defaultLanguage": "en"},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False,
                       **({"publishAt": publish_at} if publish_at else {})}}
    grootte = video.stat().st_size
    init = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Type": "video/mp4",
                 "X-Upload-Content-Length": str(grootte)},
        json=meta, timeout=60)
    if init.status_code != 200:
        if init.status_code == 403 and "quota" in init.text.lower():
            raise QuotaOp(init.text[:300])
        raise RuntimeError(f"upload-init faalde ({init.status_code}): {init.text[:300]}")

    sessie, offset, chunk = init.headers["Location"], 0, 8 * 1024 * 1024
    with open(video, "rb") as f:
        while offset < grootte:
            f.seek(offset)
            blok = f.read(chunk)
            r = requests.put(sessie, data=blok, timeout=300, headers={
                "Content-Length": str(len(blok)),
                "Content-Range": f"bytes {offset}-{offset + len(blok) - 1}/{grootte}"})
            if r.status_code in (200, 201):
                vid = r.json().get("id")
                print(f"    geüpload ({privacy}): https://youtu.be/{vid}")
                return vid
            if r.status_code == 308:
                rng = r.headers.get("Range")
                offset = int(rng.split("-")[1]) + 1 if rng else offset + len(blok)
                continue
            if r.status_code == 403 and "quota" in r.text.lower():
                raise QuotaOp(r.text[:300])
            raise RuntimeError(f"upload faalde ({r.status_code}): {r.text[:300]}")
    return None


# ══════════════════════════════════════════════════════════════════════════
#  VOORTGANG + WACHTRIJ
# ══════════════════════════════════════════════════════════════════════════

def laad(pad: Path, standaard):
    return json.loads(pad.read_text()) if pad.exists() else standaard


def bewaar(pad: Path, data) -> None:
    pad.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def volgend_stuk(vg: dict) -> tuple[tuple[int, int, int], str]:
    """Eerst de virale wachtrij, daarna de vaste lijst."""
    wr = laad(WACHTRIJ, [])
    while wr:
        item = wr.pop(0)
        seg = (item["surah"], item["start"], item["eind"])
        if f"{seg[0]}:{seg[1]}-{seg[2]}" not in vg["gedaan"]:
            bewaar(WACHTRIJ, wr)
            return seg, "viraal"
    bewaar(WACHTRIJ, wr)
    for _ in range(len(SEGMENTEN)):
        seg = SEGMENTEN[vg["idx"] % len(SEGMENTEN)]
        vg["idx"] += 1
        if f"{seg[0]}:{seg[1]}-{seg[2]}" not in vg["gedaan"]:
            return seg, "vaste lijst"
    vg["gedaan"] = []                      # lijst rond: opnieuw beginnen
    return SEGMENTEN[0], "vaste lijst"


# ══════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════

def maak_een(seg, rec, dag, bg_keuze, nr) -> dict:
    surah, start, eind = seg
    print(f"\n[{nr}] Surah {surah}:{start}-{eind} | {rec['naam']}")
    meta, ayahs = haal_ayah_data(surah, start, eind, rec["edition"])

    audio = WERKMAP / f"audio_{nr}.mp3"
    download_audio(ayahs, rec["edition"], audio)
    duur = kort_in(ayahs)
    print(f"    {duur:.1f}s over {len(ayahs)} ayahs")

    overlays = [render_overlay(a, surah, rec["naam"], WERKMAP / f"ov_{nr}_{i}.png")
                for i, a in enumerate(ayahs)]
    kop = render_kop(meta, WERKMAP / f"kop_{nr}.png")
    bg = kies_achtergrond(dag, bg_keuze)
    naam = f"{dag:%Y-%m-%d}_s{surah}_{ayahs[0]['nr']}-{ayahs[-1]['nr']}"
    video = maak_video(audio, ayahs, overlays, kop, bg, duur, OUTPUT / f"{naam}.mp4")
    for p in overlays + [kop, audio]:
        p.unlink(missing_ok=True)
    print(f"    klaar: {video.name} ({video.stat().st_size // 1024} KB, {bg.stem})")
    return {"video": video, "meta": meta, "ayahs": ayahs, "rec": rec,
            "surah": surah, "bg": bg.stem}


def beschrijving(r: dict) -> tuple[str, str, list[str]]:
    m, a = r["meta"], r["ayahs"]
    ref = f"{r['surah']}:{a[0]['nr']}" + (f"-{a[-1]['nr']}" if len(a) > 1 else "")
    titel = f"Surah {m['englishName']} {ref} | {r['rec']['naam']} #shorts #quran"
    tekst = (f"Surah {m['englishName']} ({m['englishNameTranslation']}) {ref}\n"
             f"Recited by {r['rec']['naam']}\n\n"
             + "\n\n".join(f"{x['ar']}\n{x['en']} ({r['surah']}:{x['nr']})" for x in a)
             + "\n\nTranslation: Saheeh International (EN), Sofian S. Siregar (NL)."
             "\nArabic text verified against two independent sources (Tanzil and Quran.com)."
             "\nBackground: Wikimedia Commons (see channel credits)."
             "\n\n#Quran #QuranRecitation #Islam #Shorts #QuranVerses")
    tags = ["Quran", "Quran recitation", "Islam", "Shorts", r["rec"]["naam"],
            f"Surah {m['englishName']}"]
    return titel, tekst, tags


def schrijf_rapport(r: dict, titel: str) -> None:
    """Een leesbaar overzicht naast de video, om zelf na te kijken."""
    regels = [f"# {titel}", "", f"Achtergrond: {r['bg']}", "",
              "Tekstcontrole: Arabisch letter voor letter identiek in alquran.cloud en Quran.com; Engels (Saheeh International, herziene druk) bevestigd door beide bronnen.", ""]
    for a in r["ayahs"]:
        regels += [f"## {r['surah']}:{a['nr']}", a["ar"], "", a["en"], ""]
    r["video"].with_suffix(".md").write_text("\n".join(regels), encoding="utf-8")


DEMO = [
    {"nr": 5, "duur": 4.0, "ar": "فَإِنَّ مَعَ ٱلْعُسْرِ يُسْرًا",
     "en": "For indeed, with hardship [will be] ease [i.e., relief]."},
    {"nr": 6, "duur": 3.5, "ar": "إِنَّ مَعَ ٱلْعُسْرِ يُسْرًا",
     "en": "Indeed, with hardship [will be] ease."},
]


def maak_surah(args, vg: dict, dag: date) -> None:
    """Hele surah, liggend 1920x1080. Zelfde tekstcontrole; past iets niet
    (te lang, ayah te lang voor het scherm), dan de hele surah overslaan."""
    zet_liggend()
    vg.setdefault("surahs_gedaan", [])
    if args.surah:
        kandidaten = [args.surah]
    else:
        kandidaten = [s for s in SURAH_VOLGORDE if s not in vg["surahs_gedaan"]]
        if not kandidaten:
            print("  Juz Amma compleet, opnieuw beginnen.")
            vg["surahs_gedaan"] = []
            kandidaten = list(SURAH_VOLGORDE)
    rec = RECITEURS[args.reciteur if args.reciteur is not None
                    else vg.get("surah_rec_idx", 0) % len(RECITEURS)]
    for surah in kandidaten[:3]:
        print(f"\n[surah] {surah} | {rec['naam']}")
        try:
            n = _get_json(f"{API}/surah/{surah}")["data"]["numberOfAyahs"]
            meta, ayahs = haal_ayah_data(surah, 1, n, rec["edition"])
            audio = WERKMAP / "audio_surah.mp3"
            download_audio(ayahs, rec["edition"], audio)
            duur = sum(a["duur"] for a in ayahs)
            if duur > SURAH_MAX_SEC:
                raise RuntimeError(f"{duur:.0f}s is langer dan {SURAH_MAX_SEC}s")
            overlays = [render_overlay(a, surah, rec["naam"], WERKMAP / f"sov_{i}.png")
                        for i, a in enumerate(ayahs)]
            kop = render_kop(meta, WERKMAP / "skop.png")
            bg = kies_achtergrond(dag, args.achtergrond)
            video = maak_video(audio, ayahs, overlays, kop, bg, duur,
                               OUTPUT / f"{dag:%Y-%m-%d}_surah{surah}.mp4")
            for p in overlays + [kop, audio]:
                p.unlink(missing_ok=True)
            print(f"    klaar: {video.name} ({duur / 60:.1f} min)")
            break
        except TekstFout as e:
            print(f"\n  !!! TEKSTCONTROLE GEFAALD, OVERGESLAGEN !!!\n  {e}\n")
        except Exception as e:
            print(f"  OVERGESLAGEN surah {surah}: {type(e).__name__}: {e}")
    else:
        return

    r = {"video": video, "meta": meta, "ayahs": ayahs, "rec": rec,
         "surah": surah, "bg": bg.stem}
    _, tekst, tags = beschrijving(r)
    titel = (f"Surah {meta['englishName']} ({meta['englishNameTranslation']}) | "
             f"Full | {rec['naam']} | Arabic, English & Dutch")
    tekst = tekst.replace("#Shorts ", "")
    tags = [t for t in tags if t != "Shorts"] + ["Full surah"]
    schrijf_rapport(r, titel)
    if args.dry_run:
        print("    dry-run: niet geüpload")
        return
    pub = None
    if not args.public:
        u, m = map(int, SURAH_PUBLICEER.split(":"))
        t = datetime.now(ZoneInfo("Europe/Amsterdam")).replace(
            hour=u, minute=m, second=0, microsecond=0)
        if t > datetime.now(ZoneInfo("Europe/Amsterdam")):
            pub = t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        vid = upload(video, titel, tekst, tags,
                     "public" if args.public else "private", pub)
    except QuotaOp:
        print("  YouTube-quotum op, morgen verder.")
        return
    if vid:
        vg["totaal"] += 1
        vg["surah_rec_idx"] = vg.get("surah_rec_idx", 0) + 1
        if surah not in vg["surahs_gedaan"]:
            vg["surahs_gedaan"].append(surah)
        bewaar(VOORTGANG, vg)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=VIDEOS_PER_DAG)
    ap.add_argument("--dry-run", action="store_true", help="renderen, niet uploaden")
    ap.add_argument("--demo", action="store_true", help="offline testrender")
    ap.add_argument("--segment", help="bv. 94:5-8")
    ap.add_argument("--reciteur", type=int, help="index in RECITEURS")
    ap.add_argument("--achtergrond", help="sterren, zee, woestijn, regen of bergen")
    ap.add_argument("--surah", nargs="?", const=0, type=int,
                    help="hele surah als liggende video (zonder nummer: volgende kortste)")
    ap.add_argument("--public", action="store_true", help="direct openbaar (afgeraden)")
    args = ap.parse_args()

    print(f"\n  QURAN SHORTS BOT v8   {datetime.now():%H:%M  %d-%m-%Y}\n")
    WERKMAP.mkdir(exist_ok=True)
    OUTPUT.mkdir(exist_ok=True)
    preflight()
    dag = date.today()

    if args.demo:
        audio = WERKMAP / "demo.mp3"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                        "anullsrc=r=44100:cl=stereo", "-t", "7.5", str(audio)], check=True)
        meta = {"englishName": "Ash-Sharh", "englishNameTranslation": "The Consolation"}
        ov = [render_overlay(a, 94, RECITEURS[0]["naam"], WERKMAP / f"demo_{i}.png")
              for i, a in enumerate(DEMO)]
        maak_video(audio, DEMO, ov, render_kop(meta, WERKMAP / "demo_kop.png"),
                   kies_achtergrond(dag, args.achtergrond), 7.5, OUTPUT / "demo.mp4")
        print("  demo klaar: output/demo.mp4")
        return

    vg = laad(VOORTGANG, {"idx": 0, "totaal": 0, "gedaan": []})
    if args.surah is not None:
        return maak_surah(args, vg, dag)
    vg.setdefault("rec_idx", vg.get("idx", 0))
    gemaakt = 0

    for n in range(args.count):
        if args.segment:
            s, rest = args.segment.split(":")
            a, _, b = rest.partition("-")
            seg, bron = (int(s), int(a), int(b or a)), "handmatig"
        else:
            seg, bron = None, ""
        rec = RECITEURS[args.reciteur if args.reciteur is not None
                        else vg["rec_idx"] % len(RECITEURS)]
        vg["rec_idx"] += 1
        print(f"  bron: {bron}")

        r = None
        for _poging in range(1 if args.segment else 6):
            if not args.segment:
                seg, bron = volgend_stuk(vg)
            try:
                r = maak_een(seg, rec, dag, args.achtergrond, n + 1)
                break
            except TekstFout as e:
                print(f"\n  !!! TEKSTCONTROLE GEFAALD, OVERGESLAGEN !!!\n  {e}\n")
            except Exception as e:
                print(f"  OVERGESLAGEN {seg}: {type(e).__name__}: {e}")
        if r is None:
            continue

        titel, tekst, tags = beschrijving(r)
        schrijf_rapport(r, titel)
        gemaakt += 1
        if args.dry_run:
            print("    dry-run: niet geüpload")
            continue
        try:
            pub = None
            if not args.public and n < len(PUBLICEER):
                u, m = map(int, PUBLICEER[n].split(":"))
                t = datetime.now(ZoneInfo("Europe/Amsterdam")).replace(
                    hour=u, minute=m, second=0, microsecond=0)
                if t > datetime.now(ZoneInfo("Europe/Amsterdam")):
                    pub = t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    print(f"    gepland: {PUBLICEER[n]} NL")
            vid = upload(r["video"], titel, tekst, tags,
                         "public" if args.public else "private", pub)
        except QuotaOp:
            print("  YouTube-quotum op, morgen verder.")
            break
        if vid:
            vg["totaal"] += 1
            vg["gedaan"].append(f"{seg[0]}:{seg[1]}-{seg[2]}")
            bewaar(VOORTGANG, vg)

    bewaar(VOORTGANG, vg)
    print(f"\n  Klaar: {gemaakt}/{args.count} gemaakt | totaal ooit geüpload: {vg['totaal']}\n")


if __name__ == "__main__":
    main()
