"""Entreprises sur Workable (API publique, ex. Exotec).

Endpoint officiel :
  POST https://apply.workable.com/api/v3/accounts/{account}/jobs
"""
from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx

from ..pay import iso_country
from .base import Source, SourceError, clean, looks_like_vie, request_json

API = "https://apply.workable.com/api/v3/accounts/{account}/jobs"
SLUG_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class WorkableSource(Source):
    kind = "workable"
    max_pages = 15

    def __init__(self, name: str, cfg: dict[str, Any]):
        super().__init__(name, cfg)
        account = str(cfg.get("account") or "").strip()
        if not account or ".." in account or not SLUG_RE.match(account):
            raise SourceError(f"Identifiant Workable invalide : {account!r}")
        self.account = account

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        account = self.account
        seen: dict[str, dict[str, Any]] = {}
        token: str | None = None
        for _ in range(self.max_pages):
            payload: dict[str, Any] = {
                "query": "", "department": [], "location": [], "workplace": [], "worktype": [],
            }
            if token:
                payload["token"] = token
            data = await request_json(client, "POST", API.format(account=account), json=payload)
            results = (data or {}).get("results") or []
            for j in results:
                code = j.get("shortcode")
                title = clean(j.get("title"))
                if not code or not title or code in seen or not looks_like_vie(title):
                    continue
                loc = j.get("location") or {}
                city = clean(loc.get("city"))
                country = clean(loc.get("country")) or iso_country(clean(loc.get("countryCode")))
                dept = [clean(d) for d in (j.get("department") or []) if clean(d)]
                seen[code] = self.offer(
                    code,
                    title=title,
                    company=self.cfg.get("company", self.name),
                    city=city,
                    country=country,
                    published_at=(j.get("published") or "")[:10] or None,
                    url=f"https://apply.workable.com/{account}/j/{code}/",
                    tags=dept[:3],
                    raw={"location": loc},
                )
            token = (data or {}).get("nextPage")
            if not token or not results:
                break
            await asyncio.sleep(0.4)
        return list(seen.values())
