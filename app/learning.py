"""Apprentissage léger : quels mots de titre reviennent dans ce que tu gardes, et dans ce que tu masques.

Chaque mot reçoit un poids positif s'il apparaît surtout dans tes favoris et candidatures, négatif s'il
apparaît surtout dans tes offres masquées. Volontairement prudent : rien ne bouge avant MIN_EACH choix de
chaque sorte, un mot vu une seule fois est ignoré, et l'effet total est plafonné à ±MAX_POINTS.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Iterable

MIN_EACH = 5       # favoris/candidatures ET offres masquées nécessaires avant de commencer
MIN_WORD = 2       # un mot doit avoir été vu dans au moins 2 de tes choix
MAX_POINTS = 10
_POINTS = 4.0      # points par unité de rapport logarithmique

_TOKEN = re.compile(r"[a-z0-9+#&]+")
_STOP = {"vie", "via", "the", "de", "du", "des", "la", "le", "les", "en", "and", "et", "of", "in", "at", "for",
         "un", "une", "pour", "sur", "all", "gender", "hf", "fh", "mf", "fm", "ingenieur", "engineer", "charge",
         "international", "asia", "asie", "apac", "pacific", "pacifique", "south", "north", "east", "west"}


def words_of(title: str | None) -> set[str]:
    from .pay import COUNTRY_ALIASES
    from .scoring import _fold
    places = {w for n in list(COUNTRY_ALIASES) + list(COUNTRY_ALIASES.values()) for w in _TOKEN.findall(_fold(n))}
    return {w for w in _TOKEN.findall(_fold(title or ""))
            if (len(w) > 2 or w in ("ai", "ia", "c++", "c#")) and not w.isdigit() and w not in _STOP and w not in places}


def learn(liked: Iterable[str], hidden: Iterable[str]) -> dict[str, float]:
    """Titres gardés et titres masqués → {mot: points}. Vide tant qu'il n'y a pas assez de choix."""
    liked, hidden = list(liked), list(hidden)
    if len(liked) < MIN_EACH or len(hidden) < MIN_EACH:
        return {}
    good = Counter(w for t in liked for w in words_of(t))
    bad = Counter(w for t in hidden for w in words_of(t))
    out: dict[str, float] = {}
    for w in good.keys() | bad.keys():
        if good[w] + bad[w] < MIN_WORD:
            continue
        ratio = math.log(((good[w] + 0.5) / (len(liked) + 1)) / ((bad[w] + 0.5) / (len(hidden) + 1)))
        if abs(ratio) >= 0.7:   # présent au moins deux fois plus d'un côté que de l'autre
            out[w] = round(ratio * _POINTS, 1)
    return out


def adjustment(title: str | None, weights: dict[str, float]) -> tuple[int, list[str]]:
    """Points à ajouter à une offre, et les mots qui les expliquent."""
    hits = {w: weights[w] for w in words_of(title) if w in weights}
    total = max(-MAX_POINTS, min(MAX_POINTS, round(sum(hits.values()))))
    return total, sorted(hits, key=lambda w: -abs(hits[w]))[:3]


def progress(rows: Iterable[Any]) -> dict[str, Any]:
    """Où en est l'apprentissage, pour l'interface. rows : lignes avec title et status."""
    liked = [r["title"] for r in rows if r["status"] in ("saved", "applied")]
    hidden = [r["title"] for r in rows if r["status"] == "hidden"]
    return {"liked": len(liked), "hidden": len(hidden), "need": MIN_EACH,
            "active": len(liked) >= MIN_EACH and len(hidden) >= MIN_EACH, "liked_titles": liked, "hidden_titles": hidden}
