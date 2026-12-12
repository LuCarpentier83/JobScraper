"""iAgora (www.iagora.com/work/en/VIE) : agrégateur d'offres VIE.

Il reprend des VIE publiées sur les sites carrières des entreprises (Airbus, Air Liquide,
STMicroelectronics…), y compris celles dont le site refuse les robots. Le catalogue VIE complet
tient en quelques pages de 50 offres (≈ 370 en déc. 2026), lues en entier à chaque scan ;
le tri par destination se fait ensuite dans le calcul de la note, comme pour les autres sources.

Les cartes masquent l'entreprise : on la lit sur la page de détail (balise <title>
« Titre at Entreprise - Ville | iAgora.com »), avec la description complète.
robots.txt autorise /work/ ; on espace les requêtes (pause entre chaque page).
"""
from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx

from .base import Source, SourceError, clean

BASE = "https://www.iagora.com/work/en/VIE"
PAGE_SIZE = 50

# Drapeau de la carte (flag_xx.gif) → pays, en anglais pour que les zones de config.yaml le reconnaissent
FLAGS = {
    "sg": "SINGAPORE", "th": "THAILAND", "vn": "VIETNAM", "my": "MALAYSIA", "id": "INDONESIA",
    "ph": "PHILIPPINES", "kh": "CAMBODIA", "la": "LAOS", "mm": "MYANMAR", "bn": "BRUNEI",
    "jp": "JAPAN", "kr": "SOUTH KOREA", "tw": "TAIWAN", "hk": "HONG KONG",
    "au": "AUSTRALIA", "nz": "NEW ZEALAND", "cn": "CHINA", "in": "INDIA",
    "fr": "FRANCE", "de": "GERMANY", "uk": "UNITED KINGDOM", "gb": "UNITED KINGDOM", "us": "UNITED STATES",
    "ca": "CANADA", "be": "BELGIUM", "nl": "NETHERLANDS", "es": "SPAIN", "it": "ITALY", "ch": "SWITZERLAND",
}
TITLE_RE = re.compile(r"^(?P<title>.*) at (?P<company>.+?) - (?P<place>.+?) \| iAgora", re.S)


def parse_listing(html: bytes | str) -> list[dict[str, Any]]:
    """Cartes d'une page de liste → dicts bruts (id, titre, ville, pays, tags, extrait)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for d in soup.select("div.listings-inner"):
        a = d.select_one("a[href*='/offer/']")
        if not a or not a.get("href"):
            continue
        href = a["href"]
        m = re.search(r"/(\d+)/?$", href)
        if not m:
            continue
        flag = d.select_one("img.flag")
        code = ""
        if flag and flag.get("src"):
            fm = re.search(r"flag_([a-z]{2})\.", flag["src"])
            code = fm.group(1) if fm else ""
        line2 = d.select_one(".line2")
        parts = [clean(p) for p in (line2.get_text(" ", strip=True) if line2 else "").split("|")]
        city = parts[1] if len(parts) > 1 else None
        tags_el = d.select_one(".tags")
        tags = [t for t in (clean(x) for x in (tags_el.get_text() if tags_el else "").split(","))
                if t and t.upper() not in ("V.I.E.", "VIE")]
        snip = d.select_one(".snip")
        excerpt = clean(snip.get_text(" ", strip=True)) if snip else None
        if excerpt:
            excerpt = excerpt.strip("«»\"“” ")
        out.append({"id": m.group(1), "href": href, "title": clean(a.get_text(" ", strip=True)),
                    "city": city, "flag": code, "tags": tags, "excerpt": excerpt})
    return out


def parse_detail(html: bytes | str) -> dict[str, Any]:
    """Page d'une offre → entreprise et description complète."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    info: dict[str, Any] = {}
    if soup.title:
        m = TITLE_RE.match(soup.title.get_text(" ", strip=True))
        if m:
            info["company"] = clean(m.group("company"))
    label = soup.find(string=re.compile(r"Job Description|Description du poste"))
    if label:
        p = label.find_parent("p") or label.find_parent()
        text = clean(p.get_text(" ", strip=True)) if p else None
        if text:
            info["description"] = re.sub(r"^(Job Description|Description du poste)\s*:\s*", "", text)
    return info


class IagoraSource(Source):
    kind = "iagora"
    max_pages = 30          # garde-fou : ≈ 1 500 offres
    page_pause = 2.0        # secondes entre deux pages
    max_enrich = 30
    detail_pause = 1.5

    async def _get(self, client: httpx.AsyncClient, url: str) -> bytes:
        last: Exception | None = None
        for attempt in range(3):
            try:
                r = await client.get(url, follow_redirects=True)
                if r.status_code == 429 or r.status_code >= 500:
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                r.raise_for_status()
                return r.content
            except httpx.HTTPError as e:
                last = e
                await asyncio.sleep(5 * (attempt + 1))
        raise SourceError(f"GET {url} → {last}")

    def normalize(self, c: dict[str, Any]) -> dict[str, Any]:
        country = FLAGS.get(c["flag"], c["flag"].upper() or None)
        return self.offer(
            c["id"],
            title=c["title"],
            city=c["city"],
            country=country,
            url=c["href"],
            description=c["excerpt"],
            tags=c["tags"][:4],
            raw={"flag": c["flag"]},
        )

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        for page in range(self.max_pages):
            url = BASE + (f"?offset={page * PAGE_SIZE}" if page else "")
            cards = parse_listing(await self._get(client, url))
            if not cards:
                break
            for c in cards:
                seen.setdefault(c["id"], self.normalize(c))
            if len(cards) < PAGE_SIZE:
                break
            await asyncio.sleep(self.page_pause)
        if not seen:
            raise SourceError("aucune offre lue sur iAgora (structure de la page changée ?)")
        return list(seen.values())

    async def enrich(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> None:
        # Les offres arrivent triées par note : on lit d'abord les plus prometteuses
        for o in offers[: self.max_enrich]:
            try:
                info = parse_detail(await self._get(client, o["url"]))
            except SourceError:
                continue
            o["company"] = info.get("company") or o["company"]
            o["description"] = info.get("description") or o["description"]
            await asyncio.sleep(self.detail_pause)
