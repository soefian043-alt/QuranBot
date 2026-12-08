#!/usr/bin/env python3
"""
Koppelt YouTube aan de bot, in één keer:

  1. leest de OAuth-client (client_secret_*.json uit je Downloads)
  2. opent Google in je browser: jij logt in en kiest je YouTube-kanaal
  3. zet YT_CLIENT_ID, YT_CLIENT_SECRET en YT_REFRESH_TOKEN direct als
     GitHub Secrets (via `gh`). De waarden worden nergens getoond of bewaard.

    python3 koppel_youtube.py [pad/naar/client_secret.json]
"""
import glob
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

REPO = "soefian043-alt/QuranBot"
POORT = 8080
REDIRECT = f"http://localhost:{POORT}"
SCOPE = "https://www.googleapis.com/auth/youtube.upload"
code = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        p = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        code["code"] = p.get("code", [None])[0]
        code["error"] = p.get("error", [None])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("<h2>Klaar. Je kunt dit tabblad sluiten.</h2>".encode())

    def log_message(self, *a):
        pass


def zoek_client() -> str:
    if len(sys.argv) > 1:
        return sys.argv[1]
    kandidaten = sorted(glob.glob(os.path.expanduser("~/Downloads/client_secret_*.json")),
                        key=os.path.getmtime)
    if not kandidaten:
        sys.exit("Geen client_secret_*.json in Downloads. Klik in Google Cloud op 'Download JSON'.")
    return kandidaten[-1]


def zet_secret(naam: str, waarde: str) -> None:
    r = subprocess.run(["gh", "secret", "set", naam, "--repo", REPO],
                       input=waarde, text=True, capture_output=True)
    if r.returncode:
        sys.exit(f"Kon {naam} niet in GitHub zetten: {r.stderr.strip()}")
    print(f"  ✓ {naam} staat in GitHub")


def main():
    pad = zoek_client()
    data = json.load(open(pad))
    c = data.get("installed") or data.get("web")
    cid, csec = c["client_id"], c["client_secret"]
    print(f"Client gevonden: {os.path.basename(pad)}")

    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": REDIRECT, "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "consent"})
    print("\nJe browser opent nu. Log in en kies het YouTube-KANAAL waarop de bot moet posten.")
    print("Zie je 'Google hasn't verified this app'? Klik op Doorgaan/Continue: het is je eigen app.\n")
    webbrowser.open(url)

    server = HTTPServer(("localhost", POORT), Handler)
    while "code" not in code:
        server.handle_request()
    if code.get("error") or not code.get("code"):
        sys.exit(f"Inloggen afgebroken: {code.get('error')}")

    body = urllib.parse.urlencode({
        "code": code["code"], "client_id": cid, "client_secret": csec,
        "redirect_uri": REDIRECT, "grant_type": "authorization_code"}).encode()
    antwoord = json.load(urllib.request.urlopen("https://oauth2.googleapis.com/token", body))
    rtok = antwoord.get("refresh_token")
    if not rtok:
        sys.exit("Geen refresh token ontvangen. Probeer opnieuw.")

    print("Sleutels naar GitHub sturen...")
    zet_secret("YT_CLIENT_ID", cid)
    zet_secret("YT_CLIENT_SECRET", csec)
    zet_secret("YT_REFRESH_TOKEN", rtok)
    print("\nKlaar. De bot kan nu (privé) uploaden.")
    print(f"Het JSON-bestand mag je nu verwijderen: {pad}")


if __name__ == "__main__":
    main()
