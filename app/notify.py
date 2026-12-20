"""Envoi des alertes Telegram (API Bot, pas de dépendance en plus)."""
from __future__ import annotations

import html
import logging
from typing import Any, Iterable
from urllib.parse import quote

import httpx

log = logging.getLogger("vie.notify")
TG = "https://api.telegram.org/bot{token}/{method}"
MAX_LEN = 3900  # limite Telegram : 4096 caractères


def _e(s: Any) -> str:
    return html.escape(str(s or ""), quote=False)


def _attr(s: Any) -> str:
    return html.escape(str(s or ""), quote=True)


def safe_url(url: str | None) -> str | None:
    """N'autorise que les liens http(s) (bloque javascript:, data:, etc.)."""
    u = (url or "").strip()
    return u if u.startswith(("http://", "https://")) else None


def _place(o: Any) -> str:
    parts = [p for p in (o["city"], (o["country"] or "").title()) if p]
    return " · ".join(dict.fromkeys(parts))


def format_offer(o: Any, app_url: str = "", long: bool = True) -> str:
    lines = [f"<b>{_e(o['title'])}</b>  —  <b>{o['score']}</b>/100"]
    sub = " · ".join(x for x in (_e(o["company"]), _e(_place(o))) if x)
    if sub:
        lines.append(sub)
    if long:
        meta = []
        if o["duration"]:
            meta.append(f"{o['duration']} mois")
        if o["start_date"]:
            meta.append(f"début {o['start_date'][:10]}")
        if o["candidates"] is not None:
            meta.append(f"{o['candidates']} candidats")
        meta.append(_e(o["source"]))
        lines.append("<i>" + " · ".join(meta) + "</i>")
    links = []
    offer_link = safe_url(o["url"])
    if offer_link:
        links.append(f'<a href="{_attr(offer_link)}">Voir l\'offre</a>')
    app_link = safe_url(app_url)
    if app_link:
        # l'identifiant contient une espace (« Business France:248720 ») : encodé pour l'adresse
        links.append(f'<a href="{_attr(app_link)}/offre/{quote(o["uid"], safe="")}">Dans VIE Watch</a>')
    if links:
        lines.append("  ".join(links))
    return "\n".join(lines)


class Telegram:
    def __init__(self, token: str, chat_id: str):
        self.token, self.chat_id = token, chat_id
        self.transport: httpx.AsyncBaseTransport | None = None  # remplacé dans les tests

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    async def send(self, text: str) -> bool:
        if not self.enabled:
            log.info("Telegram non configuré, message ignoré : %s", text[:80])
            return False
        try:
            async with httpx.AsyncClient(timeout=20, transport=self.transport) as c:
                r = await c.post(TG.format(token=self.token, method="sendMessage"), json={
                    "chat_id": self.chat_id, "text": text[:4096], "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                })
        except httpx.HTTPError as e:
            log.error("Telegram erreur réseau : %s", e)
            return False
        if r.status_code != 200:
            log.error("Telegram %s : %s", r.status_code, r.text[:300])
            return False
        return True

    async def send_chunks(self, header: str, blocks: Iterable[str]) -> bool:
        """Regroupe plusieurs blocs dans le moins de messages possible."""
        msg, ok = header, True
        for b in blocks:
            if len(msg) + len(b) + 2 > MAX_LEN:
                ok &= await self.send(msg)
                msg = ""
            msg = f"{msg}\n\n{b}" if msg else b
        if msg:
            ok &= await self.send(msg)
        return ok
