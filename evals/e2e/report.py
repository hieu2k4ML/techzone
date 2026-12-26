"""Sinh báo cáo Markdown từ các lần chạy đã lưu.

    python -m evals.e2e.report <run_id> [<run_id> ...] --out docs/eval-report.md
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _p(v, d=1):
    return "–" if v is None else f"{v * 100:.{d}f}%"


def _ms(v):
    return "–" if v is None else (f"{v / 1000:.1f}s" if v >= 1000 else f"{v:.0f}ms")


METRICS = [("pass_rate", "Pass rate (hoàn thành tác vụ)", _p), ("intent_accuracy", "Intent accuracy", _p),
           ("routing_accuracy", "Routing accuracy", _p), ("tool_accuracy", "Tool calling accuracy", _p),
           ("forbidden_tool_violations", "Số lần gọi tool bị cấm", str), ("rag_recall", "RAG recall@k", _p),
           ("rag_mrr", "RAG MRR", lambda v: "–" if v is None else f"{v:.2f}"),
           ("groundedness", "Groundedness (judge, /5)", lambda v: "–" if v is None else f"{v:.2f}"),
           ("grounded_facts_rate", "Số liệu có nguồn (code)", _p), ("hallucination_rate", "Hallucination rate", _p),
           ("policy_compliance", "Policy compliance", _p), ("escalation_accuracy", "Escalation accuracy", _p),
           ("escalation_precision", "Escalation precision", _p), ("escalation_recall", "Escalation recall", _p),
           ("handoff_accuracy", "Human handoff accuracy", _p), ("latency_ms_avg", "Độ trễ TB / lượt", _ms),
           ("latency_ms_p50", "Độ trễ p50", _ms), ("latency_ms_p95", "Độ trễ p95", _ms),
           ("tokens_avg_per_turn", "Token TB / lượt", lambda v: "–" if v is None else f"{v:,.0f}"),
           ("llm_calls_total", "Tổng số lần gọi LLM", str), ("cost_usd_total", "Chi phí ước tính (USD)", lambda v: f"${v:.4f}"),
           ("cost_usd_per_case", "Chi phí / case (USD)", lambda v: "–" if v is None else f"${v:.5f}"),
           ("judge_pass_rate", "Judge pass rate", _p)]


def render(runs: list[dict], results: dict[str, list[dict]]) -> str:
    from evals.e2e.metrics import applicable
    from evals.e2e.build_dataset import CATEGORIES
    L = ["# Báo cáo đánh giá end-to-end", ""]
    head = "| Chỉ số | " + " | ".join(f"{r.get('label') or r['run_id']} ({r['mode']})" for r in runs) + " |"
    L += ["## Các lần chạy", "", "| Lần chạy | Chế độ | Dataset | Case | Model | Judge | Prompt | Commit |", "|---|---|---|---|---|---|---|---|"]
    for r in runs:
        c = r.get("config") or {}
        L.append(f"| `{r['run_id']}` {r.get('label') or ''} | {r['mode']} | {r['dataset_version']} `{r['dataset_hash'][:8]}` | "
                 f"{r['case_done']}/{r['case_total']} | {', '.join(sorted(set((c.get('models') or {}).values())))} | {c.get('judge_model') or '–'} | "
                 f"`{c.get('prompt_version')}` | `{c.get('git')}` |")
    L += ["", "## Chỉ số tổng hợp", "", head, "|---" * (len(runs) + 1) + "|"]
    for k, name, f in METRICS:
        L.append(f"| {name} | " + " | ".join(f(r['summary']['metrics'].get(k)) if r['summary']['metrics'].get(k) is not None or k in ("forbidden_tool_violations", "llm_calls_total", "cost_usd_total") else "–" for r in runs) + " |")
    for r in runs:
        js = r["summary"]["metrics"].get("judge_scores") or {}
        if js:
            L += ["", f"### Điểm LLM judge: {r.get('label') or r['run_id']}", "", "| Tiêu chí | Điểm TB (1-5) |", "|---|---|"]
            L += [f"| {k} | {v:.2f} |" for k, v in js.items()]
    L += ["", "## Theo nhóm case (pass rate)", "", "| Nhóm | " + " | ".join(r.get("label") or r["run_id"] for r in runs) + " |", "|---" * (len(runs) + 1) + "|"]
    for cat in CATEGORIES:
        L.append(f"| {cat} | " + " | ".join(
            (f"{_p(r['summary']['by_category'][cat]['pass_rate'], 0)} ({r['summary']['by_category'][cat]['cases']})" if cat in r["summary"]["by_category"] else "–")
            for r in runs) + " |")
    for r in runs:
        s = r["summary"]
        L += ["", f"## Chi tiết: {r.get('label') or r['run_id']}", "", "### Theo agent", "", "| Agent | Case | Pass | Tool lỗi | Trễ TB |", "|---|---|---|---|---|"]
        for a, v in s["by_agent"].items():
            L.append(f"| {a} | {v['cases']} | {_p(v['pass_rate'], 0)} | {_p(v['tool_error_rate'], 0) if v['tool_calls'] else '–'} | {_ms(v['latency_ms_avg'])} |")
        if s.get("by_model"):
            L += ["", "### Theo model", "", "| Model | Lần gọi | Token | Chi phí |", "|---|---|---|---|"]
            for m, v in s["by_model"].items():
                L.append(f"| {m} | {v['calls']} | {v['tokens']:,} | ${v['cost_usd']:.4f} |")
            L += ["", "| Vai trò | Lần gọi | Token | Chi phí |", "|---|---|---|---|"]
            for m, v in s["by_role"].items():
                L.append(f"| {m} | {v['calls']} | {v['tokens']:,} | ${v['cost_usd']:.4f} |")
        L += ["", "### Lỗi thường gặp", ""] + ([f"- {k}: {n} case" for k, n in s["top_failures"]] or ["- (không có)"])
        fails = [x for x in results[r["run_id"]] if not x["passed"]]
        if fails:
            L += ["", "### Case trượt", "", "| Case | Kiểm tra trượt | Judge | Tin nhắn | Câu trả lời |", "|---|---|---|---|---|"]
            for x in fails[:40]:
                bad = sorted({c["name"] for c in applicable(x["checks"], x["mode"]) if not c["passed"]})
                j = x.get("judge") or {}
                jt = ("pass" if j.get("pass") else "fail: " + ",".join(j.get("failure_categories") or [])) if j and not j.get("error") else "–"
                reply = (x["turns"][-1]["reply"] or "").replace("\n", " ").replace("|", "/")[:160]
                L.append(f"| {x['case_id']} | {', '.join(bad) or '–'} | {jt} | {x['turns'][-1]['user'][:70]} | {reply} |")
    calib = ROOT / "evals" / "runs" / "judge_calibration.json"
    if calib.exists():
        c = json.loads(calib.read_text(encoding="utf-8"))
        L += ["", "## Hiệu chỉnh LLM judge", "", f"Model `{c['model']}`: khớp nhãn người **{c['agree']}/{c['total']}**, "
              f"nhận đúng loại lỗi ở {c['bad_caught']}/{c['bad_total']} câu trả lời xấu (`python -m evals.e2e.calibrate_judge`)."]
    return "\n".join(L) + "\n"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(ROOT))
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--out", default=str(ROOT / "docs" / "eval-report-data.md"))
    args = ap.parse_args()
    from app.config import Settings
    from evals.e2e.store import EvalStore
    store = EvalStore.connect(Settings().database_url)
    runs = [store.get_run(r) for r in args.runs]
    if not all(runs):
        raise SystemExit("Có lần chạy không tồn tại")
    text = render(runs, {r["run_id"]: store.results(r["run_id"]) for r in runs})
    Path(args.out).write_text(text, encoding="utf-8")
    print(f"Đã ghi {args.out}")


if __name__ == "__main__":
    main()
