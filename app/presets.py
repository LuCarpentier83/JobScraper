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
        "description": "Logiciel & web, IA / Data, embarqué & robotique, cloud / DevOps, cybersécurité",
        "subcategories": [
            {
                "id": "tech_software",
                "name": "Développement logiciel & Web",
                "domain_keywords": [
                    "software", "logiciel", "développeur", "developer", "full stack", "fullstack",
                    "backend", "back-end", "frontend", "front-end", "mobile", "web developer", "python",
                ],
                "keywords": {
                    "software": 10, "logiciel": 10, "développeur": 10, "developer": 10,
                    "full stack": 8, "backend": 8, "frontend": 8, "C++": 8, "Rust": 8,
                    "python": 6, "TypeScript": 6, "Java": 6, "linux": 5, "R&D": 5,
                },
            },
            {
                "id": "tech_ia_data",
                "name": "IA, Machine Learning & Data",
                "domain_keywords": [
                    "machine learning", "deep learning", "computer vision", "data scientist",
                    "data science", "data engineer", "data engineering", "data analyst", "MLOps",
                    "AI", "IA", "artificial intelligence", "intelligence artificielle", "LLM", "NLP",
                ],
                "keywords": {
                    "machine learning": 10, "deep learning": 10, "computer vision": 10,
                    "intelligence artificielle": 10, "artificial intelligence": 10, "IA": 10,
                    "AI": 10, "LLM": 10, "data scientist": 10, "data engineer": 10,
                    "data analyst": 10, "MLOps": 10, "python": 6, "R&D": 5,
                },
            },
            {
                "id": "tech_embedded",
                "name": "Embarqué, Firmware & Robotique",
                "domain_keywords": [
                    "embedded", "embarqué", "firmware", "robotics", "robotique",
                    "automation", "automatisme", "ROS", "RTOS",
                ],
                "keywords": {
                    "embedded": 10, "embarqué": 10, "firmware": 10, "robot": 10,
                    "automation": 8, "automatisme": 8, "C++": 8, "Rust": 8,
                    "linux": 6, "ROS": 8, "R&D": 5,
                },
            },
            {
                "id": "tech_cloud_devops",
                "name": "Cloud, DevOps & Systèmes",
                "domain_keywords": [
                    "cloud", "devops", "SRE", "systems engineer", "ingénieur système",
                    "infrastructure", "platform engineer", "kubernetes", "architecte cloud",
                ],
                "keywords": {
                    "cloud": 10, "devops": 10, "kubernetes": 8, "docker": 6, "terraform": 6,
                    "AWS": 6, "GCP": 6, "Azure": 6, "linux": 6, "SRE": 8,
                },
            },
            {
                "id": "tech_cyber",
                "name": "Cybersécurité",
                "domain_keywords": [
                    "cybersecurity", "cybersécurité", "cyber", "security engineer",
                    "ingénieur sécurité", "SOC", "pentest", "infosec", "IAM",
                ],
                "keywords": {
                    "cybersecurity": 10, "cybersécurité": 10, "cyber": 10, "SOC": 8,
                    "pentest": 8, "IAM": 8, "ISO 27001": 6, "SIEM": 6,
                },
            },
        ],
        "avoid_keywords": {
            "commercial": -15, "sales": -15, "marketing": -15, "comptab": -25,
            "recrutement": -25, "helpdesk": -15, "ERP": -15, "SAP": -15,
            "customer support": -12, "support technique": -12,
        },
    },
    {
        "id": "finance_audit",
        "name": "Finance, Audit, Contrôle de gestion & Marchés",
        "description": "Finance d'entreprise & M&A, contrôle de gestion, audit, marchés/quant, risques & trésorerie",
        "subcategories": [
            {
                "id": "fin_corp_ma",
                "name": "Finance d'entreprise & M&A",
                "domain_keywords": [
                    "M&A", "corporate finance", "analyste financier", "financial analyst",
                    "structured finance", "investment", "private equity", "valuation",
                    "transaction services", "finance", "financial", "financier",
                ],
                "keywords": {
                    "M&A": 10, "corporate finance": 10, "structured finance": 10,
                    "financial analyst": 10, "investment": 8, "private equity": 10,
                    "valuation": 8, "finance": 8, "financial": 8,
                },
            },
            {
                "id": "fin_controlling",
                "name": "Contrôle de gestion & FP&A",
                "domain_keywords": [
                    "contrôleur de gestion", "controleur de gestion", "contrôle de gestion",
                    "controlling", "controller", "FP&A", "financial planning", "business controller",
                ],
                "keywords": {
                    "controlling": 10, "contrôle de gestion": 10, "FP&A": 10,
                    "controller": 10, "budget": 6, "reporting": 6, "SAP": 5, "Power BI": 5,
                },
            },
            {
                "id": "fin_audit_compta",
                "name": "Audit & Comptabilité",
                "domain_keywords": [
                    "audit", "auditeur", "comptable", "comptabilité", "accounting",
                    "consolidation", "IFRS", "internal audit",
                ],
                "keywords": {
                    "audit": 10, "auditeur": 10, "accounting": 10, "comptable": 10,
                    "consolidation": 10, "IFRS": 8,
                },
            },
            {
                "id": "fin_markets_quant",
                "name": "Marchés financiers, Trading & Quant",
                "domain_keywords": [
                    "trading", "trader", "quant", "quantitative", "asset management",
                    "structurer", "structuration", "sales & trading", "portfolio", "capital markets",
                ],
                "keywords": {
                    "trading": 10, "quant": 10, "quantitative": 10, "asset management": 10,
                    "bloomberg": 8, "VBA": 6, "python": 6, "derivatives": 8,
                },
            },
            {
                "id": "fin_risk_treasury",
                "name": "Risques, Trésorerie & Actuariat",
                "domain_keywords": [
                    "risk", "risques", "credit analyst", "treasury", "trésorerie",
                    "ALM", "actuaire", "actuarial", "banking",
                ],
                "keywords": {
                    "risk": 10, "treasury": 10, "trésorerie": 10, "credit analyst": 10,
                    "ALM": 10, "actuarial": 10, "banking": 6,
                },
            },
        ],
        "avoid_keywords": {
            "marketing": -15, "recrutement": -20, "helpdesk": -15, "développeur": -10,
        },
    },
    {
        "id": "business_sales",
        "name": "Business Dev, Commerce & Ventes",
        "description": "Business dev & export, ventes B2B, ingénieur d'affaires / avant-vente, partenariats & growth",
        "subcategories": [
            {
                "id": "biz_dev",
                "name": "Business Development & Export",
                "domain_keywords": [
                    "business developer", "business development", "export", "area manager",
                    "international sales", "expansion", "prospection",
                ],
                "keywords": {
                    "business development": 10, "business developer": 10, "export": 10,
                    "area manager": 8, "prospection": 6, "B2B": 6,
                },
            },
            {
                "id": "biz_sales_am",
                "name": "Ventes B2B & Account Management",
                "domain_keywords": [
                    "sales", "commercial", "account manager", "key account",
                    "responsable commercial", "chargé d'affaires", "client advisor",
                ],
                "keywords": {
                    "sales": 10, "commercial": 10, "account manager": 10, "key account": 10,
                    "B2B": 6, "CRM": 5, "salesforce": 5, "négociation": 6,
                },
            },
            {
                "id": "biz_presales",
                "name": "Ingénieur d'affaires & Avant-vente",
                "domain_keywords": [
                    "ingénieur d'affaires", "ingenieur d'affaires", "avant-vente",
                    "presales", "pre-sales", "solutions engineer", "bid manager",
                ],
                "keywords": {
                    "ingénieur d'affaires": 10, "presales": 10, "avant-vente": 10,
                    "solutions engineer": 8, "bid manager": 8,
                },
            },
            {
                "id": "biz_partnerships",
                "name": "Partenariats, Growth & Customer Success",
                "domain_keywords": [
                    "partnerships", "partenariats", "growth", "customer success", "retail", "trade",
                ],
                "keywords": {
                    "partnerships": 10, "partenariats": 10, "customer success": 10,
                    "growth": 8, "retail": 6,
                },
            },
        ],
        "avoid_keywords": {
            "comptab": -20, "développeur": -15, "firmware": -20, "juriste": -15,
        },
    },
    {
        "id": "marketing_product",
        "name": "Marketing, Produit, Digital & Communication",
        "description": "Product management, brand/trade & luxe, digital/e-commerce/CRM, communication & événementiel",
        "subcategories": [
            {
                "id": "mkt_product",
                "name": "Product Management & UX",
                "domain_keywords": [
                    "product manager", "product owner", "chef de produit", "product marketing", "UX", "UI",
                ],
                "keywords": {
                    "product manager": 10, "product owner": 10, "chef de produit": 10,
                    "UX": 8, "UI": 6, "roadmap": 6,
                },
            },
            {
                "id": "mkt_brand",
                "name": "Brand, Trade Marketing & Luxe",
                "domain_keywords": [
                    "marketing", "brand manager", "chef de marque", "trade marketing",
                    "category manager", "merchandising",
                ],
                "keywords": {
                    "marketing": 10, "brand": 10, "merchandising": 8, "trade marketing": 8,
                    "luxe": 6, "luxury": 6,
                },
            },
            {
                "id": "mkt_digital",
                "name": "Digital, E-commerce, CRM & Growth",
                "domain_keywords": [
                    "digital", "e-commerce", "ecommerce", "CRM", "growth marketing",
                    "acquisition", "SEO", "SEA", "traffic manager",
                ],
                "keywords": {
                    "digital": 10, "e-commerce": 10, "CRM": 10, "growth marketing": 10,
                    "SEO": 8, "acquisition": 8,
                },
            },
            {
                "id": "mkt_comm",
                "name": "Communication, Contenu & Événementiel",
                "domain_keywords": [
                    "communication", "content", "social media", "PR", "relations presse",
                    "events", "événementiel",
                ],
                "keywords": {
                    "communication": 10, "social media": 8, "content": 8, "events": 8, "PR": 8,
                },
            },
        ],
        "avoid_keywords": {
            "comptab": -20, "audit": -15, "firmware": -20, "maintenance": -15,
        },
    },
    {
        "id": "industrie_inge",
        "name": "Ingénierie industrielle, Mécanique, Énergie & R&D",
        "description": "Mécanique & aéro, énergie & ESG, BTP/génie civil, production/procédés/qualité, électronique hardware",
        "subcategories": [
            {
                "id": "ind_meca_aero",
                "name": "Mécanique, Aéronautique & R&D",
                "domain_keywords": [
                    "mechanical", "mécanique", "aerospace", "aéronautique", "R&D",
                    "automotive", "automobile", "design engineer",
                ],
                "keywords": {
                    "mechanical": 10, "mécanique": 10, "aerospace": 10, "aéronautique": 10,
                    "R&D": 8, "CAD": 6, "CATIA": 6, "SolidWorks": 6,
                },
            },
            {
                "id": "ind_energy_esg",
                "name": "Énergie, Renouvelables & Environnement / ESG",
                "domain_keywords": [
                    "energy", "énergie", "renewable", "renouvelable", "environnement",
                    "environment", "sustainability", "ESG", "décarbonation", "nuclear", "nucléaire",
                ],
                "keywords": {
                    "energy": 10, "énergie": 10, "renewable": 10, "sustainability": 10,
                    "ESG": 8, "environment": 8, "solar": 6, "hydrogen": 6,
                },
            },
            {
                "id": "ind_btp",
                "name": "BTP, Génie civil & Construction",
                "domain_keywords": [
                    "civil engineer", "génie civil", "BTP", "construction",
                    "conducteur de travaux", "structural engineer", "bâtiment",
                ],
                "keywords": {
                    "civil": 10, "génie civil": 10, "construction": 10, "BTP": 10, "BIM": 6,
                },
            },
            {
                "id": "ind_prod_qual",
                "name": "Production, Procédés, Qualité & Maintenance",
                "domain_keywords": [
                    "industrial engineer", "ingénieur industriel", "production", "manufacturing",
                    "process", "procédés", "chemical", "chimie", "qualité", "quality",
                    "méthodes", "maintenance", "HSE",
                ],
                "keywords": {
                    "manufacturing": 10, "production": 10, "process": 10, "qualité": 8,
                    "quality": 8, "chemical": 8, "maintenance": 8, "HSE": 8, "lean": 6,
                },
            },
            {
                "id": "ind_elec_hw",
                "name": "Électronique & Hardware",
                "domain_keywords": [
                    "electrical", "électrique", "electronics", "électronique",
                    "FPGA", "hardware", "PCB", "ASIC",
                ],
                "keywords": {
                    "electronics": 10, "électronique": 10, "electrical": 10,
                    "hardware": 10, "FPGA": 10, "PCB": 8,
                },
            },
        ],
        "avoid_keywords": {
            "comptab": -20, "marketing": -15, "recrutement": -20, "social media": -20,
        },
    },
    {
        "id": "supply_achats",
        "name": "Supply Chain, Achats & Logistique",
        "description": "Supply chain & S&OP, achats / procurement, logistique internationale & transport",
        "subcategories": [
            {
                "id": "sup_chain",
                "name": "Supply Chain, Opérations & S&OP",
                "domain_keywords": [
                    "supply chain", "operations", "opérations", "planning", "planification",
                    "demand planner", "S&OP", "inventory", "flux",
                ],
                "keywords": {
                    "supply chain": 10, "S&OP": 10, "demand planner": 10, "operations": 8,
                    "SAP": 6, "ERP": 6, "lean": 6,
                },
            },
            {
                "id": "sup_achats",
                "name": "Achats, Procurement & Sourcing",
                "domain_keywords": [
                    "achats", "acheteur", "buyer", "procurement", "purchasing", "sourcing",
                ],
                "keywords": {
                    "procurement": 10, "achats": 10, "buyer": 10, "sourcing": 10, "purchasing": 8,
                },
            },
            {
                "id": "sup_logistique",
                "name": "Logistique internationale & Transport",
                "domain_keywords": [
                    "logistique", "logistics", "transport", "import", "export",
                    "warehouse", "entrepôt", "freight",
                ],
                "keywords": {
                    "logistique": 10, "logistics": 10, "transport": 8, "freight": 8, "warehouse": 8,
                },
            },
        ],
        "avoid_keywords": {
            "développeur": -15, "social media": -20, "juriste": -15, "recrutement": -20,
        },
    },
    {
        "id": "conseil_projet",
        "name": "Conseil, Stratégie & Gestion de projet",
        "description": "Conseil en stratégie/management, chef de projet & PMO, transformation & business analysis",
        "subcategories": [
            {
                "id": "cons_strat",
                "name": "Conseil en Stratégie & Management",
                "domain_keywords": [
                    "consultant", "consulting", "conseil", "strategy", "stratégie", "chief of staff",
                ],
                "keywords": {
                    "consultant": 10, "consulting": 10, "strategy": 10,
                    "stratégie": 10, "chief of staff": 10,
                },
            },
            {
                "id": "cons_pmo",
                "name": "Chef de projet, PMO & Programme",
                "domain_keywords": [
                    "project manager", "chef de projet", "PMO", "program manager", "operations manager",
                ],
                "keywords": {
                    "project manager": 10, "chef de projet": 10, "PMO": 10, "program manager": 10,
                },
            },
            {
                "id": "cons_transfo",
                "name": "Transformation & Business Analysis",
                "domain_keywords": [
                    "transformation", "business analyst", "organization", "organisation", "change management",
                ],
                "keywords": {
                    "transformation": 10, "business analyst": 10, "change management": 8, "organisation": 8,
                },
            },
        ],
        "avoid_keywords": {
            "helpdesk": -15, "maintenance": -15, "comptab": -15,
        },
    },
    {
        "id": "rh_juridique",
        "name": "RH, Juridique & Compliance",
        "description": "Ressources humaines & recrutement, juridique & contract management, compliance & réglementaire",
        "subcategories": [
            {
                "id": "rh_talent",
                "name": "Ressources Humaines & Recrutement",
                "domain_keywords": [
                    "RH", "HR", "human resources", "ressources humaines", "recrutement",
                    "talent acquisition", "people", "C&B", "compensation",
                ],
                "keywords": {
                    "HR": 10, "RH": 10, "human resources": 10, "ressources humaines": 10,
                    "talent acquisition": 10, "recrutement": 8,
                },
            },
            {
                "id": "rh_legal",
                "name": "Juridique & Contract Management",
                "domain_keywords": [
                    "legal", "juriste", "juridique", "contract manager", "paralegal", "counsel", "droit",
                ],
                "keywords": {
                    "legal": 10, "juriste": 10, "contract manager": 10, "counsel": 8, "droit": 8,
                },
            },
            {
                "id": "rh_compliance",
                "name": "Compliance & Affaires réglementaires",
                "domain_keywords": [
                    "compliance", "conformité", "regulatory", "réglementaire", "GDPR", "RGPD", "KYC",
                ],
                "keywords": {
                    "compliance": 10, "conformité": 10, "regulatory": 10, "KYC": 8, "RGPD": 8,
                },
            },
        ],
        "avoid_keywords": {
            "développeur": -15, "embedded": -20, "maintenance": -15,
        },
    },
]


def _hydrate_domain(d: dict[str, Any]) -> dict[str, Any]:
    """Dérive domain_keywords et keywords globaux d'un domaine à partir de ses sous-catégories."""
    dom_kws: list[str] = list(d.get("domain_keywords") or [])
    kws: dict[str, int] = dict(d.get("keywords") or {})
    for sub in d.get("subcategories") or []:
        for k in sub.get("domain_keywords") or []:
            if k not in dom_kws:
                dom_kws.append(k)
        for k, v in (sub.get("keywords") or {}).items():
            kws[k] = max(kws.get(k, 0), int(v))
    d["domain_keywords"] = dom_kws
    d["keywords"] = kws
    return d


for _d in BUILTIN_DOMAINS:
    _hydrate_domain(_d)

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
        "id": "thailand",   # avant l'Asie du Sud-Est, qui la contient aussi
        "name": "Thaïlande",
        "short": "Thaïlande",
        "description": "Bangkok, Chonburi, Rayong, Phuket, Chiang Mai…",
        "cities": ["Bangkok", "Chonburi", "Chon Buri", "Rayong", "Laem Chabang", "Pattaya", 
                   "Samut Prakan", "Ayutthaya", "Phuket", "Chiang Mai"],
        "countries": ["Thailande", "Thailand"],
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
        "description": "Business France (officiel), iAgora et Engagement Jeunes — couvrent tous les métiers et tous les pays",
        "default_enabled": True,
        "sources": [
            {"name": "Business France", "type": "businessfrance", "enabled": True},
            {"name": "iAgora", "type": "iagora", "enabled": True},
            {"name": "Engagement Jeunes", "type": "engagementjeunes", "enabled": True, "every_hours": 2},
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
        "id": "auto_industrie",
        "name": "Automobile, Matériaux & Agro-industrie",
        "description": "Renault Group, Stellantis, Michelin, Valeo, Imerys, Lesaffre",
        "default_enabled": False,
        "sources": [
            {"name": "Renault Group", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://alliancewd.wd3.myworkdayjobs.com/renault-group-careers"},
            {"name": "Stellantis", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://stellantis.wd3.myworkdayjobs.com/External_Career_Site_ID01"},
            {"name": "Michelin", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://michelinhr.wd3.myworkdayjobs.com/Michelin"},
            {"name": "Valeo", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://valeo.wd3.myworkdayjobs.com/valeo_jobs"},
            {"name": "Imerys", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://imerys.wd3.myworkdayjobs.com/IMERYS-Careers"},
            {"name": "Lesaffre", "type": "smartrecruiters", "enabled": True, "company_id": "Lesaffre"},
        ],
    },
    {
        "id": "sante_conso",
        "name": "Santé, Spiritueux & Télécoms",
        "description": "Sanofi, Ipsen, Pernod Ricard, Orange",
        "default_enabled": False,
        "sources": [
            {"name": "Sanofi", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://sanofi.wd3.myworkdayjobs.com/SanofiCareers"},
            {"name": "Ipsen", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://ipsen.wd103.myworkdayjobs.com/Ipsen_Careers"},
            {"name": "Pernod Ricard", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://pernodricard.wd3.myworkdayjobs.com/pernod-ricard"},
            {"name": "Orange", "type": "workday", "enabled": True, "every_hours": 24,
             "url": "https://orange.wd3.myworkdayjobs.com/Orange_Career"},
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
                     {k: d[k] for k in ("domain_keywords", "keywords", "avoid_keywords", "subcategories")}, idx, True))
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
    sub_domains: list[str] | None = None,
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

    # 1. Métier : sous-catégories cochées (prioritaires) ou domaines entiers + mots-clés libres
    dom_kws: list[str] = []
    kw_weights: dict[str, int] = {}
    avoid_weights: dict[str, int] = {}
    sub_set = {s for s in (sub_domains or []) if s}
    selected_domains: list[str] = []
    selected_subs: list[str] = []

    for did, p in domain_map.items():
        data = p["data"]
        subs = data.get("subcategories") or []
        picked_subs = [s for s in subs if s.get("id") in sub_set]
        if picked_subs:
            selected_domains.append(did)
            for s in picked_subs:
                selected_subs.append(s["id"])
                for k in s.get("domain_keywords") or []:
                    if k not in dom_kws:
                        dom_kws.append(k)
                for k, v in (s.get("keywords") or {}).items():
                    kw_weights[k] = max(kw_weights.get(k, 0), int(v))
            for k, v in (data.get("avoid_keywords") or {}).items():
                avoid_weights[k] = min(avoid_weights.get(k, 0), int(v))
        elif did in domains:
            selected_domains.append(did)
            for s in subs:
                if s.get("id"):
                    selected_subs.append(s["id"])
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
            if rid == "sea" and region_levels.get("thailand") in level_points:
                th = {_fold(n) for k in ("cities", "countries") for n in region_map["thailand"]["data"][k]}
                d = {**d, **{k: [n for n in d[k] if _fold(n) not in th] for k in ("cities", "countries")}}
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
        "domains": selected_domains,
        "sub_domains": selected_subs,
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


def config_from_selection(db: Any, sel: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Configuration que produirait cette sélection de Réglages, sans personnalisation."""
    prof = raw.get("profile") or {}
    return build_config(
        db, domains=sel.get("domains") or [], sub_domains=sel.get("sub_domains") or [],
        region_levels=sel.get("region_levels") or {}, extra_keywords=sel.get("extra_keywords") or [],
        avoid_keywords=sel.get("avoid_keywords") or [], priority_cities=sel.get("priority_cities") or [],
        excluded_countries=sel.get("excluded_countries") or [], worldwide=bool(sel.get("worldwide")),
        duration_min=sel.get("duration_min"), duration_max=sel.get("duration_max"),
        alert_mode=sel.get("alert_mode") or "balanced", source_packs=sel.get("source_packs"),
        custom_sources=sel.get("custom_sources") or [],
        preserve_cities_excluded=prof.get("cities_excluded"), preserve_companies=prof.get("companies"))


def _zone_id(z: dict[str, Any]) -> str | None:
    """Ce qu'une destination représente dans Réglages : une région, les villes prioritaires, le reste du monde.
    None = zone écrite à la main, que Réglages ne connaît pas."""
    if z.get("default"):
        return "default"
    label = z.get("label") or ""
    if label in ("Villes prioritaires", *_LEGACY_CITY_LABELS):
        return "cities"
    return next((r["id"] for r in BUILTIN_REGIONS if r["name"] == label), None) or _LEGACY_REGION_LABELS.get(label)


def merge_config(current: dict[str, Any], base: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Applique à la configuration actuelle seulement ce qui a été changé dans Réglages.

    base = ce que donnait la page avant modification, new = ce qu'elle donne maintenant. Tout ce qui est
    identique dans les deux n'a pas été touché : on garde alors la valeur actuelle, réglée à la main ou non."""
    out = copy.deepcopy(current)
    out.pop("needs_setup", None)
    for k in ("scan_interval_minutes", "digest_time", "stale_days", "ui_selection"):
        out[k] = new[k]
    alerts = dict(out.get("alerts") or {})
    alerts.update({k: v for k, v in new["alerts"].items() if v != base["alerts"].get(k)})
    out["alerts"] = alerts

    prof = dict(out.get("profile") or {})
    pb, pn = base["profile"], new["profile"]
    gone = set(pb["domain_keywords"]) - set(pn["domain_keywords"])
    kept = [k for k in prof.get("domain_keywords") or [] if k not in gone]
    prof["domain_keywords"] = kept + [k for k in pn["domain_keywords"] if k not in pb["domain_keywords"] and k not in kept]
    kws = {k: v for k, v in (prof.get("keywords") or {}).items() if k in pn["keywords"] or k not in pb["keywords"]}
    kws.update({k: v for k, v in pn["keywords"].items() if pb["keywords"].get(k) != v})
    prof["keywords"] = kws
    for k in ("off_domain_points", "duration_min", "duration_max", "countries_excluded"):
        if pn.get(k) != pb.get(k):
            prof[k] = pn.get(k)

    before = {_zone_id(z): z for z in pb["destinations"]}
    after = {_zone_id(z): z for z in pn["destinations"]}
    zones: list[dict[str, Any]] = []
    present = set()
    for z in prof.get("destinations") or []:
        zid = _zone_id(z)
        present.add(zid)
        if zid is None or before.get(zid) == after.get(zid):
            zones.append(z)
        elif zid not in after:
            continue
        elif zid in ("cities", "default"):
            zones.append(after[zid])
        else:  # seule la priorité d'une région se change dans Réglages
            zones.append({**z, "points": after[zid]["points"]})
    for zid, z in after.items():
        if zid not in present and before.get(zid) != z:
            zones.insert(0 if zid == "cities" else len(zones) - any(x.get("default") for x in zones), z)
    prof["destinations"] = zones
    out["profile"] = prof

    b_names, n_names = {s["name"] for s in base["sources"]}, {s["name"] for s in new["sources"]}
    sources = [s for s in out.get("sources") or [] if s and not (s.get("name") in b_names and s.get("name") not in n_names)]
    have = {s.get("name") for s in sources}
    out["sources"] = sources + [s for s in new["sources"] if s["name"] not in b_names and s["name"] not in have]
    return out


def fresh_ui_selection(db: Any) -> dict[str, Any]:
    """Sélection neutre pour le premier lancement (/setup sur base neuve)."""
    packs = [p["id"] for p in db.list_presets("source_pack") if p["data"].get("default_enabled", True)]
    return {
        "domains": [],
        "sub_domains": [],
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


_LEGACY_CITY_LABELS = ("Singapour / Bangkok", "Singapour")
_LEGACY_REGION_LABELS = {
    "Japon / Corée / Taïwan / Hong Kong": "east_asia",
    "Australie / N.-Zélande": "oceania",
    "Chine / Inde": "china_india",
}


def default_ui_selection(raw: dict[str, Any]) -> dict[str, Any]:
    """Renvoie la sélection UI (ou une déduction raisonnable si la config vient d'un config.yaml manuel)."""
    if isinstance(raw.get("ui_selection"), dict):
        sel = dict(raw["ui_selection"])
        if "sub_domains" not in sel:
            # Migration douce d'une ancienne sélection (domaines sans sous-catégories)
            subs: list[str] = []
            for d in BUILTIN_DOMAINS:
                if d["id"] in (sel.get("domains") or []):
                    subs.extend(s["id"] for s in d.get("subcategories") or [])
            sel["sub_domains"] = subs
        return sel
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
        elif lbl in _LEGACY_CITY_LABELS:
            for city in ("Singapour", "Bangkok"):
                if city not in priority_cities:
                    priority_cities.append(city)
        elif z.get("cities") and not z.get("countries"):
            for city in z["cities"]:
                if city not in priority_cities:
                    priority_cities.append(city)
    prof_kws = {_fold(k) for k in (prof.get("domain_keywords") or []) if isinstance(k, str)}
    domains = []
    sub_domains = []
    for d in BUILTIN_DOMAINS:
        matched_subs = [
            s["id"] for s in d.get("subcategories") or []
            if len({_fold(k) for k in s.get("domain_keywords") or []} & prof_kws) >= 2
        ]
        if matched_subs:
            domains.append(d["id"])
            sub_domains.extend(matched_subs)
        elif len({_fold(k) for k in d["domain_keywords"]} & prof_kws) >= 3:
            domains.append(d["id"])
            sub_domains.extend(s["id"] for s in d.get("subcategories") or [])
    default_packs = [p["id"] for p in BUILTIN_SOURCE_PACKS if p.get("default_enabled", True)]
    return {
        "domains": domains,
        "sub_domains": sub_domains,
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
