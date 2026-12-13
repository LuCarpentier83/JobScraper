"""Source générique : une page HTML + des sélecteurs CSS."""
from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from .base import Source, SourceError, clean, looks_like_vie


class HtmlSource(Source):
    kind = "html"

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        url = self.cfg["url"]
        r = await client.get(url)
        if r.status_code >= 400:
            raise SourceError(f"GET {url} → HTTP {r.status_code}")
        soup = BeautifulSoup(r.text, "html.parser")
        items = soup.select(self.cfg["item_selector"])
        out = []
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
            ext = hashlib.sha1(href.encode()).hexdigest()[:16]
            out.append(self.offer(ext, title=title, company=self.cfg.get("company", self.name),
                                  city=loc, country=self.cfg.get("country"), url=href, raw={"href": href}))
        if not items:
            raise SourceError("Aucun élément trouvé : le sélecteur 'item_selector' ne correspond plus à la page")
        return out
