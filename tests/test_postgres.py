"""Test lưu hội thoại vào PostgreSQL thật. Chỉ chạy khi đặt TEST_DATABASE_URL, ví dụ:
    set TEST_DATABASE_URL=postgresql://support:support@localhost:5432/support
"""
import os
import uuid

import pytest

from app import llm
from app.graph import build_graph, chat

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="Chưa đặt TEST_DATABASE_URL")


@pytest.fixture
def fake_llm(monkeypatch):
    def structured(*, system, **kw):
        if "ROUTER" in system:
            return {"intents": ["order_status"], "entities": {"order_id": "DH20002", "phone": None, "product_query": None, "issue_description": None},
                    "sentiment": "neutral", "urgency": "normal", "wants_human": False, "confidence": 0.9, "clarifying_question": None}
        return {"reply": "Đơn DH20002 đang giao", "escalate": False, "escalate_reason": None, "policy_issues": []}
    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("draft", []))


def test_conversation_survives_restart(fake_llm, monkeypatch):
    from app import graph as graph_mod
    from app.persistence import connect_postgres

    p1 = connect_postgres(URL)
    monkeypatch.setattr(graph_mod, "get_persistence", lambda: p1)
    user = f"test_{uuid.uuid4().hex[:8]}"
    chat(user, "Đơn của tôi tới đâu rồi?", graph=build_graph(p1.checkpointer), channel="telegram")
    p1.close()

    # "Khởi động lại": pool mới, graph mới
    p2 = connect_postgres(URL)
    monkeypatch.setattr(graph_mod, "get_persistence", lambda: p2)
    g2 = build_graph(p2.checkpointer)
    state = g2.get_state({"configurable": {"thread_id": user}}).values
    assert [m["role"] for m in state["messages"]] == ["user", "assistant"]

    chat(user, "Cảm ơn", graph=g2, channel="telegram")
    row = p2.conversations.get(user)
    assert row["channel"] == "telegram" and row["message_count"] == 4 and row["last_role"] == "assistant"
    assert any(r["user_id"] == user for r in p2.conversations.list())
    with p2.pool.connection() as conn:
        conn.execute("DELETE FROM conversations WHERE user_id = %s", (user,))
        conn.execute("DELETE FROM turns WHERE user_id = %s", (user,))
    p2.checkpointer.delete_thread(user)
    p2.close()


def test_tickets_and_refunds_in_postgres():
    from app.persistence import connect_postgres

    p = connect_postgres(URL)
    t1 = p.tickets.add({"type": "tech_support", "status": "open", "customer_id": "C001", "created_at": "2026-11-24T09:00:00"})
    t2 = p.tickets.add({"type": "human_handoff", "status": "open", "customer_id": "C001", "created_at": "2026-11-24T09:00:01"})
    assert t1["ticket_id"] != t2["ticket_id"] and t1["ticket_id"].startswith("TK")
    assert p.tickets.update(t1["ticket_id"], {"status": "resolved"})["status"] == "resolved"
    assert p.tickets.get(t1["ticket_id"])["type"] == "tech_support"

    r = p.refunds.add({"order_id": "DH20001", "status": "pending_human_review", "amount": 5_990_000, "created_at": "2026-11-24T09:00:00"})
    rid = r["request_id"]
    assert p.refunds.update(rid, {"status": "rejected", "staff_note": "x"}, expect_status="pending_human_review")["staff_note"] == "x"
    assert p.refunds.update(rid, {"status": "approved_pending_return"}, expect_status="pending_human_review") is None
    assert any(x["request_id"] == rid for x in p.refunds.list())
    assert p.refunds.count_by_status().get("rejected", 0) >= 1

    with p.pool.connection() as conn:
        conn.execute("DELETE FROM tickets WHERE ticket_id = ANY(%s)", ([t1["ticket_id"], t2["ticket_id"]],))
        conn.execute("DELETE FROM refund_requests WHERE request_id = %s", (rid,))
    p.close()


def test_staff_analytics_and_takeover_in_postgres():
    from datetime import datetime, timedelta, timezone

    from app.analytics import new_turn_id
    from app.auth import LoginRefused, authenticate, hash_password
    from app.persistence import connect_postgres

    p = connect_postgres(URL)
    # Dọn tài khoản test còn sót từ lần chạy trước bị lỗi giữa chừng (DB dev dùng chung)
    with p.pool.connection() as conn:
        conn.execute(r"DELETE FROM staff WHERE username LIKE 'test\_%'")
    uname = f"test_{uuid.uuid4().hex[:8]}"
    p.staff.create(uname, "Test", "agent", hash_password("matkhau123"))
    try:
        p.staff.create(uname, "Dup", "agent", hash_password("x" * 8))
        raise AssertionError("phải báo trùng")
    except ValueError:
        pass
    assert authenticate(p.staff, uname, "matkhau123")["role"] == "agent"
    assert p.staff.update(uname, {"active": False})["active"] is False
    try:
        authenticate(p.staff, uname, "matkhau123")
        raise AssertionError("tài khoản khoá phải bị từ chối")
    except LoginRefused:
        pass
    pend = f"{uname}_p"
    assert p.staff.create(pend, "Chờ", "agent", hash_password("matkhau123"), True)["pending"] is True
    assert p.staff.delete_pending(pend) and not p.staff.delete_pending(uname)  # chỉ xoá được tài khoản chờ duyệt

    user = f"web_test_00000{uuid.uuid4().hex[:8]}"
    tid = new_turn_id()
    p.analytics.record_turn({"turn_id": tid, "user_id": user, "channel": "web", "intents": ["refund"], "agents": ["order", "refund"],
                             "escalated": True, "ticket_id": "TK1", "latency_ms": 1234, "failed": False})
    assert p.analytics.get_turn(tid)["agents"] == ["order", "refund"]
    p.analytics.record_feedback(tid, user, "down", "chậm")
    assert p.analytics.record_feedback(tid, user, "up", None)["comment"] == "chậm"  # bấm lại giữ bình luận cũ
    since = datetime.now(timezone.utc) - timedelta(minutes=5)
    assert any(t["turn_id"] == tid for t in p.analytics.turns_since(since))
    assert any(f["turn_id"] == tid and f["rating"] == "up" for f in p.analytics.feedback_since(since))

    p.conversations.touch(user, channel="web", customer_id=None, last_message="x", last_role="user", message_count=1)
    assert p.conversations.get(user)["mode"] == "bot"
    assert p.conversations.set_mode(user, "staff", uname)["assigned_to"] == uname
    assert p.conversations.set_mode("khong_ton_tai", "staff", uname) is None

    with p.pool.connection() as conn:
        conn.execute("DELETE FROM staff WHERE username = %s", (uname,))
        conn.execute("DELETE FROM turns WHERE turn_id = %s", (tid,))
        conn.execute("DELETE FROM feedback WHERE turn_id = %s", (tid,))
        conn.execute("DELETE FROM conversations WHERE user_id = %s", (user,))
    p.close()


def test_pgvector_store():
    from app.persistence import connect_postgres
    from app.rag.retriever import Chunk, PgVectorStore

    p = connect_postgres(URL)
    store = PgVectorStore(p.pool, 1536)
    tag = f"test-model-{uuid.uuid4().hex[:6]}"
    a = Chunk("test/a", "policy", "Test > A", "bảo hành 12 tháng", {"doc": "test"})
    b = Chunk("test/b", "troubleshooting", "Test > B", "pin hao nhanh", {"products": ["phone"]})
    va, vb = [1.0] + [0.0] * 1535, [0.0, 1.0] + [0.0] * 1534
    try:
        store.upsert(tag, [(a, va), (b, vb)])
        assert store.existing(tag) == {"test/a": a.hash, "test/b": b.hash} and store.count(tag) == 2
        hits = store.search(tag, [0.9, 0.1] + [0.0] * 1534, 5, None, None)
        assert hits[0][0] == "test/a" and hits[0][1] > hits[1][1]
        assert [h[0] for h in store.search(tag, va, 5, "troubleshooting", None)] == ["test/b"]
        assert store.search(tag, vb, 5, "troubleshooting", "laptop") == []   # lọc theo sản phẩm trong SQL
    finally:
        with p.pool.connection() as conn:
            conn.execute("DELETE FROM rag_chunks WHERE model = %s", (tag,))
        p.close()


def test_workflow_tables_and_turn_columns_in_postgres():
    """Kho của Action Gateway / ca / cảnh báo / lỗ hổng / nhật ký Supervisor và các cột mới của bảng turns trên PostgreSQL thật."""
    from datetime import datetime, timedelta, timezone

    from app.persistence import connect_postgres

    p = connect_postgres(URL)
    try:
        a = p.actions.add({"action": "order.cancel", "status": "pending_approval", "created_at": "2026-11-24T09:00:00",
                           "history": [{"event": "requested"}], "links": {"case_id": "CS-test"}})
        assert a["action_id"].startswith("AR")
        assert p.actions.update(a["action_id"], {"status": "executing"}, expect_status="pending_approval")["status"] == "executing"
        assert p.actions.update(a["action_id"], {"status": "x"}, expect_status="pending_approval") is None  # người khác đã duyệt
        for repo, prefix in ((p.cases, "CS"), (p.alerts, "PA"), (p.gaps, "KG"), (p.ops_runs, "OP")):
            row = repo.add({"status": "open", "created_at": "2026-11-24T09:00:00", "title": "test"})
            assert row[repo.id_field].startswith(prefix) and repo.get(row[repo.id_field])["title"] == "test"
        tid = f"pgturn_{uuid.uuid4().hex[:8]}"
        p.analytics.record_turn({"turn_id": tid, "user_id": "pg_test", "channel": "web", "intents": ["policy_faq"], "agents": ["rag"],
                                 "escalated": False, "latency_ms": 1, "question": "Phí giao hàng?", "answered": False,
                                 "errors": ["router:router_failed"], "cache_hit": True, "workflow": None, "steps": []})
        t = p.analytics.get_turn(tid)
        assert t["answered"] is False and t["errors"] == ["router:router_failed"] and t["cache_hit"] is True and t["question"] == "Phí giao hàng?"
        assert any(x["turn_id"] == tid for x in p.analytics.turns_since(datetime.now(timezone.utc) - timedelta(minutes=5)))
    finally:
        with p.pool.connection() as conn:
            conn.execute("DELETE FROM turns WHERE user_id = 'pg_test'")
            for t, col in (("action_requests", "action_id"), ("cases", "case_id"), ("alerts", "alert_id"), ("knowledge_gaps", "gap_id"),
                           ("ops_runs", "run_id")):
                conn.execute(f"DELETE FROM {t} WHERE data->>'title' = 'test' OR data->'links'->>'case_id' = 'CS-test'")
        p.close()


def test_semantic_cache_pgvector(monkeypatch):
    from app.config import get_settings
    from app.persistence import connect_postgres
    from app.semantic_cache import PgCacheStore, SemanticCache

    monkeypatch.setattr(get_settings(), "semantic_cache_enabled", True)
    p = connect_postgres(URL)
    ns = "support_faq"
    try:
        store = PgCacheStore(p.pool, 1536)

        def embed(text):  # vector 1536 chiều giả: 2 chủ đề
            v = [0.0] * 1536
            v[0] = 1.0 if "giao" in text.lower() else 0.0
            v[1] = 1.0 if "bảo hành" in text.lower() else 0.0
            v[2] = 0.05
            return v

        c = SemanticCache(store, embed, "pgtest-model")
        tag = "".join("abcdefghij"[int(ch, 16) % 10] for ch in uuid.uuid4().hex[:6])  # không có chữ số (cache so khớp cả con số)
        q = f"Phí giao hàng test {tag} bao nhiêu"
        assert c.put(ns, q, "Miễn phí từ 1.000.000đ")
        assert c.lookup(ns, q)["mode"] == "exact"
        hit = c.lookup(ns, "Tiền giao hàng tính thế nào nhỉ")
        assert hit and hit["mode"] == "vector" and hit["similarity"] > 0.99
        assert c.lookup(ns, "Chính sách bảo hành thế nào") is None
        assert c.stats()["namespaces"][ns]["entries"] >= 1
    finally:
        with p.pool.connection() as conn:
            conn.execute("DELETE FROM semantic_cache WHERE model = 'pgtest-model'")
        p.close()


def test_payments_repo_and_conditional_order_update():
    """Giao dịch chỉ chuyển trạng thái một lần; đơn chỉ chuyển sang "paid" một lần (IPN / return / nhân viên cùng lúc)."""
    from datetime import timedelta

    from app.payments.repo import PostgresPaymentRepo, now_utc
    from app.persistence import connect_postgres

    p = connect_postgres(URL)
    repo = PostgresPaymentRepo(p.pool)
    cust = p.customers.create("Khach Test Thanh Toan", f"09{uuid.uuid4().int % 10**8:08d}", None, "x")
    order = p.orders.create({"customer_id": cust["customer_id"], "status": "confirmed", "created_at": "2026-11-28T10:00:00",
                             "items": [], "total": 50_000, "payment_status": "awaiting_payment", "payment_method": "vnpay"})
    ref = f"{order['order_id']}PTEST{uuid.uuid4().hex[:4].upper()}"
    try:
        t = repo.create({"txn_ref": ref, "order_id": order["order_id"], "customer_id": cust["customer_id"], "provider": "vnpay",
                         "amount": 50_000, "status": "pending", "sandbox": False, "expires_at": now_utc() + timedelta(minutes=15)})
        assert t["status"] == "pending" and isinstance(t["expires_at"], str)
        assert repo.settle(ref, "failed", {"result_code": "24", "message": "huỷ"})["status"] == "failed"
        assert repo.settle(ref, "failed", {}) is None
        paid = repo.settle(ref, "paid", {"provider_txn_id": "123", "result_code": "00", "raw": {"a": 1}})
        assert paid["status"] == "paid" and paid["raw"] == {"a": 1}
        assert repo.settle(ref, "paid", {}) is None
        assert [x["txn_ref"] for x in repo.by_order(order["order_id"])] == [ref]

        oid = order["order_id"]
        assert p.orders.update_if(oid, "payment_status", "awaiting_payment", {"payment_status": "paid"})["payment_status"] == "paid"
        assert p.orders.update_if(oid, "payment_status", "awaiting_payment", {"payment_status": "paid", "x": 1}) is None
        assert "x" not in p.orders.get(oid)

        # cột đối soát (revision 0003): giao dịch treo cần hỏi cổng, đánh dấu đã hỏi, lọc theo khoảng thời gian
        ref2 = ref + "B"
        t2 = repo.create({"txn_ref": ref2, "order_id": oid, "customer_id": cust["customer_id"], "provider": "vnpay", "amount": 50_000,
                          "status": "pending", "sandbox": False, "expires_at": now_utc() + timedelta(minutes=15),
                          "gateway_created": "20261128170000"})
        assert t2["gateway_created"] == "20261128170000" and t2["check_count"] == 0
        due = lambda: [x["txn_ref"] for x in repo.due_for_check(older_than=now_utc(), checked_before=now_utc() - timedelta(minutes=1), limit=1000)]
        assert ref2 in due() and ref not in due()
        repo.mark_checked(ref2, "pending")
        assert ref2 not in due()  # vừa hỏi xong
        t2 = repo.get(ref2)
        assert t2["check_count"] == 1 and t2["check_state"] == "pending" and t2["checked_at"]
        got = [x["txn_ref"] for x in repo.between(now_utc() - timedelta(minutes=5), now_utc() + timedelta(minutes=1))]
        assert ref in got and ref2 in got

        rc = p.recons.add({"status": "ok", "created_at": "2026-11-28T01:00:00+00:00", "day": "2026-11-27", "issues": []})
        try:
            assert p.recons.get(rc["recon_id"])["day"] == "2026-11-27"
        finally:
            with p.pool.connection() as conn:
                conn.execute("DELETE FROM payment_reconciliations WHERE recon_id = %s", (rc["recon_id"],))
    finally:
        with p.pool.connection() as conn:
            conn.execute("DELETE FROM payments WHERE order_id = %s", (order["order_id"],))
            conn.execute("DELETE FROM orders WHERE order_id = %s", (order["order_id"],))
            conn.execute("DELETE FROM customers WHERE customer_id = %s", (cust["customer_id"],))
        p.close()


def test_eval_store_postgres_roundtrip():
    """Kho kết quả đánh giá trên PostgreSQL: tạo run, lưu / ghi đè case, đếm tiến độ, xoá (dọn sạch sau test)."""
    from evals.e2e.store import EvalStore
    store = EvalStore.connect(URL)
    rid = f"test-{uuid.uuid4().hex[:8]}"
    try:
        store.create_run({"run_id": rid, "mode": "offline", "label": "pg test", "dataset_version": "v1", "dataset_hash": "h",
                          "case_total": 2, "config": {"sample": 1}})
        rec = {"case_id": "a-001", "category": "ambiguous", "passed": False, "checks": [], "turns": []}
        store.save_result(rid, rec)
        store.save_result(rid, {**rec, "passed": True})  # ghi đè cùng case (chấm lại)
        store.save_result(rid, {**rec, "case_id": "a-002"})
        assert store.get_run(rid)["case_done"] == 2 and store.done_case_ids(rid) == {"a-001", "a-002"}
        assert [r["passed"] for r in store.results(rid)] == [True, False]
        assert [r["case_id"] for r in store.results(rid, passed=False)] == ["a-002"]
        store.update_run(rid, status="done", summary={"metrics": {"pass_rate": 0.5}}, finished=True)
        row = next(r for r in store.list_runs() if r["run_id"] == rid)
        assert row["metrics"] == {"pass_rate": 0.5} and store.get_run(rid)["finished_at"]
    finally:
        store.delete_run(rid)
    assert store.get_run(rid) is None and store.results(rid) == []
