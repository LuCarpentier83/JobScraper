"""Socle commun des sources d'offres."""
from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from html import unescape
from typing import Any, AsyncIterator

import httpx

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36 VIE-Scraper/1.0 (usage personnel)"
)

# « VIE » en majuscules (pas « vie » = la vie), V.I.E, ou la formule longue.
VIE_RE = re.compile(r"\bV\.?\s?I\.?\s?E\b\.?")
VIE_LONG_RE = re.compile(
    r"volontariat international|international volunteer|volunteer for international|"
    r"international internship program|\bVIE\b contract",
    re.I,
)


def looks_like_vie(*texts: str | None) -> bool:
    for t in texts:
        if not t:
            continue
        if VIE_RE.search(t) or VIE_LONG_RE.search(t):
            return True
    return False


def contract_of(o: Any) -> str:
    """« vie », ou « local » : poste d'une page HTML (chambre de commerce) qui ne parle nulle part de VIE.
    Business France et iAgora ne publient que des VIE ; les sites carrières sont déjà filtrés sur leur titre."""
    o = dict(o)
    if o.get("kind") == "html" and not looks_like_vie(o.get("title"), o.get("description")):
        return "local"
    return "vie"


def clean(text: Any) -> str | None:
    if text is None:
        return None
    s = re.sub(r"\s+", " ", str(text)).strip(" -– ")
    return s or None


def tidy(text: str | None) -> str | None:
    """Répare un texte mal publié : « &nbsp; » ou « &amp; » affichés tels quels, parenthèses vides."""
    if not text:
        return text
    return re.sub(r"\s*\(\s*\)", "", unescape(text).replace("\xa0", " ")).strip()


def strip_html(html: str | None) -> str | None:
    if not html:
        return None
    from bs4 import BeautifulSoup
    return clean(BeautifulSoup(html, "html.parser").get_text(" "))


def relative_date(text: str | None) -> str | None:
    """« Posted 3 Days Ago », « Publié aujourd'hui »… → date ISO approximative."""
    if not text:
        return None
    t = text.lower()
    today = datetime.now(timezone.utc).date()
    if "today" in t or "aujourd" in t:
        return today.isoformat()
    if "yesterday" in t or "hier" in t:
        return (today - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*(day|jour)", t)
    if m:
        return (today - timedelta(days=int(m.group(1)))).isoformat()
    return None


def parse_eur(text: str | None) -> float | None:
    """« 4063.89 », « 4 063,89 », « 4.063,89 » → 4063.89 (indemnité mensuelle en euros)."""
    if not text:
        return None
    s = re.sub(r"[\s  ]", "", str(text)).rstrip(".,")
    if "," in s and "." in s:                       # le premier signe sépare les milliers
        s = s.replace("." if s.index(".") < s.index(",") else ",", "")
    s = s.replace(",", ".")
    if s.count(".") == 1 and len(s.split(".")[1]) == 3:
        s = s.replace(".", "")                      # « 4.063 » : séparateur de milliers
    try:
        v = float(s)
    except ValueError:
        return None
    return round(v, 2) if 300 <= v <= 20000 else None  # garde-fou : montant mensuel plausible


# Durée de mission : « V.I.E. - 12 months », « for 24 months », « durée : 18 mois », « 12-month VIE »
_DUR_TITLE = re.compile(r"(?<!\d)(\d{1,2})\s*-?\s*(?:months?|mois)\b", re.I)
_DUR_DESC = re.compile(
    r"(?:dur[ée]e|duration|period of|for|pour)\s*:?\s*(?:a\s+|an?\s+|une?\s+)?(\d{1,2})[\s-]*(?:months?|mois)\b"
    r"|(\d{1,2})[\s-]*(?:months?|mois)\s*(?:VIE|V\.I\.E|contract|mission|contrat|assignment)", re.I)


def guess_duration(title: str | None, description: str | None) -> int | None:
    """Durée (mois) écrite dans le titre, sinon dans une tournure explicite de la description.
    Seules les valeurs plausibles pour un VIE (6 à 24 mois) sont gardées."""
    for rx, text in ((_DUR_TITLE, title), (_DUR_DESC, description)):
        for m in rx.finditer(text or ""):
            n = int(next(g for g in m.groups() if g))
            if 6 <= n <= 24:
                return n
    return None


def looks_truncated(text: str | None) -> bool:
    """Extrait de carte coupé (« … » ou « ... » à la fin) plutôt que l'offre complète."""
    return bool(text) and text.rstrip().endswith(("...", "…"))


class SourceError(RuntimeError):
    pass


class Source:
    """Une source = une méthode `fetch` qui renvoie des offres normalisées.

    Offre normalisée (dict) :
      uid, kind, source, external_id, title, company, city, country, duration,
      start_date, published_at, url, description, tags, candidates, views, raw
    """

    kind = "base"
    # nombre max de pages de détail à récupérer par scan (offres nouvelles uniquement)
    max_enrich = 25

    def __init__(self, name: str, cfg: dict[str, Any]):
        self.name = name
        self.cfg = cfg

    def offer(self, external_id: str, **kw: Any) -> dict[str, Any]:
        o = {
            "uid": f"{self.name}:{external_id}",
            "kind": self.kind,
            "source": self.name,
            "external_id": str(external_id),
            "title": "",
            "company": None, "city": None, "country": None, "duration": None,
            "start_date": None, "published_at": None, "url": None, "description": None,
            "tags": [], "candidates": None, "views": None, "pay": None, "raw": {},
        }
        o.update(kw)
        # après le calcul de external_id : l'identifiant d'une offre déjà connue ne change pas
        o["title"], o["description"] = tidy(o["title"]), tidy(o["description"])
        return o

    # Complément des offres déjà connues, quelques-unes par scan (voir Runner.backfill_details) :
    # pages de détail lues au plus par scan, et ce qui manque pour qu'une offre vaille d'être relue.
    backfill_limit = 0
    detail_gives_pay = False
    detail_gives_company = False

    @asynccontextmanager
    async def session(self) -> AsyncIterator[None]:
        """Contexte facultatif autour d'un scan (ex. réutiliser un navigateur)."""
        yield

    async def details_for(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """{external_id: {description, company, pay, published_at…}} lus sur les pages de détail
        des offres données ({external_id, url}). Facultatif ; une page illisible est simplement absente."""
        return {}

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        raise NotImplementedError

    async def enrich(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> None:
        """Complète (description, pays…) les offres nouvelles. Facultatif."""
        return None


async def request_response(client: httpx.AsyncClient, method: str, url: str, *, retries: int = 3,
                           **kw: Any) -> httpx.Response:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            r = await client.request(method, url, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
            r.raise_for_status()
            return r
        except httpx.HTTPError as e:
            last = e
            if isinstance(e, httpx.HTTPStatusError) and e.response is not None \
                    and 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                break  # inutile d'insister sur une 4xx
            await asyncio.sleep(2 * (attempt + 1))
    raise SourceError(f"{method} {url} → {last}")


async def request_json(client: httpx.AsyncClient, method: str, url: str, *, retries: int = 3,
                       **kw: Any) -> Any:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            r = await request_response(client, method, url, retries=1, **kw)
            return r.json()
        except (SourceError, ValueError) as e:
            last = e
            if isinstance(e, SourceError) and "HTTP 4" in str(e) and "HTTP 429" not in str(e):
                break
            await asyncio.sleep(2 * (attempt + 1))
    raise SourceError(f"{method} {url} → {last}")
