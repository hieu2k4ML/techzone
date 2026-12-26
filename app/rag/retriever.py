"""RAG retriever: chunking -> embedding -> lưu vector (pgvector) -> tìm hybrid -> rerank.

Nguồn tài liệu (load_chunks):
- data/docs/*.md        chính sách, FAQ của cửa hàng
- data/docs/web/*.md    tài liệu cào từ mạng (scripts/crawl_docs.py), đầu file có source/doc_type
- data/kb.json          bài hướng dẫn xử lý lỗi của cửa hàng

Chunking: mỗi mục "## ..." là một đoạn; mục dài hơn MAX_CHUNK_CHARS cắt theo đoạn văn, các phần nối nhau có
CHUNK_OVERLAP ký tự lặp lại để không mất ngữ cảnh ở chỗ cắt. Đầu mỗi đoạn có "Tài liệu > Mục" để vừa tìm tốt vừa trích nguồn.

Embedding: Gemini (mặc định gemini-embedding-2, EMBEDDING_DIM=1536 chiều) hoặc Voyage. Chỉ embed lại đoạn có nội dung đổi
(so mã băm), nên chạy lại build_index rất nhanh.

Kho vector (VECTOR_STORE):
- pgvector (khi có DATABASE_URL): bảng rag_chunks, index HNSW theo cosine, lọc doc_type/sản phẩm ngay trong SQL.
- json: data/index/rag_index.json, tính cosine trong bộ nhớ (chạy thử, test).

Tìm kiếm:
1. Lấy RETRIEVAL_CANDIDATES đoạn gần nhất theo vector + RETRIEVAL_CANDIDATES đoạn điểm BM25 cao nhất.
2. Gộp bằng Reciprocal Rank Fusion (RRF): score = sum 1/(60 + hạng) - không cần chuẩn hoá thang điểm của hai bên.
3. Rerank: Gemini chấm mức liên quan 0-10 của RERANK_CANDIDATES đoạn đầu với câu hỏi, sắp lại và lấy top_k.
   Rerank lỗi -> giữ thứ tự RRF (không làm hỏng câu trả lời).
Không có key embedding: chỉ BM25 (+ rerank nếu bật).
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Protocol

import httpx

from app.config import get_settings
from app.tools.base import strip_accents

log = logging.getLogger(__name__)
MAX_CHUNK_CHARS = 1200
CHUNK_OVERLAP = 150
RRF_K = 60
VOYAGE_URL = "https://api.voyageai.com/v1/embeddings"


@dataclass
class Chunk:
    id: str
    doc_type: str      # "policy" | "troubleshooting"
    source: str        # tên tài liệu / mục, dùng để trích dẫn
    text: str
    meta: dict = field(default_factory=dict)

    @property
    def hash(self) -> str:
        return hashlib.sha1(self.text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ nạp & chia nhỏ tài liệu
def _split_long(body: str) -> list[str]:
    """Cắt mục dài theo đoạn văn; phần sau lặp lại đuôi phần trước (overlap) để giữ ngữ cảnh."""
    parts, cur = [], ""
    for para in body.split("\n"):
        if cur and len(cur) + len(para) > MAX_CHUNK_CHARS:
            parts.append(cur.strip())
            tail = cur[-CHUNK_OVERLAP:]
            cur = (tail[tail.find(" ") + 1:] if " " in tail else tail) + "\n"
        while len(para) > MAX_CHUNK_CHARS:  # một đoạn văn rất dài
            parts.append(para[:MAX_CHUNK_CHARS])
            para = para[MAX_CHUNK_CHARS - CHUNK_OVERLAP:]
        cur += para + "\n"
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _front_matter(md: str) -> dict:
    """Đọc khối <!-- source: ... doc_type: ... --> ở đầu file tài liệu cào."""
    m = re.match(r"\s*<!--(.*?)-->", md, re.S)
    if not m:
        return {}
    return {k.strip(): v.strip() for k, v in re.findall(r"^\s*(\w+):\s*(\S.*)$", m.group(1), re.M)}


def chunk_markdown(doc_id: str, md: str, doc_type: str = "policy", meta: dict | None = None) -> list[Chunk]:
    title_m = re.search(r"^#\s+(.+)$", md, re.M)
    title = title_m.group(1).strip() if title_m else doc_id
    sections = re.split(r"^##\s+", md, flags=re.M)[1:] or [md]
    chunks = []
    for i, sec in enumerate(sections):
        heading, _, body = sec.partition("\n")
        body = body.strip()
        if not body:
            continue
        source = f"{title} > {heading.strip()}"
        for j, part in enumerate(_split_long(body)):
            chunks.append(Chunk(f"{doc_id}#{i}.{j}", doc_type, source, f"{source}\n{part}", {"doc": doc_id, **(meta or {})}))
    return chunks


def load_chunks() -> list[Chunk]:
    s = get_settings()
    chunks: list[Chunk] = []
    # Sổ tay nội bộ: bản mở rộng data/docs/<tên>.md (scripts/expand_docs.py); chưa mở rộng thì dùng bản gốc data/docs/source/
    docs_dir = s.data_dir / "docs"
    names = sorted({p.name for p in docs_dir.glob("*.md")} | {p.name for p in (docs_dir / "source").glob("*.md")})
    for name in names:
        path = docs_dir / name if (docs_dir / name).exists() else docs_dir / "source" / name
        chunks += chunk_markdown(path.stem, path.read_text(encoding="utf-8"))
    for path in sorted((s.data_dir / "docs" / "web").glob("*.md")):
        md = path.read_text(encoding="utf-8")
        fm = _front_matter(md)
        chunks += chunk_markdown(f"web/{path.stem}", md, fm.get("doc_type", "policy"),
                                 {"url": fm.get("source"), "crawled": fm.get("crawled")})
    kb_path = s.data_dir / "kb.json"
    if kb_path.exists():
        for a in json.loads(kb_path.read_text(encoding="utf-8"))["articles"]:
            source = f"{a['id']} - {a['title']}"
            chunks.append(Chunk(a["id"], "troubleshooting", source,
                                f"{a['title']}\nTừ khoá: {', '.join(a['tags'])}\n{a['content']}",
                                {"products": a["products"], "kb_id": a["id"]}))
    return chunks


# ------------------------------------------------------------------ embedding
class Embedder(Protocol):
    model: str
    dim: int | None
    def embed(self, texts: list[str], input_type: str) -> list[list[float]]: ...


class VoyageEmbedder:
    def __init__(self, api_key: str, model: str):
        self.api_key, self.model, self.dim = api_key, model, None

    def embed(self, texts: list[str], input_type: str) -> list[list[float]]:
        out: list[list[float]] = []
        with httpx.Client(timeout=60) as http:
            for i in range(0, len(texts), 128):
                resp = http.post(VOYAGE_URL, headers={"Authorization": f"Bearer {self.api_key}"},
                                 json={"input": texts[i:i + 128], "model": self.model, "input_type": input_type})
                if resp.status_code != 200:
                    raise RuntimeError(f"Voyage API lỗi {resp.status_code}: {resp.text[:300]}")
                data = sorted(resp.json()["data"], key=lambda d: d["index"])
                out += [d["embedding"] for d in data]
        return out


class EmbeddingQuotaExceeded(RuntimeError):
    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after  # giây tới khi Google cho gọi lại (hết quota ngày: vài giờ)


class GeminiEmbedder:
    """Gemini Embedding qua REST batchEmbedContents.

    gemini-embedding-2 không nhận taskType; thay vào đó đưa nhiệm vụ vào chính văn bản:
      query:    "task: search result | query: ..."
      document: "title: ... | text: ..."
    outputDimensionality rút vector xuống `dim` chiều (index HNSW của pgvector tối đa 2000 chiều).
    """
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"
    BATCH = 100

    def __init__(self, api_key: str, model: str = "gemini-embedding-2", dim: int | None = 1536):
        self.api_key, self.model, self.dim = api_key, model, dim

    def _request(self, text: str, input_type: str) -> dict:
        req: dict = {"model": f"models/{self.model}"}
        if self.model.startswith("gemini-embedding-001"):
            req["taskType"] = "RETRIEVAL_QUERY" if input_type == "query" else "RETRIEVAL_DOCUMENT"
        elif input_type == "query":
            text = f"task: search result | query: {text}"
        else:
            title, _, body = text.partition("\n")
            text = f"title: {title or 'none'} | text: {body or title}"
        req["content"] = {"parts": [{"text": text}]}
        if self.dim:
            req["outputDimensionality"] = self.dim
        return req

    MAX_WAIT = {"document": 120.0, "query": 0.0}

    def _post(self, http: httpx.Client, body: dict, max_wait: float = 120.0) -> dict:
        """Gửi một lô; gặp 429 thì chờ retryDelay Google báo rồi gửi lại (tối đa 4 lần).

        retryDelay dài hơn max_wait (hết quota ngày, hoặc câu hỏi của khách không được treo) thì báo lỗi ngay:
        câu hỏi chuyển sang BM25, còn build_index dừng và giữ phần đã embed.
        """
        for attempt in range(5):
            resp = http.post(self.URL.format(model=self.model), headers={"x-goog-api-key": self.api_key}, json=body)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code != 429 or attempt == 4:
                raise RuntimeError(f"Gemini API lỗi {resp.status_code}: {resp.text[:300]}")
            delay = 30.0
            try:
                for d in resp.json()["error"].get("details", []):
                    if "retryDelay" in d:
                        delay = float(str(d["retryDelay"]).rstrip("s")) + 1
            except (ValueError, KeyError):
                pass
            if delay > max_wait:
                raise EmbeddingQuotaExceeded(f"Gemini embedding hết quota (retryDelay {delay:.0f}s)", retry_after=delay)
            log.warning("Embedding vượt quota phút, chờ %.0fs rồi gửi lại", delay)
            time.sleep(delay)
        raise RuntimeError("Gemini embedding không phản hồi")

    def embed(self, texts: list[str], input_type: str) -> list[list[float]]:
        """Mỗi đoạn tính là 1 request trong quota (gói miễn phí: 100/phút). Chia lô và giãn nhịp theo EMBEDDING_RPM."""
        rpm = max(1, get_settings().embedding_rpm)
        batch_size = min(self.BATCH, max(1, rpm // 2))
        out: list[list[float]] = []
        with httpx.Client(timeout=90) as http:
            for i in range(0, len(texts), batch_size):
                if i:
                    time.sleep(60.0 * batch_size / rpm)  # giữ tốc độ dưới quota
                batch = texts[i:i + batch_size]
                embs = self._post(http, {"requests": [self._request(t, input_type) for t in batch]},
                              self.MAX_WAIT.get(input_type, 120.0))["embeddings"]
                if len(embs) != len(batch):
                    raise RuntimeError(f"Gemini trả về {len(embs)} vector cho {len(batch)} đoạn")
                out += [e["values"] for e in embs]
                if len(texts) > batch_size:
                    log.info("Embedding: %d/%d đoạn", len(out), len(texts))
        return out


def make_embedder() -> Embedder | None:
    s = get_settings()
    cfg = s.resolved_embedding()
    if not cfg:
        return None
    provider, model, key = cfg
    return GeminiEmbedder(key, model, s.embedding_dim or None) if provider == "gemini" else VoyageEmbedder(key, model)


def _model_tag(embedder: Embedder) -> str:
    """Model + số chiều: đổi một trong hai thì vector cũ không dùng được, phải embed lại."""
    return f"{embedder.model}@{embedder.dim}" if embedder.dim else embedder.model


class EmbeddingUnavailable(RuntimeError):
    """Embedding đang tạm ngắt (vừa lỗi / hết quota): bên gọi chuyển sang cách không cần vector."""


QUERY_CACHE_SIZE = 2048


def embed_query_cached(embedder: Embedder, text: str) -> list[float]:
    """Embed câu truy vấn, dùng chung cho RAG và semantic cache:
    - LRU theo nội dung: cùng một câu (vd. semantic cache tra rồi RAG tìm tiếp) chỉ gọi API một lần.
    - Ngắt mạch: lỗi (hết quota, mất mạng) thì tạm không gọi trong EMBEDDING_COOLDOWN_SECONDS, tránh mỗi tin nhắn
      lại chờ một request chắc chắn hỏng."""
    state = embedder.__dict__.setdefault("_query_cache", {"lru": OrderedDict(), "down_until": 0.0, "lock": threading.Lock()})
    key = text.strip()
    with state["lock"]:
        if key in state["lru"]:
            state["lru"].move_to_end(key)
            return state["lru"][key]
        if time.monotonic() < state["down_until"]:
            raise EmbeddingUnavailable("Embedding đang tạm ngắt sau lỗi gần đây")
    try:
        vec = embedder.embed([key], input_type="query")[0]
    except Exception:
        with state["lock"]:
            state["down_until"] = time.monotonic() + get_settings().embedding_cooldown_seconds
        raise
    with state["lock"]:
        state["lru"][key] = vec
        if len(state["lru"]) > QUERY_CACHE_SIZE:
            state["lru"].popitem(last=False)
    return vec


# ------------------------------------------------------------------ BM25
# Từ phổ biến không mang nghĩa tìm kiếm (đã bỏ dấu)
STOPWORDS = set("""la cua va co khong duoc cho voi thi nhu nao gi bao nhieu may the lam sao minh toi em anh chi shop ban
oi a nhe vay ha nha roi da se dang can muon hoi giup xin cac nhung mot nay do khi neu de tai ve tu trong""".split())
# Mở rộng truy vấn: cách nói thường ngày -> thuật ngữ trong tài liệu
SYNONYMS = {
    "ship": "giao hang", "shipper": "giao hang", "freeship": "mien phi giao hang", "van chuyen": "giao hang",
    "mo cua": "gio lam viec", "dong cua": "gio lam viec", "may gio": "gio lam viec",
    "tra gop": "tra gop ky han lai suat", "dia chi": "dia chi cua hang", "o dau": "dia chi cua hang",
    "doi tra": "doi tra hoan tien", "tra hang": "doi tra hoan tien", "hoan tien": "doi tra hoan tien",
    "vat": "hoa don vat", "hoa don": "hoa don vat", "tich diem": "thanh vien diem", "len doi": "thu cu doi moi",
    "sinh vien": "hoc sinh sinh vien", "bh": "bao hanh", "chai pin": "tuoi tho pin", "hao pin": "thoi luong pin",
    "nguoi mua": "nguoi tieu dung", "khach hang": "nguoi tieu dung",
}


def _tokens(text: str) -> list[str]:
    """Unigram (bỏ từ dừng) + bigram âm tiết, vì từ tiếng Việt thường gồm 2 âm tiết."""
    words = [w for w in re.findall(r"\w+", strip_accents(text))]
    uni = [w for w in words if len(w) > 1 and w not in STOPWORDS]
    bi = [f"{a}_{b}" for a, b in zip(words, words[1:])]
    return uni + bi


def expand_query(query: str) -> str:
    q = strip_accents(query)
    extra = [v for k, v in SYNONYMS.items() if re.search(rf"\b{k}\b", q)]
    return query + (" " + " ".join(extra) if extra else "")


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.tf = [Counter(_tokens(d)) for d in docs]
        self.len = [sum(c.values()) for c in self.tf]
        self.avg = sum(self.len) / max(len(self.len), 1)
        df = Counter(t for c in self.tf for t in c)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.k1, self.b = k1, b

    def scores(self, query: str) -> list[float]:
        q = _tokens(query)
        res = []
        for tf, ln in zip(self.tf, self.len):
            s = 0.0
            for t in q:
                if t in tf:
                    f = tf[t]
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * ln / self.avg))
            res.append(s)
        return res


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _passes_filter(c: Chunk, doc_type: str | None, product: str | None) -> bool:
    if doc_type and c.doc_type != doc_type:
        return False
    # Lọc sản phẩm chỉ áp dụng cho bài KB có gắn sản phẩm; tài liệu cào (không gắn) luôn được xét
    if product and c.doc_type == "troubleshooting" and "products" in c.meta and product not in c.meta["products"]:
        return False
    return True


# ------------------------------------------------------------------ kho vector
class VectorStore(Protocol):
    name: str
    def existing(self, model: str) -> dict[str, str]: ...                       # id -> hash đã embed bằng model này
    def upsert(self, model: str, items: list[tuple[Chunk, list[float]]]) -> None: ...
    def prune(self, valid_ids: set[str]) -> None: ...
    def count(self, model: str) -> int: ...
    def search(self, model: str, qvec: list[float], k: int, doc_type: str | None, product: str | None) -> list[tuple[str, float]]: ...


class JsonVectorStore:
    """data/index/rag_index.json, cosine trong bộ nhớ. Dùng khi không có PostgreSQL."""
    name = "json"

    def __init__(self, path, chunks: dict[str, Chunk]) -> None:
        self.path, self.chunks = path, chunks
        self._lock = threading.Lock()
        self.model, self.rows = "", {}
        if path and path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.model, self.rows = saved.get("model", ""), saved.get("chunks", {})

    def existing(self, model):
        return {k: v["hash"] for k, v in self.rows.items()} if model == self.model else {}

    def upsert(self, model, items):
        with self._lock:
            if model != self.model:
                self.model, self.rows = model, {}
            for c, e in items:
                self.rows[c.id] = {"hash": c.hash, "embedding": e}
            self._save()

    def prune(self, valid_ids):
        with self._lock:
            self.rows = {k: v for k, v in self.rows.items() if k in valid_ids}
            self._save()

    def _save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"model": self.model, "chunks": self.rows}), encoding="utf-8")

    def count(self, model):
        return len(self.rows) if model == self.model else 0

    def search(self, model, qvec, k, doc_type, product):
        if model != self.model:
            return []
        scored = [(cid, _cosine(qvec, row["embedding"])) for cid, row in self.rows.items()
                  if cid in self.chunks and _passes_filter(self.chunks[cid], doc_type, product)]
        return sorted(scored, key=lambda x: -x[1])[:k]


def rag_ddl(dim: int) -> str:
    return f"""
        CREATE EXTENSION IF NOT EXISTS vector;
        CREATE TABLE IF NOT EXISTS rag_chunks (
            id         TEXT PRIMARY KEY,
            model      TEXT NOT NULL,
            doc_type   TEXT NOT NULL,
            source     TEXT NOT NULL,
            text       TEXT NOT NULL,
            meta       JSONB NOT NULL DEFAULT '{{}}',
            hash       TEXT NOT NULL,
            embedding  vector({dim}) NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS rag_chunks_embedding_hnsw ON rag_chunks USING hnsw (embedding vector_cosine_ops);
        CREATE INDEX IF NOT EXISTS rag_chunks_doc_type_idx ON rag_chunks (doc_type)
    """


class PgVectorStore:
    """Bảng rag_chunks trên PostgreSQL + pgvector. Index HNSW (cosine) cho tìm kiếm gần đúng nhanh khi tài liệu lớn."""
    name = "pgvector"

    def __init__(self, pool, dim: int) -> None:
        from app.records import run_ddl
        self.pool, self.dim = pool, dim
        with pool.connection() as conn:
            run_ddl(conn, rag_ddl(dim))
            col = conn.execute("""SELECT format_type(atttypid, atttypmod) AS t FROM pg_attribute
                                  WHERE attrelid = 'rag_chunks'::regclass AND attname = 'embedding'""").fetchone()
            if col and col["t"] != f"vector({dim})":
                raise RuntimeError(f"rag_chunks.embedding là {col['t']} nhưng EMBEDDING_DIM={dim}. "
                                   "Xoá bảng (DROP TABLE rag_chunks) rồi chạy lại scripts/build_index.py")

    @staticmethod
    def _vec(v: list[float]) -> str:
        return "[" + ",".join(f"{x:.7g}" for x in v) + "]"

    def existing(self, model):
        with self.pool.connection() as conn:
            return {r["id"]: r["hash"] for r in conn.execute("SELECT id, hash FROM rag_chunks WHERE model = %s", (model,)).fetchall()}

    def upsert(self, model, items):
        from psycopg.types.json import Jsonb
        with self.pool.connection() as conn:
            with conn.transaction():
                for c, e in items:
                    conn.execute(
                        """INSERT INTO rag_chunks (id, model, doc_type, source, text, meta, hash, embedding)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector)
                           ON CONFLICT (id) DO UPDATE SET model = EXCLUDED.model, doc_type = EXCLUDED.doc_type,
                               source = EXCLUDED.source, text = EXCLUDED.text, meta = EXCLUDED.meta, hash = EXCLUDED.hash,
                               embedding = EXCLUDED.embedding, updated_at = now()""",
                        (c.id, model, c.doc_type, c.source, c.text, Jsonb(c.meta), c.hash, self._vec(e)))

    def prune(self, valid_ids):
        with self.pool.connection() as conn:
            conn.execute("DELETE FROM rag_chunks WHERE NOT (id = ANY(%s))", (list(valid_ids),))

    def count(self, model):
        with self.pool.connection() as conn:
            return conn.execute("SELECT count(*) AS n FROM rag_chunks WHERE model = %s", (model,)).fetchone()["n"]

    def search(self, model, qvec, k, doc_type, product):
        sql = "SELECT id, 1 - (embedding <=> %s::vector) AS sim FROM rag_chunks WHERE model = %s"
        params: list = [self._vec(qvec), model]
        if doc_type:
            sql += " AND doc_type = %s"
            params.append(doc_type)
        if product:
            sql += " AND (doc_type <> 'troubleshooting' OR NOT (meta ? 'products') OR meta->'products' ? %s)"
            params.append(product)
        sql += " ORDER BY embedding <=> %s::vector LIMIT %s"
        params += [self._vec(qvec), k]
        with self.pool.connection() as conn:
            return [(r["id"], float(r["sim"])) for r in conn.execute(sql, params).fetchall()]


# ------------------------------------------------------------------ rerank
class Reranker(Protocol):
    name: str
    def rerank(self, query: str, docs: list[str]) -> list[float]: ...


RERANK_SCHEMA = {
    "type": "object",
    "properties": {"scores": {"type": "array", "items": {
        "type": "object",
        "properties": {"index": {"type": "integer"}, "score": {"type": "number"}},
        "required": ["index", "score"], "additionalProperties": False}}},
    "required": ["scores"], "additionalProperties": False,
}

RERANK_SYSTEM = """Bạn là bộ chấm điểm mức liên quan cho hệ thống tìm kiếm tài liệu chăm sóc khách hàng.
Với mỗi đoạn tài liệu, chấm 0-10: đoạn đó giúp trả lời câu hỏi của khách tới mức nào.
10 = trả lời trực tiếp, đầy đủ; 6-8 = có thông tin liên quan quan trọng; 3-5 = chỉ liên quan một phần; 0-2 = không liên quan.
Chỉ dựa vào nội dung đoạn, không dựa vào kiến thức bên ngoài. Trả về điểm cho MỌI đoạn theo đúng chỉ số."""


class GeminiReranker:
    """Rerank bằng LLM (Gemini flash-lite, một lần gọi cho cả nhóm đoạn). Chính xác hơn cosine vì đọc cả câu hỏi lẫn đoạn."""
    name = "gemini"

    def __init__(self, model: str) -> None:
        self.model = model

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        from app import gemini_llm
        from app.observability import tracing
        listing = "\n\n".join(f"[{i}] {d[:900]}" for i, d in enumerate(docs))
        with tracing.role("rerank"):
            out = gemini_llm.structured(model=self.model, system=RERANK_SYSTEM,
                                        messages=[{"role": "user", "content": f"Câu hỏi của khách: {query}\n\nCác đoạn:\n{listing}"}],
                                        schema=RERANK_SCHEMA, thinking_level="low", max_tokens=1500)
        scores = [0.0] * len(docs)
        for item in out.get("scores", []):
            i = item.get("index")
            if isinstance(i, int) and 0 <= i < len(docs):
                scores[i] = float(item.get("score", 0))
        return scores


def make_reranker() -> Reranker | None:
    s = get_settings()
    if s.rerank_provider.lower() == "gemini" and s.gemini_api_key:
        return GeminiReranker(s.rerank_model or s.gemini_router_model)
    return None


# ------------------------------------------------------------------ retriever
class Retriever:
    def __init__(self, chunks: list[Chunk], embedder: Embedder | None = None, store: VectorStore | None = None,
                 reranker: Reranker | None = None):
        self.chunks = chunks
        self.by_id = {c.id: c for c in chunks}
        self.embedder = embedder
        self.store = store or JsonVectorStore(None, self.by_id)
        self.reranker = reranker
        self.bm25 = BM25([c.text for c in chunks])
        self.indexed = 0

    @property
    def mode(self) -> str:
        """Ví dụ: "hybrid(pgvector+bm25)+rerank", "bm25"."""
        base = f"hybrid({self.store.name}+bm25)" if self.embedder and self.indexed else "bm25"
        return base + ("+rerank" if self.reranker else "")

    @property
    def model_tag(self) -> str | None:
        return _model_tag(self.embedder) if self.embedder else None

    def build_index(self) -> int:
        """Embed các chunk mới/thay đổi, xoá chunk không còn. Trả về số chunk vừa embed."""
        if not self.embedder:
            return 0
        tag = self.model_tag
        have = self.store.existing(tag)
        todo = [c for c in self.chunks if have.get(c.id) != c.hash]
        try:
            for i in range(0, len(todo), 100):
                batch = todo[i:i + 100]
                embs = self.embedder.embed([c.text for c in batch], input_type="document")
                self.store.upsert(tag, list(zip(batch, embs)))
        finally:
            # Dừng giữa chừng (hết quota): vẫn dùng phần đã embed; chunk chưa có vector vẫn tìm được bằng BM25
            self.store.prune(set(self.by_id))
            self.indexed = self.store.count(tag)
        return len(todo)

    def _bm25_candidates(self, query: str, k: int, doc_type: str | None, product: str | None) -> list[tuple[str, float]]:
        scored = [(c.id, s) for c, s in zip(self.chunks, self.bm25.scores(expand_query(query)))
                  if s > 0 and _passes_filter(c, doc_type, product)]
        return sorted(scored, key=lambda x: -x[1])[:k]

    def search(self, query: str, top_k: int = 4, doc_type: str | None = None, product: str | None = None,
               rerank: bool = True) -> list[dict]:
        from app.observability import tracing
        with tracing.observe("rag.search", as_type="retriever",
                             input={"query": query, "top_k": top_k, "doc_type": doc_type, "product": product},
                             metadata={"mode": self.mode, "rerank": bool(rerank and self.reranker)}) as obs:
            out = self._search(query, top_k, doc_type, product, rerank)
            obs.update(output=[{"id": r["id"], "source": r["source"], "doc_type": r["doc_type"], "score": r["score"],
                                "rerank_score": r["rerank_score"], "text": r["text"][:400]} for r in out])
        return out

    def _search(self, query: str, top_k: int, doc_type: str | None, product: str | None, rerank: bool) -> list[dict]:
        s = get_settings()
        n = max(s.retrieval_candidates, top_k)
        lists = [self._bm25_candidates(query, n, doc_type, product)]
        if self.embedder and self.indexed:
            try:
                qvec = embed_query_cached(self.embedder, query)
                lists.append(self.store.search(self.model_tag, qvec, n, doc_type, product))
            except EmbeddingUnavailable:
                pass  # đang ngắt mạch sau lỗi gần đây: dùng BM25, không log lặp lại
            except Exception:
                log.exception("Tìm theo vector thất bại, dùng BM25")
        # Reciprocal Rank Fusion
        fused: dict[str, float] = {}
        for lst in lists:
            for rank, (cid, _) in enumerate(lst):
                if cid in self.by_id:
                    fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
        ranked = sorted(fused.items(), key=lambda x: -x[1])
        results = [{"id": cid, "score": round(sc, 4), "rerank_score": None} for cid, sc in ranked]

        if rerank and self.reranker and results:
            head = results[:s.rerank_candidates]
            try:
                scores = self.reranker.rerank(query, [self.by_id[r["id"]].text for r in head])
                for r, sc in zip(head, scores):
                    r["rerank_score"] = round(sc, 2)
                head.sort(key=lambda r: -r["rerank_score"])
                head = [r for r in head if r["rerank_score"] >= s.rerank_min_score] or head[:1]
                results = head
            except Exception:
                log.exception("Rerank thất bại, giữ thứ tự RRF")

        from app.guardrails import strip_injections
        out = []
        for r in results[:top_k]:
            c = self.by_id[r["id"]]
            # Tài liệu (nhất là tài liệu cào từ web) là nội dung KHÔNG TIN CẬY: lược câu giống lệnh điều khiển bot trước khi
            # đưa cho LLM (chống prompt injection gián tiếp qua RAG)
            text, n = strip_injections(c.text)
            if n:
                log.warning("Đoạn tài liệu %s có %s câu giống lệnh điều khiển, đã lược", c.id, n)
            out.append({"id": c.id, "source": c.source, "doc_type": c.doc_type, "score": r["score"],
                        "rerank_score": r["rerank_score"], "url": c.meta.get("url"), "text": text,
                        **({"flagged_injection": n} if n else {})})
        return out


def make_store(chunks: dict[str, Chunk]) -> VectorStore:
    s = get_settings()
    choice = s.vector_store.lower()
    if choice in ("auto", "pgvector") and s.rag_database_url and s.rag_database_url != s.database_url:
        # Kho vector ở DB riêng (vd. runner đánh giá: dữ liệu nghiệp vụ trong bộ nhớ, nhưng vẫn tìm trên pgvector đã embed sẵn)
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        pool = ConnectionPool(s.rag_database_url, min_size=1, max_size=4, open=True, timeout=10,
                              kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
        return PgVectorStore(pool, s.embedding_dim)
    if choice in ("auto", "pgvector") and s.database_url:
        from app.persistence import get_persistence
        p = get_persistence()
        if p.pool:
            return PgVectorStore(p.pool, s.embedding_dim)
    if choice == "pgvector":
        log.warning("VECTOR_STORE=pgvector nhưng chưa có DATABASE_URL: dùng file JSON")
    return JsonVectorStore(s.data_dir / "index" / "rag_index.json", chunks)


RESUME_FALLBACK_S = 3600.0


def _resume_later(r: "Retriever", delay: float | None) -> None:
    """Luồng nền: chờ quota hồi rồi embed nốt các đoạn còn thiếu (lặp lại nếu vẫn hết quota)."""
    def run(wait: float) -> None:
        while True:
            time.sleep(min(max(wait, 60.0), 12 * 3600))
            try:
                n = r.build_index()
                log.info("Đã embed nốt %s đoạn còn thiếu: vector index đủ %s đoạn (%s)", n, r.indexed, r.mode)
                return
            except EmbeddingQuotaExceeded as e:
                wait = e.retry_after or RESUME_FALLBACK_S
                log.warning("Vẫn hết quota embedding (%s/%s đoạn), thử lại sau %.0f phút", r.indexed, len(r.chunks), wait / 60)
            except Exception:
                log.exception("Embed tiếp thất bại, thử lại sau 1 giờ")
                wait = RESUME_FALLBACK_S
    threading.Thread(target=run, args=((delay or RESUME_FALLBACK_S) + 30,), name="rag-resume-index", daemon=True).start()


@lru_cache
def get_retriever() -> Retriever:
    chunks = load_chunks()
    embedder = make_embedder()
    store = make_store({c.id: c for c in chunks}) if embedder else None
    r = Retriever(chunks, embedder, store, make_reranker())
    if embedder and not get_settings().rag_build_index:
        # chỉ dùng phần đã embed sẵn trong kho (vd. runner đánh giá): không gọi API embedding cho tài liệu
        r.indexed = store.count(r.model_tag)
        log.info("RAG: không dựng index (RAG_BUILD_INDEX=false), dùng %s đoạn đã có vector (%s)", r.indexed, r.mode)
    elif embedder:
        try:
            n = r.build_index()
            log.info("RAG index sẵn sàng: %s chunk, embed mới %s, kho %s, model %s", len(chunks), n, r.store.name, r.model_tag)
        except EmbeddingQuotaExceeded as e:
            # không phải lỗi hệ thống: phần đã embed vẫn tìm theo vector, phần còn lại theo BM25; tự embed tiếp khi quota hồi
            log.warning("Embedding hết quota: đã có vector cho %s/%s đoạn (%s). Tự embed tiếp sau %.0f phút",
                        r.indexed, len(chunks), r.mode, (e.retry_after or RESUME_FALLBACK_S) / 60)
            _resume_later(r, e.retry_after)
        except Exception:
            log.exception("Không tạo được vector index (đã có vector cho %s/%s đoạn, phần còn lại tìm bằng BM25)", r.indexed, len(chunks))
    else:
        log.warning("Chưa có GEMINI_API_KEY/VOYAGE_API_KEY: RAG chạy chế độ BM25 (chỉ tìm theo từ khoá)")
    return r
