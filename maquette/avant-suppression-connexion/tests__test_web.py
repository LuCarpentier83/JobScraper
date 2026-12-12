import importlib
import re

from fastapi.testclient import TestClient

from app.auth import hash_password
from app.db import DB
from app.scoring import score_offer
from app.sources.businessfrance import BusinessFranceSource
from conftest import bf_card


def make_app(settings, monkeypatch):
    monkeypatch.setenv("ADMIN_USERNAME", "moi")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", hash_password("un-mot-de-passe"))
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


def test_login_and_browse(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    with TestClient(m.app) as c:
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login")

        page = c.get("/login").text
        bad = c.post("/login", data={"username": "moi", "password": "faux", "csrf": csrf_of(page)})
        assert "incorrect" in bad.text

        page = c.get("/login").text
        r = c.post("/login", data={"username": "moi", "password": "un-mot-de-passe", "csrf": csrf_of(page)},
                   follow_redirects=False)
        assert r.status_code == 303

        home = c.get("/?min=0")
        assert home.status_code == 200 and "DATA ENGINEER" in home.text and "INGENIEUR METHODES" in home.text

        tok = csrf_of(home.text)
        assert c.post("/api/status", json={"uid": "Business France:1", "status": "saved"}).status_code == 403
        r = c.post("/api/status", json={"uid": "Business France:1", "status": "saved"}, headers={"X-CSRF": tok})
        assert r.status_code == 200
        fav = c.get("/?status=saved&min=0").text
        assert "DATA ENGINEER" in fav and "INGENIEUR METHODES" not in fav

        d = c.get("/offre/Business France:1")
        assert d.status_code == 200 and "Pourquoi" in d.text
        assert c.get("/sources").status_code == 200
        assert c.get("/healthz").json() == {"ok": True}
