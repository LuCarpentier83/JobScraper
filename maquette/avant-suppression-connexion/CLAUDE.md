# VIE Watch : contexte du projet

Projet perso construit dans une conversation claude.ai, repris ici dans Claude Code. Réponds en français.

## Le besoin
Veille automatique d'offres VIE (Volontariat International en Entreprise) pour un seul utilisateur :
- **Domaine** : ingénierie informatique (logiciel, systèmes embarqués, IA, électronique/robotique). L'entreprise lui est indifférente.
- **Destination** : Singapour ou Bangkok en priorité, puis le reste de l'Asie du Sud-Est, puis le reste de l'Asie. Hors Asie : visible dans l'interface, jamais d'alerte.
- **Alertes Telegram** : immédiates pour les très bonnes offres, plus un résumé quotidien à 8 h.
- **Interface web** avec login, accessible depuis le téléphone (Tailscale prévu).
- **Hébergement** : son Mac, allumé en permanence (Docker Desktop, veille désactivée avec `pmset`). Sa Freebox Pop/Revolution ne peut pas héberger d'application.

## Architecture
- Python 3.12, FastAPI + Jinja2 (sans framework front), SQLite, APScheduler (dans le process web, 1 seul worker), httpx.
- `app/sources/` : `businessfrance.py` (Chromium sans écran via Playwright : ouvre `/offres/recherche`, clique « Voir plus d'offres » ~140 fois à 1 s d'intervalle car le site renvoie 429 au-delà de ~100 requêtes/min, lit les cartes `figcaption.offer-content`, puis la page de détail des nouvelles offres ; l'ancienne API `civiweb-api-prd` répond 403 depuis déc. 2026 et la nouvelle `api-mon-vie-via` exige une authentification ; sans spécialités, le domaine est reconnu par `domain_keywords` dans le titre), `workday.py` (API `/wday/cxs/{tenant}/{site}/jobs`, Airbus et Thales configurés), `smartrecruiters.py`, `html.py` (générique, sélecteurs CSS). Les sites carrières ne gardent que les titres contenant VIE / V.I.E.
- `app/scoring.py` : note de 0 à 100 = base 20 + domaine 30 + meilleure spécialité + mots-clés (plafonnés à +25) + destination (SG/BKK +30, Asie du Sud-Est +15, Asie +8, hors Asie −25) ± concurrence/fraîcheur. Le détail de la note s'affiche dans l'UI.
- `config.yaml` : tout le profil (familles Business France, bonus, mots-clés, zones, seuils). `alerts.only_destinations: true` → alertes et résumé seulement pour l'Asie. Seuils : alerte immédiate ≥ 75, résumé ≥ 60.
- `app/runner.py` : scan → upsert → score → alertes. Le premier scan d'une source sert de « stock de départ » (aucune alerte, juste un message de bienvenue). Les infos de détail déjà connues (description, pays) sont conservées entre les scans.
- `app/main.py` : interface (liste filtrable avec puces par zone, détail, statuts favori/postulé/masqué, notes, page Sources), auth scrypt + session + CSRF + anti-bruteforce.
- `app/cli.py` : `hash-password`, `secret`, `telegram-chat-id`, `test-source "Nom"`, `scan`, `digest`, `rescore`.
- Tests : `python -m pytest tests` (9 tests, HTTP simulé avec `httpx.MockTransport`).

## À vérifier en priorité (jamais testé contre les vrais sites)
1. L'API Business France répond toujours avec ce format (`result`, `count`, champs `missionTitle`, `countryName`, `specializations`…). Ce format vient d'un échantillon de 1 486 offres début 2025.
2. Le lien public d'une offre : `https://mon-vie-via.businessfrance.fr/offres/{id}` (non confirmé ; surchargeable via `offer_url` dans config.yaml).
3. L'endpoint de détail `/api/Offers/details/{id}` (facultatif : échoue silencieusement).
4. Les API Workday d'Airbus (`ag.wd3.myworkdayjobs.com/Airbus`) et de Thales (`thales.wd3.myworkdayjobs.com/Careers`) : les URL existent, les réponses n'ont pas été testées.
5. Le build Docker (`docker compose up -d --build`) n'a jamais été lancé.

Commande utile pour vérifier : `python -m app.cli test-source "Business France"` (en local, sans Docker : `pip install -r requirements.txt`).

## Idées pour la suite
- Ajouter d'autres sites carrières qui recrutent des VIE en Asie (vérifier d'abord l'ATS utilisé).
- Ajuster mots-clés et seuils après quelques jours d'alertes réelles.
