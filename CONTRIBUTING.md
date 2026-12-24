# Contribuer

Les contributions (nouvelles sources VIE, presets métiers/régions, correctifs de bugs, améliorations d'interface) sont les bienvenues !

## Règles de base

- **Respect des sites** : toute nouvelle source doit respecter le fichier `robots.txt` du site, utiliser des délais raisonnables entre requêtes, et ne jamais tenter de contourner un blocage anti-robot ou un CAPTCHA.
- **Interface légère** : FastAPI + Jinja2 + CSS/JS natifs, sans framework front, utilisable sur mobile et accessible en mode clair comme sombre.
- **Tests** : chaque nouvelle source ou fonctionnalité doit être accompagnée de tests simulés (sans appel réseau réel) dans `tests/`.

## Lancer les tests en local

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\Activate.ps1
pip install -r requirements.txt pytest
python -m pytest tests -v
```

Pour lancer l'interface sans déclencher le planificateur :

```bash
DISABLE_SCHEDULER=1 uvicorn app.main:app --reload
```

## Ouvrir une Pull Request

1. Forke le dépôt et crée une branche dédiée (`git checkout -b feat/ma-source`).
2. Vérifie que `python -m pytest tests -v` passe intégralement.
3. Ouvre une Pull Request sur `main` en décrivant brièvement le changement.
