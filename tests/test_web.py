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


def test_recherche_et_filtres_visibles(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    with TestClient(m.app) as c:
        home = c.get("/").text
        # par défaut : note ≥ 50, et ce filtre se voit (on peut le retirer)
        assert "DATA ENGINEER" in home and "INGENIEUR METHODES" not in home
        assert "notée" in home and "ou plus" in home and 'type="search"' not in home   # plus de barre de recherche
        # un filtre choisi devient une étiquette qu'on peut retirer
        assert 'title="Retirer ce filtre">Favoris' in c.get("/?status=saved").text
        # le paramètre q marche encore par lien direct, sur toutes les notes, accents ignorés
        found = c.get("/?q=méthodes").text
        assert "INGENIEUR METHODES" in found
        # recherche sans résultat : jamais de lien vers « partout »
        none = c.get("/?q=zzzz").text
        assert "Aucune offre ne contient « zzzz » dans tes destinations" in none and "zone=all" not in none


def test_suivi_actualiser_et_404(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    with TestClient(m.app) as c:
        tok = csrf_of(c.get("/").text)
        c.post("/api/status", json={"uid": "Business France:1", "status": "applied"}, headers={"X-CSRF": tok})
        suivi = c.get("/suivi").text
        assert "DATA ENGINEER" in suivi and "postulé le" in suivi and suivi.count('class="on"><svg') == 1

        # Actualiser depuis l'accueil : le scan part, puis un 2e clic trop rapproché est refusé
        r = c.post("/scan", data={"csrf": tok, "next": "/?zone=asie"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/?zone=asie"
        assert "Scan lancé" not in c.get("/?zone=asie").text     # l'accueil a sa ligne d'état, pas de bandeau
        assert "Scan lancé" in c.post("/scan", data={"csrf": tok, "next": "/sources"}).text
        m.db.start_run("Business France")
        c.post("/scan", data={"csrf": tok, "next": "https://ailleurs.example/"}, follow_redirects=False)
        assert "nouvel essai possible" in c.get("/").text
        assert c.post("/scan", data={"csrf": tok, "next": "//ailleurs.example"},
                      follow_redirects=False).headers["location"] == "/sources"
        assert c.get("/api/scan").json()["running"] is False

        nf = c.get("/offre/inconnue")
        assert nf.status_code == 404 and "Retour aux offres" in nf.text


def test_securite_web_notes_et_sources(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    # Offre avec URL dangereuse (javascript:) : jamais rendue dans href
    bad = BusinessFranceSource("Business France", {}).offer(
        "99", title="DATA ENGINEER SG", country="SINGAPOUR", city="SINGAPOUR", url="javascript:alert(1)"
    )
    bad["zone"] = "Singapour / Bangkok"
    m.db.upsert_offer(bad, *score_offer(bad, m.settings.profile))

    with TestClient(m.app) as c:
        home = c.get("/?min=0")
        assert home.headers["x-content-type-options"] == "nosniff"
        assert home.headers["x-frame-options"] == "DENY"
        assert home.headers["referrer-policy"] == "no-referrer"
        assert "javascript:alert(1)" not in home.text
        assert "/offre/Business%20France%3A1" in home.text
        assert 'rel="noopener noreferrer"' in home.text

        robots = c.get("/robots.txt")
        assert robots.status_code == 200 and "Disallow: /" in robots.text

        # Thales (phenom) affiché en « site carrière » et pas « phenom »
        sources = c.get("/sources").text
        assert "Thales" in sources and ">phenom<" not in sources

        tok = csrf_of(home.text)
        # /api/status vérifie le CSRF avant de parser le JSON, et renvoie 400 sur JSON invalide
        assert c.post("/api/status", content="not-json").status_code == 403
        assert c.post("/api/status", content="not-json", headers={"X-CSRF": tok}).status_code == 400

        # Notes + statut sans JS (redirection encodée + 404 sur offre inconnue)
        r_note = c.post("/offre/Business%20France%3A1/note", data={"csrf": tok, "note": "Relancer lundi"},
                        follow_redirects=False)
        assert r_note.status_code == 303 and r_note.headers["location"] == "/offre/Business%20France%3A1"
        assert m.db.get_offer("Business France:1")["note"] == "Relancer lundi"
        r_note_json = c.post("/offre/Business%20France%3A1/note", data={"csrf": tok, "note": "OK"},
                             headers={"Accept": "application/json"})
        assert r_note_json.status_code == 200 and r_note_json.json() == {"ok": True}
        assert c.post("/offre/inconnue/note", data={"csrf": tok, "note": "x"}).status_code == 404

        r_st = c.post("/offre/Business%20France%3A1/status", data={"csrf": tok, "status": "saved"},
                      follow_redirects=False)
        assert r_st.status_code == 303 and r_st.headers["location"] == "/offre/Business%20France%3A1"
        assert c.post("/offre/inconnue/status", data={"csrf": tok, "status": "saved"}).status_code == 404
