"""Semantic cache cho các chatbot: câu hỏi mới GẦN NGHĨA với câu đã được trả lời -> dùng lại câu trả lời,
bỏ qua agent, tool, reranker và bước kiểm duyệt (tiết kiệm nhiều lần gọi LLM, trả lời tức thì).

Tra cứu theo 3 tầng, dừng ở tầng đầu tiên trúng:
  1. exact   : cùng câu sau khi chuẩn hoá (bỏ dấu, chữ thường, bỏ dấu câu).
  2. vector  : cosine embedding >= SEMANTIC_CACHE_THRESHOLD (pgvector HNSW khi có PostgreSQL, ngược lại tính trong RAM).
  3. lexical : Jaccard từ khoá >= SEMANTIC_CACHE_LEXICAL_THRESHOLD - dùng khi không có embedding (hết quota, không có key).
Mọi tầng đều yêu cầu các con số trong câu hỏi trùng nhau ("trả góp 6 tháng" khác "12 tháng").

An toàn (chỉ cache thứ không phụ thuộc người hỏi):
  - Không cache / không tra câu có dữ liệu cá nhân (mã đơn, SĐT, email) hoặc câu nói tiếp ngữ cảnh ("còn cái đó thì sao").
  - Chỉ lưu câu trả lời hoàn chỉnh: chatbot CSKH chỉ cache câu hỏi chính sách thuần (agent RAG, không chuyển nhân viên,
    không lỗi); trợ lý hướng dẫn chỉ cache câu trả lời của LLM. Câu trả lời có mã đơn / SĐT thì không lưu.
  - Mỗi namespace gắn "phiên bản tri thức" (băm tài liệu): sửa tài liệu là cache cũ tự hết hiệu lực; thêm TTL.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Callable

from app.config import ROOT, get_settings
from app.guardrails import _norm

log = logging.getLogger(__name__)

NAMESPACES = {
    "guide": "Trợ lý hướng dẫn sử dụng website",
    "support_faq": "Chatbot CSKH: câu hỏi chính sách / FAQ",
}
_STOP = set("""a ah ak anh ban bao cac can cho chi co cua da de den di do duoc em gi giup ha hay hoi khi khong la lam lai
minh nao nay nhe nho nhu nhung o oi ra roi sao se shop the thi thu toi tren trong tu va vao ve voi vay xin nhi nha a""".split())
_PII = re.compile(r"\bdh\s?\d{4,6}\b|(?<!\d)(?:\+?84|0)\d{9,10}(?!\d)|[^@\s]+@[^@\s]+\.[^@\s]+", re.I)
# Câu nói tiếp ngữ cảnh trước đó: không tự đứng được nên không dùng cache
_ANAPHORA = re.compile(r"\b(cai do|cai nay|ben do|ben nay|nhu tren|vay con|the con|con cai|con ben|no thi|do thi|y tren|cau tren)\b")


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", _norm(text))).strip()


def _tokens(norm: str) -> list[str]:
    return sorted({w for w in norm.split() if w not in _STOP and len(w) > 1})


def _numbers(norm: str) -> list[str]:
    return sorted(set(re.findall(r"\d+", norm)))


def has_pii(text: str) -> bool:
    return bool(_PII.search(text or ""))


def standalone(text: str) -> bool:
    """Câu hỏi tự đứng được (không cần ngữ cảnh trước) và đủ nội dung để so khớp."""
    norm = normalize(text)
    return not _ANAPHORA.search(norm) and len(_tokens(norm)) >= 2


def cacheable_question(text: str) -> bool:
    return bool(text) and len(text) <= 300 and not has_pii(text) and standalone(text)


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _jaccard(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def knowledge_version(namespace: str) -> str:
    """Phiên bản tri thức: tài liệu đổi hoặc danh mục sản phẩm đổi (giá, tồn kho sửa trong dashboard) -> cache cũ không còn khớp."""
    if namespace == "guide":
        return _docs_version(namespace)
    from app.data_store import get_store
    return hashlib.sha1(f"{_docs_version(namespace)}|{get_store().catalog_version}".encode()).hexdigest()[:12]


@lru_cache
def _docs_version(namespace: str) -> str:
    """Băm tên + kích thước + thời điểm sửa của tài liệu nguồn."""
    data = ROOT / "data"
    files = sorted((data / "guide").glob("*.md")) if namespace == "guide" else \
        sorted([*data.glob("docs/**/*.md"), data / "kb.json"])
    h = hashlib.sha1()
    for f in files:
        if f.exists():
            st = f.stat()
            h.update(f"{f.name}:{st.st_size}:{int(st.st_mtime)}".encode())
    return h.hexdigest()[:12]


# ------------------------------------------------------------------ kho
class MemoryCacheStore:
    name = "memory"

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self._lock = threading.Lock()
        self._seq = 0

    def _live(self, ns: str, version: str) -> list[dict]:
        now = _utcnow()
        return [r for r in self.rows if r["namespace"] == ns and r["version"] == version and r["expires_at"] > now]

    def exact(self, ns, version, key):
        return next((r for r in self._live(ns, version) if r["key"] == key), None)

    def nearest(self, ns, version, vec, model, k=3):
        rows = [(r, _cos(vec, r["embedding"])) for r in self._live(ns, version) if r.get("embedding") and r.get("model") == model]
        return sorted(rows, key=lambda x: -x[1])[:k]

    def candidates(self, ns, version, limit=2000):
        return self._live(ns, version)[-limit:]

    def upsert(self, row):
        with self._lock:
            self.rows = [r for r in self.rows if not (r["namespace"] == row["namespace"] and r["version"] == row["version"] and r["key"] == row["key"])]
            self._seq += 1
            self.rows.append({**row, "id": self._seq, "hits": 0, "created_at": _utcnow(), "last_hit_at": None})

    def touch(self, row_id):
        with self._lock:
            for r in self.rows:
                if r["id"] == row_id:
                    r["hits"] += 1
                    r["last_hit_at"] = _utcnow()

    def clear(self, ns=None):
        with self._lock:
            n = len(self.rows)
            self.rows = [r for r in self.rows if ns and r["namespace"] != ns]
            return n - len(self.rows)

    def stats(self):
        now = _utcnow()
        out: dict[str, dict] = {}
        for r in self.rows:
            if r["expires_at"] <= now:
                continue
            s = out.setdefault(r["namespace"], {"entries": 0, "hits": 0, "with_embedding": 0})
            s["entries"] += 1
            s["hits"] += r["hits"]
            s["with_embedding"] += bool(r.get("embedding"))
        return out

    def top(self, ns=None, limit=20):
        rows = [r for r in self.rows if (not ns or r["namespace"] == ns) and r["expires_at"] > _utcnow()]
        return sorted(rows, key=lambda r: -r["hits"])[:limit]


class PgCacheStore:
    """Bảng semantic_cache với cột vector(dim) + chỉ mục HNSW cosine (pgvector đã có sẵn cho RAG)."""
    name = "pgvector"

    def __init__(self, pool, dim: int) -> None:
        from app.records import run_ddl
        self.pool, self.dim = pool, dim
        with pool.connection() as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            run_ddl(conn, f"""
                CREATE TABLE IF NOT EXISTS semantic_cache (
                    id          BIGSERIAL PRIMARY KEY,
                    namespace   TEXT NOT NULL,
                    version     TEXT NOT NULL,
                    key         TEXT NOT NULL,
                    question    TEXT NOT NULL,
                    norm        TEXT NOT NULL,
                    tokens      TEXT[] NOT NULL,
                    numbers     TEXT[] NOT NULL DEFAULT '{{}}',
                    model       TEXT,
                    embedding   vector({dim}),
                    answer      TEXT NOT NULL,
                    meta        JSONB NOT NULL DEFAULT '{{}}',
                    hits        INTEGER NOT NULL DEFAULT 0,
                    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
                    expires_at  TIMESTAMPTZ NOT NULL,
                    last_hit_at TIMESTAMPTZ,
                    UNIQUE (namespace, version, key)
                );
                CREATE INDEX IF NOT EXISTS semantic_cache_ns_idx ON semantic_cache (namespace, version);
                CREATE INDEX IF NOT EXISTS semantic_cache_vec_idx ON semantic_cache USING hnsw (embedding vector_cosine_ops)
            """)

    @staticmethod
    def _vec(v):
        return "[" + ",".join(f"{x:.7g}" for x in v) + "]"

    def _row(self, r: dict | None) -> dict | None:
        return dict(r) if r else None

    def exact(self, ns, version, key):
        with self.pool.connection() as conn:
            return self._row(conn.execute("SELECT * FROM semantic_cache WHERE namespace = %s AND version = %s AND key = %s AND expires_at > now()",
                                          (ns, version, key)).fetchone())

    def nearest(self, ns, version, vec, model, k=3):
        if len(vec) != self.dim:
            return []
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT *, 1 - (embedding <=> %s::vector) AS sim FROM semantic_cache WHERE namespace = %s AND version = %s "
                "AND model = %s AND embedding IS NOT NULL AND expires_at > now() ORDER BY embedding <=> %s::vector LIMIT %s",
                (self._vec(vec), ns, version, model, self._vec(vec), k)).fetchall()
        return [(dict(r), float(r["sim"])) for r in rows]

    def candidates(self, ns, version, limit=2000):
        with self.pool.connection() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, key, question, norm, tokens, numbers, answer, meta, hits FROM semantic_cache "
                "WHERE namespace = %s AND version = %s AND expires_at > now() ORDER BY created_at DESC LIMIT %s",
                (ns, version, limit)).fetchall()]

    def upsert(self, row):
        from psycopg.types.json import Jsonb
        emb = row.get("embedding")
        emb = self._vec(emb) if emb and len(emb) == self.dim else None
        with self.pool.connection() as conn:
            conn.execute(
                """INSERT INTO semantic_cache (namespace, version, key, question, norm, tokens, numbers, model, embedding, answer, meta, expires_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s)
                   ON CONFLICT (namespace, version, key) DO UPDATE SET answer = EXCLUDED.answer, meta = EXCLUDED.meta,
                       embedding = COALESCE(EXCLUDED.embedding, semantic_cache.embedding), model = COALESCE(EXCLUDED.model, semantic_cache.model),
                       expires_at = EXCLUDED.expires_at, created_at = now()""",
                (row["namespace"], row["version"], row["key"], row["question"], row["norm"], row["tokens"], row["numbers"],
                 row.get("model") if emb else None, emb, row["answer"], Jsonb(row.get("meta") or {}), row["expires_at"]))

    def touch(self, row_id):
        with self.pool.connection() as conn:
            conn.execute("UPDATE semantic_cache SET hits = hits + 1, last_hit_at = now() WHERE id = %s", (row_id,))

    def clear(self, ns=None):
        with self.pool.connection() as conn:
            cur = conn.execute("DELETE FROM semantic_cache WHERE namespace = %s", (ns,)) if ns else conn.execute("DELETE FROM semantic_cache")
            return cur.rowcount

    def stats(self):
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT namespace, count(*) AS entries, coalesce(sum(hits), 0) AS hits, count(embedding) AS with_embedding "
                                "FROM semantic_cache WHERE expires_at > now() GROUP BY namespace").fetchall()
        return {r["namespace"]: {"entries": r["entries"], "hits": int(r["hits"]), "with_embedding": r["with_embedding"]} for r in rows}

    def top(self, ns=None, limit=20):
        with self.pool.connection() as conn:
            sql = "SELECT id, namespace, question, answer, meta, hits, created_at, last_hit_at FROM semantic_cache WHERE expires_at > now()"
            params: list = []
            if ns:
                sql += " AND namespace = %s"
                params.append(ns)
            return [dict(r) for r in conn.execute(sql + " ORDER BY hits DESC, created_at DESC LIMIT %s", (*params, limit)).fetchall()]


# ------------------------------------------------------------------ cache
class SemanticCache:
    def __init__(self, store, embed: Callable[[str], list[float]] | None = None, model: str | None = None) -> None:
        self.store, self.embed, self.model = store, embed, model

    def _vector(self, text: str) -> list[float] | None:
        if not self.embed:
            return None
        try:
            return self.embed(text)
        except Exception:  # hết quota / ngắt mạch: dùng tầng từ khoá
            return None

    def lookup(self, namespace: str, text: str, *, strict: bool = False) -> dict | None:
        """strict=True (tra trước khi phân loại câu hỏi): chỉ nhận exact hoặc vector rất gần, không dùng tầng từ khoá."""
        s = get_settings()
        if not s.semantic_cache_enabled or not cacheable_question(text):
            return None
        version = knowledge_version(namespace)
        norm = normalize(text)
        key = hashlib.sha1(norm.encode()).hexdigest()
        nums = _numbers(norm)
        try:
            row = self.store.exact(namespace, version, key)
            if row:
                return self._hit(row, "exact", 1.0)
            vec = self._vector(text)
            if vec is not None:
                thr = max(s.semantic_cache_threshold, 0.95) if strict else s.semantic_cache_threshold
                for cand, sim in self.store.nearest(namespace, version, vec, self.model):
                    if sim >= thr and list(cand.get("numbers") or []) == nums:
                        return self._hit(cand, "vector", sim)
            if strict:
                return None
            toks = _tokens(norm)
            best, best_sim = None, 0.0
            for cand in self.store.candidates(namespace, version):
                if list(cand.get("numbers") or []) != nums:
                    continue
                sim = _jaccard(toks, list(cand.get("tokens") or []))
                if sim > best_sim:
                    best, best_sim = cand, sim
            if best and best_sim >= s.semantic_cache_lexical_threshold:
                return self._hit(best, "lexical", best_sim)
        except Exception:
            log.exception("Semantic cache: tra cứu lỗi, bỏ qua cache")
        return None

    def _hit(self, row: dict, mode: str, sim: float) -> dict:
        try:
            self.store.touch(row["id"])
        except Exception:
            log.exception("Semantic cache: không cập nhật được số lần dùng")
        meta = row.get("meta") or {}
        if isinstance(meta, str):
            meta = json.loads(meta)
        return {"answer": row["answer"], "meta": meta, "mode": mode, "similarity": round(sim, 4), "question": row.get("question"),
                "id": row["id"]}

    def put(self, namespace: str, question: str, answer: str, meta: dict | None = None, *, ttl_hours: int | None = None) -> bool:
        s = get_settings()
        if not s.semantic_cache_enabled or not cacheable_question(question) or not answer or has_pii(answer):
            return False
        norm = normalize(question)
        row = {"namespace": namespace, "version": knowledge_version(namespace), "key": hashlib.sha1(norm.encode()).hexdigest(),
               "question": question.strip()[:300], "norm": norm, "tokens": _tokens(norm), "numbers": _numbers(norm),
               "model": self.model, "embedding": self._vector(question), "answer": answer, "meta": meta or {},
               "expires_at": _utcnow() + timedelta(hours=ttl_hours or s.semantic_cache_ttl_hours)}
        try:
            self.store.upsert(row)
            return True
        except Exception:
            log.exception("Semantic cache: không lưu được")
            return False

    def stats(self) -> dict:
        try:
            per_ns = self.store.stats()
        except Exception:
            log.exception("Semantic cache: không đọc được thống kê")
            per_ns = {}
        return {"enabled": get_settings().semantic_cache_enabled, "store": self.store.name, "embedding": bool(self.embed),
                "namespaces": {ns: {"title": title, "version": knowledge_version(ns), **per_ns.get(ns, {"entries": 0, "hits": 0, "with_embedding": 0})}
                               for ns, title in NAMESPACES.items()}}

    def clear(self, namespace: str | None = None) -> int:
        return self.store.clear(namespace)


@lru_cache
def get_cache() -> SemanticCache:
    from app.persistence import get_persistence
    from app.rag.retriever import _model_tag, embed_query_cached, make_embedder

    s = get_settings()
    embedder = make_embedder()
    p = get_persistence()
    store = MemoryCacheStore()
    if p.pool:
        try:
            store = PgCacheStore(p.pool, s.embedding_dim or 1536)
        except Exception:
            log.exception("Không tạo được bảng semantic_cache (pgvector), dùng bộ nhớ")
    embed = (lambda text: embed_query_cached(embedder, text)) if embedder else None
    return SemanticCache(store, embed, _model_tag(embedder) if embedder else None)
