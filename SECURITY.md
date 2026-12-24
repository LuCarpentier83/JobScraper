# Politique de sécurité

## Signaler une vulnérabilité

Si tu découvres une faille de sécurité dans ce projet, merci de ne pas publier d'exploit en public et d'ouvrir un signalement privé via l'onglet **Security › Advisories** du dépôt GitHub (ou de contacter directement le mainteneur).

## Bonnes pratiques en auto-hébergement

- **Pas de connexion intégrée** : l'application est conçue pour un usage personnel (`1 installation = 1 personne`). Par défaut, `docker-compose.yml` écoute uniquement sur `127.0.0.1:8000`.
- **Réglages verrouillés** : un code à usage unique, envoyé sur Telegram, est demandé une fois par appareil. Le reste du site (offres, suivi, notes) reste ouvert à qui peut joindre l'adresse.
- **Accès distant** : privilégie **Tailscale** (`tailscale serve 8000`) ou, en cas d'exposition publique avec Caddy, active impérativement `basic_auth` dans `Caddyfile` (ou Cloudflare Access).
- **Secrets** : ne partage jamais ton fichier `.env`, ton token Telegram BotFather ni ta base `data/vie.db` (qui contient tes réglages et ton `SECRET_KEY`).
