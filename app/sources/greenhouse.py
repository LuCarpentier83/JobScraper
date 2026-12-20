"""Entreprises sur Greenhouse (API publique Job Board, sans clé).

Endpoint officiel :
  GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true
"""
from __future__ import annotations

from typing import Any

import httpx

from .base import Source, clean, looks_like_vie, request_json, strip_html

API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs"


def _split_location(name: str | None) -> tuple[str | None, str | None]:
    s = clean(name)
    if not s:
        return None, None
    parts = [clean(p) for p in s.split(",") if clean(p)]
    if len(parts) >= 2:
        return parts[0], parts[-1]
    return s, None


class GreenhouseSource(Source):
    kind = "greenhouse"

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        board = self.cfg["board"]
        data = await request_json(client, "GET", API.format(board=board), params={"content": "true"})
        jobs = (data or {}).get("jobs") or []
        out: list[dict[str, Any]] = []
        for j in jobs:
            title = clean(j.get("title"))
            jid = j.get("id")
            if not jid or not title or not looks_like_vie(title):
                continue
            city, country = _split_location((j.get("location") or {}).get("name"))
            depts = [clean(d.get("name")) for d in j.get("departments") or [] if clean(d.get("name"))]
            out.append(self.offer(
                str(jid),
                title=title,
                company=self.cfg.get("company", self.name),
                city=city,
                country=country,
                published_at=(j.get("first_published") or j.get("updated_at") or "")[:10] or None,
                url=j.get("absolute_url"),
                description=strip_html(j.get("content")),
                tags=depts[:3],
                raw={"location": j.get("location")},
            ))
        return out
