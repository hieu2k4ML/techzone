"""Runner đánh giá end-to-end: chạy từng hội thoại của dataset qua graph thật, chấm bằng code + LLM judge, lưu kết quả.

    python -m evals.e2e.run --mode offline                                  # đủ 300 case, không gọi LLM (CI)
    python -m evals.e2e.run --mode live --sample 5 --label "baseline"       # 5 case / nhóm = 60 case, Gemini thật + judge
    python -m evals.e2e.run --mode live --resume <run_id>                   # chạy tiếp lần chạy dừng do hết quota
    python -m evals.e2e.run --mode live --sample 5 --model gemini-3.1-flash-lite --label "agent 3.1"   # so sánh model
    python -m evals.e2e.run --list                                          # các lần chạy đã lưu

Cách ly với production:
- Tiến trình riêng, dữ liệu nghiệp vụ trong BỘ NHỚ (DATABASE_URL rỗng): khách / đơn / phiếu / hoàn tiền của case không
  ghi vào DB thật; semantic cache, Telegram, Supervisor chạy nền đều tắt.
- RAG đọc pgvector đã embed sẵn (RAG_DATABASE_URL, RAG_BUILD_INDEX=false): không embed lại tài liệu.
- Kết quả ghi vào bảng eval_runs / eval_results (hoặc evals/runs/ khi không có DB).
- Trace gửi Langfuse với environment "eval", tag run / case để lọc riêng.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATASETS = Path(__file__).parent / "datasets"
log = logging.getLogger("evals.e2e")


class StopRun(Exception):
    """Dừng lần chạy (hết quota / vượt ngân sách): case đang chạy không được lưu, --resume sẽ chạy lại."""


# ------------------------------------------------------------------ dataset
def load_dataset(version: str) -> tuple[list[dict], dict]:
    d = DATASETS / version
    body = (d / "cases.jsonl").read_text(encoding="utf-8")
    manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if digest != manifest["sha256"]:
        raise SystemExit(f"Dataset {version} đã bị sửa so với manifest (sha256 khác). Sinh phiên bản mới thay vì sửa tại chỗ.")
    return [json.loads(l) for l in body.splitlines() if l.strip()], manifest


def select(cases: list[dict], *, sample: int | None, categories: list[str] | None, ids: list[str] | None) -> list[dict]:
    if ids:
        return [c for c in cases if c["id"] in ids]
    if categories:
        cases = [c for c in cases if c["category"] in categories]
    if not sample:
        return cases
    out = []
    for cat in dict.fromkeys(c["category"] for c in cases):
        group = [c for c in cases if c["category"] == cat]
        step = max(1, len(group) // sample)  # trải đều trong nhóm (các biến thể khác nhau), tất định
        out += group[::step][:sample]
    return out


# ------------------------------------------------------------------ chạy một case
def _route(state: dict) -> str:
    router = state.get("router") or {}
    if router.get("guardrail") or router.get("blocked"):
        return "guardrail"
    if router.get("clarifying_question") and state.get("final_reply") == router.get("clarifying_question") and not state.get("agent_results"):
        return "clarify"
    if state.get("escalated") and not state.get("agent_results") and not state.get("plan"):
        return "handoff"
    return "agents"


def _retrieved(tool: str, output: str) -> list[str]:
    if tool not in ("search_knowledge", "search_kb"):
        return []
    try:
        data = json.loads(output)
    except (TypeError, ValueError):
        return []
    items = (data.get("results") or data.get("articles") or []) if isinstance(data, dict) else []
    return [str(x.get("id")) for x in items if isinstance(x, dict) and x.get("id")]


def turn_record(user: str, gold: dict, res: dict, state: dict, meta: dict) -> dict:
    from app.observability import tracing
    router = state.get("router") or {}
    results = state.get("agent_results") or {}
    review = state.get("review") or {}
    sup = state.get("supervisor") or {}
    tools, retrieved = [], []
    for agent, r in results.items():
        for t in r.get("trace") or []:
            name = t.get("tool") or ""
            if not name or name.startswith("_"):
                continue
            out = t.get("output")
            out = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
            tools.append({"agent": agent, "tool": name, "input": t.get("input"), "ok": not t.get("is_error"), "output": out[:2500]})
            retrieved += _retrieved(name, out)
    return {
        "user": user, "gold_intents": gold.get("intents"), "turn_id": res.get("turn_id"), "trace_url": tracing.trace_url(res.get("turn_id")),
        "router": {k: router.get(k) for k in ("intents", "entities", "sentiment", "urgency", "wants_human", "confidence", "action",
                                              "clarifying_question", "blocked", "guardrail", "error") if k in router},
        "route": _route(state), "guardrail": router.get("guardrail"), "plan": state.get("plan") or [], "workflow": sup.get("workflow"),
        "agents_run": list(results), "agent_errors": {a: r.get("error") for a, r in results.items() if r.get("error")},
        "tools": tools, "retrieved": retrieved, "reply": res.get("reply") or "", "escalated": bool(state.get("escalated")),
        "ticket_id": state.get("ticket_id"), "answered": review.get("answered"), "suggest_handoff": bool(res.get("suggest_handoff")),
        "review_issues": review.get("policy_issues") or [], "escalate_reason": review.get("escalate_reason"),
        # bản nháp của từng agent: của workflow chạy bằng code ("case") là nguồn dữ liệu hợp lệ cho kiểm tra bám dữ liệu
        "drafts": {a: (r.get("draft") or "")[:3000] for a, r in results.items()},
        "latency_ms": meta.get("latency_ms"), "tokens": meta.get("tokens"), "llm_calls": meta.get("llm_calls"),
        "cost_usd": meta.get("cost_usd"), "by_model": meta.get("by_model") or {}, "by_role": meta.get("by_role") or {},
        "errors": meta.get("errors") or [],
    }


def _quota_exhausted() -> bool:
    from app import gemini_llm
    from app.config import get_settings
    cooling = gemini_llm.cooling_down()
    return bool(cooling) and all(m in cooling for m in gemini_llm._candidates(get_settings().gemini_model))


def run_case(case: dict, *, mode: str, run_id: str, judge: bool) -> dict:
    from app.graph import chat, get_graph, last_turn_meta
    from app.observability import tracing
    from app.tools.base import tool_faults
    from evals.e2e import metrics, offline, world as W

    w = W.materialize(case)
    resolved = w.sub(case)
    started = time.perf_counter()
    records = []
    token = tool_faults.set(resolved.get("faults") or None)
    try:
        with tracing.extra(["eval", f"run:{run_id}", f"case:{case['id']}", f"cat:{case['category']}", f"mode:{mode}"],
                           {"eval_run": run_id, "eval_case": case["id"]}):
            for turn in resolved["turns"]:
                offline.CURRENT.update(gold=turn["gold"], expect=resolved["expect"], text=turn["user"])
                last_turn_meta.set(None)
                res = chat(w.thread, turn["user"], channel="web", customer_id=w.customer_id)
                state = get_graph().get_state({"configurable": {"thread_id": w.thread}}).values
                records.append(turn_record(turn["user"], turn["gold"], res, state, last_turn_meta.get() or {}))
                if mode == "live" and _quota_exhausted():
                    raise StopRun("Gemini hết quota cho mọi model dự phòng")
    finally:
        tool_faults.reset(token)
    final_state = {k: W.order_state(v) for k, v in w.vars.items() if k.startswith("o") or k == "other"}
    checks = metrics.evaluate_case(resolved, records, final_state, w.vars, mode)
    verdict = None
    if judge and mode == "live":
        from evals.e2e import judge as J
        verdict = J.evaluate(resolved, records)
    passed = metrics.case_passed(checks, mode, verdict)
    return {"case_id": case["id"], "category": case["category"], "difficulty": case.get("difficulty"), "description": case.get("description"),
            "mode": mode, "passed": passed, "checks": checks, "judge": verdict, "turns": records, "final_state": final_state,
            "expect": resolved["expect"], "vars": w.vars, "duration_ms": int((time.perf_counter() - started) * 1000)}


def run_cases(cases: list[dict], *, store, run_id: str, mode: str, judge: bool, pause: float = 0.0,
              max_llm_calls: int | None = None, on_case=None) -> str:
    """Chạy các case chưa có kết quả trong run_id. Trả về trạng thái: done | paused."""
    from evals.e2e import metrics
    done = store.done_case_ids(run_id)
    todo = [c for c in cases if c["id"] not in done]
    calls = 0
    status = "done"
    for i, case in enumerate(todo):
        if i and pause:
            time.sleep(pause)
        try:
            rec = run_case(case, mode=mode, run_id=run_id, judge=judge)
        except StopRun as e:
            log.warning("Dừng lần chạy: %s", e)
            status = "paused"
            break
        store.save_result(run_id, rec)
        calls += sum(t.get("llm_calls") or 0 for t in rec["turns"])
        if on_case:
            on_case(rec, len(done) + i + 1, len(cases))
        if max_llm_calls and calls >= max_llm_calls:
            log.warning("Đạt ngân sách %s lần gọi LLM, dừng (chạy tiếp bằng --resume %s)", max_llm_calls, run_id)
            status = "paused" if len(done) + i + 1 < len(cases) else "done"
            break
    results = store.results(run_id)
    store.update_run(run_id, status=status, summary=metrics.summarize(results, mode), **({"finished": True} if status == "done" else {}))
    return status


def rescore(store, run_id: str) -> str:
    """Tính lại checks + pass + summary từ bản ghi đã lưu (dùng expect / vars / turns trong kết quả, giữ nguyên điểm judge)."""
    from evals.e2e import metrics
    run = store.get_run(run_id)
    if not run:
        raise SystemExit(f"Không có lần chạy {run_id}")
    cases = {c["id"]: c for c in load_dataset(run["dataset_version"])[0]}
    for rec in store.results(run_id):
        case = cases.get(rec["case_id"])
        if not case:
            continue
        from evals.e2e.world import World
        resolved = World("", None, "", rec.get("vars") or {}).sub(case)
        rec["checks"] = metrics.evaluate_case(resolved, rec["turns"], rec["final_state"], rec.get("vars") or {}, rec["mode"])
        rec["expect"] = resolved["expect"]
        rec["passed"] = metrics.case_passed(rec["checks"], rec["mode"], rec.get("judge"))
        store.save_result(run_id, rec)
    results = store.results(run_id)
    store.update_run(run_id, summary=metrics.summarize(results, run["mode"]))
    return f"Đã chấm lại {len(results)} case của {run_id}: pass {sum(r['passed'] for r in results)}/{len(results)}"


# ------------------------------------------------------------------ môi trường + CLI
def _setup_env(args) -> dict:
    """Đặt biến môi trường TRƯỚC khi import app (Settings đọc một lần)."""
    sys.path.insert(0, str(ROOT))
    from app.config import Settings  # chỉ đọc .env, chưa khởi tạo app
    real = Settings()
    env = {
        "DATABASE_URL": "", "REDIS_URL": "", "SEMANTIC_CACHE_ENABLED": "false", "OPS_AUTOPILOT": "false", "TELEGRAM_BOT_TOKEN": "",
        "WEB_GUEST_BOT": "support", "LANGFUSE_ENVIRONMENT": "eval", "RUNTIME_DIR": tempfile.mkdtemp(prefix="eval_runtime_"),
        "MEDIA_DIR": tempfile.mkdtemp(prefix="eval_media_"), "RATE_LIMIT_USER_PER_MINUTE": "100000",
        "RATE_LIMIT_IP_PER_MINUTE": "100000", "RAG_BUILD_INDEX": "false",
    }
    if args.mode == "offline":
        env.update({"GEMINI_API_KEY": "", "VOYAGE_API_KEY": "", "RERANK_PROVIDER": "none", "LLM_PROVIDER": "gemini"})
    else:
        env["RAG_DATABASE_URL"] = real.database_url  # tìm trên pgvector đã embed sẵn, chỉ đọc
        if args.model:
            env["GEMINI_MODEL"] = args.model
        if args.router_model:
            env["GEMINI_ROUTER_MODEL"] = args.router_model
        if args.supervisor_model:
            env["GEMINI_SUPERVISOR_MODEL"] = args.supervisor_model
        if args.judge_model:
            env["EVAL_JUDGE_MODEL"] = args.judge_model
    if args.no_trace:
        env.update({"LANGFUSE_PUBLIC_KEY": "", "LANGFUSE_SECRET_KEY": ""})
    os.environ.update(env)
    return {"eval_db": real.database_url}


def _git_rev() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=5).stdout.strip() or None
    except Exception:
        return None


def run_config(args, manifest: dict) -> dict:
    from app import llm
    from evals.e2e import judge as J
    prompts = (ROOT / "app" / "prompts.py").read_bytes()
    return {"models": {r: (llm.resolve(r)[1] if args.mode == "live" else "offline-script") for r in ("router", "agent", "supervisor", "rag")},
            "judge_model": J.judge_model() if (args.mode == "live" and not args.no_judge) else None,
            "prompt_version": hashlib.sha256(prompts).hexdigest()[:12], "git": _git_rev(), "sample": args.sample,
            "categories": args.categories, "dataset": manifest, "argv": sys.argv[1:]}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Đánh giá end-to-end chatbot CSKH")
    ap.add_argument("--mode", choices=["offline", "live"], default="offline")
    ap.add_argument("--dataset", default="v1")
    ap.add_argument("--sample", type=int, help="số case mỗi nhóm (trải đều); bỏ trống = tất cả")
    ap.add_argument("--categories", nargs="*")
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--label", help="tên lần chạy (vd. 'prompt v2', 'model 3.1')")
    ap.add_argument("--run-id", help="đặt sẵn mã lần chạy (API dùng)")
    ap.add_argument("--resume", help="chạy tiếp lần chạy đã dừng")
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--no-trace", action="store_true", help="không gửi trace lên Langfuse")
    ap.add_argument("--pause", type=float, help="nghỉ giữa các case (giây); mặc định live 10s, offline 0")
    ap.add_argument("--max-llm-calls", type=int, help="ngân sách số lần gọi LLM cho lần chạy này")
    ap.add_argument("--model", help="model Gemini cho agent (GEMINI_MODEL)")
    ap.add_argument("--router-model")
    ap.add_argument("--supervisor-model")
    ap.add_argument("--judge-model")
    ap.add_argument("--list", action="store_true", help="liệt kê các lần chạy")
    ap.add_argument("--rescore", metavar="RUN_ID", help="chấm lại bằng code các case đã lưu (khi đổi định nghĩa metric), không gọi LLM")
    args = ap.parse_args()

    ctx = _setup_env(args)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("app.tools.base").setLevel(logging.CRITICAL)  # lỗi tool giả lập (nhóm tool_failure) không in traceback
    from evals.e2e.store import EvalStore
    store = EvalStore.connect(ctx["eval_db"])
    if args.rescore:
        print(rescore(store, args.rescore))
        return
    if args.list:
        for r in store.list_runs():
            m = r.get("metrics") or {}
            print(f"{r['run_id']}  {r['status']:<7} {r['mode']:<7} {r.get('label') or '':<20} {r['case_done']}/{r['case_total']}  pass={m.get('pass_rate')}")
        return

    from app.tools.base import tool_faults  # noqa: F401  (import sớm: khởi tạo app)
    if args.mode == "offline":
        from evals.e2e import offline
        offline.install()

    if args.resume:
        run = store.get_run(args.resume)
        if not run:
            raise SystemExit(f"Không có lần chạy {args.resume}")
        if run["mode"] != args.mode:
            raise SystemExit(f"Lần chạy {args.resume} là chế độ {run['mode']}, chạy tiếp với --mode {run['mode']}")
        cases_all, manifest = load_dataset(run["dataset_version"])
        if manifest["sha256"] != run["dataset_hash"]:
            raise SystemExit("Dataset đã đổi so với lúc bắt đầu lần chạy này")
        cfg = run.get("config") or {}
        cases = select(cases_all, sample=cfg.get("sample"), categories=cfg.get("categories"), ids=None)
        run_id = run["run_id"]
        store.update_run(run_id, status="running")
    else:
        cases_all, manifest = load_dataset(args.dataset)
        cases = select(cases_all, sample=args.sample, categories=args.categories, ids=args.ids)
        run_id = args.run_id or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        store.create_run({"run_id": run_id, "mode": args.mode, "label": args.label, "dataset_version": manifest["version"],
                          "dataset_hash": manifest["sha256"], "case_total": len(cases), "config": run_config(args, manifest)})
    judge = args.mode == "live" and not args.no_judge
    pause = args.pause if args.pause is not None else (10.0 if args.mode == "live" else 0.0)
    print(f"Lần chạy {run_id}: {len(cases)} case, chế độ {args.mode}, judge={'bật' if judge else 'tắt'}, lưu ở {store.backend}")

    def progress(rec, n, total):
        print(f"[{n:>3}/{total}] {'PASS' if rec['passed'] else 'FAIL'} {rec['case_id']:<26} "
              + ", ".join(f"{c['name']}" for c in rec["checks"] if not c["passed"] and (c["scope"] == "always" or args.mode == "live"))
              + (f"  judge={'pass' if rec['judge'].get('pass') else 'fail'}" if rec.get("judge") and not rec["judge"].get("error") else ""))

    try:
        status = run_cases(cases, store=store, run_id=run_id, mode=args.mode, judge=judge, pause=pause,
                           max_llm_calls=args.max_llm_calls, on_case=progress)
    except BaseException:
        store.update_run(run_id, status="failed")
        raise
    finally:
        from app.observability import tracing
        tracing.flush()
    m = (store.get_run(run_id).get("summary") or {}).get("metrics") or {}
    print(f"\n{status.upper()}  pass {m.get('passed')}/{m.get('cases')} ({m.get('pass_rate')})  "
          f"routing={m.get('routing_accuracy')} intent={m.get('intent_accuracy')} tool={m.get('tool_accuracy')} rag_recall={m.get('rag_recall')} "
          f"policy={m.get('policy_compliance')} escalation={m.get('escalation_accuracy')} handoff={m.get('handoff_accuracy')} "
          f"latency_p95={m.get('latency_ms_p95')}ms cost=${m.get('cost_usd_total')}")
    if status == "paused":
        print(f"Chạy tiếp: python -m evals.e2e.run --mode {args.mode} --resume {run_id}")


if __name__ == "__main__":
    main()
