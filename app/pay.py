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

# Codes pays ISO 2 lettres (SmartRecruiters, etc.) → nom anglais reconnu par config.yaml
ISO_COUNTRIES = {
    "SG": "SINGAPORE", "TH": "THAILAND", "JP": "JAPAN", "KR": "SOUTH KOREA",
    "TW": "TAIWAN", "HK": "HONG KONG", "VN": "VIETNAM", "MY": "MALAYSIA",
    "ID": "INDONESIA", "PH": "PHILIPPINES", "KH": "CAMBODIA", "LA": "LAOS",
    "MM": "MYANMAR", "BN": "BRUNEI", "AU": "AUSTRALIA", "NZ": "NEW ZEALAND",
    "CN": "CHINA", "IN": "INDIA", "FR": "FRANCE", "DE": "GERMANY",
    "GB": "UNITED KINGDOM", "UK": "UNITED KINGDOM", "US": "UNITED STATES",
    "BE": "BELGIUM", "NL": "NETHERLANDS", "ES": "SPAIN", "IT": "ITALY",
    "CH": "SWITZERLAND", "CA": "CANADA", "LU": "LUXEMBOURG", "PL": "POLAND",
    "SE": "SWEDEN", "RO": "ROMANIA", "CZ": "CZECH REPUBLIC", "MA": "MOROCCO",
    "CG": "CONGO",
}

# Pays écrits en anglais par iAgora et les sites carrières → nom utilisé par Business France
COUNTRY_ALIASES = {
    "SINGAPORE": "SINGAPOUR", "THAILAND": "THAILANDE", "JAPAN": "JAPON",
    "SOUTH KOREA": "COREE DU SUD", "KOREA": "COREE DU SUD", "REPUBLIC OF KOREA": "COREE DU SUD",
    "COREE": "COREE DU SUD",
    "VIETNAM": "VIET NAM", "MALAYSIA": "MALAISIE", "INDONESIA": "INDONESIE", "CAMBODIA": "CAMBODGE",
    "MYANMAR": "BIRMANIE", "AUSTRALIA": "AUSTRALIE", "NEW ZEALAND": "NOUVELLE-ZELANDE",
    "NOUVELLE ZELANDE": "NOUVELLE-ZELANDE", "TAIWAN": "TAIWAN", "HONG KONG": "HONG KONG",
    "HONG-KONG": "HONG KONG", "PHILIPPINES": "PHILIPPINES", "CHINA": "CHINE", "INDIA": "INDE",
    "UNITED KINGDOM": "ROYAUME-UNI", "UNITED STATES": "ETATS-UNIS", "GERMANY": "ALLEMAGNE",
    "BELGIUM": "BELGIQUE", "NETHERLANDS": "PAYS-BAS", "SPAIN": "ESPAGNE", "ITALY": "ITALIE",
    "SWITZERLAND": "SUISSE",
}

# Nom affiché (avec ses accents) des pays les plus courants ; les autres : casse adoucie
COUNTRY_NAMES = {
    "SINGAPOUR": "Singapour", "THAILANDE": "Thaïlande", "JAPON": "Japon", "COREE DU SUD": "Corée du Sud",
    "TAIWAN": "Taïwan", "HONG KONG": "Hong Kong", "VIET NAM": "Viêt Nam", "MALAISIE": "Malaisie",
    "INDONESIE": "Indonésie", "PHILIPPINES": "Philippines", "CAMBODGE": "Cambodge", "LAOS": "Laos",
    "BIRMANIE": "Birmanie", "BRUNEI": "Brunei", "AUSTRALIE": "Australie",
    "NOUVELLE-ZELANDE": "Nouvelle-Zélande", "CHINE": "Chine", "INDE": "Inde", "FRANCE": "France",
}


def iso_country(country: str | None) -> str | None:
    """« sg » → « SINGAPORE » ; si déjà un nom de pays, le laisse en majuscules."""
    s = (country or "").strip().upper()
    if not s:
        return None
    return ISO_COUNTRIES.get(s, s)


def country_key(country: str | None) -> str:
    """« Thaïlande », « THAILAND », « SG » → clé normalisée (majuscules, sans accents)."""
    s = unicodedata.normalize("NFKD", country or "")
    s = " ".join("".join(c for c in s if not unicodedata.combining(c)).upper().split())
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
