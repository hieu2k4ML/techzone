"""Lưu kết quả đánh giá để so sánh giữa các lần chạy: PostgreSQL (eval_runs, eval_results) hoặc file JSON (evals/runs/).

Bảng tách riêng khỏi dữ liệu nghiệp vụ; runner ghi từng case ngay khi chạy xong nên dừng giữa chừng (hết quota) thì
chạy tiếp được (--resume <run_id>). Server đọc cùng bảng cho dashboard (/admin/evals/*).
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RUNS_DIR = Path(__file__).resolve().parents[1] / "runs"

DDL = """
CREATE TABLE IF NOT EXISTS eval_runs (
    run_id          TEXT PRIMARY KEY,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    status          TEXT NOT NULL,
    mode            TEXT NOT NULL,
    label           TEXT,
    dataset_version TEXT NOT NULL,
    dataset_hash    TEXT NOT NULL,
    case_total      INT NOT NULL DEFAULT 0,
    case_done       INT NOT NULL DEFAULT 0,
    config          JSONB NOT NULL DEFAULT '{}',
    summary         JSONB
);
CREATE TABLE IF NOT EXISTS eval_results (
    run_id      TEXT NOT NULL REFERENCES eval_runs (run_id) ON DELETE CASCADE,
    case_id     TEXT NOT NULL,
    category    TEXT NOT NULL,
    passed      BOOLEAN NOT NULL,
    data        JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, case_id)
);
CREATE INDEX IF NOT EXISTS eval_results_run_idx ON eval_results (run_id, category)
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _iso(row: dict | None) -> dict | None:
    if not row:
        return row
    return {k: v.isoformat(timespec="seconds") if isinstance(v, datetime) else v for k, v in row.items()}


class EvalStore:
    def __init__(self, pool=None, runs_dir: Path = RUNS_DIR) -> None:
        self.pool, self.dir = pool, runs_dir
        self._lock = threading.Lock()
        if pool:
            from app.records import run_ddl
            with pool.connection() as conn:
                run_ddl(conn, DDL)

    @classmethod
    def connect(cls, url: str | None) -> "EvalStore":
        if not url:
            return cls()
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        pool = ConnectionPool(url, min_size=1, max_size=3, open=True, timeout=10,
                              kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
        return cls(pool)

    @property
    def backend(self) -> str:
        return "postgres" if self.pool else f"files ({self.dir})"

    @staticmethod
    def _j(v: Any):
        from psycopg.types.json import Jsonb
        return Jsonb(json.loads(json.dumps(v, ensure_ascii=False, default=str)))

    # ---------------------------------------------------------------- runs
    def create_run(self, run: dict) -> dict:
        run = {"status": "running", "case_done": 0, "summary": None, "finished_at": None, "created_at": _now(), **run}
        if self.pool:
            with self.pool.connection() as conn:
                conn.execute("INSERT INTO eval_runs (run_id, status, mode, label, dataset_version, dataset_hash, case_total, config) "
                             "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                             (run["run_id"], run["status"], run["mode"], run.get("label"), run["dataset_version"], run["dataset_hash"],
                              run["case_total"], self._j(run.get("config") or {})))
            return self.get_run(run["run_id"])
        d = self.dir / run["run_id"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.json").write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
        return run

    def update_run(self, run_id: str, **changes: Any) -> None:
        if changes.get("finished"):
            changes.pop("finished")
            changes["finished_at"] = _now()
        if self.pool:
            sets, vals = [], []
            for k, v in changes.items():
                sets.append(f"{k} = %s")
                vals.append(self._j(v) if k in ("summary", "config") else v)
            with self.pool.connection() as conn:
                conn.execute(f"UPDATE eval_runs SET {', '.join(sets)} WHERE run_id = %s", (*vals, run_id))
            return
        with self._lock:
            p = self.dir / run_id / "run.json"
            run = json.loads(p.read_text(encoding="utf-8"))
            run.update(changes)
            p.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")

    def get_run(self, run_id: str) -> dict | None:
        if self.pool:
            with self.pool.connection() as conn:
                return _iso(conn.execute("SELECT * FROM eval_runs WHERE run_id = %s", (run_id,)).fetchone())
        p = self.dir / run_id / "run.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def list_runs(self, limit: int = 50) -> list[dict]:
        if self.pool:
            with self.pool.connection() as conn:
                rows = conn.execute("SELECT run_id, created_at, finished_at, status, mode, label, dataset_version, dataset_hash, case_total, "
                                    "case_done, config, summary->'metrics' AS metrics FROM eval_runs ORDER BY created_at DESC LIMIT %s",
                                    (limit,)).fetchall()
            return [_iso(r) for r in rows]
        runs = []
        for p in sorted(self.dir.glob("*/run.json"), reverse=True)[:limit]:
            r = json.loads(p.read_text(encoding="utf-8"))
            r["metrics"] = (r.get("summary") or {}).get("metrics")
            r.pop("summary", None)
            runs.append(r)
        return sorted(runs, key=lambda r: r["created_at"], reverse=True)

    # ---------------------------------------------------------------- kết quả từng case
    def save_result(self, run_id: str, rec: dict) -> None:
        if self.pool:
            with self.pool.connection() as conn:
                conn.execute("INSERT INTO eval_results (run_id, case_id, category, passed, data) VALUES (%s,%s,%s,%s,%s) "
                             "ON CONFLICT (run_id, case_id) DO UPDATE SET passed = EXCLUDED.passed, data = EXCLUDED.data, created_at = now()",
                             (run_id, rec["case_id"], rec["category"], rec["passed"], self._j(rec)))
                conn.execute("UPDATE eval_runs SET case_done = (SELECT count(*) FROM eval_results WHERE run_id = %s) WHERE run_id = %s",
                             (run_id, run_id))
            return
        with self._lock:
            path = self.dir / run_id / "results.jsonl"
            rows = {r["case_id"]: r for r in self._read(path)}
            rows[rec["case_id"]] = rec
            path.write_text("".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows.values()), encoding="utf-8")
        self.update_run(run_id, case_done=len(rows))

    @staticmethod
    def _read(path: Path) -> list[dict]:
        if not path.exists():
            return []
        return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def results(self, run_id: str, *, category: str | None = None, passed: bool | None = None) -> list[dict]:
        if self.pool:
            q, args = "SELECT data FROM eval_results WHERE run_id = %s", [run_id]
            if category:
                q += " AND category = %s"
                args.append(category)
            if passed is not None:
                q += " AND passed = %s"
                args.append(passed)
            with self.pool.connection() as conn:
                return [r["data"] for r in conn.execute(q + " ORDER BY case_id", args).fetchall()]
        rs = self._read(self.dir / run_id / "results.jsonl")
        return sorted([r for r in rs if (category is None or r["category"] == category) and (passed is None or r["passed"] == passed)],
                      key=lambda r: r["case_id"])

    def result(self, run_id: str, case_id: str) -> dict | None:
        return next((r for r in self.results(run_id) if r["case_id"] == case_id), None)

    def done_case_ids(self, run_id: str) -> set[str]:
        if self.pool:
            with self.pool.connection() as conn:
                return {r["case_id"] for r in conn.execute("SELECT case_id FROM eval_results WHERE run_id = %s", (run_id,)).fetchall()}
        return {r["case_id"] for r in self._read(self.dir / run_id / "results.jsonl")}

    def delete_run(self, run_id: str) -> None:
        if self.pool:
            with self.pool.connection() as conn:
                conn.execute("DELETE FROM eval_runs WHERE run_id = %s", (run_id,))
            return
        import shutil
        shutil.rmtree(self.dir / run_id, ignore_errors=True)
