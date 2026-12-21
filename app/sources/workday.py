"""Sites carrières hébergés sur Workday (xxx.wdN.myworkdayjobs.com/Site).

Workday expose une API JSON publique utilisée par la page elle-même :
  POST https://{host}/wday/cxs/{tenant}/{site}/jobs
"""
from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from .base import Source, SourceError, clean, looks_like_vie, relative_date, request_json, strip_html

LOCALE_RE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")


class WorkdaySource(Source):
    kind = "workday"
    page_size = 20
    max_results = 300

    def __init__(self, name: str, cfg: dict[str, Any]):
        super().__init__(name, cfg)
        raw_url = str(cfg.get("url") or "").strip()
        u = urlparse(raw_url)
        host = (u.hostname or "").lower()
        if (
            u.scheme not in ("http", "https")
            or u.username or u.password
            or not host.endswith(".myworkdayjobs.com")
            or host == ".myworkdayjobs.com"
        ):
            raise SourceError(f"{raw_url} n'est pas une URL myworkdayjobs.com valide")
        self.host = host + (f":{u.port}" if u.port else "")
        self.tenant = str(cfg.get("tenant") or host.split(".")[0])
        parts = [p for p in u.path.split("/") if p and not LOCALE_RE.match(p)]
        if not parts:
            raise SourceError("Nom du site Workday introuvable dans l'URL")
        self.site = str(cfg.get("site") or parts[0])
        self.api = f"https://{self.host}/wday/cxs/{self.tenant}/{self.site}"
        self.search_terms: list[str] = cfg.get("search", ["VIE", "V.I.E"])

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        for term in self.search_terms:
            offset = 0
            while offset < self.max_results:
                data = await request_json(
                    client, "POST", f"{self.api}/jobs",
                    json={"appliedFacets": {}, "limit": self.page_size, "offset": offset, "searchText": term},
                    headers={"Accept": "application/json", "Content-Type": "application/json"},
                )
                posts = (data or {}).get("jobPostings") or []
                for p in posts:
                    path = p.get("externalPath")
                    title = clean(p.get("title"))
                    if not path or not title or path in seen:
                        continue
                    if not looks_like_vie(title):
                        continue
                    seen[path] = self.offer(
                        path.rsplit("_", 1)[-1] if "_" in path else path.strip("/"),
                        title=title,
                        company=self.cfg.get("company", self.name),
                        city=clean(p.get("locationsText")),
                        published_at=relative_date(p.get("postedOn")),
                        url=f"https://{self.host}/{self.site}{path}",
                        raw={**p, "_path": path},
                    )
                total = (data or {}).get("total") or 0
                offset += self.page_size
                if not posts or offset >= total:
                    break
                await asyncio.sleep(0.5)
        return list(seen.values())

    async def enrich(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> None:
        for o in offers[: self.max_enrich]:
            path = o["raw"].get("_path")
            try:
                d = await request_json(client, "GET", f"{self.api}{path}",
                                       headers={"Accept": "application/json"}, retries=1)
            except SourceError:
                continue
            info = (d or {}).get("jobPostingInfo") or {}
            o["description"] = strip_html(info.get("jobDescription")) or o["description"]
            country = info.get("country") or {}
            if isinstance(country, dict) and country.get("descriptor"):
                o["country"] = clean(country["descriptor"]).upper()
            if info.get("location"):
                o["city"] = clean(info["location"])
            if info.get("startDate"):
                o["published_at"] = str(info["startDate"])[:10]
            await asyncio.sleep(0.4)
