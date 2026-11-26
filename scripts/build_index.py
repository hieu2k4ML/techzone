"""Tạo/cập nhật vector index cho RAG Agent (cần GEMINI_API_KEY hoặc VOYAGE_API_KEY trong .env).

Chạy lại mỗi khi sửa tài liệu (data/docs, data/docs/web do crawl_docs.py cào, data/kb.json); chỉ các đoạn thay đổi
mới được embed lại. Có DATABASE_URL thì vector lưu vào pgvector (bảng rag_chunks), không thì data/index/rag_index.json.
    python scripts/build_index.py
    python scripts/build_index.py --query "trả góp 0% cần gì"     # thử truy vấn
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.rag.retriever import EmbeddingQuotaExceeded, Retriever, load_chunks, make_embedder, make_reranker, make_store  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--query")
    ap.add_argument("--no-rerank", action="store_true")
    args = ap.parse_args()
    s = get_settings()
    chunks = load_chunks()
    docs = {c.meta.get("doc", c.id) for c in chunks}
    print(f"{len(chunks)} đoạn từ {len(docs)} tài liệu (data/docs, data/docs/web, data/kb.json)")
    embedder = make_embedder()
    if not embedder:
        print("Chưa có GEMINI_API_KEY/VOYAGE_API_KEY trong .env, bỏ qua bước embedding (RAG sẽ chạy chế độ BM25).")
    store = make_store({c.id: c for c in chunks}) if embedder else None
    r = Retriever(chunks, embedder, store, make_reranker())
    if embedder:
        try:
            n = r.build_index()
            print(f"Đã embed {n} đoạn mới/thay đổi bằng {r.model_tag}. Kho vector: {r.store.name} ({r.indexed} đoạn)")
        except EmbeddingQuotaExceeded as e:
            print(f"{e}. Đã lưu {r.indexed}/{len(chunks)} đoạn; chạy lại script khi quota hồi để embed tiếp "
                  "(đoạn chưa có vector vẫn tìm được bằng BM25).")
    if args.query:
        print()
        print(f"Chế độ: {r.mode}")
        print(f"Truy vấn: {args.query}")
        for h in r.search(args.query, top_k=s.rag_top_k, rerank=not args.no_rerank):
            rr = f" rerank={h['rerank_score']}" if h["rerank_score"] is not None else ""
            print(f"  [rrf={h['score']:.4f}{rr}] {h['source']}")


if __name__ == "__main__":
    main()
