"""Sites carrières sous Phenom (ex. careers.thalesgroup.com/global/en).

La page de recherche `{url}/search-results?keywords=VIE&from=N` embarque ses résultats
(10 par page) dans l'objet JavaScript `phApp.ddo`. La recherche est approximative
(« cycle de vie » remonte aussi) mais les vrais VIE arrivent en tête : on tourne les pages
jusqu'à une page sans aucun titre VIE. robots.txt de Thales : /search-results et /job autorisés.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import quote

import httpx

from ..notify import safe_scrape_url
from .base import Source, SourceError, clean, looks_like_vie, request_response

MARK = "phApp.ddo = "


def parse_search(html: str) -> tuple[int, list[dict[str, Any]]]:
    """Page de résultats → (nombre total annoncé, offres de la page)."""
    i = html.find(MARK)
    if i < 0:
        raise SourceError("objet phApp.ddo absent (structure de la page changée ?)")
    ddo, _ = json.JSONDecoder().raw_decode(html[i + len(MARK):])
    res = ddo.get("eagerLoadRefineSearch") or {}
    return int(res.get("totalHits") or 0), list((res.get("data") or {}).get("jobs") or [])


class PhenomSource(Source):
    kind = "phenom"
    page_size = 10
    max_pages = 8
    page_pause = 2.0

    def __init__(self, name: str, cfg: dict[str, Any]):
        super().__init__(name, cfg)
        url = safe_scrape_url(cfg.get("url"))
        if not url:
            raise SourceError(f"URL Phenom invalide ou privée : {cfg.get('url')!r}")
        self.base_url = url.rstrip("/")

    def normalize(self, j: dict[str, Any]) -> dict[str, Any] | None:
        base = self.base_url
        raw_id = j.get("jobId") or j.get("reqId") or j.get("jobSeqNo")
        if not raw_id:
            return None
        job_id = str(raw_id)
        cat = j.get("category")
        return self.offer(
            job_id,
            title=clean(j.get("title")),
            company=self.cfg.get("company", self.name),
            city=clean(j.get("city")) or None,
            country=clean(j.get("country")) or None,
            published_at=(j.get("postedDate") or "")[:10] or None,
            url=f"{base}/job/{quote(job_id)}",
            description=clean(j.get("descriptionTeaser")) or None,
            tags=[cat] if cat else [],
        )

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        base = self.base_url
        kw = quote(self.cfg.get("keywords", "VIE"))
        out: dict[str, dict[str, Any]] = {}
        for page in range(self.max_pages):
            url = f"{base}/search-results?keywords={kw}" + (f"&from={page * self.page_size}" if page else "")
            r = await request_response(client, "GET", url)
            total, jobs = parse_search(r.text)
            vie = [j for j in jobs if looks_like_vie(j.get("title"))]
            for j in vie:
                o = self.normalize(j)
                if o:
                    out.setdefault(o["uid"], o)
            if not jobs or not vie or (page + 1) * self.page_size >= total:
                break   # les VIE sont en tête : une page sans VIE = fin
            await asyncio.sleep(self.page_pause)
        return list(out.values())
