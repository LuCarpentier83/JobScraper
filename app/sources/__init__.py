from __future__ import annotations

from typing import Any

from .base import Source, SourceError
from .businessfrance import BusinessFranceSource
from .html import HtmlSource
from .iagora import IagoraSource
from .phenom import PhenomSource
from .smartrecruiters import SmartRecruitersSource
from .workday import WorkdaySource

REGISTRY: dict[str, type[Source]] = {
    "businessfrance": BusinessFranceSource,
    "workday": WorkdaySource,
    "smartrecruiters": SmartRecruitersSource,
    "html": HtmlSource,
    "iagora": IagoraSource,
    "phenom": PhenomSource,
}


def build_source(cfg: dict[str, Any]) -> Source:
    kind = cfg.get("type")
    if kind not in REGISTRY:
        raise SourceError(f"Type de source inconnu : {kind!r} (attendus : {', '.join(REGISTRY)})")
    return REGISTRY[kind](cfg["name"], cfg)


__all__ = ["Source", "SourceError", "build_source", "REGISTRY"]
