"""Tỷ lệ hoàn thành đúng yêu cầu theo nhóm nghiệp vụ + độ trễ / chi phí mỗi hội thoại lấy từ Langfuse.

    python -m evals.e2e.breakdown <run_id>            # in bảng markdown
    python -m evals.e2e.breakdown <run_id> --json     # in JSON

Nhóm: order (order_tracking + order_cancellation), product, tech support, refund, RAG (mọi case có expect.rag_sources,
bất kể nhóm gốc), và toàn bộ. "Hoàn thành đúng yêu cầu" = case pass (kiểm tra bằng code + LLM judge, như runner).

Độ trễ / chi phí: mỗi lượt đã lưu có turn_id -> trace_id Langfuse (hàm băm của turn_id), nên chỉ lấy đúng trace của các
lượt được chấm, bỏ qua trace của lần chạy bị ngắt giữa chừng. Một hội thoại = tổng latency / totalCost các trace của nó.
Chi phí là chi phí chatbot (router + agent + supervisor + RAG), không gồm LLM judge. Trace thiếu trên Langfuse thì dùng
số đo cục bộ của runner (latency_ms / cost_usd) và ghi số hội thoại phải dùng số cục bộ.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

GROUPS = {
    "order": lambda r, c: r["category"] in ("order_tracking", "order_cancellation"),
    "product": lambda r, c: r["category"] == "product_inquiry",
    "tech support": lambda r, c: r["category"] == "technical_support",
    "refund": lambda r, c: r["category"] == "refund_request",
    "RAG": lambda r, c: bool((c.get("expect") or {}).get("rag_sources")),
    "toàn bộ": lambda r, c: True,
}


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def langfuse_traces(since: str) -> dict[str, dict]:
    """trace_id -> {latency (giây), cost (USD)} cho các trace môi trường eval từ thời điểm `since`.

    Langfuse v4 (events_only) bỏ /api/public/traces, nên đọc /api/public/v2/observations: latency lấy ở observation gốc
    chat_turn, chi phí = tổng totalCost các GENERATION trong trace."""
    import httpx
    from app.config import get_settings
    s = get_settings()
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        raise SystemExit("Chưa cấu hình LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY")
    out: dict[str, dict] = {}
    with httpx.Client(base_url=s.langfuse_host.rstrip("/"), auth=(s.langfuse_public_key, s.langfuse_secret_key), timeout=120) as c:
        def each(params: dict):
            cursor = None
            while True:
                r = c.get("/api/public/v2/observations", params={**params, "environment": "eval", "fromStartTime": since,
                                                                 "limit": 1000, **({"cursor": cursor} if cursor else {})})
                r.raise_for_status()
                body = r.json()
                yield from body.get("data") or []
                cursor = (body.get("meta") or {}).get("cursor")
                if not cursor or not body.get("data"):
                    return
        for o in each({"name": "chat_turn", "isRootObservation": "true", "fields": "core,basic"}):
            out.setdefault(o["traceId"], {"latency": None, "cost": 0.0})["latency"] = o.get("latency")
        for o in each({"type": "GENERATION", "fields": "core,basic,usage"}):
            out.setdefault(o["traceId"], {"latency": None, "cost": 0.0})["cost"] += float(o.get("totalCost") or 0)
    return out


def conversation_stats(rec: dict, traces: dict[str, dict], trace_id_for) -> dict:
    lat, cost, source = 0.0, 0.0, "langfuse"
    for t in rec["turns"]:
        tr = traces.get(trace_id_for(t["turn_id"])) if t.get("turn_id") else None
        if tr and tr.get("latency") is not None:
            lat += float(tr["latency"]) * 1000
            cost += float(tr.get("cost") or 0)
        else:
            source = "local"
            lat += float(t.get("latency_ms") or 0)
            cost += float(t.get("cost_usd") or 0)
    return {"latency_ms": lat, "cost_usd": cost, "source": source}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(ROOT))
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--replace", nargs="*", default=[], metavar="RUN_ID",
                    help="lần chạy lại một số case: kết quả của chúng thay kết quả cùng case_id trong run chính")
    args = ap.parse_args()

    import os
    os.environ.setdefault("RAG_BUILD_INDEX", "false")
    from app.config import Settings
    from app.observability.tracing import trace_id_for
    from evals.e2e.run import load_dataset
    from evals.e2e.store import EvalStore

    store = EvalStore.connect(Settings().database_url)
    run = store.get_run(args.run_id) or sys.exit(f"Không có lần chạy {args.run_id}")
    cases = {c["id"]: c for c in load_dataset(run["dataset_version"])[0]}
    results = store.results(args.run_id)
    if args.replace:
        by_id = {r["case_id"]: r for r in results}
        for rid in args.replace:
            if not store.get_run(rid):
                sys.exit(f"Không có lần chạy {rid}")
            for r in store.results(rid):
                by_id[r["case_id"]] = r
        results = list(by_id.values())
    traces = langfuse_traces(str(run["created_at"]))
    stats = {r["case_id"]: conversation_stats(r, traces, trace_id_for) for r in results}

    rows = []
    for name, pred in GROUPS.items():
        total = [c for c in cases.values() if pred(c, c)]
        rs = [r for r in results if pred(r, cases.get(r["case_id"], {}))]
        lat = [stats[r["case_id"]]["latency_ms"] for r in rs]
        cost = [stats[r["case_id"]]["cost_usd"] for r in rs]
        passed = sum(1 for r in rs if r["passed"])
        rows.append({
            "group": name, "cases_in_dataset": len(total), "cases_run": len(rs), "passed": passed,
            "pass_rate": round(passed / len(rs), 4) if rs else None,
            "latency_ms_p50": round(pct(lat, 0.5)) if lat else None, "latency_ms_p95": round(pct(lat, 0.95)) if lat else None,
            "cost_usd_mean": round(statistics.mean(cost), 6) if cost else None,
            "cost_usd_p50": round(pct(cost, 0.5), 6) if cost else None,
            "cost_usd_p95": round(pct(cost, 0.95), 6) if cost else None,
            "local_fallback": sum(1 for r in rs if stats[r["case_id"]]["source"] == "local"),
        })
    if args.json:
        print(json.dumps({"run_id": args.run_id, "status": run["status"], "groups": rows}, ensure_ascii=False, indent=2))
        return
    print(f"Lần chạy {args.run_id} ({run['status']}), {len(results)}/{run['case_total']} case, {len(traces)} trace Langfuse"
          + (f", thay bằng kết quả chạy lại từ {', '.join(args.replace)}" if args.replace else "") + "\n")
    print("| Nhóm | Case chạy / dataset | Đúng yêu cầu | Tỷ lệ | Trễ p50 | Trễ p95 | Chi phí TB / hội thoại | Chi phí p95 |")
    print("|---|---|---|---|---|---|---|---|")
    def fmt(v, kind: str) -> str:
        if v is None:
            return "—"
        return {"pct": f"{v:.1%}", "s": f"{v / 1000:.1f}s", "usd": f"${v:.5f}"}[kind]

    for r in rows:
        print(f"| {r['group']} | {r['cases_run']}/{r['cases_in_dataset']} | {r['passed']} | {fmt(r['pass_rate'], 'pct')} | "
              f"{fmt(r['latency_ms_p50'], 's')} | {fmt(r['latency_ms_p95'], 's')} | "
              f"{fmt(r['cost_usd_mean'], 'usd')} | {fmt(r['cost_usd_p95'], 'usd')} |")
    fb = rows[-1]["local_fallback"]
    if fb:
        print(f"\n{fb} hội thoại thiếu trace Langfuse, dùng số đo cục bộ của runner.")


if __name__ == "__main__":
    main()
