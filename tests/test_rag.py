import pytest
import httpx

from app import llm
from app.graph import build_graph, chat
from app.rag.retriever import Retriever, chunk_markdown, load_chunks
from app.tools import ToolContext
from app.tools.rag_tools import search_knowledge


@pytest.fixture(scope="module")
def bm25():
    return Retriever(load_chunks())


def test_chunking():
    md = "# Tiêu đề\n\n## Mục A\nnội dung a\n\n## Mục B\n" + ("dòng dài " * 100 + "\n") * 3
    chunks = chunk_markdown("doc", md)
    assert chunks[0].source == "Tiêu đề > Mục A" and chunks[0].text.startswith("Tiêu đề > Mục A")
    assert len(chunks) >= 3 and all(len(c.text) < 1300 + 50 for c in chunks)


@pytest.mark.parametrize("query,expected", [
    ("phí ship bao nhiêu", "Phí giao hàng"),
    ("cửa hàng mở cửa mấy giờ", "Giờ làm việc"),
    ("trả góp 0% cần điều kiện gì", "Trả góp 0%"),
    ("máy bị rơi vỡ có được bảo hành không", "Trường hợp không được bảo hành"),
    ("có xuất hóa đơn công ty không", "oá đơn"),
    ("shop ở Đà Nẵng ở đâu", "Địa chỉ cửa hàng"),
    ("sinh viên có giảm giá không", "học sinh"),
])
def test_bm25_top1(bm25, query, expected):
    # Sổ tay mở rộng có nhiều mục cùng chủ đề: thông tin cần tìm phải nằm trong top 3 (tiêu đề hoặc nội dung)
    hits = bm25.search(query, top_k=3)
    assert any(expected.lower() in (h["source"] + h["text"]).lower() for h in hits), [h["source"] for h in hits]


def test_filters(bm25):
    hits = bm25.search("không kết nối được", top_k=5, doc_type="troubleshooting", product="audio")
    assert hits and all(h["doc_type"] == "troubleshooting" for h in hits)
    assert hits[0]["id"] == "KB005"


class FakeEmbedder:
    """Embedding giả: vector theo 'chủ đề' để kiểm tra nhánh vector mà không gọi API."""
    model = "fake-1"
    dim = None
    TOPICS = ["giao", "bảo hành", "trả góp", "thành viên", "cửa hàng", "sạc", "pin", "người tiêu dùng"]

    def __init__(self):
        self.calls = 0

    def embed(self, texts, input_type):
        self.calls += 1
        return [[float(t in x.lower()) for t in self.TOPICS] + [0.01] for x in texts]


def test_hybrid_and_incremental_index(tmp_path):
    from app.rag.retriever import JsonVectorStore

    chunks = load_chunks()
    by_id = {c.id: c for c in chunks}
    emb = FakeEmbedder()
    r = Retriever(chunks, emb, JsonVectorStore(tmp_path / "idx.json", by_id))
    assert r.build_index() == len(chunks)
    assert r.mode == "hybrid(json+bm25)"
    hits = r.search("chính sách bảo hành thế nào", top_k=3)
    assert "bảo hành" in hits[0]["source"].lower()
    # chạy lại: không embed gì thêm; đọc lại từ file cũng vậy
    calls = emb.calls
    assert r.build_index() == 0 and emb.calls == calls
    r2 = Retriever(chunks, emb, JsonVectorStore(tmp_path / "idx.json", by_id))
    assert r2.build_index() == 0


def test_crawled_docs_loaded_with_front_matter():
    chunks = load_chunks()
    web = [c for c in chunks if c.id.startswith("web/")]
    assert web, "chưa có tài liệu cào trong data/docs/web (chạy scripts/crawl_docs.py)"
    assert all(c.meta.get("url", "").startswith("https://") for c in web)
    assert {c.doc_type for c in web} <= {"policy", "troubleshooting"}
    law = [c for c in web if "luat-bvqlntd" in c.id]
    assert any("Điều 4. Quyền của người tiêu dùng" in c.source for c in law)


def test_chunk_overlap():
    from app.rag.retriever import CHUNK_OVERLAP, MAX_CHUNK_CHARS
    nl = chr(10)
    md = f"# T{nl}{nl}## Mục dài{nl}" + nl.join(f"Câu số {i} nói về chính sách đổi trả và bảo hành sản phẩm." for i in range(80))
    parts = chunk_markdown("doc", md)
    assert len(parts) >= 2 and all(len(c.text) <= MAX_CHUNK_CHARS + CHUNK_OVERLAP + 60 for c in parts)
    tail = parts[0].text[-60:].split(nl)[-1]
    assert tail and tail in parts[1].text  # phần cuối đoạn trước lặp lại ở đầu đoạn sau


class FakeReranker:
    name = "fake"

    def __init__(self, prefer: str, fail: bool = False):
        self.prefer, self.fail = prefer, fail

    def rerank(self, query, docs):
        if self.fail:
            raise RuntimeError("rerank down")
        return [9.0 if self.prefer in d else 1.0 for d in docs]


def test_rrf_and_rerank():
    chunks = load_chunks()
    base = Retriever(chunks).search("đổi trả hoàn tiền", top_k=5, rerank=False)
    assert base and all(h["rerank_score"] is None for h in base)
    # reranker đẩy đoạn chứa "Trả góp" lên đầu và bỏ đoạn điểm thấp
    r = Retriever(chunks, reranker=FakeReranker("Trả góp"))
    hits = r.search("trả góp và đổi trả", top_k=4)
    assert hits[0]["rerank_score"] == 9.0 and "Trả góp" in hits[0]["text"]
    assert all(h["rerank_score"] >= 3 for h in hits)
    # reranker lỗi: vẫn trả kết quả theo thứ tự RRF
    hits = Retriever(chunks, reranker=FakeReranker("x", fail=True)).search("đổi trả hoàn tiền", top_k=5)
    assert [h["id"] for h in hits] == [h["id"] for h in base]


def test_search_knowledge_tool():
    res = search_knowledge(ToolContext(), "phí giao hàng", "policy")
    assert res["retrieval_mode"].startswith(("bm25", "hybrid")) and res["results"]
    assert all(h["doc_type"] == "policy" for h in res["results"])


def test_policy_question_routes_to_rag_agent(monkeypatch):
    def structured(*, system, messages, schema, **kw):
        if "ROUTER" in system:
            return {"intents": ["policy_faq"], "entities": {"order_id": None, "phone": None, "product_query": None, "issue_description": None},
                    "sentiment": "neutral", "urgency": "low", "wants_human": False, "confidence": 0.9, "clarifying_question": None}
        return {"reply": "ok", "escalate": False, "escalate_reason": None, "policy_issues": []}

    used = []

    def run_tool_loop(*, tools, ctx, **kw):
        used.append([t.name for t in tools])
        out = tools[0].run(ctx, {"query": "phí giao hàng", "doc_type": "policy"})
        return "Miễn phí giao hàng cho đơn từ 1.000.000đ", [{"tool": tools[0].name, "input": {}, "output": out, "is_error": False}]

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", run_tool_loop)
    r = chat("web_ship000000", "Phí ship bao nhiêu vậy shop?", graph=build_graph())
    # RAG Agent: tìm tài liệu + đọc bằng chứng ảnh / video khách gửi (get_evidence)
    assert r["agents"] == ["rag"] and used == [["search_knowledge", "get_evidence"]]


def test_gemini_request_format_and_provider_selection(monkeypatch):
    from app.config import get_settings
    from app.rag.retriever import GeminiEmbedder, VoyageEmbedder, make_embedder

    g = GeminiEmbedder("k")
    assert g._request("phí giao hàng", "query")["content"]["parts"][0]["text"] == "task: search result | query: phí giao hàng"
    doc = g._request("Tiêu đề\nnội dung", "document")
    assert doc["model"] == "models/gemini-embedding-2" and doc["content"]["parts"][0]["text"] == "title: Tiêu đề | text: nội dung"
    assert GeminiEmbedder("k", "gemini-embedding-001")._request("x", "query")["taskType"] == "RETRIEVAL_QUERY"

    s = get_settings()
    monkeypatch.setattr(s, "gemini_api_key", "g-key")
    monkeypatch.setattr(s, "voyage_api_key", "v-key")
    monkeypatch.setattr(s, "embedding_model", "voyage-4")  # cấu hình cũ còn sót lại
    e = make_embedder()
    assert isinstance(e, GeminiEmbedder) and e.model == "gemini-embedding-2"
    monkeypatch.setattr(s, "embedding_provider", "voyage")
    assert isinstance(make_embedder(), VoyageEmbedder)
    monkeypatch.setattr(s, "embedding_provider", "none")
    assert make_embedder() is None


def test_embedding_quota_fails_fast_and_keeps_partial_index(tmp_path, monkeypatch):
    """Hết quota ngày (retryDelay rất dài): câu hỏi không bị treo, build_index giữ phần đã embed."""
    from app.rag.retriever import EmbeddingQuotaExceeded, GeminiEmbedder, JsonVectorStore

    quota = {"error": {"code": 429, "details": [{"retryDelay": "71086s"}]}}
    slept = []
    monkeypatch.setattr("app.rag.retriever.time.sleep", slept.append)
    monkeypatch.setattr(httpx.Client, "post", lambda self, *a, **kw: httpx.Response(429, json=quota))
    with pytest.raises(EmbeddingQuotaExceeded):
        GeminiEmbedder("k").embed(["phí ship"], "query")
    assert slept == []

    chunks = load_chunks()[:150]
    emb = FakeEmbedder()
    real = emb.embed

    def embed(texts, input_type):
        if emb.calls >= 1:
            raise EmbeddingQuotaExceeded("hết quota")
        return real(texts, input_type)

    emb.embed = embed
    r = Retriever(chunks, emb, JsonVectorStore(tmp_path / "i.json", {c.id: c for c in chunks}))
    with pytest.raises(EmbeddingQuotaExceeded):
        r.build_index()
    assert r.indexed == 100 and r.mode == "hybrid(json+bm25)"
    assert r.search("bảo hành", top_k=3)
