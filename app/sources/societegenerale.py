"""Société Générale (careers.societegenerale.com/en/Technical/all-job-offers).

La page publique liste toutes les offres en HTML pur (autorisée par robots.txt),
avec un bloc `div[data-offer-id]` par poste et le contrat (« International Volunteer Program »).
Les nouvelles offres sont complétées par le JSON-LD `JobPosting` de leur page de détail.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from .base import Source, SourceError, clean, looks_like_vie, request_response, strip_html

DEFAULT_URL = "https://careers.societegenerale.com/en/Technical/all-job-offers"


def _split_place(text: str | None) -> tuple[str | None, str | None]:
    """« Hong Kong, Hong Kong » ou « Luxembourg, Luxembourg » ou « Czech Republic » → (ville, pays)."""
    s = clean(text)
    if not s:
        return None, None
    if "," in s:
        city, country = s.rsplit(",", 1)
        return clean(city), clean(country)
    return None, s


def parse_listing(html: str, base_url: str = DEFAULT_URL) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("div[data-offer-id]")
    if not cards:
        raise SourceError("Aucune offre trouvée sur Société Générale (mise en page changée ?)")
    out: list[dict[str, Any]] = []
    for card in cards:
        oid = clean(card.get("data-offer-id"))
        a = card.select_one("a[href]")
        if not oid or not a:
            continue
        title = clean(a.get_text(" "))
        href = urljoin(base_url, a["href"])
        spans = [clean(sp.get_text(" ")) or "" for sp in card.select(".tags span.nobreak")]
        loc_text = spans[0] if spans else None
        contract = spans[1] if len(spans) > 1 else ""
        if not title or not (looks_like_vie(title, contract)):
            continue
        city, country = _split_place(loc_text)
        bu = clean(card.get("data-offer-bu-name"))
        entity = clean(card.get("data-offer-term-entity"))
        out.append({
            "id": oid, "title": title, "url": href, "city": city, "country": country,
            "tags": [t for t in (bu,) if t], "entity": entity, "contract": contract,
        })
    return out


def parse_detail(html: str) -> dict[str, Any]:
    """Lit le bloc JSON-LD JobPosting d'une fiche Société Générale → description, date de publication."""
    soup = BeautifulSoup(html, "html.parser")
    for sc in soup.select("script[type='application/ld+json']"):
        try:
            data = json.loads(sc.string or sc.get_text() or "{}")
        except ValueError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                out: dict[str, Any] = {}
                desc = strip_html(item.get("description"))
                if desc:
                    out["description"] = desc
                if item.get("datePosted"):
                    out["published_at"] = str(item["datePosted"])[:10]
                return out
    return {}


class SocieteGeneraleSource(Source):
    kind = "societegenerale"
    max_enrich = 20
    detail_pause = 0.6

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        url = self.cfg.get("url", DEFAULT_URL)
        r = await request_response(client, "GET", url)
        seen: dict[str, dict[str, Any]] = {}
        for item in parse_listing(r.text, url):
            seen.setdefault(item["id"], self.offer(
                item["id"],
                title=item["title"],
                company=self.cfg.get("company", self.name),
                city=item["city"],
                country=item["country"],
                url=item["url"],
                tags=item["tags"],
                raw={"entity": item["entity"], "contract": item["contract"]},
            ))
        return list(seen.values())

    async def enrich(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> None:
        for o in offers[: self.max_enrich]:
            if not o.get("url"):
                continue
            try:
                r = await request_response(client, "GET", o["url"], retries=1)
            except SourceError:
                continue
            info = parse_detail(r.text)
            if info.get("description"):
                o["description"] = info["description"]
            if info.get("published_at"):
                o["published_at"] = info["published_at"]
            await asyncio.sleep(self.detail_pause)
