"""Envoi des alertes Telegram (API Bot, pas de dépendance en plus)."""
from __future__ import annotations

import html
import ipaddress
import logging
import re
from typing import Any, Iterable
from urllib.parse import quote, urlparse

import httpx

log = logging.getLogger("vie.notify")
TG = "https://api.telegram.org/bot{token}/{method}"
MAX_LEN = 3900  # limite Telegram : 4096 caractères

_TG_TOKEN_RE = re.compile(r"^\d+:[A-Za-z0-9_-]{3,}$")
_TG_SAFE_SEG_RE = re.compile(r"^[A-Za-z0-9_:-]+$")
_BLOCKED_HOSTS = {"localhost", "host.docker.internal", "metadata.google.internal"}
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")


def _e(s: Any) -> str:
    return html.escape(str(s or ""), quote=False)


def _attr(s: Any) -> str:
    return html.escape(str(s or ""), quote=True)


def safe_url(url: str | None) -> str | None:
    """N'autorise que les liens http(s) avec un hôte valide (bloque javascript:, data:, etc.)."""
    u = (url or "").strip()
    if not u or any(ch in u for ch in "\r\n\t "):
        return None
    p = urlparse(u)
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    return u


def safe_scrape_url(url: str | None) -> str | None:
    """Autorise uniquement les URLs http(s) publiques pour le scraping (bloque IP privées/loopback/link-local)."""
    u = safe_url(url)
    if not u:
        return None
    p = urlparse(u)
    if p.username or p.password:
        return None
    host = (p.hostname or "").lower().rstrip(".")
    if not host or host in _BLOCKED_HOSTS or host.endswith(_BLOCKED_SUFFIXES):
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return u
    if (
        ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_reserved or ip.is_multicast or ip.is_unspecified
    ):
        return None
    return u


def is_valid_telegram_token(token: str | None) -> bool:
    return bool(_TG_TOKEN_RE.fullmatch((token or "").strip()))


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
        links.append(f'<a href="{_attr(app_link)}/offre/{quote(o["uid"], safe="")}">Dans VIE Scraper</a>')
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
        if not _TG_SAFE_SEG_RE.fullmatch(self.token.strip()):
            log.error("Token Telegram invalide (caractères interdits)")
            return False
        try:
            async with httpx.AsyncClient(timeout=20, transport=self.transport) as c:
                r = await c.post(TG.format(token=self.token.strip(), method="sendMessage"), json={
                    "chat_id": self.chat_id, "text": text[:4096], "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                })
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            log.error("Telegram erreur réseau : %s", type(e).__name__)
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


async def detect_chat_ids(token: str, transport: httpx.AsyncBaseTransport | None = None) -> list[dict[str, str]]:
    """Interroge getUpdates du bot Telegram pour trouver les conversations ayant écrit /start."""
    token = (token or "").strip()
    if not token:
        raise ValueError("Colle d'abord le token de ton bot Telegram.")
    if not is_valid_telegram_token(token):
        raise ValueError("Format de token Telegram invalide (attendu : 123456789:AA…).")
    try:
        async with httpx.AsyncClient(timeout=15, transport=transport) as c:
            r = await c.get(TG.format(token=token, method="getUpdates"))
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        log.warning("Telegram getUpdates erreur réseau : %s", type(e).__name__)
        raise ValueError("Impossible de joindre api.telegram.org.") from None
    if r.status_code in (401, 404):
        raise ValueError("Token Telegram invalide ou révoqué.")
    if r.status_code == 409:
        raise ValueError("Un webhook est actif sur ce bot Telegram (désactive-le avant de détecter le Chat ID).")
    if r.status_code != 200:
        log.warning("Telegram getUpdates HTTP %s", r.status_code)
        raise ValueError(f"Erreur Telegram (HTTP {r.status_code}).")
    try:
        data = r.json()
    except ValueError:
        raise ValueError("Réponse Telegram invalide.") from None
    if not isinstance(data, dict) or not data.get("ok"):
        raise ValueError("Réponse Telegram invalide.")
    chats: dict[str, str] = {}
    for u in data.get("result") or []:
        msg = u.get("message") or u.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if chat.get("id") is not None:
            cid = str(chat["id"])
            chats[cid] = str(chat.get("username") or chat.get("title") or chat.get("first_name") or cid)
    return [{"id": cid, "name": name} for cid, name in chats.items()]
