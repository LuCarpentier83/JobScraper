"""Socle commun des sources d'offres."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36 VIE-Watch/1.0 (usage personnel)"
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


def clean(text: Any) -> str | None:
    if text is None:
        return None
    s = re.sub(r"\s+", " ", str(text)).strip(" -– ")
    return s or None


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
        return o

    # La source sait-elle lire l'indemnité mensuelle sur ses pages de détail ?
    has_pay = False

    async def pay_for(self, external_ids: list[str]) -> dict[str, float]:
        """Indemnités mensuelles (€) des offres données, lues sur leur page de détail. Facultatif."""
        return {}

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        raise NotImplementedError

    async def enrich(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> None:
        """Complète (description, pays…) les offres nouvelles. Facultatif."""
        return None


async def request_json(client: httpx.AsyncClient, method: str, url: str, *, retries: int = 3,
                       **kw: Any) -> Any:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            r = await client.request(method, url, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as e:
            last = e
            if isinstance(e, httpx.HTTPStatusError) and e.response is not None \
                    and 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                break  # inutile d'insister sur une 4xx
            await asyncio.sleep(2 * (attempt + 1))
    raise SourceError(f"{method} {url} → {last}")
