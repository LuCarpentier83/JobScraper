"""Réglages protégés et profil préservé, contrats locaux, pannes, boutons Telegram, relances, apprentissage."""
import asyncio
import json
import logging
from datetime import date, timedelta
from html.parser import HTMLParser

import httpx
import pytest
from fastapi.testclient import TestClient

from app import learning
from app.db import DB
from app.runner import Runner
from app.scoring import score_offer
from app.sources.base import SourceError, contract_of
from app.sources.businessfrance import BusinessFranceSource
from app.sources.html import HtmlSource
from app.telegram_bot import offer_key
from conftest import bf_card
from test_web import csrf_of, make_app, open_settings


def bf(i, title, **kw):
    desc = kw.pop("description", None)
    o = BusinessFranceSource("Business France", {}).normalize_card(bf_card(i, title, **kw))
    o["description"] = desc
    return o


def local(i, title, **kw):
    src = HtmlSource("CCI France Singapour", {"url": "https://example.com/jobs", "item_selector": "a"})
    return src.offer(str(i), **{"title": title, "country": "Singapore", "url": "https://example.com/1", **kw})


def add(db, settings, o):
    from app.scoring import zone_label
    o["zone"] = zone_label(o, settings.profile)
    db.upsert_offer(o, *score_offer(o, settings.profile))
    return o["uid"]


def capture(runner, updates=()):
    """Faux Telegram : garde les appels, et sert `updates` une fois."""
    calls, queue = [], [list(updates)]

    def handler(req):
        method = req.url.path.rsplit("/", 1)[1]
        calls.append((method, json.loads(req.content)))
        return httpx.Response(200, json={"ok": True, "result": queue.pop() if method == "getUpdates" and queue else []})
    runner.tg.transport = httpx.MockTransport(handler)
    return calls


# ── Note ─────────────────────────────────────────────────────
def test_metier_dans_la_description(settings):
    p = settings.profile
    mission = "Développement firmware et logiciel embarqué, scripts Python."
    vague, why = score_offer(bf(1, "Ingénieur R&D Application - Contrôleurs tactiles", description=mission), p)
    assert vague >= settings.instant_threshold and any("dans la description" in w for w in why)
    # une ou deux mentions ne suffisent pas, ni les mots passe-partout (IA, digital, automation)
    for desc in ("Tu utiliseras un logiciel et Python.", "Notre groupe mise sur l'IA, l'AI, l'automation et le digital."):
        assert score_offer(bf(2, "Juriste", description=desc), p)[0] < settings.digest_min_score


def test_business_developer_n_est_pas_developpeur(settings):
    p = settings.profile
    assert score_offer(bf(1, "BUSINESS DEVELOPER"), p)[0] < settings.digest_min_score
    assert score_offer(bf(2, "SOFTWARE DEVELOPER"), p)[0] >= settings.instant_threshold
    # une expression à éviter n'efface qu'elle-même, pas le vrai métier à côté
    assert any("software" in w for w in score_offer(bf(3, "SOFTWARE ENGINEER / BUSINESS DEVELOPER"), p)[1])


def test_apprentissage():
    good, bad = [f"Embedded firmware role {i}" for i in range(5)], [f"Actuarial insurance role {i}" for i in range(5)]
    assert learning.learn(good[:4], bad) == {}                    # pas assez de choix : aucun effet
    w = learning.learn(good, bad)
    assert w["firmware"] > 0 > w["actuarial"] and "role" not in w  # mot présent des deux côtés : neutre
    assert learning.adjustment("Embedded firmware", w)[0] == learning.MAX_POINTS   # plafonné
    assert learning.adjustment("Comptable", w) == (0, [])


def test_apprentissage_applique_aux_notes(settings):
    db = DB(settings.db_path)
    runner = Runner(settings, db)
    for i in range(5):
        db.set_status(add(db, settings, bf(i, f"FIRMWARE POSTE{i}", company=f"A{i}")), "saved")
        db.set_status(add(db, settings, bf(50 + i, f"DATA ANALYST ACTUARIAL POSTE{i}", company=f"B{i}")), "hidden")
    uid = add(db, settings, bf(99, "DATA ANALYST ACTUARIAL"))
    before = db.get_offer(uid)["score"]
    runner.rescore_all()
    after = db.get_offer(uid)
    assert before - 10 <= after["score"] < before and "d'après tes choix" in after["score_detail"]


# ── Contrats locaux ──────────────────────────────────────────
def test_contrat_local(settings, monkeypatch):
    assert contract_of(local(1, "Software Developer")) == "local"
    assert contract_of(local(2, "VIE - Software Developer")) == "vie"
    assert contract_of(local(3, "Developer", description="Contrat VIE de 12 mois")) == "vie"
    assert contract_of(bf(4, "DEVELOPER")) == "vie"

    m = make_app(settings, monkeypatch)
    add(m.db, m.settings, local(1, "Software Developer Permanent"))
    m.db.set_pay("Business France:1", 4063.89)
    with TestClient(m.app) as c:
        home = c.get("/").text
        assert "Software Developer Permanent" not in home and "1 contrat local à part" in home
        only = c.get("/?contract=local").text
        assert "Software Developer Permanent" in only and "DATA ENGINEER" not in only
        assert "€/mois" not in only                      # pas d'indemnité VIE inventée pour un contrat local
        # mis en favori, il reste visible
        m.db.set_status("CCI France Singapour:1", "saved")
        assert "Software Developer Permanent" in c.get("/?status=saved").text
        assert "Software Developer Permanent" in c.get("/suivi").text


def test_textes_abimes_repares():
    o = local(1, "Area Manager (Vietnam) ()", description="Sourcing &amp; Qualité.&nbsp;Vietnam")
    assert o["title"] == "Area Manager (Vietnam)" and o["description"] == "Sourcing & Qualité. Vietnam"


def test_contrat_local_sans_alerte(settings):
    db = DB(settings.db_path)
    runner = Runner(settings, db)
    calls = capture(runner)
    add(db, settings, local(1, "Software Developer"))
    assert asyncio.run(runner.send_instant()) == 0 and calls == []
    settings.raw["alerts"]["local_contracts"] = True
    assert asyncio.run(runner.send_instant()) == 1
    assert "contrat local" in calls[0][1]["text"]


# ── Pannes ───────────────────────────────────────────────────
def test_alerte_de_panne(settings, monkeypatch):
    settings.raw["sources"] = [{"name": "Business France", "type": "businessfrance"}]
    db = DB(settings.db_path)
    state = {"broken": False}

    async def cards(self):
        if state["broken"]:
            raise SourceError("Lecture incomplète : 6 offres lues sur 826 annoncées")
        return [bf_card(1, "COMPTABLE")], 1

    async def details(self, ids):
        return {}
    monkeypatch.setattr(BusinessFranceSource, "_scrape_cards", cards)
    monkeypatch.setattr(BusinessFranceSource, "_scrape_details", details)
    runner = Runner(settings, db)
    calls = capture(runner)
    asyncio.run(runner.scan_all())
    calls.clear()
    state["broken"] = True
    asyncio.run(runner.scan_all())
    db.start_run("Business France")          # scan coupé par un redémarrage : ne compte pas
    db.cleanup_interrupted_runs()
    asyncio.run(runner.scan_all())
    assert calls == []                        # deux ratés : on n'inquiète pas pour rien
    asyncio.run(runner.scan_all())
    assert len(calls) == 1 and "panne" in calls[0][1]["text"] and "6 offres lues" in calls[0][1]["text"]
    # toujours en panne, même après un redémarrage : pas de deuxième message
    runner = Runner(settings, db)
    calls = capture(runner)
    asyncio.run(runner.scan_all())
    assert calls == []
    state["broken"] = False
    asyncio.run(runner.scan_all())
    assert len(calls) == 1 and "De nouveau lue" in calls[0][1]["text"]
    asyncio.run(runner.scan_all())
    assert len(calls) == 1


# ── Boutons Telegram ─────────────────────────────────────────
def press(uid, data, chat=42, update_id=7, markup=None):
    return {"update_id": update_id, "callback_query": {
        "id": "cb", "data": f"{data}:{offer_key(uid)}",
        "message": {"message_id": 5, "chat": {"id": chat}, "reply_markup": markup or {}}}}


def test_alertes_avec_boutons(settings):
    db = DB(settings.db_path)
    runner = Runner(settings, db)
    calls = capture(runner)
    uids = [add(db, settings, bf(i, t)) for i, t in ((1, "FIRMWARE ENGINEER"), (2, "DATA SCIENTIST"))]
    assert asyncio.run(runner.send_instant()) == 2
    assert len(calls) == 2 and "disable_notification" not in calls[0][1] and calls[1][1]["disable_notification"]
    for _, p in calls:
        row = p["reply_markup"]["inline_keyboard"][0]
        assert [b["text"] for b in row] == ["⭐ Favori", "✅ Postulé", "🙈 Masquer"]
        assert all(len(b["callback_data"].encode()) <= 64 for b in row)
    calls.clear()
    assert asyncio.run(runner.send_digest()) == 2
    assert len(calls) == 1 and [r[0]["text"] for r in calls[0][1]["reply_markup"]["inline_keyboard"]] == ["⭐ 1", "⭐ 2"]
    assert all(db.get_offer(u)["digested_at"] for u in uids)


def test_bouton_change_le_statut(settings):
    db = DB(settings.db_path)
    runner = Runner(settings, db)
    runner.tg.token = "123456:ABCDEF"
    uid = add(db, settings, bf(1, "FIRMWARE ENGINEER"))
    from app.telegram_bot import status_buttons
    markup = {"inline_keyboard": [status_buttons(uid)]}

    calls = capture(runner, [press(uid, "st:applied", markup=markup)])
    asyncio.run(runner.bot.poll_once())
    o = db.get_offer(uid)
    assert o["status"] == "applied" and o["stage"] == "sent"
    assert o["remind_at"] == (date.today() + timedelta(days=10)).isoformat()
    assert [m for m, _ in calls] == ["getUpdates", "answerCallbackQuery", "editMessageReplyMarkup"]
    assert [b["text"] for b in calls[2][1]["reply_markup"]["inline_keyboard"][0]] == ["⭐ Favori", "✅ Postulé ✓", "🙈 Masquer"]

    # la lecture suivante reprend après ce message ; retoucher annule, et le rappel avec
    calls = capture(runner, [press(uid, "st:applied", update_id=8)])
    asyncio.run(runner.bot.poll_once())
    assert calls[0][1]["offset"] == 8
    assert db.get_offer(uid)["status"] == "new" and db.get_offer(uid)["remind_at"] is None

    # une autre conversation ne peut rien changer ; un bouton inconnu ne casse rien
    capture(runner, [press(uid, "st:hidden", chat=666, update_id=9), press("x", "st:hidden", update_id=10),
                     press(uid, "zz:1", update_id=11)])
    asyncio.run(runner.bot.poll_once())
    assert db.get_offer(uid)["status"] == "new"


def test_bot_deja_ecoute_ailleurs(settings):
    runner = Runner(settings, DB(settings.db_path))
    runner.tg.token = "123456:ABCDEF"
    runner.tg.transport = httpx.MockTransport(lambda r: httpx.Response(409, json={"ok": False}))
    assert asyncio.run(runner.bot.poll_once()) == 60


def test_token_absent_des_logs(settings, caplog):
    runner = Runner(settings, DB(settings.db_path))
    runner.tg.token = "123456:TRESSECRET"
    runner.tg.transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True, "result": []}))
    with caplog.at_level(logging.INFO):
        asyncio.run(runner.tg.send("bonjour"))
        asyncio.run(runner.bot.poll_once())
    assert "sendMessage" in caplog.text and "TRESSECRET" not in caplog.text and "getUpdates" not in caplog.text


# ── Relances ─────────────────────────────────────────────────
def test_relances(settings):
    db = DB(settings.db_path)
    runner = Runner(settings, db)
    runner.tg.token = "123456:ABCDEF"
    calls = capture(runner)
    uid = add(db, settings, bf(1, "FIRMWARE ENGINEER"))
    db.set_status(uid, "applied")
    assert asyncio.run(runner.send_reminders()) == 0          # pas encore l'heure
    db.set_reminder(uid, date.today().isoformat())
    assert asyncio.run(runner.send_reminders()) == 1 and "relancer" in calls[-1][1]["text"]
    assert asyncio.run(runner.send_reminders()) == 0          # une seule fois par échéance

    capture(runner, [press(uid, "sg:followed", update_id=1)])
    asyncio.run(runner.bot.poll_once())
    assert db.get_offer(uid)["stage"] == "followed"
    assert db.get_offer(uid)["remind_at"] == (date.today() + timedelta(days=10)).isoformat()
    capture(runner, [press(uid, "rm:7", update_id=2)])
    asyncio.run(runner.bot.poll_once())
    assert db.get_offer(uid)["remind_at"] == (date.today() + timedelta(days=7)).isoformat()
    db.set_stage(uid, "rejected")
    assert db.get_offer(uid)["remind_at"] is None and db.get_offer(uid)["status"] == "applied"


def test_suivi_etapes_web(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    uid, url = "Business France:1", "/offre/Business%20France%3A1/etape"
    with TestClient(m.app) as c:
        tok = csrf_of(c.get("/").text)
        assert c.post(url, data={"csrf": tok, "stage": "interview"}).status_code == 400      # pas une candidature
        m.db.set_status(uid, "applied")
        page = c.get("/suivi").text
        assert 'name="stage"' in page and "À relancer" not in page
        assert c.post(url, data={"stage": "interview"}).status_code == 403                    # sans jeton
        remind = m.db.get_offer(uid)["remind_at"]
        c.post(url, data={"csrf": tok, "stage": "interview", "remind_at": remind})
        assert m.db.get_offer(uid)["stage"] == "interview"
        assert m.db.get_offer(uid)["remind_at"] == (date.today() + timedelta(days=7)).isoformat()
        c.post(url, data={"csrf": tok, "stage": "interview", "remind_at": date.today().isoformat()})
        assert "À relancer" in c.get("/suivi").text
        c.post(url, data={"csrf": tok, "stage": "interview", "remind_at": ""})
        assert m.db.get_offer(uid)["remind_at"] is None
        assert c.post(url, data={"csrf": tok, "stage": "interview", "remind_at": "demain"}).status_code == 400
        assert 'name="stage"' in c.get("/offre/Business%20France%3A1").text


# ── Réglages ─────────────────────────────────────────────────
def test_reglages_verrouilles(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    with TestClient(m.app) as c:
        tok = csrf_of(c.get("/").text)
        config = m.db.get_setting("config")
        for path in ("/reglages", "/setup", "/reglages/export"):
            assert c.get(path, follow_redirects=False).headers["location"] == "/deverrouiller"
        for path in ("/reglages", "/setup", "/reglages/source", "/reglages/source/delete", "/reglages/import"):
            r = c.post(path, data={"csrf": tok, "yaml_text": "profile: {}\nsources: []"}, follow_redirects=False)
            assert r.headers["location"] == "/deverrouiller"
        assert c.post("/api/telegram-detect", json={}, headers={"X-CSRF": tok}).status_code == 403
        assert m.db.get_setting("config") == config
        assert c.get("/").status_code == 200 and c.get("/suivi").status_code == 200   # le reste, sans code

        code = open_settings(c, m)
        assert c.get("/reglages", follow_redirects=False).status_code == 200
    with TestClient(m.app) as other:       # le code a servi : un autre appareil ne peut pas le réutiliser
        tok = csrf_of(other.get("/").text)
        assert other.post("/deverrouiller", data={"csrf": tok, "code": code},
                          follow_redirects=False).headers["location"] == "/deverrouiller"


def test_code_limite_en_essais(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    m.runner.tg.transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True}))
    with TestClient(m.app) as c:
        tok = csrf_of(c.get("/").text)
        c.post("/deverrouiller/code", data={"csrf": tok})
        good = m._code["value"]
        for _ in range(m.CODE_TRIES):
            c.post("/deverrouiller", data={"csrf": tok, "code": "x"})
        c.post("/deverrouiller", data={"csrf": tok, "code": good})
        assert c.get("/reglages", follow_redirects=False).status_code == 303


class Form(HTMLParser):
    """Valeurs qu'enverrait le navigateur en enregistrant Réglages sans rien toucher."""

    def __init__(self, html):
        super().__init__()
        self.data, self.on, self.select, self.options = {}, False, None, []
        self.feed(html)

    def put(self, k, v):
        self.data.setdefault(k, []).append(v)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.on = a.get("action") == "/reglages"
        if not self.on:
            return
        if tag == "input" and a.get("name") and (a.get("type") not in ("checkbox", "radio") or "checked" in a):
            self.put(a["name"], a.get("value") or "")
        elif tag == "select":
            self.select, self.options = a["name"], []
        elif tag == "option" and self.select:
            self.options.append((a.get("value", ""), "selected" in a))

    def handle_endtag(self, tag):
        if tag == "form":
            self.on = False
        elif tag == "select" and self.select:
            self.put(self.select, next((v for v, s in self.options if s), self.options[0][0]))
            self.select = None


def test_reglages_gardent_le_profil(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    with TestClient(m.app) as c:
        open_settings(c, m)
        before = json.loads(json.dumps(m.settings.raw))
        form = Form(c.get("/reglages").text).data
        assert "core" in form["source_packs"] and form["region_oceania"] == ["ok"]
        c.post("/reglages", data=form)
        after = m.settings.raw
        for k in ("profile", "alerts", "sources", "digest_time", "scan_interval_minutes"):
            assert after[k] == before[k], k             # rien touché : rien ne change

        # un seul changement n'entraîne que lui
        form = Form(c.get("/reglages").text).data
        form.update({"extra_keywords": ["cybersecurity"], "region_oceania": [""], "region_east_asia": ["priority"],
                     "source_packs": [p for p in form["source_packs"] if p != "cci_apac"], "alert_mode": ["strict"]})
        c.post("/reglages", data=form)
        p, b = m.settings.raw["profile"], before["profile"]
        assert p["domain_keywords"] == b["domain_keywords"] + ["cybersecurity"]
        assert p["keywords"] == {**b["keywords"], "cybersecurity": 10}
        zones = {z["label"]: z for z in p["destinations"]}
        assert "Australie / N.-Zélande" not in zones and zones["Japon / Corée / Taïwan / Hong Kong"]["points"] == 30
        assert zones["Thaïlande"] == b["destinations"][0] and zones["Singapour"] == b["destinations"][1] and zones["Ailleurs"]["exclude"]
        names = [s["name"] for s in m.settings.raw["sources"]]
        assert "Business France" in names and not any(n.startswith("CCI") for n in names)
        assert m.settings.instant_threshold == 75 and m.settings.raw["alerts"]["local_contracts"] is False

        # et on peut revenir en arrière
        form = Form(c.get("/reglages").text).data
        assert form["extra_keywords"] == ["cybersecurity"]
        form["extra_keywords"] = [""]
        c.post("/reglages", data=form)
        assert m.settings.raw["profile"]["keywords"] == b["keywords"]


# ── Fenêtre de cookies de Business France ────────────────────
@pytest.mark.parametrize("shown,clicked", [
    (["#didomi-notice-disagree-button", "#didomi-notice-agree-button"], ["#didomi-notice-disagree-button"]),
    ([], []),
])
def test_fenetre_de_cookies_refusee(shown, clicked):
    clicks = []

    class Loc:
        def __init__(self, sel):
            self.sel, self.first = sel, self

        async def count(self):
            return int(self.sel in shown)

        async def is_visible(self):
            return self.sel in shown

        async def click(self, timeout=0):
            clicks.append(self.sel)

        async def wait_for(self, state="", timeout=0):
            return None

    class Page:
        def locator(self, sel):
            return Loc(sel)

    assert asyncio.run(BusinessFranceSource("Business France", {})._dismiss_cookies(Page())) is bool(shown)
    assert clicks == clicked


# ── Fin de liste et retraits ─────────────────────────────────
class FakeSite:
    """Page de recherche factice : `replies` donne la réponse à chaque clic (nombre d'offres, ou 429).
    Comme sur le vrai site, un paquet refusé est sauté et le bouton reste affiché à la fin."""

    def __init__(self, replies, total):
        self.replies, self.total, self.cards, self.clicks = list(replies), total, 6, 0

    def on(self, event, handler):
        self.handler = handler

    async def goto(self, *a, **k): pass
    async def wait_for_selector(self, *a, **k): pass

    async def inner_text(self, sel):
        return f"{self.total} offres trouvées"

    async def evaluate(self, js, sel):
        return list(range(self.cards))

    def locator(self, sel):
        site = self

        class Loc:
            @property
            def first(self):
                return self

            async def count(self):
                return site.cards if sel == "figcaption.offer-content" else int(sel == "a.see-more-btn")

            async def click(self, timeout=0):
                site.clicks += 1
                got = site.replies.pop(0) if site.replies else 0

                class Reply:
                    url, status = "https://api.example/api/Offers/search", 429 if got == 429 else 200

                    async def json(self):
                        return {"result": [{}] * got}
                await site.handler(Reply())
                site.cards += 0 if got == 429 else got
        return Loc()


def scrape(monkeypatch, site):
    from contextlib import asynccontextmanager
    src = BusinessFranceSource("Business France", {})
    src.click_pause, src.more_timeout, src.retry_waits = 0, 0.05, (0, 0, 0)

    @asynccontextmanager
    async def page():
        yield site
    monkeypatch.setattr(src, "_browser_page", page)
    return asyncio.run(src._scrape_cards())


def test_fin_de_liste_sans_attendre(monkeypatch):
    pytest.importorskip("playwright")
    # un paquet refusé (429) puis sauté : 18 offres sur 24, et un seul clic suffit pour savoir que c'est fini
    site = FakeSite([6, 429, 6, 0], total=24)
    cards, total = scrape(monkeypatch, site)
    assert (len(cards), total, site.clicks) == (18, 24, 4)
    # site qui refuse tout : ce n'est pas une fin de liste, on réessaie après chaque pause
    site = FakeSite([429] * 9, total=24)
    assert len(scrape(monkeypatch, site)[0]) == 6 and site.clicks == 4
    # lecture normale : on s'arrête au total, sans clic de trop
    site = FakeSite([6, 6, 6], total=24)
    assert len(scrape(monkeypatch, site)[0]) == 24 and site.clicks == 3


def test_offre_retiree_apres_deux_absences(settings):
    db = DB(settings.db_path)
    a, b = bf(1, "DATA ENGINEER"), bf(2, "FIRMWARE ENGINEER")
    ua, ub = add(db, settings, a), add(db, settings, b)
    active = lambda: db.get_offer(ub)["active"]
    assert db.deactivate_missing("Business France", {ua}) == 0 and active() == 1    # une absence : gardée
    add(db, settings, b)                                                             # revue : compteur à zéro
    assert db.deactivate_missing("Business France", {ua, ub}) == 0
    assert db.deactivate_missing("Business France", {ua}) == 0 and active() == 1
    assert db.deactivate_missing("Business France", {ua}) == 1 and active() == 0    # deux d'affilée : retirée
    add(db, settings, b)
    assert active() == 1


# ── Thaïlande : destination suivie à fond ────────────────────
def test_thailande_a_part(settings):
    from app.scoring import zone_label
    p = settings.profile
    assert settings.zone_order[0] == "Thaïlande" and settings.open_zones == ["Thaïlande"]
    for city, country in (("BANGKOK", "THAILANDE"), ("Chon Buri", "THAILAND"), (None, "Thaïlande"), ("Rayong", None)):
        assert zone_label({"title": "Buyer", "city": city, "country": country, "kind": "iagora"}, p) == "Thaïlande"
    assert zone_label({"title": "VIE - Thailand - Buyer", "city": "Paris", "country": "FRANCE", "kind": "workday"}, p) == "Thaïlande"
    assert zone_label({"title": "Buyer", "city": "Hanoi", "country": "VIETNAM", "kind": "iagora"}, p) == "Asie du Sud-Est"


def test_thailande_tous_les_vie_affiches_et_alertes(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    m.db.mark_all_seen()
    th = add(m.db, m.settings, bf(70, "JURISTE", country="THAILANDE", city="BANGKOK"))
    add(m.db, m.settings, bf(71, "COMPTABLE", country="SINGAPOUR", city="SINGAPOUR"))
    add(m.db, m.settings, local(72, "Sales Executive", country="Thailand"))
    assert m.db.get_offer(th)["score"] < m.settings.digest_min_score
    with TestClient(m.app) as c:
        home = c.get("/").text
        assert "JURISTE" in home and "COMPTABLE" not in home and "Sales Executive" not in home
        assert "contrat local" not in home
        tab = c.get("/", params={"zone": "Thaïlande"}).text
        assert "JURISTE" in tab and "toutes notes confondues" in tab and "1 contrat local à part" in tab
        assert "JURISTE" not in c.get("/", params={"zone": "Thaïlande", "min": "50"}).text   # note choisie : respectée
    calls = capture(m.runner)
    assert asyncio.run(m.runner.send_instant()) == 1 and "JURISTE" in calls[0][1]["text"]
    calls.clear()
    assert asyncio.run(m.runner.send_digest()) == 1 and "COMPTABLE" not in calls[0][1]["text"]


def test_reglages_connaissent_la_thailande(settings, monkeypatch):
    m = make_app(settings, monkeypatch)
    with TestClient(m.app) as c:
        open_settings(c, m)
        form = Form(c.get("/reglages").text).data
        assert form["region_thailand"] == ["priority"]
        form["region_sea"] = [""]                    # retirer l'Asie du Sud-Est ne touche pas à la Thaïlande
        c.post("/reglages", data=form)
        assert m.settings.open_zones == ["Thaïlande"] and "Asie du Sud-Est" not in m.settings.zone_order


# ── Engagement Jeunes ────────────────────────────────────────
def ej_card(i, title, place, contract="Volontariat International en Entreprise (V.I.E)"):
    return (f'<article><h2><a href="/fr/detail-offre/{i}/x.html">{title}</a></h2><p><a>MICHELIN</a></p>'
            f'<p>Publiée le 25/12/2026</p><dl><dt>Contrat</dt><dd> {contract} </dd>'
            f'<dt>Localisation</dt><dd> {place} </dd></dl></article>')


def test_engagement_jeunes(settings):
    from app.sources import build_source
    cards = [ej_card(1, "VIE HR PARTNER (H/F)", "Bangkok, Thaïlande"), ej_card(2, "BUYER", "Hanoi"),
             ej_card(3, "QA", "Belgique"), ej_card(4, "Vendeur", "Paris, France", "CDI")]
    detail = ('<p>Poste Volontariat International en Entreprise (V.I.E) (24 mois)</p><script type="application/ld+json">'
              + json.dumps({"@type": "JobPosting", "description": "HR team<br>in Bangkok"}) + "</script>")
    short = {"on": False}

    def handler(r):
        if "/detail-offre/" in r.url.path:
            return httpx.Response(200, text=detail)
        n = 4 if "pagination" in str(r.url) and not short["on"] else 1
        return httpx.Response(200, text='<div class="nb-results">3 offres</div>' + "".join(cards[:n]))

    async def run():
        src = build_source({"name": "Engagement Jeunes", "type": "engagementjeunes"})
        src.detail_pause = 0
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            offers = await src.fetch(client)
            await src.enrich(client, offers[:1])
            return offers
    a, b, c = asyncio.run(run())
    assert (a["title"], a["company"], a["city"], a["country"]) == ("VIE HR PARTNER (H/F)", "MICHELIN", "Bangkok", "Thaïlande")
    assert (a["published_at"], a["duration"], a["description"]) == ("2026-12-25", 24, "HR team in Bangkok")
    assert (b["city"], b["country"]) == ("Hanoi", None) and (c["city"], c["country"]) == (None, "Belgique")
    short["on"] = True
    with pytest.raises(SourceError, match="incomplète"):   # liste tronquée : échec plutôt que retraits à tort
        asyncio.run(run())
