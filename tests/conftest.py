import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def bf_card(i, title, country="SINGAPOUR", city="SINGAPOUR", company="ACME", duration=12, kind="VIE",
            excerpt=None):
    """Carte d'offre telle que la lit le navigateur sur la recherche Business France."""
    return {
        "href": f"/offres/{i}", "company": f"\n  {company}\n", "title": f"\n  {title}\n",
        "location": f"\n  {country} - {city}\n", "excerpt": excerpt,
        "meta": [f"\n {kind}\n", f"\n {duration} mois\n"],
    }


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("VIE_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("VIE_CONFIG", str(ROOT / "config.yaml"))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "TEST")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    from app.config import load_settings
    return load_settings()
