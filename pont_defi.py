#!/usr/bin/env python3
"""Pont entre le script du tapis et le site de suivi.

Le script `ble_ftms.py` publie déjà l'état du tapis en local sur
ws://127.0.0.1:8899. Ce pont s'y abonne — sans le redémarrer — et envoie la
distance cumulée au site, qui n'a donc besoin d'aucun accès vers ton réseau.

Utilisation :

    python pont_defi.py --url https://defi.exemple.fr --token LE_JETON

Options utiles :
    --depart 2026-11-29T18:00   heure de départ du défi (mémorisée si absente)
    --record 843.94             record à battre, en km
    --interval 60               secondes entre deux envois
    --ws ws://127.0.0.1:8899    adresse du script local
"""

import argparse
import asyncio
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

FICHIER_DEPART = Path(__file__).resolve().parent / "depart-defi.json"


def charger_depart(depart_arg):
    if depart_arg:
        return datetime.fromisoformat(depart_arg)
    try:
        with open(FICHIER_DEPART, encoding="utf-8") as f:
            return datetime.fromisoformat(json.load(f)["depart"])
    except Exception:
        maintenant = datetime.now().replace(microsecond=0)
        try:
            with open(FICHIER_DEPART, "w", encoding="utf-8") as f:
                json.dump({"depart": maintenant.isoformat()}, f)
        except Exception:
            pass
        return maintenant


def envoyer(url, token, charge, timeout=10):
    """POST JSON vers le site. Renvoie (ok, message)."""
    donnees = json.dumps(charge).encode("utf-8")
    requete = urllib.request.Request(
        url.rstrip("/") + "/api/mesure",
        data=donnees,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Token": token,
            # Cloudflare bloque la signature par défaut de Python (erreur 1010)
            "User-Agent": "pont-defi/1.0",
        },
    )
    try:
        with urllib.request.urlopen(requete, timeout=timeout) as r:
            reponse = json.loads(r.read().decode("utf-8"))
            return bool(reponse.get("ok")), f"{reponse.get('n', '?')} points"
    except urllib.error.HTTPError as exc:
        corps = exc.read().decode("utf-8", "replace")
        try:
            detail = json.loads(corps).get("erreur", "")
        except Exception:
            detail = corps.strip()[:80]
        if "1010" in corps:
            detail = ("bloqué par Cloudflare (signature du client) — "
                      "vérifie que tu utilises la dernière version du pont")
        return False, f"HTTP {exc.code} {detail}".strip()
    except Exception as exc:
        return False, f"{type(exc).__name__} : {exc}"


async def principal():
    parser = argparse.ArgumentParser(description="Pont tapis → site de suivi")
    parser.add_argument("--url", required=True, help="adresse du site de suivi")
    parser.add_argument("--token", default=os.environ.get("DEFI_TOKEN", ""),
                        help="jeton de publication (ou variable DEFI_TOKEN)")
    parser.add_argument("--depart", help="heure de départ ISO, ex 2026-11-29T18:00")
    parser.add_argument("--record", type=float, default=843.94, help="record à battre, en km")
    parser.add_argument("--interval", type=float, default=60.0,
                        help="secondes entre deux envois (défaut 60 ; 30 accepte un défi de 7 jours)")
    parser.add_argument("--ws", default="ws://127.0.0.1:8899", help="WebSocket du script local")
    args = parser.parse_args()

    if not args.token:
        print("Jeton manquant : passe --token ou définis DEFI_TOKEN.", flush=True)
        return 1

    try:
        import websockets
    except ImportError:
        print("Le module websockets est nécessaire : pip install websockets", flush=True)
        return 1

    depart = charger_depart(args.depart)
    print(f"Départ du défi : {depart.isoformat(timespec='minutes')}", flush=True)
    print(f"Site           : {args.url}", flush=True)
    print(f"Script local   : {args.ws}", flush=True)
    print(f"Envoi toutes les {args.interval:g} s\n", flush=True)

    dernier_envoi = 0.0
    derniere_distance = None
    etat = {}

    while True:
        try:
            async with websockets.connect(args.ws, ping_interval=20, ping_timeout=20) as ws:
                print("Connecté au script du tapis.", flush=True)
                while True:
                    message = await ws.recv()
                    try:
                        etat = json.loads(message)
                    except Exception:
                        continue

                    distance = etat.get("distance_total_m")
                    if distance is None:
                        distance = etat.get("distance_m")
                    if distance is None:
                        continue

                    maintenant = time.monotonic()
                    # une mesure par intervalle, point. On n'anticipe que dans
                    # deux cas : le tout premier envoi, et un saut de distance
                    # anormal (reprise après une coupure), pour ne pas perdre
                    # de kilomètres.
                    premier = derniere_distance is None
                    saut = (derniere_distance is not None
                            and abs(distance - derniere_distance) >= 500)
                    if not premier and not saut and maintenant - dernier_envoi < args.interval:
                        continue
                    dernier_envoi = maintenant
                    derniere_distance = distance

                    ecoule = datetime.now() - depart
                    t = ecoule.total_seconds() / 3600.0
                    charge = {
                        "t": round(t, 4),
                        "d": round(distance / 1000.0, 3),
                        "record": args.record,
                        "start": depart.isoformat(timespec="minutes"),
                    }
                    ok, message_site = await asyncio.to_thread(
                        envoyer, args.url, args.token, charge)
                    marque = "ok " if ok else "ERREUR"
                    print(f"{datetime.now():%H:%M:%S}  {marque}  t={t:6.3f} h  "
                          f"d={distance / 1000:7.3f} km  ({message_site})", flush=True)
        except Exception as exc:
            print(f"Liaison perdue ({type(exc).__name__}) — nouvelle tentative dans 5 s", flush=True)
            await asyncio.sleep(5)


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(principal()) or 0)
    except KeyboardInterrupt:
        print("\narrêt du pont", flush=True)
