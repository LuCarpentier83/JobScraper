"""Orchestration : scan des sources → base → score → alertes."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .config import Settings
from .db import DB, now_iso
from .learning import learn, progress
from .listing import place_words
from .notify import Telegram, _attr, _e, format_offer, safe_url
from .scoring import score_offer, zone_label
from .sources import SourceError, build_source
from .sources.base import USER_AGENT, contract_of, guess_duration, tidy
from .telegram_bot import TelegramBot, reminder_buttons, status_buttons

log = logging.getLogger("vie.runner")

OUTAGE_AFTER = 3   # échecs d'affilée avant de prévenir (un raté isolé est fréquent et sans conséquence)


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


def next_try(cfg: dict[str, Any], last_started: str | None) -> datetime | None:
    """Heure (UTC) à partir de laquelle une source espacée (every_hours) sera réessayée."""
    hours = cfg.get("every_hours")
    if not hours or not last_started:
        return None
    try:
        started = datetime.fromisoformat(last_started.replace(" ", "T")).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return started + timedelta(hours=float(hours))


class Runner:
    def __init__(self, settings: Settings, db: DB):
        self.s = settings
        self.db = db
        db.place_words = place_words(settings.profile)
        self.tg = Telegram(settings.telegram_token, settings.telegram_chat_id)
        self.bot = TelegramBot(self.tg, db)
        self.learned: dict[str, float] = {}        # poids appris de tes choix (learning.py)
        self._lock = asyncio.Lock()
        self.running = False
        self.current_source: str | None = None   # source en cours de lecture (affichée dans l'interface)
        self.started_at: str | None = None
        self.last_new = 0                          # nouvelles offres trouvées par le dernier scan
        self.transport: httpx.AsyncBaseTransport | None = None  # remplacé dans les tests

    def reload_config(self) -> int:
        """Recharge à chaud la config et Telegram depuis SQLite, puis recalcule les scores."""
        self.s.apply_db(self.db)
        self.tg.token = self.s.telegram_token
        self.tg.chat_id = self.s.telegram_chat_id
        self.db.place_words = place_words(self.s.profile)
        return self.rescore_all()

    # ── Notes ────────────────────────────────────────────────
    def _score(self, o: dict[str, Any]) -> tuple[int, list[str]]:
        return score_offer(o, self.s.profile, self.learned)

    def refresh_learning(self) -> bool:
        """Relit tes favoris, candidatures et offres masquées. Vrai si les poids ont changé."""
        p = progress(self.db.choices())
        new = learn(p["liked_titles"], p["hidden_titles"])
        changed, self.learned = new != self.learned, new
        return changed

    def plan(self) -> dict[str, Any]:
        """Sources qu'un scan lancé maintenant lirait, et sources espacées qui attendent leur tour."""
        last = {r["source"]: r["started_at"] for r in self.db.last_runs()}
        due, waiting = [], []
        for cfg in self.s.sources:
            if not cfg.get("enabled", True):
                continue
            name = cfg.get("name", "?")
            if _due(cfg, last.get(name)):
                due.append(name)
            else:
                waiting.append((name, next_try(cfg, last.get(name))))
        return {"due": due, "waiting": waiting}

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
            async with src.session():
                offers = await src.fetch(client)
                existing = self.db.existing_for_source(name)
                fresh = [o for o in offers if o["uid"] not in existing]
                if fresh:
                    # On complète d'abord celles qui semblent dans le domaine
                    fresh.sort(key=lambda o: -self._score(o)[0])
                    try:
                        await src.enrich(client, fresh)
                    except Exception as e:  # l'enrichissement est un bonus
                        log.warning("%s : enrichissement impossible (%s)", name, e)
                batch: list[tuple[dict[str, Any], int, list[str]]] = []
                for o in offers:
                    old = existing.get(o["uid"])
                    if old:  # infos récupérées lors d'un scan précédent (page de détail)
                        for k in ("country", "city", "published_at", "company", "duration", "start_date", "pay"):
                            if not o.get(k) and old[k]:
                                o[k] = old[k]
                        # la carte ne donne qu'un extrait : on garde la description complète déjà lue
                        known = tidy(old["description"]) or ""
                        if len(known) > len(o.get("description") or ""):
                            o["description"] = known
                    if not o.get("duration"):
                        o["duration"] = guess_duration(o.get("title"), o.get("description"))
                    score, why = self._score(o)
                    o["zone"] = zone_label(o, self.s.profile)
                    batch.append((o, score, why))
                new = await asyncio.to_thread(self.db.upsert_offers, batch)
                if baseline:
                    # Source ajoutée ou premier scan : son stock existant ne déclenche pas d'alerte,
                    # seules les offres publiées ensuite seront signalées.
                    uids = [o["uid"] for o in offers]
                    self.db.mark(uids, "notified_at")
                    self.db.mark(uids, "digested_at")
                    self.db.mark_baseline(uids)
                closed = self.db.deactivate_missing(name, {o["uid"] for o in offers})
                self.db.finish_run(run_id, True, fetched=len(offers), new=new, baseline=baseline)
                log.info("%s : %d offres, %d nouvelles, %d retirées", name, len(offers), new, closed)
                try:  # bonus : jamais une raison de faire échouer le scan
                    await self.backfill_details(src, name, client)
                except Exception as e:
                    log.warning("%s : offres connues non complétées (%s)", name, e)
                return {"source": name, "ok": True, "fetched": len(offers), "new": new, "baseline": baseline}
        except Exception as e:
            msg = str(e) if isinstance(e, SourceError) else f"{type(e).__name__}: {e}"
            self.db.finish_run(run_id, False, error=msg)
            log.error("%s : échec — %s", name, msg)
            return {"source": name, "ok": False, "error": msg}

    async def backfill_details(self, src: Any, name: str, client: httpx.AsyncClient | None = None) -> int:
        """Complète les offres déjà connues de tes destinations par leur page de détail, quelques-unes
        par scan (description complète, indemnité, entreprise…), puis recalcule leur note : les mots du
        métier comptent aussi dans la description. Les nouvelles offres l'ont déjà été (enrich)."""
        limit = getattr(src, "backfill_limit", 0)
        if not limit:
            return 0
        rows = self.db.missing_details(name, limit, pay=getattr(src, "detail_gives_pay", False),
                                       company=getattr(src, "detail_gives_company", False),
                                       duration=getattr(src, "detail_gives_duration", False),
                                       all_zones=self.s.worldwide)
        if not rows:
            return 0
        details = await src.details_for(client, [dict(r) for r in rows])
        for r in rows:
            d = details.get(r["external_id"])
            if d is None:
                continue
            self.db.set_details(r["uid"], d)
            self._rescore_one(r["uid"])
        log.info("%s : %d offres connues complétées sur %d", name, len(details), len(rows))
        return len(details)

    def _rescore_one(self, uid: str) -> None:
        r = self.db.get_offer(uid)
        if not r:
            return
        o = dict(r)
        o["raw"] = json.loads(r["raw"] or "{}")
        if not o.get("duration"):
            d = guess_duration(o.get("title"), o.get("description"))
            if d:
                self.db.set_duration(uid, d)
                o["duration"] = d
        score, why = self._score(o)
        self.db.update_score(uid, score, why, zone_label(o, self.s.profile) or "")

    # ── Scan complet ─────────────────────────────────────────
    async def scan_all(self, notify: bool = True) -> list[dict[str, Any]]:
        if self._lock.locked():
            log.info("Scan déjà en cours, on saute")
            return []
        async with self._lock:
            self.running = True
            self.started_at = now_iso()
            try:
                first_run = self.db.is_empty()
                if self.refresh_learning():  # tes derniers choix changent la note des offres connues
                    await asyncio.to_thread(self.rescore_all)
                results = []
                last = {r["source"]: r["started_at"] for r in self.db.last_runs()}
                async with self.client() as client:
                    for cfg in self.s.sources:
                        if not cfg.get("enabled", True):
                            continue
                        if not _due(cfg, last.get(cfg.get("name"))):
                            continue  # source espacée (every_hours) : pas encore l'heure
                        self.current_source = cfg.get("name")
                        results.append(await self.scan_source(cfg, client))
                stale = self.db.deactivate_stale(self.s.stale_days)
                if stale:
                    log.info("%d offres retirées : revues par aucun scan depuis %d jours", len(stale), self.s.stale_days)
                self.last_new = sum(r.get("new", 0) for r in results if r.get("ok") and not r.get("baseline"))
                if first_run and any(r.get("ok") for r in results):
                    await self._welcome(results)
                elif notify:
                    await self.send_instant()
                    await self.check_outages(results)
                return results
            finally:
                self.running = False
                self.current_source = None

    async def _welcome(self, results: list[dict[str, Any]]) -> None:
        top, _ = self.db.search(contract="" if self.s.alert_local else "vie", min_score=self.s.instant_threshold, zone="targets" if self.s.alert_zones_only else "", limit=5)
        n = sum(r.get("fetched", 0) for r in results)
        self.db.mark_all_seen()
        header = (f"👋 <b>VIE Scraper est en route</b>\n{n} offres indexées. "
                  f"Je t'écrirai dès qu'une nouvelle offre dépasse {self.s.instant_threshold}/100, "
                  f"et chaque jour à {self.s.digest_time[0]:02d}h{self.s.digest_time[1]:02d} pour le résumé.")
        if top:
            header += "\n\nLe top actuel :"
        await self.tg.send_chunks(header, [format_offer(o, self.s.public_url, long=False) for o in top])

    # ── Pannes ───────────────────────────────────────────────
    def _when(self, utc: str | None) -> str:
        if not utc:
            return "jamais"
        d = datetime.fromisoformat(utc.replace(" ", "T")).replace(tzinfo=timezone.utc)
        return d.astimezone(ZoneInfo(self.s.timezone)).strftime("%d/%m à %H:%M")

    async def check_outages(self, results: list[dict[str, Any]]) -> None:
        """Un message quand une source échoue OUTAGE_AFTER fois d'affilée, un autre quand elle remarche.
        Les pannes signalées sont gardées en base : un redémarrage ne les annonce pas deux fois."""
        if not self.s.telegram_enabled:
            return
        known: dict[str, Any] = self.db.get_setting("outages") or {}
        names = {s["name"] for s in self.s.sources if s.get("enabled", True)}
        now = {n: v for n, v in known.items() if n in names}   # source retirée : on oublie sa panne
        ok_runs = self.db.last_ok_runs()
        down, up = [], []
        for r in results:
            name = r["source"]
            if r.get("ok"):
                if name in now:
                    up.append(name)
            elif name not in now and (n := self.db.failures_in_a_row(name)) >= OUTAGE_AFTER:
                last = ok_runs[name]["finished_at"] if name in ok_runs else None
                down.append((name, f"<b>{_e(name)}</b> : {n} échecs d'affilée, dernier succès : {self._when(last)}\n"
                                   f"<i>{_e((r.get('error') or '')[:200])}</i>"))
        if down and await self.tg.send_chunks("⚠️ <b>Source en panne</b>\nSes nouvelles offres ne sont plus lues.",
                                              [text for _, text in down]):
            now.update({name: now_iso() for name, _ in down})
        if up and await self.tg.send("✅ <b>De nouveau lue</b> : " + ", ".join(
                f"{_e(n)} (panne signalée le {self._when(now[n])})" for n in up)):
            for n in up:
                now.pop(n)
        if now != known:
            self.db.set_setting("outages", now)

    # ── Alertes ──────────────────────────────────────────────
    def _alertable(self, rows: list[Any]) -> list[Any]:
        """Les contrats locaux restent visibles sur le site, mais ne déclenchent pas d'alerte."""
        return list(rows) if self.s.alert_local else [r for r in rows if contract_of(r) == "vie"]

    async def send_instant(self) -> int:
        rows = self._alertable(self.db.pending_instant(
            self.s.instant_threshold, self.s.alert_zones_only, self.s.open_zones))
        # Une offre déjà signalée sous une autre source (même poste publié deux fois) : pas de 2e alerte
        fresh, seen, echoes = [], set(), []
        for r in rows:
            mates = self.db.duplicate_rows_of(r["uid"])
            if r["uid"] in seen or any(m["notified_at"] for m in mates if m["uid"] != r["uid"]):
                echoes.append(r["uid"])
            else:
                fresh.append(r)
            seen.update(m["uid"] for m in mates)
        if echoes:
            self.db.mark(echoes, "notified_at")
        rows = fresh
        if not rows:
            return 0
        if not self.s.telegram_enabled:
            self.db.mark([r["uid"] for r in rows], "notified_at")
            return 0
        to_send = rows[:10]
        blocks = []
        for r in to_send:
            why = json.loads(r["score_detail"] or "[]")
            reason = "; ".join(w for w in why if w.startswith("+") and not w.startswith("+0"))[:300]
            blocks.append(format_offer(r, self.s.public_url) + (f"\n<i>{_e(reason)}</i>" if reason else ""))
        title = "🔥 <b>Offre à ne pas rater</b>" if len(to_send) == 1 else f"🔥 <b>{len(to_send)} offres à ne pas rater</b>"
        if len(rows) > 10:
            title += f" (10 sur {len(rows)})"
        # Un message par offre, pour que chacune ait ses boutons ; seul le premier fait sonner le téléphone
        sent = 0
        for i, (r, block) in enumerate(zip(to_send, blocks)):
            text = block if i else f"{title}\n\n{block}"
            if not await self.tg.send(text, [status_buttons(r["uid"])], silent=i > 0):
                break  # le reste repartira au prochain scan
            self.db.mark([r["uid"]], "notified_at")
            sent += 1
        return sent

    async def send_reminders(self) -> int:
        """Candidatures sans réponse arrivées à leur date de rappel."""
        if not self.s.telegram_enabled:
            return 0
        n = 0
        for r in self.db.due_reminders()[:10]:
            text = (f"⏰ <b>Candidature à relancer ?</b>\n\n{format_offer(r, self.s.public_url, long=False)}\n"
                    f"<i>Postulé le {self._when(r['status_at'])[:5]}"
                    + (" · l'offre n'est plus en ligne" if not r["active"] else "") + "</i>")
            if not await self.tg.send(text, reminder_buttons(r["uid"])):
                break
            self.db.mark_reminded(r["uid"])
            n += 1
        return n

    async def daily(self) -> None:
        """Rendez-vous du matin : résumé, puis relances."""
        await self.send_digest()
        await self.send_reminders()

    async def send_digest(self) -> int:
        rows = self._alertable(self.db.pending_digest(
            self.s.digest_min_score, self.s.elsewhere_digest_min_score, self.s.open_zones))
        stats = self.db.stats()
        if not rows:
            await self.tg.send(f"☀️ <b>Résumé VIE</b> : pas de nouvelle offre pertinente depuis hier.\n"
                               f"{stats['active']} offres actives, {stats['saved']} en favori, "
                               f"{stats['applied']} candidatures.")
            return 0
        header = (f"☀️ <b>Résumé VIE : {len(rows)} nouvelle{'s' if len(rows) > 1 else ''} "
                  f"offre{'s' if len(rows) > 1 else ''} pour toi</b>")
        cards = [(f"{i}. " + format_offer(r, self.s.public_url, long=False), status_buttons(r["uid"], i))
                 for i, r in enumerate(rows[:25], 1)]
        if len(rows) > 25:
            more = f"… et {len(rows) - 25} autres"
            app_link = safe_url(self.s.public_url)
            cards.append((f'<a href="{_attr(app_link)}/?new=1">{more}</a>' if app_link else more, []))
        if await self.tg.send_cards(header, cards):
            self.db.mark([r["uid"] for r in rows], "digested_at")
            return len(rows)
        return 0

    # ── Re-calcul des scores après modification du profil ───
    def rescore_all(self) -> int:
        self.refresh_learning()
        durations: list[tuple[str, int]] = []
        updates: list[tuple[str, int, list[str], str]] = []
        for r in self.db.all_for_rescore():
            o = dict(r)
            o["raw"] = json.loads(r["raw"] or "{}")
            if not o.get("duration"):  # durée écrite dans le titre ou la description
                d = guess_duration(o.get("title"), o.get("description"))
                if d:
                    durations.append((r["uid"], d))
                    o["duration"] = d
            score, why = self._score(o)
            zone = zone_label(o, self.s.profile) or ""
            if (score != r["score"] or json.dumps(why, ensure_ascii=False) != r["score_detail"]
                    or zone != (r["zone"] or "")):
                updates.append((r["uid"], score, why, zone))
        self.db.set_durations(durations)
        self.db.update_scores(updates)
        return len(updates)
