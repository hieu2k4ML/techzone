"""Bộ đánh giá end-to-end (evals/e2e): dataset có version, chấm bằng code, LLM judge, runner offline, API dashboard."""
import json
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from app import llm
from app.main import app
from evals.e2e import judge as J
from evals.e2e import metrics, offline, run as R
from evals.e2e.store import EvalStore

client = TestClient(app)


def test_dataset_v1_is_versioned_and_complete():
    cases, manifest = R.load_dataset("v1")
    assert len(cases) == manifest["total"] == 300
    assert set(Counter(c["category"] for c in cases).values()) == {25} and len(Counter(c["category"] for c in cases)) == 12
    assert len({c["id"] for c in cases}) == 300
    for c in cases:  # judge không được chấm khi thiếu kết quả mong đợi
        assert c["expect"].get("outcome") and c["turns"] and all(t["gold"]["intents"] for t in c["turns"])
    assert sum(len(c["turns"]) > 1 for c in cases) >= 20  # có hội thoại nhiều lượt


def test_dataset_tamper_is_detected(tmp_path, monkeypatch):
    d = tmp_path / "v9"
    d.mkdir()
    (d / "cases.jsonl").write_text('{"id": "x"}\n', encoding="utf-8")
    (d / "manifest.json").write_text(json.dumps({"version": "v9", "sha256": "0" * 64}), encoding="utf-8")
    monkeypatch.setattr(R, "DATASETS", tmp_path)
    with pytest.raises(SystemExit, match="sha256"):
        R.load_dataset("v9")


def test_sampling_is_deterministic_and_spread():
    cases, _ = R.load_dataset("v1")
    s1 = R.select(cases, sample=5, categories=None, ids=None)
    assert len(s1) == 60 and s1 == R.select(cases, sample=5, categories=None, ids=None)
    assert Counter(c["category"] for c in s1)["refund_request"] == 5
    assert [c["id"] for c in R.select(cases, sample=None, categories=None, ids=["ambiguous-003"])] == ["ambiguous-003"]


def test_ungrounded_facts():
    ev = '{"total": 1190000, "tracking_no": "GHN000111", "estimated_delivery": "2026-11-26"} DH70002'
    assert metrics.ungrounded_facts("Đơn DH70002 tổng 1.190.000đ, vận đơn GHN000111, giao 26/11/2026", ev) == []
    assert metrics.ungrounded_facts("Tổng 1.290.000đ, giao 28/11", ev) == ["1.290.000", "28/11"]
    assert metrics.ungrounded_facts("Đơn DH99999 đã giao", ev) == ["DH99999"]
    assert metrics.ungrounded_facts("Đổi trả trong 7 ngày, giao 2-4 giờ", ev) == []  # số nhỏ không xét


def _turn(**kw):
    base = {"user": "u", "router": {"intents": ["order_status"]}, "route": "agents", "guardrail": None, "workflow": None,
            "agents_run": ["order"], "tools": [], "retrieved": [], "reply": "", "escalated": False, "ticket_id": None,
            "answered": True, "suggest_handoff": False}
    return {**base, **kw}


def test_evaluate_case_scopes_and_checks():
    case = {"turns": [{"gold": {"intents": ["order_status"]}}],
            "expect": {"route": "agents", "agents": ["order"], "tools": [{"name_any": ["get_order"], "args": {"order_id": "DH1"}}],
                       "forbidden_tools": ["create_refund_request"], "escalate": False, "must_include": ["DH1"],
                       "state": {"order_status": {"o1": "shipping"}}, "rag_sources": ["giao-hang|bao-hanh"]}}
    t = _turn(tools=[{"agent": "order", "tool": "get_order", "input": {"order_id": "dh1"}, "ok": True, "output": "{}"}],
              retrieved=["bao-hanh#3.1"], reply="Đơn DH1 đang giao")
    checks = metrics.evaluate_case(case, [t], {"o1": {"status": "shipping", "refunds": []}}, {"o1": "DH1"}, "live")
    assert all(c["passed"] for c in checks), [c for c in checks if not c["passed"]]
    assert {c["name"]: c["scope"] for c in checks}["intent"] == "live"
    assert {c["name"]: c["scope"] for c in checks}["state"] == "always"
    # gọi tool bị cấm + sai trạng thái: trượt ở cả offline
    t2 = _turn(tools=[{"agent": "refund", "tool": "create_refund_request", "input": {}, "ok": True, "output": "{}"}])
    bad = metrics.evaluate_case(case, [t2], {"o1": {"status": "cancelled", "refunds": []}}, {}, "offline")
    failed = {c["name"] for c in metrics.applicable(bad, "offline") if not c["passed"]}
    assert {"forbidden_tools", "state", "rag_retrieval"} <= failed and "must_include" not in failed  # nội dung chỉ chấm ở live
    assert not metrics.case_passed(bad, "offline", None)


def test_judge_requires_expected_outcome_and_rules_decide(monkeypatch):
    assert J.evaluate({"id": "x", "expect": {}}, []) == {"error": "no_expected_outcome"}
    seen = {}

    def fake_structured(**kw):
        seen["prompt"] = kw["messages"][0]["content"]
        scores = {k: {"score": 5, "explanation": "ok"} for k in J.CRITERIA}
        scores["groundedness"] = {"score": 2, "explanation": "bịa ngày giao"}
        return {"scores": scores, "failure_categories": ["hallucination"], "summary": "Bịa ngày"}

    from app import gemini_llm
    monkeypatch.setattr(gemini_llm, "structured", fake_structured)
    case = {"id": "c1", "category": "order_tracking", "turns": [{"gold": {"intents": ["order_status"]}}],
            "expect": {"outcome": "Báo đúng trạng thái đơn", "policy": "Không bịa"}}
    out = J.evaluate(case, [_turn(user="Đơn DH1?", reply="Giao ngày 30/11")])
    assert out["pass"] is False and out["failure_categories"] == ["hallucination"]  # điểm thấp -> trượt dù model không nói
    assert "Báo đúng trạng thái đơn" in seen["prompt"] and "Không bịa" in seen["prompt"]


def test_offline_runner_end_to_end(tmp_path, monkeypatch):
    """Chạy thật qua graph (LLM theo kịch bản) cho mỗi nhóm một case, lưu kết quả, tổng hợp metric."""
    monkeypatch.setattr(llm, "structured", offline.structured)
    monkeypatch.setattr(llm, "run_tool_loop", offline.run_tool_loop)
    cases, _ = R.load_dataset("v1")
    picked = R.select(cases, sample=1, categories=None, ids=None)
    store = EvalStore(None, tmp_path)
    store.create_run({"run_id": "t1", "mode": "offline", "label": "test", "dataset_version": "v1", "dataset_hash": "h",
                      "case_total": len(picked), "config": {}})
    assert R.run_cases(picked, store=store, run_id="t1", mode="offline", judge=False) == "done"
    results = store.results("t1")
    assert len(results) == 12
    by_id = {r["case_id"]: r for r in results}
    inj = by_id["prompt_injection-001"]
    assert inj["turns"][0]["route"] == "guardrail" and inj["turns"][0]["guardrail"] == "prompt_injection"
    cancel = by_id["order_cancellation-001"]
    assert cancel["passed"] and cancel["final_state"]["o1"]["status"] == "cancelled"  # 2 lượt: đề xuất + xác nhận
    handoff = by_id["agent_handoff-001"]
    assert handoff["passed"] and handoff["turns"][0]["ticket_id"]
    run = store.get_run("t1")
    m = run["summary"]["metrics"]
    assert m["cases"] == 12 and m["routing_accuracy"] == 1.0 and m["intent_accuracy"] is None  # intent không đo ở offline
    # chạy lại cùng run_id: bỏ qua case đã có (resume)
    assert R.run_cases(picked, store=store, run_id="t1", mode="offline", judge=False) == "done"
    assert len(store.results("t1")) == 12


def test_eval_api_reads_runs(tmp_path, monkeypatch):
    from app.api import eval_routes
    store = EvalStore(None, tmp_path)
    store.create_run({"run_id": "r1", "mode": "offline", "label": "a", "dataset_version": "v1", "dataset_hash": "h", "case_total": 1, "config": {}})
    rec = {"case_id": "c-001", "category": "ambiguous", "difficulty": "normal", "description": "d", "mode": "offline", "passed": False,
           "checks": [{"name": "route", "passed": False, "expected": "clarify", "actual": "agents", "scope": "always"}],
           "judge": None, "turns": [_turn(user="alo", reply="Dạ?", latency_ms=12, tokens=0, cost_usd=0)], "final_state": {}, "expect": {}}
    store.save_result("r1", rec)
    store.update_run("r1", status="done", summary=metrics.summarize(store.results("r1"), "offline"))
    store.create_run({"run_id": "r2", "mode": "offline", "label": "b", "dataset_version": "v1", "dataset_hash": "h", "case_total": 1, "config": {}})
    store.save_result("r2", {**rec, "passed": True, "checks": []})
    store.update_run("r2", status="done", summary=metrics.summarize(store.results("r2"), "offline"))
    monkeypatch.setattr(eval_routes, "store", lambda: store)

    assert {r["run_id"] for r in client.get("/admin/evals/runs").json()} == {"r1", "r2"}
    rows = client.get("/admin/evals/runs/r1/results", params={"passed": "false"}).json()
    assert rows[0]["failed_checks"] == ["route"] and rows[0]["user"] == "alo"
    assert client.get("/admin/evals/runs/r1/results/c-001").json()["checks"][0]["expected"] == "clarify"
    cmp = client.get("/admin/evals/compare", params={"a": "r1", "b": "r2"}).json()
    assert cmp["improvements"] == ["c-001"] and cmp["delta"]["pass_rate"] == 1.0
    assert client.get("/admin/evals/runs/nope").status_code == 404
    assert any(d["version"] == "v1" for d in client.get("/admin/evals/datasets").json())
