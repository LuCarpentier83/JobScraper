"""Chargement de la configuration (config.yaml + variables d'environnement)."""
from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def parse_digest_time(val: Any) -> tuple[int, int] | None:
    """Parse « HH:MM » (ou un entier sexagésimal YAML 1.1 ex. 8:30 → 510) avec bornes strictes 00:00–23:59."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        if 0 <= val < 24 * 60:
            return val // 60, val % 60
        return None
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(val or ""))
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return hh, mm
    return None


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate_config(raw: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Valide et normalise une configuration complète avant persistance en SQLite.
    Renvoie (config_normalisée, None) ou (None, message_d_erreur)."""
    if not isinstance(raw, dict):
        return None, "La configuration doit être un objet YAML (dictionnaire)."
    cfg = copy.deepcopy(raw)
    cfg.pop("needs_setup", None)

    profile = cfg.get("profile")
    sources = cfg.get("sources")
    if not isinstance(profile, dict) or not isinstance(sources, list):
        return None, "Le YAML doit contenir au moins les sections « profile » (objet) et « sources » (liste)."

    if "digest_time" in cfg and cfg["digest_time"] is not None:
        dt = parse_digest_time(cfg["digest_time"])
        if not dt:
            return None, f"Heure de résumé invalide : {cfg['digest_time']!r} (format attendu HH:MM entre 00:00 et 23:59)."
        cfg["digest_time"] = f"{dt[0]:02d}:{dt[1]:02d}"

    for key in ("scan_interval_minutes", "stale_days"):
        if key in cfg and cfg[key] is not None and not _is_num(cfg[key]):
            return None, f"Le paramètre « {key} » doit être un nombre."

    alerts = cfg.get("alerts")
    if alerts is not None:
        if not isinstance(alerts, dict):
            return None, "La section « alerts » doit être un objet."
        for key in ("instant_threshold", "digest_min_score"):
            if key in alerts and alerts[key] is not None and not _is_num(alerts[key]):
                return None, f"Le paramètre « alerts.{key} » doit être un nombre."
        ew = alerts.get("elsewhere_digest_min_score")
        if ew is not None and not _is_num(ew):
            return None, "Le paramètre « alerts.elsewhere_digest_min_score » doit être un nombre ou null."

    dests = profile.get("destinations")
    if dests is not None:
        if not isinstance(dests, list):
            return None, "« profile.destinations » doit être une liste."
        for i, z in enumerate(dests):
            if not isinstance(z, dict) or not isinstance(z.get("label"), str) or not z["label"].strip():
                return None, f"La destination #{i + 1} doit avoir un champ « label » non vide."
            if "points" in z and z["points"] is not None and not _is_num(z["points"]):
                return None, f"Les points de la destination « {z['label']} » doivent être numériques."

    for map_key in ("keywords", "companies", "specialization_bonus"):
        val = profile.get(map_key)
        if val is not None:
            if not isinstance(val, dict) or any(not _is_num(v) for v in val.values()):
                return None, f"« profile.{map_key} » doit associer chaque entrée à un score numérique."

    for num_key in ("off_domain_points", "duration_min", "duration_max"):
        val = profile.get(num_key)
        if val is not None and not _is_num(val):
            return None, f"« profile.{num_key} » doit être numérique."

    for list_key in ("domain_keywords", "countries_excluded", "cities_excluded"):
        val = profile.get(list_key)
        if val is not None and (not isinstance(val, list) or any(not isinstance(x, str) for x in val)):
            return None, f"« profile.{list_key} » doit être une liste de textes."

    from .sources import build_source, SourceError
    clean_sources: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for i, s in enumerate(sources):
        if s is None:
            continue
        if not isinstance(s, dict):
            return None, f"La source #{i + 1} doit être un objet YAML."
        name = s.get("name")
        if not isinstance(name, str) or not name.strip():
            return None, f"La source #{i + 1} doit avoir un nom (« name ») non vide."
        low = name.strip().lower()
        if low in seen_names:
            return None, f"Source en doublon : « {name.strip()} »."
        seen_names.add(low)
        try:
            build_source(s)
        except (SourceError, KeyError, TypeError, ValueError) as e:
            return None, f"Source « {name.strip()} » invalide : {e}"
        clean_sources.append(s)
    cfg["sources"] = clean_sources

    try:
        json.dumps(cfg, ensure_ascii=False)
    except (TypeError, ValueError) as e:
        return None, f"Configuration non sérialisable en JSON (pense à mettre les dates/heures entre guillemets) : {e}"

    return cfg, None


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
        return [s for s in (self.raw.get("sources") or []) if isinstance(s, dict) and s.get("name")]

    @property
    def stale_days(self) -> int:
        """Offre retirée si aucun scan réussi ne l'a revue depuis ce nombre de jours (source bloquée…)."""
        return max(2, int(self.raw.get("stale_days", 7)))

    @property
    def scan_interval_minutes(self) -> int:
        return max(10, int(self.raw.get("scan_interval_minutes", 30)))

    @property
    def digest_time(self) -> tuple[int, int]:
        return parse_digest_time(self.raw.get("digest_time", "08:00")) or (8, 0)

    @property
    def instant_threshold(self) -> int:
        return int(self.alerts.get("instant_threshold", 70))

    @property
    def digest_min_score(self) -> int:
        return int(self.alerts.get("digest_min_score", 40))

    @property
    def worldwide(self) -> bool:
        """True si les offres situées hors des zones prioritaires ne sont pas exclues."""
        dests = [z for z in (self.profile.get("destinations") or []) if isinstance(z, dict)]
        default_zone = next((z for z in dests if z.get("default")), None)
        return not bool(default_zone and default_zone.get("exclude"))

    @property
    def alert_zones_only(self) -> bool:
        """Alertes immédiates réservées aux offres situées dans tes destinations."""
        if "only_destinations" in self.alerts:
            return bool(self.alerts["only_destinations"])
        return "elsewhere_digest_min_score" in self.alerts

    @property
    def alert_local(self) -> bool:
        """Alerter aussi sur les contrats locaux (chambres de commerce), qui ne sont pas des VIE."""
        return bool(self.alerts.get("local_contracts", False))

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

    @property
    def zones(self) -> list[dict[str, Any]]:
        return [z for z in (self.profile.get("destinations") or [])
                if isinstance(z, dict) and not z.get("default") and z.get("label")]

    @property
    def open_zones(self) -> list[str]:
        """Destinations suivies à fond (all_jobs: true) : tous leurs VIE s'affichent et alertent, quelle que
        soit la note, métier reconnu ou non."""
        return [z["label"] for z in self.zones if z.get("all_jobs")]

    @property
    def zone_order(self) -> list[str]:
        return [z["label"] for z in self.zones]

    @property
    def zone_short(self) -> dict[str, str]:
        return {z["label"]: z.get("short") or z["label"] for z in self.zones}

    def apply_db(self, db: Any) -> None:
        """Recharge la configuration métier et les paramètres Telegram depuis SQLite (à chaud)."""
        saved_cfg = db.get_setting("config")
        if isinstance(saved_cfg, dict) and saved_cfg:
            self.raw = saved_cfg
        tg = db.get_setting("telegram")
        if isinstance(tg, dict):
            if "token" in tg and tg["token"] is not None:
                self.telegram_token = str(tg["token"]).strip()
            if "chat_id" in tg and tg["chat_id"] is not None:
                self.telegram_chat_id = str(tg["chat_id"]).strip()
            if "public_url" in tg and tg["public_url"] is not None:
                self.public_url = str(tg["public_url"]).strip().rstrip("/")
        if not self.secret_key:
            stored_secret = db.get_setting("secret_key")
            if stored_secret:
                self.secret_key = str(stored_secret)


def load_settings(db: Any | None = None) -> Settings:
    config_path = Path(_env("VIE_CONFIG", str(ROOT / "config.yaml")))
    raw: dict[str, Any] = {}
    if config_path.exists():
        with open(config_path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    s = Settings(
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
    if db is not None:
        s.apply_db(db)
    return s
