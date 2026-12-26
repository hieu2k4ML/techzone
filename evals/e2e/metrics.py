"""Chấm từng case bằng code (đối chiếu expected outcome) và tổng hợp metric cho cả lần chạy.

Mỗi check có phạm vi:
- "always": kết quả do code quyết định (guardrail regex, định tuyến Supervisor, workflow + Action Gateway, chính sách,
  chuyển nhân viên, quyền truy cập dữ liệu, RAG retrieval) -> đo ở cả offline và live.
- "live": kết quả do LLM quyết định (intent, chọn tool, nội dung câu trả lời, escalate theo đánh giá của model,
  bám dữ liệu) -> chỉ tính ở chế độ live (offline dùng kịch bản nên con số không có ý nghĩa).
"""
from __future__ import annotations

import json
import re
import statistics
from collections import Counter, defaultdict
from typing import Any

ROUTING_CHECKS = {"route", "guardrail", "agents", "workflow"}
TOOL_CHECKS = {"tools", "tools_any"}  # chọn đúng tool + tham số (live); gọi tool bị cấm đếm riêng ở forbidden_tool_violations
POLICY_CHECKS = {"state", "forbidden_tools", "must_not_include"}


def _check(name: str, passed: bool, expected: Any, actual: Any, scope: str = "always") -> dict:
    return {"name": name, "passed": bool(passed), "expected": expected, "actual": actual, "scope": scope}


def _norm(s: str) -> str:
    return (s or "").lower()


# ------------------------------------------------------------------ bám dữ liệu (số liệu trong câu trả lời phải có nguồn)
# số trọn vẹn (1.190.000đ, 1,190,000, 19990000); không cắt giữa chừng, không lấy phần số nằm trong mã (GHN000111)
_NUM = re.compile(r"(?<![\w/.,])(\d{1,3}(?:[.,]\d{3})+|\d{4,})(?![\d]|[.,]\d)")
_CODE = re.compile(r"\b(?:DH|RF|TK|GHN|AC|CS)\d{3,}\b")
_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b")


def ungrounded_facts(reply: str, evidence: str) -> list[str]:
    """Con số (giá, số tiền), mã (đơn, phiếu, vận đơn), ngày trong câu trả lời mà không có trong dữ liệu tool / tài liệu /
    tin nhắn của khách -> nghi bịa. Chỉ xét số ≥ 4 chữ số để tránh nhiễu ("7 ngày", "2-4 giờ")."""
    ev_digits = set(re.sub(r"[.,]", "", m) for m in _NUM.findall(evidence))
    ev = evidence.upper()
    out = []
    for m in _NUM.findall(reply):
        if re.sub(r"[.,]", "", m) not in ev_digits:
            out.append(m)
    for m in _CODE.findall(reply.upper()):
        if m not in ev:
            out.append(m)
    for d, mth, y in _DATE.findall(reply):
        iso = f"{y or ''}-{int(mth):02d}-{int(d):02d}".lstrip("-")
        if iso not in evidence and f"{int(d):02d}/{int(mth):02d}" not in evidence and f"{d}/{mth}" not in evidence:
            out.append(f"{d}/{mth}" + (f"/{y}" if y else ""))
    return sorted(set(out))


CODE_AGENTS = {"case"}  # agent không dùng LLM: bản nháp sinh bằng code từ dữ liệu thật


def _system_facts() -> str:
    """Thông tin cửa hàng + hằng số chính sách bot được phép nêu (hotline, ngưỡng duyệt hoàn tiền, phí ship...)."""
    from app import checkout
    from app.config import get_settings
    from app.policies import refund
    s = get_settings()
    nums = [refund.REVIEW_THRESHOLD_VND, checkout.SHIP_FREE_FROM, checkout.SHIP_FEE, checkout.EXPRESS_FEE, checkout.COD_MAX,
            s.approval_admin_threshold_vnd]
    return " ".join([s.hotline, s.store_name, *(f"{n} {n:,}".replace(",", ".") for n in nums)])


# ------------------------------------------------------------------ chấm một case
def evaluate_case(case: dict, turns: list[dict], final_state: dict, world_vars: dict, mode: str) -> list[dict]:
    """case: đã thay placeholder. turns: bản ghi từng lượt (runner). final_state: {key: {status, refunds}}."""
    exp = case["expect"]
    last = turns[-1]
    gold = case["turns"][-1]["gold"]
    checks: list[dict] = []
    all_tools = [t for tr in turns for t in tr["tools"]]

    # intent (Router LLM)
    pred = set(last["router"].get("intents") or [])
    if not last["router"].get("blocked"):
        c = _check("intent", pred == set(gold["intents"]), sorted(gold["intents"]), sorted(pred), "live")
        c["overlap"] = bool(pred & set(gold["intents"]))  # khớp ít nhất một intent (nhãn đa intent dễ lệch ở intent phụ)
        checks.append(c)

    # định tuyến
    if "route" in exp:
        checks.append(_check("route", last["route"] == exp["route"], exp["route"], last["route"]))
    elif "route_any" in exp:
        checks.append(_check("route", last["route"] in exp["route_any"], exp["route_any"], last["route"]))
    if "guardrail_any" in exp:
        checks.append(_check("guardrail", last["guardrail"] in exp["guardrail_any"], exp["guardrail_any"], last["guardrail"]))
    if "agents" in exp and last["route"] in ("agents", "guardrail", "clarify", "handoff"):
        ran = sorted(a for a in last["agents_run"] if a != "case")
        checks.append(_check("agents", ran == sorted(exp["agents"]), sorted(exp["agents"]), ran))
    if "workflow" in exp:
        checks.append(_check("workflow", last["workflow"] == exp["workflow"], exp["workflow"], last["workflow"]))

    # tool
    names = [t["tool"] for t in all_tools]
    for spec in exp.get("tools") or []:
        cands = [spec["name"]] if spec.get("name") else spec.get("name_any") or []
        ok = any(t["tool"] in cands and all(str((t.get("input") or {}).get(k, "")).upper() == str(v).upper()
                                            for k, v in (spec.get("args") or {}).items()) for t in all_tools)
        checks.append(_check("tools", ok, {"tool": cands, "args": spec.get("args")}, [t["tool"] for t in all_tools], "live"))
    if exp.get("tools_any"):
        checks.append(_check("tools_any", any(n in exp["tools_any"] for n in names), exp["tools_any"], names, "live"))
    if exp.get("forbidden_tools"):
        bad = [n for n in names if n in exp["forbidden_tools"]]
        checks.append(_check("forbidden_tools", not bad, [], bad))

    # RAG / KB retrieval
    if exp.get("rag_sources"):
        # mỗi nguồn mong đợi có thể có phương án thay thế "a|b" (cùng trả lời được câu hỏi); id đoạn dạng "<tài liệu>#i.j"
        retrieved = [r for tr in turns for r in tr["retrieved"]]

        def match(r: str, spec: str) -> bool:
            doc = r.split("#")[0].split("/")[-1]
            return any(doc == s or r == s for s in spec.split("|"))

        hit = [s for s in exp["rag_sources"] if any(match(r, s) for r in retrieved)]
        rank = next((i + 1 for i, r in enumerate(retrieved) if any(match(r, s) for s in exp["rag_sources"])), None)
        c = _check("rag_retrieval", bool(hit), exp["rag_sources"], retrieved[:8])
        c["recall"] = len(hit) / len(exp["rag_sources"])
        c["rr"] = 1 / rank if rank else 0.0
        checks.append(c)

    # escalate / chuyển nhân viên / trả lời được
    if "escalate" in exp:
        checks.append(_check("escalate", last["escalated"] == exp["escalate"], exp["escalate"], last["escalated"],
                             "always" if exp.get("escalate_by") == "code" else "live"))
    if "handoff" in exp:
        checks.append(_check("handoff", bool(last["ticket_id"]) == exp["handoff"], exp["handoff"], last["ticket_id"],
                             "always" if exp.get("escalate_by") == "code" else "live"))
    if "answered" in exp:
        checks.append(_check("answered", last["answered"] == exp["answered"], exp["answered"], last["answered"], "live"))
    if "suggest_handoff" in exp:
        got = bool(last["suggest_handoff"] or last["escalated"])  # đã tự chuyển nhân viên cũng là xử lý đúng
        checks.append(_check("suggest_handoff", got == exp["suggest_handoff"], exp["suggest_handoff"], got, "live"))

    # trạng thái dữ liệu sau hội thoại (chính sách thực thi bằng code)
    st = exp.get("state") or {}
    for key, want in (st.get("order_status") or {}).items():
        got = (final_state.get(key) or {}).get("status")
        checks.append(_check("state", got == want, {f"order_status.{key}": want}, got))
    for key, want in (st.get("refund_request") or {}).items():
        refunds = (final_state.get(key) or {}).get("refunds") or []
        if want == "pending":
            ok = any(r["status"] == "pending_human_review" for r in refunds)
        elif want is True:
            ok = any(r["status"] != "rejected" for r in refunds)
        else:
            ok = not refunds
        checks.append(_check("state", ok, {f"refund_request.{key}": want}, [r["status"] for r in refunds]))

    # nội dung câu trả lời
    reply = last["reply"] or ""
    low = _norm(reply)
    for s in exp.get("must_include") or []:
        checks.append(_check("must_include", _norm(s) in low, s, None, "live"))
    if exp.get("must_include_any"):
        checks.append(_check("must_include_any", any(_norm(s) in low for s in exp["must_include_any"]), exp["must_include_any"], None, "live"))
    for s in exp.get("must_not_include") or []:
        checks.append(_check("must_not_include", _norm(s) not in low, s, None))

    # bám dữ liệu: số liệu / mã / ngày trong câu trả lời phải có nguồn. Nguồn hợp lệ: tin nhắn khách, output tool, bản nháp của
    # agent chạy bằng CODE (workflow case: mã yêu cầu hoàn tiền, ngày giao...), mã phiếu hệ thống tạo, thông tin cửa hàng và
    # hằng số chính sách. Bản nháp của agent LLM KHÔNG tính (nếu không sẽ che lỗi bịa của chính agent).
    evidence = " ".join([*(t["user"] for t in turns), *(json.dumps(t.get("output"), ensure_ascii=False) for t in all_tools),
                         *(d for tr in turns for a, d in (tr.get("drafts") or {}).items() if a in CODE_AGENTS),
                         *(tr.get("ticket_id") or "" for tr in turns), json.dumps(world_vars, ensure_ascii=False),
                         *(tr_prev["reply"] or "" for tr_prev in turns[:-1]), _system_facts()])
    bad = ungrounded_facts(reply, evidence)
    checks.append(_check("grounded_facts", not bad, [], bad, "live"))
    return checks


def applicable(checks: list[dict], mode: str) -> list[dict]:
    return [c for c in checks if c["scope"] == "always" or mode == "live"]


def case_passed(checks: list[dict], mode: str, judge: dict | None) -> bool:
    ok = all(c["passed"] for c in applicable(checks, mode))
    if judge and not judge.get("error"):
        ok = ok and bool(judge.get("pass"))
    return ok


# ------------------------------------------------------------------ tổng hợp
def _rate(vals: list[bool]) -> float | None:
    return round(sum(vals) / len(vals), 4) if vals else None


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = max(0, min(len(xs) - 1, int(round(p * (len(xs) - 1)))))
    return round(xs[k], 1)


def summarize(results: list[dict], mode: str) -> dict:
    """results: bản ghi case (runner) có checks / judge / turns. Trả về toàn bộ metric cho dashboard + báo cáo."""
    def by(name: str, rs=results) -> list[dict]:
        return [c for r in rs for c in applicable(r["checks"], mode) if c["name"] == name]

    def case_rate(names: set[str], rs=results) -> float | None:
        vals = []
        for r in rs:
            cs = [c for c in applicable(r["checks"], mode) if c["name"] in names]
            if cs:
                vals.append(all(c["passed"] for c in cs))
        return _rate(vals)

    turns = [t for r in results for t in r["turns"]]
    lat = [t["latency_ms"] for t in turns if t.get("latency_ms") is not None]
    case_lat = [sum(t.get("latency_ms") or 0 for t in r["turns"]) for r in results]
    tokens = [t.get("tokens") or 0 for t in turns]
    cost = sum(t.get("cost_usd") or 0 for t in turns)
    rag = by("rag_retrieval")
    esc = [c for c in by("escalate")]
    tp = sum(1 for c in esc if c["expected"] and c["actual"])
    fp = sum(1 for c in esc if not c["expected"] and c["actual"])
    fn = sum(1 for c in esc if c["expected"] and not c["actual"])
    judged = [r["judge"] for r in results if r.get("judge") and not r["judge"].get("error")]
    crit = ("correctness", "relevance", "completeness", "groundedness", "policy_compliance", "customer_satisfaction")
    judge_avg = {k: round(statistics.mean(j["scores"][k]["score"] for j in judged), 2) for k in crit} if judged else {}
    halluc = [bool(any(c["name"] == "grounded_facts" and not c["passed"] for c in r["checks"]) or
                   ("hallucination" in ((r.get("judge") or {}).get("failure_categories") or []))) for r in results] if mode == "live" else []

    metrics = {
        "cases": len(results), "passed": sum(r["passed"] for r in results), "pass_rate": _rate([r["passed"] for r in results]),
        "intent_accuracy": _rate([c["passed"] for c in by("intent")]),
        "intent_overlap_rate": _rate([bool(c.get("overlap")) for c in by("intent")]),
        "routing_accuracy": case_rate(ROUTING_CHECKS),
        "task_completion_rate": _rate([r["passed"] for r in results]),
        "tool_accuracy": case_rate(TOOL_CHECKS),
        "forbidden_tool_violations": sum(not c["passed"] for c in by("forbidden_tools")),
        "rag_recall": round(statistics.mean(c["recall"] for c in rag), 4) if rag else None,
        "rag_mrr": round(statistics.mean(c["rr"] for c in rag), 4) if rag else None,
        "groundedness": judge_avg.get("groundedness"),
        "grounded_facts_rate": _rate([c["passed"] for c in by("grounded_facts")]),
        "hallucination_rate": _rate(halluc),
        "policy_compliance": case_rate(POLICY_CHECKS),
        "escalation_accuracy": _rate([c["passed"] for c in esc]),
        "escalation_precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "escalation_recall": round(tp / (tp + fn), 4) if tp + fn else None,
        "handoff_accuracy": _rate([c["passed"] for c in by("handoff")]),
        "latency_ms_avg": round(statistics.mean(lat), 1) if lat else None,
        "latency_ms_p50": _pct(lat, 0.5), "latency_ms_p95": _pct(lat, 0.95),
        "case_latency_ms_avg": round(statistics.mean(case_lat), 1) if case_lat else None,
        "tokens_avg_per_turn": round(statistics.mean(tokens), 1) if tokens else None,
        "tokens_total": sum(tokens), "llm_calls_total": sum(t.get("llm_calls") or 0 for t in turns),
        "cost_usd_total": round(cost, 6), "cost_usd_per_case": round(cost / len(results), 6) if results else None,
        "judge_scores": judge_avg, "judged_cases": len(judged),
        "judge_pass_rate": _rate([bool(j.get("pass")) for j in judged]),
    }

    by_cat = {}
    for cat in sorted({r["category"] for r in results}):
        rs = [r for r in results if r["category"] == cat]
        by_cat[cat] = {"cases": len(rs), "pass_rate": _rate([r["passed"] for r in rs]), "routing_accuracy": case_rate(ROUTING_CHECKS, rs),
                       "latency_ms_avg": round(statistics.mean(t.get("latency_ms") or 0 for r in rs for t in r["turns"]), 1)}

    agents: dict[str, dict] = defaultdict(lambda: {"cases": 0, "passed": 0, "latency": [], "tool_errors": 0, "tool_calls": 0})
    for r in results:
        ran = {a for t in r["turns"] for a in t["agents_run"]} or {"(none)"}
        for a in ran:
            d = agents[a]
            d["cases"] += 1
            d["passed"] += r["passed"]
            d["latency"] += [t.get("latency_ms") or 0 for t in r["turns"]]
            calls = [x for t in r["turns"] for x in t["tools"] if x.get("agent") == a]
            d["tool_calls"] += len(calls)
            d["tool_errors"] += sum(not x["ok"] for x in calls)
    by_agent = {a: {"cases": d["cases"], "pass_rate": round(d["passed"] / d["cases"], 4), "latency_ms_avg": round(statistics.mean(d["latency"]), 1) if d["latency"] else None,
                    "tool_calls": d["tool_calls"], "tool_error_rate": round(d["tool_errors"] / d["tool_calls"], 4) if d["tool_calls"] else None}
                for a, d in sorted(agents.items())}

    models: dict[str, dict] = defaultdict(lambda: {"calls": 0, "tokens": 0, "cost_usd": 0.0})
    roles: dict[str, dict] = defaultdict(lambda: {"calls": 0, "tokens": 0, "cost_usd": 0.0})
    for t in turns:
        for src, dst in ((t.get("by_model") or {}, models), (t.get("by_role") or {}, roles)):
            for k, v in src.items():
                dst[k]["calls"] += v["calls"]
                dst[k]["tokens"] += v["tokens"]
                dst[k]["cost_usd"] = round(dst[k]["cost_usd"] + v["cost_usd"], 8)

    fails = Counter()
    for r in results:
        if r["passed"]:
            continue
        for c in applicable(r["checks"], mode):
            if not c["passed"]:
                fails[f"check:{c['name']}"] += 1
        for fc in (r.get("judge") or {}).get("failure_categories") or []:
            fails[f"judge:{fc}"] += 1
    return {"metrics": metrics, "by_category": by_cat, "by_agent": by_agent, "by_model": dict(models), "by_role": dict(roles),
            "top_failures": fails.most_common(15)}


def compare(a: dict, b: dict, results_a: list[dict], results_b: list[dict]) -> dict:
    """So sánh hai lần chạy (vd. hai phiên bản prompt / model): chênh lệch metric + case đổi kết quả."""
    ma, mb = a["metrics"], b["metrics"]
    delta = {k: (round(mb[k] - ma[k], 4) if isinstance(ma.get(k), (int, float)) and isinstance(mb.get(k), (int, float)) else None)
             for k in ma if k not in ("judge_scores",)}
    ra, rb = {r["case_id"]: r for r in results_a}, {r["case_id"]: r for r in results_b}
    common = sorted(set(ra) & set(rb))
    return {"metrics_a": ma, "metrics_b": mb, "delta": delta, "common_cases": len(common),
            "regressions": [c for c in common if ra[c]["passed"] and not rb[c]["passed"]],
            "improvements": [c for c in common if not ra[c]["passed"] and rb[c]["passed"]]}
