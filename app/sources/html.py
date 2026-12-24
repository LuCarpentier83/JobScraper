"""Source générique : une page HTML + des sélecteurs CSS."""
from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import urljoin

import httpx
import soupsieve
from bs4 import BeautifulSoup

from ..notify import safe_scrape_url
from .base import Source, SourceError, clean, looks_like_vie, request_response


class HtmlSource(Source):
    kind = "html"

    def __init__(self, name: str, cfg: dict[str, Any]):
        super().__init__(name, cfg)
        url = safe_scrape_url(cfg.get("url"))
        if not url:
            raise SourceError(f"URL HTML invalide ou privée : {cfg.get('url')!r}")
        sel = str(cfg.get("item_selector") or "").strip()
        if not sel:
            raise SourceError("Sélecteur CSS 'item_selector' manquant")
        for key in ("item_selector", "title_selector", "link_selector", "location_selector"):
            val = cfg.get(key)
            if val:
                try:
                    soupsieve.compile(str(val))
                except Exception as e:
                    raise SourceError(f"Sélecteur CSS invalide ({key}) : {e}") from None
        self.url = url

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        url = self.url
        r = await request_response(client, "GET", url)
        soup = BeautifulSoup(r.text, "html.parser")
        items = soup.select(self.cfg["item_selector"])
        seen: dict[str, dict[str, Any]] = {}
        require_vie = self.cfg.get("require_vie_in_title", True)
        for it in items:
            t_el = it.select_one(self.cfg.get("title_selector", "a")) or it
            title = clean(t_el.get_text(" "))
            a = it.select_one(self.cfg.get("link_selector", "a")) or (it if it.name == "a" else None)
            href = urljoin(url, a["href"]) if a is not None and a.has_attr("href") else url
            if not title or (require_vie and not looks_like_vie(title)):
                continue
            loc_sel = self.cfg.get("location_selector")
            loc = clean(it.select_one(loc_sel).get_text(" ")) if loc_sel and it.select_one(loc_sel) else None
            comp_sel = self.cfg.get("company_selector")
            comp_el = it.select_one(comp_sel) if comp_sel else None
            company = clean(comp_el.get_text(" ")) if comp_el else self.cfg.get("company", self.name)
            date_sel = self.cfg.get("date_selector")
            date_el = it.select_one(date_sel) if date_sel else None
            published = None
            if date_el is not None:
                published = clean(date_el.get("datetime") or date_el.get_text(" "))
            desc_sel = self.cfg.get("description_selector")
            desc_el = it.select_one(desc_sel) if desc_sel else None
            desc = clean(desc_el.get_text(" ")) if desc_el else None
            if desc and company and desc.startswith(company):
                desc = None
            key = f"{href}#{title}" if href == url else href
            ext = hashlib.sha1(key.encode()).hexdigest()[:16]
            seen.setdefault(
                ext,
                self.offer(
                    ext,
                    title=title,
                    company=company,
                    city=loc,
                    country=self.cfg.get("country"),
                    published_at=published,
                    description=desc,
                    url=href,
                    raw={"href": href},
                ),
            )
        if not items:
            raise SourceError("Aucun élément trouvé : le sélecteur 'item_selector' ne correspond plus à la page")
        return list(seen.values())
