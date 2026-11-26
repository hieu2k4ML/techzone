"""Phân tích khách hàng (dashboard → nhóm "Phân tích khách hàng"). Chỉ đọc; mọi endpoint cần đăng nhập nhân viên.
Tính toán chạy trong threadpool vì đọc nhiều bảng và tính bằng Python."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from app.auth import current_staff
from app.insights import complaints, journey, kg, satisfaction, snapshot, value

router = APIRouter(prefix="/admin/insights", tags=["insights"], dependencies=[Depends(current_staff)])


def _snap(fresh: bool):
    return snapshot.load(fresh=fresh)


@router.get("/graph")
async def graph(focus: str | None = None, depth: int = Query(2, ge=1, le=3), limit: int = Query(160, ge=10, le=400), fresh: bool = False):
    def run():
        g = kg.build(_snap(fresh))
        f = focus or kg.default_focus(g)
        if focus and focus not in g.nodes:
            raise HTTPException(404, "Không có đỉnh này trong đồ thị")
        return {"overview": kg.overview(g), **(kg.subgraph(g, f, depth, limit) if f else {"focus": None, "nodes": [], "edges": [], "truncated": False})}
    return await run_in_threadpool(run)


@router.get("/graph/search")
async def graph_search(q: str = Query(..., min_length=1, max_length=80)):
    return await run_in_threadpool(lambda: kg.search(kg.build(_snap(False)), q))


@router.get("/journeys")
async def journeys(days: int = Query(30, ge=1, le=365), limit: int = Query(30, ge=1, le=200), fresh: bool = False):
    return await run_in_threadpool(lambda: journey.overview(_snap(fresh), days, limit))


@router.get("/journeys/{user_id}")
async def journey_detail(user_id: str):
    def run():
        snap = _snap(False)
        j = journey.journey(snap, user_id)
        if not j["turns"]:
            raise HTTPException(404, "Hội thoại chưa có lượt nào")
        return j
    return await run_in_threadpool(run)


@router.get("/value")
async def customer_value(limit: int = Query(50, ge=1, le=500), fresh: bool = False):
    return await run_in_threadpool(lambda: value.clv_overview(_snap(fresh), limit))


@router.get("/forecast")
async def forecast(weeks: int = Query(12, ge=4, le=52), horizon: int = Query(4, ge=1, le=12), fresh: bool = False):
    return await run_in_threadpool(lambda: value.forecast(_snap(fresh), weeks, horizon))


@router.get("/priority")
async def priority(limit: int = Query(100, ge=1, le=500), fresh: bool = False):
    return await run_in_threadpool(lambda: value.priority_queue(_snap(fresh), limit))


@router.get("/complaints")
async def complaint_clusters(days: int = Query(60, ge=7, le=365), fresh: bool = False):
    return await run_in_threadpool(lambda: complaints.analyze(_snap(fresh), days))


@router.get("/satisfaction")
async def satisfaction_model(fresh: bool = False):
    return await run_in_threadpool(lambda: satisfaction.overview(_snap(fresh)))
