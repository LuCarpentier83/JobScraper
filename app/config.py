"""Chargement de la configuration (config.yaml + variables d'environnement)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass
class Settings:
    config_path: Path
    db_path: Path
    timezone: str
    secret_key: str
    cookie_secure: bool
    telegram_token: str
    telegram_chat_id: str
    public_url: str
    raw: dict[str, Any] = field(default_factory=dict)

    # Raccourcis vers config.yaml
    @property
    def profile(self) -> dict[str, Any]:
        return self.raw.get("profile", {}) or {}

    @property
    def alerts(self) -> dict[str, Any]:
        return self.raw.get("alerts", {}) or {}

    @property
    def sources(self) -> list[dict[str, Any]]:
        return [s for s in (self.raw.get("sources") or []) if s]

    @property
    def stale_days(self) -> int:
        """Offre retirée si aucun scan réussi ne l'a revue depuis ce nombre de jours (source bloquée…)."""
        return max(2, int(self.raw.get("stale_days", 7)))

    @property
    def scan_interval_minutes(self) -> int:
        return max(10, int(self.raw.get("scan_interval_minutes", 30)))

    @property
    def digest_time(self) -> tuple[int, int]:
        hh, mm = str(self.raw.get("digest_time", "08:00")).split(":")
        return int(hh), int(mm)

    @property
    def instant_threshold(self) -> int:
        return int(self.alerts.get("instant_threshold", 70))

    @property
    def digest_min_score(self) -> int:
        return int(self.alerts.get("digest_min_score", 40))

    @property
    def alert_zones_only(self) -> bool:
        """Alertes immédiates réservées aux offres situées dans tes destinations."""
        return "elsewhere_digest_min_score" in self.alerts or bool(self.alerts.get("only_destinations", False))

    @property
    def elsewhere_digest_min_score(self) -> int | None:
        """Seuil du résumé pour les offres hors de tes destinations (None = jamais)."""
        if "elsewhere_digest_min_score" in self.alerts:
            v = self.alerts["elsewhere_digest_min_score"]
            return None if v is None else int(v)
        return None if self.alert_zones_only else self.digest_min_score

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_token and self.telegram_chat_id)


def load_settings() -> Settings:
    config_path = Path(_env("VIE_CONFIG", str(ROOT / "config.yaml")))
    with open(config_path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    return Settings(
        config_path=config_path,
        db_path=Path(_env("VIE_DB", str(ROOT / "data" / "vie.db"))),
        timezone=_env("TZ", "Europe/Paris") or "Europe/Paris",
        secret_key=_env("SECRET_KEY"),
        cookie_secure=_env("COOKIE_SECURE", "false").lower() in ("1", "true", "yes"),
        telegram_token=_env("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=_env("TELEGRAM_CHAT_ID"),
        public_url=_env("PUBLIC_URL").rstrip("/"),
        raw=raw,
    )
