"""Liste des offres : recherche plein texte, regroupement des doublons, ordre d'affichage.

Le corpus est petit (≈ 1 200 offres, une centaine dans tes destinations) : ces étapes se font en
Python sur les lignes déjà filtrées par SQLite, ce qui permet d'ignorer les accents, de comprendre
« Japan » comme « Japon » et de reconnaître une même offre publiée par plusieurs sources.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable

from .pay import COUNTRY_ALIASES, COUNTRY_NAMES, country_key, country_name, country_spellings, is_country
from .scoring import _fold

_TOKEN = re.compile(r"[a-z0-9+#&]+")
# Mots trop courants pour filtrer quoi que ce soit (« chef de projet » → chef, projet)
_SEARCH_STOP = {"de", "du", "des", "la", "le", "les", "et", "en", "a", "au", "aux", "of", "the", "and", "in"}


def _norm(text: str | None) -> str:
    """Minuscules sans accents, mots séparés par une espace, bordé d'espaces : « C++/Python » → « c++ python »."""
    return " " + " ".join(_TOKEN.findall(_fold(text or ""))) + " "


# ── Recherche ──────────────────────────────────────────────────
class Term:
    """Un mot cherché, avec ses variantes (« Japan » = « Japon ») et sa règle de correspondance :
    début de mot pour les mots longs (« ingé » trouve « ingénieur »), mot entier pour les sigles
    courts (« IA » ne trouve pas « Australia »)."""

    def __init__(self, raw: str):
        self.raw = raw
        if is_country(raw):
            spellings = country_spellings(country_key(raw))
        else:
            spellings = {raw}
        self.alts = {_norm(s).strip() for s in spellings} - {""}
        self.short = len(_norm(raw).strip()) <= 3
        # sigle tapé en majuscules (IA, AI, QA) : dans la description, seulement en majuscules,
        # pour ne pas confondre « AI » avec « j'ai »
        self.acronym = re.compile(r"(?<![A-Za-z0-9])" + re.escape(raw.upper()) + r"(?![A-Za-z0-9])") if self.short else None

    def found_in(self, fields: str, description: str, raw_description: str) -> bool:
        for a in self.alts:
            if self.short:
                if f" {a} " in fields or (self.acronym and self.acronym.search(raw_description)):
                    return True
            elif f" {a}" in fields or f" {a}" in description:
                return True
        return False


def parse_query(q: str) -> list[Term]:
    words = [w for w in q.split() if _fold(w) not in _SEARCH_STOP]
    return [t for t in (Term(w) for w in words) if t.alts]


def matches(o: dict[str, Any], terms: list[Term]) -> bool:
    if not terms:
        return True
    tags = o.get("tags") or ""
    fields = _norm(" ".join(str(x) for x in (o.get("title"), o.get("company"), o.get("city"), o.get("country"),
                                             country_name(o.get("country")), tags) if x))
    desc_raw = o.get("description") or ""
    desc = _norm(desc_raw)
    return all(t.found_in(fields, desc, desc_raw) for t in terms)


# ── Doublons ───────────────────────────────────────────────────
_TITLE_STOP = {"vie", "via", "v", "i", "e", "h", "f", "m", "x", "w", "hf", "fh", "mf", "fm", "mw", "wm",
               "the", "de", "du", "des", "la", "le", "les", "en", "and", "et", "of", "in", "at", "a", "for"}


def place_words(profile: dict[str, Any] | None = None) -> set[str]:
    """Mots de lieux à ignorer dans les titres (« VIE - Data Engineer - Singapore » = « Data Engineer »)."""
    names: list[str] = list(COUNTRY_ALIASES) + list(COUNTRY_ALIASES.values()) + list(COUNTRY_NAMES.values())
    for z in (profile or {}).get("destinations") or []:
        names += list(z.get("cities") or []) + list(z.get("countries") or [])
    return {w for n in names for w in _TOKEN.findall(_fold(n))}


def _title_key(o: dict[str, Any], places: set[str]) -> str:
    words = [w for w in _TOKEN.findall(_fold(o.get("title") or "")) if w not in _TITLE_STOP and w not in places]
    if _cut(o) and words:
        words = words[:-1]  # dernier mot coupé (« Contrôleurs… », « Pacifi… »)
    return " ".join(words)


def _cut(o: dict[str, Any]) -> bool:
    """Titre tronqué par la source (iAgora coupe les titres longs par « ... »)."""
    return (o.get("title") or "").rstrip().endswith(("...", "…"))


# Mots qui ne disent rien de l'entreprise (« L'AIR LIQUIDE SOCIETE ANONYME… » → « air »)
_COMPANY_STOP = {"l", "la", "le", "les", "the", "societe", "ste", "sa", "sas", "groupe", "group", "ets"}


def _company_word(o: dict[str, Any]) -> str:
    words = [w for w in _TOKEN.findall(_fold(o.get("company") or "")) if w not in _COMPANY_STOP and len(w) > 1]
    return words[0] if words else ""


def group_rows(rows: Iterable[dict[str, Any]], places: set[str]) -> list[list[dict[str, Any]]]:
    """Regroupe les copies d'une même offre : même titre (sans « VIE », « H/F » ni noms de lieux),
    même pays, même entreprise (une copie sans entreprise rejoint le groupe s'il n'y en a qu'une).
    Un titre tronqué (« … ») rejoint le seul titre complet du même pays qui commence pareil.
    Prudent : deux offres de la même source ne sont jamais fusionnées."""
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    cut: list[dict[str, Any]] = []
    for r in rows:
        key = (_title_key(r, places), country_key(r.get("country")))
        if _cut(r) and len(key[0].split()) >= 3:
            cut.append(r)
        else:
            buckets.setdefault(key, []).append(r)
    for r in cut:
        prefix, country = _title_key(r, places), country_key(r.get("country"))
        homes = [k for k in buckets if k[1] == country and (k[0] == prefix or k[0].startswith(prefix + " "))]
        buckets.setdefault(homes[0] if len(homes) == 1 else (prefix, country), []).append(r)
    groups: list[list[dict[str, Any]]] = []
    for (title, _), rs in buckets.items():
        if not title or len(rs) == 1:
            groups.extend([r] for r in rs)
            continue
        by_company: dict[str, list[dict[str, Any]]] = {}
        anonymous: list[dict[str, Any]] = []
        for r in rs:
            cw = _company_word(r)
            (by_company.setdefault(cw, []) if cw else anonymous).append(r)
        if len(by_company) <= 1:
            candidates = [(list(by_company.values())[0] if by_company else []) + anonymous]
        else:
            candidates = list(by_company.values()) + [[r] for r in anonymous]
        for g in candidates:
            sources = [r["source"] for r in g]
            if len(set(sources)) != len(sources):
                groups.extend([r] for r in g)
            else:
                groups.append(g)
    return groups


def representative(group: list[dict[str, Any]]) -> dict[str, Any]:
    """La carte affichée pour un groupe : la copie Business France (indemnité exacte), sinon la mieux notée.
    Les autres copies sont listées dans « also »."""
    best = max(group, key=lambda r: (r.get("kind") == "businessfrance", r.get("score") or 0, r.get("first_seen") or ""))
    out = dict(best)
    out["also"] = [{"source": r["source"], "uid": r["uid"], "url": r.get("url")} for r in group if r is not best]
    out["group_uids"] = [r["uid"] for r in group]
    return out


# ── Assemblage ─────────────────────────────────────────────────
def build_with_total(rows: list[dict[str, Any]], *, q: str = "", zone: str = "", sort: str = "score",
                     places: set[str] | None = None) -> tuple[list[dict[str, Any]], dict[str, int], int]:
    """Lignes filtrées par SQLite → (offres à afficher, compte par zone, total avant filtre de zone)."""
    terms = parse_query(q)
    if terms:
        rows = [r for r in rows if matches(r, terms)]
    shown = [representative(g) for g in group_rows(rows, places or place_words())]
    total_all = len(shown)
    zones = Counter(o["zone"] for o in shown if o.get("zone"))
    if zone in ("targets", "asie"):
        shown = [o for o in shown if o.get("zone")]
    elif zone and zone != "all":
        shown = [o for o in shown if o.get("zone") == zone]
    if sort == "recent":
        shown.sort(key=lambda o: o.get("score") or 0, reverse=True)
        shown.sort(key=lambda o: o.get("first_seen") or "", reverse=True)
    elif sort == "status_at":
        shown.sort(key=lambda o: o.get("status_at") or o.get("first_seen") or "", reverse=True)
    else:
        shown.sort(key=lambda o: o.get("first_seen") or "", reverse=True)
        shown.sort(key=lambda o: o.get("score") or 0, reverse=True)
    return shown, dict(zones), total_all


def build(rows: list[dict[str, Any]], *, q: str = "", zone: str = "", sort: str = "score",
          places: set[str] | None = None) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Lignes filtrées par SQLite → (offres à afficher, compte par zone avant le filtre de zone)."""
    shown, zones, _ = build_with_total(rows, q=q, zone=zone, sort=sort, places=places)
    return shown, zones
