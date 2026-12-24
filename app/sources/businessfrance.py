"""Business France (mon-vie-via.businessfrance.fr), lu avec un navigateur sans écran.

Depuis fin 2026, le site charge ses offres en JavaScript auprès d'une API qui
refuse les requêtes directes : le HTML brut ne contient aucune offre. On ouvre
donc la page de recherche publique dans Chromium (Playwright), on clique sur
« Voir plus d'offres » jusqu'à tout afficher, puis on lit les cartes.

Les cartes ne donnent ni les spécialités ni le nombre de candidats : le domaine
est reconnu par les mots-clés métier du titre (profile.domain_keywords), comme
pour les sites carrières. Les nouvelles offres sont complétées par leur page de
détail (description complète, date de publication, indemnité mensuelle).
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import logging
import re
from typing import Any, AsyncIterator

import httpx

from .base import USER_AGENT, Source, SourceError, clean, parse_eur

log = logging.getLogger("vie")

SITE = "https://mon-vie-via.businessfrance.fr"
SEARCH_URL = SITE + "/offres/recherche"
CARD = "figcaption.offer-content"
MORE_BUTTON = "a.see-more-btn"
SEARCH_API = "/api/Offers/search"      # appelée par la page à chaque « Voir plus »
BLOCKED_RESOURCES = {"image", "font", "media"}

# Lit toutes les cartes affichées (textContent : la casse d'origine, pas celle imposée par le CSS)
JS_CARDS = r"""(sel) => [...document.querySelectorAll(sel)].map(c => {
  const t = q => { const e = c.querySelector(q); return e ? e.textContent : null; };
  const a = c.querySelector("a[href*='/offres/']");
  return {
    href: a ? a.getAttribute('href') : null,
    company: t('.organization-name'), title: t('.mission-title'), location: t('.location'),
    excerpt: t('.mission-excerpt'),
    meta: [...c.querySelectorAll('.meta-list li')].map(li => li.textContent),
  };
})"""

# Page de détail : sections « La mission », « Le profil idéal », la date de publication
# et l'indemnité (« INDEMNITE MENSUELLE : 4063.89 € », fixée par décret selon le pays)
JS_DETAIL = r"""() => {
  const head = document.querySelector('section.detail_offre');
  const parts = [...document.querySelectorAll('section.present_entreprise')]
    .filter(s => { const h = s.querySelector('h1'); return h && /mission|profil/i.test(h.textContent); })
    .map(s => s.innerText);
  const main = document.querySelector('main') || document.body;
  const pay = main.innerText.match(/INDEMNIT[ÉE]E?S?\s+MENSUELLES?\s*:?\s*([0-9][0-9\s.,]*)\s*(?:€|EUR)/i);
  return { head: head ? head.innerText : '', parts, pay: pay ? pay[1] : null };
}"""

ID_RE = re.compile(r"/offres/(\d+)")
TOTAL_RE = re.compile(r"(\d[\d\s ]*)\s*offres?\s+trouvée", re.I)
DURATION_RE = re.compile(r"(\d+)\s*mois", re.I)
PUBLISHED_RE = re.compile(r"Publi[ée]+e? le\s*(\d{2})/(\d{2})/(\d{4})", re.I)


def split_location(text: str | None) -> tuple[str | None, str | None]:
    """« BELGIQUE - BRUXELLES » → (pays, ville)."""
    s = clean(text)
    if not s:
        return None, None
    if " - " in s:
        country, city = s.split(" - ", 1)
        return clean(country), clean(city)
    return s, None


def parse_detail(head: str, parts: list[str], pay: str | None = None) -> dict[str, Any]:
    """Texte de la page de détail → description, date de publication (ISO) et indemnité mensuelle (€)."""
    out: dict[str, Any] = {}
    m = PUBLISHED_RE.search(head or "")
    if m:
        out["published_at"] = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    desc = "\n\n".join(p.strip() for p in parts if p and p.strip())
    if desc:
        out["description"] = desc
    amount = parse_eur(pay)
    if amount:
        out["pay"] = amount
    return out


class BusinessFranceSource(Source):
    kind = "businessfrance"
    max_enrich = 30
    max_clicks = 400        # 6 offres par clic : de quoi lire ~2 400 offres
    # Le site limite son API (~100 requêtes/min, puis 429) : une seconde entre deux
    # « Voir plus », et en cas de blocage on attend avant de réessayer.
    click_pause = 1.0
    more_timeout = 20.0
    retry_waits = (30, 60, 90)
    detail_pause = 1.0
    detail_retry_wait = 30

    def __init__(self, name: str, cfg: dict[str, Any]):
        super().__init__(name, cfg)
        self._keep_browser = False
        self._pw: Any = None
        self._browser: Any = None

    @property
    def offer_url(self) -> str:
        return self.cfg.get("offer_url", SITE + "/offres/{id}")

    @asynccontextmanager
    async def session(self) -> AsyncIterator[None]:
        """Réutilise une seule instance Chromium pour fetch + enrich + backfill_details (démarrage paresseux)."""
        self._keep_browser = True
        try:
            yield
        finally:
            self._keep_browser = False
            if self._browser is not None:
                try:
                    await self._browser.close()
                finally:
                    self._browser = None
            if self._pw is not None:
                try:
                    await self._pw.stop()
                finally:
                    self._pw = None

    @asynccontextmanager
    async def _browser_page(self) -> AsyncIterator[Any]:
        try:
            from playwright.async_api import async_playwright
        except ImportError as e:  # pragma: no cover
            raise SourceError("Playwright n'est pas installé (pip install playwright && playwright install chromium)") from e

        launch_args = ["--disable-dev-shm-usage"]
        ephemeral_pw = None
        ephemeral_browser = None
        if self._keep_browser:
            if self._browser is None:
                self._pw = await async_playwright().start()
                self._browser = await self._pw.chromium.launch(headless=True, args=launch_args)
            browser = self._browser
        else:
            ephemeral_pw = await async_playwright().start()
            ephemeral_browser = await ephemeral_pw.chromium.launch(headless=True, args=launch_args)
            browser = ephemeral_browser

        page = await browser.new_page(locale="fr-FR", user_agent=USER_AGENT)
        await page.route(
            "**/*",
            lambda route: route.abort() if route.request.resource_type in BLOCKED_RESOURCES else route.continue_(),
        )
        try:
            yield page
        finally:
            await page.close()
            if ephemeral_browser is not None:
                await ephemeral_browser.close()
            if ephemeral_pw is not None:
                await ephemeral_pw.stop()

    def normalize_card(self, c: dict[str, Any]) -> dict[str, Any] | None:
        m = ID_RE.search(c.get("href") or "")
        if not m:
            return None
        oid = m.group(1)
        country, city = split_location(c.get("location"))
        meta = [clean(x) or "" for x in c.get("meta") or []]
        duration = next((int(d.group(1)) for x in meta if (d := DURATION_RE.search(x))), None)
        return self.offer(
            oid,
            title=clean(c.get("title")) or "(sans titre)",
            company=clean(c.get("company")),
            city=city,
            country=country,
            duration=duration,
            url=self.offer_url.format(id=oid),
            description=clean(c.get("excerpt")),
            tags=["VIA"] if "VIA" in meta else [],
            raw={k: c.get(k) for k in ("href", "location", "meta")},
        )

    COOKIE_DISMISS_SELECTORS = (
        "#didomi-notice-disagree-button",
        ".didomi-continue-without-agreeing",
        "#didomi-notice-x-button",
        "#didomi-notice-agree-button",
    )

    async def _dismiss_cookies(self, page: Any) -> bool:
        """Ferme le bandeau cookies Didomi s'il recouvre la page et bloque les clics."""
        for sel in self.COOKIE_DISMISS_SELECTORS:
            loc = page.locator(sel)
            try:
                if await loc.count() and await loc.first.is_visible():
                    await loc.first.click(timeout=5_000)
                    await page.locator("#didomi-popup").wait_for(state="hidden", timeout=5_000)
                    return True
            except Exception:
                continue
        return False

    # ── Navigateur ───────────────────────────────────────────
    async def _scrape_cards(self) -> tuple[list[dict[str, Any]], int | None]:
        """Ouvre la recherche, affiche toutes les offres, renvoie (cartes brutes, total annoncé)."""
        try:
            from playwright.async_api import TimeoutError as PwTimeout
        except ImportError as e:  # pragma: no cover
            raise SourceError("Playwright n'est pas installé (pip install playwright && playwright install chromium)") from e

        end = asyncio.Event()   # le site a répondu « 0 offre » : tout est lu

        async def on_response(r: Any) -> None:
            if SEARCH_API not in r.url or r.status != 200:
                return
            try:
                data = await r.json()
            except Exception:  # réponse illisible ou page déjà fermée
                return
            if isinstance(data, dict) and data.get("result") == []:
                end.set()

        async with self._browser_page() as page:
            page.on("response", on_response)
            await page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=60_000)
            try:
                await page.wait_for_selector(CARD, timeout=30_000)
            except PwTimeout as e:
                raise SourceError("Aucune offre affichée sur la page de recherche (site modifié ?)") from e
            await self._dismiss_cookies(page)
            m = TOTAL_RE.search(await page.inner_text("body"))
            total = int(re.sub(r"\D", "", m.group(1))) if m else None

            async def click_more(button: Any, n: int) -> bool | None:
                await button.first.click(timeout=15_000)
                deadline = asyncio.get_running_loop().time() + self.more_timeout
                while asyncio.get_running_loop().time() < deadline:
                    if await page.locator(CARD).count() > n:
                        return True
                    if end.is_set():
                        return None
                    await asyncio.sleep(0.2)
                return False

            async def show_more(n: int) -> bool | None:
                """Clique sur « Voir plus » : True si de nouvelles cartes sont apparues, False si rien
                n'est venu (site qui freine), None si tout est lu. Le bouton reste affiché même à la fin :
                c'est la réponse « 0 offre » du site qui fait foi."""
                button = page.locator(MORE_BUTTON)
                if not await button.count():
                    return None
                try:
                    grew = await click_more(button, n)
                except PwTimeout:  # clic impossible : bouton recouvert
                    grew = False
                if grew is False and await self._dismiss_cookies(page):
                    try:
                        return await click_more(button, n)
                    except PwTimeout:
                        return False
                return grew

            for _ in range(self.max_clicks):
                n = await page.locator(CARD).count()
                if total is not None and n >= total:
                    break
                grew = await show_more(n)
                for wait in self.retry_waits if grew is False else ():
                    log.info("Business France : le site freine (%d offres lues), pause de %d s", n, wait)
                    await asyncio.sleep(wait)
                    grew = await show_more(n)
                    if grew is not False:
                        break
                if not grew:
                    break
                await asyncio.sleep(self.click_pause)
            n = await page.locator(CARD).count()
            if end.is_set() and total is not None and n < total:
                log.info("Business France : fin de liste à %d offres sur %d annoncées "
                         "(paquet sauté pendant un ralentissement ?)", n, total)
            cards = await page.evaluate(JS_CARDS, CARD)
        return cards, total

    async def _scrape_details(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        """Pages de détail des offres données → {id: {description, published_at, pay}}. Silencieux en cas d'échec."""
        out: dict[str, dict[str, Any]] = {}
        failures = 0
        async with self._browser_page() as page:
            for oid in ids:
                try:
                    await page.goto(self.offer_url.format(id=oid), wait_until="domcontentloaded", timeout=45_000)
                    await page.wait_for_selector("section.detail_offre h1", timeout=20_000)
                    d = await page.evaluate(JS_DETAIL)
                    out[oid] = parse_detail(d.get("head", ""), d.get("parts") or [], d.get("pay"))
                    failures = 0
                except Exception as e:
                    failures += 1
                    log.warning("Business France : détail %s illisible (%s)", oid, type(e).__name__)
                    if failures >= 3:
                        break  # 3 échecs d'affilée : site modifié ou bloqué, on n'insiste pas
                    await asyncio.sleep(self.detail_retry_wait)  # souvent le site qui freine
                await asyncio.sleep(self.detail_pause)
        return out

    # ── Interface Source ─────────────────────────────────────
    async def fetch(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        cards, total = await self._scrape_cards()
        seen: dict[str, dict[str, Any]] = {}
        for c in cards:
            o = self.normalize_card(c)
            if o and o["external_id"] not in seen:
                seen[o["external_id"]] = o
        offers = list(seen.values())
        if not offers:
            raise SourceError("Aucune offre lue sur Business France (mise en page changée ?)")
        if total and len(offers) < 0.9 * total:
            # Liste partielle : on préfère échouer plutôt que de marquer des offres comme retirées
            raise SourceError(f"Lecture incomplète : {len(offers)} offres lues sur {total} annoncées")
        return offers

    async def enrich(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> None:
        todo = offers[: self.max_enrich]
        if not todo:
            return
        details = await self._scrape_details([o["external_id"] for o in todo])
        for o in todo:
            d = details.get(o["external_id"]) or {}
            if d.get("description"):
                o["description"] = d["description"]
            if d.get("published_at"):
                o["published_at"] = d["published_at"]
            if d.get("pay"):
                o["pay"] = d["pay"]

    # Offres déjà connues : indemnité et description complète (la carte n'en donne qu'un extrait)
    backfill_limit = 20
    detail_gives_pay = True

    async def details_for(self, client: httpx.AsyncClient, offers: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return await self._scrape_details([o["external_id"] for o in offers])
