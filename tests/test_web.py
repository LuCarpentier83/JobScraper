import importlib
import re

from fastapi.testclient import TestClient

from app.db import DB
from app.scoring import score_offer
from app.sources.businessfrance import BusinessFranceSource
from conftest import bf_card


def make_app(settings, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "x" * 40)
    import app.main as m
    m = importlib.reload(m)
    db = DB(settings.db_path)
    src = BusinessFranceSource("Business France", {})
    for i, t in [(1, "DATA ENGINEER H/F"), (2, "INGENIEUR METHODES")]:
        o = src.normalize_card(bf_card(i, t))
        db.upsert_offer(o, *score_offer(o, m.settings.profile))

    async def noop(*a, **k):
        return []
    monkeypatch.setattr(m.runner, "scan_all", noop)
    return m


def csrf_of(html):
    return re.search(r'name="csrf" (?:content|value)="([^"]+)"', html).group(1)


def test_browse_without_login(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    with TestClient(m.app) as c:
        # Pas de connexion : la liste s'ouvre directement, la page de connexion n'existe plus
        home = c.get("/?min=0", follow_redirects=False)
        assert home.status_code == 200 and "DATA ENGINEER" in home.text and "INGENIEUR METHODES" in home.text
        assert c.get("/login", follow_redirects=False).status_code == 404

        tok = csrf_of(home.text)
        assert c.post("/api/status", json={"uid": "Business France:1", "status": "saved"}).status_code == 403
        r = c.post("/api/status", json={"uid": "Business France:1", "status": "saved"}, headers={"X-CSRF": tok})
        assert r.status_code == 200
        fav = c.get("/?status=saved&min=0").text
        assert "DATA ENGINEER" in fav and "INGENIEUR METHODES" not in fav

        d = c.get("/offre/Business France:1")
        assert d.status_code == 200 and "Pourquoi" in d.text

        # indemnité : lue pour l'offre 1, estimée pour l'offre 2 (même pays, même barème)
        m.db.set_pay("Business France:1", 4063.89)
        home = c.get("/?min=0").text
        assert "4 064 €/mois" in home and "≈ 4 064 €/mois" in home
        assert "4 063,89 €" in c.get("/offre/Business France:1").text
        assert c.get("/sources").status_code == 200
        assert c.get("/healthz").json() == {"ok": True}


def test_accueil_sur_mes_destinations(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    src = BusinessFranceSource("Business France", {})
    o = src.normalize_card(bf_card(3, "EMBEDDED ENGINEER BRUXELLES", country="BELGIQUE", city="BRUXELLES"))
    m.db.upsert_offer(o, *score_offer(o, m.settings.profile))
    with TestClient(m.app) as c:
        home = c.get("/?min=0").text            # sans zone : tes destinations seulement
        assert "DATA ENGINEER" in home and "BRUXELLES" not in home
        partout = c.get("/?min=0&zone=all").text
        assert "BRUXELLES" in partout
        assert ">Partout<" not in home                # la puce « Partout » est retirée
        # onglets : un seul actif
        fav = c.get("/?status=saved&min=0&zone=all").text
        assert fav.count('class="on"><svg') == 1
