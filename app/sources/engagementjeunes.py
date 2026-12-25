"""Engagement Jeunes (engagement-jeunes.com) : portail de recrutement de grands groupes et de PME.

Il diffuse aussi les VIE d'entreprises dont le site carrière refuse les robots (Michelin, Suez/Safege…).
Son robots.txt autorise tout. La liste filtrée sur le contrat VIE est en HTML ; `pagination=N` renvoie
les N premières offres : une première page pour connaître le total, une seconde pour tout lire.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from ..pay import is_country
from .base import Source, SourceError, clean, request_response, strip_html

SITE = "https://www.engagement-jeunes.com"
LIST_URL = SITE + "/fr/offres-emploi.html?contrat[]=6"            # 6 = Volontariat International en Entreprise
ALL_URL = SITE + "/fr/postes/liste/mode/recherche.html?contrat[]=6&pagination={n}"

ID_RE = re.compile(r"/detail-offre/(\d+)")
DATE_RE = re.compile(r"Publi[ée]+e? le\s*(\d{2})/(\d{2})/(\d{4})", re.I)
DURATION_RE = re.compile(r"V\.?I\.?E\.?\)?\s*\(\s*(\d{1,2})\s*mois\s*\)", re.I)


def split_place(text: str | None) -> tuple[str | None, str | None]:
    """« Bangkok, Thaïlande » → (ville, pays) ; « Hanoi » → (ville, None) ; « Belgique » → (None, pays)."""
    s = clean(text)
    if not s:
        return None, None
    if "," in s:
        city, country = s.rsplit(",", 1)
        return clean(city), clean(country)
    return (None, s) if is_country(s) else (s, None)


def parse_listing(html: str) -> tuple[list[dict[str, Any]], int | None]:
    """Page de résultats → (offres VIE, total annoncé)."""
    soup = BeautifulSoup(html, "html.parser")
    head = soup.select_one(".nb-results")
    digits = re.sub(r"\D", "", head.get_text()) if head else ""
    out: list[dict[str, Any]] = []
    for card in soup.select("article"):
        a = card.select_one("a[href*='/detail-offre/']")
        m = ID_RE.search(a["href"]) if a else None
        if not m:
            continue
        specs = {clean(dt.get_text()): clean(dd.get_text(" ")) for dt in card.select("dt")
                 if (dd := dt.find_next_sibling("dd"))}
        if "V.I.E" not in (specs.get("Contrat") or ""):
            continue
        company = card.select_one("h2 + p")
        d = DATE_RE.search(card.get_text(" "))
        city, country = split_place(specs.get("Localisation"))
        out.append({"id": m.group(1), "url": urljoin(SITE, a["href"]), "title": clean(a.get_text(" ")),
                    "company": clean(company.get_text(" ")) if company else None, "city": city, "country": country,
                    "published_at": f"{d.group(3)}-{d.group(2)}-{d.group(1)}" if d else None})
    return out, int(digits) if digits else None


def parse_detail(html: str) -> dict[str, Any]:
    """Fiche d'une offre → description (bloc JobPosting, données lisibles par les moteurs) et durée."""
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, Any] = {}
    for sc in soup.select("script[type='application/ld+json']"):
        try:
            data = json.loads(sc.string or "{}", strict=False)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("@type") == "JobPosting":
            if desc := strip_html(data.get("description")):
                out["description"] = desc
    if m := DURATION_RE.search(clean(soup.get_text(" ")) or ""):
        out["duration"] = int(m.group(1))
    return out


class EngagementJeunesSource(Source):
    kind = "engagementjeunes"
    max_offers = 3000       # garde-fou
    max_enrich = 20
    detail_pause = 1.0
    backfill_limit = 10
    detail_gives_duration = True

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        r = await request_response(client, "GET", LIST_URL, follow_redirects=True)
        cards, total = parse_listing(r.text)
        if total and len(cards) < total:
            await asyncio.sleep(self.detail_pause)
            # marge : le total peut bouger entre les deux lectures
            r = await request_response(client, "GET", ALL_URL.format(n=min(total + 50, self.max_offers)),
                                       follow_redirects=True)
            cards, total = parse_listing(r.text)
        if not cards:
            raise SourceError("Aucune offre lue sur Engagement Jeunes (mise en page changée ?)")
        seen: dict[str, dict[str, Any]] = {}
        for c in cards:
            if c["title"]:
                seen.setdefault(c["id"], self.offer(c["id"], **{k: v for k, v in c.items() if k != "id"}))
        if total and len(seen) < 0.9 * min(total, self.max_offers):
            raise SourceError(f"Lecture incomplète : {len(seen)} offres lues sur {total} annoncées")
        return list(seen.values())

    async def details_for(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for o in offers:
            if not o.get("url"):
                continue
            try:
                r = await request_response(client, "GET", o["url"], retries=1, follow_redirects=True)
                out[o["external_id"]] = parse_detail(r.text)
            except SourceError:
                pass
            await asyncio.sleep(self.detail_pause)
        return out

    async def enrich(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> None:
        todo = offers[: self.max_enrich]   # triées par note : les plus prometteuses d'abord
        details = await self.details_for(client, todo)
        for o in todo:
            for k, v in details.get(o["external_id"], {}).items():
                o[k] = v or o.get(k)
