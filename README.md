# Suivi 7 jours sur tapis — version auto-hébergée

Reprise de l'application de Julien (`index.html`) avec un serveur à la place du
PHP. La page n'est **pas modifiée** : elle lit `data.json` et publie vers
`save.php`, adresses servies ici dynamiquement.

## Pourquoi un serveur

L'ordinateur relié au tapis n'a pas d'accès entrant depuis internet. Il pousse
donc ses données vers le site ; le site les sert aux visiteurs. Aucun port à
ouvrir, aucun tunnel à installer sur le poste.

```
ordinateur du tapis                          serveur (Coolify)
┌─────────────────────────┐                 ┌──────────────────────┐
│ ble_ftms.py (déjà lancé)│                 │ server.py            │
│   ws://127.0.0.1:8899   │                 │  GET  /  → page      │
│         ▲               │   POST /api/    │  GET  /data.json     │
│         │ lecture       │   mesure        │  POST /save.php      │
│   pont_defi.py ─────────┼────────────────▶│  volume /app/data    │
└─────────────────────────┘   (sortant)     └──────────────────────┘
```

## Côté serveur

Variables d'environnement :

| Variable | Rôle |
| --- | --- |
| `DEFI_TOKEN` | jeton attendu dans l'en-tête `X-Token` — obligatoire, sinon aucune écriture |
| `DATA_DIR` | dossier de persistance (défaut `/app/data`, à monter en volume) |
| `PORT` | port d'écoute (défaut `8000`) |

### Points d'entrée

| Méthode | Chemin | Rôle |
| --- | --- | --- |
| GET | `/` | la page publique |
| GET | `/data.json` | l'état complet (pas de cache) |
| GET | `/api/etat` | résumé : nombre de points, dernier point, jeton configuré |
| GET | `/sante` | vérification de vie |
| POST | `/save.php` | contrat d'origine, état complet (poste de saisie) |
| POST | `/api/mesure` | un point `{t, d, record?, start?}` envoyé par le pont |

`t` est en heures depuis le départ (0 à 168), `d` en kilomètres.

## Côté tapis

Deux processus, indépendants :

1. `ble_ftms.py --auto` — lit le Bluetooth et publie en local sur `ws://127.0.0.1:8899`.
2. `pont_defi.py` — s'abonne à ce flux et envoie la distance cumulée au site.

**Le pont ne redémarre pas le script du tapis** : il se branche sur ce qui est
déjà publié.

```
python pont_defi.py --url https://defi.exemple.fr --token LE_JETON
```

Options : `--depart 2026-11-29T18:00` (mémorisé dans `depart-defi.json` s'il est
omis), `--record 843.94`, `--interval 10`, `--ws ws://127.0.0.1:8899`.
