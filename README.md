# VIE Scraper

[![Tests](https://github.com/LuCarpentier83/VIE-Scraper/actions/workflows/ci.yml/badge.svg)](https://github.com/LuCarpentier83/VIE-Scraper/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-14532d.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776ab.svg)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ed.svg)

Scraper et outil de veille **dédié exclusivement aux offres V.I.E / V.I.A** (**Volontariat International en Entreprise / Administration**, le dispositif français de mission à l'étranger géré par Business France pour les 18–28 ans de l'EEE).

Auto-hébergé, 100 % configurable, pour **tous les métiers** et **toutes les régions du monde** : il ne remonte que des missions **VIE / VIA** (les CDI, CDD et stages classiques publiés sur les sites carrières des entreprises sont filtrés automatiquement).

1 installation = 1 personne : tu lances un seul conteneur Docker (aucun `.env` obligatoire), tu configures ton profil en une minute dans ton navigateur, et l'application scanne en continu les portails VIE et sites carrières, déduplique les annonces, les note sur 100 et t'alerte sur Telegram.

---

## Fonctionnalités

- **Assistant de configuration (`/setup`) & Réglages à chaud (`/reglages`)** : toute la configuration et les presets sont stockés en SQLite (`data/vie.db`). Les scrapers actifs, le scoring, les alertes Telegram et le planificateur se rechargent **immédiatement sans redémarrer Docker**.
- **Tous les métiers (catégories + sous-catégories)** : 8 grands domaines dépliables en 34 sous-catégories bilingues FR/EN (**Tech / Data / IA**, **Finance / Audit**, **Business / Sales**, **Marketing / Produit**, **Industrie / Ingénierie**, **Supply Chain / Achats**, **Conseil / Gestion de projet**, **RH / Juridique**), mode **tous métiers** (sans filtre) + mots-clés bonus / à éviter + durée min/max libre (ou sans plafond).
- **Monde entier** : 12 régions mondiales configurables par priorité (+30 / +20 / +10), villes prioritaires (+30), pays exclus (FR/EN) et mode **Monde entier**.
- **Sources VIE intégrées & scrapers dynamiques** : 7 packs activables en un clic (portails VIE officiels + grands groupes qui recrutent en VIE) + ajout/suppression à chaud de n'importe quelle entreprise (`SmartRecruiters`, `Greenhouse`, `Workable`, `Workday`, `Phenom`, `HTML`).
- **Scoring transparent (0–100)** : chaque offre VIE affiche le détail exact de sa note (« Pourquoi 82/100 ? »), l'indemnité mensuelle VIE (lue ou estimée selon le barème pays) et regroupe automatiquement les doublons publiés sur plusieurs sites.
- **Alertes Telegram configurables dans l'UI** : alertes immédiates sur les meilleures offres, résumé quotidien à l'heure de ton choix, collage du token BotFather et **détection automatique du Chat ID en 1 clic**.
- **Boutons Telegram** : ⭐ favori, ✅ postulé, 🙈 masquer directement sous chaque alerte ; message si une source tombe en panne (3 échecs d'affilée) et quand elle revient.
- **Contrats locaux à part** : les offres des chambres de commerce qui ne sont pas des VIE sont étiquetées, hors de la liste par défaut et sans alerte.
- **Notes qui apprennent** : dès 5 offres gardées et 5 masquées, tes choix ajustent les notes (±10 au plus, expliqué dans le détail).
- **Suivi de candidatures** : favoris, candidatures datées, étapes (envoyée, relancée, entretien, proposition, refus), rappel Telegram après 10 jours, masquage avec annulation, notes personnelles, interface légère et responsive (clair/sombre, sans framework JS).

> Au premier lancement, les offres VIE déjà en ligne sont indexées sans spammer : tu reçois un unique message de bienvenue avec le top actuel. Seules les nouvelles offres déclenchent ensuite des alertes.

---

## 1. Démarrage rapide (2 minutes, aucun `.env` requis)

Prérequis : **Docker Desktop** (Windows / macOS), **OrbStack** (macOS) ou **Docker Engine** avec Docker Compose ≥ v2.24 (Linux).

```bash
git clone https://github.com/LuCarpentier83/VIE-Scraper.git
cd VIE-Scraper
docker compose up -d --build
```

Ouvre ensuite **<http://localhost:8000>** :
1. L'assistant **`/setup`** s'affiche automatiquement.
2. Choisis ton métier, tes destinations, tes packs de sources et (optionnel) ton bot Telegram.
3. Clique sur **Enregistrer et lancer le premier scan** (suivi en direct : `docker compose logs -f`).

*(Sur une installation existante qui contient déjà des offres dans `data/vie.db`, l'application s'ouvre directement sur tes offres sans repasser par `/setup` ; l'onglet **Réglages** reste disponible à tout moment.)*

---

## 2. Sources & ATS supportés

| Pack intégré | Sources incluses |
|---|---|
| **Portails VIE généralistes** | Business France (officiel, Playwright), iAgora |
| **Banque & Assurance** | Société Générale, Coface |
| **Industrie, Aéro & Énergie** | Thales, Airbus, Air Liquide, Veolia, Egis |
| **Tech, ESN & Deep-Tech** | ALTEN, Sopra Steria, Amadeus, Ubisoft, Eurofins, VusionGroup, Dataiku, Mirakl, Algolia, Shift Technology, Exotec, Pasqal |
| **Automobile, Matériaux & Agro-industrie** | Renault Group, Stellantis, Michelin, Valeo, Imerys, Lesaffre |
| **Santé, Spiritueux & Télécoms** | Sanofi, Ipsen, Pernod Ricard, Orange |
| **CCI Asie-Pacifique** *(optionnel)* | CCI France Singapour, Thaïlande, Vietnam, Corée, Australie, Nouvelle-Zélande |

Depuis **Réglages › Entreprises personnalisées**, tu peux ajouter dynamiquement n'importe quelle entreprise utilisant :
- **SmartRecruiters** (`company_id`), **Greenhouse** (`board`), **Workable** (`account`)
- **Workday** (URL `*.myworkdayjobs.com`, espacé automatiquement à 1 essai / 24 h)
- **Phenom** (URL du portail carrière) ou **Page web HTML** (URL + sélecteur CSS)

Seules les annonces dont le titre mentionne `VIE` / `V.I.E` / `Volontariat International en Entreprise` sont conservées sur les sites carrières.

---

## 3. Alertes Telegram (optionnel, 2 minutes)

Tu ne donnes ni ton compte ni ton numéro : tu crées ton propre bot Telegram qui ne peut que t'envoyer des messages.

1. Dans Telegram, écris à **@BotFather** → `/newbot` → choisis un nom puis un identifiant finissant par `bot`.
2. Copie le **token** (`123456789:AAF…`), ouvre ton bot et envoie-lui `/start`.
3. Dans **`/setup`** ou **Réglages**, colle le token, clique sur **Détecter mon Chat ID** → **Enregistrer** → **Tester Telegram**.

*(Les variables `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` et `PUBLIC_URL` dans `.env` restent également supportées si tu préfères une configuration par fichier.)*

---

## 4. Démarrage automatique au boot

Pour que Docker et l'application démarrent automatiquement dès l'allumage de la machine :

- **Windows (Planificateur de tâches, PowerShell)** :
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart-windows.ps1
  # Désinstallation : .\scripts\uninstall-autostart-windows.ps1
  ```
- **macOS (LaunchAgent `launchd`)** :
  ```bash
  ./scripts/install-autostart-mac.sh            # ou --https avec Caddy
  # Désinstallation : ./scripts/uninstall-autostart-mac.sh
  ```
  *(Pour empêcher la mise en veille sur secteur : `sudo pmset -c sleep 0 && sudo pmset -c displaysleep 10`.)*
- **Linux (`systemd`)** :
  ```bash
  sudo ./scripts/install-autostart-linux.sh     # ou --https avec Caddy
  ```

---

## 5. Accès distant & sécurité

L'interface n'a **pas de compte utilisateur** (protection CSRF active sur toutes les actions). Seuls les **Réglages** demandent, une fois par appareil, un code à 6 chiffres reçu sur Telegram (ou lu dans `docker compose logs app` sans Telegram). Par défaut, `docker-compose.yml` n'écoute que sur **`127.0.0.1:8000`** (ta machine locale uniquement).

- **Option A — Tailscale (recommandée, gratuite, sans ouvrir de port)** : installe [Tailscale](https://tailscale.com/download) sur ta machine et ton téléphone, puis lance `tailscale serve 8000` (HTTPS privé sur ton tailnet) ou définis `BIND_HOST=100.x.y.z` dans `.env`. Renseigne l'adresse dans **Lien public** (onglet **Réglages**) pour les liens Telegram.
- **Option B — Cloudflare Tunnel** : tunnel HTTPS sans ouverture de port (`COOKIE_SECURE=true` dans `.env` + Cloudflare Access recommandé).
- **Option C — Reverse proxy Caddy HTTPS intégré** : redirige les ports `80` et `443` sur ta box/serveur, renseigne `DOMAIN`, `COOKIE_SECURE=true`, `FORWARDED_ALLOW_IPS=*` et `PUBLIC_URL` dans `.env`, décommente `basic_auth` dans [`Caddyfile`](Caddyfile), puis lance `docker compose --profile https up -d`.

Voir [SECURITY.md](SECURITY.md) pour les bonnes pratiques détaillées.

---

## 6. Export / Import YAML & commandes utiles

Une fois enregistrée dans `/setup` ou `/reglages`, la configuration SQLite prend le pas sur `config.yaml` (qui sert de repli initial). Tu peux télécharger ou réimporter un `config.yaml` validé à chaud depuis **Réglages › Avancé** (les identifiants Telegram ne sont jamais inclus dans l'export).

```bash
# Mettre à jour l'application (tes données dans data/ sont conservées)
git pull && docker compose up -d --build

# Commandes CLI dans le conteneur
docker compose exec app python -m app.cli scan
docker compose exec app python -m app.cli digest
docker compose exec app python -m app.cli rescore
docker compose exec app python -m app.cli test-source "Thales"

# Journaux & sauvegarde
docker compose logs --tail 100 app
cp data/vie.db sauvegarde-vie.db
```

---

## 7. Architecture & développement

Stack : **Python 3.12 · FastAPI · SQLite (WAL) · APScheduler · httpx · Playwright · Jinja2** (sans framework front).

```text
app/
├── main.py          # Interface web (/ , /suivi, /sources, /reglages, /setup) + planificateur
├── presets.py       # Presets métiers, régions mondiales, packs de sources & build_config
├── scoring.py       # Notation transparente 0–100 et matching géographique FR/EN
├── learning.py      # Ajustement des notes d'après tes favoris et offres masquées
├── telegram_bot.py  # Boutons sous les alertes Telegram
├── listing.py       # Recherche plein texte, filtres et déduplication inter-sources
├── db.py            # SQLite (offres, runs, app_config, presets)
├── config.py        # Chargement .env / config.yaml / SQLite + validation stricte
├── runner.py        # Orchestration des scans, backfill des détails et rechargement à chaud
├── notify.py        # Alertes Telegram HTML, détection Chat ID et validation URL/SSRF
├── pay.py           # Pays ISO, noms français, variantes villes et estimation d'indemnité
└── sources/         # Scrapers (businessfrance, iagora, smartrecruiters, greenhouse, workable, workday, phenom, societegenerale, engagementjeunes, html)
```

```bash
pip install -r requirements.txt pytest
python -m pytest tests -v
DISABLE_SCHEDULER=1 uvicorn app.main:app --reload
```

Voir [CONTRIBUTING.md](CONTRIBUTING.md) pour proposer une nouvelle source ou une amélioration.

---

## Notice d'usage & Licence

- Projet open source **non affilié** à Business France, iAgora ni aux entreprises ou chambres de commerce citées.
- Conçu pour un usage personnel raisonnable : respecte `robots.txt`, limite la fréquence des requêtes (≈ 1 s entre requêtes Business France, 1 essai/24 h sur Workday) et ne contourne aucun dispositif anti-robot.
- Distribué sous **licence MIT** — voir [LICENSE](LICENSE). Toutes les dépendances Python (`FastAPI`, `Uvicorn`, `Jinja2`, `httpx`, `APScheduler`, `PyYAML`, `BeautifulSoup4`, `Playwright`) sont sous licences open source permissives (MIT / BSD-3-Clause / Apache-2.0).
