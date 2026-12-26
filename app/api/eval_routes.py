"""API dashboard đánh giá AI (/admin/evals/*): đọc kết quả các lần chạy, so sánh hai lần chạy, chạy đánh giá mới.

Chạy đánh giá luôn ở TIẾN TRÌNH RIÊNG (python -m evals.e2e.run): dữ liệu của case nằm trong bộ nhớ tiến trình đó, không
đụng dữ liệu / hội thoại production; server chỉ đọc bảng eval_runs / eval_results.
"""
from __future__ import annotations

import json
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth import current_staff, require_admin
from app.persistence import get_persistence

ROOT = Path(__file__).resolve().parents[2]
router = APIRouter(prefix="/admin/evals", tags=["đánh giá AI"], dependencies=[Depends(current_staff)])


@lru_cache
def store():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from evals.e2e.store import EvalStore
    return EvalStore(get_persistence().pool)


def _brief(r: dict) -> dict:
    """Một dòng trong bảng kết quả (không kèm toàn bộ vết xử lý)."""
    fails = [c["name"] for c in r["checks"] if not c["passed"] and (c["scope"] == "always" or r["mode"] == "live")]
    j = r.get("judge") or {}
    turns = r["turns"]
    return {"case_id": r["case_id"], "category": r["category"], "difficulty": r.get("difficulty"), "description": r.get("description"),
            "passed": r["passed"], "failed_checks": sorted(set(fails)), "user": turns[0]["user"] if turns else "",
            "reply": (turns[-1]["reply"] if turns else "")[:300], "agents": sorted({a for t in turns for a in t["agents_run"]}),
            "latency_ms": sum(t.get("latency_ms") or 0 for t in turns), "tokens": sum(t.get("tokens") or 0 for t in turns),
            "cost_usd": round(sum(t.get("cost_usd") or 0 for t in turns), 6),
            "judge_pass": j.get("pass") if not j.get("error") else None,
            "judge_avg": round(sum(v["score"] for v in j["scores"].values()) / len(j["scores"]), 2) if j.get("scores") else None,
            "judge_failures": j.get("failure_categories") or [], "trace_url": turns[-1].get("trace_url") if turns else None}


@router.get("/datasets")
def datasets():
    out = []
    for m in sorted((ROOT / "evals" / "e2e" / "datasets").glob("*/manifest.json")):
        out.append(json.loads(m.read_text(encoding="utf-8")))
    return out


@router.get("/runs")
def list_runs(limit: int = Query(50, ge=1, le=200)):
    return store().list_runs(limit)


@router.get("/runs/{run_id}")
def get_run(run_id: str):
    run = store().get_run(run_id)
    if not run:
        raise HTTPException(404, "Không có lần chạy này")
    return run


@router.get("/runs/{run_id}/results")
def run_results(run_id: str, category: str | None = None, passed: bool | None = None):
    if not store().get_run(run_id):
        raise HTTPException(404, "Không có lần chạy này")
    return [_brief(r) for r in store().results(run_id, category=category, passed=passed)]


@router.get("/runs/{run_id}/results/{case_id}")
def run_case(run_id: str, case_id: str):
    r = store().result(run_id, case_id)
    if not r:
        raise HTTPException(404, "Không có kết quả case này")
    return r


@router.get("/compare")
def compare(a: str, b: str):
    from evals.e2e import metrics
    ra, rb = store().get_run(a), store().get_run(b)
    if not ra or not rb or not ra.get("summary") or not rb.get("summary"):
        raise HTTPException(404, "Cần hai lần chạy đã có kết quả")
    out = metrics.compare(ra["summary"], rb["summary"], store().results(a), store().results(b))
    out["run_a"] = {k: ra.get(k) for k in ("run_id", "label", "mode", "config", "created_at", "dataset_version")}
    out["run_b"] = {k: rb.get(k) for k in ("run_id", "label", "mode", "config", "created_at", "dataset_version")}
    out["by_category"] = {cat: {"a": ra["summary"]["by_category"].get(cat, {}).get("pass_rate"),
                                "b": rb["summary"]["by_category"].get(cat, {}).get("pass_rate")}
                          for cat in sorted(set(ra["summary"]["by_category"]) | set(rb["summary"]["by_category"]))}
    return out


class RunIn(BaseModel):
    mode: Literal["offline", "live"] = "offline"
    dataset: str = Field(default="v1", pattern=r"^[A-Za-z0-9_-]{1,20}$")
    sample: int | None = Field(default=None, ge=1, le=25, description="số case mỗi nhóm; bỏ trống = tất cả")
    categories: list[str] | None = None
    label: str | None = Field(default=None, max_length=80)
    judge: bool = True
    model: str | None = Field(default=None, pattern=r"^[A-Za-z0-9.\-]{1,60}$", description="model Gemini cho agent (so sánh model)")


@router.post("/runs", status_code=202, dependencies=[Depends(require_admin)])
def start_run(body: RunIn):
    """Chạy đánh giá ở tiến trình riêng. Live gọi Gemini thật (tốn quota): nên dùng sample nhỏ."""
    if not (ROOT / "evals" / "e2e" / "datasets" / body.dataset / "manifest.json").exists():
        raise HTTPException(404, f"Không có dataset {body.dataset}")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    cmd = [sys.executable, "-m", "evals.e2e.run", "--mode", body.mode, "--dataset", body.dataset, "--run-id", run_id]
    if body.sample:
        cmd += ["--sample", str(body.sample)]
    if body.categories:
        cmd += ["--categories", *[c for c in body.categories if c.replace("_", "").isalnum()]]
    if body.label:
        cmd += ["--label", body.label]
    if not body.judge:
        cmd.append("--no-judge")
    if body.model and body.mode == "live":
        cmd += ["--model", body.model]
    logs = ROOT / "evals" / "runs"
    logs.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)  # Windows: không nhận Ctrl+C của server
    with open(logs / f"{run_id}.log", "w", encoding="utf-8") as out:
        subprocess.Popen(cmd, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, creationflags=flags,
                         env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    return {"run_id": run_id, "status": "starting"}


@router.delete("/runs/{run_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_run(run_id: str):
    store().delete_run(run_id)
