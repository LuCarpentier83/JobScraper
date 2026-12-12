import asyncio
import json

import httpx
import pytest

from app.db import DB
from app.runner import Runner
from app.scoring import score_offer, zone_label
from app.sources.base import SourceError, looks_like_vie
from app.sources.businessfrance import BusinessFranceSource, parse_detail, split_location
from app.sources.workday import WorkdaySource
from conftest import bf_card


def bf(card):
    return BusinessFranceSource("Business France", {}).normalize_card(card)


def fake_site(monkeypatch, catalog, total=None, details=None):
    """Remplace le navigateur : la recherche renvoie `catalog["cards"]`, le détail `details`."""
    async def cards(self):
        return list(catalog["cards"]), (total if total is not None else len(catalog["cards"]))

    async def detail(self, ids):
        return {i: (details or {}).get(i, {}) for i in ids}

    monkeypatch.setattr(BusinessFranceSource, "_scrape_cards", cards)
    monkeypatch.setattr(BusinessFranceSource, "_scrape_details", detail)


# ── Scoring ──────────────────────────────────────────────────
def test_scoring_ranks_profile(settings):
    p = settings.profile
    sg = bf(bf_card(1, "EMBEDDED SOFTWARE ENGINEER"))
    bkk = bf(bf_card(2, "DÉVELOPPEUR PYTHON", country="THAILANDE", city="BANGKOK"))
    tokyo = bf(bf_card(3, "DÉVELOPPEUR C++", country="JAPON", city="TOKYO"))
    hanoi = bf(bf_card(4, "DÉVELOPPEUR C++", country="VIETNAM", city="HANOI"))
    sydney = bf(bf_card(5, "DÉVELOPPEUR C++", country="AUSTRALIE", city="SYDNEY"))
    be = bf(bf_card(6, "DÉVELOPPEUR C++", country="BELGIQUE", city="BRUXELLES"))
    compta = bf(bf_card(7, "COMPTABLE H/F"))
    s = {k: score_offer(o, p)[0] for k, o in
         dict(sg=sg, bkk=bkk, tokyo=tokyo, hanoi=hanoi, sydney=sydney, be=be, compta=compta).items()}
    # ordre voulu : Singapour/Bangkok > Japon/Corée/Taïwan/HK > Asie du Sud-Est > Australie > ailleurs
    assert s["tokyo"] > s["hanoi"] > s["sydney"] > s["be"], s
    # ton métier dans une de tes destinations, Australie comprise : alerte immédiate
    for k in ("sg", "bkk", "tokyo", "hanoi", "sydney"):
        assert s[k] >= settings.instant_threshold, (k, s)
    assert s["compta"] < settings.digest_min_score
    assert zone_label(sg, p) == "Singapour / Bangkok"
    assert zone_label(bkk, p) == "Singapour / Bangkok"
    assert zone_label(tokyo, p) == "Japon / Corée / Taïwan / Hong Kong"
    assert zone_label(hanoi, p) == "Asie du Sud-Est"
    assert zone_label(sydney, p) == "Australie / N.-Zélande"
    assert zone_label(be, p) is None
    # ailleurs (Europe, Amériques…) : exclu, jamais sur Telegram
    assert s["be"] == 0
    assert settings.alert_zones_only and settings.elsewhere_digest_min_score is None


def test_hors_destinations_exclu(settings):
    p = settings.profile
    for country, city in [("BELGIQUE", "CHARLEROI"), ("CANADA", "MONTREAL"), ("EMIRATS ARABES UNIS", "DUBAI")]:
        sc, why = score_offer(bf(bf_card(1, "EMBEDDED SOFTWARE ENGINEER", country=country, city=city)), p)
        assert sc == 0 and why[0].startswith("Hors de tes destinations"), (country, why)
    # lieu inconnu (site carrière sans localisation) : pas exclu d'office
    assert score_offer({"kind": "workday", "title": "VIE - Software Engineer"}, p)[0] > 0


def test_metiers_voulus_et_evites(settings):
    p = settings.profile
    data = score_offer(bf(bf_card(1, "DATA ENGINEER")), p)
    test = score_offer(bf(bf_card(2, "SOFTWARE TEST ENGINEER")), p)
    dev = score_offer(bf(bf_card(3, "SOFTWARE ENGINEER")), p)
    pm = score_offer(bf(bf_card(4, "CHEF DE PROJET LOGICIEL")), p)
    fpga = score_offer(bf(bf_card(5, "INGÉNIEUR FPGA")), p)
    court = score_offer(bf(bf_card(6, "SOFTWARE ENGINEER", duration=6)), p)
    assert any(w.startswith("+30 métier") for w in data[1]), data
    assert test[0] < dev[0]                      # test / validation : malus
    assert pm[0] == dev[0], (pm, dev)            # chef de projet : plus de malus
    assert not any(w.startswith("+30 métier") for w in fpga[1])  # électronique matérielle : hors métier
    assert court[0] == dev[0] - 10               # moins de 12 mois : malus


def test_hors_metier_jamais_propose(settings):
    # finance à Singapour : la destination seule ne suffit pas à passer le seuil du résumé
    sc, why = score_offer(bf(bf_card(1, "Finance controlling/consolidation & Cross-functional projects (H/F)")),
                          settings.profile)
    assert sc < settings.digest_min_score, why
    assert any(w.startswith("-30 métier non reconnu") for w in why)


def test_china_india_excluded(settings):
    p = settings.profile
    assert score_offer(bf(bf_card(1, "DATA ENGINEER", country="CHINE", city="SHANGHAI")), p)[0] == 0
    assert score_offer(bf(bf_card(2, "DATA ENGINEER", country="INDE", city="BANGALORE")), p)[0] == 0
    # site carrière sans pays : reconnu à la ville
    wd = {"kind": "workday", "title": "VIE - Software Engineer", "city": "Beijing Area", "country": None}
    assert score_offer(wd, p)[0] == 0
    # Hong Kong reste une destination même si le lieu mentionne la Chine
    hk = {"kind": "workday", "title": "VIE - Software Engineer", "city": "Hong Kong", "country": "China"}
    assert score_offer(hk, p)[0] > 0 and zone_label(hk, p) == "Japon / Corée / Taïwan / Hong Kong"
    # l'Indonésie n'est pas l'Inde
    assert score_offer(bf(bf_card(3, "DATA ENGINEER", country="INDONESIE", city="JAKARTA")), p)[0] > 0


def test_destination_dans_le_titre(settings):
    p = settings.profile
    # site carrière : publiée au siège, mission en Asie d'après le titre
    o = {"kind": "workday", "title": "VIE - Ingénieur logiciel embarqué - Singapour H/F", "city": "Meudon"}
    assert zone_label(o, p) == "Singapour / Bangkok"
    o = {"kind": "workday", "title": "VIE Business Controller (H/F/M)", "city": "Taiwan, Neihu District"}
    assert zone_label(o, p) == "Japon / Corée / Taïwan / Hong Kong"
    # Business France : le lieu fait foi, pas le titre
    bfo = bf(bf_card(1, "VIE SINGAPOUR SOFTWARE ENGINEER", country="BELGIQUE", city="BRUXELLES"))
    assert zone_label(bfo, p) is None


def test_workday_english_place(settings):
    o = {"kind": "workday", "title": "VIE - Software Engineer", "city": "Singapore", "country": None}
    assert zone_label(o, settings.profile) == "Singapour / Bangkok"
    assert zone_label({**o, "city": "Bangkok, Thailand"}, settings.profile) == "Singapour / Bangkok"
    assert zone_label({**o, "city": "Chonburi", "country": "THAILAND"}, settings.profile) == "Asie du Sud-Est"
    assert zone_label({**o, "city": "Sydney Area", "country": "AUSTRALIA"}, settings.profile) == "Australie / N.-Zélande"


def test_short_acronyms_need_whole_word(settings):
    p = settings.profile
    media = bf(bf_card(1, "SOCIAL MEDIA MANAGER"))
    ia = bf(bf_card(2, "CHEF DE PROJET IA"))
    assert not any("IA" in w for w in score_offer(media, p)[1])
    assert any("IA" in w for w in score_offer(ia, p)[1])


def test_digest_elsewhere_only_if_very_good(settings):
    db = DB(settings.db_path)
    src = BusinessFranceSource("Business France", {})
    cases = [(1, "SINGAPOUR", "Singapour / Bangkok", settings.digest_min_score),       # zone, juste au seuil
             (2, "BELGIQUE", "", 60),                                                # ailleurs, très bonne
             (3, "ESPAGNE", "", 59)]                                                 # ailleurs, pas assez
    for i, country, zone, score in cases:
        o = src.normalize_card(bf_card(i, f"OFFRE {i}", country=country, city="X"))
        o["zone"] = zone
        db.upsert_offer(o, score, [])
    got = {r["uid"] for r in db.pending_digest(settings.digest_min_score, 60)}
    assert got == {"Business France:1", "Business France:2"}
    assert {r["uid"] for r in db.pending_digest(settings.digest_min_score, None)} == {"Business France:1"}


def test_vie_detection():
    assert looks_like_vie("VIE - Ingénieur systèmes (H/F)")
    assert looks_like_vie("V.I.E. Data Analyst")
    assert looks_like_vie("Graduate - Volontariat International en Entreprise")
    assert not looks_like_vie("Responsable qualité de vie au travail")
    assert not looks_like_vie("Review engineer")


# ── Business France (lecture des pages) ──────────────────────
def test_bf_card_normalization():
    o = bf(bf_card(249475, "Ingénieur essais – Systèmes embarqués (H/F)", country="BELGIQUE",
                   city="BRUXELLES", company="INNOVATEAM", duration=24, kind="VIA", excerpt="  Intégrer  "))
    assert o["uid"] == "Business France:249475"
    assert o["title"] == "Ingénieur essais – Systèmes embarqués (H/F)"
    assert (o["company"], o["country"], o["city"]) == ("INNOVATEAM", "BELGIQUE", "BRUXELLES")
    assert o["duration"] == 24 and o["tags"] == ["VIA"] and o["description"] == "Intégrer"
    assert o["url"] == "https://mon-vie-via.businessfrance.fr/offres/249475"
    assert bf({"href": "/offres/recherche", "title": "menu"}) is None


def test_bf_location_and_detail_parsing():
    assert split_location("  SINGAPOUR - ANG MO KIO ") == ("SINGAPOUR", "ANG MO KIO")
    assert split_location("ÉTATS-UNIS - SAN FRANCISCO -CA") == ("ÉTATS-UNIS", "SAN FRANCISCO -CA")
    assert split_location("JAPON") == ("JAPON", None)
    d = parse_detail("SCOR SE\nData Scientist\nPubliée le 24/11/2026\nPOSTULER",
                     ["LA MISSION\nModéliser", "LE PROFIL IDÉAL\nPython"])
    assert d == {"published_at": "2026-11-24", "description": "LA MISSION\nModéliser\n\nLE PROFIL IDÉAL\nPython"}
    assert parse_detail("", []) == {}


def test_indemnite_lue_et_estimee(settings):
    from app.pay import country_key, eur, pay_of
    from app.sources.base import parse_eur
    assert parse_detail("", [], "4063.89 ")["pay"] == 4063.89
    assert [parse_eur(x) for x in ("4 063,89", "4.063,89", "3 120", "4.063", "12", "", None)] == \
        [4063.89, 4063.89, 3120.0, 4063.0, None, None, None]
    assert country_key("Thaïlande") == country_key("THAILAND") == "THAILANDE"
    assert eur(4063.89) == "4 064 €" and eur(4063.89, True) == "4 063,89 €"

    db = DB(settings.db_path)
    for i, country, pay in [(1, "SINGAPOUR", 4063.89), (2, "SINGAPOUR", 4063.89), (3, "JAPON", 3900.0),
                            (4, "JAPON", 4100.0), (5, "SINGAPOUR", None)]:
        o = bf(bf_card(i, f"OFFRE {i}", country=country, city="X"))
        o["pay"] = pay
        db.upsert_offer(o, 50, [])
    db.upsert_offer({**bf(bf_card(6, "OFFRE 6", country="JAPON", city="TOKYO")), "pay": 4100.0}, 50, [])
    est = db.pay_by_country()
    # Japon : deux montants différents, pas d'estimation au niveau du pays, mais Tokyo en a une
    assert est["SINGAPOUR"] == 4063.89 and "JAPON" not in est and est["JAPON|TOKYO"] == 4100.0
    assert pay_of(db.get_offer("Business France:1"), est) == (4063.89, False)
    assert pay_of(db.get_offer("Business France:5"), est) == (4063.89, True)
    assert pay_of({"pay": None, "country": "SINGAPORE", "city": "Singapore"}, est) == (4063.89, True)  # iAgora
    assert pay_of({"pay": None, "country": "JAPAN", "city": "Tokyo"}, est) == (4100.0, True)
    assert pay_of({"pay": None, "country": "JAPAN", "city": "Osaka"}, est) == (None, False)
    # un nouveau scan sans montant n'efface pas celui déjà connu
    db.upsert_offer(bf(bf_card(1, "OFFRE 1", country="SINGAPOUR", city="X")), 50, [])
    assert db.get_offer("Business France:1")["pay"] == 4063.89


def test_bf_refuses_partial_read(monkeypatch):
    # 100 cartes lues sur 845 annoncées : on échoue plutôt que de retirer 745 offres
    fake_site(monkeypatch, {"cards": [bf_card(i, f"OFFRE {i}") for i in range(100)]}, total=845)
    with pytest.raises(SourceError, match="incomplète"):
        asyncio.run(BusinessFranceSource("Business France", {}).fetch(None))


# ── Workday ──────────────────────────────────────────────────
def test_workday_url_parsing_and_fetch():
    src = WorkdaySource("Airbus", {"url": "https://ag.wd3.myworkdayjobs.com/en-US/Airbus"})
    assert src.api == "https://ag.wd3.myworkdayjobs.com/wday/cxs/ag/Airbus"

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        posts = [] if body["offset"] else [
            {"title": "VIE - Software Engineer (m/f)", "externalPath": "/job/Hamburg/VIE-Software_JR1",
             "locationsText": "Hamburg", "postedOn": "Posted 2 Days Ago"},
            {"title": "Senior Engineer", "externalPath": "/job/Toulouse/Senior_JR2", "locationsText": "Toulouse"},
        ]
        return httpx.Response(200, json={"total": 2, "jobPostings": posts})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await src.fetch(c)

    offers = asyncio.run(go())
    assert [o["title"] for o in offers] == ["VIE - Software Engineer (m/f)"]
    assert offers[0]["url"] == "https://ag.wd3.myworkdayjobs.com/Airbus/job/Hamburg/VIE-Software_JR1"
    assert offers[0]["uid"] == "Airbus:JR1"


# ── Pipeline complet (Business France simulé + Telegram simulé) ──
def test_full_pipeline(settings, monkeypatch):
    settings.raw["sources"] = [{"name": "Business France", "type": "businessfrance"}]
    db = DB(settings.db_path)
    runner = Runner(settings, db)
    sent = []
    catalog = {"cards": [bf_card(i, f"ANALYSTE {i}", country="BELGIQUE", city="LIEGE") for i in range(1, 151)]}
    catalog["cards"].append(bf_card(500, "AI ENGINEER", country="ALLEMAGNE", city="BERLIN"))
    details = {"999": {"published_at": "2026-12-12", "description": "Python, ROS", "pay": 2950.12}}
    fake_site(monkeypatch, catalog, details=details)

    def tg(req: httpx.Request):
        sent.append(json.loads(req.content)["text"])
        return httpx.Response(200, json={"ok": True})

    runner.tg.transport = httpx.MockTransport(tg)

    # 1er scan : 151 offres, message de bienvenue unique, pas de spam
    res = asyncio.run(runner.scan_all())
    assert res[0]["ok"] and res[0]["fetched"] == 151 and res[0]["new"] == 151
    assert len(sent) == 1 and "VIE Watch est en route" in sent[0]

    # 2e scan : une super offre apparaît, une offre disparaît
    catalog["cards"] = catalog["cards"][1:] + [
        bf_card(999, "INGENIEUR IA / COMPUTER VISION", country="THAILANDE", city="BANGKOK"),
        bf_card(998, "MACHINE LEARNING ENGINEER", country="ALLEMAGNE", city="MUNICH"),
    ]
    sent.clear()
    res = asyncio.run(runner.scan_all())
    assert res[0]["new"] == 2
    assert len(sent) == 1 and "COMPUTER VISION" in sent[0] and "ne pas rater" in sent[0]
    assert "MUNICH" not in sent[0]           # hors de tes destinations : pas d'alerte
    assert db.get_offer("Business France:1")["active"] == 0
    # la page de détail a complété la nouvelle offre, indemnité comprise
    assert db.get_offer("Business France:999")["published_at"] == "2026-12-12"
    assert db.get_offer("Business France:999")["pay"] == 2950.12

    # une offre déjà connue de tes destinations, sans indemnité : complétée au scan suivant
    db.set_pay("Business France:999", None)
    details["999"] = {"pay": 2960.0}

    # 3e scan : pas de doublon d'alerte, et le détail déjà lu est conservé
    sent.clear()
    asyncio.run(runner.scan_all())
    assert sent == []
    assert db.get_offer("Business France:999")["published_at"] == "2026-12-12"
    assert db.get_offer("Business France:999")["pay"] == 2960.0

    # Résumé quotidien
    asyncio.run(runner.send_digest())
    assert "Résumé VIE" in sent[-1] and "COMPUTER VISION" in sent[-1] and "MACHINE LEARNING" not in sent[-1]
    rows, total = db.search(zone="Singapour / Bangkok", min_score=0)
    assert [r["uid"] for r in rows] == ["Business France:999"]

    # Statut + recherche
    db.set_status("Business France:999", "saved")
    rows, total = db.search(status="saved")
    assert total == 1


def test_source_failure_is_recorded(settings, monkeypatch):
    settings.raw["sources"] = [{"name": "Business France", "type": "businessfrance"}]
    db = DB(settings.db_path)
    runner = Runner(settings, db)

    async def broken(self):
        raise SourceError("Aucune offre affichée sur la page de recherche (site modifié ?)")
    monkeypatch.setattr(BusinessFranceSource, "_scrape_cards", broken)
    res = asyncio.run(runner.scan_all())
    assert res[0]["ok"] is False
    assert db.last_runs()[0]["ok"] == 0


# ── iAgora ───────────────────────────────────────────────────
IAGORA_LIST = """<div id="offer-list">
<div class="listings-row"><div class="listings-inner">
  <img class="flag" src="/images/itravel/flags/flag_kr.gif">
  <div class="ellipse feat mid16"><a href="https://www.iagora.com/work/en/offer/VIE-south-korea-engineering/6600001">VIE R&amp;D Engineer - AI &amp; Automotive Engineering Tools H/F</a></div>
  <div class="line2"><div class="ellipse feat"><span class="dark bold">Company not shown</span> | Seoul
    <span class="b4-tags">|</span> <span class="tags">V.I.E., Engineering, English</span></div></div>
  <div class="snip clearfix">«(COMPANY NAME) recrute un VIE R&amp;D»</div>
</div></div>
<div class="listings-row"><div class="listings-inner">
  <img class="flag" src="/images/itravel/flags/flag_be.gif">
  <div class="ellipse feat mid16"><a href="https://www.iagora.com/work/en/offer/VIE-belgium-it/6600002">VIE Embedded Software Engineer</a></div>
  <div class="line2"><div class="ellipse feat"><span class="dark bold">Company not shown</span> | Bruxelles</div></div>
</div></div></div>"""

IAGORA_DETAIL = """<html><head><title>VIE R&amp;D Engineer - AI at ACME Motors - Seoul | iAgora.com</title></head>
<body><p><b>Job Description:</b> Develop AI tools in Python for automotive engineering.</p></body></html>"""


def test_iagora_parsing(settings):
    from app.sources.iagora import IagoraSource, parse_detail, parse_listing
    cards = parse_listing(IAGORA_LIST)
    assert [c["id"] for c in cards] == ["6600001", "6600002"]
    src = IagoraSource("iAgora", {})
    kr, be = (src.normalize(c) for c in cards)
    assert kr["country"] == "SOUTH KOREA" and kr["city"] == "Seoul" and kr["tags"] == ["Engineering", "English"]
    assert kr["description"] == "(COMPANY NAME) recrute un VIE R&D"
    assert zone_label(kr, settings.profile) == "Japon / Corée / Taïwan / Hong Kong"
    assert score_offer(kr, settings.profile)[0] >= settings.instant_threshold
    assert score_offer(be, settings.profile)[0] == 0          # Belgique : hors destinations
    d = parse_detail(IAGORA_DETAIL)
    assert d == {"company": "ACME Motors", "description": "Develop AI tools in Python for automotive engineering."}


def test_iagora_fetch_pages(monkeypatch):
    from app.sources import iagora
    pages = {0: IAGORA_LIST}
    calls = []

    async def fake_get(self, client, url):
        calls.append(url)
        return pages.get(len(calls) - 1, "<html></html>")

    monkeypatch.setattr(iagora.IagoraSource, "_get", fake_get)
    monkeypatch.setattr(iagora.IagoraSource, "page_pause", 0)
    offers = asyncio.run(iagora.IagoraSource("iAgora", {}).fetch(None))
    assert len(offers) == 2 and calls == ["https://www.iagora.com/work/en/VIE"]   # page incomplète : on s'arrête


def test_sources_espacees():
    from app.runner import _due
    from datetime import datetime, timedelta, timezone
    fmt = lambda d: d.strftime("%Y-%m-%d %H:%M:%S")
    now = datetime.now(timezone.utc)
    assert _due({}, fmt(now))                                         # sans réglage : toujours
    assert _due({"every_hours": 24}, None)                            # jamais scannée
    assert not _due({"every_hours": 24}, fmt(now - timedelta(hours=2)))
    assert _due({"every_hours": 24}, fmt(now - timedelta(hours=25)))
