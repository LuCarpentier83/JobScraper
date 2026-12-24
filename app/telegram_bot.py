"""Boutons Telegram : favori, postulé, masquer, relances.

L'appli n'est pas joignable depuis internet : c'est donc elle qui demande à Telegram s'il y a du nouveau
(« long polling » : une question qui reste ouverte jusqu'à 50 s). Seule ta conversation (chat_id) est écoutée.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

import httpx

from .db import DB, STAGES
from .notify import Telegram, is_valid_telegram_token

log = logging.getLogger("vie.telegram")

STATUS_BUTTONS = (("saved", "⭐", "Favori"), ("applied", "✅", "Postulé"), ("hidden", "🙈", "Masquer"))
STATUS_DONE = {"saved": "⭐ Ajoutée aux favoris", "hidden": "🙈 Masquée", "new": "Remise à traiter"}
TICK = " ✓"


def offer_key(uid: str) -> str:
    """Identifiant court d'une offre : Telegram limite les données d'un bouton à 64 caractères."""
    return hashlib.sha1(uid.encode()).hexdigest()[:12]


def status_buttons(uid: str, number: int | None = None) -> list[dict[str, str]]:
    """Une rangée de boutons ; numérotée dans le résumé, où un message contient plusieurs offres."""
    return [{"text": f"{icon} {number if number else label}", "callback_data": f"st:{status}:{offer_key(uid)}"}
            for status, icon, label in STATUS_BUTTONS]


def reminder_buttons(uid: str) -> list[list[dict[str, str]]]:
    k = offer_key(uid)
    return [[{"text": "📨 Relancé", "callback_data": f"sg:followed:{k}"},
             {"text": "📅 Entretien", "callback_data": f"sg:interview:{k}"}],
            [{"text": "❌ Refus", "callback_data": f"sg:rejected:{k}"},
             {"text": "⏰ Dans 7 jours", "callback_data": f"rm:7:{k}"}]]


class TelegramBot:
    def __init__(self, tg: Telegram, db: DB):
        self.tg, self.db = tg, db
        self._task: asyncio.Task[None] | None = None
        self._last_problem = ""

    # ── Vie de la boucle ─────────────────────────────────────
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        while True:
            pause = 1.0
            try:
                if not self.tg.enabled or not is_valid_telegram_token(self.tg.token):
                    pause = 30
                else:
                    pause = await self.poll_once()
            except (httpx.HTTPError, ValueError) as e:
                self._problem(f"réseau indisponible ({type(e).__name__})")
                pause = 30
            except Exception:
                log.exception("Boutons Telegram : erreur inattendue")
                pause = 30
            await asyncio.sleep(pause)

    def _problem(self, text: str) -> None:
        """Une panne qui dure n'est écrite qu'une fois dans les logs."""
        if text != self._last_problem:
            log.warning("Boutons Telegram : %s", text)
        self._last_problem = text

    # ── Une lecture ──────────────────────────────────────────
    async def poll_once(self, wait: int = 50) -> float:
        """Demande les nouveautés à Telegram et les traite. Renvoie la pause avant la prochaine demande."""
        bot_id = self.tg.token.strip().split(":")[0]
        saved = self.db.get_setting("tg_offset") or {}
        payload: dict[str, Any] = {"timeout": wait, "allowed_updates": ["callback_query", "message"]}
        if saved.get("bot") == bot_id:
            payload["offset"] = saved["offset"]
        r = await self.tg.call("getUpdates", payload, timeout=wait + 15)
        if r.status_code == 409:
            self._problem("ce bot est déjà écouté ailleurs (autre instance de l'appli ?), nouvel essai chaque minute")
            return 60
        if r.status_code != 200:
            self._problem(f"Telegram répond HTTP {r.status_code}")
            return 300 if r.status_code in (401, 404) else 30
        self._last_problem = ""
        for u in r.json().get("result") or []:
            # Avancer d'abord : un message qui ferait échouer le traitement ne doit pas revenir en boucle
            self.db.set_setting("tg_offset", {"bot": bot_id, "offset": u["update_id"] + 1})
            try:
                await self.handle(u)
            except httpx.HTTPError as e:
                log.warning("Boutons Telegram : réponse non envoyée (%s)", type(e).__name__)
        return 0.2

    async def handle(self, u: dict[str, Any]) -> None:
        chat = (u.get("message") or {}).get("chat") or {}
        if chat.get("id") is not None:  # gardé pour « Détecter mon Chat ID », que cette lecture priverait du message
            chats = self.db.get_setting("tg_chats") or {}
            chats[str(chat["id"])] = str(chat.get("username") or chat.get("title") or chat.get("first_name") or chat["id"])
            self.db.set_setting("tg_chats", dict(list(chats.items())[-10:]))
        cb = u.get("callback_query")
        if not cb:
            return
        msg = cb.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != str(self.tg.chat_id):
            await self._answer(cb, "Cette conversation n'est pas autorisée.")
            return
        text, picked = self.apply(str(cb.get("data") or ""))
        await self._answer(cb, text)
        if picked:
            markup = self._repaint(msg.get("reply_markup") or {}, *picked)
            if markup:
                await self.tg.call("editMessageReplyMarkup", {
                    "chat_id": msg["chat"]["id"], "message_id": msg.get("message_id"), "reply_markup": markup})

    def apply(self, data: str) -> tuple[str, tuple[str, str] | None]:
        """Exécute un bouton. Renvoie le message à afficher et (clé de l'offre, bouton à cocher)."""
        action, _, rest = data.partition(":")
        value, _, key = rest.partition(":")
        uid = next((x for x in self.db.all_uids() if offer_key(x) == key), None) if key else None
        if not uid:
            return "Offre introuvable (supprimée ?)", None
        if action == "st" and value in ("saved", "applied", "hidden"):
            status = "new" if self.db.get_offer(uid)["status"] == value else value   # retoucher = annuler
            self.db.set_status(uid, status)
            if status == "applied":
                return f"✅ Postulé. Rappel dans {self.db.follow_up_days} jours", (key, "st:applied")
            return STATUS_DONE[status], (key, f"st:{status}")
        if action == "sg" and value in STAGES:
            self.db.set_stage(uid, value)
            when = self.db.get_offer(uid)["remind_at"]
            return STAGES[value] + (f" · rappel le {when[8:10]}/{when[5:7]}" if when else ""), (key, f"sg:{value}")
        if action == "rm" and value.isdigit():
            self.db.remind_in(uid, int(value))
            return f"⏰ Rappel dans {value} jours", (key, f"rm:{value}")
        return "Bouton inconnu", None

    @staticmethod
    def _repaint(markup: dict[str, Any], key: str, on: str) -> dict[str, Any] | None:
        """Coche le bouton choisi pour cette offre, et décoche les autres."""
        rows, changed = [], False
        for row in markup.get("inline_keyboard") or []:
            out = []
            for b in row:
                b = dict(b)
                data = b.get("callback_data") or ""
                if data.endswith(":" + key):
                    plain = b["text"].removesuffix(TICK)
                    label = plain + (TICK if data == f"{on}:{key}" else "")
                    changed |= label != b["text"]
                    b["text"] = label
                out.append(b)
            rows.append(out)
        return {"inline_keyboard": rows} if changed else None

    async def _answer(self, cb: dict[str, Any], text: str) -> None:
        await self.tg.call("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": text})
