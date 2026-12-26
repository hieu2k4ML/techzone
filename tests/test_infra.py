"""Hạ tầng: kênh sự kiện nhiều worker (Redis Pub/Sub), lưu file local / S3 (MinIO), schema + migration (Alembic)."""
import asyncio
import json
import os
import uuid

import pytest

from app import blobstore
from app.events import EventBus


# ------------------------------------------------------------------ sự kiện
def test_remote_events_delivered_once_and_own_ignored():
    async def run():
        bus = EventBus()
        with bus.subscribe("cus_X") as q:
            bus.handle_remote(json.dumps({"node": bus.node, "user_id": "cus_X", "event": {"event": "conversation"}}))
            bus.handle_remote(json.dumps({"node": "other-worker", "user_id": "cus_X", "event": {"event": "conversation"}}))
            bus.handle_remote("not json")
            await asyncio.sleep(0.05)
            return q.qsize(), bus.received_remote
    assert asyncio.run(run()) == (1, 1)  # chỉ nhận bản của worker khác


def test_publish_survives_redis_failure():
    class Broken:
        def publish(self, *a):
            raise ConnectionError("redis down")

    async def run():
        bus = EventBus()
        bus._pub = Broken()
        with bus.subscribe("cus_Y") as q:
            bus.publish("cus_Y", {"event": "conversation"})  # không được ném lỗi
            await asyncio.sleep(0.05)
            return q.qsize()
    assert asyncio.run(run()) == 1  # khách cùng worker vẫn nhận


@pytest.mark.skipif(not os.getenv("TEST_REDIS_URL"), reason="Đặt TEST_REDIS_URL để thử Redis thật")
def test_two_workers_over_real_redis():
    async def run():
        a, b = EventBus(), EventBus()
        for x in (a, b):
            x.attach_redis(os.environ["TEST_REDIS_URL"])
        stop = asyncio.Event()
        tasks = [asyncio.create_task(x.listen(stop)) for x in (a, b)]
        await asyncio.sleep(1.0)
        uid = f"cus_T{uuid.uuid4().hex[:6]}"
        with b.subscribe(uid) as qb:
            await asyncio.to_thread(a.publish, uid, {"event": "conversation"})
            got = await asyncio.wait_for(qb.get(), 5)
        stop.set()
        await asyncio.gather(*tasks)
        return got
    assert asyncio.run(run()) == {"event": "conversation"}


# ------------------------------------------------------------------ lưu file
def test_local_blobstore_and_key_guard(tmp_path):
    s = blobstore.LocalBlobStore(tmp_path)
    s.put("EV1/a.jpg", b"x", "image/jpeg")
    assert s.get("EV1/a.jpg") == b"x" and s.exists("EV1/a.jpg") and s.local_path("EV1/a.jpg")
    for bad in ("../x", "EV1/../../etc", "/abs", "a\\b", "", "EV1/.hidden"):
        with pytest.raises(blobstore.BlobNotFound):
            s.get(bad)
    s.delete_prefix("EV1")
    assert not s.exists("EV1/a.jpg")
    with pytest.raises(blobstore.BlobNotFound):
        s.get("EV1/a.jpg")


@pytest.mark.skipif(not os.getenv("TEST_S3_ENDPOINT"), reason="Đặt TEST_S3_ENDPOINT / KEY / SECRET để thử MinIO / S3 thật")
def test_s3_blobstore_roundtrip(monkeypatch):
    from app.config import get_settings
    s = get_settings()
    monkeypatch.setattr(s, "s3_endpoint", os.environ["TEST_S3_ENDPOINT"])
    monkeypatch.setattr(s, "s3_access_key", os.environ["TEST_S3_KEY"])
    monkeypatch.setattr(s, "s3_secret_key", os.environ["TEST_S3_SECRET"])
    monkeypatch.setattr(s, "s3_bucket", f"test-{uuid.uuid4().hex[:8]}")
    store = blobstore.S3BlobStore("evidence")
    store.put("EV9/f.jpg", b"abc", "image/jpeg")
    assert store.get("EV9/f.jpg") == b"abc" and store.exists("EV9/f.jpg") and store.local_path("EV9/f.jpg") is None
    store.delete_prefix("EV9")
    assert not store.exists("EV9/f.jpg")
    store.client.remove_bucket(s.s3_bucket)


# ------------------------------------------------------------------ schema / migration
def test_baseline_covers_all_tables_in_dependency_order():
    from app.records import BASELINE_KINDS, KINDS
    from app.schema import baseline_statements, head_revision
    stmts = baseline_statements(1536)
    created = [s.split("IF NOT EXISTS", 1)[1].split()[0] for s in stmts if s.upper().startswith("CREATE TABLE")]
    for t in ("conversations", "staff", "turns", "feedback", "customers", "orders", "products", "payments", "eval_runs",
              "eval_results", "rag_chunks", "semantic_cache", *BASELINE_KINDS):
        assert t in created, t
    # baseline cố định: kho mới (vd. audit_log) phải đi qua revision riêng, không được tự lọt vào baseline
    assert "audit_log" in KINDS and "audit_log" not in created
    assert created.index("customers") < created.index("orders")  # orders có khoá ngoại tới customers
    assert created.index("eval_runs") < created.index("eval_results")
    assert all("IF NOT EXISTS" in s.upper() for s in stmts if s.upper().startswith(("CREATE TABLE", "CREATE INDEX", "CREATE SEQUENCE")))
    assert "payment_reconciliations" not in created and not any("gateway_created" in s for s in stmts)
    assert head_revision() == "0003_payment_reconcile"


def test_run_ddl_is_noop_in_migrations_mode(monkeypatch):
    from app.config import get_settings
    from app.records import run_ddl
    ran = []

    class Conn:
        def execute(self, sql):
            ran.append(sql)

    monkeypatch.setattr(get_settings(), "db_schema_mode", "migrations")
    run_ddl(Conn(), "CREATE TABLE IF NOT EXISTS a (x int); CREATE INDEX IF NOT EXISTS i ON a (x)")
    assert ran == []
    monkeypatch.setattr(get_settings(), "db_schema_mode", "auto")
    run_ddl(Conn(), "-- chú thích; có dấu chấm phẩy\nCREATE TABLE IF NOT EXISTS a (x int); CREATE INDEX IF NOT EXISTS i ON a (x)")
    assert len(ran) == 2
