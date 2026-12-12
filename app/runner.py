"""Orchestration : scan des sources → base → score → alertes."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any

import httpx

from .config import Settings
from .db import DB
from .notify import Telegram, format_offer
from .scoring import score_offer, zone_label
from .sources import SourceError, build_source
from .sources.base import USER_AGENT

log = logging.getLogger("vie.runner")



def _due(cfg: dict[str, Any], last_started: str | None) -> bool:
    """`every_hours: 24` dans config.yaml : on n'interroge cette source qu'une fois par période
    (sites qui freinent les robots). Sans ce réglage, à chaque scan."""
    hours = cfg.get("every_hours")
    if not hours or not last_started:
        return True
    try:
        started = datetime.fromisoformat(last_started.replace(" ", "T")).replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    return datetime.now(timezone.utc) - started >= timedelta(hours=float(hours)) - timedelta(minutes=5)

class Runner:
    def __init__(self, settings: Settings, db: DB):
        self.s = settings
        self.db = db
        self.tg = Telegram(settings.telegram_token, settings.telegram_chat_id)
        self._lock = asyncio.Lock()
        self.running = False
        self.transport: httpx.AsyncBaseTransport | None = None  # remplacé dans les tests

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=httpx.Timeout(30, connect=15), follow_redirects=True,
                                 headers={"User-Agent": USER_AGENT}, transport=self.transport)

    # ── Une source ───────────────────────────────────────────
    async def scan_source(self, cfg: dict[str, Any], client: httpx.AsyncClient) -> dict[str, Any]:
        name = cfg.get("name", "?")
        run_id = self.db.start_run(name)
        try:
            src = build_source(cfg)
            baseline = not self.db.source_has_offers(name)
            offers = await src.fetch(client)
            fresh = [o for o in offers if self.db.get_offer(o["uid"]) is None]
            if fresh:
                # On complète d'abord celles qui semblent dans le domaine
                fresh.sort(key=lambda o: -score_offer(o, self.s.profile)[0])
                try:
                    await src.enrich(client, fresh)
                except Exception as e:  # l'enrichissement est un bonus
                    log.warning("%s : enrichissement impossible (%s)", name, e)
            new = 0
            for o in offers:
                old = self.db.get_offer(o["uid"])
                if old:  # infos récupérées lors d'un scan précédent (page de détail)
                    for k in ("description", "country", "published_at", "company"):
                        if not o.get(k) and old[k]:
                            o[k] = old[k]
                score, why = score_offer(o, self.s.profile)
                o["zone"] = zone_label(o, self.s.profile)
                new += self.db.upsert_offer(o, score, why)
            if baseline:
                # Source ajoutée ou premier scan : son stock existant ne déclenche pas d'alerte,
                # seules les offres publiées ensuite seront signalées.
                uids = [o["uid"] for o in offers]
                self.db.mark(uids, "notified_at")
                self.db.mark(uids, "digested_at")
            closed = self.db.deactivate_missing(name, {o["uid"] for o in offers})
            self.db.finish_run(run_id, True, fetched=len(offers), new=new)
            log.info("%s : %d offres, %d nouvelles, %d retirées", name, len(offers), new, closed)
            try:  # bonus : jamais une raison de faire échouer le scan
                await self.backfill_pay(src, name)
            except Exception as e:
                log.warning("%s : indemnités non complétées (%s)", name, e)
            return {"source": name, "ok": True, "fetched": len(offers), "new": new}
        except Exception as e:
            msg = str(e) if isinstance(e, SourceError) else f"{type(e).__name__}: {e}"
            self.db.finish_run(run_id, False, error=msg)
            log.error("%s : échec — %s", name, msg)
            return {"source": name, "ok": False, "error": msg}

    async def backfill_pay(self, src: Any, name: str, limit: int = 20) -> int:
        """Complète l'indemnité des offres déjà connues de tes destinations, quelques-unes par scan
        (les nouvelles l'ont déjà, lue avec leur page de détail)."""
        if not getattr(src, "has_pay", False):
            return 0
        rows = self.db.missing_pay(name, limit)
        if not rows:
            return 0
        pays = await src.pay_for([r["external_id"] for r in rows])
        for r in rows:
            if r["external_id"] in pays:
                self.db.set_pay(r["uid"], pays[r["external_id"]])
        log.info("%s : indemnité complétée pour %d offres sur %d", name, len(pays), len(rows))
        return len(pays)

    # ── Scan complet ─────────────────────────────────────────
    async def scan_all(self, notify: bool = True) -> list[dict[str, Any]]:
        if self._lock.locked():
            log.info("Scan déjà en cours, on saute")
            return []
        async with self._lock:
            self.running = True
            try:
                first_run = self.db.is_empty()
                results = []
                last = {r["source"]: r["started_at"] for r in self.db.last_runs()}
                async with self.client() as client:
                    for cfg in self.s.sources:
                        if not cfg.get("enabled", True):
                            continue
                        if not _due(cfg, last.get(cfg.get("name"))):
                            continue  # source espacée (every_hours) : pas encore l'heure
                        results.append(await self.scan_source(cfg, client))
                if first_run and any(r.get("ok") for r in results):
                    await self._welcome(results)
                elif notify:
                    await self.send_instant()
                return results
            finally:
                self.running = False

    async def _welcome(self, results: list[dict[str, Any]]) -> None:
        top, _ = self.db.search(min_score=self.s.instant_threshold, zone='asie' if self.s.alert_zones_only else '', limit=5)
        n = sum(r.get("fetched", 0) for r in results)
        self.db.mark_all_seen()
        header = (f"👋 <b>VIE Watch est en route</b>\n{n} offres indexées. "
                  f"Je t'écrirai dès qu'une nouvelle offre dépasse {self.s.instant_threshold}/100, "
                  f"et chaque jour à {self.s.digest_time[0]:02d}h{self.s.digest_time[1]:02d} pour le résumé.")
        if top:
            header += "\n\nLe top actuel :"
        await self.tg.send_chunks(header, [format_offer(o, self.s.public_url, long=False) for o in top])

    # ── Alertes ──────────────────────────────────────────────
    async def send_instant(self) -> int:
        rows = self.db.pending_instant(self.s.instant_threshold, self.s.alert_zones_only)
        if not rows:
            return 0
        if not self.s.telegram_enabled:
            self.db.mark([r["uid"] for r in rows], "notified_at")
            return 0
        blocks = []
        for r in rows[:10]:
            why = json.loads(r["score_detail"] or "[]")
            reason = "; ".join(w for w in why if w.startswith("+") and not w.startswith("+0"))[:300]
            blocks.append(format_offer(r, self.s.public_url) + (f"\n<i>{reason}</i>" if reason else ""))
        title = "🔥 <b>Offre à ne pas rater</b>" if len(rows) == 1 else f"🔥 <b>{len(rows)} offres à ne pas rater</b>"
        if len(rows) > 10:
            title += " (les 10 meilleures)"
        if await self.tg.send_chunks(title, blocks):
            self.db.mark([r["uid"] for r in rows], "notified_at")
        return len(rows)

    async def send_digest(self) -> int:
        rows = self.db.pending_digest(self.s.digest_min_score, self.s.elsewhere_digest_min_score)
        stats = self.db.stats()
        if not rows:
            await self.tg.send(f"☀️ <b>Résumé VIE</b> : pas de nouvelle offre pertinente depuis hier.\n"
                               f"{stats['active']} offres actives, {stats['saved']} en favori, "
                               f"{stats['applied']} candidatures.")
            return 0
        header = (f"☀️ <b>Résumé VIE : {len(rows)} nouvelle{'s' if len(rows) > 1 else ''} "
                  f"offre{'s' if len(rows) > 1 else ''} pour toi</b>")
        blocks = [format_offer(r, self.s.public_url, long=False) for r in rows[:25]]
        if len(rows) > 25:
            more = f"… et {len(rows) - 25} autres"
            blocks.append(f'<a href="{self.s.public_url}/?new=1">{more}</a>' if self.s.public_url else more)
        if await self.tg.send_chunks(header, blocks):
            self.db.mark([r["uid"] for r in rows], "digested_at")
        return len(rows)

    # ── Re-calcul des scores après modification du profil ───
    def rescore_all(self) -> int:
        n = 0
        for r in self.db.all_for_rescore():
            o = dict(r)
            o["raw"] = json.loads(r["raw"] or "{}")
            score, why = score_offer(o, self.s.profile)
            zone = zone_label(o, self.s.profile) or ""
            if (score != r["score"] or json.dumps(why, ensure_ascii=False) != r["score_detail"]
                    or zone != (r["zone"] or "")):
                self.db.update_score(r["uid"], score, why, zone)
                n += 1
        return n
