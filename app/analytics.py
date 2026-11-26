"""Thống kê vận hành và đánh giá của khách.

- `turns`: mỗi lượt bot trả lời một dòng (intent, agent đã chạy, có chuyển nhân viên không, thời gian xử lý, có lỗi không).
- `feedback`: khách bấm 👍/👎 cho từng câu trả lời (mỗi lượt một đánh giá, bấm lại thì ghi đè).
- `summarize()` gom số liệu N ngày gần nhất cho tab Thống kê. Ở quy mô hiện tại đọc dòng rồi tính bằng Python cho gọn;
  khi lên hàng triệu lượt thì chuyển phần gom sang SQL (GROUP BY) hoặc bảng tổng hợp theo ngày.
"""
from __future__ import annotations

import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Protocol

from psycopg.types.json import Jsonb

from app.records import run_ddl

RATINGS = ("up", "down")


def new_turn_id() -> str:
    return uuid.uuid4().hex[:16]


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AnalyticsRepo(Protocol):
    def record_turn(self, turn: dict) -> None: ...
    def get_turn(self, turn_id: str) -> dict | None: ...
    def get_turns(self, turn_ids: list[str]) -> dict[str, dict]: ...
    def record_feedback(self, turn_id: str, user_id: str, rating: str, comment: str | None) -> dict: ...
    def turns_since(self, since: datetime) -> list[dict]: ...
    def feedback_since(self, since: datetime) -> list[dict]: ...


class MemoryAnalyticsRepo:
    def __init__(self) -> None:
        self._turns: dict[str, dict] = {}
        self._feedback: dict[str, dict] = {}
        self._lock = threading.Lock()

    def record_turn(self, turn):
        with self._lock:
            self._turns[turn["turn_id"]] = {"created_at": _now(), **turn}

    def get_turn(self, turn_id):
        return self._turns.get(turn_id)

    def get_turns(self, turn_ids):
        return {t: self._turns[t] for t in turn_ids if t in self._turns}

    def record_feedback(self, turn_id, user_id, rating, comment):
        with self._lock:
            row = {"turn_id": turn_id, "user_id": user_id, "rating": rating, "comment": comment, "created_at": _now()}
            self._feedback[turn_id] = row
            return row

    def turns_since(self, since):
        return [t for t in self._turns.values() if t["created_at"] >= since]

    def feedback_since(self, since):
        return [f for f in self._feedback.values() if f["created_at"] >= since]


class PostgresAnalyticsRepo:
    DDL = """
    CREATE TABLE IF NOT EXISTS turns (
        turn_id     TEXT PRIMARY KEY,
        user_id     TEXT NOT NULL,
        channel     TEXT NOT NULL,
        intents     TEXT[] NOT NULL DEFAULT '{}',
        agents      TEXT[] NOT NULL DEFAULT '{}',
        escalated   BOOLEAN NOT NULL DEFAULT FALSE,
        ticket_id   TEXT,
        latency_ms  INTEGER NOT NULL DEFAULT 0,
        failed      BOOLEAN NOT NULL DEFAULT FALSE,
        created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS tokens INTEGER;
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS llm_calls INTEGER;
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS confidence REAL;
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS steps JSONB;
    -- câu hỏi (đã che SĐT/email), bot có trả lời được không, mã lỗi, trúng semantic cache, workflow Supervisor chọn
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS question TEXT;
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS answered BOOLEAN;
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS errors TEXT[];
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS cache_hit BOOLEAN NOT NULL DEFAULT FALSE;
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS workflow TEXT;
    -- theo dõi ý định + cảm xúc từng lượt và nối lượt chat với khách (app/insights/journey.py)
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS customer_id TEXT;
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS sentiment TEXT;
    ALTER TABLE turns ADD COLUMN IF NOT EXISTS urgency TEXT;
    CREATE INDEX IF NOT EXISTS turns_created_at_idx ON turns (created_at);
    CREATE INDEX IF NOT EXISTS turns_user_idx ON turns (user_id, created_at);
    CREATE TABLE IF NOT EXISTS feedback (
        turn_id     TEXT PRIMARY KEY,
        user_id     TEXT NOT NULL,
        rating      TEXT NOT NULL CHECK (rating IN ('up', 'down')),
        comment     TEXT,
        created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS feedback_created_at_idx ON feedback (created_at)
    """
    COLS = ("turn_id", "user_id", "channel", "intents", "agents", "escalated", "ticket_id", "latency_ms", "failed",
            "tokens", "llm_calls", "confidence", "steps", "question", "answered", "errors", "cache_hit", "workflow",
            "customer_id", "sentiment", "urgency")

    def __init__(self, pool) -> None:
        self.pool = pool
        with pool.connection() as conn:
            run_ddl(conn, self.DDL)

    def record_turn(self, turn):
        turn = {**turn, "cache_hit": bool(turn.get("cache_hit")), "failed": bool(turn.get("failed")),
                "escalated": bool(turn.get("escalated")), "latency_ms": int(turn.get("latency_ms") or 0)}
        vals = [turn.get(c) for c in self.COLS]
        vals[3], vals[4] = list(vals[3] or []), list(vals[4] or [])
        i = self.COLS.index("steps")
        vals[i] = Jsonb(vals[i]) if vals[i] is not None else None
        j = self.COLS.index("errors")
        vals[j] = list(vals[j]) if vals[j] is not None else None
        with self.pool.connection() as conn:
            conn.execute(f"INSERT INTO turns ({', '.join(self.COLS)}) VALUES ({', '.join(['%s'] * len(self.COLS))}) "
                         "ON CONFLICT (turn_id) DO NOTHING", vals)

    def get_turn(self, turn_id):
        with self.pool.connection() as conn:
            return conn.execute("SELECT * FROM turns WHERE turn_id = %s", (turn_id,)).fetchone()

    def get_turns(self, turn_ids):
        if not turn_ids:
            return {}
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT * FROM turns WHERE turn_id = ANY(%s)", (list(turn_ids),)).fetchall()
        return {r["turn_id"]: r for r in rows}

    def record_feedback(self, turn_id, user_id, rating, comment):
        with self.pool.connection() as conn:
            return conn.execute(
                """INSERT INTO feedback (turn_id, user_id, rating, comment) VALUES (%s, %s, %s, %s)
                   ON CONFLICT (turn_id) DO UPDATE SET rating = EXCLUDED.rating,
                       comment = COALESCE(EXCLUDED.comment, feedback.comment), created_at = now()
                   RETURNING *""", (turn_id, user_id, rating, comment)).fetchone()

    def turns_since(self, since):
        with self.pool.connection() as conn:
            return conn.execute("SELECT * FROM turns WHERE created_at >= %s ORDER BY created_at LIMIT 200000", (since,)).fetchall()

    def feedback_since(self, since):
        with self.pool.connection() as conn:
            return conn.execute("SELECT * FROM feedback WHERE created_at >= %s ORDER BY created_at DESC LIMIT 50000", (since,)).fetchall()


def summarize(repo: AnalyticsRepo, days: int = 7, tz_offset_hours: int = 7, now: datetime | None = None) -> dict:
    """Số liệu `days` ngày gần nhất (tính theo giờ địa phương, mặc định UTC+7), kể cả hôm nay."""
    tz = timezone(timedelta(hours=tz_offset_hours))
    now = (now or _now()).astimezone(tz)
    start_day = (now - timedelta(days=days - 1)).date()
    since = datetime.combine(start_day, datetime.min.time(), tzinfo=tz)
    turns = repo.turns_since(since)
    feedback = repo.feedback_since(since)

    daily = {start_day + timedelta(days=i): {"turns": 0, "escalations": 0} for i in range(days)}
    intents, agents, channels = Counter(), Counter(), Counter()
    latencies = []
    for t in turns:
        d = t["created_at"].astimezone(tz).date()
        if d in daily:
            daily[d]["turns"] += 1
            daily[d]["escalations"] += bool(t["escalated"])
        intents.update(t.get("intents") or ["(không rõ)"])
        agents.update(t.get("agents") or [])
        channels[t["channel"]] += 1
        latencies.append(t["latency_ms"])

    n = len(turns)
    up = sum(f["rating"] == "up" for f in feedback)
    down = sum(f["rating"] == "down" for f in feedback)
    latencies.sort()
    turn_lookup = {t["turn_id"]: t for t in turns}
    negatives = [
        {"turn_id": f["turn_id"], "user_id": f["user_id"], "comment": f.get("comment"), "created_at": f["created_at"],
         "intents": (turn_lookup.get(f["turn_id"]) or {}).get("intents") or []}
        for f in feedback if f["rating"] == "down"
    ][:10]
    return {
        "days": days,
        "totals": {
            "turns": n,
            "conversations": len({t["user_id"] for t in turns}),
            "escalations": sum(bool(t["escalated"]) for t in turns),
            "escalation_rate": round(sum(bool(t["escalated"]) for t in turns) / n, 4) if n else 0.0,
            "failures": sum(bool(t.get("failed")) for t in turns),
            "avg_latency_ms": round(sum(latencies) / n) if n else 0,
            "p95_latency_ms": latencies[min(n - 1, int(n * 0.95))] if n else 0,
            "feedback_up": up,
            "feedback_down": down,
            "csat": round(up / (up + down), 4) if up + down else None,
            "cache_hits": sum(bool(t.get("cache_hit")) for t in turns),
            "cache_hit_rate": round(sum(bool(t.get("cache_hit")) for t in turns) / n, 4) if n else 0.0,
            "unanswered": sum(t.get("answered") is False for t in turns),
        },
        "daily": [{"date": d.isoformat(), **v} for d, v in daily.items()],
        "intents": [{"name": k, "count": v} for k, v in intents.most_common()],
        "agents": [{"name": k, "count": v} for k, v in agents.most_common()],
        "channels": [{"name": k, "count": v} for k, v in channels.most_common()],
        "recent_negative": negatives,
    }
