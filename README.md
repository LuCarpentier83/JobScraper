# VIE Watch (JobScraper)

[![Tests](https://github.com/LuCarpentier83/JobScraper/actions/workflows/ci.yml/badge.svg)](https://github.com/LuCarpentier83/JobScraper/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-14532d.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776ab.svg)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ed.svg)

Ta veille **VIE** personnelle et configurable (1 installation = 1 personne), pour **n'importe quel métier** (Tech/Data/IA, Finance/Audit, Business/Sales, Marketing/Produit, Industrie/Ingénierie, Supply Chain, Conseil, RH/Juridique…) et **n'importe quelle région du monde**.

Au premier lancement, un **assistant de configuration** (`/setup`) te permet de choisir en une minute :
- tes **domaines métier**, mots-clés bonus/à éviter et durée souhaitée ;
- tes **destinations** dans le monde (prioritaires, souhaitées, acceptables, ou monde entier) ;
- tes **packs de sources** (Business France, iAgora, banques, industrie/énergie, tech/scale-ups, CCI Asie-Pacifique) + tes propres entreprises ajoutées dynamiquement ;
- tes **alertes Telegram** directement depuis l'interface web (token + détection automatique du Chat ID en 1 clic).

Tout est stocké en base SQLite (presets + configuration active) et appliqué **à chaud sans redémarrer Docker**.

- **Alerte Telegram immédiate** quand une nouvelle offre dans tes destinations atteint ton seuil ;
- **Résumé quotidien** à l'heure de ton choix ;
- **Interface web** avec onglets Offres, Suivi (favoris et candidatures datées), Sources et **Réglages**, filtres combinables, déduplication inter-sources et notes.

> Au premier lancement, les offres déjà en ligne sont indexées sans spammer : tu reçois un seul message de bienvenue avec le top actuel. Ensuite, seules les nouvelles offres déclenchent une alerte.

---

## 1. Démarrage rapide (2 minutes, aucun `.env` requis)

Prérequis : **Docker Desktop** (Windows/Mac), **OrbStack** (Mac) ou **Docker Engine** avec Docker Compose ≥ v2.24 (Linux).

```bash
git clone https://github.com/LuCarpentier83/JobScraper.git
cd JobScraper
docker compose up -d --build
```

Ouvre ensuite **<http://localhost:8000>** :
1. L'assistant **`/setup`** s'affiche automatiquement.
2. Choisis ton métier, tes destinations, tes packs de sources et (optionnel) ton bot Telegram.
3. Clique sur **Enregistrer et lancer le premier scan** (tu peux suivre les journaux avec `docker compose logs -f`).

*(Sur une installation existante qui contient déjà des offres, rien ne change : l'appli garde ton profil et tu peux ajuster tes réglages à tout moment dans l'onglet **Réglages**.)*

---

## 2. Telegram & démarrage automatique

### Configurer Telegram dans l'interface (2 minutes, optionnel)
Tu ne donnes **ni ton compte ni ton numéro** : tu crées un petit bot à toi qui ne peut que t'envoyer des messages.

1. Sur Telegram, écris à **@BotFather** → `/newbot` → choisis un nom puis un identifiant qui finit par `bot`.
2. Copie le **token** (`123456789:AAF…`), ouvre ton bot et envoie-lui `/start`.
3. Dans VIE Watch (**Réglages** ou **`/setup`**), colle le token et clique sur **Détecter mon Chat ID** → **Enregistrer** → **Tester Telegram**.

### Empêcher la mise en veille (Mac)
Un ordinateur en veille ne scanne plus. Sur Mac (une seule fois dans le Terminal) :
```bash
sudo pmset -c sleep 0          # jamais de veille sur secteur
sudo pmset -c displaysleep 10  # l'écran peut s'éteindre au bout de 10 min
```

### Activer le démarrage automatique au boot
Pour que **Docker et VIE Watch démarrent tout seuls dès que l'ordi s'allume** (sans jamais relancer `docker compose` à la main) :
- **Sur Windows (Planificateur de tâches, PowerShell)** :
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart-windows.ps1
  # (ajoute -Https à la fin si tu utilises le profil Caddy)
  ```
  La tâche lance Docker Desktop si besoin, attend que Docker réponde, puis exécute `docker compose up -d` en arrière-plan (journaux dans `data\autostart.log`). Pour la retirer : `powershell -ExecutionPolicy Bypass -File .\scripts\uninstall-autostart-windows.ps1`.
- **Sur Mac (LaunchAgent `launchd`)** :
  ```bash
  ./scripts/install-autostart-mac.sh            # ou --https si tu utilises Caddy
  ```
  Le service lance automatiquement OrbStack ou Docker Desktop en arrière-plan, attend que Docker soit prêt, puis exécute `docker compose up -d` (journaux dans `data/autostart.log`). Pour le retirer : `./scripts/uninstall-autostart-mac.sh`.
  *(Astuce : si tu veux que le Mac reprenne même après une coupure de courant sans retaper ton mot de passe, active l'ouverture de session automatique dans Réglages Système › Utilisateurs et groupes.)*
- **Sur Linux (service `systemd`)** :
  ```bash
  sudo ./scripts/install-autostart-linux.sh     # ou --https avec Caddy
  ```

L'appli redémarre aussi toute seule si le conteneur plante (`restart: unless-stopped`).

---

## 3. Y accéder depuis partout

**Option A : Tailscale (recommandée, gratuite, aucun réglage de box).**
Installe Tailscale sur ta machine (<https://tailscale.com/download>) et sur ton téléphone, avec le même compte. Expose ensuite le port local via `tailscale serve 8000` (HTTPS automatique uniquement sur ton réseau Tailscale), ou mets `BIND_HOST=100.x.y.z` (ton IP Tailscale) dans `.env` pour y accéder à `http://100.x.y.z:8000`. Renseigne cette adresse dans **Lien public** (onglet **Réglages**, ou `PUBLIC_URL` dans `.env`) pour que les liens Telegram y mènent.

**Option B : Cloudflare Tunnel** si tu as un nom de domaine chez Cloudflare. Tu obtiens une vraie adresse `https://vie.tondomaine.fr` sans ouvrir de port. Dans `.env`, mets `COOKIE_SECURE=true`.

**Option C : redirection de ports sur la Freebox + HTTPS automatique.**
1. Prends un nom de domaine gratuit (ex. DuckDNS) pointant vers ton IP Free.
2. Dans Freebox OS : *Paramètres de la Freebox › Gestion des ports*, redirige les ports 80 et 443 vers la machine. Si ton IP est partagée, demande une **IP full-stack** dans ton espace abonné Free.
3. Dans `.env` : `DOMAIN=tonnom.duckdns.org`, `COOKIE_SECURE=true`, `FORWARDED_ALLOW_IPS=*` et `PUBLIC_URL=https://tonnom.duckdns.org`.
4. `docker compose --profile https up -d`. Caddy obtient le certificat HTTPS tout seul (décommente `basic_auth` dans `Caddyfile` pour protéger l'accès public par mot de passe).

### Qui peut y accéder
L'interface n'a **pas de connexion** : quiconque l'atteint peut lire tes offres et tes notes, changer tes statuts, lancer un scan et t'envoyer des messages Telegram (test, résumé). Seule la protection contre les actions déclenchées par un autre site (jeton CSRF) reste active.

- Par défaut, `docker-compose.yml` n'écoute que sur `127.0.0.1:8000` (ta machine uniquement) : aucun autre appareil du Wi-Fi local ne peut y accéder.
- Avec **Tailscale** (`tailscale serve 8000` ou `BIND_HOST=100.x.y.z`), elle n'est atteignable que depuis tes appareils Tailscale.
- Avec **Cloudflare Tunnel** ou la **redirection de ports de la Freebox**, elle est ouverte à tout Internet : pense à activer une protection d'accès (Cloudflare Access ou `basic_auth` dans `Caddyfile`).

---

## 4. Ajuster ton profil et tes sources

Tout se règle directement depuis l'onglet **Réglages** (`/reglages`) :
- **Domaines métier, mots-clés et durée** : choisis un ou plusieurs presets (ou laisse vide pour suivre tous les métiers), ajoute des mots-clés bonus/à éviter et ajuste ta durée (6 à 24 mois).
- **Destinations** : règle la priorité de chaque région dans le monde (+30 / +20 / +10), ajoute tes villes prioritaires ou active **Suivre le monde entier**.
- **Sources dynamiques** : active/désactive des packs ou ajoute tes propres entreprises (`SmartRecruiters`, `Greenhouse`, `Workable`, `Workday`, `Phenom`, `HTML`).
- **Effet immédiat** : tout est enregistré dans SQLite (`data/vie.db`), les scrapers actifs, les alertes Telegram, le planificateur et les scores sont recalculés à chaud **sans redémarrer Docker**.

Chaque offre affiche le détail de sa note (« Pourquoi 82/100 ? »), ce qui permet de voir quoi ajuster.

### Export / Import `config.yaml` (mode avancé)
Une fois un profil enregistré via `/setup` ou `/reglages`, la configuration stockée en base SQLite prend le pas sur le fichier `config.yaml` du dépôt (qui sert de repli initial). Pour sauvegarder ou éditer manuellement ta config au format YAML, utilise la section **Avancé** en bas de **Réglages** (**Télécharger config.yaml** / **Importer ce YAML**). Tu peux aussi tester une source en ligne de commande :
```bash
docker compose exec app python -m app.cli test-source "NomEntreprise"
```
Seules les annonces dont le titre mentionne VIE ou V.I.E sont gardées sur les sites carrières.

---

## 5. Commandes utiles

```bash
docker compose exec app python -m app.cli scan            # scanner maintenant
docker compose exec app python -m app.cli digest          # envoyer le résumé maintenant
docker compose exec app python -m app.cli test-source "Thales"
docker compose logs --tail 100 app                         # journaux
cp data/vie.db sauvegarde-vie.db                           # sauvegarde (favoris, notes)
```

Mise à jour du code : remplace les fichiers, puis `docker compose up -d --build`. Tes données dans `data/` sont conservées.

---

## 6. Bon à savoir

- **Si une source tombe en panne** (le site change son format), l'onglet Sources passe au rouge et un bandeau apparaît sur la page d'accueil. Les autres sources continuent de tourner.
- **Fréquence** : un scan toutes les 30 minutes reste raisonnable (≈ 140 requêtes vers Business France par scan, espacées d'une seconde). Évite de descendre sous 15 minutes.
- **Offres retirées** : quand une offre disparaît de sa source, elle est barrée et marquée « retirée ». Tes notes sont gardées.
- **Business France** : le site ne charge ses offres qu'en JavaScript, via une API protégée. L'appli ouvre donc la recherche publique dans un Chromium sans écran (Playwright), affiche toutes les offres et lit les cartes, soit environ 140 clics espacés d'une seconde, 3 à 4 minutes par scan. Le site freine au-delà d'une centaine de requêtes par minute : ne réduis pas la pause. Les cartes n'indiquant pas les spécialités, le domaine est reconnu par les `domain_keywords` du titre. Si les liens « Voir l'offre » ne mènent pas à la bonne page, ajoute `offer_url: "https://mon-vie-via.businessfrance.fr/offres/{id}"` (ou l'adresse correcte) dans la source Business France de `config.yaml`.

## Développement

```bash
pip install -r requirements.txt pytest
python -m pytest tests          # scoring, sources simulées, alertes Telegram, interface web
DISABLE_SCHEDULER=1 uvicorn app.main:app --reload
```

Stack : FastAPI · SQLite · APScheduler · httpx · Jinja2, sans framework front. Voir [CONTRIBUTING.md](CONTRIBUTING.md) pour contribuer et [SECURITY.md](SECURITY.md) pour les bonnes pratiques de sécurité.

---

## Notice d'usage & Licence

- Projet open source **non affilié** à Business France, iAgora ni aux entreprises ou chambres de commerce citées.
- Conçu pour un usage personnel raisonnable : respecte `robots.txt`, limite la fréquence des requêtes et ne contourne aucun dispositif anti-robot.
- Distribué sous **licence MIT** — voir [LICENSE](LICENSE). Toutes les dépendances Python (`FastAPI`, `Uvicorn`, `Jinja2`, `httpx`, `APScheduler`, `PyYAML`, `BeautifulSoup4`, `Playwright`) sont sous licences open source permissives (MIT / BSD-3-Clause / Apache-2.0).
