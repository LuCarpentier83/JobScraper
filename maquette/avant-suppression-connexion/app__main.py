"""Application web : interface + planificateur des scans."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from .auth import LoginLimiter, verify_password
from .config import load_settings
from .db import DB, STATUSES
from .runner import Runner

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s — %(message)s")
log = logging.getLogger("vie")

HERE = Path(__file__).parent
settings = load_settings()
db = DB(settings.db_path)
runner = Runner(settings, db)
scheduler = AsyncIOScheduler(timezone=settings.timezone)
limiter = LoginLimiter()
TZ = ZoneInfo(settings.timezone)

if not settings.secret_key:
    log.warning("SECRET_KEY absent : clé temporaire générée (tu seras déconnecté à chaque redémarrage)")
SECRET = settings.secret_key or secrets.token_urlsafe(32)


@asynccontextmanager
async def lifespan(app: FastAPI):
    changed = runner.rescore_all()
    if changed:
        log.info("Profil modifié : %d scores recalculés", changed)
    scheduler.add_job(runner.scan_all, IntervalTrigger(minutes=settings.scan_interval_minutes, jitter=120),
                      id="scan", next_run_time=datetime.now(timezone.utc), max_instances=1, coalesce=True)
    hh, mm = settings.digest_time
    scheduler.add_job(runner.send_digest, CronTrigger(hour=hh, minute=mm, timezone=settings.timezone),
                      id="digest", max_instances=1, coalesce=True, misfire_grace_time=3600)
    if os.environ.get("DISABLE_SCHEDULER") != "1":
        scheduler.start()
    log.info("Planificateur lancé : scan toutes les %d min, résumé à %02d:%02d",
             settings.scan_interval_minutes, hh, mm)
    yield
    if scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(title="VIE Watch", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=SECRET, session_cookie="viewatch",
                   max_age=60 * 60 * 24 * 30, same_site="lax", https_only=settings.cookie_secure)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


# ── Filtres Jinja ─────────────────────────────────────────────
def local_dt(s: str | None, fmt: str = "%d/%m %H:%M") -> str:
    if not s:
        return ""
    try:
        d = datetime.fromisoformat(s.replace(" ", "T"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(TZ).strftime(fmt)
    except ValueError:
        return s


def short_date(s: str | None) -> str:
    if not s:
        return ""
    try:
        return datetime.fromisoformat(s[:10]).strftime("%d/%m/%y")
    except ValueError:
        return s[:10]


def ago(s: str | None) -> str:
    if not s:
        return ""
    try:
        d = datetime.fromisoformat(s.replace(" ", "T"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
    except ValueError:
        return s
    sec = (datetime.now(timezone.utc) - d).total_seconds()
    if sec < 3600:
        return f"il y a {max(1, int(sec // 60))} min"
    if sec < 86400:
        return f"il y a {int(sec // 3600)} h"
    return f"il y a {int(sec // 86400)} j"


def score_class(score: int) -> str:
    if score >= settings.instant_threshold:
        return "hot"
    if score >= settings.digest_min_score:
        return "good"
    if score >= 35:
        return "meh"
    return "low"


_zone_order = [z["label"] for z in settings.profile.get("destinations") or [] if not z.get("default")]
templates.env.globals["loop_zone_index"] = lambda z: _zone_order.index(z) if z in _zone_order else 9
templates.env.filters.update(local_dt=local_dt, short_date=short_date, ago=ago, score_class=score_class,
                             fromjson=lambda s: json.loads(s or "[]"), title_case=lambda s: (s or "").title())


# ── Sécurité ──────────────────────────────────────────────────
class NeedLogin(Exception):
    pass


@app.exception_handler(NeedLogin)
async def _need_login(request: Request, exc: NeedLogin):
    nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse("/login?" + urlencode({"next": nxt}), status_code=303)


def require_user(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise NeedLogin()
    return user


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


def render(request: Request, name: str, **ctx) -> HTMLResponse:
    ctx.update(request=request, csrf=csrf_token(request), user=request.session.get("user"),
               cfg=settings, running=runner.running)
    return templates.TemplateResponse(request, name, ctx)


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "?")


# ── Pages ─────────────────────────────────────────────────────
@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, next: str = "/"):
    return render(request, "login.html", next=next, error=None,
                  misconfigured=not settings.admin_password_hash)


@app.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...),
                next: str = Form("/"), csrf: str = Form("")):
    check_csrf(request, csrf)
    ip = client_ip(request)
    if limiter.blocked(ip):
        return render(request, "login.html", next=next, misconfigured=False,
                      error="Trop d'essais. Réessaie dans 15 minutes.")
    ok = (settings.admin_password_hash
          and secrets.compare_digest(username.strip().lower(), settings.admin_username.lower())
          and verify_password(password, settings.admin_password_hash))
    if not ok:
        limiter.fail(ip)
        await asyncio.sleep(1)
        return render(request, "login.html", next=next, misconfigured=not settings.admin_password_hash,
                      error="Identifiant ou mot de passe incorrect.")
    limiter.reset(ip)
    request.session.clear()
    request.session["user"] = settings.admin_username
    safe_next = next if next.startswith("/") and not next.startswith("//") else "/"
    return RedirectResponse(safe_next, status_code=303)


@app.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


PAGE = 40


@app.get("/", response_class=HTMLResponse)
async def offers(request: Request, q: str = "", status: str = "", source: str = "", country: str = "",
                 zone: str = "", min: str = "", sort: str = "score", new: str = "", page: int = 1):
    require_user(request)
    min_score = int(min) if min.isdigit() else settings.digest_min_score
    new_days = 2 if new else 0
    page = max(1, page)
    rows, total = db.search(q=q.strip(), status=status, source=source, country=country, zone=zone,
                            min_score=min_score,
                            only_new_days=new_days, sort=sort, limit=PAGE, offset=(page - 1) * PAGE)
    params = dict(q=q, status=status, source=source, country=country, zone=zone, min=str(min_score),
                  sort=sort, new=new)
    qs = lambda **kw: urlencode({k: v for k, v in {**params, **kw}.items() if v not in ("", None)})
    return render(request, "offers.html", rows=rows, total=total, page=page,
                  pages=max(1, -(-total // PAGE)), f=params, qs=qs, facets=db.facets(min_score),
                  zones=[z["label"] for z in settings.profile.get("destinations") or [] if not z.get("default")],
                  stats=db.stats(), runs=db.last_runs(), statuses=STATUSES)


@app.get("/offre/{uid:path}", response_class=HTMLResponse)
async def offer_detail(request: Request, uid: str):
    require_user(request)
    o = db.get_offer(uid)
    if not o:
        raise HTTPException(404, "Offre introuvable")
    return render(request, "offer.html", o=o, why=json.loads(o["score_detail"] or "[]"),
                  tags=json.loads(o["tags"] or "[]"))


@app.post("/api/status")
async def api_status(request: Request):
    require_user(request)
    body = await request.json()
    check_csrf(request, request.headers.get("x-csrf"))
    if body.get("status") not in STATUSES or not db.get_offer(body.get("uid", "")):
        raise HTTPException(400, "Requête invalide")
    db.set_status(body["uid"], body["status"])
    return JSONResponse({"ok": True})


@app.post("/offre/{uid:path}/note")
async def save_note(request: Request, uid: str, note: str = Form(""), csrf: str = Form("")):
    require_user(request)
    check_csrf(request, csrf)
    db.set_note(uid, note)
    return RedirectResponse(f"/offre/{uid}", status_code=303)


@app.post("/offre/{uid:path}/status")
async def save_status(request: Request, uid: str, status: str = Form(...), csrf: str = Form("")):
    require_user(request)
    check_csrf(request, csrf)
    if status not in STATUSES:
        raise HTTPException(400)
    db.set_status(uid, status)
    return RedirectResponse(f"/offre/{uid}", status_code=303)


@app.get("/sources", response_class=HTMLResponse)
async def sources_page(request: Request, msg: str = ""):
    require_user(request)
    last = {r["source"]: r for r in db.last_runs()}
    job = scheduler.get_job("scan")
    digest = scheduler.get_job("digest")
    return render(request, "sources.html", sources=settings.sources, last=last, recent=db.recent_runs(40),
                  next_scan=getattr(job, "next_run_time", None),
                  next_digest=getattr(digest, "next_run_time", None), msg=msg)


@app.post("/scan")
async def scan_now(request: Request, csrf: str = Form("")):
    require_user(request)
    check_csrf(request, csrf)
    if not runner.running:
        asyncio.create_task(runner.scan_all())
    return RedirectResponse("/sources?msg=scan", status_code=303)


@app.post("/test-telegram")
async def test_telegram(request: Request, csrf: str = Form("")):
    require_user(request)
    check_csrf(request, csrf)
    ok = await runner.tg.send("✅ <b>VIE Watch</b> : les alertes Telegram fonctionnent.")
    return RedirectResponse(f"/sources?msg={'tg_ok' if ok else 'tg_fail'}", status_code=303)


@app.post("/digest-now")
async def digest_now(request: Request, csrf: str = Form("")):
    require_user(request)
    check_csrf(request, csrf)
    await runner.send_digest()
    return RedirectResponse("/sources?msg=digest", status_code=303)


@app.exception_handler(404)
async def not_found(request: Request, exc):
    return Response("Page introuvable", status_code=404, media_type="text/plain; charset=utf-8")
