"""Note de pertinence 0–100 d'une offre selon ton profil (config.yaml › profile).

Barème (modifiable dans config.yaml) :
  base 20
  + 30  domaine visé (spécialité Business France si connue, sinon mot-clé métier dans le titre)
  + 10  titre vague, mais au moins 3 notions différentes de ton métier dans la description
        sinon off_domain_points (malus : la destination seule ne suffit pas)
  + bonus de la meilleure spécialité cochée
  ± mots-clés (titre = plein tarif, description = moitié ; plafonné à +25)
  ± destination (zones de config.yaml)
  − durée hors plage
  ± concurrence (nombre de candidats Business France)
  ± tes choix passés (favoris / candidatures / masquées), plafonné à ±10
  + fraîcheur (publiée il y a ≤ 3 jours)
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from functools import lru_cache
from typing import Any

from .pay import city_spellings, country_key, country_spellings

BF_FAMILIES = {
    19: "Finance", 24: "Systèmes d'information", 58: "Gestion de la production industrielle",
    59: "Production industrielle", 81: "Santé", 89: "Commerce & services", 100: "RH",
    190: "Agro", 193: "Commerce", 196: "BTP", 210: "Médias", 212: "Informatique scientifique et industrielle",
    214: "Droit", 216: "Marketing", 227: "Sciences politiques", 239: "Sciences", 243: "Achats / logistique",
    255: "Sciences de l'ingénieur",
}


def _fold(s: str) -> str:
    """minuscules sans accents"""
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


@lru_cache(maxsize=512)
def _pattern(kw: str) -> tuple[re.Pattern[str], bool]:
    """Sigles courts en majuscules (IA, AI, IT, R&D) : sensibles à la casse, mot entier.
    Le reste (y compris C++) : insensible à la casse et aux accents ; début de mot (« comptab » attrape « comptabilité »)."""
    if kw.isupper() and len(kw) <= 4 and all(c.isalpha() or c == "&" for c in kw):
        return re.compile(r"(?<![\w])" + re.escape(kw) + r"(?![\w])"), True
    return re.compile(r"(?<![\w])" + re.escape(_fold(kw))), False


def _has(kw: str, text: str, folded: str) -> bool:
    pat, case_sensitive = _pattern(kw)
    return bool(pat.search(text if case_sensitive else folded))


def _strip_avoided(title: str, profile: dict[str, Any]) -> str:
    """Retire du titre les expressions à éviter de plusieurs mots (« business developer ») : sinon leur
    « developer » ferait passer un poste commercial pour ton métier."""
    folded = _fold(title)
    if len(folded) != len(title):  # caractère composé rare : les positions ne correspondraient plus
        title = folded
    for kw, pts in (profile.get("keywords") or {}).items():
        if int(pts) >= 0 or len(kw.split()) < 2:
            continue
        pat, case_sensitive = _pattern(kw)
        for m in reversed(list(pat.finditer(title if case_sensitive else _fold(title)))):
            title = title[:m.start()] + " " * (m.end() - m.start()) + title[m.end():]
    return title


# Même notion en français et en anglais : ne compte qu'une fois dans la description
_CONCEPTS = {
    "logiciel": "software", "developpeur": "developer", "embarque": "embedded", "robotique": "robotics",
    "fullstack": "full stack", "back-end": "backend", "front-end": "frontend", "data science": "data scientist",
    "data engineering": "data engineer", "ingenieur systeme": "systems engineer",
    "intelligence artificielle": "ai", "artificial intelligence": "ai", "ia": "ai",
}
# Trop courants dans les annonces de tous les métiers pour prouver quoi que ce soit hors du titre
_AMBIENT = {"ai", "ia", "automation", "automatisme", "intelligence artificielle", "artificial intelligence", "digital"}
DESCRIPTION_CONCEPTS = 3   # notions différentes du métier exigées dans la description


def description_concepts(desc: str, profile: dict[str, Any]) -> list[str]:
    """Notions de ton métier (domain_keywords) citées dans la description, sans doublon FR/EN."""
    folded = _fold(desc)
    out: dict[str, str] = {}
    for kw in profile.get("domain_keywords") or []:
        f = _fold(kw).strip()
        if f in _AMBIENT:
            continue
        if _has(kw, desc, folded):
            out.setdefault(_CONCEPTS.get(f, f), kw)
    return list(out.values())


def _days_since(d: str | None) -> int | None:
    if not d:
        return None
    try:
        return (date.today() - datetime.fromisoformat(d[:10]).date()).days
    except ValueError:
        return None


def _place(o: dict[str, Any]) -> str:
    place = " " + _fold(" ".join(x for x in (o.get("city"), o.get("country")) if x)) + " "
    return re.sub(r"[^a-z0-9]+", " ", place)


def _norm_words(text: str | None) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", _fold(text or "")) + " "


def _matches(place: str, names: list[str]) -> bool:
    """Un nom (ville ou pays, FR ou EN) apparaît comme mot(s) entier(s) dans le lieu de l'offre."""
    for n in names:
        key = " " + re.sub(r"[^a-z0-9]+", " ", _fold(n)).strip() + " "
        if key.strip() and key in place:
            return True
    return False


def _expand_names(cities: list[str], countries: list[str], *, skip_broad: bool = False) -> list[str]:
    """Déploie les variantes FR/EN des villes et pays (sans jamais injecter de code ISO 2 lettres dans le texte)."""
    out: list[str] = []
    seen: set[str] = set()
    for c in cities:
        if skip_broad and _fold(c).strip() in _BROAD_REGIONS:
            continue
        for v in city_spellings(c):
            fv = _fold(v).strip()
            if fv and fv not in seen:
                seen.add(fv)
                out.append(v)
    for c in countries:
        if skip_broad and _fold(c).strip() in _BROAD_REGIONS:
            continue
        variants = set(country_spellings(country_key(c))) | {c}
        for v in variants:
            fv = _fold(v).strip()
            if len(fv) <= 2 or fv in seen:
                continue
            seen.add(fv)
            out.append(v)
    return out


def _matches_country_field(country: str | None, countries: list[str], *, skip_broad: bool = False) -> bool:
    """Compare le champ `country` de l'offre par clé normalisée (gère les codes ISO comme UK/US/SG/BR)."""
    if not country or not countries:
        return False
    ck = country_key(country)
    if not ck or (skip_broad and _fold(ck) in _BROAD_REGIONS):
        return False
    targets = {country_key(c) for c in countries if not (skip_broad and _fold(c).strip() in _BROAD_REGIONS)}
    return ck in targets


# Termes régionaux génériques : ils classent une offre sans pays précis, mais ne doivent jamais
# annuler une exclusion explicite (ex. « APAC - Shanghai » reste exclu).
_BROAD_REGIONS = {
    "asia", "asie", "apac", "europe", "emea", "americas", "ameriques",
    "latam", "mena", "middle east", "moyen orient", "africa", "afrique",
}


def _specific_destination_matches(o: dict[str, Any], profile: dict[str, Any]) -> bool:
    """True si l'offre mentionne explicitement un pays ou une ville cible (hors termes génériques Asia/APAC)."""
    place = _place(o)
    title = _norm_words(o.get("title")) if o.get("kind") != "businessfrance" and o.get("title") else ""
    for z in profile.get("destinations") or []:
        if z.get("default"):
            continue
        cities = list(z.get("cities") or [])
        countries = list(z.get("countries") or [])
        if _matches_country_field(o.get("country"), countries, skip_broad=True):
            return True
        names = _expand_names(cities, countries, skip_broad=True)
        if _matches(place, names) or (title and _matches(title, names)):
            return True
    return False


def destination_of(o: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any] | None:
    """Première zone de `profile.destinations` qui correspond (ville ou pays), sinon la zone `default`."""
    place = _place(o)
    default = None
    for z in profile.get("destinations") or []:
        if z.get("default"):
            default = z
            continue
        cities = list(z.get("cities") or [])
        countries = list(z.get("countries") or [])
        if _matches_country_field(o.get("country"), countries) or _matches(place, _expand_names(cities, countries)):
            return z
    # Sites carrières : le pays de la mission est souvent dans le titre
    # (« VIE - Ingénieur Electronicien - Inde », publiée au siège en France)
    if o.get("kind") != "businessfrance" and o.get("title"):
        in_title = _norm_words(o["title"])
        for z in profile.get("destinations") or []:
            if not z.get("default"):
                names = _expand_names(list(z.get("cities") or []), list(z.get("countries") or []))
                if _matches(in_title, names):
                    return z
    # Pays inconnu (ex. site carrière sans localisation précise) : pas de malus
    if default and (o.get("country") or o.get("city")):
        return default
    return None


def excluded_place(o: dict[str, Any], profile: dict[str, Any]) -> bool:
    """Lieu exclu (countries_excluded / cities_excluded), sauf s'il est d'abord une destination précise
    (« Hong Kong, China » reste Hong Kong, mais « APAC - Shanghai » reste exclu)."""
    c_excl = list(profile.get("countries_excluded") or [])
    v_excl = list(profile.get("cities_excluded") or [])
    if not c_excl and not v_excl:
        return False
    if _specific_destination_matches(o, profile):
        return False
    if _matches_country_field(o.get("country"), c_excl):
        return True
    names = _expand_names(v_excl, c_excl)
    if _matches(_place(o), names):
        return True
    if o.get("kind") != "businessfrance" and o.get("title"):
        return _matches(_norm_words(o["title"]), names)
    return False


def zone_label(o: dict[str, Any], profile: dict[str, Any]) -> str | None:
    if excluded_place(o, profile):
        return None
    z = destination_of(o, profile)
    return z["label"] if z and not z.get("default") else None


def score_offer(o: dict[str, Any], profile: dict[str, Any],
                learned: dict[str, float] | None = None) -> tuple[int, list[str]]:
    """Note et raisons. `learned` : poids appris de tes choix (voir learning.py), facultatif."""
    why: list[str] = []
    title = o.get("title") or ""
    desc = o.get("description") or ""
    t_fold, d_fold = _fold(title), _fold(desc)
    useful = _strip_avoided(title, profile)   # titre sans les expressions à éviter, pour les mots positifs
    u_fold = _fold(useful)
    place = ", ".join(x for x in (o.get("city"), o.get("country")) if x)
    if excluded_place(o, profile):
        return 0, ["Lieu exclu : " + place]
    zone = destination_of(o, profile)
    if zone and zone.get("default") and zone.get("exclude"):
        return 0, ["Hors de tes destinations : " + place]

    score = 20

    # 1. Domaine
    raw = o.get("raw") or {}
    specs = raw.get("specializations") or [] if o.get("kind") == "businessfrance" else []
    families = set(profile.get("domain_families") or [])
    in_domain = False
    # Spécialités Business France seulement si on les a (ancienne API) ; les cartes du
    # site public n'en donnent pas : on reconnaît alors le métier au titre.
    if specs:
        matched = sorted({s.get("specializationParentId") for s in specs} & families)
        # certaines spécialités sont elles-mêmes des familles (parentId 0)
        matched += sorted({s.get("specializationId") for s in specs if not s.get("specializationParentId")} & families)
        extra = sorted({s.get("specializationId") for s in specs} & set(profile.get("domain_specializations") or []))
        if not matched and extra:
            matched = extra
        if matched:
            in_domain = True
            score += 30
            labels = {s.get("specializationId"): s.get("specializationLabel") for s in specs}
            why.append("+30 domaine : " + ", ".join(BF_FAMILIES.get(m) or labels.get(m) or str(m)
                                                    for m in dict.fromkeys(matched)))
        else:
            pts = int(profile.get("off_domain_points", 0))
            score += pts
            why.append(f"{pts:+d} hors de tes domaines")
        bonus = {int(k): v for k, v in (profile.get("specialization_bonus") or {}).items()}  # clés en texte après la base
        sb = [(int(bonus[s["specializationId"]]), s.get("specializationLabel"))
              for s in specs if s.get("specializationId") in bonus]
        if sb:
            # les entreprises cochent souvent beaucoup de spécialités : on ne garde que la meilleure
            pts, label = max(sb, key=lambda x: x[0])
            score += pts
            why.append(f"+{pts} spécialité : {label}")
    else:
        dom_kws = profile.get("domain_keywords") or []
        if not dom_kws and not families:
            in_domain = True
            score += 30
            why.append("+30 tous métiers")
        else:
            hits = [k for k in dom_kws if _has(k, useful, u_fold)]
            in_desc = [] if hits or not desc else description_concepts(desc, profile)
            if hits:
                in_domain = True
                score += 30
                why.append("+30 métier visé (" + ", ".join(hits[:4]) + ")")
            elif len(in_desc) >= DESCRIPTION_CONCEPTS:
                # Titre vague (« Ingénieur R&D Application ») mais mission clairement dans ton métier
                in_domain = True
                score += 10
                why.append("+10 métier reconnu dans la description (" + ", ".join(in_desc[:4]) + ")")
            else:
                pts = int(profile.get("off_domain_points", 0))
                score += pts
                why.append(f"{pts:+d} métier non reconnu" + (" dans le titre ni la description" if desc else " dans le titre"))

    # 2. Mots-clés
    pos, neg = 0, 0
    kw_why = []
    for kw, pts in (profile.get("keywords") or {}).items():
        pts = int(pts)
        if _has(kw, useful, u_fold) if pts > 0 else _has(kw, title, t_fold):
            got = pts
        elif desc and _has(kw, desc, d_fold):
            got = int(pts / 2)
        else:
            continue
        if got > 0:
            pos += got
        else:
            neg += got
        if got:
            kw_why.append(f"{kw} {got:+d}")
    pos = min(pos, 25)
    if pos or neg:
        score += pos + neg
        why.append(f"{pos + neg:+d} mots-clés : " + ", ".join(kw_why))

    # 3. Entreprise (facultatif)
    comp = _fold(o.get("company") or "")
    for name, pts in (profile.get("companies") or {}).items():
        if _fold(name) in comp:
            score += int(pts)
            why.append(f"{int(pts):+d} entreprise ciblée")
            break

    # 4. Destination
    if zone:
        pts = int(zone.get("points", 0))
        score += pts
        why.append(f"{pts:+d} destination : {zone['label']}")

    # 5. Durée
    dur = o.get("duration")
    dmin, dmax = profile.get("duration_min"), profile.get("duration_max")
    if dur and ((dmin and dur < dmin) or (dmax and dur > dmax)):
        score -= 10
        why.append(f"-10 durée {dur} mois hors de ta plage ({dmin or '…'} à {dmax or '…'} mois)")

    # 6. Concurrence (Business France donne le nombre de candidatures)
    cand = o.get("candidates")
    if isinstance(cand, int) and in_domain:
        if cand <= 15:
            score += 8; why.append(f"+8 peu de candidats ({cand})")
        elif cand <= 50:
            score += 4; why.append(f"+4 concurrence modérée ({cand} candidats)")
        elif cand >= 300:
            score -= 6; why.append(f"-6 très demandée ({cand} candidats)")

    # 7. Tes choix passés (favoris, candidatures, offres masquées)
    if learned:
        from .learning import adjustment
        pts, words = adjustment(title, learned)
        if pts:
            score += pts
            why.append(f"{pts:+d} d'après tes choix ({', '.join(words)})")

    # 8. Fraîcheur
    age = _days_since(o.get("published_at"))
    if age is not None and 0 <= age <= 3 and in_domain:
        score += 5
        why.append("+5 toute fraîche")

    return max(0, min(100, score)), why
