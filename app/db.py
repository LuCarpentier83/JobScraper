"""Stockage SQLite : offres, statuts, historique des scans."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from . import listing
from .learning import words_of
from .pay import country_key
from .sources.base import contract_of

SCHEMA = """
CREATE TABLE IF NOT EXISTS offers (
    uid            TEXT PRIMARY KEY,           -- source:id
    source         TEXT NOT NULL,
    kind           TEXT,                       -- businessfrance | workday | ...
    external_id    TEXT NOT NULL,
    title          TEXT NOT NULL,
    company        TEXT,
    city           TEXT,
    country        TEXT,
    zone           TEXT,                       -- zone de destination (config.yaml)
    duration       INTEGER,
    start_date     TEXT,
    published_at   TEXT,
    url            TEXT,
    description    TEXT,
    tags           TEXT,                       -- JSON list
    candidates     INTEGER,
    views          INTEGER,
    pay            REAL,                       -- indemnité mensuelle en € (page de détail)
    raw           TEXT,                       -- JSON brut
    score          INTEGER DEFAULT 0,
    score_detail   TEXT,                       -- JSON list de raisons
    status         TEXT DEFAULT 'new',         -- new | saved | applied | hidden
    status_at      TEXT,                       -- date du dernier changement de statut
    note           TEXT DEFAULT '',
    baseline       INTEGER DEFAULT 0,          -- 1 = stock de départ de sa source (jamais « nouvelle »)
    details_at     TEXT,                       -- dernière lecture de la page de détail (complément)
    active         INTEGER DEFAULT 1,
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    notified_at    TEXT,
    digested_at    TEXT,
    stage          TEXT,                       -- étape de la candidature (voir STAGES)
    stage_at       TEXT,
    remind_at      TEXT,                       -- prochain rappel (AAAA-MM-JJ)
    reminded_at    TEXT,                       -- dernier rappel envoyé (AAAA-MM-JJ)
    missed         INTEGER DEFAULT 0           -- scans réussis d'affilée de sa source sans la voir
);
CREATE INDEX IF NOT EXISTS idx_offers_score ON offers(score DESC);
CREATE INDEX IF NOT EXISTS idx_offers_first_seen ON offers(first_seen DESC);
CREATE INDEX IF NOT EXISTS idx_offers_active_zone_score ON offers(active, zone, score DESC);
CREATE INDEX IF NOT EXISTS idx_offers_source_active ON offers(source, active);
CREATE INDEX IF NOT EXISTS idx_offers_status ON offers(status);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    ok          INTEGER,
    fetched     INTEGER DEFAULT 0,
    new         INTEGER DEFAULT 0,
    error       TEXT,
    baseline    INTEGER DEFAULT 0          -- 1 = premier scan de la source (stock de départ, sans alerte)
);
CREATE INDEX IF NOT EXISTS idx_runs_source ON runs(source, id DESC);

CREATE TABLE IF NOT EXISTS app_config (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS presets (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,             -- domain | region | source_pack
    name        TEXT NOT NULL,
    description TEXT DEFAULT '',
    data        TEXT NOT NULL,             -- JSON
    sort_order  INTEGER DEFAULT 0,
    builtin     INTEGER DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_presets_kind ON presets(kind, sort_order);
"""

STATUSES = ("new", "saved", "applied", "hidden")

# Étapes d'une candidature, et jours avant le prochain rappel (None = plus de rappel)
STAGES = {"sent": "📨 Envoyée", "followed": "📨 Relancée", "interview": "📅 Entretien",
          "offer": "🎉 Proposition", "rejected": "❌ Refus"}
STAGE_REMINDER = {"sent": 10, "followed": 10, "interview": 7, "offer": None, "rejected": None}
MISSED_LIMIT = 2   # scans réussis d'affilée sans une offre avant de la retirer
INTERRUPTED = "Scan interrompu (redémarrage)"

# Colonnes chargées pour les listes et la déduplication (sans `raw`, parfois volumineux)
_LIST_COLS = (
    "uid, source, kind, external_id, title, company, city, country, zone, "
    "duration, start_date, published_at, url, description, tags, candidates, views, "
    "pay, score, score_detail, status, status_at, note, baseline, details_at, "
    "active, first_seen, last_seen, notified_at, digested_at, stage, stage_at, remind_at, reminded_at"
)


def _score_or_open(open_zones: Iterable[str]) -> tuple[str, list[str]]:
    """Condition SQL « note suffisante, ou destination suivie à fond »."""
    zones = list(open_zones)
    return (f"(score>=? OR zone IN ({', '.join('?' for _ in zones)}))" if zones else "score>=?"), zones


def now_iso() -> str:
    """Horodatage UTC au format SQLite ('YYYY-MM-DD HH:MM:SS'), comparable avec datetime('now')."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.follow_up_days = STAGE_REMINDER["sent"]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # mots de lieux ignorés pour reconnaître les doublons (complétés avec config.yaml par le Runner)
        self.place_words: set[str] = listing.place_words()
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            cols = {r[1] for r in c.execute("PRAGMA table_info(offers)")}
            # bases créées par une version précédente
            for col, decl in (("zone", "TEXT"), ("pay", "REAL"), ("status_at", "TEXT"),
                              ("baseline", "INTEGER DEFAULT 0"), ("details_at", "TEXT"),
                              ("stage", "TEXT"), ("stage_at", "TEXT"), ("remind_at", "TEXT"), ("reminded_at", "TEXT"),
                              ("missed", "INTEGER DEFAULT 0")):
                if col not in cols:
                    c.execute(f"ALTER TABLE offers ADD COLUMN {col} {decl}")
            run_cols = {r[1] for r in c.execute("PRAGMA table_info(runs)")}
            if "baseline" not in run_cols:
                c.execute("ALTER TABLE runs ADD COLUMN baseline INTEGER DEFAULT 0")
                # Le premier scan réussi de chaque source était son stock de départ :
                # ses offres sont celles repérées pendant ce scan.
                firsts = c.execute("SELECT r.* FROM runs r JOIN (SELECT source, MIN(id) AS id FROM runs "
                                   "WHERE ok=1 GROUP BY source) m ON m.id = r.id").fetchall()
                for r in firsts:
                    c.execute("UPDATE runs SET baseline=1 WHERE id=?", (r["id"],))
                    c.execute("UPDATE offers SET baseline=1 WHERE source=? AND first_seen BETWEEN ? AND ?",
                              (r["source"], r["started_at"], r["finished_at"]))

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, timeout=30)
        con.row_factory = sqlite3.Row
        con.create_function("ckey", 1, country_key, deterministic=True)
        con.execute("PRAGMA synchronous=NORMAL")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def ping(self) -> bool:
        """Vérifie que SQLite est accessible (utilisé par /healthz)."""
        with self.conn() as c:
            return c.execute("SELECT 1").fetchone()[0] == 1

    # ── Offres ────────────────────────────────────────────────
    def is_empty(self) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM offers LIMIT 1").fetchone() is None

    def existing_for_source(self, source: str) -> dict[str, dict[str, Any]]:
        """Charge en une seule requête les champs utiles des offres déjà connues d'une source."""
        with self.conn() as c:
            rows = c.execute(
                "SELECT uid, country, city, published_at, company, duration, start_date, description, pay "
                "FROM offers WHERE source=?",
                (source,),
            ).fetchall()
        return {r["uid"]: dict(r) for r in rows}

    def upsert_offers(self, items: list[tuple[dict[str, Any], int, list[str]]]) -> int:
        """Insère ou met à jour un lot d'offres dans une seule transaction. Renvoie le nombre de nouvelles."""
        if not items:
            return 0
        ts = now_iso()
        new_count = 0
        with self.conn() as c:
            uids = [o["uid"] for o, _, _ in items]
            existing: set[str] = set()
            for i in range(0, len(uids), 500):
                chunk = uids[i:i + 500]
                qs = ", ".join("?" for _ in chunk)
                existing.update(r[0] for r in c.execute(f"SELECT uid FROM offers WHERE uid IN ({qs})", chunk))
            for o, score, detail in items:
                fields = dict(
                    source=o["source"], kind=o.get("kind"), external_id=o["external_id"], title=o["title"],
                    company=o.get("company"), city=o.get("city"), country=o.get("country"),
                    zone=o.get("zone") or "", duration=o.get("duration"), start_date=o.get("start_date"),
                    published_at=o.get("published_at"), url=o.get("url"),
                    description=o.get("description") or None,
                    tags=json.dumps(o.get("tags") or [], ensure_ascii=False),
                    candidates=o.get("candidates"), views=o.get("views"), pay=o.get("pay"),
                    raw=json.dumps(o.get("raw") or {}, ensure_ascii=False, default=str),
                    score=score, score_detail=json.dumps(detail, ensure_ascii=False),
                    active=1, last_seen=ts, missed=0,
                )
                if o["uid"] in existing:
                    # On n'écrase pas une info déjà connue (ex. description récupérée une fois) par du vide
                    upd = {k: v for k, v in fields.items() if v is not None}
                    sets = ", ".join(f"{k}=?" for k in upd)
                    c.execute(f"UPDATE offers SET {sets} WHERE uid=?", (*upd.values(), o["uid"]))
                else:
                    fields.update(uid=o["uid"], first_seen=ts)
                    cols = ", ".join(fields)
                    qs = ", ".join("?" for _ in fields)
                    c.execute(f"INSERT INTO offers ({cols}) VALUES ({qs})", tuple(fields.values()))
                    existing.add(o["uid"])
                    new_count += 1
        return new_count

    def upsert_offer(self, o: dict[str, Any], score: int, detail: list[str]) -> bool:
        """Insère ou met à jour une offre. Renvoie True si elle est nouvelle."""
        return self.upsert_offers([(o, score, detail)]) == 1

    def missing_details(self, source: str, limit: int, *, pay: bool = False, company: bool = False,
                        duration: bool = False, all_zones: bool = False) -> list[sqlite3.Row]:
        """Offres actives de tes destinations (ou toutes en mode monde entier) à compléter par leur page de détail
        (meilleures d'abord) : description absente ou coupée (« … »), et selon la source indemnité ou entreprise
        inconnue. Une page déjà lue n'est relue qu'au bout de 7 jours."""
        lacks = ["description IS NULL", "description=''", "description LIKE '%...'", "description LIKE '%…'"]
        if pay:
            lacks.append("pay IS NULL")
        if company:
            lacks += ["company IS NULL", "company=''"]
        if duration:  # la page donne la durée : on la lit au moins une fois
            lacks += ["duration IS NULL", "details_at IS NULL"]
        z = "" if all_zones else "AND COALESCE(zone, '') <> '' "
        with self.conn() as c:
            return c.execute(
                f"SELECT uid, external_id, url FROM offers WHERE source=? AND active=1 "
                f"{z}AND (details_at IS NULL OR details_at < datetime('now','-7 days')) "
                f"AND ({' OR '.join(lacks)}) ORDER BY score DESC LIMIT ?", (source, limit)).fetchall()

    def set_details(self, uid: str, d: dict[str, Any]) -> None:
        """Complète une offre avec ce que sa page de détail a donné, sans jamais remplacer une
        information connue par du vide, ni une description par une plus courte."""
        with self.conn() as c:
            old = c.execute("SELECT * FROM offers WHERE uid=?", (uid,)).fetchone()
            if not old:
                return
            upd: dict[str, Any] = {"details_at": now_iso()}
            if d.get("pay"):
                upd["pay"] = d["pay"]
            for k in ("company", "published_at", "start_date", "duration"):
                if d.get(k) and not old[k]:
                    upd[k] = d[k]
            if d.get("description") and len(d["description"]) > len(old["description"] or ""):
                upd["description"] = d["description"]
            sets = ", ".join(f"{k}=?" for k in upd)
            c.execute(f"UPDATE offers SET {sets} WHERE uid=?", (*upd.values(), uid))

    def set_pay(self, uid: str, pay: float | None) -> None:
        with self.conn() as c:
            c.execute("UPDATE offers SET pay=? WHERE uid=?", (pay, uid))

    def set_duration(self, uid: str, months: int) -> None:
        with self.conn() as c:
            c.execute("UPDATE offers SET duration=? WHERE uid=? AND duration IS NULL", (months, uid))

    def set_durations(self, updates: list[tuple[str, int]]) -> None:
        if not updates:
            return
        with self.conn() as c:
            c.executemany("UPDATE offers SET duration=? WHERE uid=? AND duration IS NULL",
                          [(m, u) for u, m in updates])

    def mark_baseline(self, uids: list[str]) -> None:
        with self.conn() as c:
            c.executemany("UPDATE offers SET baseline=1 WHERE uid=?", [(u,) for u in uids])

    def pay_by_country(self) -> dict[str, float]:
        """Indemnité connue par ville (« JAPON|TOKYO ») et par pays (« JAPON »), quand toutes les offres
        du lieu ont la même (montant fixé par décret). Sert d'estimation pour les offres sans montant."""
        from .pay import place_keys
        seen: dict[str, set[float]] = {}
        with self.conn() as c:
            for r in c.execute("SELECT DISTINCT country, city, ROUND(pay, 2) AS p FROM offers WHERE pay IS NOT NULL"):
                for k in place_keys(r["country"], r["city"]):
                    seen.setdefault(k, set()).add(r["p"])
        return {k: next(iter(v)) for k, v in seen.items() if len(v) == 1}

    def deactivate_stale(self, days: int) -> list[str]:
        """Retire les offres qu'aucun scan réussi n'a revues depuis `days` jours : source bloquée
        (Workday qui refuse les robots), retirée de config.yaml ou désactivée. Sans cela, elles
        resteraient affichées indéfiniment alors qu'elles sont peut-être pourvues."""
        with self.conn() as c:
            rows = c.execute("SELECT uid FROM offers WHERE active=1 AND last_seen < datetime('now', ?)",
                             (f"-{int(days)} days",)).fetchall()
            gone = [r["uid"] for r in rows]
            c.executemany("UPDATE offers SET active=0 WHERE uid=?", [(u,) for u in gone])
            return gone

    def deactivate_missing(self, source: str, seen_uids: set[str]) -> int:
        """À appeler après un scan réussi. Une offre n'est retirée qu'au MISSED_LIMIT-ième scan d'affilée
        sans elle : une lecture peut en sauter quelques-unes quand le site ralentit."""
        with self.conn() as c:
            rows = c.execute("SELECT uid, COALESCE(missed, 0) + 1 AS missed FROM offers "
                             "WHERE source=? AND active=1", (source,)).fetchall()
            absent = [(r["missed"], int(r["missed"] < MISSED_LIMIT), r["uid"])
                      for r in rows if r["uid"] not in seen_uids]
            c.executemany("UPDATE offers SET missed=?, active=? WHERE uid=?", absent)
            return sum(not active for _, active, _ in absent)

    def mark(self, uids: list[str], column: str) -> None:
        assert column in ("notified_at", "digested_at")
        ts = now_iso()
        with self.conn() as c:
            c.executemany(f"UPDATE offers SET {column}=? WHERE uid=?", [(ts, u) for u in uids])

    def pending_instant(self, threshold: int, zones_only: bool = False,
                        open_zones: Iterable[str] = ()) -> list[sqlite3.Row]:
        z = " AND zone!=''" if zones_only else ""
        good, zones = _score_or_open(open_zones)
        with self.conn() as c:
            return c.execute(
                f"SELECT {_LIST_COLS} FROM offers WHERE active=1 AND notified_at IS NULL AND {good} "
                f"AND status!='hidden' AND first_seen >= datetime('now','-3 days'){z} ORDER BY score DESC",
                (threshold, *zones),
            ).fetchall()

    def pending_digest(self, min_score: int, elsewhere_min: int | None = None,
                       open_zones: Iterable[str] = ()) -> list[sqlite3.Row]:
        """Offres à mettre dans le résumé : score ≥ min_score dans tes destinations,
        ≥ elsewhere_min ailleurs (None = jamais ailleurs)."""
        good, zones = _score_or_open(open_zones)
        if elsewhere_min is None:
            z, args = " AND zone!=''", (min_score, *zones)
        else:
            z, args = " AND (zone!='' OR score>=?)", (min_score, *zones, elsewhere_min)
        with self.conn() as c:
            return c.execute(
                f"SELECT {_LIST_COLS} FROM offers WHERE active=1 AND digested_at IS NULL AND {good} "
                f"AND status!='hidden' AND first_seen >= datetime('now','-2 days'){z} ORDER BY score DESC",
                args,
            ).fetchall()

    def source_has_offers(self, source: str) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM offers WHERE source=? LIMIT 1", (source,)).fetchone() is not None

    def mark_all_seen(self) -> None:
        """Premier lancement : on ne spamme pas avec tout l'historique."""
        ts = now_iso()
        with self.conn() as c:
            c.execute("UPDATE offers SET notified_at=?, digested_at=? WHERE notified_at IS NULL", (ts, ts))

    def get_offer(self, uid: str) -> sqlite3.Row | None:
        with self.conn() as c:
            return c.execute("SELECT * FROM offers WHERE uid=?", (uid,)).fetchone()

    def set_status(self, uid: str, status: str) -> list[str]:
        """Change le statut d'une offre et de ses copies publiées par d'autres sources.
        Renvoie les identifiants modifiés."""
        if status not in STATUSES:
            raise ValueError(status)
        uids = self.duplicates_of(uid) or [uid]
        ts = now_iso()
        with self.conn() as c:
            already = c.execute("SELECT status FROM offers WHERE uid=?", (uid,)).fetchone()
            c.executemany("UPDATE offers SET status=?, status_at=? WHERE uid=?",
                          [(status, ts, u) for u in uids])
            if status != "applied":  # plus une candidature : plus d'étape ni de rappel
                c.executemany("UPDATE offers SET stage=NULL, stage_at=NULL, remind_at=NULL, reminded_at=NULL "
                              "WHERE uid=?", [(u,) for u in uids])
        if status == "applied" and not (already and already["status"] == "applied"):
            self.set_stage(uid, "sent")
        return uids

    # ── Suivi des candidatures ───────────────────────────────
    def _group(self, uid: str) -> list[str]:
        return self.duplicates_of(uid) or [uid]

    def set_stage(self, uid: str, stage: str) -> None:
        """Change l'étape d'une candidature (et de ses copies) et programme le rappel suivant."""
        if stage not in STAGES:
            raise ValueError(stage)
        days = self.follow_up_days if stage in ("sent", "followed") else STAGE_REMINDER[stage]
        remind = (date.today() + timedelta(days=days)).isoformat() if days else None
        ts = now_iso()
        with self.conn() as c:
            c.executemany("UPDATE offers SET stage=?, stage_at=?, remind_at=?, reminded_at=NULL, "
                          "status_at=CASE WHEN status='applied' THEN status_at ELSE ? END, status='applied' WHERE uid=?",
                          [(stage, ts, remind, ts, u) for u in self._group(uid)])

    def set_reminder(self, uid: str, day: str | None) -> None:
        """Rappel à une date précise (AAAA-MM-JJ), ou aucun."""
        with self.conn() as c:
            c.executemany("UPDATE offers SET remind_at=?, reminded_at=NULL WHERE uid=? AND status='applied'",
                          [(day, u) for u in self._group(uid)])

    def remind_in(self, uid: str, days: int) -> None:
        self.set_reminder(uid, (date.today() + timedelta(days=days)).isoformat())

    def due_reminders(self) -> list[dict[str, Any]]:
        """Candidatures à relancer aujourd'hui, une seule ligne par offre publiée plusieurs fois."""
        with self.conn() as c:
            rows = [dict(r) for r in c.execute(
                f"SELECT {_LIST_COLS} FROM offers WHERE status='applied' AND remind_at IS NOT NULL "
                "AND remind_at <= ? AND reminded_at IS NULL ORDER BY remind_at", (date.today().isoformat(),))]
        out, seen = [], set()
        for r in rows:
            if r["uid"] not in seen:
                seen.update(self._group(r["uid"]))
                out.append(r)
        return out

    def mark_reminded(self, uid: str) -> None:
        with self.conn() as c:
            c.executemany("UPDATE offers SET reminded_at=? WHERE uid=?",
                          [(date.today().isoformat(), u) for u in self._group(uid)])

    def all_uids(self) -> list[str]:
        with self.conn() as c:
            return [r[0] for r in c.execute("SELECT uid FROM offers")]

    def choices(self) -> list[dict[str, Any]]:
        """Tes choix (titre, statut), une fois par titre : les copies d'une offre ne comptent pas double."""
        with self.conn() as c:
            rows = c.execute("SELECT title, status FROM offers WHERE status!='new' ORDER BY status_at").fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            words = " ".join(sorted(words_of(r["title"])))
            out[words or r["title"]] = dict(r)
        return list(out.values())

    def duplicate_rows_of(self, uid: str) -> list[dict[str, Any]]:
        """L'offre et ses copies (même poste publié par plusieurs sources), voir listing.group_rows."""
        with self.conn() as c:
            o = c.execute(f"SELECT {_LIST_COLS} FROM offers WHERE uid=?", (uid,)).fetchone()
            if not o:
                return []
            near = [dict(r) for r in c.execute(f"SELECT {_LIST_COLS} FROM offers WHERE ckey(country)=ckey(?)",
                                               (o["country"],))]
        if not near:
            return [dict(o)]
        for g in listing.group_rows(near, self.place_words):
            if any(r["uid"] == uid for r in g):
                return g
        return [dict(o)]

    def duplicates_of(self, uid: str) -> list[str]:
        return [r["uid"] for r in self.duplicate_rows_of(uid)]

    def set_note(self, uid: str, note: str) -> bool:
        with self.conn() as c:
            cur = c.execute("UPDATE offers SET note=? WHERE uid=?", (note[:2000], uid))
            return cur.rowcount > 0

    def all_for_rescore(self) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT * FROM offers").fetchall()

    def update_score(self, uid: str, score: int, detail: list[str], zone: str | None = None) -> None:
        self.update_scores([(uid, score, detail, zone or "")])

    def update_scores(self, updates: list[tuple[str, int, list[str], str]]) -> None:
        if not updates:
            return
        with self.conn() as c:
            c.executemany(
                "UPDATE offers SET score=?, score_detail=?, zone=? WHERE uid=?",
                [(sc, json.dumps(det, ensure_ascii=False), z or "", u) for u, sc, det, z in updates],
            )

    def listing(self, *, q: str = "", status: str = "", source: str = "", country: str = "", zone: str = "",
                min_score: int = 0, only_new_days: int = 0, include_inactive: bool = False,
                include_elsewhere: bool = False, contract: str = "", open_zones: Iterable[str] = (),
                sort: str = "score", limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Offres à afficher. zone : '' ou 'all' = partout, 'targets'/'asie' = tes destinations, sinon une zone.
        SQLite filtre (statut, note, source, pays, nouveauté) ; Python cherche le texte, regroupe les
        copies d'une même offre et compte par zone (voir listing.py). Renvoie rows, total, zones, total_all, local.
        open_zones : destinations dont toutes les offres passent, même sous min_score.
        contract : 'vie' ou 'local' pour n'afficher que ceux-là ; `local` compte les contrats locaux écartés."""
        where, args = ["1=1"], []
        if not include_inactive:
            where.append("active=1")
        if status == "all":
            pass
        elif status in STATUSES:
            where.append("status=?"); args.append(status)
        else:
            where.append("status!='hidden'")
        if source:
            where.append("source=?"); args.append(source)
        if country:
            where.append("ckey(country)=?"); args.append(country_key(country))
        if zone and zone != "all" and not include_elsewhere:
            where.append("zone!=''")
        if min_score:
            good, zones_ok = _score_or_open(open_zones)
            where.append(good); args += [min_score, *zones_ok]
        if only_new_days:
            where.append("first_seen >= datetime('now', ?) AND COALESCE(baseline, 0)=0")
            args.append(f"-{int(only_new_days)} days")
        with self.conn() as c:
            rows = [dict(r) for r in c.execute(f"SELECT {_LIST_COLS} FROM offers WHERE {' AND '.join(where)}", args)]
        for r in rows:
            r["contract"] = contract_of(r)
        if min_score:  # un contrat local mal noté n'apparaît que dans l'onglet de sa destination
            rows = [r for r in rows if r["score"] >= min_score or r["contract"] == "vie" or zone == r["zone"]]
        local = [r for r in rows if r["contract"] == "local"]
        n_local = len(listing.build_with_total(local, q=q, zone=zone, places=self.place_words)[0]) if local else 0
        if contract:
            rows = [r for r in rows if r["contract"] == contract]
        shown, zones, total_all = listing.build_with_total(rows, q=q, zone=zone, sort=sort, places=self.place_words)
        return {"rows": shown[offset:offset + limit], "total": len(shown), "zones": zones, "total_all": total_all,
                "local": n_local}

    def search(self, **kw: Any) -> tuple[list[dict[str, Any]], int]:
        res = self.listing(**kw)
        return res["rows"], res["total"]

    def destination_countries(self, *, all_zones: bool = False) -> list[str]:
        """Pays présents dans la base (clé normalisée), du plus fréquent au plus rare."""
        z = "" if all_zones else "AND zone!='' "
        with self.conn() as c:
            return [r[0] for r in c.execute(
                f"SELECT ckey(country) AS k FROM offers WHERE active=1 {z}AND COALESCE(country,'')!='' "
                "GROUP BY k ORDER BY COUNT(*) DESC")]

    def sources(self) -> list[str]:
        with self.conn() as c:
            return [r[0] for r in c.execute("SELECT DISTINCT source FROM offers ORDER BY source")]

    def stats(self) -> dict[str, int]:
        with self.conn() as c:
            r = c.execute("""
                SELECT
                  SUM(active=1) AS active,
                  SUM(active=1 AND first_seen >= datetime('now','-1 day')) AS new24,
                  SUM(status='saved') AS saved,
                  SUM(status='applied') AS applied
                FROM offers""").fetchone()
        return {k: int(r[k] or 0) for k in r.keys()}

    # ── Runs ─────────────────────────────────────────────────
    def start_run(self, source: str) -> int:
        with self.conn() as c:
            cur = c.execute("INSERT INTO runs (source, started_at) VALUES (?, ?)", (source, now_iso()))
            return int(cur.lastrowid)

    def finish_run(self, run_id: int, ok: bool, fetched: int = 0, new: int = 0, error: str | None = None,
                   baseline: bool = False) -> None:
        with self.conn() as c:
            c.execute("UPDATE runs SET finished_at=?, ok=?, fetched=?, new=?, error=?, baseline=? WHERE id=?",
                      (now_iso(), int(ok), fetched, new, (error or "")[:2000] or None, int(baseline), run_id))
            # On garde un historique raisonnable
            c.execute("DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT 2000)")

    def cleanup_interrupted_runs(self) -> int:
        """Clôture les scans restés ouverts (ok IS NULL) après un redémarrage ou un crash."""
        with self.conn() as c:
            cur = c.execute(
                "UPDATE runs SET finished_at=?, ok=0, error=? WHERE ok IS NULL",
                (now_iso(), INTERRUPTED),
            )
            return cur.rowcount

    def last_runs(self) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("""
                SELECT r.* FROM runs r
                JOIN (SELECT source, MAX(id) AS id FROM runs GROUP BY source) m ON m.id = r.id
                ORDER BY r.source""").fetchall()

    def failures_in_a_row(self, source: str) -> int:
        """Échecs consécutifs d'une source, sans compter les scans coupés par un redémarrage."""
        with self.conn() as c:
            return c.execute(
                "SELECT COUNT(*) FROM runs WHERE source=? AND ok=0 AND COALESCE(error,'')!=? "
                "AND id > COALESCE((SELECT MAX(id) FROM runs WHERE source=? AND ok=1), 0)",
                (source, INTERRUPTED, source)).fetchone()[0]

    def last_ok_runs(self) -> dict[str, sqlite3.Row]:
        """Dernier scan réussi de chaque source (pour « mis à jour il y a… » et la durée d'un scan)."""
        with self.conn() as c:
            rows = c.execute("""
                SELECT r.* FROM runs r
                JOIN (SELECT source, MAX(id) AS id FROM runs WHERE ok=1 GROUP BY source) m ON m.id = r.id""").fetchall()
        return {r["source"]: r for r in rows}

    def recent_runs(self, limit: int = 30) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    # ── Configuration & Presets en BDD ───────────────────────
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self.conn() as c:
            row = c.execute("SELECT value FROM app_config WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return row["value"]

    def set_setting(self, key: str, value: Any) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO app_config (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (key, json.dumps(value, ensure_ascii=False), now_iso()),
            )

    def upsert_presets(self, rows: list[tuple[str, str, str, str, dict[str, Any], int, bool]],
                       *, prune_builtin: bool = False) -> None:
        if not rows:
            return
        with self.conn() as c:
            c.executemany(
                "INSERT INTO presets (id, kind, name, description, data, sort_order, builtin) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, name=excluded.name, "
                "description=excluded.description, data=excluded.data, sort_order=excluded.sort_order "
                "WHERE presets.builtin=1 OR excluded.builtin=0",
                [(pid, kind, name, desc, json.dumps(data, ensure_ascii=False), sort_order, int(builtin))
                 for pid, kind, name, desc, data, sort_order, builtin in rows],
            )
            if prune_builtin:
                keep = [r[0] for r in rows if r[6]]
                if keep:
                    qs = ", ".join("?" for _ in keep)
                    c.execute(f"DELETE FROM presets WHERE builtin=1 AND id NOT IN ({qs})", keep)

    def upsert_preset(self, pid: str, kind: str, name: str, description: str, data: dict[str, Any],
                      *, sort_order: int = 0, builtin: bool = True) -> None:
        self.upsert_presets([(pid, kind, name, description, data, sort_order, builtin)])

    def list_presets(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self.conn() as c:
            if kind:
                rows = c.execute("SELECT * FROM presets WHERE kind=? ORDER BY sort_order, name", (kind,)).fetchall()
            else:
                rows = c.execute("SELECT * FROM presets ORDER BY kind, sort_order, name").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["data"] = json.loads(d["data"] or "{}")
            out.append(d)
        return out

    def get_preset(self, pid: str) -> dict[str, Any] | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM presets WHERE id=?", (pid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["data"] = json.loads(d["data"] or "{}")
        return d
