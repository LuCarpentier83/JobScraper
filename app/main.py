"""Application web : interface + planificateur des scans."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
import yaml

from .config import load_settings, parse_digest_time, validate_config
from .db import DB, STAGES, STATUSES
from .learning import progress
from .notify import detect_chat_ids, is_valid_telegram_token, safe_scrape_url, safe_url
from .pay import country_name, eur, pay_of
from .presets import (ALERT_MODES, build_config, config_from_selection, default_ui_selection, fresh_ui_selection,
                      merge_config, parse_csv_list, seed_presets)
from .runner import Runner, next_try
from .scoring import _fold, _matches, destination_of
from .sources import SourceError, build_source
from .sources.base import contract_of, looks_truncated

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s — %(message)s")
log = logging.getLogger("vie")

HERE = Path(__file__).parent
settings = load_settings()
db = DB(settings.db_path)
seed_presets(db)
settings.apply_db(db)
if not settings.secret_key:
    generated = secrets.token_urlsafe(32)
    db.set_setting("secret_key", generated)
    settings.secret_key = generated
    log.info("SECRET_KEY généré et persisté dans SQLite")
SECRET = settings.secret_key

runner = Runner(settings, db)
scheduler = AsyncIOScheduler(timezone=settings.timezone)
TZ = ZoneInfo(settings.timezone)

# Un scan manuel n'est accepté que 15 min après le départ du précédent : Business France freine
# au-delà de ~100 requêtes/min, et n'importe quel appareil du réseau peut cliquer (pas de connexion).
MANUAL_COOLDOWN = timedelta(minutes=15)


def needs_setup() -> bool:
    """True uniquement sur une installation neuve (base vide, aucun profil enregistré en BDD)."""
    if db.get_setting("setup_done") or db.get_setting("config"):
        return False
    if not db.is_empty():
        return False
    return not settings.raw or bool(settings.raw.get("needs_setup"))


def _reschedule_jobs(*, run_scan_now: bool = False) -> None:
    """Met à jour les déclencheurs APScheduler après un changement de configuration à chaud."""
    if not scheduler.running:
        return
    interval = IntervalTrigger(minutes=settings.scan_interval_minutes, jitter=120)
    if scheduler.get_job("scan"):
        scheduler.reschedule_job("scan", trigger=interval)
        if run_scan_now:
            scheduler.modify_job("scan", next_run_time=datetime.now(timezone.utc))
    else:
        scan_kw: dict[str, Any] = {"id": "scan", "max_instances": 1, "coalesce": True}
        if run_scan_now:
            scan_kw["next_run_time"] = datetime.now(timezone.utc)
        scheduler.add_job(runner.scan_all, interval, **scan_kw)
    hh, mm = settings.digest_time
    cron = CronTrigger(hour=hh, minute=mm, timezone=settings.timezone)
    if scheduler.get_job("digest"):
        scheduler.reschedule_job("digest", trigger=cron)
    else:
        scheduler.add_job(runner.daily, cron, id="digest", max_instances=1,
                          coalesce=True, misfire_grace_time=3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    interrupted = db.cleanup_interrupted_runs()
    if interrupted:
        log.warning("%d scan(s) interrompu(s) clôturé(s) au démarrage", interrupted)
    changed = runner.rescore_all()
    if changed:
        log.info("Profil modifié : %d scores recalculés", changed)
    pending_setup = needs_setup()
    first_scan = None if pending_setup else datetime.now(timezone.utc)
    scheduler.add_job(runner.scan_all, IntervalTrigger(minutes=settings.scan_interval_minutes, jitter=120),
                      id="scan", next_run_time=first_scan, max_instances=1, coalesce=True)
    hh, mm = settings.digest_time
    digest_kw: dict[str, Any] = {"id": "digest", "max_instances": 1, "coalesce": True, "misfire_grace_time": 3600}
    if pending_setup:
        digest_kw["next_run_time"] = None
    scheduler.add_job(runner.daily, CronTrigger(hour=hh, minute=mm, timezone=settings.timezone), **digest_kw)
    if os.environ.get("DISABLE_SCHEDULER") != "1":
        scheduler.start()
        runner.bot.start()
        if pending_setup:
            log.info("Planificateur en attente de la configuration initiale (/setup)")
        else:
            log.info("Planificateur lancé : scan toutes les %d min, résumé à %02d:%02d",
                     settings.scan_interval_minutes, hh, mm)
    else:
        log.info("Planificateur désactivé (DISABLE_SCHEDULER=1) : scans à la main seulement")
    yield
    await runner.bot.stop()
    task = getattr(app.state, "scan_task", None)
    if task and not task.done():
        task.cancel()
    if scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(title="VIE Scraper", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=SECRET, session_cookie="viewatch",
                   max_age=60 * 60 * 24 * 30, same_site="lax", https_only=settings.cookie_secure)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


# ── Dates ─────────────────────────────────────────────────────
def parse_utc(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace(" ", "T"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def local_dt(s: str | None, fmt: str = "%d/%m %H:%M") -> str:
    d = parse_utc(s)
    return d.astimezone(TZ).strftime(fmt) if d else (s or "")


MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


def short_date(s: str | None) -> str:
    if not s:
        return ""
    if len(s) == 7 and s[4] == "-" and s[5:].isdigit() and 1 <= int(s[5:]) <= 12:  # « 2027-03 » : mois seul
        return f"{MOIS[int(s[5:]) - 1]} {s[:4]}"
    try:
        return datetime.fromisoformat(s[:10]).strftime("%d/%m/%y")
    except ValueError:
        return s[:10]


def day_month(s: str | None) -> str:
    """« 2026-11-24 » → « 24/11 » (l'année seulement si ce n'est pas l'année en cours)."""
    if not s:
        return ""
    try:
        d = datetime.fromisoformat(s[:10])
    except ValueError:
        return s[:10]
    return d.strftime("%d/%m" if d.year == datetime.now(TZ).year else "%d/%m/%y")


def ago(s: str | None, prefix: bool = True) -> str:
    d = parse_utc(s)
    if not d:
        return s or ""
    sec = (datetime.now(timezone.utc) - d).total_seconds()
    if sec < 3600:
        span = f"{max(1, int(sec // 60))} min"
    elif sec < 86400:
        span = f"{int(sec // 3600)} h"
    else:
        span = f"{int(sec // 86400)} j"
    return f"il y a {span}" if prefix else span


def at_time(d: datetime | None) -> str:
    """Heure locale d'un moment à venir : « 19:17 », « demain 19:17 », « 14/12 19:17 »."""
    if not d:
        return ""
    loc, today = d.astimezone(TZ), datetime.now(TZ).date()
    if loc.date() == today:
        return loc.strftime("%H:%M")
    if loc.date() == today + timedelta(days=1):
        return "demain " + loc.strftime("%H:%M")
    return loc.strftime("%d/%m %H:%M")


def is_new(o: Any) -> bool:
    """« nouvelle » = repérée il y a moins de 48 h (comme le filtre), hors stock de départ."""
    d = parse_utc(o["first_seen"])
    return bool(d) and not o["baseline"] and datetime.now(timezone.utc) - d < timedelta(hours=48)


def score_class(score: int) -> str:
    if score >= settings.instant_threshold:
        return "hot"
    if score >= settings.digest_min_score:
        return "good"
    if score >= 35:
        return "meh"
    return "low"


_PARTICLES = {"de", "du", "des", "la", "le", "les", "et", "en", "and", "of", "the"}


def soft_case(s: str | None) -> str:
    """« VINCI ENERGIES MANAGEMENT » → « Vinci Energies Management » ; garde les sigles courts (SE, EFE)
    et ne touche pas aux noms déjà en casse mixte."""
    s = s or ""
    if not s.isupper():
        return s
    out = []
    for w in s.split(" "):
        low = w.lower()
        if low in _PARTICLES:
            out.append(low)
        elif len(w) <= 3 and w.isalpha():
            out.append(w)
        else:
            out.append(w.title())
    return " ".join(out)


def quote_uid(uid: str | None) -> str:
    """Encode un identifiant d'offre pour un chemin URL (espaces, /, ?, #…)."""
    return quote(str(uid or ""), safe="")


# ── Lieu affiché ──────────────────────────────────────────────
def title_place(o: dict[str, Any]) -> str | None:
    """Lieu lu dans le titre quand c'est lui, et non le lieu publié, qui range l'offre dans une zone
    (« VIE - … - Singapour » publiée depuis Grenoble). None sinon."""
    if not o.get("zone") or o.get("kind") == "businessfrance":
        return None
    by_place = destination_of({**o, "title": "", "kind": "businessfrance"}, settings.profile)
    if by_place and by_place.get("label") == o["zone"]:
        return None
    zone = next((z for z in settings.zones if z["label"] == o["zone"]), None)
    if not zone:
        return None
    title = " " + re.sub(r"[^a-z0-9]+", " ", _fold(o.get("title") or "")) + " "
    for name in list(zone.get("countries") or []) + list(zone.get("cities") or []):
        if _matches(title, [name]):
            return country_name(name)
    return None


def decorate(o: Any, estimates: dict[str, float]) -> dict[str, Any]:
    """Ajoute à une offre ce que les pages affichent : lieu lisible, indemnité (lue ou estimée), nouveauté."""
    o = dict(o)
    o.setdefault("also", [])
    tp = title_place(o)
    city = soft_case(o.get("city"))
    country = country_name(o.get("country")) if o.get("country") else ""
    if country and _fold(country) in _fold(city or ""):
        country = ""
    published_from = ", ".join(x for x in (city, country) if x)
    if tp:
        o["place"] = f"{tp} (d'après le titre)"
        o["published_from"] = published_from
        pay, est = pay_of({"pay": o.get("pay"), "country": tp, "city": None},
                          {} if contract_of(o) == "local" else estimates)
    else:
        o["place"] = published_from
        o["published_from"] = ""
        # l'indemnité VIE d'un pays ne dit rien du salaire d'un contrat local
        pay, est = pay_of(o, {} if contract_of(o) == "local" else estimates)
    o["pay_value"], o["pay_estimated"] = pay, est
    o["is_new"] = is_new(o)
    o["contract"] = contract_of(o)
    o["overdue"] = bool(o.get("status") == "applied" and o.get("remind_at")
                        and o["remind_at"] <= date.today().isoformat())
    o["truncated"] = looks_truncated(o.get("description"))
    seen = parse_utc(o.get("last_seen"))
    o["unseen_days"] = int((datetime.now(timezone.utc) - seen).total_seconds() // 86400) if seen else 0
    return o


templates.env.globals.update(
    loop_zone_index=lambda z: settings.zone_order.index(z) if z in settings.zone_order else 9,
    zone_short=lambda z: settings.zone_short.get(z, z),
)
templates.env.filters["eur"] = eur
templates.env.filters.update(local_dt=local_dt, short_date=short_date, day_month=day_month, ago=ago,
                             score_class=score_class, at_time=at_time, country_name=country_name,
                             fromjson=lambda s: json.loads(s or "[]"), soft_case=soft_case,
                             quote_uid=quote_uid, safe_url=safe_url)


# ── Sécurité ──────────────────────────────────────────────────
# Pas de connexion : quiconque atteint l'interface peut s'en servir (voir README).
# Les actions restent protégées du CSRF par un jeton gardé dans la session.
def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(24)
        request.session["csrf"] = tok
    return tok


def check_csrf(request: Request, token: str | None) -> None:
    expected = request.session.get("csrf")
    if not expected or not token or not secrets.compare_digest(expected, token):
        raise HTTPException(403, "Jeton de sécurité invalide, recharge la page.")


# Réglages change le profil et la destination des alertes : contrairement au reste, il demande un code,
# envoyé sur le Telegram configuré (ou écrit dans les logs du conteneur). Un appareil déverrouillé le reste 30 jours.
UNLOCK_DAYS = 30
CODE_MINUTES = 10
CODE_TRIES = 5
_code: dict[str, Any] = {}


class Locked(Exception):
    pass


def is_unlocked(request: Request) -> bool:
    return needs_setup() or float(request.session.get("unlocked") or 0) > time.time()


def unlock(request: Request) -> None:
    request.session["unlocked"] = time.time() + UNLOCK_DAYS * 86400


def settings_access(request: Request) -> None:
    if not is_unlocked(request):
        raise Locked


@app.exception_handler(Locked)
async def locked(request: Request, exc: Locked):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"ok": False, "error": "Réglages verrouillés : recharge la page."}, status_code=403)
    return RedirectResponse("/deverrouiller", status_code=303)


def flash(request: Request, kind: str, text: str) -> None:
    """Message affiché une fois, à la page suivante (gardé dans la session)."""
    request.session["flash"] = {"kind": kind, "text": text}


def safe_next(target: str, default: str = "/") -> str:
    """Adresse de retour après une action : seulement une page de ce site."""
    if target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return default


def _log_task_error(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc:
        log.error("Échec du scan en arrière-plan : %s", exc, exc_info=exc)


# ── État des scans ────────────────────────────────────────────
SOURCE_KINDS = {
    "businessfrance": "site public",
    "iagora": "agrégateur",
    "workday": "site carrière",
    "phenom": "site carrière",
    "smartrecruiters": "site carrière",
    "greenhouse": "site carrière",
    "workable": "site carrière",
    "societegenerale": "site carrière",
    "engagementjeunes": "agrégateur",
    "html": "site carrière",
}


def source_state(cfg: dict[str, Any], run: Any) -> dict[str, Any]:
    """État d'une source, commun à l'accueil et à la page Sources :
    off (désactivée), never, running, ok, slowed (freinée par le site, HTTP 429), failed."""
    if not cfg.get("enabled", True):
        state = "off"
    elif not run:
        state = "never"
    elif run["ok"] is None:
        state = "running" if runner.running else "failed"
    elif run["ok"]:
        state = "ok"
    elif "429" in (run["error"] or ""):
        state = "slowed"
    else:
        state = "failed"
    return {"state": state, "run": run, "next_try": next_try(cfg, run["started_at"] if run else None)}


def cooldown_until() -> datetime | None:
    """Fin de la pause entre deux scans manuels, si on est dedans."""
    regular = {s["name"] for s in settings.sources if s.get("enabled", True) and not s.get("every_hours")}
    starts = [parse_utc(r["started_at"]) for r in db.last_runs() if r["source"] in regular]
    starts = [d for d in starts if d]
    if not starts:
        return None
    until = max(starts) + MANUAL_COOLDOWN
    return until if until > datetime.now(timezone.utc) else None


def scan_minutes(names: list[str]) -> int:
    """Durée probable d'un scan de ces sources, d'après leur dernier scan réussi."""
    total = 0.0
    for name, r in db.last_ok_runs().items():
        a, b = parse_utc(r["started_at"]), parse_utc(r["finished_at"])
        if name in names and a and b:
            total += (b - a).total_seconds()
    return max(1, round(total / 60)) if total else 5


def scan_state() -> dict[str, Any]:
    """Ce que l'accueil dit des scans : dernière mise à jour, scan en cours, vraies pannes."""
    last = {r["source"]: r for r in db.last_runs()}
    ok = db.last_ok_runs()
    states = {s["name"]: source_state(s, last.get(s["name"])) for s in settings.sources}
    regular = [s["name"] for s in settings.sources if s.get("enabled", True) and not s.get("every_hours")]
    spaced = [s["name"] for s in settings.sources if s.get("enabled", True) and s.get("every_hours")]
    finished = [parse_utc(ok[n]["finished_at"]) for n in regular if n in ok]
    last_ok = max((d for d in finished if d), default=None)
    stale_after = timedelta(minutes=2 * settings.scan_interval_minutes)
    slowed = [n for n in spaced if states[n]["state"] == "slowed"]
    retry = min((states[n]["next_try"] for n in slowed if states[n]["next_try"]), default=None)
    return {
        "running": runner.running, "source": runner.current_source,
        "last_ok": last_ok.strftime("%Y-%m-%d %H:%M:%S") if last_ok else None,
        "failed": [n for n in regular if states[n]["state"] == "failed"],
        "failed_at": max((states[n]["run"]["finished_at"] or states[n]["run"]["started_at"]
                          for n in regular if states[n]["state"] == "failed"), default=None),
        "stale": bool(last_ok) and not runner.running and datetime.now(timezone.utc) - last_ok > stale_after,
        "slowed": slowed, "slowed_retry": retry,
        "scheduler_on": scheduler.running,
        "cooldown": cooldown_until(),
    }


# ── Rendu ─────────────────────────────────────────────────────
def here(request: Request) -> str:
    q = request.url.query
    return request.url.path + ("?" + q if q else "")


def render(request: Request, name: str, status_code: int = 200, **ctx) -> HTMLResponse:
    ctx.update(request=request, csrf=csrf_token(request), cfg=settings, running=runner.running,
               here=here(request), flash=request.session.pop("flash", None))
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)


# ── Pages ─────────────────────────────────────────────────────
@app.get("/healthz")
async def healthz():
    try:
        if db.ping():
            return {"ok": True}
    except Exception as e:
        log.error("Healthcheck DB en échec : %s", e)
    raise HTTPException(503, "Base de données indisponible")


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots():
    return "User-agent: *\nDisallow: /\n"


PAGE = 40
STATUS_LABELS = {"new": "À traiter", "saved": "Favoris", "applied": "Postulé", "hidden": "Masquées",
                 "all": "Toutes, masquées comprises"}


@app.get("/", response_class=HTMLResponse)
async def offers(request: Request, q: str = "", status: str = "", source: str = "", country: str = "",
                 zone: str | None = None, min: str = "", sort: str = "score", new: str = "", contract: str = "",
                 page: int = 1):
    if needs_setup():
        return RedirectResponse("/setup", status_code=303)
    q = q.strip()
    # Note minimale : celle du résumé par défaut, mais une recherche porte sur toutes les notes
    # (sinon « python » ne cherche que parmi les quelques offres déjà au-dessus de 50).
    explicit_min = min.isdigit()
    min_score = int(min) if explicit_min else (0 if q else settings.digest_min_score)
    page = max(1, page)
    zone_order = settings.zone_order
    worldwide = settings.worldwide
    if zone is None:  # par défaut : monde entier si activé, sinon tes destinations
        zone = "all" if (worldwide or not zone_order) else "targets"
    # Par défaut, seulement les VIE. Un statut, une source ou une recherche choisis montrent tout :
    # un contrat local mis en favori ne doit pas disparaître.
    if contract not in ("vie", "local", "all"):
        contract = ""
    kind = contract or ("all" if status in ("saved", "applied", "hidden", "all") or source or q else "vie")
    res = db.listing(contract="" if kind == "all" else kind, q=q, status=status, source=source, country=country, zone=zone, min_score=min_score,
                     only_new_days=2 if new else 0, include_elsewhere=worldwide,
                     open_zones=() if explicit_min else settings.open_zones,   # une note choisie s'applique partout
                     sort=sort, limit=PAGE, offset=(page - 1) * PAGE)
    params = dict(q=q, status=status, source=source, country=country, zone=zone,
                  min=min if explicit_min else "", sort=sort, new=new, contract=contract)
    qs = lambda **kw: urlencode({k: v for k, v in {**params, **kw}.items() if v not in ("", None)})
    # Filtres actifs, chacun avec son lien pour le retirer
    active = []
    open_zone = zone in settings.open_zones and not explicit_min
    if min_score and not open_zone:
        active.append((f"Note ≥ {min_score}", qs(min="0", page="")))
    if status:
        active.append((STATUS_LABELS.get(status, status), qs(status="", page="")))
    if country:
        active.append((country_name(country), qs(country="", page="")))
    if source:
        active.append((source, qs(source="", page="")))
    if new:
        active.append(("Nouvelles (48 h)", qs(new="", page="")))
    if contract:
        active.append(({"vie": "VIE", "local": "Contrats locaux", "all": "VIE et contrats locaux"}[contract],
                       qs(contract="", page="")))
    total = res["total"]
    est = db.pay_by_country()
    return render(request, "offers.html", rows=[decorate(o, est) for o in res["rows"]], total=total, page=page,
                  pages=max(1, -(-total // PAGE)), f=params, qs=qs, zone_counts=res["zones"], zones=zone_order,
                  worldwide=worldwide, total_all=res["total_all"], n_local=res["local"] if kind == "vie" else 0, open_zone=open_zone,
                  open_shown=settings.open_zones if zone in ("targets", "asie", "all") else [],
                  countries=db.destination_countries(all_zones=worldwide), sources=db.sources(), active=active,
                  min_score=min_score, explicit_min=explicit_min, scan=scan_state(),
                  show_zone=zone in ("targets", "asie", "all"))


@app.get("/suivi", response_class=HTMLResponse)
async def follow(request: Request):
    est = db.pay_by_country()
    lists = {s: [decorate(o, est) for o in db.listing(status=s, include_inactive=True, sort="status_at",
                                                      limit=500)["rows"]] for s in ("saved", "applied")}
    applied = sorted(lists["applied"], key=lambda o: not o["overdue"])   # à relancer d'abord
    return render(request, "suivi.html", saved=lists["saved"], applied=applied, show_zone=True, show_stage=True,
                  stages=STAGES, overdue=sum(o["overdue"] for o in applied))


@app.get("/offre/{uid:path}", response_class=HTMLResponse)
async def offer_detail(request: Request, uid: str):
    row = db.get_offer(uid)
    if not row:
        raise HTTPException(404, "Offre introuvable")
    o = decorate(row, db.pay_by_country())
    o["also"] = [r for r in db.duplicate_rows_of(uid) if r["uid"] != uid]
    return render(request, "offer.html", o=o, why=json.loads(o["score_detail"] or "[]"),
                  tags=json.loads(o["tags"] or "[]"), stale_days=settings.stale_days, stages=STAGES)


@app.post("/api/status")
async def api_status(request: Request):
    check_csrf(request, request.headers.get("x-csrf"))
    try:
        body = await request.json()
    except (ValueError, TypeError):
        raise HTTPException(400, "JSON invalide")
    if not isinstance(body, dict) or body.get("status") not in STATUSES or not db.get_offer(str(body.get("uid", ""))):
        raise HTTPException(400, "Requête invalide")
    uids = db.set_status(body["uid"], body["status"])
    return JSONResponse({"ok": True, "uids": uids})


def wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


@app.post("/offre/{uid:path}/note")
async def save_note(request: Request, uid: str, note: str = Form(""), csrf: str = Form("")):
    check_csrf(request, csrf)
    if not db.set_note(uid, note):
        raise HTTPException(404, "Offre introuvable")
    if wants_json(request):
        return JSONResponse({"ok": True})
    return RedirectResponse(f"/offre/{quote_uid(uid)}", status_code=303)


@app.post("/offre/{uid:path}/status")
async def save_status(request: Request, uid: str, status: str = Form(...), csrf: str = Form("")):
    """Secours sans JavaScript ; avec JavaScript, les boutons passent par /api/status."""
    check_csrf(request, csrf)
    if status not in STATUSES:
        raise HTTPException(400)
    if not db.get_offer(uid):
        raise HTTPException(404, "Offre introuvable")
    db.set_status(uid, status)
    return RedirectResponse(f"/offre/{quote_uid(uid)}", status_code=303)


@app.post("/offre/{uid:path}/etape")
async def save_stage(request: Request, uid: str, stage: str = Form(""), remind_at: str = Form(""),
                     csrf: str = Form(""), next: str = Form("/suivi")):
    """Étape d'une candidature et date du prochain rappel (vide = aucun)."""
    check_csrf(request, csrf)
    row = db.get_offer(uid)
    if not row:
        raise HTTPException(404, "Offre introuvable")
    if stage not in STAGES or row["status"] != "applied":
        raise HTTPException(400, "Étape invalide")
    day = remind_at.strip()
    if day:
        try:
            day = date.fromisoformat(day).isoformat()
        except ValueError:
            raise HTTPException(400, "Date invalide")
    if stage != (row["stage"] or "sent"):
        db.set_stage(uid, stage)          # nouvelle étape : son rappel habituel…
        if day and day != row["remind_at"]:
            db.set_reminder(uid, day)     # …sauf si une date a été choisie en même temps
    elif day != (row["remind_at"] or ""):
        db.set_reminder(uid, day or None)
    return RedirectResponse(safe_next(next, "/suivi"), status_code=303)


@app.get("/sources", response_class=HTMLResponse)
async def sources_page(request: Request):
    last = {r["source"]: r for r in db.last_runs()}
    job = scheduler.get_job("scan") if scheduler.running else None
    digest = scheduler.get_job("digest") if scheduler.running else None
    states = {s["name"]: source_state(s, last.get(s["name"])) for s in settings.sources}
    return render(request, "sources.html", sources=settings.sources, states=states, kinds=SOURCE_KINDS,
                  recent=db.recent_runs(40), scan=scan_state(), learning=progress(db.choices()),
                  next_scan=getattr(job, "next_run_time", None), next_digest=getattr(digest, "next_run_time", None))


@app.get("/api/scan")
async def api_scan():
    """État du scan, lu toutes les 10 s par la page pendant un scan."""
    return {"running": runner.running, "source": runner.current_source, "started_at": runner.started_at,
            "new": runner.last_new}


@app.post("/scan")
async def scan_now(request: Request, csrf: str = Form(""), next: str = Form("/sources")):
    check_csrf(request, csrf)
    dest = safe_next(next, "/sources")
    until = cooldown_until()
    if runner.running:
        flash(request, "ok", "Un scan est déjà en cours.")
    elif until:
        flash(request, "warn", f"Dernier scan il y a moins de {int(MANUAL_COOLDOWN.total_seconds() // 60)} min : "
                               f"nouvel essai possible à {at_time(until)}. Business France freine les visites trop rapprochées.")
    else:
        plan = runner.plan()
        text = f"Scan lancé : {', '.join(plan['due'])}, environ {scan_minutes(plan['due'])} min."
        if plan["waiting"]:
            names = ", ".join(n for n, _ in plan["waiting"])
            first = min((t for _, t in plan["waiting"] if t), default=None)
            text += f" {names} : un seul essai par jour" + (f", prochain vers {at_time(first)}." if first else ".")
        flash(request, "ok", text)
        # on garde la tâche : sans référence, Python pourrait l'arrêter en route
        task = asyncio.create_task(runner.scan_all())
        task.add_done_callback(_log_task_error)
        app.state.scan_task = task
        await asyncio.sleep(0)  # laisse le scan démarrer avant d'afficher la page
    return RedirectResponse(dest, status_code=303)


@app.post("/test-telegram")
async def test_telegram(request: Request, csrf: str = Form(""), next: str = Form("/sources")):
    check_csrf(request, csrf)
    dest = safe_next(next, "/sources")
    ok = await runner.tg.send("✅ <b>VIE Scraper</b> : les alertes Telegram fonctionnent.")
    if ok:
        flash(request, "ok", "Message de test envoyé sur Telegram.")
    else:
        flash(request, "bad", "Échec de l'envoi Telegram : vérifie le token et le Chat ID dans Réglages.")
    return RedirectResponse(dest, status_code=303)


@app.post("/digest-now")
async def digest_now(request: Request, csrf: str = Form("")):
    check_csrf(request, csrf)
    n = await runner.send_digest()
    flash(request, "ok", f"Résumé envoyé ({n} offre{'s' if n > 1 else ''})." if n else "Résumé envoyé : aucune nouvelle offre à signaler.")
    return RedirectResponse("/sources", status_code=303)


# ── Assistant initial (/setup) & Réglages (/reglages) ─────────
CUSTOM_SOURCE_TYPES = {
    "smartrecruiters": ("SmartRecruiters", "Identifiant entreprise (ex. AirLiquide, Danone)", "AirLiquide"),
    "greenhouse": ("Greenhouse", "Identifiant du board (ex. datadog, alan)", "datadog"),
    "workable": ("Workable", "Sous-domaine du compte (ex. doctolib, qonto)", "doctolib"),
    "workday": ("Workday", "URL du portail carrière Workday (https://…myworkdayjobs.com/…)", "https://company.wd3.myworkdayjobs.com/Careers"),
    "phenom": ("Phenom", "URL de recherche carrière (https://…)", "https://careers.company.com/global/en"),
    "html": ("Page web HTML", "URL de la page offres (https://…)", "https://careers.company.com/jobs"),
}
MAX_IMPORT_BYTES = 200_000


def _to_int(val: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(str(val).strip())))
    except (TypeError, ValueError):
        return default


def _settings_ctx(*, is_setup: bool) -> dict[str, Any]:
    sel = fresh_ui_selection(db) if (is_setup and needs_setup()) else default_ui_selection(settings.raw)
    hh, mm = settings.digest_time
    return {
        "is_setup": is_setup,
        "domains": db.list_presets("domain"),
        "regions": db.list_presets("region"),
        "source_packs": db.list_presets("source_pack"),
        "alert_modes": ALERT_MODES,
        "sel": sel,
        "custom_sources": sel.get("custom_sources") or [],
        "custom_types": CUSTOM_SOURCE_TYPES,
        "scan_interval": settings.scan_interval_minutes,
        "digest_time": f"{hh:02d}:{mm:02d}",
        "has_tg_token": bool(settings.telegram_token),
        "tg_chat_id": settings.telegram_chat_id,
        "public_url": settings.public_url,
    }


@app.get("/deverrouiller", response_class=HTMLResponse)
async def unlock_page(request: Request):
    if is_unlocked(request):
        return RedirectResponse("/reglages", status_code=303)
    return render(request, "unlock.html", sent=_code.get("until", 0) > time.time(), minutes=CODE_MINUTES,
                  days=UNLOCK_DAYS)


@app.post("/deverrouiller/code")
async def unlock_send(request: Request, csrf: str = Form("")):
    check_csrf(request, csrf)
    now = time.time()
    if now - _code.get("sent", 0) < 60:
        flash(request, "warn", "Un code vient d'être envoyé : attends une minute avant d'en demander un autre.")
        return RedirectResponse("/deverrouiller", status_code=303)
    value = f"{secrets.randbelow(10 ** 6):06d}"
    _code.update(value=value, until=now + CODE_MINUTES * 60, sent=now, tries=0)
    if await runner.tg.send(f"🔐 Code pour ouvrir les Réglages : <b>{value}</b>\nValable {CODE_MINUTES} min. "
                            "Si tu n'as rien demandé, ignore ce message."):
        flash(request, "ok", "Code envoyé sur Telegram.")
    else:
        log.warning("Code pour ouvrir les Réglages : %s (valable %d min)", value, CODE_MINUTES)
        flash(request, "warn", "Telegram ne répond pas ou n'est pas configuré : le code est écrit dans les logs "
                               "(commande : docker logs vie-watch).")
    return RedirectResponse("/deverrouiller", status_code=303)


@app.post("/deverrouiller")
async def unlock_check(request: Request, csrf: str = Form(""), code: str = Form("")):
    check_csrf(request, csrf)
    valid = _code.get("until", 0) > time.time() and _code.get("tries", 0) < CODE_TRIES
    _code["tries"] = _code.get("tries", 0) + 1
    if valid and secrets.compare_digest(re.sub(r"\D", "", code), _code["value"]):
        _code["until"] = 0     # un code ne sert qu'une fois
        unlock(request)
        return RedirectResponse("/reglages", status_code=303)
    flash(request, "bad", "Code faux ou expiré." if valid else "Code expiré ou trop d'essais : demande-en un nouveau.")
    return RedirectResponse("/deverrouiller", status_code=303)


@app.get("/setup", response_class=HTMLResponse, dependencies=[Depends(settings_access)])
async def setup_page(request: Request):
    return render(request, "settings.html", **_settings_ctx(is_setup=True))


@app.get("/reglages", response_class=HTMLResponse, dependencies=[Depends(settings_access)])
async def settings_page(request: Request):
    return render(request, "settings.html", **_settings_ctx(is_setup=False))


async def _save_settings(request: Request, *, is_setup: bool) -> RedirectResponse:
    form = await request.form()
    check_csrf(request, str(form.get("csrf", "")))
    back = "/setup" if is_setup else "/reglages"
    was_pending_setup = needs_setup()

    digest_time_in = str(form.get("digest_time", "")).strip() or "08:00"
    if parse_digest_time(digest_time_in) is None:
        flash(request, "bad", "Heure du résumé invalide (attendu : HH:MM entre 00:00 et 23:59).")
        return RedirectResponse(back, status_code=303)

    clear_tg = bool(form.get("clear_telegram"))
    token_in = str(form.get("telegram_token", "")).strip()
    if not clear_tg and token_in and not is_valid_telegram_token(token_in):
        flash(request, "bad", "Format du token Telegram invalide (attendu : 123456789:AA…).")
        return RedirectResponse(back, status_code=303)

    pub_in = str(form.get("public_url", "")).strip().rstrip("/")
    if pub_in and not safe_url(pub_in):
        flash(request, "bad", "Le lien public doit commencer par http:// ou https:// avec un nom d'hôte valide.")
        return RedirectResponse(back, status_code=303)

    domains = [str(x) for x in form.getlist("domains")]
    sub_domains = [str(x) for x in form.getlist("sub_domains")]
    regions = db.list_presets("region")
    region_levels = {
        r["id"]: str(form.get(f"region_{r['id']}", ""))
        for r in regions
        if str(form.get(f"region_{r['id']}", "")) in ("priority", "wanted", "ok")
    }
    extra_keywords = parse_csv_list(str(form.get("extra_keywords", "")))
    avoid_keywords = parse_csv_list(str(form.get("avoid_keywords", "")))
    priority_cities = parse_csv_list(str(form.get("priority_cities", "")))
    excluded_countries = parse_csv_list(str(form.get("excluded_countries", "")))
    worldwide = bool(form.get("worldwide"))
    raw_dmin = str(form.get("duration_min", "")).strip()
    raw_dmax = str(form.get("duration_max", "")).strip()
    duration_min = _to_int(raw_dmin, 12, 1, 60) if raw_dmin else None
    duration_max = _to_int(raw_dmax, 24, 1, 60) if raw_dmax else None
    if duration_min is not None and duration_max is not None and duration_max < duration_min:
        duration_max = duration_min
    alert_mode = str(form.get("alert_mode", "balanced"))
    source_packs = [str(x) for x in form.getlist("source_packs")]
    scan_interval = _to_int(form.get("scan_interval_minutes"), settings.scan_interval_minutes, 10, 720)

    if was_pending_setup:
        custom_sources: list[dict[str, Any]] = []
        preserve_cities: list[str] = []
        preserve_companies: dict[str, int] = {}
    else:
        existing_sel = default_ui_selection(settings.raw)
        custom_sources = list(existing_sel.get("custom_sources") or [])
        preserve_cities = list(settings.profile.get("cities_excluded") or [])
        preserve_companies = dict(settings.profile.get("companies") or {})

    cfg = build_config(
        db,
        domains=domains,
        sub_domains=sub_domains,
        region_levels=region_levels,
        extra_keywords=extra_keywords,
        avoid_keywords=avoid_keywords,
        priority_cities=priority_cities,
        excluded_countries=excluded_countries,
        worldwide=worldwide,
        duration_min=duration_min,
        duration_max=duration_max,
        alert_mode=alert_mode,
        source_packs=source_packs,
        custom_sources=custom_sources,
        scan_interval_minutes=scan_interval,
        digest_time=digest_time_in,
        stale_days=settings.stale_days,
        preserve_cities_excluded=preserve_cities,
        preserve_companies=preserve_companies,
    )
    if was_pending_setup:
        unlock(request)   # celui qui installe garde la main sur ses réglages
    else:                 # le reste du profil, mots-clés et sources réglés à la main compris, ne bouge pas
        cfg = merge_config(settings.raw, config_from_selection(db, existing_sel, settings.raw), cfg)
    db.set_setting("config", cfg)
    db.set_setting("setup_done", True)

    # Configuration Telegram : ne pas écraser .env par des chaînes vides si l'utilisateur n'a rien configuré
    tg = dict(db.get_setting("telegram") or {})
    chat_in = str(form.get("telegram_chat_id", "")).strip()
    if clear_tg:
        tg["token"] = ""
        tg["chat_id"] = ""
    else:
        if token_in:
            tg["token"] = token_in
        if chat_in:
            tg["chat_id"] = chat_in
        elif "chat_id" in tg or settings.telegram_chat_id:
            tg["chat_id"] = ""
    if pub_in:
        tg["public_url"] = pub_in
    elif "public_url" in tg or settings.public_url:
        tg["public_url"] = ""
    if tg:
        db.set_setting("telegram", tg)

    changed = runner.reload_config()
    _reschedule_jobs(run_scan_now=False)

    if is_setup:
        can_scan = (
            not runner.running
            and os.environ.get("DISABLE_SCHEDULER") != "1"
            and (was_pending_setup or cooldown_until() is None)
        )
        if can_scan:
            task = asyncio.create_task(runner.scan_all())
            task.add_done_callback(_log_task_error)
            app.state.scan_task = task
            await asyncio.sleep(0)
            flash(request, "ok", "Profil enregistré ! Le premier scan des offres VIE est lancé en arrière-plan.")
        else:
            flash(request, "ok", "Profil enregistré ! Tu peux lancer un scan depuis Sources.")
        return RedirectResponse("/", status_code=303)

    msg = f"Réglages enregistrés ({len(settings.sources)} sources actives"
    msg += f", {changed} scores recalculés)." if changed else ")."
    flash(request, "ok", msg)
    return RedirectResponse("/reglages", status_code=303)


@app.post("/setup", dependencies=[Depends(settings_access)])
async def save_setup(request: Request):
    return await _save_settings(request, is_setup=True)


@app.post("/reglages", dependencies=[Depends(settings_access)])
async def save_settings(request: Request):
    return await _save_settings(request, is_setup=False)


@app.post("/reglages/source", dependencies=[Depends(settings_access)])
async def add_custom_source(
    request: Request,
    csrf: str = Form(""),
    name: str = Form(""),
    kind: str = Form(""),
    target: str = Form(""),
    item_selector: str = Form(""),
    country: str = Form(""),
):
    check_csrf(request, csrf)
    name = name.strip()
    kind = kind.strip()
    target = target.strip()
    if not name or kind not in CUSTOM_SOURCE_TYPES or not target:
        flash(request, "bad", "Renseigne un nom, un type de scraper et l'identifiant ou l'URL.")
        return RedirectResponse("/reglages#sources-custom", status_code=303)

    src: dict[str, Any] = {"name": name, "type": kind, "enabled": True}
    if kind == "smartrecruiters":
        src["company_id"] = target
    elif kind == "greenhouse":
        src["board"] = target
    elif kind == "workable":
        src["account"] = target
    else:
        if not safe_scrape_url(target):
            flash(request, "bad", "L'URL doit être une adresse publique http:// ou https:// valide.")
            return RedirectResponse("/reglages#sources-custom", status_code=303)
        src["url"] = target
        if kind == "workday":
            src["every_hours"] = 24
        elif kind == "html":
            sel_css = item_selector.strip()
            if not sel_css:
                flash(request, "bad", "Un sélecteur CSS (item_selector) est requis pour une page HTML.")
                return RedirectResponse("/reglages#sources-custom", status_code=303)
            src["item_selector"] = sel_css
            if country.strip():
                src["country"] = country.strip()

    try:
        build_source(src)
    except (SourceError, KeyError, TypeError, ValueError) as e:
        flash(request, "bad", f"Source invalide : {e}")
        return RedirectResponse("/reglages#sources-custom", status_code=303)

    raw = dict(settings.raw)
    raw.pop("needs_setup", None)
    sources = [dict(s) for s in (raw.get("sources") or []) if isinstance(s, dict) and s.get("name")]
    if any(s.get("name", "").lower() == name.lower() for s in sources):
        flash(request, "warn", f"Une source nommée « {name} » existe déjà.")
        return RedirectResponse("/reglages#sources-custom", status_code=303)
    sources.append(src)
    raw["sources"] = sources
    ui_sel = dict(default_ui_selection(raw))
    customs = [dict(s) for s in (ui_sel.get("custom_sources") or []) if s.get("name", "").lower() != name.lower()]
    customs.append(src)
    ui_sel["custom_sources"] = customs
    raw["ui_selection"] = ui_sel

    db.set_setting("config", raw)
    db.set_setting("setup_done", True)
    runner.reload_config()
    flash(request, "ok", f"Source « {name} » ajoutée et chargée immédiatement.")
    return RedirectResponse("/reglages#sources-custom", status_code=303)


@app.post("/reglages/source/delete", dependencies=[Depends(settings_access)])
async def delete_custom_source(request: Request, csrf: str = Form(""), name: str = Form("")):
    check_csrf(request, csrf)
    name = name.strip()
    raw = dict(settings.raw)
    ui_sel = dict(default_ui_selection(raw))
    customs = [dict(s) for s in (ui_sel.get("custom_sources") or []) if isinstance(s, dict)]
    if not any(s.get("name") == name for s in customs):
        flash(request, "warn", "Seules les sources personnalisées peuvent être supprimées ici (décoche un pack pour désactiver ses sources).")
        return RedirectResponse("/reglages#sources-custom", status_code=303)
    raw["sources"] = [dict(s) for s in (raw.get("sources") or []) if isinstance(s, dict) and s.get("name") != name]
    ui_sel["custom_sources"] = [s for s in customs if s.get("name") != name]
    raw["ui_selection"] = ui_sel
    db.set_setting("config", raw)
    runner.reload_config()
    flash(request, "ok", f"Source « {name} » supprimée.")
    return RedirectResponse("/reglages#sources-custom", status_code=303)


@app.post("/api/telegram-detect", dependencies=[Depends(settings_access)])
async def api_telegram_detect(request: Request):
    check_csrf(request, request.headers.get("x-csrf"))
    try:
        body = await request.json()
    except (ValueError, TypeError):
        body = {}
    token = str((body or {}).get("token") or "").strip() or settings.telegram_token
    if not token:
        return JSONResponse({"ok": False, "error": "Colle d'abord le token de ton bot Telegram."}, status_code=400)
    try:
        # Telegram n'accepte qu'une lecture à la fois : les boutons font une pause pendant la détection
        await runner.bot.stop()
        try:
            chats = await detect_chat_ids(token, transport=runner.tg.transport)
        finally:
            if scheduler.running:
                runner.bot.start()
        if token == settings.telegram_token:   # messages déjà lus par les boutons
            known = {c["id"] for c in chats}
            chats += [{"id": i, "name": n} for i, n in (db.get_setting("tg_chats") or {}).items() if i not in known]
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    except Exception:
        log.exception("Erreur inattendue lors de la détection Telegram")
        return JSONResponse({"ok": False, "error": "Erreur inattendue lors de la détection Telegram."}, status_code=500)
    return JSONResponse({"ok": True, "chats": chats})


@app.get("/reglages/export", dependencies=[Depends(settings_access)])
async def export_config():
    clean = {k: v for k, v in settings.raw.items() if k != "needs_setup"}
    text = yaml.safe_dump(clean, allow_unicode=True, sort_keys=False)
    return Response(
        content=text,
        media_type="text/yaml; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="config.yaml"'},
    )


@app.post("/reglages/import", dependencies=[Depends(settings_access)])
async def import_config(request: Request, csrf: str = Form(""), yaml_text: str = Form("")):
    check_csrf(request, csrf)
    if len(yaml_text.encode("utf-8", errors="ignore")) > MAX_IMPORT_BYTES:
        flash(request, "bad", "Fichier YAML trop volumineux (limite : 200 Ko).")
        return RedirectResponse("/reglages#avance", status_code=303)
    try:
        parsed = yaml.safe_load(yaml_text)
    except yaml.YAMLError as e:
        flash(request, "bad", f"YAML invalide : {e}")
        return RedirectResponse("/reglages#avance", status_code=303)
    validated, err = validate_config(parsed)
    if err or validated is None:
        flash(request, "bad", err or "Configuration YAML invalide.")
        return RedirectResponse("/reglages#avance", status_code=303)
    db.set_setting("config", validated)
    db.set_setting("setup_done", True)
    changed = runner.reload_config()
    _reschedule_jobs(run_scan_now=False)
    flash(request, "ok", f"Configuration importée ({len(settings.sources)} sources, {changed} scores recalculés).")
    return RedirectResponse("/reglages", status_code=303)


@app.exception_handler(404)
async def not_found(request: Request, exc):
    return render(request, "404.html", status_code=404)
