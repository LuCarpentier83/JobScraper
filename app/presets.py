"""Presets intégrés (métiers, régions, packs de sources), stockés en SQLite.

Permet à n'importe quel utilisateur de configurer sa veille VIE depuis l'interface web
(/setup et /reglages) sans éditer config.yaml à la main, puis de charger dynamiquement
les scrapers correspondants.
"""
from __future__ import annotations

import copy
import re
from typing import Any

ALERT_MODES: dict[str, dict[str, Any]] = {
    "large": {
        "label": "Large (alerte ≥ 55, résumé ≥ 45)",
        "instant_threshold": 55,
        "digest_min_score": 45,
    },
    "balanced": {
        "label": "Équilibré (alerte ≥ 60, résumé ≥ 50)",
        "instant_threshold": 60,
        "digest_min_score": 50,
    },
    "strict": {
        "label": "Sélectif (alerte ≥ 75, résumé ≥ 60)",
        "instant_threshold": 75,
        "digest_min_score": 60,
    },
}

BUILTIN_DOMAINS: list[dict[str, Any]] = [
    {
        "id": "tech_data_ia",
        "name": "Tech, Logiciel, IA, Data & Embarqué",
        "description": "Développement logiciel, embarqué, firmware, robotique, data science/engineering, IA, cloud, cybersécurité",
        "domain_keywords": [
            "software", "logiciel", "développeur", "developer", "full stack", "fullstack",
            "backend", "back-end", "frontend", "front-end", "embedded", "embarqué", "firmware",
            "machine learning", "deep learning", "computer vision", "data scientist",
            "data science", "data engineer", "data engineering", "data analyst", "MLOps",
            "robotics", "robotique", "AI", "IA", "artificial intelligence", "intelligence artificielle",
            "systems engineer", "ingénieur système", "python", "automation", "automatisme",
            "cloud", "devops", "cybersecurity", "cybersécurité",
        ],
        "keywords": {
            "embedded": 10, "embarqué": 10, "firmware": 10, "machine learning": 10,
            "deep learning": 10, "computer vision": 10, "intelligence artificielle": 10,
            "artificial intelligence": 10, "IA": 10, "AI": 10, "LLM": 10,
            "software": 10, "logiciel": 10, "développeur": 10, "developer": 10,
            "data scientist": 10, "data engineer": 10, "data analyst": 10, "robot": 10,
            "C++": 8, "Rust": 8, "python": 6, "linux": 6, "R&D": 5, "automation": 8,
            "automatisme": 8, "cloud": 6, "devops": 6, "digital": 5,
        },
        "avoid_keywords": {
            "commercial": -15, "sales": -15, "marketing": -15, "comptab": -25,
            "recrutement": -25, "helpdesk": -15, "ERP": -15, "SAP": -15,
            "customer support": -12, "support technique": -12,
        },
    },
    {
        "id": "finance_audit",
        "name": "Finance, Audit, Contrôle de gestion & Marchés",
        "description": "Finance d'entreprise, M&A, audit, contrôle de gestion, marchés financiers, risques, trésorerie, quant",
        "domain_keywords": [
            "finance", "financial", "financier", "contrôleur de gestion", "controleur de gestion",
            "controlling", "controller", "audit", "auditeur", "M&A", "corporate finance",
            "analyste financier", "financial analyst", "risk", "risques", "treasury", "trésorerie",
            "trading", "trader", "quant", "quantitative", "credit analyst", "investment",
            "asset management", "comptable", "accounting", "FP&A", "structured finance",
            "actuaire", "actuarial", "ALM", "consolidation", "banking",
        ],
        "keywords": {
            "finance": 10, "financial": 10, "controlling": 10, "contrôle de gestion": 10,
            "audit": 10, "M&A": 10, "risk": 8, "treasury": 8, "trésorerie": 8,
            "trading": 8, "quant": 10, "investment": 8, "FP&A": 10, "corporate finance": 10,
            "structured finance": 10, "IFRS": 6, "bloomberg": 6, "VBA": 5, "python": 5,
        },
        "avoid_keywords": {
            "marketing": -15, "recrutement": -20, "helpdesk": -15, "développeur": -10,
        },
    },
    {
        "id": "business_sales",
        "name": "Business Dev, Commerce & Ventes",
        "description": "Business development, ingénieur d'affaires, account management, export, ventes B2B, partenariats",
        "domain_keywords": [
            "business developer", "business development", "sales", "commercial", "account manager",
            "key account", "export", "ingénieur d'affaires", "ingenieur d'affaires", "avant-vente",
            "presales", "pre-sales", "partnerships", "partenariats", "growth", "retail",
            "trade", "area manager", "responsable commercial", "chargé d'affaires",
            "client advisor", "customer success",
        ],
        "keywords": {
            "business development": 10, "business developer": 10, "sales": 10, "commercial": 10,
            "account manager": 10, "export": 8, "ingénieur d'affaires": 10, "partnerships": 8,
            "B2B": 6, "CRM": 5, "salesforce": 5, "négociation": 6, "prospection": 6,
        },
        "avoid_keywords": {
            "comptab": -20, "développeur": -15, "firmware": -20, "juriste": -15,
        },
    },
    {
        "id": "marketing_product",
        "name": "Marketing, Produit, Digital & Communication",
        "description": "Chef de produit, product manager, brand/trade marketing, CRM, e-commerce, communication, UX",
        "domain_keywords": [
            "marketing", "product manager", "product owner", "chef de produit", "brand manager",
            "chef de marque", "digital", "CRM", "e-commerce", "ecommerce", "communication",
            "content", "social media", "UX", "UI", "merchandising", "category manager",
            "growth marketing", "acquisition", "events", "événementiel", "PR",
        ],
        "keywords": {
            "marketing": 10, "product manager": 10, "chef de produit": 10, "brand": 8,
            "digital": 8, "e-commerce": 8, "CRM": 8, "communication": 8, "merchandising": 8,
            "social media": 6, "SEO": 6, "UX": 6, "luxe": 5, "luxury": 5,
        },
        "avoid_keywords": {
            "comptab": -20, "audit": -15, "firmware": -20, "maintenance": -15,
        },
    },
    {
        "id": "industrie_inge",
        "name": "Ingénierie industrielle, Mécanique, Énergie & R&D",
        "description": "Mécanique, procédés, énergie/renouvelables, BTP/génie civil, aéronautique, chimie, qualité, électronique",
        "domain_keywords": [
            "mechanical", "mécanique", "industrial engineer", "ingénieur industriel",
            "production", "manufacturing", "process", "procédés", "energy", "énergie",
            "renewable", "renouvelable", "civil engineer", "génie civil", "BTP", "construction",
            "chemical", "chimie", "electrical", "électrique", "electronics", "électronique",
            "aerospace", "aéronautique", "R&D", "qualité", "quality", "méthodes", "maintenance",
            "HSE", "environnement", "environment", "sustainability", "ESG", "FPGA", "hardware",
        ],
        "keywords": {
            "mechanical": 10, "mécanique": 10, "energy": 10, "énergie": 10, "renewable": 10,
            "manufacturing": 8, "production": 8, "process": 8, "civil": 8, "construction": 8,
            "aerospace": 10, "aéronautique": 10, "R&D": 8, "electronics": 8, "électronique": 8,
            "sustainability": 6, "CAD": 6, "CATIA": 6, "SolidWorks": 6,
        },
        "avoid_keywords": {
            "comptab": -20, "marketing": -15, "recrutement": -20, "social media": -20,
        },
    },
    {
        "id": "supply_achats",
        "name": "Supply Chain, Achats & Logistique",
        "description": "Supply chain, achats/procurement, logistique internationale, transport, S&OP, opérations",
        "domain_keywords": [
            "supply chain", "logistique", "logistics", "achats", "acheteur", "buyer",
            "procurement", "purchasing", "sourcing", "transport", "operations", "opérations",
            "planning", "planification", "demand planner", "S&OP", "inventory", "import",
            "export", "flux", "warehouse", "entrepôt", "freight",
        ],
        "keywords": {
            "supply chain": 10, "logistique": 10, "logistics": 10, "procurement": 10,
            "achats": 10, "buyer": 10, "sourcing": 8, "operations": 8, "S&OP": 10,
            "demand planner": 10, "SAP": 6, "ERP": 6, "lean": 6,
        },
        "avoid_keywords": {
            "développeur": -15, "social media": -20, "juriste": -15, "recrutement": -20,
        },
    },
    {
        "id": "conseil_projet",
        "name": "Conseil, Stratégie & Gestion de projet",
        "description": "Conseil en management/stratégie, chef de projet, PMO, transformation, business analyst",
        "domain_keywords": [
            "consultant", "consulting", "conseil", "project manager", "chef de projet",
            "PMO", "strategy", "stratégie", "transformation", "business analyst",
            "organization", "organisation", "chief of staff", "program manager",
            "operations manager", "change management",
        ],
        "keywords": {
            "consultant": 10, "consulting": 10, "strategy": 10, "stratégie": 10,
            "project manager": 10, "chef de projet": 10, "PMO": 10, "transformation": 8,
            "business analyst": 8, "chief of staff": 10,
        },
        "avoid_keywords": {
            "helpdesk": -15, "maintenance": -15, "comptab": -15,
        },
    },
    {
        "id": "rh_juridique",
        "name": "RH, Juridique & Compliance",
        "description": "Ressources humaines, talent acquisition, droit des affaires, contract management, conformité",
        "domain_keywords": [
            "RH", "HR", "human resources", "ressources humaines", "recrutement",
            "talent acquisition", "people", "legal", "juriste", "juridique",
            "compliance", "conformité", "contract manager", "paralegal", "regulatory",
            "counsel", "C&B", "compensation",
        ],
        "keywords": {
            "HR": 10, "RH": 10, "human resources": 10, "ressources humaines": 10,
            "talent acquisition": 10, "legal": 10, "juriste": 10, "compliance": 10,
            "contract manager": 10, "regulatory": 8,
        },
        "avoid_keywords": {
            "développeur": -15, "embedded": -20, "maintenance": -15,
        },
    },
]

BUILTIN_REGIONS: list[dict[str, Any]] = [
    {
        "id": "west_europe",
        "name": "Europe de l'Ouest",
        "short": "Europe Ouest",
        "description": "Royaume-Uni, Allemagne, Belgique, Pays-Bas, Suisse, Luxembourg, Irlande, Autriche",
        "cities": ["London", "Londres", "Berlin", "Munich", "Frankfurt", "Hamburg", "Brussels", "Bruxelles",
                   "Amsterdam", "Zurich", "Geneva", "Genève", "Luxembourg", "Dublin", "Vienna", "Vienne"],
        "countries": ["Royaume-Uni", "United Kingdom", "Allemagne", "Germany", "Belgique", "Belgium",
                      "Pays-Bas", "Netherlands", "Suisse", "Switzerland", "Luxembourg", "Irlande", "Ireland",
                      "Autriche", "Austria"],
    },
    {
        "id": "north_south_europe",
        "name": "Europe du Nord & du Sud",
        "short": "Europe N/S",
        "description": "Espagne, Italie, Portugal, Suède, Danemark, Norvège, Finlande, Grèce",
        "cities": ["Madrid", "Barcelona", "Barcelone", "Milan", "Milano", "Rome", "Lisbon", "Lisbonne",
                   "Stockholm", "Copenhagen", "Copenhague", "Oslo", "Helsinki", "Athens", "Athènes"],
        "countries": ["Espagne", "Spain", "Italie", "Italy", "Portugal", "Suede", "Sweden",
                      "Danemark", "Denmark", "Norvege", "Norway", "Finlande", "Finland", "Grece", "Greece"],
    },
    {
        "id": "central_east_europe",
        "name": "Europe Centrale & de l'Est",
        "short": "Europe Est",
        "description": "Pologne, République tchèque, Roumanie, Hongrie, Slovaquie, Croatie…",
        "cities": ["Warsaw", "Varsovie", "Prague", "Bucharest", "Bucuresti", "Budapest", "Bratislava"],
        "countries": ["Pologne", "Poland", "Republique Tcheque", "Czech Republic", "Czechia",
                      "Roumanie", "Romania", "Hongrie", "Hungary", "Slovaquie", "Slovakia",
                      "Croatie", "Croatia", "Bulgarie", "Bulgaria"],
    },
    {
        "id": "north_america",
        "name": "Amérique du Nord",
        "short": "USA · Canada",
        "description": "États-Unis et Canada",
        "cities": ["New York", "San Francisco", "Boston", "Chicago", "Austin", "Seattle", "Los Angeles",
                   "Miami", "Houston", "Montreal", "Montréal", "Toronto", "Vancouver"],
        "countries": ["Etats-Unis", "United States", "USA", "Canada"],
    },
    {
        "id": "latam",
        "name": "Amérique latine",
        "short": "Am. latine",
        "description": "Mexique, Brésil, Chili, Colombie, Argentine, Pérou…",
        "cities": ["Mexico", "Sao Paulo", "Rio de Janeiro", "Santiago", "Bogota", "Buenos Aires", "Lima"],
        "countries": ["Mexique", "Mexico", "Bresil", "Brazil", "Chili", "Chile", "Colombie", "Colombia",
                      "Argentine", "Argentina", "Perou", "Peru", "Costa Rica"],
    },
    {
        "id": "east_asia",
        "name": "Asie de l'Est",
        "short": "Asie de l'Est",
        "description": "Japon, Corée du Sud, Taïwan, Hong Kong",
        "cities": ["Tokyo", "Osaka", "Seoul", "Séoul", "Taipei", "Hsinchu"],
        "countries": ["Japon", "Japan", "Coree du Sud", "South Korea", "Korea", "Taiwan", "Hong Kong", "Hong-Kong"],
    },
    {
        "id": "sea",
        "name": "Asie du Sud-Est",
        "short": "Asie du Sud-Est",
        "description": "Singapour, Thaïlande, Vietnam, Malaisie, Indonésie, Philippines, Cambodge, Laos…",
        "cities": ["Singapore", "Singapour", "Bangkok", "Kuala Lumpur", "Jakarta", "Manila", "Manille",
                   "Ho Chi Minh", "Hanoi", "Phnom Penh"],
        "countries": [
            "Singapour", "Singapore", "Thailande", "Thailand", "Vietnam", "Viet Nam", "Malaisie", "Malaysia",
            "Indonesie", "Indonesia", "Philippines", "Cambodge", "Cambodia", "Laos",
            "Birmanie", "Myanmar", "Brunei", "Asia", "Asie", "APAC",
        ],
    },
    {
        "id": "china_india",
        "name": "Chine & Inde",
        "short": "Chine · Inde",
        "description": "Chine continentale et Inde",
        "cities": ["Shanghai", "Beijing", "Pékin", "Shenzhen", "Guangzhou", "Bangalore", "Bengaluru", "Mumbai", "New Delhi", "Pune"],
        "countries": ["Chine", "China", "Inde", "India"],
    },
    {
        "id": "oceania",
        "name": "Océanie",
        "short": "Australie · NZ",
        "description": "Australie et Nouvelle-Zélande",
        "cities": ["Sydney", "Melbourne", "Brisbane", "Perth", "Adelaide", "Auckland", "Wellington"],
        "countries": ["Australie", "Australia", "Nouvelle-Zelande", "New Zealand"],
    },
    {
        "id": "middle_east",
        "name": "Moyen-Orient",
        "short": "Moyen-Orient",
        "description": "Émirats arabes unis (Dubaï, Abou Dabi), Arabie saoudite, Qatar, Israël…",
        "cities": ["Dubai", "Dubaï", "Abu Dhabi", "Riyadh", "Riyad", "Doha", "Tel Aviv"],
        "countries": ["Emirats Arabes Unis", "United Arab Emirates", "UAE", "Arabie Saoudite", "Saudi Arabia",
                      "Qatar", "Israel", "Bahrein", "Bahrain", "Oman", "Jordanie", "Jordan", "Koweit", "Kuwait"],
    },
    {
        "id": "africa",
        "name": "Afrique",
        "short": "Afrique",
        "description": "Maroc, Tunisie, Afrique du Sud, Sénégal, Côte d'Ivoire, Kenya, Maurice…",
        "cities": ["Casablanca", "Rabat", "Tunis", "Johannesburg", "Cape Town", "Dakar", "Abidjan", "Nairobi", "Cairo"],
        "countries": ["Maroc", "Morocco", "Tunisie", "Tunisia", "Afrique du Sud", "South Africa",
                      "Senegal", "Cote d'Ivoire", "Ivory Coast", "Kenya", "Egypte", "Egypt",
                      "Ile Maurice", "Mauritius", "Cameroun", "Cameroon", "Nigeria"],
    },
]

BUILTIN_SOURCE_PACKS: list[dict[str, Any]] = [
    {
        "id": "core",
        "name": "Portails VIE généralistes (recommandé)",
        "description": "Business France (officiel) et iAgora — couvrent tous les métiers et tous les pays",
        "default_enabled": True,
        "sources": [
            {"name": "Business France", "type": "businessfrance", "enabled": True},
            {"name": "iAgora", "type": "iagora", "enabled": True},
        ],
    },
    {
        "id": "banque_finance",
        "name": "Banque & Assurance",
        "description": "Société Générale, Coface",
        "default_enabled": False,
        "sources": [
            {"name": "Société Générale", "type": "societegenerale", "enabled": True},
            {"name": "Coface", "type": "smartrecruiters", "enabled": True, "company_id": "Coface"},
        ],
    },
    {
        "id": "industrie_energie",
        "name": "Industrie, Aéro, Énergie & Infrastructures",
        "description": "Thales, Airbus, Air Liquide, Veolia, Egis",
        "default_enabled": False,
        "sources": [
            {"name": "Thales", "type": "phenom", "enabled": True, "url": "https://careers.thalesgroup.com/global/en"},
            {"name": "Airbus", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://ag.wd3.myworkdayjobs.com/Airbus"},
            {"name": "Air Liquide", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://airliquidehr.wd3.myworkdayjobs.com/AirLiquideExternalCareer"},
            {"name": "Veolia", "type": "smartrecruiters", "enabled": True, "company_id": "Veolia"},
            {"name": "Egis", "type": "smartrecruiters", "enabled": True, "company_id": "EgisGroup"},
        ],
    },
    {
        "id": "tech_scaleups",
        "name": "Tech, ESN, Software & Deep-Tech",
        "description": "ALTEN, Sopra Steria, Amadeus, Ubisoft, Eurofins, VusionGroup, Dataiku, Mirakl, Algolia, Shift Technology, Exotec, Pasqal",
        "default_enabled": False,
        "sources": [
            {"name": "ALTEN", "type": "smartrecruiters", "enabled": True, "company_id": "ALTEN"},
            {"name": "Sopra Steria", "type": "smartrecruiters", "enabled": True, "company_id": "SopraSteria1"},
            {"name": "Amadeus", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://amadeus.wd502.myworkdayjobs.com/jobs"},
            {"name": "Ubisoft", "type": "smartrecruiters", "enabled": True, "company_id": "Ubisoft2"},
            {"name": "Eurofins", "type": "smartrecruiters", "enabled": True, "company_id": "Eurofins"},
            {"name": "VusionGroup", "type": "smartrecruiters", "enabled": True, "company_id": "VusionGroupSA"},
            {"name": "Dataiku", "type": "greenhouse", "enabled": True, "board": "dataiku"},
            {"name": "Mirakl", "type": "greenhouse", "enabled": True, "board": "mirakl"},
            {"name": "Algolia", "type": "greenhouse", "enabled": True, "board": "algolia"},
            {"name": "Shift Technology", "type": "greenhouse", "enabled": True, "board": "shifttechnology"},
            {"name": "Exotec", "type": "workable", "enabled": True, "account": "exotec"},
            {"name": "Pasqal", "type": "html", "enabled": True, "url": "https://careers.pasqal.com/jobs",
             "item_selector": "a[href*='/jobs/']", "company": "Pasqal"},
        ],
    },
    {
        "id": "cci_apac",
        "name": "Chambres de commerce françaises (Asie-Pacifique)",
        "description": "CCI Singapour, Thaïlande, Vietnam, Corée du Sud, Australie, Nouvelle-Zélande",
        "default_enabled": False,
        "sources": [
            {"name": "CCI France Singapour", "type": "html", "enabled": True,
             "url": "https://www.fccsingapore.com/recruitment/candidate/job-offers.html",
             "item_selector": "a[href*='offer%5D']", "company": None, "country": "Singapore"},
            {"name": "CCI France Thaïlande", "type": "html", "enabled": True,
             "url": "https://www.francothaicc.com/emploi/offres-demploi.html",
             "item_selector": "a[href*='offer%5D']", "company": None, "country": "Thailand"},
            {"name": "CCI France Vietnam", "type": "html", "enabled": True,
             "url": "https://www.ccifv.org/emploi/offres-demploi.html",
             "item_selector": "a[href*='offer%5D']", "company": None, "country": "Vietnam"},
            {"name": "CCI France Corée", "type": "html", "enabled": True,
             "url": "https://www.fkcci.com/en/emploi/offres-demploi.html",
             "item_selector": "main div.caption", "title_selector": "h2.title", "link_selector": "a",
             "company": None, "country": "South Korea"},
            {"name": "CCI France Australie", "type": "html", "enabled": True,
             "url": "https://www.facci.com.au/recruitment/im-a-candidate.html",
             "item_selector": "a[href*='offer%5D']", "company": None, "country": "Australia"},
            {"name": "CCI France Nouvelle-Zélande", "type": "html", "enabled": True,
             "url": "https://www.fnzcci.org.nz/careers/candidates-job-opportunities.html",
             "item_selector": "a[href*='offer%5D']", "company": None, "country": "New Zealand"},
        ],
    },
]


def parse_csv_list(text: str | None) -> list[str]:
    """Découpe une saisie utilisateur (virgules, points-virgules ou retours à la ligne) en liste propre."""
    if not text:
        return []
    parts = [p.strip() for p in re.split(r"[,;\n]+", text)]
    return list(dict.fromkeys(p for p in parts if p))


def seed_presets(db: Any) -> None:
    """Enregistre/met à jour tous les presets intégrés dans SQLite en une seule transaction."""
    rows: list[tuple[str, str, str, str, dict[str, Any], int, bool]] = []
    for idx, d in enumerate(BUILTIN_DOMAINS):
        rows.append((d["id"], "domain", d["name"], d["description"],
                     {k: d[k] for k in ("domain_keywords", "keywords", "avoid_keywords")}, idx, True))
    for idx, r in enumerate(BUILTIN_REGIONS):
        rows.append((r["id"], "region", r["name"], r["description"],
                     {"short": r["short"], "cities": r["cities"], "countries": r["countries"]}, idx, True))
    for idx, p in enumerate(BUILTIN_SOURCE_PACKS):
        rows.append((p["id"], "source_pack", p["name"], p["description"],
                     {"default_enabled": p["default_enabled"], "sources": p["sources"]}, idx, True))
    db.upsert_presets(rows, prune_builtin=True)


def _conflicts_with_positive(avoid_kw: str, positive_folded: set[str]) -> bool:
    """Vérifie si un mot à éviter entre en conflit avec un mot positif (sans accents, préfixe inclus)."""
    from .scoring import _fold
    fa = _fold(avoid_kw).strip()
    if not fa:
        return False
    return any(p == fa or p.startswith(fa) or fa.startswith(p) for p in positive_folded)


def build_config(
    db: Any,
    *,
    domains: list[str],
    region_levels: dict[str, str],
    extra_keywords: list[str] | None = None,
    avoid_keywords: list[str] | None = None,
    priority_cities: list[str] | None = None,
    excluded_countries: list[str] | None = None,
    worldwide: bool = False,
    duration_min: int | None = 12,
    duration_max: int | None = 24,
    alert_mode: str = "balanced",
    source_packs: list[str] | None = None,
    custom_sources: list[dict[str, Any]] | None = None,
    scan_interval_minutes: int = 30,
    digest_time: str = "08:00",
    stale_days: int = 7,
    preserve_cities_excluded: list[str] | None = None,
    preserve_companies: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Assemble une configuration complète depuis les presets stockés en BDD + choix libres."""
    from .config import parse_digest_time
    from .scoring import _fold

    domain_map = {p["id"]: p for p in db.list_presets("domain")}
    region_map = {p["id"]: p for p in db.list_presets("region")}
    pack_map = {p["id"]: p for p in db.list_presets("source_pack")}

    # 1. Métier : union des presets sélectionnés + mots-clés libres
    dom_kws: list[str] = []
    kw_weights: dict[str, int] = {}
    avoid_weights: dict[str, int] = {}
    for did in domains:
        p = domain_map.get(did)
        if not p:
            continue
        data = p["data"]
        for k in data.get("domain_keywords") or []:
            if k not in dom_kws:
                dom_kws.append(k)
        for k, v in (data.get("keywords") or {}).items():
            kw_weights[k] = max(kw_weights.get(k, 0), int(v))
        for k, v in (data.get("avoid_keywords") or {}).items():
            avoid_weights[k] = min(avoid_weights.get(k, 0), int(v))

    for k in extra_keywords or []:
        if k not in dom_kws:
            dom_kws.append(k)
        kw_weights[k] = max(kw_weights.get(k, 0), 10)

    # Si un mot-clé positif fait partie des domaines ou mots-clés choisis, ne pas le pénaliser par un autre preset
    positive_folded = {_fold(k).strip() for k in dom_kws if k.strip()} | {_fold(k).strip() for k in kw_weights if k.strip()}
    for ak in list(avoid_weights):
        if _conflicts_with_positive(ak, positive_folded):
            del avoid_weights[ak]

    for k in avoid_keywords or []:
        avoid_weights[k] = -15

    merged_keywords = {**kw_weights, **avoid_weights}

    # 2. Destinations : villes prioritaires d'abord (+30), puis régions triées par priorité
    level_points = {"priority": 30, "wanted": 20, "ok": 10}
    destinations: list[dict[str, Any]] = []
    if priority_cities:
        destinations.append({
            "label": "Villes prioritaires",
            "short": " · ".join(priority_cities[:3]) + ("…" if len(priority_cities) > 3 else ""),
            "points": 30,
            "cities": list(priority_cities),
            "countries": [],
        })
    for level in ("priority", "wanted", "ok"):
        pts = level_points[level]
        for rid, p in region_map.items():
            if region_levels.get(rid) != level:
                continue
            d = p["data"]
            destinations.append({
                "label": p["name"],
                "short": d.get("short") or p["name"],
                "points": pts,
                "cities": list(d.get("cities") or []),
                "countries": list(d.get("countries") or []),
            })
    effective_worldwide = bool(worldwide or not destinations)
    if effective_worldwide:
        destinations.append({"label": "Ailleurs", "default": True, "points": 10})
    else:
        destinations.append({"label": "Ailleurs", "default": True, "exclude": True, "points": 0})

    # 3. Sources dynamiques : packs sélectionnés + sources custom
    selected_packs = source_packs if source_packs is not None else ["core"]
    sources: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for pid in selected_packs:
        pack = pack_map.get(pid)
        if not pack:
            continue
        for s in pack["data"].get("sources") or []:
            if s["name"] not in seen_names:
                sources.append(copy.deepcopy(s))
                seen_names.add(s["name"])
    for s in custom_sources or []:
        if s.get("name") and s.get("type") and s["name"] not in seen_names:
            sources.append(copy.deepcopy(s))
            seen_names.add(s["name"])
    if not sources:  # au minimum les deux généralistes
        for s in (pack_map.get("core") or {}).get("data", {}).get("sources") or []:
            sources.append(copy.deepcopy(s))

    # 4. Alertes
    mode = ALERT_MODES.get(alert_mode, ALERT_MODES["balanced"])
    alerts: dict[str, Any] = {
        "instant_threshold": mode["instant_threshold"],
        "digest_min_score": mode["digest_min_score"],
        "only_destinations": not effective_worldwide,
        "elsewhere_digest_min_score": mode["digest_min_score"] if effective_worldwide else None,
    }

    # 5. Horaire & durée (durée max optionnelle : None = pas de plafond)
    dt = parse_digest_time(digest_time) or (8, 0)
    digest_str = f"{dt[0]:02d}:{dt[1]:02d}"
    dmin = max(1, int(duration_min)) if duration_min is not None else None
    dmax = max(1, int(duration_max)) if duration_max is not None else None
    if dmin is not None and dmax is not None and dmax < dmin:
        dmax = dmin

    # 6. Mémorise la sélection UI pour pré-remplir /reglages proprement
    ui_selection = {
        "domains": list(domains),
        "region_levels": {k: v for k, v in region_levels.items() if v in level_points},
        "extra_keywords": list(extra_keywords or []),
        "avoid_keywords": list(avoid_keywords or []),
        "priority_cities": list(priority_cities or []),
        "excluded_countries": list(excluded_countries or []),
        "worldwide": effective_worldwide,
        "duration_min": dmin,
        "duration_max": dmax,
        "alert_mode": alert_mode if alert_mode in ALERT_MODES else "balanced",
        "source_packs": list(selected_packs),
        "custom_sources": list(custom_sources or []),
    }

    return {
        "scan_interval_minutes": max(10, int(scan_interval_minutes)),
        "digest_time": digest_str,
        "stale_days": max(2, int(stale_days)),
        "alerts": alerts,
        "profile": {
            "domain_keywords": dom_kws,
            "off_domain_points": -30 if dom_kws else 0,
            "keywords": merged_keywords,
            "destinations": destinations,
            "countries_excluded": list(excluded_countries or []),
            "cities_excluded": list(preserve_cities_excluded or []),
            "companies": dict(preserve_companies or {}),
            "duration_min": dmin,
            "duration_max": dmax,
        },
        "sources": sources,
        "ui_selection": ui_selection,
    }


def fresh_ui_selection(db: Any) -> dict[str, Any]:
    """Sélection neutre pour le premier lancement (/setup sur base neuve)."""
    packs = [p["id"] for p in db.list_presets("source_pack") if p["data"].get("default_enabled", True)]
    return {
        "domains": [],
        "region_levels": {},
        "extra_keywords": [],
        "avoid_keywords": [],
        "priority_cities": [],
        "excluded_countries": [],
        "worldwide": False,
        "duration_min": 12,
        "duration_max": 24,
        "alert_mode": "balanced",
        "source_packs": packs or ["core"],
        "custom_sources": [],
    }


_LEGACY_REGION_LABELS = {
    "Japon / Corée / Taïwan / Hong Kong": "east_asia",
    "Australie / N.-Zélande": "oceania",
    "Chine / Inde": "china_india",
}


def default_ui_selection(raw: dict[str, Any]) -> dict[str, Any]:
    """Renvoie la sélection UI (ou une déduction raisonnable si la config vient d'un config.yaml manuel)."""
    if isinstance(raw.get("ui_selection"), dict):
        return raw["ui_selection"]
    from .scoring import _fold
    prof = raw.get("profile") or {}
    alerts = raw.get("alerts") or {}
    inst = int(alerts.get("instant_threshold", 60))
    mode = "strict" if inst >= 70 else ("large" if inst <= 55 else "balanced")
    raw_sources = [s for s in (raw.get("sources") or []) if isinstance(s, dict) and s.get("name")]
    src_names = {s["name"] for s in raw_sources if s.get("enabled", True)}
    all_pack_names: set[str] = set()
    packs = []
    for p in BUILTIN_SOURCE_PACKS:
        pack_names = {s["name"] for s in p["sources"]}
        all_pack_names |= pack_names
        if pack_names & src_names:
            packs.append(p["id"])
    custom_sources = [copy.deepcopy(s) for s in raw_sources if s["name"] not in all_pack_names]
    dests = [z for z in (prof.get("destinations") or []) if isinstance(z, dict)]
    default_zone = next((z for z in dests if z.get("default")), None)
    worldwide = not bool(default_zone and default_zone.get("exclude"))
    region_levels: dict[str, str] = {}
    priority_cities: list[str] = []
    region_by_name = {r["name"]: r["id"] for r in BUILTIN_REGIONS}
    for z in dests:
        if z.get("default"):
            continue
        lbl = z.get("label") or ""
        pts = int(z.get("points", 20))
        lvl = "priority" if pts >= 28 else ("wanted" if pts >= 15 else "ok")
        rid = region_by_name.get(lbl) or _LEGACY_REGION_LABELS.get(lbl)
        if rid:
            region_levels[rid] = lvl
        elif lbl == "Singapour / Bangkok":
            for city in ("Singapour", "Bangkok"):
                if city not in priority_cities:
                    priority_cities.append(city)
        elif z.get("cities") and not z.get("countries"):
            for city in z["cities"]:
                if city not in priority_cities:
                    priority_cities.append(city)
    prof_kws = {_fold(k) for k in (prof.get("domain_keywords") or []) if isinstance(k, str)}
    domains = []
    for d in BUILTIN_DOMAINS:
        dk = {_fold(k) for k in d["domain_keywords"]}
        if len(dk & prof_kws) >= 3:
            domains.append(d["id"])
    default_packs = [p["id"] for p in BUILTIN_SOURCE_PACKS if p.get("default_enabled", True)]
    return {
        "domains": domains,
        "region_levels": region_levels,
        "extra_keywords": [],
        "avoid_keywords": [],
        "priority_cities": priority_cities,
        "excluded_countries": list(prof.get("countries_excluded") or []),
        "worldwide": worldwide,
        "duration_min": prof.get("duration_min", 12),
        "duration_max": prof.get("duration_max", 24),
        "alert_mode": mode,
        "source_packs": packs or default_packs,
        "custom_sources": custom_sources,
    }
