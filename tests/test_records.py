"""Kho phiếu/hoàn tiền (bộ nhớ + JSONL) và chống trùng webhook."""
import asyncio

from app.dedup import MemoryDeduper
from app.records import MemoryRecordRepo


def test_memory_repo_survives_restart(tmp_path):
    repo = MemoryRecordRepo("tickets", tmp_path)
    a = repo.add({"type": "tech_support", "status": "open", "created_at": "2026-11-24T09:00:00"})
    b = repo.add({"type": "human_handoff", "status": "open", "created_at": "2026-11-24T10:00:00"})
    assert (a["ticket_id"], b["ticket_id"]) == ("TK00001", "TK00002")
    repo.update("TK00001", {"status": "resolved"})

    again = MemoryRecordRepo("tickets", tmp_path)  # "khởi động lại"
    assert again.get("TK00001")["status"] == "resolved"
    assert [t["ticket_id"] for t in again.list()] == ["TK00002", "TK00001"]
    assert again.add({"status": "open", "created_at": "x"})["ticket_id"] == "TK00003"  # không trùng mã cũ
    assert again.count_by_status() == {"resolved": 1, "open": 2}


def test_conditional_update(tmp_path):
    repo = MemoryRecordRepo("refund_requests", tmp_path)
    rid = repo.add({"status": "pending_human_review", "created_at": "x"})["request_id"]
    assert repo.update(rid, {"status": "rejected"}, expect_status="pending_human_review")["status"] == "rejected"
    assert repo.update(rid, {"status": "approved_pending_return"}, expect_status="pending_human_review") is None
    assert repo.get(rid)["status"] == "rejected"
    assert repo.update("RF99999", {"status": "rejected"}) is None


def test_memory_deduper_ttl_and_size():
    d = MemoryDeduper(ttl=3600, max_size=2)
    run = asyncio.run
    assert run(d.first_seen("a")) and not run(d.first_seen("a"))
    run(d.first_seen("b")), run(d.first_seen("c"))  # vượt kích thước: "a" bị bỏ
    assert run(d.first_seen("a"))
    expired = MemoryDeduper(ttl=0)
    assert run(expired.first_seen("x")) and run(expired.first_seen("x"))
