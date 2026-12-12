"""Stockage SQLite : offres, statuts, historique des scans."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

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
    note           TEXT DEFAULT '',
    active         INTEGER DEFAULT 1,
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    notified_at    TEXT,
    digested_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_offers_score ON offers(score DESC);
CREATE INDEX IF NOT EXISTS idx_offers_first_seen ON offers(first_seen DESC);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    ok          INTEGER,
    fetched     INTEGER DEFAULT 0,
    new         INTEGER DEFAULT 0,
    error       TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_source ON runs(source, id DESC);
"""

STATUSES = ("new", "saved", "applied", "hidden")


def now_iso() -> str:
    """Horodatage UTC au format SQLite ('YYYY-MM-DD HH:MM:SS'), comparable avec datetime('now')."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.executescript(SCHEMA)
            cols = {r[1] for r in c.execute("PRAGMA table_info(offers)")}
            if "zone" not in cols:  # base créée par une version précédente
                c.execute("ALTER TABLE offers ADD COLUMN zone TEXT")
            if "pay" not in cols:
                c.execute("ALTER TABLE offers ADD COLUMN pay REAL")

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    # ── Offres ────────────────────────────────────────────────
    def is_empty(self) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM offers LIMIT 1").fetchone() is None

    def upsert_offer(self, o: dict[str, Any], score: int, detail: list[str]) -> bool:
        """Insère ou met à jour une offre. Renvoie True si elle est nouvelle."""
        ts = now_iso()
        with self.conn() as c:
            exists = c.execute("SELECT 1 FROM offers WHERE uid=?", (o["uid"],)).fetchone()
            fields = dict(
                source=o["source"], kind=o.get("kind"), external_id=o["external_id"], title=o["title"],
                company=o.get("company"), city=o.get("city"), country=o.get("country"),
                zone=o.get("zone") or "", duration=o.get("duration"), start_date=o.get("start_date"),
                published_at=o.get("published_at"), url=o.get("url"),
                description=o.get("description"), tags=json.dumps(o.get("tags") or [], ensure_ascii=False),
                candidates=o.get("candidates"), views=o.get("views"), pay=o.get("pay"),
                raw=json.dumps(o.get("raw") or {}, ensure_ascii=False, default=str),
                score=score, score_detail=json.dumps(detail, ensure_ascii=False),
                active=1, last_seen=ts,
            )
            if exists:
                # On n'écrase pas une info déjà connue (ex. description récupérée une fois) par du vide
                upd = {k: v for k, v in fields.items() if v is not None}
                sets = ", ".join(f"{k}=?" for k in upd)
                c.execute(f"UPDATE offers SET {sets} WHERE uid=?", (*upd.values(), o["uid"]))
                return False
            fields.update(uid=o["uid"], first_seen=ts)
            cols = ", ".join(fields)
            qs = ", ".join("?" for _ in fields)
            c.execute(f"INSERT INTO offers ({cols}) VALUES ({qs})", tuple(fields.values()))
            return True

    def missing_pay(self, source: str, limit: int) -> list[sqlite3.Row]:
        """Offres actives de tes destinations dont l'indemnité n'est pas encore connue (meilleures d'abord)."""
        with self.conn() as c:
            return c.execute(
                "SELECT uid, external_id FROM offers WHERE source=? AND active=1 AND pay IS NULL "
                "AND COALESCE(zone, '') <> '' ORDER BY score DESC LIMIT ?", (source, limit)).fetchall()

    def set_pay(self, uid: str, pay: float) -> None:
        with self.conn() as c:
            c.execute("UPDATE offers SET pay=? WHERE uid=?", (pay, uid))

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

    def deactivate_missing(self, source: str, seen_uids: set[str]) -> int:
        with self.conn() as c:
            rows = c.execute("SELECT uid FROM offers WHERE source=? AND active=1", (source,)).fetchall()
            gone = [r["uid"] for r in rows if r["uid"] not in seen_uids]
            c.executemany("UPDATE offers SET active=0 WHERE uid=?", [(u,) for u in gone])
            return len(gone)

    def mark(self, uids: list[str], column: str) -> None:
        assert column in ("notified_at", "digested_at")
        ts = now_iso()
        with self.conn() as c:
            c.executemany(f"UPDATE offers SET {column}=? WHERE uid=?", [(ts, u) for u in uids])

    def pending_instant(self, threshold: int, zones_only: bool = False) -> list[sqlite3.Row]:
        z = " AND zone!=''" if zones_only else ""
        with self.conn() as c:
            return c.execute(
                "SELECT * FROM offers WHERE active=1 AND notified_at IS NULL AND score>=? "
                f"AND status!='hidden' AND first_seen >= datetime('now','-3 days'){z} ORDER BY score DESC",
                (threshold,),
            ).fetchall()

    def pending_digest(self, min_score: int, elsewhere_min: int | None = None) -> list[sqlite3.Row]:
        """Offres à mettre dans le résumé : score ≥ min_score dans tes destinations,
        ≥ elsewhere_min ailleurs (None = jamais ailleurs)."""
        if elsewhere_min is None:
            z, args = " AND zone!=''", (min_score,)
        else:
            z, args = " AND (zone!='' OR score>=?)", (min_score, elsewhere_min)
        with self.conn() as c:
            return c.execute(
                "SELECT * FROM offers WHERE active=1 AND digested_at IS NULL AND score>=? "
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

    def set_status(self, uid: str, status: str) -> None:
        if status not in STATUSES:
            raise ValueError(status)
        with self.conn() as c:
            c.execute("UPDATE offers SET status=? WHERE uid=?", (status, uid))

    def set_note(self, uid: str, note: str) -> None:
        with self.conn() as c:
            c.execute("UPDATE offers SET note=? WHERE uid=?", (note[:2000], uid))

    def all_for_rescore(self) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT * FROM offers").fetchall()

    def update_score(self, uid: str, score: int, detail: list[str], zone: str | None = None) -> None:
        with self.conn() as c:
            c.execute("UPDATE offers SET score=?, score_detail=?, zone=? WHERE uid=?",
                      (score, json.dumps(detail, ensure_ascii=False), zone or "", uid))

    def search(self, *, q: str = "", status: str = "", source: str = "", country: str = "", zone: str = "",
               min_score: int = 0, only_new_days: int = 0, include_inactive: bool = False,
               sort: str = "score", limit: int = 100, offset: int = 0) -> tuple[list[sqlite3.Row], int]:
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
            where.append("country=?"); args.append(country)
        if zone == "asie":
            where.append("zone!=''")
        elif zone:
            where.append("zone=?"); args.append(zone)
        if min_score:
            where.append("score>=?"); args.append(min_score)
        if only_new_days:
            where.append("first_seen >= datetime('now', ?)"); args.append(f"-{int(only_new_days)} days")
        if q:
            for term in q.split():
                where.append("(title LIKE ? OR company LIKE ? OR city LIKE ? OR country LIKE ? OR tags LIKE ?)")
                args.extend([f"%{term}%"] * 5)
        order = {
            "score": "score DESC, first_seen DESC",
            "recent": "first_seen DESC, score DESC",
            "published": "published_at DESC, score DESC",
            "candidates": "COALESCE(candidates, 9999) ASC, score DESC",
        }.get(sort, "score DESC")
        w = " AND ".join(where)
        with self.conn() as c:
            total = c.execute(f"SELECT COUNT(*) FROM offers WHERE {w}", args).fetchone()[0]
            rows = c.execute(f"SELECT * FROM offers WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?",
                             (*args, limit, offset)).fetchall()
        return rows, total

    def facets(self, min_score: int = 0) -> dict[str, Any]:
        with self.conn() as c:
            countries = [r[0] for r in c.execute(
                "SELECT country FROM offers WHERE active=1 AND country IS NOT NULL AND country!='' "
                "GROUP BY country ORDER BY COUNT(*) DESC").fetchall()]
            sources = [r[0] for r in c.execute("SELECT DISTINCT source FROM offers ORDER BY source").fetchall()]
            zones = {r[0]: r[1] for r in c.execute(
                "SELECT zone, COUNT(*) FROM offers WHERE active=1 AND status!='hidden' AND score>=? "
                "AND zone!='' GROUP BY zone", (min_score,)).fetchall()}
        return {"countries": countries, "sources": sources, "zones": zones}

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

    def finish_run(self, run_id: int, ok: bool, fetched: int = 0, new: int = 0, error: str | None = None) -> None:
        with self.conn() as c:
            c.execute("UPDATE runs SET finished_at=?, ok=?, fetched=?, new=?, error=? WHERE id=?",
                      (now_iso(), int(ok), fetched, new, (error or "")[:2000] or None, run_id))
            # On garde un historique raisonnable
            c.execute("DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT 2000)")

    def last_runs(self) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("""
                SELECT r.* FROM runs r
                JOIN (SELECT source, MAX(id) AS id FROM runs GROUP BY source) m ON m.id = r.id
                ORDER BY r.source""").fetchall()

    def recent_runs(self, limit: int = 30) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
