"""Audit store: every AI decision, human review, account action and appeal, linked (AG-01-R07, R08).

Runs on PostgreSQL in production (DB_PATH=postgresql://...) and SQLite for local
work and tests. Every query is written once in SQLite style ("?" placeholders);
the small adapter below translates it for Postgres.
"""
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .enforcement import DEFAULT_DURATION, suggested_next_action

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    decision_id     TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    content_id      TEXT NOT NULL,
    content_type    TEXT NOT NULL,
    user_id         TEXT NOT NULL,
    group_id        TEXT,
    source          TEXT NOT NULL,          -- submission | edit | report
    reporter_id     TEXT,
    report_reason   TEXT,
    text            TEXT,
    context         TEXT,
    ai_action       TEXT NOT NULL,          -- allow | review | block
    ai_status       TEXT NOT NULL,          -- status the agent asked for
    current_status  TEXT NOT NULL,          -- status after any human review or appeal
    priority        TEXT,
    confidence      {float} NOT NULL,
    violations      TEXT NOT NULL,          -- JSON list
    decided_by      TEXT NOT NULL,
    policy_version  TEXT NOT NULL,
    latency_ms      INTEGER NOT NULL,
    review_state    TEXT NOT NULL           -- not_needed | pending | resolved | superseded
);
CREATE INDEX IF NOT EXISTS ix_decisions_content ON decisions(content_id);
CREATE INDEX IF NOT EXISTS ix_decisions_queue ON decisions(review_state, priority, created_at);
CREATE INDEX IF NOT EXISTS ix_decisions_user ON decisions(user_id);

CREATE TABLE IF NOT EXISTS reviews (
    review_id       TEXT PRIMARY KEY,
    decision_id     TEXT NOT NULL REFERENCES decisions(decision_id),
    created_at      TEXT NOT NULL,
    moderator_id    TEXT NOT NULL,
    outcome         TEXT NOT NULL,          -- approve | remove
    category        TEXT,
    note            TEXT,
    ai_overturned   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_reviews_decision ON reviews(decision_id);

-- Account actions a moderator took when removing content (Community Guidelines, "How we enforce").
CREATE TABLE IF NOT EXISTS account_actions (
    action_id       TEXT PRIMARY KEY,
    decision_id     TEXT NOT NULL REFERENCES decisions(decision_id),
    user_id         TEXT NOT NULL,
    moderator_id    TEXT NOT NULL,
    action          TEXT NOT NULL,          -- warning | restriction | suspension | ban
    duration_days   INTEGER,
    is_strike       INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,          -- when the strike stops being active (90 days)
    revoked_at      TEXT                    -- set when an appeal reverses the decision
);
CREATE INDEX IF NOT EXISTS ix_actions_user ON account_actions(user_id);
CREATE INDEX IF NOT EXISTS ix_actions_decision ON account_actions(decision_id);

-- Appeals by the content's author (Community Guidelines, "Appeals").
CREATE TABLE IF NOT EXISTS appeals (
    appeal_id       TEXT PRIMARY KEY,
    decision_id     TEXT NOT NULL REFERENCES decisions(decision_id),
    user_id         TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    reason          TEXT NOT NULL,
    status          TEXT NOT NULL,          -- pending | upheld | reversed
    moderator_id    TEXT,
    resolved_at     TEXT,
    note            TEXT
);
CREATE INDEX IF NOT EXISTS ix_appeals_decision ON appeals(decision_id);
CREATE INDEX IF NOT EXISTS ix_appeals_status ON appeals(status, created_at);
"""

# Columns added to tables that may already exist in older databases.
MIGRATIONS = {"appeals": {"moderator_id": "TEXT", "resolved_at": "TEXT", "note": "TEXT"}}

# Guidelines v2.0 Table 7.1: critical = P0, high = P1, normal = P2.
PRIORITY_ORDER = "CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END"


class Conflict(Exception):
    """The request clashes with the current state (HTTP 409)."""


class Forbidden(Exception):
    """The caller may not do this (HTTP 403)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _plus_days(ts: str, days: int) -> str:
    return (datetime.fromisoformat(ts) + timedelta(days=days)).isoformat()


class Store:
    def __init__(self, path: str, store_content: bool = True, appeal_window_days: int = 30,
                 strike_active_days: int = 90):
        self.store_content = store_content
        self.appeal_window_days = appeal_window_days
        self.strike_active_days = strike_active_days
        self._lock = threading.RLock()
        self._pg = path.startswith(("postgres://", "postgresql://"))
        if self._pg:
            import psycopg  # only needed in production: pip install "psycopg[binary]"
            from psycopg.rows import dict_row
            self._db = psycopg.connect(path, row_factory=dict_row, autocommit=True)
            with self._db.cursor() as cur:
                cur.execute(SCHEMA.format(float="DOUBLE PRECISION"))
        else:
            if path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(path, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA.format(float="REAL"))
        self._migrate()

    # ---------- database adapter ----------
    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self._pg else sql

    def _exec(self, sql: str, args: tuple = ()) -> int:
        if self._pg:
            with self._db.cursor() as cur:
                cur.execute(self._sql(sql), args)
                return cur.rowcount
        return self._db.execute(sql, args).rowcount

    def _all(self, sql: str, args: tuple = ()) -> list[dict]:
        if self._pg:
            with self._db.cursor() as cur:
                cur.execute(self._sql(sql), args)
                return [dict(r) for r in cur.fetchall()]
        return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def _one(self, sql: str, args: tuple = ()) -> Optional[dict]:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    @contextmanager
    def _tx(self):
        """One lock and one transaction around a group of writes."""
        with self._lock:
            if self._pg:
                with self._db.transaction():
                    yield
            else:
                with self._db:
                    yield

    def _migrate(self) -> None:
        for table, cols in MIGRATIONS.items():
            if self._pg:
                for col, typ in cols.items():
                    self._exec(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {typ}")
            else:
                have = {r["name"] for r in self._all(f"PRAGMA table_info({table})")}
                for col, typ in cols.items():
                    if col not in have:
                        self._exec(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
                self._db.commit()

    # ---------- decisions and reviews ----------
    def record_decision(self, req, resp, source: str) -> None:
        review_state = "pending" if resp.status.value == "under_review" else "not_needed"
        row = (
            resp.decision_id, _now(), req.content_id, req.content_type.value, req.user_id, req.group_id,
            source, getattr(req, "reporter_id", None), getattr(req, "report_reason", None),
            req.text if self.store_content else None, req.context if self.store_content else None,
            resp.action.value, resp.status.value, resp.status.value,
            resp.priority.value if resp.priority else None, resp.confidence,
            json.dumps([v.model_dump() for v in resp.violations]), resp.decided_by,
            resp.policy_version, resp.latency_ms, review_state,
        )
        with self._tx():
            # A newer check on the same content (edit, report, re-check) supersedes older pending items.
            self._exec("UPDATE decisions SET review_state='superseded' WHERE content_id=? AND review_state='pending'",
                       (req.content_id,))
            self._exec(f"INSERT INTO decisions VALUES ({','.join('?' * len(row))})", row)

    def resolve(self, decision_id: str, moderator_id: str, outcome: str, category: Optional[str],
                note: Optional[str], account_action: str = "none", duration_days: Optional[int] = None,
                counts_as_strike: Optional[bool] = None):
        if account_action != "none" and outcome != "remove":
            raise Conflict("An account action can only go with outcome=remove")
        with self._tx():
            d = self._one("SELECT * FROM decisions WHERE decision_id=?", (decision_id,))
            if d is None:
                return None
            now = _now()
            new_status = "published" if outcome == "approve" else "removed"
            # Overturned = AI flagged it but a human approved it, or AI let it through and a human removed it.
            ai_flagged = d["ai_action"] != "allow"
            overturned = (ai_flagged and outcome == "approve") or (not ai_flagged and outcome == "remove")
            self._exec("INSERT INTO reviews VALUES (?,?,?,?,?,?,?,?)",
                       (str(uuid.uuid4()), decision_id, now, moderator_id, outcome, category, note, int(overturned)))
            self._exec("UPDATE decisions SET current_status=?, review_state='resolved' WHERE decision_id=?",
                       (new_status, decision_id))
            strike = False
            if account_action != "none":
                duration_days = (duration_days or DEFAULT_DURATION[account_action]) \
                    if account_action in DEFAULT_DURATION else None
                strike = True if counts_as_strike is None else counts_as_strike
                self._exec("INSERT INTO account_actions VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (str(uuid.uuid4()), decision_id, d["user_id"], moderator_id, account_action,
                            duration_days, int(strike), now, _plus_days(now, self.strike_active_days), None))
            else:
                duration_days = None
            return {"decision_id": decision_id, "content_id": d["content_id"], "status": new_status,
                    "ai_was_overturned": overturned, "account_action": account_action,
                    "duration_days": duration_days, "strike_recorded": strike}

    # ---------- appeals (Community Guidelines, "Appeals") ----------
    def record_appeal(self, decision_id: str, user_id: str, reason: str) -> Optional[dict]:
        with self._tx():
            d = self._one("SELECT * FROM decisions WHERE decision_id=?", (decision_id,))
            if not d:
                return None
            if d["user_id"] != user_id:
                raise Forbidden("Only the author of the content can appeal")
            actions = self._all("SELECT created_at FROM account_actions WHERE decision_id=? AND revoked_at IS NULL",
                                (decision_id,))
            if d["current_status"] != "removed" and not actions:
                raise Conflict("Nothing to appeal: the content was not removed and no account action was taken")
            reviews = self._all("SELECT created_at FROM reviews WHERE decision_id=?", (decision_id,))
            acted_at = max([r["created_at"] for r in reviews] + [a["created_at"] for a in actions] or [d["created_at"]])
            if _now() > _plus_days(acted_at, self.appeal_window_days):
                raise Conflict(f"The {self.appeal_window_days}-day appeal window has closed")
            prior = self._all("SELECT status FROM appeals WHERE decision_id=?", (decision_id,))
            if any(p["status"] == "pending" for p in prior):
                raise Conflict("An appeal for this decision is already pending")
            if prior:
                raise Conflict("This decision was already appealed; decisions on appeal are final")
            appeal_id = str(uuid.uuid4())
            self._exec("INSERT INTO appeals (appeal_id, decision_id, user_id, created_at, reason, status) "
                       "VALUES (?,?,?,?,?,?)", (appeal_id, decision_id, user_id, _now(), reason, "pending"))
            return {"appeal_id": appeal_id, "decision_id": decision_id, "status": "pending"}

    def appeals(self, status: Optional[str], limit: int, offset: int) -> list[dict]:
        sql = ("SELECT a.*, d.content_id, d.content_type, d.violations, d.current_status, d.text "
               "FROM appeals a JOIN decisions d ON d.decision_id = a.decision_id")
        args: list = []
        if status:
            sql += " WHERE a.status=?"; args.append(status)
        sql += " ORDER BY a.created_at LIMIT ? OFFSET ?"
        args += [limit, offset]
        return [self._decode(r) for r in self._all(sql, tuple(args))]

    def resolve_appeal(self, appeal_id: str, moderator_id: str, outcome: str, note: Optional[str],
                       same_reviewer_ok: bool = False) -> Optional[dict]:
        with self._tx():
            a = self._one("SELECT * FROM appeals WHERE appeal_id=?", (appeal_id,))
            if not a:
                return None
            if a["status"] != "pending":
                raise Conflict("This appeal was already decided")
            decision_id = a["decision_id"]
            d = self._one("SELECT * FROM decisions WHERE decision_id=?", (decision_id,))
            original = {r["moderator_id"] for r in self._all(
                "SELECT moderator_id FROM reviews WHERE decision_id=? UNION "
                "SELECT moderator_id FROM account_actions WHERE decision_id=?", (decision_id, decision_id))}
            if moderator_id in original and not same_reviewer_ok:
                raise Conflict("Appeals go to a different reviewer where possible; "
                               "set same_reviewer_ok=true if nobody else is available")
            now = _now()
            status, restored = d["current_status"], False
            if outcome == "reverse":
                status = "published"
                self._exec("UPDATE decisions SET current_status='published' WHERE decision_id=?", (decision_id,))
                restored = self._exec("UPDATE account_actions SET revoked_at=? WHERE decision_id=? AND revoked_at IS NULL",
                                      (now, decision_id)) > 0
            self._exec("UPDATE appeals SET status=?, moderator_id=?, resolved_at=?, note=? WHERE appeal_id=?",
                       ("reversed" if outcome == "reverse" else "upheld", moderator_id, now, note, appeal_id))
            return {"appeal_id": appeal_id, "decision_id": decision_id, "content_id": d["content_id"],
                    "outcome": outcome, "status": status, "access_restored": restored}

    # ---------- member standing (Community Guidelines, "How we enforce") ----------
    def user_standing(self, user_id: str, category: Optional[str] = None, rule_id: Optional[str] = None) -> dict:
        since = (datetime.now(timezone.utc) - timedelta(days=self.strike_active_days)).isoformat()
        removals = self._one(
            "SELECT COUNT(*) AS n FROM decisions WHERE user_id=? AND current_status='removed' AND review_state='resolved'",
            (user_id,))["n"]
        strikes = self._all(
            "SELECT decision_id, action, duration_days, created_at, expires_at FROM account_actions "
            "WHERE user_id=? AND is_strike=1 AND revoked_at IS NULL AND expires_at > ? ORDER BY created_at",
            (user_id, _now()))
        nxt, days, why = suggested_next_action(len(strikes), category, rule_id)
        # Guidelines v2.0 section 7.2: false or retaliatory reporting is itself a violation.
        # A report a moderator dismissed (approved the content) counts here; intent is for a person to judge.
        reports = self._one(
            "SELECT COUNT(*) AS filed, "
            "COALESCE(SUM(CASE WHEN review_state='resolved' AND current_status='published' THEN 1 ELSE 0 END),0) "
            "AS dismissed FROM decisions WHERE reporter_id=? AND source='report' AND created_at > ?",
            (user_id, since))
        return {"user_id": user_id, "confirmed_removals": removals, "active_strikes": len(strikes),
                "strikes": strikes, "suggested_next_action": nxt, "suggested_duration_days": days,
                "suggestion_reason": why, "reports_filed_90d": reports["filed"],
                "reports_dismissed_90d": reports["dismissed"]}

    # ---------- reads ----------
    @staticmethod
    def _decode(d: dict) -> dict:
        if isinstance(d.get("violations"), str):
            d["violations"] = json.loads(d["violations"])
        return d

    def queue(self, priority: Optional[str], content_type: Optional[str], limit: int, offset: int) -> list[dict]:
        sql = "SELECT * FROM decisions WHERE review_state='pending'"
        args: list = []
        if priority:
            sql += " AND priority=?"; args.append(priority)
        if content_type:
            sql += " AND content_type=?"; args.append(content_type)
        sql += f" ORDER BY {PRIORITY_ORDER}, created_at LIMIT ? OFFSET ?"
        args += [limit, offset]
        return [self._decode(r) for r in self._all(sql, tuple(args))]

    def _attach(self, d: dict) -> dict:
        """Add the human side of a decision: reviews, account actions and appeals."""
        for table in ("reviews", "account_actions", "appeals"):
            d[table] = self._all(f"SELECT * FROM {table} WHERE decision_id=? ORDER BY created_at", (d["decision_id"],))
        return d

    def get_decision(self, decision_id: str) -> Optional[dict]:
        d = self._one("SELECT * FROM decisions WHERE decision_id=?", (decision_id,))
        if not d:
            return None
        d = self._attach(self._decode(d))
        # What the moderator needs before choosing an account action, judged against this decision's category.
        top = d["violations"][0] if d["violations"] else {}
        d["author_standing"] = self.user_standing(d["user_id"], top.get("category"), top.get("rule_id"))
        return d

    def history(self, content_id: str) -> list[dict]:
        rows = self._all("SELECT * FROM decisions WHERE content_id=? ORDER BY created_at", (content_id,))
        return [self._attach(self._decode(r)) for r in rows]

    def stats(self) -> dict:
        by_action = {r["ai_action"]: r["n"] for r in self._all(
            "SELECT ai_action, COUNT(*) AS n FROM decisions GROUP BY ai_action")}
        pending = {(r["priority"] or "none"): r["n"] for r in self._all(
            "SELECT priority, COUNT(*) AS n FROM decisions WHERE review_state='pending' GROUP BY priority")}
        rev = self._one("SELECT COUNT(*) AS n, COALESCE(SUM(ai_overturned),0) AS ov FROM reviews")
        by_cat: dict = {}
        for r in self._all("SELECT d.violations, rv.ai_overturned FROM reviews rv "
                           "JOIN decisions d ON d.decision_id = rv.decision_id"):
            cats = [v["category"] for v in json.loads(r["violations"])] or ["(none flagged)"]
            for c in cats:
                s = by_cat.setdefault(c, {"reviewed": 0, "overturned": 0})
                s["reviewed"] += 1
                s["overturned"] += r["ai_overturned"]
        for s in by_cat.values():
            s["overturn_rate"] = round(s["overturned"] / s["reviewed"], 3) if s["reviewed"] else None
        appeals = {r["status"]: r["n"] for r in self._all("SELECT status, COUNT(*) AS n FROM appeals GROUP BY status")}
        return {
            "decisions_by_ai_action": by_action,
            "pending_reviews_by_priority": pending,
            "human_reviews": rev["n"],
            "ai_overturned": rev["ov"],
            "overturn_rate": round(rev["ov"] / rev["n"], 3) if rev["n"] else None,
            "by_category": by_cat,
            "appeals_by_status": appeals,
        }

    def close(self):
        self._db.close()
