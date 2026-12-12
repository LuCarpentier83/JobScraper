# VIE Watch : contexte du projet

Projet perso construit dans une conversation claude.ai, repris ici dans Claude Code. Réponds en français.

## Le besoin
Veille automatique d'offres VIE (Volontariat International en Entreprise) pour un seul utilisateur :
- **Domaine** (précisé le 12/12/2026) : logiciel, y compris proche du matériel (firmware, embarqué, robotique côté code), IA, data science/engineering ; tout se vaut. Pas l'électronique matérielle (cartes, puces, FPGA). Malus : test/validation/QA, conseil, technico-commercial. Chef de projet accepté. VIE et VIA, langue locale et expérience demandée sans importance, missions de 12 mois minimum. L'entreprise lui est indifférente.
- **Destination** (précisé le 12/12/2026) : Singapour/Bangkok (+30) > Japon/Corée/Taïwan/Hong Kong (+22) > reste de l'Asie du Sud-Est, Vietnam compris (+15) > Australie/N.-Zélande (+5, avec alertes). Tout le reste est exclu (note 0, jamais sur Telegram, visible seulement avec « Tous scores » + « Partout ») : Europe, Amériques, Moyen-Orient, Afrique (« t'as cru j'allais aller en Belgique »), Chine et Inde. Le site s'ouvre sur « Mes destinations ».
- **Alertes Telegram** : il préfère en recevoir beaucoup et trier lui-même. Immédiates dès 60 dans ses destinations (≈ toute offre de son métier), résumé quotidien à 8 h dès 50.
- **Interface web** sans connexion (retirée le 12/12/2026 à sa demande), accessible depuis le téléphone (Tailscale prévu).
- **Hébergement** : son Mac, allumé en permanence (Docker Desktop, veille désactivée avec `pmset`). Sa Freebox Pop/Revolution ne peut pas héberger d'application.

## Architecture
- Python 3.12, FastAPI + Jinja2 (sans framework front), SQLite, APScheduler (dans le process web, 1 seul worker), httpx.
- `app/sources/` : `businessfrance.py` (Chromium sans écran via Playwright : ouvre `/offres/recherche`, clique « Voir plus d'offres » ~140 fois à 1 s d'intervalle car le site renvoie 429 au-delà de ~100 requêtes/min, lit les cartes `figcaption.offer-content`, puis la page de détail des nouvelles offres ; l'ancienne API `civiweb-api-prd` répond 403 depuis déc. 2026 et la nouvelle `api-mon-vie-via` exige une authentification ; sans spécialités, le domaine est reconnu par `domain_keywords` dans le titre), `workday.py` (API `/wday/cxs/{tenant}/{site}/jobs`, Airbus, Thales, Air Liquide, Amadeus configurés ; beaucoup de tenants Workday renvoient une page HTML « 429 » aux robots dès la 1re requête, même après pause : Valeo, Michelin, Murex, STMicro, Forvia, Sanofi, Alstom, et par moments Airbus/Thales — ne pas contourner), `smartrecruiters.py`, `html.py` (générique, sélecteurs CSS), `iagora.py` (agrégateur VIE : catalogue complet `/work/en/VIE?offset=N`, 50 cartes `div.listings-inner` par page, ≈ 370 offres ; pays d'après le drapeau ; entreprise et description sur la page de détail ; reprend des VIE de sites qui bloquent les robots). `every_hours` dans une source = un seul essai par période (Workday : 24 h). Les sites carrières ne gardent que les titres contenant VIE / V.I.E. ; leur destination est aussi cherchée dans le titre (« VIE - … - Inde » publiée au siège en France).
- `app/scoring.py` : note de 0 à 100 = base 20 + domaine 30 (sinon `off_domain_points` −30 : la destination seule ne doit jamais faire proposer un poste hors métier, ex. finance à Singapour) + meilleure spécialité + mots-clés (plafonnés à +25) + destination (zones de config.yaml) − durée < 12 mois ± concurrence/fraîcheur ; lieu exclu (`countries_excluded`/`cities_excluded`) → 0. Le détail de la note s'affiche dans l'UI.
- `config.yaml` : tout le profil (familles Business France, bonus, mots-clés, zones, seuils). Alertes immédiates seulement dans les destinations (≥ `instant_threshold` 60) ; résumé ≥ `digest_min_score` 50 dans les destinations ; zone `default` avec `exclude: true` → note 0 ; `elsewhere_digest_min_score: null` (ancienne clé `only_destinations` encore comprise).
- `app/runner.py` : scan → upsert → score → alertes. Le premier scan d'une source sert de « stock de départ » (aucune alerte, juste un message de bienvenue). Les infos de détail déjà connues (description, pays) sont conservées entre les scans.
- `app/main.py` : interface (liste filtrable avec puces par zone, ouverte sur « Mes destinations » — `zone=all` pour « Partout » ; sur mobile, onglets en bas de l'écran ; détail, statuts favori/postulé/masqué, notes, page Sources), session + CSRF, sans connexion.
- `app/cli.py` : `secret`, `telegram-chat-id`, `test-source "Nom"`, `scan`, `digest`, `rescore`.
- Tests : `python -m pytest tests` (21 tests, HTTP simulé avec `httpx.MockTransport`).

## À vérifier en priorité (jamais testé contre les vrais sites)
1. L'API Business France répond toujours avec ce format (`result`, `count`, champs `missionTitle`, `countryName`, `specializations`…). Ce format vient d'un échantillon de 1 486 offres début 2025.
2. Le lien public d'une offre : `https://mon-vie-via.businessfrance.fr/offres/{id}` (non confirmé ; surchargeable via `offer_url` dans config.yaml).
3. L'endpoint de détail `/api/Offers/details/{id}` (facultatif : échoue silencieusement).
4. Les API Workday d'Airbus (`ag.wd3.myworkdayjobs.com/Airbus`) et de Thales (`thales.wd3.myworkdayjobs.com/Careers`) : les URL existent, les réponses n'ont pas été testées.
5. Le build Docker (`docker compose up -d --build`) n'a jamais été lancé.

Commande utile pour vérifier : `python -m app.cli test-source "Business France"` (en local, sans Docker : `pip install -r requirements.txt`).

## Idées pour la suite
- Ajouter d'autres sites carrières qui recrutent des VIE en Asie (vérifier d'abord l'ATS utilisé). Le 12/12/2026, l'utilisateur a demandé de couvrir « toutes les entreprises en Asie qui proposent des VIE ». iAgora ajouté. Welcome to the Jungle écarté : robots.txt interdit sa recherche, et ses sitemaps (84 000 offres, 20 Mo) ne contenaient que 3 VIE en Asie-Océanie, déjà sur iAgora. Aucun autre agrégateur VIE trouvé. Pas de contournement des blocages anti-robots (règle fixe), même à la demande de l'utilisateur.
- Ajuster mots-clés et seuils après quelques jours d'alertes réelles.
