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


def open_settings(c, m):
    """Déverrouille Réglages comme le ferait l'utilisateur : code reçu sur Telegram, puis saisi."""
    import httpx
    sent, old = [], m.runner.tg.transport
    m.runner.tg.transport = httpx.MockTransport(
        lambda r: sent.append(r.content.decode()) or httpx.Response(200, json={"ok": True}))
    tok = csrf_of(c.get("/deverrouiller").text)
    c.post("/deverrouiller/code", data={"csrf": tok})
    code = re.search(r"<b>(\d{6})</b>", sent[-1]).group(1)
    r = c.post("/deverrouiller", data={"csrf": tok, "code": code}, follow_redirects=False)
    m.runner.tg.transport = old
    assert r.headers["location"] == "/reglages"
    return code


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


def test_setup_wizard_and_settings_hot_reload(settings, monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    import app.main as m
    m = importlib.reload(m)

    async def noop(*a, **k):
        return []
    monkeypatch.setattr(m.runner, "scan_all", noop)

    # SECRET_KEY auto-généré et persisté en BDD sans .env
    assert m.settings.secret_key and m.db.get_setting("secret_key") == m.settings.secret_key

    with TestClient(m.app) as c:
        # Base neuve vide → / redirige vers /setup ; /setup part d'un état neutre (pas le profil Asie/Tech)
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/setup"

        setup = c.get("/setup")
        assert setup.status_code == 200 and "Bienvenue sur VIE Scraper" in setup.text
        assert "Singapour / Bangkok" not in setup.text
        assert 'class="domain-card' in setup.text and 'name="sub_domains"' in setup.text
        assert 'value="tech_ia_data"' in setup.text and 'value="tech_ia_data" checked' not in setup.text
        assert 'value="core" checked' in setup.text
        for opt_pack in ("banque_finance", "industrie_energie", "tech_scaleups", "auto_industrie", "sante_conso", "cci_apac"):
            assert f'value="{opt_pack}" checked' not in setup.text
        assert 'value="Chine' not in setup.text
        assert 'class="top-refresh"' not in setup.text
        tok = csrf_of(setup.text)

        # Soumission de /setup avec heure invalide → refusée avant d'écrire en BDD
        c.post("/setup", data={"csrf": tok, "digest_time": "99:99"}, follow_redirects=False)
        assert m.needs_setup() is True

        # Soumission de /setup : sous-catégories Finance en Europe + monde entier + durée 36 mois + sans Telegram
        r_post = c.post("/setup", data={
            "csrf": tok,
            "sub_domains": ["fin_corp_ma", "fin_controlling"],
            "region_west_europe": "priority",
            "worldwide": "1",
            "source_packs": ["core", "banque_finance"],
            "alert_mode": "balanced",
            "duration_min": "12",
            "duration_max": "36",
            "scan_interval_minutes": "45",
            "digest_time": "09:15",
            "telegram_token": "",
            "telegram_chat_id": "",
            "public_url": "",
        }, follow_redirects=False)
        assert r_post.status_code == 303 and r_post.headers["location"] == "/"
        assert m.settings.profile["duration_max"] == 36
        assert m.settings.raw["ui_selection"]["sub_domains"] == ["fin_corp_ma", "fin_controlling"]
        assert m.settings.raw["ui_selection"]["domains"] == ["finance_audit"]
        assert m.db.get_setting("telegram") is None  # pas d'écrasement silencieux d'un futur .env

        # En mode monde entier : une offre à Tokyo apparaît bien sur / avec la puce « Monde entier »
        src = BusinessFranceSource("Business France", {})
        for i, title, country, city in [
            (1, "VIE FINANCIAL ANALYST", "ALLEMAGNE", "BERLIN"),
            (2, "VIE FINANCIAL CONTROLLER", "JAPAN", "TOKYO"),
        ]:
            o = src.normalize_card(bf_card(i, title, country=country, city=city))
            m.db.upsert_offer(o, *score_offer(o, m.settings.profile))

        home = c.get("/", follow_redirects=False)
        assert home.status_code == 200 and "Monde entier" in home.text and "Europe Ouest" in home.text
        assert "FINANCIAL ANALYST" in home.text and "FINANCIAL CONTROLLER" in home.text
        assert m.settings.scan_interval_minutes == 45
        assert m.settings.digest_time == (9, 15)
        assert any(s["name"] == "Société Générale" for s in m.settings.sources)
        assert not any(s["name"] == "CCI France Singapour" for s in m.settings.sources)

        # Ajout de Telegram dans /reglages : sous-catégories pré-cochées, token jamais réaffiché, conservé si champ vide
        reg = c.get("/reglages")
        assert reg.status_code == 200 and 'class="import-form"' in reg.text and 'class="note"' not in reg.text
        assert 'value="fin_corp_ma" checked' in reg.text and 'value="fin_controlling" checked' in reg.text
        assert 'value="fin_audit_compta" checked' not in reg.text and ">2/5<" in reg.text
        tok2 = csrf_of(reg.text)
        c.post("/reglages", data={
            "csrf": tok2,
            "sub_domains": ["fin_corp_ma"],
            "region_west_europe": "priority",
            "source_packs": ["core"],
            "alert_mode": "strict",
            "digest_time": "08:00",
            "telegram_token": "123456:SUPERSECRETTOKEN",
            "telegram_chat_id": "424242",
            "public_url": "https://vie.example.test",
        }, follow_redirects=False)
        assert m.runner.tg.token == "123456:SUPERSECRETTOKEN"
        assert m.runner.tg.chat_id == "424242"
        assert m.settings.raw["ui_selection"]["sub_domains"] == ["fin_corp_ma"]

        reg2 = c.get("/reglages")
        assert "123456:SUPERSECRETTOKEN" not in reg2.text and "Déjà configuré" in reg2.text
        assert 'value="fin_corp_ma" checked' in reg2.text and ">1/5<" in reg2.text
        c.post("/reglages", data={
            "csrf": tok2,
            "sub_domains": ["fin_corp_ma"],
            "region_west_europe": "priority",
            "source_packs": ["core"],
            "alert_mode": "strict",
            "digest_time": "08:00",
            "telegram_token": "",
            "telegram_chat_id": "424242",
            "public_url": "https://vie.example.test",
        }, follow_redirects=False)
        assert m.runner.tg.token == "123456:SUPERSECRETTOKEN"
        assert m.settings.instant_threshold == 75


def test_telegram_detect_custom_sources_and_yaml_io(settings, monkeypatch):
    import httpx
    m = make_app(settings, monkeypatch)
    m.runner.tg.transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={
            "ok": True,
            "result": [{"message": {"chat": {"id": 777888, "first_name": "Lucas"}}}],
        })
    )
    with TestClient(m.app) as c:
        open_settings(c, m)
        reg = c.get("/reglages")
        tok = csrf_of(reg.text)

        # Auto-détection Telegram (CSRF + validation format + erreurs explicites)
        assert c.post("/api/telegram-detect", json={"token": "123:ABC"}).status_code == 403
        det = c.post("/api/telegram-detect", json={"token": "123:ABC"}, headers={"X-CSRF": tok})
        assert det.status_code == 200 and det.json() == {"ok": True, "chats": [{"id": "777888", "name": "Lucas"}]}
        bad_tok = c.post("/api/telegram-detect", json={"token": "123:ABC/deleteWebhook#"}, headers={"X-CSRF": tok})
        assert bad_tok.status_code == 400 and bad_tok.json()["ok"] is False

        # Ajout & suppression dynamique d'une source entreprise + Workday every_hours=24
        r_add = c.post("/reglages/source", data={
            "csrf": tok, "name": "Datadog", "kind": "greenhouse", "target": "datadog",
        }, follow_redirects=False)
        assert r_add.status_code == 303
        assert any(s["name"] == "Datadog" and s["board"] == "datadog" for s in m.settings.sources)

        c.post("/reglages/source", data={
            "csrf": tok, "name": "SafranWD", "kind": "workday",
            "target": "https://safran.wd3.myworkdayjobs.com/Safran",
        }, follow_redirects=False)
        assert any(s["name"] == "SafranWD" and s.get("every_hours") == 24 for s in m.settings.sources)

        # SSRF, URL invalide, CSS invalide, path traversal refusés
        for name, kind, target, sel in [
            ("EvilJS", "workday", "javascript:alert(1)", ""),
            ("EvilSSRF", "html", "http://127.0.0.1:8000/reglages", "a"),
            ("EvilWD", "workday", "https://myworkdayjobs.com.evil.com/Careers", ""),
            ("EvilCSS", "html", "https://example.com/jobs", "div[unclosed"),
            ("EvilSlug", "greenhouse", "../../../etc", ""),
        ]:
            c.post("/reglages/source", data={
                "csrf": tok, "name": name, "kind": kind, "target": target, "item_selector": sel,
            }, follow_redirects=False)
            assert not any(s["name"] == name for s in m.settings.sources)

        # Impossible de supprimer une source intégrée (Business France) via /reglages/source/delete
        c.post("/reglages/source/delete", data={"csrf": tok, "name": "Business France"}, follow_redirects=False)
        assert any(s["name"] == "Business France" for s in m.settings.sources)

        c.post("/reglages/source/delete", data={"csrf": tok, "name": "Datadog"}, follow_redirects=False)
        assert not any(s["name"] == "Datadog" for s in m.settings.sources)

        # Import YAML invalide rejeté AVANT d'écrire en BDD (l'appli reste 200 partout)
        for bad_yaml in [
            "digest_time: 99:99\nprofile: {}\nsources: []\n",
            "profile: {}\nsources:\n  - type: html\n",
            "profile:\n  keywords:\n    python: high\nsources: []\n",
        ]:
            c.post("/reglages/import", data={"csrf": tok, "yaml_text": bad_yaml}, follow_redirects=False)
            assert c.get("/").status_code == 200 and c.get("/sources").status_code == 200 and c.get("/reglages").status_code == 200

        # Export YAML sans secret ni needs_setup, puis import YAML valide
        exp = c.get("/reglages/export")
        assert exp.status_code == 200 and "needs_setup" not in exp.text and "profile:" in exp.text
        r_imp = c.post("/reglages/import", data={"csrf": tok, "yaml_text": exp.text}, follow_redirects=False)
        assert r_imp.status_code == 303 and m.db.get_setting("setup_done") is True


