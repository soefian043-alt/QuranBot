# Quran Shorts Bot v8

Maakt elke dag een YouTube Short: Arabisch + Engels (Saheeh International),
gesynchroniseerd met de recitatie, op een van 5 achtergronden.

## Hoe de tekst beschermd wordt
- De Arabische tekst wordt nooit getypt of gegenereerd. Hij komt uit **twee bronnen**
  (alquran.cloud/Tanzil en Quran.com) en wordt per ayah letter voor letter vergeleken.
  Getest op alle 6236 ayahs: 0 afwijkingen.
- Wijkt een letter af, dan wordt er **geen video** gemaakt.
- Engels = Saheeh International (herziene druk, Quran.com), bevestigd door de tweede bron.
- De Bismillah wordt niet aan ayah 1 geplakt (hoort er niet bij, zit niet in de audio).
- Ayahs die niet op één scherm passen worden overgeslagen, nooit afgekapt.
- Uploads zijn **privé**. Jij bekijkt ze in YouTube Studio en zet ze zelf op openbaar.
- Naast elke video staat een `.md`-bestand met de tekst om na te lezen.

## Achtergronden (vaste rotatie)
| Dag | Achtergrond |
|---|---|
| maandag | sterren |
| dinsdag | zee |
| woensdag | woestijn |
| donderdag | regen |
| vrijdag | bergen |
| weekend | reeks loopt door |

Bronvermelding: `assets/backgrounds/CREDITS.md`.

## Virale wachtrij (Apify)
`viraal.py` zoekt elke maandag op TikTok naar de meest bekeken Quran-video's van de
laatste 3 maanden, haalt daar alleen het **nummer** van de ayah uit, en zet die vooraan
in de wachtrij. Tekst en audio komen altijd uit de gecontroleerde bronnen.

## Lokaal draaien
```
.venv/bin/python quran_shorts.py --segment 94:5-8 --dry-run
.venv/bin/python quran_shorts.py --count 1 --dry-run
APIFY_TOKEN=... .venv/bin/python viraal.py --droog
```

## GitHub Secrets (Settings > Secrets and variables > Actions)
- `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN` (via `python get_token.py`)
- `APIFY_TOKEN` (apify.com > Settings > API & Integrations)
