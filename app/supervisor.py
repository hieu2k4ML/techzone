"""Supervisor hội thoại: với mỗi lượt chat, quyết định gọi capability / agent nào và ghi lại lý do.

Quyết định dựa trên tín hiệu có cấu trúc (không để LLM tự chọn đường đi của các thao tác có tiền):
  - Router trích xuất `action` (hoàn tiền, đổi, bảo hành, huỷ đơn, đổi địa chỉ)  -> Autonomous Case Resolution (+ Counterfactual)
  - Hội thoại đang có ca chờ khách phản hồi và khách trả lời tiếp                    -> tiếp tục ca
  - Intent còn lại                                                                   -> agent hỏi-đáp tương ứng
  - Khách có vấn đề đang mở do Proactive phát hiện                                   -> nhắc trong câu trả lời
  - Câu hỏi chính sách thuần, tự đứng được                                           -> thử Semantic Cache trước khi gọi agent
Quyết định (capability + lý do) lưu vào vết xử lý của lượt để nhân viên xem ở "Xem suy luận".
"""
from __future__ import annotations

from app.workflows import case_resolution, proactive

# intent -> agent, theo thứ tự ưu tiên chạy (Order trước Refund vì Refund cần thông tin đơn)
AGENT_ORDER = ["order", "product", "tech", "refund", "rag"]
INTENT_TO_AGENT = {"order_status": "order", "product_info": "product", "tech_support": "tech", "refund": "refund", "policy_faq": "rag",
                   "complaint": "order"}
AGENT_NAME = {"order": "Order Agent", "product": "Product Agent", "tech": "Technical Agent", "refund": "Refund Agent", "rag": "Knowledge Agent"}
CONTINUE_INTENTS = {"refund", "order_status", "complaint"}


def _continues_case(act: dict, router: dict) -> bool:
    ent = router.get("entities") or {}
    return bool(act["customer_confirmed"] or act["preference"] or act["reason"] or act["opened"] is not None or act["new_address"]
                or ent.get("order_id") or ent.get("phone") or set(router.get("intents") or []) & CONTINUE_INTENTS)


def plan(state: dict) -> dict:
    router = state.get("router") or {}
    intents = router.get("intents") or []
    act = case_resolution.action_of(router)
    user_id, cid = state.get("channel_user_id"), state.get("customer_id")
    agents = {INTENT_TO_AGENT[i] for i in intents if i in INTENT_TO_AGENT}
    caps: list[str] = []
    reasons: list[str] = []
    workflow = None
    open_case = case_resolution.open_case_for(user_id)

    if act["type"] != "none":
        workflow = "case_resolution"
        reasons.append(f"Khách yêu cầu {case_resolution.TYPE_VI[act['type']]} → Autonomous Case Resolution, thao tác qua Action Gateway")
    elif open_case and _continues_case(act, router):
        workflow = "case_resolution"
        reasons.append(f"Tiếp tục ca {open_case['case_id']} ({case_resolution.TYPE_VI.get(open_case.get('type'), '')}) đang chờ khách phản hồi")
    if workflow:
        ctype = act["type"] if act["type"] != "none" else open_case.get("type")
        caps.append("case_resolution")
        if ctype in ("refund", "exchange", "warranty_claim", "cancel_order"):
            caps.append("counterfactual")
            reasons.append("So sánh các phương án hợp chính sách trước khi đề xuất (Counterfactual)")
        if agents & {"order", "refund"}:
            reasons.append("Không gọi Order / Refund Agent: workflow tự tra đơn và kiểm tra chính sách bằng code")
        agents -= {"order", "refund"}

    ordered = [a for a in AGENT_ORDER if a in agents]
    if ordered:
        caps += [f"agent.{a}" for a in ordered]
        reasons.append("Intent " + ", ".join(i for i in intents if i in INTENT_TO_AGENT) + " → " + ", ".join(AGENT_NAME[a] for a in ordered))

    notes = proactive.notes_for_customer(cid)
    if notes:
        caps.append("proactive_support")
        reasons.append(f"Khách có {len(notes)} vấn đề đang mở do hệ thống phát hiện chủ động → nhắc trong câu trả lời")

    steps = (["case"] if workflow else []) + ordered
    faq_only = (set(intents) == {"policy_faq"} and steps == ["rag"] and not notes and act["type"] == "none"
                and not (router.get("entities") or {}).get("order_id") and not (router.get("entities") or {}).get("phone"))
    return {"plan": steps, "capabilities": caps, "workflow": workflow, "proactive_notes": notes, "cacheable": faq_only,
            "reason": "; ".join(reasons) or "Không cần agent chuyên môn (chào hỏi / câu ngắn): Supervisor tự trả lời"}
