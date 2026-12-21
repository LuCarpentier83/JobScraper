"""Indemnité mensuelle des VIE.

Business France l'affiche sur chaque offre (« INDEMNITE MENSUELLE : 4063.89 € ») ; elle est fixée
par décret selon le pays d'affectation, et donc la même pour toutes les offres d'un pays, quelle que
soit l'entreprise ou le site qui publie l'offre. Une offre sans montant (iAgora, sites carrières)
reçoit donc une estimation : le montant des offres Business France du même pays, s'il est unique.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# Codes pays ISO 2 lettres (SmartRecruiters, iAgora, Workable…) → nom anglais reconnu par config.yaml
ISO_COUNTRIES = {
    # Asie-Pacifique
    "SG": "SINGAPORE", "TH": "THAILAND", "JP": "JAPAN", "KR": "SOUTH KOREA",
    "TW": "TAIWAN", "HK": "HONG KONG", "VN": "VIETNAM", "MY": "MALAYSIA",
    "ID": "INDONESIA", "PH": "PHILIPPINES", "KH": "CAMBODIA", "LA": "LAOS",
    "MM": "MYANMAR", "BN": "BRUNEI", "AU": "AUSTRALIA", "NZ": "NEW ZEALAND",
    "CN": "CHINA", "IN": "INDIA",
    # Europe
    "FR": "FRANCE", "DE": "GERMANY", "GB": "UNITED KINGDOM", "UK": "UNITED KINGDOM",
    "BE": "BELGIUM", "NL": "NETHERLANDS", "LU": "LUXEMBOURG", "CH": "SWITZERLAND",
    "IE": "IRELAND", "AT": "AUSTRIA", "ES": "SPAIN", "IT": "ITALY", "PT": "PORTUGAL",
    "SE": "SWEDEN", "DK": "DENMARK", "NO": "NORWAY", "FI": "FINLAND", "GR": "GREECE",
    "PL": "POLAND", "CZ": "CZECH REPUBLIC", "RO": "ROMANIA", "HU": "HUNGARY",
    "SK": "SLOVAKIA", "HR": "CROATIA", "BG": "BULGARIA", "EE": "ESTONIA",
    "LT": "LITHUANIA", "LV": "LATVIA", "SI": "SLOVENIA", "TR": "TURKEY",
    "RU": "RUSSIA", "BY": "BELARUS", "UA": "UKRAINE",
    # Amériques
    "US": "UNITED STATES", "CA": "CANADA", "MX": "MEXICO", "BR": "BRAZIL",
    "AR": "ARGENTINA", "CL": "CHILE", "CO": "COLOMBIA", "PE": "PERU", "CR": "COSTA RICA",
    # Moyen-Orient
    "AE": "UNITED ARAB EMIRATES", "SA": "SAUDI ARABIA", "QA": "QATAR", "IL": "ISRAEL",
    "BH": "BAHRAIN", "OM": "OMAN", "JO": "JORDAN", "KW": "KUWAIT",
    # Afrique
    "MA": "MOROCCO", "TN": "TUNISIA", "DZ": "ALGERIA", "ZA": "SOUTH AFRICA",
    "SN": "SENEGAL", "CI": "IVORY COAST", "KE": "KENYA", "EG": "EGYPT",
    "MU": "MAURITIUS", "CM": "CAMEROON", "CG": "CONGO", "NG": "NIGERIA", "GH": "GHANA",
}

# Pays écrits en anglais / variantes → nom utilisé par Business France
COUNTRY_ALIASES = {
    # Asie-Pacifique
    "SINGAPORE": "SINGAPOUR", "THAILAND": "THAILANDE", "JAPAN": "JAPON",
    "SOUTH KOREA": "COREE DU SUD", "KOREA": "COREE DU SUD", "REPUBLIC OF KOREA": "COREE DU SUD",
    "COREE": "COREE DU SUD",
    "VIETNAM": "VIET NAM", "MALAYSIA": "MALAISIE", "INDONESIA": "INDONESIE", "CAMBODIA": "CAMBODGE",
    "MYANMAR": "BIRMANIE", "AUSTRALIA": "AUSTRALIE", "NEW ZEALAND": "NOUVELLE-ZELANDE",
    "NOUVELLE ZELANDE": "NOUVELLE-ZELANDE", "TAIWAN": "TAIWAN", "HONG KONG": "HONG KONG",
    "HONG-KONG": "HONG KONG", "PHILIPPINES": "PHILIPPINES", "CHINA": "CHINE", "INDIA": "INDE",
    # Europe
    "UNITED KINGDOM": "ROYAUME-UNI", "GREAT BRITAIN": "ROYAUME-UNI", "ENGLAND": "ROYAUME-UNI",
    "GERMANY": "ALLEMAGNE", "BELGIUM": "BELGIQUE", "NETHERLANDS": "PAYS-BAS", "THE NETHERLANDS": "PAYS-BAS",
    "SPAIN": "ESPAGNE", "ITALY": "ITALIE", "SWITZERLAND": "SUISSE", "IRELAND": "IRLANDE",
    "AUSTRIA": "AUTRICHE", "SWEDEN": "SUEDE", "DENMARK": "DANEMARK", "NORWAY": "NORVEGE",
    "FINLAND": "FINLANDE", "GREECE": "GRECE", "POLAND": "POLOGNE", "CZECH REPUBLIC": "REPUBLIQUE TCHEQUE",
    "CZECHIA": "REPUBLIQUE TCHEQUE", "ROMANIA": "ROUMANIE", "HUNGARY": "HONGRIE",
    "SLOVAKIA": "SLOVAQUIE", "CROATIA": "CROATIE", "BULGARIA": "BULGARIE", "ESTONIA": "ESTONIE",
    "LITHUANIA": "LITUANIE", "LATVIA": "LETTONIE", "SLOVENIA": "SLOVENIE", "TURKEY": "TURQUIE",
    "TURKIYE": "TURQUIE", "RUSSIA": "RUSSIE", "BELARUS": "BIELORUSSIE", "UKRAINE": "UKRAINE",
    # Amériques
    "UNITED STATES": "ETATS-UNIS", "USA": "ETATS-UNIS", "UNITED STATES OF AMERICA": "ETATS-UNIS",
    "ETATS UNIS": "ETATS-UNIS", "MEXICO": "MEXIQUE", "BRAZIL": "BRESIL", "ARGENTINA": "ARGENTINE",
    "CHILE": "CHILI", "COLOMBIA": "COLOMBIE", "PERU": "PEROU",
    # Moyen-Orient
    "UNITED ARAB EMIRATES": "EMIRATS ARABES UNIS", "UAE": "EMIRATS ARABES UNIS",
    "SAUDI ARABIA": "ARABIE SAOUDITE", "BAHRAIN": "BAHREIN", "JORDAN": "JORDANIE", "KUWAIT": "KOWEIT",
    # Afrique
    "MOROCCO": "MAROC", "TUNISIA": "TUNISIE", "ALGERIA": "ALGERIE", "SOUTH AFRICA": "AFRIQUE DU SUD",
    "IVORY COAST": "COTE D'IVOIRE", "COTE D IVOIRE": "COTE D'IVOIRE", "EGYPT": "EGYPTE",
    "MAURITIUS": "ILE MAURICE", "CAMEROON": "CAMEROUN",
}

# Nom affiché (avec ses accents) des pays les plus courants ; les autres : casse adoucie
COUNTRY_NAMES = {
    "SINGAPOUR": "Singapour", "THAILANDE": "Thaïlande", "JAPON": "Japon", "COREE DU SUD": "Corée du Sud",
    "TAIWAN": "Taïwan", "HONG KONG": "Hong Kong", "VIET NAM": "Viêt Nam", "MALAISIE": "Malaisie",
    "INDONESIE": "Indonésie", "PHILIPPINES": "Philippines", "CAMBODGE": "Cambodge", "LAOS": "Laos",
    "BIRMANIE": "Birmanie", "BRUNEI": "Brunei", "AUSTRALIE": "Australie",
    "NOUVELLE-ZELANDE": "Nouvelle-Zélande", "CHINE": "Chine", "INDE": "Inde", "FRANCE": "France",
    "ROYAUME-UNI": "Royaume-Uni", "ALLEMAGNE": "Allemagne", "BELGIQUE": "Belgique",
    "PAYS-BAS": "Pays-Bas", "LUXEMBOURG": "Luxembourg", "SUISSE": "Suisse", "IRLANDE": "Irlande",
    "AUTRICHE": "Autriche", "ESPAGNE": "Espagne", "ITALIE": "Italie", "PORTUGAL": "Portugal",
    "SUEDE": "Suède", "DANEMARK": "Danemark", "NORVEGE": "Norvège", "FINLANDE": "Finlande",
    "GRECE": "Grèce", "POLOGNE": "Pologne", "REPUBLIQUE TCHEQUE": "République tchèque",
    "ROUMANIE": "Roumanie", "HONGRIE": "Hongrie", "SLOVAQUIE": "Slovaquie", "CROATIE": "Croatie",
    "BULGARIE": "Bulgarie", "ESTONIE": "Estonie", "LITUANIE": "Lituanie", "LETTONIE": "Lettonie",
    "SLOVENIE": "Slovénie", "TURQUIE": "Turquie", "RUSSIE": "Russie", "BIELORUSSIE": "Biélorussie",
    "UKRAINE": "Ukraine",
    "ETATS-UNIS": "États-Unis", "CANADA": "Canada", "MEXIQUE": "Mexique", "BRESIL": "Brésil",
    "ARGENTINE": "Argentine", "CHILI": "Chili", "COLOMBIE": "Colombie", "PEROU": "Pérou",
    "COSTA RICA": "Costa Rica",
    "EMIRATS ARABES UNIS": "Émirats arabes unis", "ARABIE SAOUDITE": "Arabie saoudite",
    "QATAR": "Qatar", "ISRAEL": "Israël", "BAHREIN": "Bahreïn", "OMAN": "Oman", "JORDANIE": "Jordanie",
    "KOWEIT": "Koweït",
    "MAROC": "Maroc", "TUNISIE": "Tunisie", "ALGERIE": "Algérie", "AFRIQUE DU SUD": "Afrique du Sud",
    "SENEGAL": "Sénégal", "COTE D'IVOIRE": "Côte d'Ivoire", "KENYA": "Kenya", "EGYPTE": "Égypte",
    "ILE MAURICE": "Île Maurice", "CAMEROUN": "Cameroun", "CONGO": "Congo", "NIGERIA": "Nigeria",
    "GHANA": "Ghana",
}

# Variantes FR/EN des grandes villes VIE (pour que « Londres » matche « London », etc.)
_CITY_GROUPS: tuple[tuple[str, ...], ...] = (
    ("Singapour", "Singapore"), ("Londres", "London"), ("Bruxelles", "Brussels"),
    ("Genève", "Geneva"), ("Vienne", "Vienna"), ("Francfort", "Frankfurt"),
    ("Hambourg", "Hamburg"), ("Cologne", "Köln"), ("Varsovie", "Warsaw"),
    ("Bucarest", "Bucharest", "Bucuresti"), ("Barcelone", "Barcelona"),
    ("Milan", "Milano"), ("Rome", "Roma"), ("Turin", "Torino"), ("Lisbonne", "Lisbon", "Lisboa"),
    ("Athènes", "Athens"), ("Copenhague", "Copenhagen"), ("Anvers", "Antwerp"), ("Bâle", "Basel"),
    ("Pékin", "Beijing"), ("Canton", "Guangzhou"), ("Séoul", "Seoul"), ("Manille", "Manila"),
    ("Dubaï", "Dubai"), ("Abou Dabi", "Abu Dhabi"), ("Riyad", "Riyadh"),
    ("Le Caire", "Cairo"), ("Le Cap", "Cape Town"), ("Montréal", "Montreal"),
    ("Mexico", "Mexico City"), ("Moscou", "Moscow"), ("Saint-Pétersbourg", "Saint Petersburg"),
)


def _norm_place_key(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).upper().split())


_CITY_LOOKUP: dict[str, set[str]] = {}
for _grp in _CITY_GROUPS:
    _all = set(_grp)
    for _item in _grp:
        _CITY_LOOKUP[_norm_place_key(_item)] = _all


def iso_country(country: str | None) -> str | None:
    """« sg » → « SINGAPORE » ; si déjà un nom de pays, le laisse en majuscules."""
    s = (country or "").strip().upper()
    if not s:
        return None
    return ISO_COUNTRIES.get(s, s)


def country_key(country: str | None) -> str:
    """« Thaïlande », « THAILAND », « SG » → clé normalisée (majuscules, sans accents)."""
    s = _norm_place_key(country or "")
    if s in ISO_COUNTRIES:
        s = ISO_COUNTRIES[s]
    return COUNTRY_ALIASES.get(s, s)


def country_name(country: str | None) -> str:
    """« JAPAN », « JAPON » → « Japon » ; un pays inconnu garde son nom, casse adoucie."""
    key = country_key(country)
    if key in COUNTRY_NAMES:
        return COUNTRY_NAMES[key]
    s = (country or "").strip()
    return s.title() if s.isupper() and len(s) > 3 else s


def country_spellings(key: str) -> set[str]:
    """Toutes les façons connues d'écrire un pays : « COREE DU SUD » → {coree du sud, south korea, korea, coree…}."""
    names = {key} | {a for a, k in COUNTRY_ALIASES.items() if k == key}
    if key in COUNTRY_NAMES:
        names.add(COUNTRY_NAMES[key])
    return names


def city_spellings(name: str) -> set[str]:
    """Variantes FR/EN d'une ville (« Londres » → {'Londres', 'London'})."""
    k = _norm_place_key(name)
    out = set(_CITY_LOOKUP.get(k, ()))
    if name.strip():
        out.add(name.strip())
    return out


def is_country(word: str) -> bool:
    if len(word.strip()) <= 2:
        return False
    key = country_key(word)
    return key in COUNTRY_NAMES or key in COUNTRY_ALIASES.values()


def place_keys(country: str | None, city: str | None) -> list[str]:
    """Clés de recherche d'une estimation, de la plus précise à la plus large :
    « JAPON|TOKYO » puis « JAPON » (le montant varie selon la ville dans quelques pays)."""
    if not country:
        return []
    c = country_key(country)
    town = country_key(re.split(r"[,(]", city or "")[0])
    return [f"{c}|{town}", c] if town else [c]


def pay_of(o: Any, estimates: dict[str, float]) -> tuple[float | None, bool]:
    """(montant, estimé ?) pour une offre : le montant lu sur sa page, sinon celui de sa ville
    ou de son pays quand il y est unique."""
    if o["pay"]:
        return o["pay"], False
    for k in place_keys(o["country"], o["city"]):
        if k in estimates:
            return estimates[k], True
    return None, False


def eur(v: float | None, cents: bool = False) -> str:
    """4063.89 → « 4 064 € » (ou « 4 063,89 € »), espaces insécables à la française."""
    if v is None:
        return ""
    s = f"{v:,.2f}" if cents else f"{round(v):,}"
    return s.replace(",", " ").replace(".", ",") + " €"
