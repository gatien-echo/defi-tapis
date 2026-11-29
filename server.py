#!/usr/bin/env python3
"""Serveur de suivi 7 jours — version auto-hébergée.

Il reprend l'application de Julien sans la modifier : la page publique lit
`data.json`, le poste de saisie publie vers `save.php`. Ces deux adresses sont
ici servies dynamiquement, sans PHP ni FTP.

En plus, `POST /api/mesure` accepte un point envoyé par le pont installé sur
l'ordinateur du tapis : c'est ce qui rend le suivi automatique, sans ouvrir de
port sur le réseau local.

Variables d'environnement :
  DEFI_TOKEN   jeton attendu dans l'en-tête X-Token (obligatoire)
  DATA_DIR     dossier de persistance (défaut : ./data)
  PORT         port d'écoute (défaut : 8000)
"""

import json
import os
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

RACINE = Path(__file__).resolve().parent
PUBLIC = RACINE / "public"
DATA_DIR = Path(os.environ.get("DATA_DIR", RACINE / "data"))
FICHIER = DATA_DIR / "data.json"
TOKEN = os.environ.get("DEFI_TOKEN", "")
PORT = int(os.environ.get("PORT", "8000"))
RECORD_DEFAUT = 843.94
MAX_POINTS = 20000

verrou = threading.Lock()
etat = {
    "record": RECORD_DEFAUT,
    "fade": 0,
    "start": "",
    "entries": [],
    "updated": "",
}


def charger():
    global etat
    try:
        with open(FICHIER, encoding="utf-8") as f:
            donnees = json.load(f)
        if isinstance(donnees, dict) and isinstance(donnees.get("entries"), list):
            etat.update({k: donnees.get(k, etat[k]) for k in etat})
            print(f"état chargé : {len(etat['entries'])} point(s)", flush=True)
    except FileNotFoundError:
        print("aucun état existant, on démarre vide", flush=True)
    except Exception as exc:
        print(f"état illisible ({exc}), on repart vide", flush=True)


def sauver():
    """Écriture atomique : un fichier temporaire puis un renommage."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        etat["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        tmp = FICHIER.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(etat, f)
        os.replace(tmp, FICHIER)
    except Exception as exc:
        print(f"sauvegarde impossible : {exc}", flush=True)


def nettoyer_entree(e):
    if not isinstance(e, dict):
        return None
    try:
        t = float(e.get("t"))
        d = float(e.get("d"))
    except (TypeError, ValueError):
        return None
    if not (0 < t <= 168 and 0 <= d < 3000):
        return None
    return {"t": round(t, 4), "d": round(d, 3)}


class Handler(BaseHTTPRequestHandler):
    server_version = "defi-tapis"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)

    # ---------- outils ----------
    def _envoyer(self, code, corps, type_="application/json; charset=utf-8"):
        donnees = corps.encode("utf-8") if isinstance(corps, str) else corps
        self.send_response(code)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(donnees)))
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(donnees)

    def _json(self, code, objet):
        self._envoyer(code, json.dumps(objet, ensure_ascii=False))

    def _lire_corps(self, limite=2_000_000):
        try:
            longueur = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if longueur <= 0 or longueur > limite:
            return None
        return self.rfile.read(longueur)

    def _token_ok(self):
        if not TOKEN:
            return False
        recu = self.headers.get("X-Token") or ""
        # comparaison à temps constant
        if len(recu) != len(TOKEN):
            return False
        ecart = 0
        for a, b in zip(recu, TOKEN):
            ecart |= ord(a) ^ ord(b)
        return ecart == 0

    # ---------- lecture ----------
    def do_GET(self):
        chemin = urlparse(self.path).path
        if chemin in ("/", "/index.html"):
            try:
                with open(PUBLIC / "index.html", "rb") as f:
                    self._envoyer(200, f.read(), "text/html; charset=utf-8")
            except FileNotFoundError:
                self._envoyer(500, "index.html manquant", "text/plain; charset=utf-8")
        elif chemin == "/data.json":
            with verrou:
                self._json(200, etat)
        elif chemin == "/api/etat":
            with verrou:
                derniere = etat["entries"][-1] if etat["entries"] else None
                self._json(200, {
                    "points": len(etat["entries"]),
                    "derniere": derniere,
                    "start": etat["start"],
                    "record": etat["record"],
                    "updated": etat["updated"],
                    "token_configure": bool(TOKEN),
                })
        elif chemin == "/sante":
            self._json(200, {"ok": True, "points": len(etat["entries"])})
        else:
            self._json(404, {"ok": False, "erreur": "inconnu"})

    # ---------- écriture ----------
    def do_POST(self):
        chemin = urlparse(self.path).path
        if chemin not in ("/save.php", "/api/mesure"):
            self._json(404, {"ok": False, "erreur": "inconnu"})
            return
        if not self._token_ok():
            self._json(403, {"ok": False, "erreur": "jeton invalide"})
            return
        corps = self._lire_corps()
        if not corps:
            self._json(400, {"ok": False, "erreur": "corps vide"})
            return
        try:
            recu = json.loads(corps.decode("utf-8"))
        except Exception:
            self._json(400, {"ok": False, "erreur": "JSON invalide"})
            return
        if not isinstance(recu, dict):
            self._json(400, {"ok": False, "erreur": "objet attendu"})
            return

        if chemin == "/save.php":
            self._sauver_tout(recu)
        else:
            self._ajouter_point(recu)

    def _sauver_tout(self, recu):
        """Contrat du save.php d'origine : la page envoie l'état complet."""
        entrees = recu.get("entries")
        if not isinstance(entrees, list):
            self._json(400, {"ok": False, "erreur": "entries manquant"})
            return
        propres = [p for p in (nettoyer_entree(e) for e in entrees) if p]
        propres.sort(key=lambda p: p["t"])
        with verrou:
            if float(recu.get("record") or 0) > 0:
                etat["record"] = float(recu["record"])
            if recu.get("fade") in (0, 0.0, 0.1, 0.2, 0.3):
                etat["fade"] = float(recu["fade"])
            demarrage = str(recu.get("start") or "")[:16]
            if demarrage:
                etat["start"] = demarrage
            etat["entries"] = propres[:MAX_POINTS]
            sauver()
            nombre = len(etat["entries"])
        self._json(200, {"ok": True, "n": nombre, "updated": etat["updated"]})

    def _ajouter_point(self, recu):
        """Point unique envoyé par le pont : on remplace celui de même instant."""
        point = nettoyer_entree(recu)
        if not point:
            self._json(400, {"ok": False, "erreur": "point invalide (t en heures, d en km)"})
            return
        with verrou:
            if float(recu.get("record") or 0) > 0:
                etat["record"] = float(recu["record"])
            demarrage = str(recu.get("start") or "")[:16]
            if demarrage:
                etat["start"] = demarrage

            entrees = [e for e in etat["entries"] if abs(e["t"] - point["t"]) > 0.00005]
            entrees.append(point)
            entrees.sort(key=lambda e: e["t"])
            # au-delà de la limite, on garde un point sur deux : la courbe reste
            # fidèle, alors qu'une troncature effacerait le début du défi
            while len(entrees) > MAX_POINTS:
                entrees = entrees[::2] + ([entrees[-1]] if len(entrees) % 2 else [])
            etat["entries"] = entrees
            sauver()
            nombre = len(etat["entries"])
        self._json(200, {"ok": True, "n": nombre, "point": point, "updated": etat["updated"]})


def principal():
    charger()
    if not TOKEN:
        print("ATTENTION : DEFI_TOKEN n'est pas défini, aucune écriture ne sera acceptée.", flush=True)
    serveur = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"en écoute sur 0.0.0.0:{PORT} — {len(etat['entries'])} point(s) en mémoire", flush=True)
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        print("\narrêt", flush=True)
        with verrou:
            sauver()


if __name__ == "__main__":
    principal()
