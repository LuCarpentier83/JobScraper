from __future__ import annotations

from typing import Any

from .base import Source, SourceError
from .businessfrance import BusinessFranceSource
from .engagementjeunes import EngagementJeunesSource
from .greenhouse import GreenhouseSource
from .html import HtmlSource
from .iagora import IagoraSource
from .phenom import PhenomSource
from .smartrecruiters import SmartRecruitersSource
from .societegenerale import SocieteGeneraleSource
from .workable import WorkableSource
from .workday import WorkdaySource

REGISTRY: dict[str, type[Source]] = {
    "businessfrance": BusinessFranceSource,
    "workday": WorkdaySource,
    "smartrecruiters": SmartRecruitersSource,
    "greenhouse": GreenhouseSource,
    "workable": WorkableSource,
    "societegenerale": SocieteGeneraleSource,
    "html": HtmlSource,
    "iagora": IagoraSource,
    "phenom": PhenomSource,
    "engagementjeunes": EngagementJeunesSource,
}


def build_source(cfg: dict[str, Any]) -> Source:
    kind = cfg.get("type")
    if kind not in REGISTRY:
        raise SourceError(f"Type de source inconnu : {kind!r} (attendus : {', '.join(REGISTRY)})")
    return REGISTRY[kind](cfg["name"], cfg)


__all__ = ["Source", "SourceError", "build_source", "REGISTRY"]
