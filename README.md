# VIE Watch

Ta veille VIE perso, réglée pour : **logiciel (y compris proche du matériel), embarqué, IA, robotique côté code et data**, à **Singapour ou Bangkok** en priorité, puis Japon / Corée / Taïwan / Hong Kong, puis le reste de l'Asie du Sud-Est, puis l'Australie et la Nouvelle-Zélande. Tout le reste (Europe, Amériques, Moyen-Orient, Afrique, Chine, Inde) est exclu.

Toutes les 30 minutes, l'appli récupère les offres de **Business France**, de l'agrégateur **iAgora** (qui reprend aussi des VIE publiées sur les sites des entreprises), de **sites carrières** (Société Générale, Thales, ALTEN, Egis, VusionGroup, Ubisoft, Eurofins, Sopra Steria, Veolia, Coface, Dataiku, Mirakl, Algolia, Shift Technology, Exotec, Pasqal ; et Airbus, Air Liquide, Amadeus une fois par jour car Workday freine les robots) ainsi que des **chambres de commerce françaises** en Asie-Pacifique (Singapour, Thaïlande, Vietnam, Corée, Australie, Nouvelle-Zélande). Elle note chaque offre de 0 à 100 et :

- t'envoie une **alerte Telegram immédiate** quand une nouvelle offre dans tes destinations atteint 60/100 (en pratique : ton métier, dans une de tes zones) ;
- t'envoie un **résumé chaque matin à 8 h** avec les nouvelles offres de tes destinations à 50/100 ou plus ;
- te donne une **interface web sans connexion** (voir « Qui peut y accéder » plus bas), qui s'ouvre sur tes destinations (puces par zone), avec filtres combinables (recherche plein texte disponible par lien direct `/?q=…`), un bouton Actualiser, un onglet Suivi (favoris et candidatures datées), « masquer » (avec annulation) et des notes. Une offre publiée par plusieurs sources n'apparaît qu'une fois.

Les offres situées ailleurs sont notées 0 : jamais sur Telegram, visibles seulement par le lien direct `/?zone=all&min=0`.

> Au premier lancement, les offres déjà en ligne sont indexées sans alerte : tu reçois un seul message de bienvenue avec le top actuel. Ensuite, seules les nouvelles offres déclenchent une alerte.

---

## 1. Sur ton Mac

1. Installe **Docker Desktop** pour Mac : <https://www.docker.com/products/docker-desktop/>. Choisis « Apple Silicon » si ton Mac a une puce M1/M2/M3/M4, sinon « Intel ». OrbStack (<https://orbstack.dev>) marche aussi et consomme moins.
2. Dans Docker Desktop › *Settings* › *General*, coche **Start Docker Desktop when you sign in to your computer**.
3. **Empêche la mise en veille** : un Mac qui dort ne scanne plus.
   - Le plus simple, dans le Terminal (une seule fois) :
     ```bash
     sudo pmset -c sleep 0          # jamais de veille quand il est sur secteur
     sudo pmset -c displaysleep 10  # l'écran peut s'éteindre au bout de 10 min, aucun souci
     ```
   - Ou par les menus : *Réglages Système › Batterie › Options…* → active **« Empêcher la suspension d'activité automatique sur l'adaptateur secteur lorsque l'écran est éteint »** (sur un Mac de bureau : *Réglages Système › Économiseur d'énergie*).
   - ⚠️ Sur un MacBook, **écran fermé = veille**, quels que soient les réglages, sauf si un écran externe est branché. Laisse-le ouvert (écran éteint) et branché au secteur.
4. Décompresse `vie-watch` (par exemple dans ton dossier Documents), puis ouvre le Terminal dans ce dossier : `cd ~/Documents/vie-watch`.

Après un redémarrage, il suffit de rouvrir ta session : Docker redémarre tout seul, puis l'appli.

## 2. Installation (10 minutes)

```bash
# 1. Dans le dossier vie-watch :
cp .env.example .env

# 2. Créer ta clé secrète (elle protège les formulaires)
docker compose run --rm app python -m app.cli secret          # copie la ligne dans .env
```

### Telegram (2 minutes)
Tu ne donnes **ni ton compte ni ton numéro** : tu crées un petit bot à toi, et l'appli l'utilise pour t'écrire. Ce bot ne voit pas tes conversations. Il peut seulement t'envoyer des messages, et seulement parce que tu lui as écrit en premier.

1. Dans Telegram, écris à **@BotFather** (le bot officiel, avec le badge bleu) → `/newbot` → choisis un nom (ex. « Mon VIE Watch ») puis un identifiant qui finit par `bot`.
2. BotFather te donne un **jeton** du genre `123456789:AAF…`. Colle-le dans `TELEGRAM_BOT_TOKEN` (fichier `.env`). Garde-le secret : c'est la clé du bot.
3. Ouvre ton nouveau bot et envoie-lui `/start`.
3. Récupère ton identifiant :
   ```bash
   docker compose run --rm app python -m app.cli telegram-chat-id
   ```
   Copie la ligne `TELEGRAM_CHAT_ID=…` dans `.env`. C'est juste un numéro qui identifie ta conversation avec le bot.

### Lancer et activer le démarrage automatique
```bash
docker compose up -d --build
docker compose logs -f        # pour voir le premier scan (Ctrl+C pour quitter)
```
L'interface est sur <http://localhost:8000> depuis le Mac. Dans l'onglet **Sources**, clique sur **Tester Telegram**.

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
Installe Tailscale sur le Mac (<https://tailscale.com/download>) et sur ton téléphone, avec le même compte. Expose ensuite le port local via `tailscale serve 8000` (HTTPS automatique uniquement sur ton réseau Tailscale), ou mets `BIND_HOST=100.x.y.z` (ton IP Tailscale) dans `.env` pour y accéder à `http://100.x.y.z:8000`. Mets cette adresse dans `PUBLIC_URL` pour que les liens Telegram y mènent.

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

## 4. Ajuster ton profil : `config.yaml`

Tout se règle là, puis `docker compose restart`. Les scores sont recalculés au démarrage.

- `destinations` : les zones et leurs points (Singapour/Bangkok +30, Japon/Corée/Taïwan/Hong Kong +22, Asie du Sud-Est +15, Australie/N.-Zélande +5). La zone « Ailleurs » a `exclude: true` : note 0. Retire cette ligne et mets un malus (ex. `points: -25`) pour revoir le reste du monde. Tu peux en ajouter ou les réordonner. Toutes les zones sauf « default » comptent comme « tes destinations ».
- `countries_excluded` / `cities_excluded` : lieux notés 0 (Chine, Inde), visibles seulement avec « Toutes les notes ». Une offre qui correspond d'abord à une destination n'est jamais exclue (« Hong Kong, China » reste Hong Kong).
- `alerts.digest_min_score` : seuil du résumé du matin. `alerts.elsewhere_digest_min_score` (null) : seuil pour les offres d'ailleurs, si tu les réautorises.
- `duration_min` / `duration_max` : plage de durée souhaitée (12 à 24 mois) ; en dehors, −10.
- `domain_keywords` : les mots du titre qui font reconnaître « ton domaine » (+30), pour Business France comme pour les sites carrières.
- `off_domain_points` (−30) : malus quand le titre ne contient aucun de ces mots. Si une offre de ton métier passe sous le radar, ajoute le mot qui manque dans `domain_keywords`.
- `domain_families` / `domain_specializations` / `specialization_bonus` : les catégories Business France ; inutilisées tant que le site ne fournit pas les spécialités (lecture des pages publiques).
- `specialization_bonus` et `keywords` : ce qui fait monter la note (embarqué, IA, C++, computer vision…) ou baisser (test/validation, conseil, technico-commercial, ERP, support…). Les sigles en majuscules (IA, AI, SAP) ne comptent que comme mots entiers : « MEDIA » ne déclenche pas « IA ».
- `alerts.instant_threshold` : le seuil d'alerte immédiate (dans tes destinations seulement). Monte-le si tu reçois trop d'alertes, baisse-le si tu n'en reçois pas assez.

Chaque offre affiche le détail de sa note (« Pourquoi 82/100 ? »), ce qui permet de voir quoi ajuster.

### Ajouter une entreprise
Si sa page carrières est sur **Workday** (adresse en `….myworkdayjobs.com/…`) :
```yaml
  - name: NomEntreprise
    type: workday
    url: https://xxx.wd3.myworkdayjobs.com/NomDuSite
```
Ensuite, vérifie que ça marche :
```bash
docker compose exec app python -m app.cli test-source "NomEntreprise"
```
Les types `smartrecruiters` et `html` (page quelconque + sélecteurs CSS) sont aussi disponibles : des exemples se trouvent en commentaire dans `config.yaml`. Seules les annonces dont le titre mentionne VIE ou V.I.E sont gardées.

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

Stack : FastAPI · SQLite · APScheduler · httpx · Jinja2, sans framework front.
