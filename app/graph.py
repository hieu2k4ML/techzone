"""Định nghĩa LangGraph.

    START -> cache_lookup ─(trúng semantic cache)──────────────────────────────────────────────┐
                 └-> router -> clarify ────────────────────────────────────────────────────────┤
                            -> guardrail (ngoài phạm vi / cố điều khiển bot: câu trả lời cố định) ┤
                            -> handoff ──────────────────────────────────────────────────────┤
                            -> supervisor_plan ─(trúng cache)───────────────────────────────────┤
                                  └-> [case | order | product | tech | refund | rag]* -> supervisor_review -> finalize -> END
                                                                                        └-> handoff -> finalize
    case = workflow Autonomous Case Resolution (Counterfactual + Action Gateway), do Supervisor chọn.
"""
from __future__ import annotations

import contextvars
import json
import logging
import time
from functools import lru_cache

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from app import agents
from app import gemini_llm
from app.analytics import new_turn_id
from app.data_store import get_store
from app.events import conversation_changed
from app.guardrails import mask_pii
from app.observability import tracing
from app.persistence import get_persistence
from app.semantic_cache import cacheable_question, get_cache
from app.state import SupportState, now_iso

log = logging.getLogger(__name__)

AGENT_NODES = {name: f"{name}_agent" for name in ["case", *agents.AGENT_ORDER]}
# Meta của lượt vừa chạy trong ngữ cảnh hiện tại (độ trễ, token, chi phí theo model / vai trò): runner đánh giá đọc lại
last_turn_meta: contextvars.ContextVar[dict | None] = contextvars.ContextVar("last_turn_meta", default=None)


NODE_TYPES = {"router": "chain", "supervisor_plan": "chain", "supervisor_review": "chain", "guardrail": "guardrail"}


def _node_output(node: str, upd: dict) -> dict:
    """Tóm tắt phần state node vừa đổi để ghi vào trace (tool / LLM đã có observation riêng nên không lặp lại)."""
    if node == "router":
        r = upd.get("router") or {}
        return {k: r.get(k) for k in ("intents", "entities", "sentiment", "urgency", "wants_human", "confidence", "guardrail",
                                      "clarifying_question", "error") if r.get(k) not in (None, [], {})}
    if node == "supervisor_plan":
        sup = upd.get("supervisor") or {}
        return {"plan": upd.get("plan"), "capabilities": sup.get("capabilities"), "workflow": sup.get("workflow"),
                "reason": sup.get("reason"), "cache_hit": bool(upd.get("cache_hit"))}
    if node.endswith("_agent"):
        r = (upd.get("agent_results") or {}).get(node.removesuffix("_agent")) or {}
        trace = r.get("trace") or []
        return {"draft": r.get("draft"), "error": r.get("error"), "tools": [t.get("tool") for t in trace],
                "tool_errors": sum(1 for t in trace if t.get("is_error")), "case_id": r.get("case_id"),
                "pending_approval": r.get("pending_approval")}
    if node == "supervisor_review":
        return {"review": upd.get("review"), "final_reply": upd.get("final_reply")}
    if node == "handoff":
        return {"ticket_id": upd.get("ticket_id"), "escalated": upd.get("escalated"), "reply": upd.get("final_reply")}
    if node == "cache_lookup":
        return {"cache_hit": upd.get("cache_hit")}
    return {"final_reply": upd.get("final_reply")} if upd.get("final_reply") else {}


def _traced(node: str, fn):
    """Mỗi node là một observation con của trace lượt chat; không có Langfuse thì gọi thẳng."""
    def run(state):
        with tracing.observe(f"node.{node}", as_type=NODE_TYPES.get(node, "agent" if node.endswith("_agent") else "span")) as obs:
            upd = fn(state)
            out = _node_output(node, upd if isinstance(upd, dict) else {})
            failed = out.get("error") or (node == "router" and (upd or {}).get("router", {}).get("error"))
            obs.update(output=out, level="WARNING" if failed else None)
            return upd
    run.__name__ = getattr(fn, "__name__", node)
    return run


def build_graph(checkpointer=None):
    g = StateGraph(SupportState)
    nodes = {"cache_lookup": agents.cache_lookup_node, "router": agents.router_node, "clarify": agents.clarify_node,
             "guardrail": agents.guardrail_node, "supervisor_plan": agents.supervisor_plan_node, "case_agent": agents.case_node,
             **{AGENT_NODES[name]: agents.make_specialist(name) for name in agents.AGENT_ORDER},
             "supervisor_review": agents.supervisor_review_node, "handoff": agents.handoff_node, "finalize": agents.finalize_node}
    for name, fn in nodes.items():
        g.add_node(name, _traced(name, fn))

    g.add_edge(START, "cache_lookup")
    g.add_conditional_edges("cache_lookup", agents.route_after_cache, ["router", "finalize"])
    g.add_conditional_edges("router", agents.route_after_router, ["clarify", "guardrail", "handoff", "supervisor_plan"])
    g.add_edge("clarify", "finalize")
    g.add_edge("guardrail", "finalize")

    def _next(state):
        step = agents.next_step(state)
        return AGENT_NODES.get(step, step)

    targets = list(AGENT_NODES.values()) + ["supervisor_review", "finalize"]
    g.add_conditional_edges("supervisor_plan", _next, targets)
    for node_name in AGENT_NODES.values():
        g.add_conditional_edges(node_name, _next, targets)

    g.add_conditional_edges("supervisor_review", agents.route_after_review, ["handoff", "finalize"])
    g.add_edge("handoff", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())


@lru_cache
def get_graph():
    """Graph dùng checkpointer theo cấu hình: PostgresSaver khi có DATABASE_URL, ngược lại lưu trong bộ nhớ."""
    return build_graph(get_persistence().checkpointer)


def record_conversation(user_id: str, channel: str, graph=None, escalated: bool = False) -> None:
    """Cập nhật bảng tóm tắt `conversations` từ state hiện tại của thread."""
    values = (graph or get_graph()).get_state({"configurable": {"thread_id": user_id}}).values
    msgs = values.get("messages", [])
    if not msgs:
        return
    get_persistence().conversations.touch(
        user_id, channel=channel, customer_id=values.get("customer_id"), last_message=msgs[-1]["content"][:500],
        last_role=msgs[-1]["role"], message_count=len(msgs), escalated=escalated)
    conversation_changed(user_id)


def link_customer(user_id: str, customer_id: str, channel: str, graph=None) -> None:
    """Gắn khách hàng đã xác thực (ví dụ chia sẻ SĐT trên Telegram) vào hội thoại; các lượt sau xem được đơn của mình."""
    graph = graph or get_graph()
    graph.update_state({"configurable": {"thread_id": user_id}},
                       {"customer_id": customer_id, "channel_user_id": user_id}, as_node="finalize")
    try:
        record_conversation(user_id, channel, graph)
    except Exception:
        log.exception("Không cập nhật được bảng conversations")


def append_message(user_id: str, message: dict, channel: str, graph=None) -> None:
    """Thêm tin vào hội thoại mà không chạy agent (tin nhân viên, hoặc tin khách khi nhân viên đang tiếp quản)."""
    graph = graph or get_graph()
    graph.update_state({"configurable": {"thread_id": user_id}},
                       {"messages": [{"ts": now_iso(), **message}], "channel_user_id": user_id}, as_node="finalize")
    try:
        record_conversation(user_id, channel, graph)
    except Exception:
        log.exception("Không cập nhật được bảng conversations")


def _mask(v: str) -> str:
    return "•••" + v[-3:] if len(v) > 3 else "•••"


def summarize_steps(results: dict) -> list[dict]:
    """Các bước tool mà từng agent đã gọi trong lượt (để nhân viên xem "suy luận"): tên tool, tham số rút gọn,
    thành công hay lỗi, và tài liệu tham chiếu nếu tool là tìm kiếm tri thức. SĐT được che."""
    steps = []
    for agent, r in results.items():
        for t in r.get("trace") or []:
            tool = t.get("tool") or ""
            if not tool or tool.startswith("_"):
                continue
            inp = {}
            for k, v in (t.get("input") or {}).items():
                if v in (None, "", []):
                    continue
                inp[k] = _mask(str(v)) if k == "phone" else (v if isinstance(v, (bool, int, float)) else str(v)[:80])
            refs, out = [], t.get("output")
            if isinstance(out, str) and out[:1] == "{":  # Tool.run trả JSON dạng chuỗi
                try:
                    out = json.loads(out)
                except ValueError:
                    out = None
            if isinstance(out, dict):
                for key in ("results", "articles"):
                    for h in out.get(key) or []:
                        if isinstance(h, dict) and h.get("source") and len(refs) < 5:
                            refs.append({"id": h.get("id"), "source": h["source"], "url": h.get("url")})
            steps.append({"agent": agent, "tool": tool, "input": inp, "ok": not t.get("is_error"), "refs": refs})
    return steps[:30]


# Tên hiển thị và việc đang làm của từng agent (thông báo tiến độ cho khách khi chat dạng stream)
AGENT_LABELS = {"order": "Agent Tra cứu đơn", "product": "Agent Tư vấn", "tech": "Agent Bảo hành", "refund": "Agent Đổi trả",
                "rag": "Agent Chính sách", "case": "Agent Xử lý yêu cầu"}
AGENT_ACTIVITY = {"order": "đang tra cứu đơn hàng", "product": "đang tìm sản phẩm phù hợp", "tech": "đang kiểm tra bảo hành và kỹ thuật",
                  "refund": "đang kiểm tra điều kiện đổi trả", "rag": "đang tra cứu chính sách", "case": "đang xử lý yêu cầu của anh/chị"}


def _agent_status(agent: str) -> dict:
    return {"stage": "agent", "agent": agent,
            "label": f"{AGENT_LABELS.get(agent, 'Agent ' + agent)} {AGENT_ACTIVITY.get(agent, 'đang xử lý')}"}


class _Progress:
    """Từ các cập nhật của graph (stream_mode="updates", phát ra khi một node chạy xong) suy ra bước kế tiếp đang chạy."""

    def __init__(self) -> None:
        self.plan: list[str] = []
        self.done: set[str] = set()

    def after(self, node: str, upd: dict | None) -> dict | None:
        upd = upd or {}
        if node == "cache_lookup":
            return {"stage": "cache", "label": "Đã có sẵn câu trả lời"} if upd.get("cache_hit") else \
                {"stage": "router", "label": "Đang phân tích câu hỏi"}
        if node == "router":
            return {"stage": "plan", "label": "Supervisor đang lên kế hoạch xử lý"}
        if node == "supervisor_plan":
            if upd.get("cache_hit"):
                return {"stage": "cache", "label": "Đã có sẵn câu trả lời"}
            self.plan = list(upd.get("plan") or [])
            return self._next()
        if node.endswith("_agent"):
            self.done.add(node.removesuffix("_agent"))
            return self._next()
        if node == "supervisor_review":
            return {"stage": "compose", "label": "Đang hoàn thiện câu trả lời"}
        if node == "handoff":
            return {"stage": "handoff", "label": "Đang chuyển cho nhân viên"}
        return None

    def _next(self) -> dict:
        for agent in self.plan:
            if agent not in self.done:
                return _agent_status(agent)
        return {"stage": "review", "label": "Supervisor đang kiểm tra câu trả lời"}


def _run_graph(graph, inp: dict, config: dict, on_progress) -> dict:
    if on_progress is None:
        return graph.invoke(inp, config)
    progress = _Progress()
    for chunk in graph.stream(inp, config, stream_mode="updates"):
        for node, upd in (chunk or {}).items():
            status = progress.after(node, upd if isinstance(upd, dict) else None)
            if status:
                try:
                    on_progress(status)
                except Exception:  # báo tiến độ lỗi không được làm hỏng lượt chat
                    log.exception("on_progress failed")
    return graph.get_state(config).values


def chat(user_id: str, text: str, graph=None, channel: str = "web", customer_id: str | None = None, on_progress=None) -> dict:
    """Xử lý một tin nhắn. thread_id = user_id (web_xxx, tg_<chat_id>) nên mỗi khách có hội thoại riêng.

    Nhân viên đang tiếp quản (mode='staff'): chỉ lưu tin của khách, bot không trả lời (paused=True).
    on_progress(status): gọi mỗi khi chuyển bước (phân tích, agent nào đang làm, kiểm duyệt...) để khung chat hiện tiến độ.
    """
    graph = graph or get_graph()
    p = get_persistence()
    conv = p.conversations.get(user_id) or {}
    if conv.get("mode") == "staff":
        append_message(user_id, {"role": "user", "content": text}, channel, graph)
        return {"reply": "", "paused": True, "guardrail": None, "suggest_handoff": False, "assigned_to": conv.get("assigned_to"), "intents": None, "agents": [],
                "escalated": False, "ticket_id": None, "customer_id": conv.get("customer_id"), "turn_id": None}

    config = {"configurable": {"thread_id": user_id}, "recursion_limit": 25}
    turn_id = new_turn_id()
    inp: dict = {"messages": [{"role": "user", "content": text, "ts": now_iso()}], "channel_user_id": user_id, "turn_id": turn_id}
    if customer_id:  # khách đã đăng nhập tài khoản (hội thoại cus_<mã khách>)
        inp["customer_id"] = customer_id
    if customer_id:
        inp["verification"] = "account"
    # Trace gốc của lượt (Langfuse): session = hội thoại, trace_id sinh từ turn_id (request_id)
    with tracing.turn(turn_id, session_id=user_id, user_id=customer_id, channel=channel, text=text, tags=["bot:support"]) as root:
        result, meta = _process_turn(graph, inp, config, on_progress, user_id, channel, text, turn_id, p)
        last_turn_meta.set(meta)
        root.update(output={k: result.get(k) for k in ("reply", "intents", "agents", "escalated", "ticket_id", "guardrail",
                                                       "suggest_handoff", "cache_hit", "case_id")},
                    metadata=meta, level="WARNING" if meta.get("errors") else None)
    return result


def _process_turn(graph, inp: dict, config: dict, on_progress, user_id: str, channel: str, text: str, turn_id: str, p) -> tuple[dict, dict]:
    usage = gemini_llm.start_usage()
    started = time.perf_counter()
    out = _run_graph(graph, inp, config, on_progress)
    latency_ms = int((time.perf_counter() - started) * 1000)
    router = out.get("router", {})
    results = out.get("agent_results", {})
    sup = out.get("supervisor") or {}
    cache_hit = out.get("cache_hit")
    review = out.get("review") or {}
    errors = ([f"router:{router['error']}"] if router.get("error") else []) + \
        [f"agent:{name}:{r['error']}" for name, r in results.items() if r.get("error")] + \
        (["supervisor_failed"] if review.get("escalate_reason") == "supervisor_failed" else [])
    shown_agents = list(results) or (cache_hit or {}).get("agents") or []
    steps = summarize_steps(results)
    if sup.get("reason"):
        steps.insert(0, {"agent": "supervisor", "tool": "supervisor.plan", "ok": True, "refs": [],
                         "input": {"capabilities": ", ".join(sup.get("capabilities") or []) or "-", "reason": sup["reason"][:300]}})
    if cache_hit:
        steps.append({"agent": "cache", "tool": "semantic_cache", "ok": True, "refs": [],
                      "input": {"mode": cache_hit["mode"], "similarity": cache_hit["similarity"], "stage": cache_hit.get("stage"),
                                "cached_question": (cache_hit.get("question") or "")[:120]}})
    try:
        record_conversation(user_id, channel, graph, escalated=out.get("escalated", False))
    except Exception:  # không để lỗi ghi bảng tóm tắt làm hỏng câu trả lời cho khách
        log.exception("Không cập nhật được bảng conversations")
    answered = True if cache_hit else review.get("answered") if isinstance(review.get("answered"), bool) else None
    try:
        p.analytics.record_turn({
            "turn_id": turn_id, "user_id": user_id, "channel": channel, "intents": router.get("intents") or [],
            "agents": shown_agents, "escalated": out.get("escalated", False), "ticket_id": out.get("ticket_id"),
            "latency_ms": latency_ms, "failed": bool(errors) and not cache_hit,
            "tokens": usage["total"] or None, "llm_calls": usage["calls"], "steps": steps,
            "confidence": router.get("confidence") if isinstance(router.get("confidence"), (int, float)) else None,
            "question": mask_pii(text)[:500], "answered": answered, "errors": errors, "cache_hit": bool(cache_hit),
            "workflow": sup.get("workflow"), "customer_id": out.get("customer_id"),
            "sentiment": router.get("sentiment"), "urgency": router.get("urgency"),
        })
    except Exception:
        log.exception("Không ghi được thống kê lượt chat")
    _maybe_cache(text, out, results, review, sup)
    meta = {"latency_ms": latency_ms, "tokens": usage["total"], "llm_calls": usage["calls"], "cost_usd": usage["cost_usd"],
            "by_model": usage["by_model"], "by_role": usage["by_role"], "errors": errors, "workflow": sup.get("workflow"),
            "plan": out.get("plan"), "answered": answered}
    return {
        "reply": out["final_reply"],
        "guardrail": router.get("guardrail"),
        "paused": False,
        "assigned_to": None,
        "intents": router.get("intents"),
        "agents": shown_agents,
        "escalated": out.get("escalated", False),
        "ticket_id": out.get("ticket_id"),
        "customer_id": out.get("customer_id"),
        "turn_id": turn_id,
        "suggest_handoff": agents.suggest_handoff(out),
        "cache_hit": bool(cache_hit),
        "case_id": (results.get("case") or {}).get("case_id"),
    }, meta


def _maybe_cache(text: str, out: dict, results: dict, review: dict, sup: dict) -> None:
    """Lưu câu trả lời vào semantic cache khi chắc chắn không phụ thuộc người hỏi: câu hỏi chính sách thuần, chỉ Knowledge
    Agent trả lời, trả lời được, không chuyển nhân viên, không lỗi, không nhắc vấn đề riêng của khách, không chứa tên khách."""
    router = out.get("router") or {}
    if out.get("cache_hit") or out.get("escalated") or set(router.get("intents") or []) != {"policy_faq"} or list(results) != ["rag"]:
        return
    if review.get("answered") is not True or review.get("escalate_reason") or any(r.get("error") for r in results.values()):
        return
    if sup.get("proactive_notes") or not cacheable_question(text):
        return
    reply = out.get("final_reply") or ""
    name = get_store().customer_name(out.get("customer_id")) or ""
    if any(len(part) > 2 and part in reply for part in name.split()):
        return  # câu trả lời có tên khách: không dùng chung được
    refs = [r for s in summarize_steps(results) for r in s.get("refs") or []][:5]
    get_cache().put("support_faq", text, reply, {"intents": ["policy_faq"], "agents": ["rag"], "refs": refs})
