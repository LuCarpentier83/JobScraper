"""Entreprises sur SmartRecruiters (API publique des annonces)."""
from __future__ import annotations

import re
from typing import Any

import httpx

from ..pay import iso_country
from .base import Source, SourceError, clean, looks_like_vie, request_json, strip_html

API = "https://api.smartrecruiters.com/v1/companies/{cid}/postings"
SLUG_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class SmartRecruitersSource(Source):
    kind = "smartrecruiters"

    def __init__(self, name: str, cfg: dict[str, Any]):
        super().__init__(name, cfg)
        cid = str(cfg.get("company_id") or "").strip()
        if not cid or ".." in cid or not SLUG_RE.match(cid):
            raise SourceError(f"Identifiant SmartRecruiters invalide : {cid!r}")
        self.company_id = cid

    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        cid = self.company_id
        out: dict[str, dict[str, Any]] = {}
        for term in self.cfg.get("search", ["VIE", "V.I.E"]):
            offset = 0
            while offset < 500:
                data = await request_json(client, "GET", API.format(cid=cid),
                                          params={"q": term, "limit": 100, "offset": offset})
                content = (data or {}).get("content") or []
                for p in content:
                    title = clean(p.get("name"))
                    if not title or not looks_like_vie(title) or p["id"] in out:
                        continue
                    loc = p.get("location") or {}
                    out[p["id"]] = self.offer(
                        p["id"],
                        title=title,
                        company=clean((p.get("company") or {}).get("name")) or self.name,
                        city=clean(loc.get("city")),
                        country=iso_country(clean(loc.get("country"))),
                        published_at=(p.get("releasedDate") or "")[:10] or None,
                        url=f"https://jobs.smartrecruiters.com/{cid}/{p['id']}",
                        raw=p,
                    )
                offset += 100
                if offset >= (data or {}).get("totalFound", 0):
                    break
        return list(out.values())

    async def enrich(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> None:
        cid = self.company_id
        for o in offers[: self.max_enrich]:
            try:
                d = await request_json(client, "GET", f"{API.format(cid=cid)}/{o['external_id']}", retries=1)
            except Exception:
                continue
            secs = ((d or {}).get("jobAd") or {}).get("sections") or {}
            parts = [strip_html((secs.get(k) or {}).get("text")) for k in ("jobDescription", "qualifications")]
            o["description"] = "\n\n".join(p for p in parts if p) or o["description"]
