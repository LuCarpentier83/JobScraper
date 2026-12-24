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
    assert len(sent) == 1 and "VIE Scraper est en route" in sent[0]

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
    assert db.get_offer("Business France:1")["active"] == 1   # une seule absence : gardée
    # la page de détail a complété la nouvelle offre, indemnité comprise
    assert db.get_offer("Business France:999")["published_at"] == "2026-12-12"
    assert db.get_offer("Business France:999")["pay"] == 2950.12

    # une offre déjà connue de tes destinations, sans indemnité : complétée au scan suivant
    db.set_pay("Business France:999", None)
    details["999"] = {"pay": 2960.0}

    # 3e scan : pas de doublon d'alerte, et le détail déjà lu est conservé, description complète comprise
    # (la carte n'en donne qu'un extrait coupé, qui ne doit pas l'écraser)
    catalog["cards"][-2] = bf_card(999, "INGENIEUR IA / COMPUTER VISION", country="THAILANDE", city="BANGKOK",
                                   excerpt="Vision...")
    sent.clear()
    asyncio.run(runner.scan_all())
    assert db.get_offer("Business France:1")["active"] == 0   # deuxième absence d'affilée : retirée
    assert sent == []
    assert db.get_offer("Business France:999")["published_at"] == "2026-12-12"
    assert db.get_offer("Business France:999")["pay"] == 2960.0
    assert db.get_offer("Business France:999")["description"] == "Python, ROS"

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


def test_recherche_texte():
    """Recherche : accents ignorés, description fouillée, pays en français ou en anglais,
    sigles courts en mot entier (« IA » ne trouve pas « Australia »)."""
    from app import listing
    base = dict(tags="[]", score=10, first_seen="2026-12-12 10:00:00", status="new")
    rows = [
        dict(base, uid="a", source="Business France", kind="businessfrance", title="INGÉNIEUR LOGICIEL EMBARQUÉ",
             company="ACME", city="TOKYO", country="JAPON", description="Python et C++ pour la robotique",
             zone="Japon / Corée / Taïwan / Hong Kong", score=80),
        dict(base, uid="b", source="iAgora", kind="iagora", title="Financial analyst", company=None, city="Sydney",
             country="AUSTRALIA", description="J'ai le plaisir de rejoindre l'équipe Asia Pacific.",
             zone="Australie / N.-Zélande"),
    ]
    find = lambda q: [o["uid"] for o in listing.build(rows, q=q)[0]]
    assert find("ingenieur") == find("Ingénieur") == find("embarque") == ["a"]
    assert find("python") == ["a"]                      # trouvé dans la description
    assert find("Japan") == find("Japon") == ["a"]      # pays dans l'une ou l'autre langue
    assert find("Australie") == ["b"]
    assert find("IA") == [] and find("AI") == []        # ni « Australia » ni « j'ai »
    assert find("c++") == ["a"]
    assert find("chef de projet") == []


def test_doublons_regroupes(settings):
    """Le même poste publié par Business France et iAgora : une seule carte (celle de Business France),
    et un statut posé sur l'une vaut pour l'autre."""
    from app.sources.iagora import IagoraSource
    db = DB(settings.db_path)
    Runner(settings, db)  # complète les mots de lieux avec config.yaml
    offers = [
        bf(bf_card(1, "PROJECT MANAGER EXTERNAL AFFAIRS (H/F)", country="AUSTRALIE", city="SYDNEY", company="AIRBUS")),
        IagoraSource("iAgora", {}).offer("77", title="VIE - Project Manager External Affairs - Australia",
                                         city="Sydney", country="AUSTRALIA"),
        # même intitulé dans un autre pays : une autre offre
        bf(bf_card(2, "PROJECT MANAGER EXTERNAL AFFAIRS (H/F)", country="SINGAPOUR", city="SINGAPOUR", company="AIRBUS")),
    ]
    for o in offers:
        o["zone"] = zone_label(o, settings.profile)
        db.upsert_offer(o, *score_offer(o, settings.profile))
    # titre coupé par iAgora, raison sociale complète côté Business France
    more = [
        bf(bf_card(3, "Market Analyst (H/F)", country="SINGAPOUR", city="SINGAPOUR",
                   company="L'AIR LIQUIDE SOCIETE ANONYME POUR L'ETUDE")),
        IagoraSource("iAgora", {}).offer("78", title="VIE Market Analyst", city="Singapore", country="SINGAPORE",
                                         company="Air Liquide"),
        IagoraSource("iAgora", {}).offer("79", title="VIE - Corée du Sud - Ingénieur R&D Application et Systèmes - Contrôleurs...",
                                         city="Seoul", country="SOUTH KOREA"),
        bf(bf_card(4, "Ingénieur R&D Application et Systèmes - Contrôleurs tactiles (H/F)", country="COREE DU SUD",
                   city="SEOUL", company="STMICROELECTRONICS")),
    ]
    for o in more:
        o["zone"] = zone_label(o, settings.profile)
        db.upsert_offer(o, *score_offer(o, settings.profile))
    rows, total = db.search(min_score=0)
    assert total == 4                                    # Sydney, Singapour, Air Liquide, STMicro : copies regroupées
    also = {r["uid"]: [a["uid"] for a in r["also"]] for r in rows}
    assert also["Business France:1"] == ["iAgora:77"]
    assert also["Business France:3"] == ["iAgora:78"]
    assert also["Business France:4"] == ["iAgora:79"]
    db.set_status("iAgora:77", "saved")
    assert db.get_offer("Business France:1")["status"] == "saved"
    assert db.get_offer("Business France:2")["status"] == "new"


def test_duree_devinee():
    from app.sources.base import guess_duration, looks_truncated
    assert guess_duration("V.I.E. - 12 months - Data Engineer", None) == 12
    assert guess_duration("Data engineer", "This VIE is for 18 months in Singapore") == 18
    assert guess_duration("Data engineer", "A 24-month VIE contract") == 24
    assert guess_duration("Data engineer", "Minimum 36 months of experience") is None
    assert guess_duration("Data engineer", "2 ans d'expérience, 24 mois minimum") is None
    assert looks_truncated("Vous rejoindrez l'équipe...") and not looks_truncated("Description complète.")


def test_sources_espacees():
    from app.runner import _due
    from datetime import datetime, timedelta, timezone
    fmt = lambda d: d.strftime("%Y-%m-%d %H:%M:%S")
    now = datetime.now(timezone.utc)
    assert _due({}, fmt(now))                                         # sans réglage : toujours
    assert _due({"every_hours": 24}, None)                            # jamais scannée
    assert not _due({"every_hours": 24}, fmt(now - timedelta(hours=2)))
    assert _due({"every_hours": 24}, fmt(now - timedelta(hours=25)))


# ── Phenom (Thales) et pages HTML des chambres de commerce ──
PHENOM_PAGE = """<script>phApp.ddo = {"eagerLoadRefineSearch":{"status":200,"hits":3,"totalHits":3,"data":{"jobs":[
 {"jobId":"R1","title":"VIE - Embedded Software Engineer - Singapore","city":"Singapore","country":"Singapore","postedDate":"2026-12-01T00:00:00","descriptionTeaser":"C++ on radar","category":"Software"},
 {"jobId":"R2","title":"Manager Cycle de Vie articles","city":"Cannes","country":"France"},
 {"jobId":"R3","title":"VIE - Bid Manager - Suisse H/F","city":"Cergy","country":"France"}]}}}; phApp.x = 1;</script>"""


def test_phenom(settings):
    from app.sources.phenom import PhenomSource

    def handler(req):
        return httpx.Response(200, text=PHENOM_PAGE)
    src = PhenomSource("Thales", {"url": "https://careers.example.com/global/en"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await src.fetch(c)
    offers = asyncio.run(run())
    assert [o["external_id"] for o in offers] == ["R1", "R3"]          # « Cycle de Vie » écarté
    sg = offers[0]
    assert sg["url"] == "https://careers.example.com/global/en/job/R1" and sg["published_at"] == "2026-12-01"
    assert score_offer(sg, settings.profile)[0] >= settings.instant_threshold


def test_html_pays_fixe():
    from app.sources.html import HtmlSource
    page = ('<ul><li><a href="/d.html?tx%5Boffer%5D=1">VIE Data Engineer (Permanent)</a></li>'
            '<li><a href="/d.html?tx%5Boffer%5D=2">Sales Manager (Permanent)</a></li></ul>')
    src = HtmlSource("CCI", {"url": "https://cci.example.com/jobs.html", "item_selector": "a[href*='offer%5D']",
                             "company": None, "country": "Vietnam"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=page))) as c:
            return await src.fetch(c)
    offers = asyncio.run(run())
    assert len(offers) == 1 and offers[0]["country"] == "Vietnam" and offers[0]["company"] is None


# ── Page de détail iAgora : durée, début, description complète ──
IAGORA_FULL = """<html><head><title>AI Specialist at Amundi - Tokyo | iAgora.com</title></head><body>
<table><tr><th class="spec" scope="row">Job starts:</th><td class="desc">Mar 2027</td></tr>
<tr><th class="spec" scope="row">Job duration:</th><td class="desc">24\u00a0months</td></tr></table>
<div id="jobdesc"><p><b>Job Description:</b></p><p>Automate finance reporting with Python. Build dashboards.</p></div>
</body></html>"""


def test_iagora_detail_duree_debut_description():
    from app.sources.iagora import parse_detail
    d = parse_detail(IAGORA_FULL)
    assert d == {"company": "Amundi", "description": "Automate finance reporting with Python. Build dashboards.",
                 "duration": 24, "start_date": "2027-03"}
    assert "duration" not in parse_detail(IAGORA_FULL.replace("24\u00a0months", "3 months"))   # pas plausible


def test_mois_de_debut_affiche():
    from app.main import short_date
    assert short_date("2027-03") == "mars 2027" and short_date("2026-12-01") == "01/12/26"


def test_offres_perimees_retirees(tmp_path):
    db = DB(str(tmp_path / "t.db"))
    from app.sources.base import Source
    src = Source("S", {})
    for i in ("vue", "ancienne"):
        db.upsert_offer(src.offer(i, title="VIE " + i), 50, [])
    with db.conn() as c:
        c.execute("UPDATE offers SET last_seen=datetime('now','-8 days') WHERE external_id='ancienne'")
    assert db.deactivate_stale(7) == ["S:ancienne"]
    with db.conn() as c:
        assert [r[0] for r in c.execute("SELECT external_id FROM offers WHERE active=1")] == ["vue"]


# ── Correctifs d'audit : scoring, Telegram, runs orphelins, scrapers ──
def test_audit_scoring_edge_cases(settings):
    p = settings.profile
    # APAC / Asia ne doit pas contourner l'exclusion Chine/Inde, y compris via le titre
    apac_shanghai = {"kind": "workday", "title": "VIE Software Engineer APAC - Shanghai", "city": None, "country": None}
    assert score_offer(apac_shanghai, p)[0] == 0
    assert zone_label(apac_shanghai, p) is None
    india_title = {"kind": "workday", "title": "VIE Software Engineer - India", "city": None, "country": None}
    assert score_offer(india_title, p)[0] == 0
    # Mais une offre générique APAC sans pays exclu reste classée en Asie du Sud-Est
    apac_only = {"kind": "workday", "title": "VIE Software Engineer APAC", "city": "Asia", "country": None}
    assert zone_label(apac_only, p) == "Asie du Sud-Est" and score_offer(apac_only, p)[0] >= settings.instant_threshold
    # C++ en minuscules dans la description est reconnu
    cpp = bf(bf_card(1, "SOFTWARE ENGINEER", excerpt="Développement en c++ et linux"))
    _, why = score_offer(cpp, p)
    assert any("C++" in w for w in why), why
    # « support » / « customer » isolés dans la description ne pénalisent plus un poste dev
    dev_desc = bf(bf_card(2, "SOFTWARE ENGINEER", country="AUSTRALIE", city="SYDNEY",
                          excerpt="Support the engineering team and meet customer needs."))
    dev_plain = bf(bf_card(3, "SOFTWARE ENGINEER", country="AUSTRALIE", city="SYDNEY",
                           excerpt="Build distributed systems."))
    assert score_offer(dev_desc, p)[0] == score_offer(dev_plain, p)[0]
    # Un vrai poste support reste pénalisé
    sup = bf(bf_card(4, "CUSTOMER SUPPORT ENGINEER", country="SINGAPOUR", city="SINGAPOUR"))
    dev_sg = bf(bf_card(5, "SOFTWARE ENGINEER", country="SINGAPOUR", city="SINGAPOUR"))
    assert score_offer(sup, p)[0] < score_offer(dev_sg, p)[0]


def test_telegram_escaping_network_errors_and_batch_limit(settings):
    from app.notify import Telegram, format_offer, safe_url
    assert safe_url("https://example.com/a") == "https://example.com/a"
    assert safe_url("javascript:alert(1)") is None

    # Échappement des attributs href (guillemets) et blocage javascript:
    html_msg = format_offer({
        "uid": "Business France:1", "title": "R&D <Engineer>", "score": 85, "company": "A&B",
        "city": "Tokyo", "country": "JAPAN", "duration": 12, "start_date": None, "candidates": None,
        "source": "Business France", "url": 'https://example.com/?a="1"&b=2',
    }, app_url="https://vie.example.test")
    assert "&lt;Engineer&gt;" in html_msg and "R&amp;D" in html_msg and "&quot;1&quot;" in html_msg
    assert "Business%20France%3A1" in html_msg

    # Erreur réseau attrapée proprement (ne lève pas d'exception)
    def broken_net(req: httpx.Request):
        raise httpx.ConnectError("network down", request=req)

    tg = Telegram("TOKEN", "42")
    tg.transport = httpx.MockTransport(broken_net)
    assert asyncio.run(tg.send("hello")) is False

    # send_instant : échappe R&D dans reason et ne marque notifiées que les 10 offres envoyées
    db = DB(settings.db_path)
    runner = Runner(settings, db)
    sent = []
    runner.tg.transport = httpx.MockTransport(
        lambda req: (sent.append(json.loads(req.content)["text"]), httpx.Response(200, json={"ok": True}))[1]
    )
    for i in range(12):
        o = bf(bf_card(100 + i, f"R&D SOFTWARE ENGINEER {i}"))
        o["zone"] = zone_label(o, settings.profile)
        db.upsert_offer(o, *score_offer(o, settings.profile))
    count = asyncio.run(runner.send_instant())
    assert count == 10 and len(sent) >= 1
    assert "R&amp;D" in "\n".join(sent)
    with db.conn() as c:
        notified = c.execute("SELECT COUNT(*) FROM offers WHERE notified_at IS NOT NULL").fetchone()[0]
    assert notified == 10


def test_cleanup_interrupted_runs(tmp_path):
    db = DB(tmp_path / "t.db")
    run_id = db.start_run("Business France")
    assert db.last_runs()[0]["ok"] is None
    assert db.cleanup_interrupted_runs() == 1
    row = db.last_runs()[0]
    assert row["id"] == run_id and row["ok"] == 0 and row["finished_at"] is not None
    assert "interrompu" in (row["error"] or "").lower()


def test_smartrecruiters_fetch_and_enrich(settings):
    from app.pay import country_key, is_country
    from app.sources.smartrecruiters import SmartRecruitersSource

    assert country_key("SG") == "SINGAPOUR" and country_key("AU") == "AUSTRALIE"
    assert not is_country("IT") and is_country("Japan")

    def handler(req: httpx.Request):
        if req.url.path.endswith("/postings"):
            return httpx.Response(200, json={
                "totalFound": 2,
                "content": [
                    {"id": "sr1", "name": "VIE Data Engineer", "company": {"name": "ACME"},
                     "location": {"city": "Changi", "country": "sg"}, "releasedDate": "2026-12-01T10:00:00Z"},
                    {"id": "sr2", "name": "Office Manager", "location": {"city": "Paris", "country": "fr"}},
                ],
            })
        return httpx.Response(200, json={
            "jobAd": {"sections": {"jobDescription": {"text": "<p>Build <b>ML</b> pipelines.</p>"}}},
        })

    src = SmartRecruitersSource("ACME", {"company_id": "ACME", "search": ["VIE"]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            offers = await src.fetch(c)
            await src.enrich(c, offers)
            return offers

    offers = asyncio.run(run())
    assert len(offers) == 1 and offers[0]["uid"] == "ACME:sr1" and offers[0]["country"] == "SINGAPORE"
    assert zone_label(offers[0], settings.profile) == "Singapour / Bangkok"
    assert score_offer(offers[0], settings.profile)[0] >= settings.instant_threshold
    assert offers[0]["description"] == "Build ML pipelines."


def test_societegenerale_greenhouse_and_workable(settings):
    from app.sources.societegenerale import SocieteGeneraleSource
    from app.sources.greenhouse import GreenhouseSource
    from app.sources.workable import WorkableSource

    sg_list = """<main class="items-list">
    <div data-offer-id="26000HK1" data-offer-bu-name="IT (Information Technology)" data-offer-term-entity="SG HK">
      <a href="https://careers.societegenerale.com/en/job-offers/vie-data-scientist-26000HK1-en">V.I.E. Data Scientist</a>
      <div class="tags"><span class="nobreak">Hong Kong, Hong Kong</span><span class="nobreak">International Volunteer Program</span></div>
    </div>
    <div data-offer-id="26000PERM" data-offer-bu-name="IT">
      <a href="https://careers.societegenerale.com/en/job-offers/dev-26000PERM-en">Senior Java Developer</a>
      <div class="tags"><span class="nobreak">Paris, France</span><span class="nobreak">Permanent contract</span></div>
    </div></main>"""
    sg_detail = """<html><head><script type="application/ld+json">
    {"@type":"JobPosting","datePosted":"2026-12-18","description":"<p>Python and <b>ML</b> models in HK.</p>"}
    </script></head><body></body></html>"""

    def sg_handler(req: httpx.Request):
        return httpx.Response(200, text=sg_detail if "26000HK1" in str(req.url) else sg_list)

    sg_src = SocieteGeneraleSource("Société Générale", {})
    sg_src.detail_pause = 0

    async def run_sg():
        async with httpx.AsyncClient(transport=httpx.MockTransport(sg_handler)) as c:
            offs = await sg_src.fetch(c)
            await sg_src.enrich(c, offs)
            return offs

    sg_offers = asyncio.run(run_sg())
    assert len(sg_offers) == 1 and sg_offers[0]["uid"] == "Société Générale:26000HK1"
    assert sg_offers[0]["country"] == "Hong Kong" and sg_offers[0]["published_at"] == "2026-12-18"
    assert "Python and ML models" in (sg_offers[0]["description"] or "")
    assert score_offer(sg_offers[0], settings.profile)[0] >= settings.instant_threshold

    # Greenhouse
    gh_payload = {"jobs": [
        {"id": 42, "title": "VIE Machine Learning Engineer", "location": {"name": "Tokyo, Japan"},
         "absolute_url": "https://job-boards.greenhouse.io/dataiku/jobs/42", "updated_at": "2026-12-15T10:00:00Z",
         "content": "<p>Build <b>AI</b> systems.</p>", "departments": [{"name": "R&D"}]},
        {"id": 43, "title": "Account Executive", "location": {"name": "Paris, France"},
         "absolute_url": "https://job-boards.greenhouse.io/dataiku/jobs/43"},
    ]}
    gh_src = GreenhouseSource("Dataiku", {"board": "dataiku"})

    async def run_gh():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=gh_payload))) as c:
            return await gh_src.fetch(c)

    gh_offers = asyncio.run(run_gh())
    assert len(gh_offers) == 1 and gh_offers[0]["country"] == "Japan" and gh_offers[0]["city"] == "Tokyo"
    assert score_offer(gh_offers[0], settings.profile)[0] >= settings.instant_threshold

    # Workable
    wk_payload = {"results": [
        {"shortcode": "ABC123", "title": "VIE Robotics Software Engineer", "published": "2026-12-10T00:00:00Z",
         "location": {"city": "Tokyo", "countryCode": "JP"}, "department": ["Robotics"]},
        {"shortcode": "DEF456", "title": "Warehouse Technician", "location": {"city": "Lille", "country": "France"}},
    ]}
    wk_src = WorkableSource("Exotec", {"account": "exotec"})

    async def run_wk():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=wk_payload))) as c:
            return await wk_src.fetch(c)

    wk_offers = asyncio.run(run_wk())
    assert len(wk_offers) == 1 and wk_offers[0]["country"] == "JAPAN"
    assert wk_offers[0]["url"] == "https://apply.workable.com/exotec/j/ABC123/"
    assert score_offer(wk_offers[0], settings.profile)[0] >= settings.instant_threshold


def test_iagora_no_retry_on_404_and_phenom_html_edge_cases():
    from app.sources.iagora import IagoraSource
    from app.sources.phenom import PhenomSource
    from app.sources.html import HtmlSource

    calls = 0

    def handler_404(req: httpx.Request):
        nonlocal calls
        calls += 1
        return httpx.Response(404, text="not found")

    async def run_404():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler_404)) as c:
            with pytest.raises(SourceError):
                await IagoraSource("iAgora", {})._get(c, "https://www.iagora.com/work/en/offer/x/1")

    asyncio.run(run_404())
    assert calls == 1  # aucun retry sur 404

    # Phenom ignore les entrées sans identifiant
    psrc = PhenomSource("Thales", {"url": "https://careers.example.com/global/en"})
    assert psrc.normalize({"title": "VIE Software Engineer"}) is None

    # HtmlSource ne fait pas de collision quand deux offres partagent le même fallback href
    page = '<ul><li class="job">VIE Data Engineer</li><li class="job">VIE Embedded Engineer</li></ul>'
    hsrc = HtmlSource("CCI", {"url": "https://cci.example.com/jobs.html", "item_selector": "li.job", "country": "Singapore"})

    async def run_html():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=page))) as c:
            return await hsrc.fetch(c)

    offers = asyncio.run(run_html())
    assert len(offers) == 2 and len({o["uid"] for o in offers}) == 2


# ── Généralisation : géographie mondiale, presets BDD, Telegram, rechargement à chaud ──
def test_worldwide_geography_and_presets(tmp_path):
    from app.pay import country_key, country_name, is_country
    from app.presets import build_config, seed_presets
    from app.sources.iagora import FLAGS

    assert country_key("BR") == "BRESIL" and country_name("BR") == "Brésil"
    assert country_key("AE") == "EMIRATS ARABES UNIS"
    assert country_key("US") == "ETATS-UNIS" and country_key("GB") == "ROYAUME-UNI"
    assert country_key("MA") == "MAROC" and not is_country("IT")
    assert country_name("KW") == "Koweït" and country_name("EE") == "Estonie" and country_name("RU") == "Russie"
    assert FLAGS.get("br") == "BRAZIL" and FLAGS.get("us") == "UNITED STATES" and FLAGS.get("de") == "GERMANY"
    # Chaque code ISO possède un vrai nom français affiché
    from app.pay import ISO_COUNTRIES, COUNTRY_NAMES
    for code in ISO_COUNTRIES:
        assert country_key(code) in COUNTRY_NAMES, f"{code} manque dans COUNTRY_NAMES"

    db = DB(tmp_path / "presets.db")
    # Un ancien preset intégré supprimé (ex. singapore_bangkok) doit être purgé au seed
    db.upsert_preset("singapore_bangkok", "region", "Singapour / Bangkok", "old", {}, sort_order=0, builtin=True)
    seed_presets(db)
    seed_presets(db)  # idempotent
    assert len(db.list_presets("domain")) >= 8
    regions = db.list_presets("region")
    assert len(regions) == 11
    assert any(r["id"] == "china_india" for r in regions)
    assert not any(r["id"] == "singapore_bangkok" for r in regions)
    from app.sources import build_source
    packs = db.list_presets("source_pack")
    assert len(packs) >= 7
    pack_ids = {p["id"] for p in packs}
    assert {"auto_industrie", "sante_conso"} <= pack_ids
    for p in packs:
        for src_cfg in p["data"]["sources"]:
            build_source(src_cfg)

    # Singapour et Bangkok sont inclus dans Asie du Sud-Est de façon générique + durée > 24 mois ou sans limite
    sea_cfg = build_config(db, domains=["tech_data_ia"], region_levels={"sea": "priority"},
                           duration_min=12, duration_max=36)
    assert sea_cfg["profile"]["duration_max"] == 36
    assert zone_label(bf(bf_card(20, "VIE DATA ENGINEER", country="SINGAPORE", city="Singapore")), sea_cfg["profile"]) == "Asie du Sud-Est"
    assert zone_label(bf(bf_card(21, "VIE DATA ENGINEER", country="THAILAND", city="Bangkok")), sea_cfg["profile"]) == "Asie du Sud-Est"
    unlim_cfg = build_config(db, domains=["tech_data_ia"], region_levels={"sea": "priority"},
                             duration_min=6, duration_max=None)
    assert unlim_cfg["profile"]["duration_max"] is None

    # Profil Finance / Audit en Europe de l'Ouest & Amérique du Nord
    fin_cfg = build_config(
        db,
        domains=["finance_audit"],
        region_levels={"west_europe": "priority", "north_america": "wanted"},
        extra_keywords=["M&A"],
        avoid_keywords=["retail"],
        priority_cities=["Singapour", "Londres"],
        excluded_countries=["Russie"],
        worldwide=False,
        alert_mode="balanced",
        source_packs=["core", "banque_finance"],
    )
    prof = fin_cfg["profile"]
    fin_london = bf(bf_card(1, "VIE FINANCIAL ANALYST M&A", country="UK", city="London"))
    fin_us = bf(bf_card(11, "VIE FINANCIAL ANALYST", country="US", city="Denver"))
    fin_ru = bf(bf_card(12, "VIE FINANCIAL ANALYST", country="Russia", city="Moscow"))
    dev_london = bf(bf_card(2, "VIE SOFTWARE ENGINEER PYTHON", country="ROYAUME-UNI", city="LONDRES"))
    fin_sg = bf(bf_card(3, "VIE FINANCIAL CONTROLLER", country="SINGAPORE", city="Singapore"))
    fin_jp = bf(bf_card(13, "VIE FINANCIAL CONTROLLER", country="JAPAN", city="Tokyo"))
    assert score_offer(fin_london, prof)[0] >= 70 and zone_label(fin_london, prof) == "Villes prioritaires"
    assert score_offer(fin_us, prof)[0] >= 70 and zone_label(fin_us, prof) == "Amérique du Nord"
    assert score_offer(fin_ru, prof)[0] == 0              # Russie exclut Russia
    assert score_offer(fin_sg, prof)[0] >= 70             # Singapour (ville prioritaire) matche Singapore
    assert score_offer(dev_london, prof)[0] < 50          # hors métier finance
    assert score_offer(fin_jp, prof)[0] == 0              # hors destinations choisies
    src_names = {s["name"] for s in fin_cfg["sources"]}
    assert {"Business France", "iAgora", "Société Générale", "Coface"} <= src_names
    assert "CCI France Singapour" not in src_names

    # Profil Marketing monde entier (aucun pays exclu, alertes instantanées actives hors zones)
    mkt_cfg = build_config(
        db,
        domains=["marketing_product"],
        region_levels={},
        worldwide=True,
        alert_mode="large",
        source_packs=["core"],
    )
    assert mkt_cfg["alerts"]["only_destinations"] is False
    mkt_br = bf(bf_card(4, "VIE BRAND MANAGER DIGITAL MARKETING", country="BRESIL", city="SAO PAULO"))
    assert score_offer(mkt_br, mkt_cfg["profile"])[0] >= 60

    # Mode « sans filtre métier » (0 domaine) : note +30 tous métiers → dépasse les seuils d'alerte
    any_cfg = build_config(db, domains=[], region_levels={"west_europe": "priority"}, worldwide=True)
    assert score_offer(bf(bf_card(5, "VIE CHARGE DE MISSION", country="ALLEMAGNE", city="BERLIN")), any_cfg["profile"])[0] >= 80
    assert score_offer(bf(bf_card(6, "VIE CHARGE DE MISSION", country="JAPON", city="TOKYO")), any_cfg["profile"])[0] >= 60

    # Fusion multi-domaines : conflits préfixe + accents résolus proprement
    combo = build_config(db, domains=["tech_data_ia", "conseil_projet"], region_levels={"west_europe": "priority"})
    assert combo["profile"]["keywords"].get("consulting", 0) >= 0
    combo2 = build_config(db, domains=["finance_audit", "conseil_projet"], extra_keywords=["developpeur"],
                          region_levels={"west_europe": "priority"})
    assert "comptab" not in combo2["profile"]["keywords"]
    assert "développeur" not in combo2["profile"]["keywords"]

    # Sous-catégories métier : chaque domaine intégré possède ses sous-catégories et le ciblage fin fonctionne
    from app.presets import default_ui_selection
    doms = db.list_presets("domain")
    assert all(len(d["data"].get("subcategories") or []) >= 3 for d in doms)

    sub_cfg = build_config(
        db,
        domains=[],
        sub_domains=["tech_ia_data"],
        region_levels={"west_europe": "priority"},
    )
    assert sub_cfg["ui_selection"]["domains"] == ["tech_data_ia"]
    assert sub_cfg["ui_selection"]["sub_domains"] == ["tech_ia_data"]
    ml_offer = bf(bf_card(30, "VIE DATA SCIENTIST MACHINE LEARNING", country="UK", city="London"))
    cyber_offer = bf(bf_card(31, "VIE CYBERSECURITY SOC ENGINEER", country="UK", city="London"))
    emb_offer = bf(bf_card(32, "VIE EMBEDDED FIRMWARE ENGINEER", country="UK", city="London"))
    assert score_offer(ml_offer, sub_cfg["profile"])[0] >= 70
    assert score_offer(cyber_offer, sub_cfg["profile"])[0] < 50
    assert score_offer(emb_offer, sub_cfg["profile"])[0] < 50

    # Migration douce d'une ancienne ui_selection (domaines sans clé sub_domains)
    legacy_sel = default_ui_selection({"ui_selection": {"domains": ["finance_audit"], "region_levels": {}}})
    assert set(legacy_sel["sub_domains"]) == {
        "fin_corp_ma", "fin_controlling", "fin_audit_compta", "fin_markets_quant", "fin_risk_treasury",
    }



def test_detect_chat_ids_and_hot_reload(tmp_path):
    from app.config import load_settings, parse_digest_time, validate_config
    from app.notify import detect_chat_ids, safe_scrape_url
    from app.presets import build_config, seed_presets
    from app.sources import build_source

    updates = {
        "ok": True,
        "result": [
            {"message": {"chat": {"id": 999001, "first_name": "Camille", "username": "camille_vie"}}},
            {"message": {"chat": {"id": 999001, "first_name": "Camille", "username": "camille_vie"}}},
            {"message": {"chat": {"id": 999002, "title": "Groupe VIE"}}},
        ],
    }
    chats = asyncio.run(detect_chat_ids(
        "123:ABC",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=updates)),
    ))
    assert chats == [
        {"id": "999001", "name": "camille_vie"},
        {"id": "999002", "name": "Groupe VIE"},
    ]

    # Erreurs explicites & blocage injection de méthode Telegram
    with pytest.raises(ValueError, match="Format"):
        asyncio.run(detect_chat_ids("123:ABC/deleteWebhook#"))
    with pytest.raises(ValueError, match="invalide"):
        asyncio.run(detect_chat_ids("123:ABC", transport=httpx.MockTransport(lambda req: httpx.Response(401))))
    with pytest.raises(ValueError, match="joindre"):
        def fail_net(req):
            raise httpx.ConnectError("down", request=req)
        asyncio.run(detect_chat_ids("123:ABC", transport=httpx.MockTransport(fail_net)))

    # Sécurité SSRF, Workday host spoofing et traversée de chemin ATS
    assert safe_scrape_url("http://127.0.0.1:8000/reglages") is None
    assert safe_scrape_url("http://169.254.169.254/latest/meta-data/") is None
    assert safe_scrape_url("https://localhost/jobs") is None
    assert safe_scrape_url("https://careers.example.com/jobs") == "https://careers.example.com/jobs"
    for bad_src in [
        {"name": "W1", "type": "workday", "url": "https://myworkdayjobs.com.evil.com/Careers"},
        {"name": "W2", "type": "workday", "url": "https://myworkdayjobs.com@127.0.0.1/Careers"},
        {"name": "S1", "type": "smartrecruiters", "company_id": "../../evil?x=1"},
        {"name": "G1", "type": "greenhouse", "board": "../../../etc"},
        {"name": "K1", "type": "workable", "account": "a/b"},
        {"name": "H1", "type": "html", "url": "https://example.com/jobs", "item_selector": "div[unclosed"},
    ]:
        with pytest.raises(SourceError):
            build_source(bad_src)

    # Validation stricte de digest_time (incl. sexagésimal YAML 1.1) et validate_config
    assert parse_digest_time("08:30") == (8, 30)
    assert parse_digest_time(510) == (8, 30)
    assert parse_digest_time("99:99") is None
    cfg_ok, err = validate_config({"digest_time": 510, "profile": {}, "sources": [{"name": "BF", "type": "businessfrance"}]})
    assert err is None and cfg_ok["digest_time"] == "08:30"
    for bad_cfg in [
        {"digest_time": "99:99", "profile": {}, "sources": []},
        {"profile": {}, "sources": [{"type": "html"}]},
        {"profile": {}, "sources": ["bad"]},
        {"profile": {"keywords": {"python": "high"}}, "sources": []},
        {"profile": {"destinations": [{}]}, "sources": []},
    ]:
        assert validate_config(bad_cfg)[1] is not None

    # Rechargement à chaud des scrapers, de Telegram, du mode monde entier et des scores depuis SQLite
    s = load_settings()
    s.db_path = tmp_path / "reload.db"
    db = DB(s.db_path)
    seed_presets(db)
    runner = Runner(s, db)
    o = bf(bf_card(10, "VIE FINANCIAL CONTROLLER", country="ALLEMAGNE", city="FRANCFORT"))
    db.upsert_offer(o, *score_offer(o, s.profile))
    assert db.get_offer(o["uid"])["score"] == 0           # exclu dans le profil Asie/Tech par défaut

    new_cfg = build_config(
        db,
        domains=["finance_audit"],
        region_levels={"west_europe": "priority"},
        worldwide=True,
        source_packs=["core"],
        custom_sources=[{"name": "Datadog", "type": "greenhouse", "board": "datadog", "enabled": True}],
    )
    db.set_setting("config", new_cfg)
    db.set_setting("telegram", {"token": "555:NEW", "chat_id": "999001", "public_url": "https://vie.test"})
    changed = runner.reload_config()
    assert changed == 1
    assert s.worldwide is True and s.alert_zones_only is False
    assert db.get_offer(o["uid"])["score"] >= 70
    assert runner.tg.token == "555:NEW" and runner.tg.chat_id == "999001"
    assert any(src["name"] == "Datadog" for src in s.sources)
    # En mode monde entier, les offres hors zones prioritaires sont aussi éligibles aux alertes/backfill/pays
    o_jp = bf(bf_card(11, "VIE FINANCIAL ANALYST", country="JAPAN", city="TOKYO", excerpt="Court..."))
    db.upsert_offer(o_jp, *score_offer(o_jp, s.profile))
    assert any(r["uid"] == o_jp["uid"] for r in db.pending_instant(60, s.alert_zones_only))
    assert any(r["uid"] == o_jp["uid"] for r in db.missing_details("Business France", 10, all_zones=s.worldwide))
    assert "JAPON" in db.destination_countries(all_zones=s.worldwide)


