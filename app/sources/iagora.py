"""iAgora (www.iagora.com/work/en/VIE) : agrégateur d'offres VIE.

Il reprend des VIE publiées sur les sites carrières des entreprises (Airbus, Air Liquide,
STMicroelectronics…), y compris celles dont le site refuse les robots. Le catalogue VIE complet
tient en quelques pages de 50 offres (≈ 370 en déc. 2026), lues en entier à chaque scan ;
le tri par destination se fait ensuite dans le calcul de la note, comme pour les autres sources.

Les cartes masquent l'entreprise : on la lit sur la page de détail (balise <title>
« Titre at Entreprise - Ville | iAgora.com »), avec la description complète,
la durée et le mois de début.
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


MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def _months(text: str | None) -> int | None:
    """« 24 months », « 1 year », « 18 mois » → nombre de mois (6 à 24 plausibles pour un VIE)."""
    m = re.search(r"(\d{1,2})\s*(months?|mois|years?|ans?)\b", (text or "").replace("\xa0", " "), re.I)
    if not m:
        return None
    n = int(m.group(1)) * (12 if m.group(2).lower().startswith(("y", "an")) else 1)
    return n if 6 <= n <= 24 else None


def _start(text: str | None) -> str | None:
    """« Mar 2027 » → « 2027-03 » (mois seulement : iAgora ne donne pas le jour)."""
    m = re.search(r"\b([A-Za-z]{3})[a-z]*\.?\s+(20\d\d)\b", text or "")
    if m and m.group(1).lower() in MONTHS:
        return f"{m.group(2)}-{MONTHS[m.group(1).lower()]:02d}"
    return None


def parse_detail(html: bytes | str) -> dict[str, Any]:
    """Page d'une offre → entreprise, description complète, durée, début.

    La description est le bloc div#jobdesc (le 1er paragraphe n'est que l'étiquette
    « Job Description: »). Durée et début sont dans le tableau des caractéristiques :
    <th class="spec">Job duration:</th><td class="desc">24 months</td>."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    info: dict[str, Any] = {}
    if soup.title:
        m = TITLE_RE.match(soup.title.get_text(" ", strip=True))
        if m:
            info["company"] = clean(m.group("company"))
    box = soup.select_one("#jobdesc")
    if box is None:  # ancienne mise en page : le paragraphe qui suit l'étiquette
        label = soup.find(string=re.compile(r"Job Description|Description du poste"))
        box = (label.find_parent("div") or label.find_parent("p")) if label else None
    if box is not None:
        text = clean(box.get_text(" ", strip=True))
        text = re.sub(r"^(Job Description|Description du poste)\s*:\s*", "", text or "")
        if text:
            info["description"] = text
    specs = {}
    for th in soup.select("th.spec"):
        td = th.find_next_sibling("td")
        if td:
            specs[clean(th.get_text(" ", strip=True)).rstrip(":").strip().lower()] = clean(td.get_text(" ", strip=True))
    if (d := _months(specs.get("job duration"))):
        info["duration"] = d
    if (st := _start(specs.get("job starts"))):
        info["start_date"] = st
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
                if isinstance(e, httpx.HTTPStatusError) and e.response is not None \
                        and 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                    break  # inutile d'insister sur une 404/403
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

    # Offres déjà connues de tes destinations dont la page n'a jamais été lue (ou sans entreprise,
    # ou sans durée) : 10 pages par scan, même pause
    backfill_limit = 10
    detail_gives_company = True
    detail_gives_duration = True

    async def details_for(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for o in offers:
            if not o.get("url"):
                continue
            try:
                out[o["external_id"]] = parse_detail(await self._get(client, o["url"]))
            except SourceError:
                pass
            await asyncio.sleep(self.detail_pause)
        return out

    async def enrich(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> None:
        # Les offres arrivent triées par note : on lit d'abord les plus prometteuses
        for o in offers[: self.max_enrich]:
            try:
                info = parse_detail(await self._get(client, o["url"]))
            except SourceError:
                continue
            for k in ("company", "description", "duration", "start_date"):
                o[k] = info.get(k) or o.get(k)
            await asyncio.sleep(self.detail_pause)
