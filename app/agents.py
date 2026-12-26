"""Các node của graph: Router, Supervisor (lập kế hoạch + kiểm duyệt), 4 agent chuyên môn, handoff."""
from __future__ import annotations

import json
import logging

from app import guardrails, llm, prompts, supervisor
from app.config import get_settings
from app.data_store import get_store
from app.semantic_cache import get_cache
from app.state import SupportState, now_iso
from app.tools import ORDER_TOOLS, PRODUCT_TOOLS, RAG_TOOLS, REFUND_TOOLS, TECH_TOOLS, ToolContext
from app.workflows import case_resolution, proactive

log = logging.getLogger(__name__)
HISTORY_TURNS = 10  # số message gần nhất đưa vào ngữ cảnh

AGENT_ORDER = supervisor.AGENT_ORDER
INTENT_TO_AGENT = supervisor.INTENT_TO_AGENT
TURN_RESET = {"plan": [], "agent_results": {}, "review": {}, "final_reply": "", "escalated": False, "ticket_id": None,
              "supervisor": {}, "cache_hit": None}

SPECIALISTS = {
    "order": (prompts.ORDER_AGENT, ORDER_TOOLS),
    "product": (prompts.PRODUCT_AGENT, PRODUCT_TOOLS),
    "tech": (prompts.TECH_AGENT, TECH_TOOLS),
    "refund": (prompts.REFUND_AGENT, REFUND_TOOLS),
    "rag": (prompts.RAG_AGENT, RAG_TOOLS),
}


def _history(state: SupportState) -> list[dict]:
    return state.get("messages", [])[-HISTORY_TURNS:]


def _transcript(msgs: list[dict]) -> str:
    names = {"user": "Khách", "assistant": "Trợ lý", "staff": "Nhân viên"}
    return "\n".join(f"{names.get(m['role'], 'Trợ lý')}: {m['content']}" for m in msgs)


def _session_info(state: SupportState) -> str:
    s = get_settings()
    cid = state.get("customer_id")
    if cid:
        who = f"Khách đã xác thực: {get_store().customer_name(cid)} (mã {cid})."
    else:
        who = "Khách CHƯA xác thực (cần SĐT đặt hàng khi tra cứu đơn)."
    try:  # bằng chứng ảnh / video khách đã gửi trong hội thoại (mã + loại + trạng thái đối chiếu), chi tiết qua tool get_evidence
        from app.evidence.service import context_line
        evidence = context_line(state.get("channel_user_id"))
    except Exception:
        log.exception("Không đọc được bằng chứng của hội thoại")
        evidence = ""
    return f"Thời điểm hiện tại: {s.now():%Y-%m-%d %H:%M}. {who}{evidence}"


def _last_user_text(state: SupportState) -> str:
    msgs = state.get("messages") or []
    return msgs[-1]["content"] if msgs and msgs[-1].get("role") == "user" else ""


def _cache_router(meta: dict) -> dict:
    return {"intents": meta.get("intents") or ["policy_faq"], "entities": {"order_id": None, "phone": None, "product_query": None,
            "issue_description": None}, "sentiment": "neutral", "urgency": "normal", "wants_human": False, "confidence": 1.0,
            "clarifying_question": None, "cached": True}


# ---------------------------------------------------------------- Semantic cache (trước Router)
def cache_lookup_node(state: SupportState) -> dict:
    """Câu hỏi trùng (hoặc rất gần, nếu có embedding) một câu chính sách đã trả lời: dùng lại câu trả lời, không gọi Router,
    agent hay Supervisor. Chỉ áp dụng cho câu tự đứng được, không có dữ liệu cá nhân, và hội thoại không có ca đang chờ khách."""
    text = _last_user_text(state)
    if not text or guardrails.check_input(text) or case_resolution.open_case_for(state.get("channel_user_id")):
        return {"cache_hit": None}
    hit = get_cache().lookup("support_faq", text, strict=True)
    if not hit:
        return {"cache_hit": None}
    return {**TURN_RESET, "router": _cache_router(hit["meta"]), "final_reply": hit["answer"],
            "cache_hit": {k: hit[k] for k in ("mode", "similarity", "question", "id")} | {"agents": hit["meta"].get("agents") or ["rag"], "stage": "before_router"},
            "supervisor": {"capabilities": ["semantic_cache"], "workflow": None, "plan": [],
                           "reason": f"Câu hỏi trùng câu chính sách đã trả lời ({hit['mode']}, độ giống {hit['similarity']}) → dùng lại, bỏ qua Router và agent"}}


def route_after_cache(state: SupportState) -> str:
    return "finalize" if state.get("cache_hit") else "router"


# ---------------------------------------------------------------- Router
def router_node(state: SupportState) -> dict:
    msgs = _history(state)
    reset = dict(TURN_RESET)
    last = msgs[-1]["content"] if msgs and msgs[-1]["role"] == "user" else ""
    blocked = guardrails.check_input(last)
    if blocked:  # chặn bằng code trước khi gọi LLM
        return {"router": {"intents": ["other"], "entities": {}, "sentiment": "neutral", "urgency": "low", "wants_human": False,
                           "confidence": 1.0, "clarifying_question": None, "blocked": blocked}, **reset}
    content = f"{_session_info(state)}\n\nHội thoại (tin cuối là tin mới nhất cần phân loại):\n{_transcript(msgs)}"
    try:
        result = llm.structured(role="router", system=prompts.ROUTER,
                                messages=[{"role": "user", "content": content}], schema=prompts.ROUTER_SCHEMA, max_tokens=2000)
    except Exception:
        log.exception("Router failed")
        result = {"intents": ["other"], "entities": {}, "sentiment": "neutral", "urgency": "normal",
                  "wants_human": False, "confidence": 0.0, "clarifying_question": None, "error": "router_failed"}
    # reset dữ liệu của lượt
    return {"router": result, **reset}


def route_after_router(state: SupportState) -> str:
    r = state["router"]
    if r.get("blocked"):
        return "guardrail"
    if r.get("error"):
        # Router (LLM) lỗi: câu không dính gì tới cửa hàng thì vẫn từ chối như câu ngoài lề, không tạo phiếu cho nhân viên
        msgs = state.get("messages") or []
        last = msgs[-1]["content"] if msgs and msgs[-1].get("role") == "user" else ""
        if last and (guardrails.is_greeting(last) or not guardrails.is_store_related(last)):
            return "guardrail"
        return "handoff"
    if r.get("wants_human"):
        return "handoff"
    # Tin mơ hồ ("alo", "giúp với") thì hỏi lại trước; chỉ từ chối khi Router chắc chắn là ngoài phạm vi
    if r.get("confidence", 1) < 0.6 and r.get("clarifying_question"):
        return "clarify"
    if guardrails.is_off_topic(r):
        return "guardrail"
    return "supervisor_plan"


def clarify_node(state: SupportState) -> dict:
    return {"final_reply": state["router"]["clarifying_question"]}


def guardrail_node(state: SupportState) -> dict:
    """Câu trả lời cố định, không gọi LLM: bot chỉ hỗ trợ khách hàng của cửa hàng."""
    reason = state["router"].get("blocked") or "off_topic"
    msgs = state.get("messages") or []
    last = msgs[-1]["content"] if msgs and msgs[-1].get("role") == "user" else ""
    if reason == "off_topic" and guardrails.is_greeting(last):
        reason = "greeting"
    reply = {"prompt_injection": guardrails.injection_reply(), "greeting": guardrails.greeting_reply()}.get(reason) or guardrails.off_topic_reply()
    return {"final_reply": reply, "router": {**state["router"], "guardrail": reason}}


# ---------------------------------------------------------------- Supervisor: lập kế hoạch
def supervisor_plan_node(state: SupportState) -> dict:
    """Supervisor chọn capability cho lượt này (app/supervisor.py) và ghi lý do. Câu hỏi chính sách thuần thì thử semantic
    cache (khớp gần nghĩa) trước khi gọi Knowledge Agent."""
    decision = supervisor.plan(state)
    update: dict = {"plan": decision["plan"], "supervisor": {k: v for k, v in decision.items() if k != "cacheable"}}
    if decision["cacheable"]:
        hit = get_cache().lookup("support_faq", _last_user_text(state))
        if hit:
            update.update(plan=[], final_reply=hit["answer"],
                          cache_hit={k: hit[k] for k in ("mode", "similarity", "question", "id")} | {"agents": hit["meta"].get("agents") or ["rag"], "stage": "after_router"},
                          supervisor={**update["supervisor"], "plan": [], "capabilities": ["semantic_cache"],
                                      "reason": decision["reason"] + f"; câu hỏi gần nghĩa câu đã trả lời ({hit['mode']}, độ giống {hit['similarity']}) → dùng lại câu trả lời"})
    return update


def next_step(state: SupportState) -> str:
    if state.get("cache_hit"):
        return "finalize"
    done = state.get("agent_results", {})
    for agent in state.get("plan", []):
        if agent not in done:
            return agent
    return "supervisor_review"


# ---------------------------------------------------------------- Autonomous Case Resolution
def case_node(state: SupportState) -> dict:
    try:
        result = case_resolution.run(state)
    except Exception as e:
        log.exception("Case resolution failed")
        result = {"draft": "", "trace": [], "error": type(e).__name__, "case_id": None}
    update: dict = {"agent_results": {**state.get("agent_results", {}), "case": result}}
    if result.get("customer_id") and result["customer_id"] != state.get("customer_id"):
        update["customer_id"] = result["customer_id"]  # khách vừa xác thực bằng SĐT trong workflow
        update["verification"] = result.get("verification") or "phone"
    return update


# ---------------------------------------------------------------- Agent chuyên môn
def make_specialist(name: str):
    system, tools = SPECIALISTS[name]

    def node(state: SupportState) -> dict:
        s = get_settings()
        ctx = ToolContext(customer_id=state.get("customer_id"), channel_user_id=state.get("channel_user_id"),
                          verification=state.get("verification"))
        prior = {k: v["draft"] for k, v in state.get("agent_results", {}).items() if v.get("draft")}
        brief = (
            f"{_session_info(state)}\n"
            f"Phân loại của Router: {json.dumps(state['router'], ensure_ascii=False)}\n"
            + (f"Kết quả của agent khác ở lượt này: {json.dumps(prior, ensure_ascii=False)}\n" if prior else "")
            + f"\nHội thoại:\n{_transcript(_history(state))}\n\n"
            "Hãy xử lý phần việc thuộc vai trò của bạn cho tin nhắn mới nhất và viết bản nháp câu trả lời."
        )
        try:
            draft, trace = llm.run_tool_loop(role="rag" if name == "rag" else "agent", system=system,
                                             messages=[{"role": "user", "content": brief}], tools=tools,
                                             ctx=ctx, max_steps=s.max_agent_steps)
            error = None if draft else "empty_draft"
        except Exception as e:
            log.exception("Agent %s failed", name)
            draft, trace, error = "", [], f"{type(e).__name__}"
        results = {**state.get("agent_results", {}), name: {"draft": draft, "trace": trace, "error": error}}
        update: dict = {"agent_results": results}
        if ctx.customer_id and ctx.customer_id != state.get("customer_id"):
            update["customer_id"] = ctx.customer_id  # khách vừa xác thực bằng SĐT
            update["verification"] = ctx.verification or "phone"
        return update

    node.__name__ = f"{name}_agent"
    return node


# ---------------------------------------------------------------- Supervisor: kiểm duyệt
def supervisor_review_node(state: SupportState) -> dict:
    s = get_settings()
    results = state.get("agent_results", {})
    payload = {
        agent: {"draft": r["draft"], "error": r["error"],
                "tool_log": [{"tool": t["tool"], "input": t.get("input"), "is_error": t["is_error"],
                              "output": (t["output"] if isinstance(t["output"], str) else json.dumps(t["output"], ensure_ascii=False, default=str))[:3000]}
                             for t in r["trace"]]}
        for agent, r in results.items()
    }
    notes = (state.get("supervisor") or {}).get("proactive_notes") or []
    content = (
        f"{_session_info(state)}\n"
        f"Phân loại của Router: {json.dumps(state['router'], ensure_ascii=False)}\n"
        f"Quyết định của Supervisor: {(state.get('supervisor') or {}).get('reason', '')}\n\n"
        f"Hội thoại:\n{_transcript(_history(state))}\n\n"
        f"Bản nháp và nhật ký tool của các agent:\n{json.dumps(payload, ensure_ascii=False) if payload else '(không có agent nào được gọi)'}"
        + (f"\n\nVấn đề phát hiện chủ động liên quan khách (nhắc 1 câu ở cuối câu trả lời): "
           f"{json.dumps([n['customer_text'] for n in notes], ensure_ascii=False)}" if notes else "")
    )
    try:
        review = llm.structured(role="supervisor", system=prompts.SUPERVISOR,
                                messages=[{"role": "user", "content": content}], schema=prompts.SUPERVISOR_SCHEMA)
    except Exception:
        log.exception("Supervisor review failed")
        drafts = [r["draft"] for r in results.values() if r.get("draft")]
        chitchat = not results and set(state["router"].get("intents") or []) <= {"chitchat"}
        if drafts:
            base = drafts
        elif chitchat:  # chào hỏi / cảm ơn: không cần agent nên không phải lỗi
            base = [guardrails.greeting_reply()]
        else:
            base = ["Dạ, em xin lỗi, hiện em chưa xử lý được yêu cầu này. Anh/chị bấm nút chuyển nhân viên bên dưới, "
                    "nhân viên sẽ hỗ trợ trực tiếp ạ."]
        review = {"reply": "\n\n".join(base + [n["customer_text"] for n in notes]), "escalate": False,
                  "escalate_reason": "supervisor_failed", "policy_issues": [], "answered": bool(drafts) or chitchat}
    if notes:
        proactive.mark_mentioned([n["alert_id"] for n in notes], state.get("turn_id"))
    # Workflow đã đưa yêu cầu vào hàng chờ phê duyệt: không tạo thêm phiếu chuyển nhân viên (trừ khi khách đang rất bức xúc)
    case = results.get("case") or {}
    if case.get("pending_approval") and review.get("escalate") and state["router"].get("sentiment") != "angry":
        review = {**review, "escalate": False, "policy_issues": [*review.get("policy_issues", []), "escalation_skipped_pending_approval"]}
    # Guardrail đầu ra: lộ prompt hệ thống / chuỗi giống khoá bí mật -> thay bằng câu an toàn
    if guardrails.check_output(review.get("reply") or ""):
        log.warning("Guardrail đầu ra chặn một câu trả lời")
        review = {**review, "reply": guardrails.safe_reply(), "policy_issues": [*review.get("policy_issues", []), "output_leak"]}
    # Luật cứng bổ sung cho LLM: yêu cầu hoàn tiền cần duyệt -> luôn chuyển nhân viên
    if _needs_review(results) and not review["escalate"]:
        review["escalate"], review["escalate_reason"] = True, "refund_needs_review"
    if state["router"].get("sentiment") == "angry" and any(r.get("error") for r in results.values()):
        review["escalate"], review["escalate_reason"] = True, "angry_customer_agent_error"
    # Agent chỉ tìm tài liệu mà không thấy gì -> chưa trả lời được (hiện nút chuyển nhân viên), không phụ thuộc model
    if review.get("answered") and _only_empty_searches(results):
        review = {**review, "answered": False, "policy_issues": [*review.get("policy_issues", []), "no_knowledge_found"]}
    return {"review": review, "final_reply": review["reply"]}


def _only_empty_searches(results: dict) -> bool:
    """Mọi agent đều chỉ gọi search_knowledge và tất cả lượt tìm đều rỗng."""
    traces = [t for r in results.values() for t in r.get("trace") or []]
    if not results or not traces:
        return False
    for t in traces:
        if t["tool"] != "search_knowledge" or t.get("is_error"):
            return False
        out = t.get("output")
        if isinstance(out, str):
            try:
                out = json.loads(out)
            except ValueError:
                return False
        if not isinstance(out, dict) or out.get("results"):
            return False
    return True


def _needs_review(results: dict) -> bool:
    for t in results.get("refund", {}).get("trace", []):
        if t["tool"] == "create_refund_request" and not t["is_error"] and "pending_human_review" in str(t["output"]):
            return True
    return False


def route_after_review(state: SupportState) -> str:
    return "handoff" if state["review"].get("escalate") else "finalize"


# ---------------------------------------------------------------- Chuyển nhân viên
def handoff_node(state: SupportState) -> dict:
    s = get_settings()
    reason = state.get("review", {}).get("escalate_reason") or ("customer_requested" if state["router"].get("wants_human") else "system")
    ticket = get_store().add_ticket({
        "type": "human_handoff", "customer_id": state.get("customer_id"), "channel_user_id": state.get("channel_user_id"),
        "reason": reason, "router": state["router"], "last_messages": _history(state),
        "draft_reply": state.get("final_reply"), "created_at": s.now().isoformat(), "status": "open",
    })
    notice = (f"Em đã chuyển yêu cầu của anh/chị đến nhân viên hỗ trợ (mã phiếu {ticket['ticket_id']}). "
              f"Nhân viên sẽ trả lời ngay trong cuộc trò chuyện này trong giờ làm việc (8h-21h). Trường hợp gấp, anh/chị gọi hotline {s.hotline} giúp em ạ.")
    reply = f"{state['final_reply']}\n\n{notice}" if state.get("final_reply") else notice
    return {"final_reply": reply, "escalated": True, "ticket_id": ticket["ticket_id"]}


def suggest_handoff(state: SupportState) -> bool:
    """Bot chưa trả lời được (Supervisor báo answered=false, hoặc agent lỗi) và chưa tự chuyển nhân viên:
    hiện nút "Chuyển nhân viên" để khách tự quyết định."""
    if state.get("escalated") or (state.get("router") or {}).get("guardrail"):
        return False
    review = state.get("review") or {}
    agent_error = any(r.get("error") for r in (state.get("agent_results") or {}).values())
    return review.get("answered") is False or agent_error


def finalize_node(state: SupportState) -> dict:
    msg = {"role": "assistant", "content": state["final_reply"], "ts": now_iso()}
    if state.get("cache_hit"):
        msg["cached"] = True
    if state.get("turn_id"):
        msg["turn_id"] = state["turn_id"]
    if suggest_handoff(state):
        msg["suggest_handoff"] = True
    return {"messages": [msg]}
