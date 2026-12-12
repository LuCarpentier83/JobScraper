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

# Pays écrits en anglais par iAgora et les sites carrières → nom utilisé par Business France
COUNTRY_ALIASES = {
    "SINGAPORE": "SINGAPOUR", "THAILAND": "THAILANDE", "JAPAN": "JAPON",
    "SOUTH KOREA": "COREE DU SUD", "KOREA": "COREE DU SUD", "REPUBLIC OF KOREA": "COREE DU SUD",
    "VIETNAM": "VIET NAM", "MALAYSIA": "MALAISIE", "INDONESIA": "INDONESIE", "CAMBODIA": "CAMBODGE",
    "MYANMAR": "BIRMANIE", "AUSTRALIA": "AUSTRALIE", "NEW ZEALAND": "NOUVELLE-ZELANDE",
    "TAIWAN": "TAIWAN", "HONG KONG": "HONG KONG", "PHILIPPINES": "PHILIPPINES",
}


def country_key(country: str | None) -> str:
    """« Thaïlande », « THAILAND » → « THAILANDE » (majuscules, sans accents, alias anglais)."""
    s = unicodedata.normalize("NFKD", country or "")
    s = " ".join("".join(c for c in s if not unicodedata.combining(c)).upper().split())
    return COUNTRY_ALIASES.get(s, s)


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
