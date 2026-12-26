"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Meter } from "@/components/insights/charts";
import { Empty, Segmented, Toolbar } from "@/components/ops/common";
import { Modal, useToast } from "@/components/ui";
import { API_URL, api, ApiError, fmtTime, vnd } from "@/lib/api";
import type { EvidenceDetail, EvidenceRow, ReviewStatus } from "@/lib/evidence";
import { AUDIT_VI, EVIDENCE_TYPE_VI, FIELD_VI, PURPOSE_VI, REVIEW, VERIFY } from "@/lib/evidence";

// Bằng chứng ảnh / video khách gửi (Web Chat + Telegram): thư viện, OCR, thông tin trích xuất, đối chiếu với đơn / thanh toán /
// chính sách, duyệt. Duyệt bằng chứng KHÔNG hoàn tiền: yêu cầu hoàn tiền / bảo hành duyệt riêng ở tab Phê duyệt.

const fileUrl = (u: string) => `${API_URL}${u}`;
type Filter = ReviewStatus | "all";

export function EvidencePanel() {
  const [rows, setRows] = useState<EvidenceRow[] | null>(null);
  const [filter, setFilter] = useState<Filter>("pending");
  const [verification, setVerification] = useState("");
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .evidenceList({ review_status: filter === "all" ? undefined : filter, verification: verification || undefined })
      .then(setRows)
      .catch(() => setRows([]));
  }, [filter, verification]);
  useEffect(() => {
    setRows(null);
    load();
  }, [load]);

  return (
    <div>
      <Toolbar title="Bằng chứng ảnh / video" hint="Khách gửi qua Web Chat và Telegram · OCR + hiểu ảnh tự động · đối chiếu với đơn, thanh toán, chính sách · nhân viên duyệt">
        <select value={verification} onChange={(e) => setVerification(e.target.value)} className="field h-8 text-[12.5px]" aria-label="Lọc kết quả đối chiếu">
          <option value="">Mọi kết quả đối chiếu</option>
          {Object.entries(VERIFY).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
        </select>
        <Segmented
          value={filter}
          onChange={setFilter}
          options={[{ key: "pending", label: "Chờ duyệt" }, { key: "more_info_requested", label: "Cần bổ sung" }, { key: "approved", label: "Đã chấp nhận" },
                    { key: "rejected", label: "Từ chối" }, { key: "all", label: "Tất cả" }]}
        />
      </Toolbar>
      {!rows ? (
        <div className="grid grid-cols-2 gap-3 p-4 md:grid-cols-4">{[0, 1, 2, 3].map((i) => <div key={i} className="skeleton h-48" />)}</div>
      ) : !rows.length ? (
        <Empty>Chưa có bằng chứng nào ở mục này.</Empty>
      ) : (
        <ul className="grid grid-cols-2 gap-3 p-4 md:grid-cols-3 xl:grid-cols-4">
          {rows.map((r) => (
            <li key={r.evidence_id}>
              <button onClick={() => setOpen(r.evidence_id)} className="group w-full overflow-hidden rounded-[8px] border border-rule text-left transition hover:border-[var(--active)]">
                <div className="relative aspect-[4/3] bg-[var(--panel)]">
                  {r.thumb_url ? (
                    // eslint-disable-next-line @next/next/no-img-element -- link ký có hạn từ backend
                    <img src={fileUrl(r.thumb_url)} alt={`Bằng chứng ${r.evidence_id}`} className="size-full object-cover" loading="lazy" />
                  ) : (
                    <div className="grid size-full place-items-center text-[12px] text-muted">{r.status === "rejected_file" ? "File bị từ chối" : "Chưa có ảnh"}</div>
                  )}
                  {r.kind === "video" && <span className="absolute left-1.5 top-1.5 rounded bg-black/60 px-1.5 py-0.5 text-[11px] font-medium text-white">Video</span>}
                </div>
                <div className="space-y-1 p-2.5 text-[12px]">
                  <div className="flex items-center justify-between gap-2">
                    <span className="num font-semibold">{r.evidence_id}</span>
                    <span className="text-muted">{fmtTime(r.created_at)}</span>
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {r.verification && <Badge tone={VERIFY[r.verification].tone}>{VERIFY[r.verification].label}</Badge>}
                    <Badge tone={REVIEW[r.review_status].tone}>{REVIEW[r.review_status].label}</Badge>
                  </div>
                  <div className="truncate text-muted">
                    {EVIDENCE_TYPE_VI[r.type ?? ""] ?? "Chưa phân tích"} · {PURPOSE_VI[r.purpose] ?? r.purpose}
                  </div>
                  <div className="truncate">
                    {r.customer_name ?? r.user_id} · {r.order_id ?? "chưa gắn đơn"} · {r.channel === "telegram" ? "Telegram" : "Web"}
                  </div>
                  {(r.conflicts > 0 || r.missing > 0) && (
                    <div className="text-muted">{r.conflicts ? `${r.conflicts} mâu thuẫn` : ""}{r.conflicts && r.missing ? " · " : ""}{r.missing ? `thiếu ${r.missing} bằng chứng` : ""}</div>
                  )}
                </div>
              </button>
            </li>
          ))}
        </ul>
      )}
      <Modal open={!!open} onClose={() => setOpen(null)} title={open ? `Bằng chứng ${open}` : ""}>
        {open && <Detail id={open} onChanged={load} />}
      </Modal>
    </div>
  );
}

function Detail({ id, onChanged }: { id: string; onChanged: () => void }) {
  const [d, setD] = useState<EvidenceDetail | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [relink, setRelink] = useState("");
  const toast = useToast();
  useEffect(() => {
    api.evidenceDetail(id).then((x) => {
      setD(x);
      setRelink(x.order_id ?? "");
    }).catch(() => setD(null));
  }, [id]);

  const act = async (fn: () => Promise<EvidenceDetail>, ok: string) => {
    setBusy(true);
    try {
      setD(await fn());
      toast(ok);
      onChanged();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thao tác thất bại", "error");
    } finally {
      setBusy(false);
    }
  };

  if (!d) return <div className="skeleton h-64" />;
  const v = d.verification;
  const ext = d.extraction;
  return (
    <div className="max-h-[75vh] space-y-4 overflow-y-auto text-[12.5px]">
      <div className="flex flex-wrap items-center gap-2">
        {v && <Badge tone={VERIFY[v.status].tone}>{VERIFY[v.status].label}</Badge>}
        <Badge tone={REVIEW[d.review_status].tone}>{REVIEW[d.review_status].label}</Badge>
        <span className="text-muted">
          {PURPOSE_VI[d.purpose] ?? d.purpose} · {d.channel === "telegram" ? "Telegram" : "Web Chat"} · {fmtTime(d.created_at)}
        </span>
        <Link href={`/workspace?c=${encodeURIComponent(d.user_id)}`} className="text-[var(--active)] hover:underline">Mở hội thoại ↗</Link>
      </div>
      {d.caption && <p><span className="text-muted">Khách ghi:</span> {d.caption}</p>}
      {d.error && <p className="rounded-[6px] border border-rule bg-[var(--panel)] px-3 py-2">Chưa phân tích tự động: {d.error}</p>}

      {/* ---- file: ảnh gốc / video + frame ---- */}
      {d.files.map((f, i) => (
        <section key={i} className="space-y-2">
          {f.kind === "image" ? (
            // eslint-disable-next-line @next/next/no-img-element -- link ký có hạn
            <img src={fileUrl(f.url)} alt="Ảnh bằng chứng" className="max-h-[360px] rounded-[6px] border border-rule object-contain" />
          ) : (
            <>
              <video src={fileUrl(f.url)} controls preload="metadata" className="max-h-[320px] rounded-[6px] border border-rule" />
              <div className="flex gap-2 overflow-x-auto">
                {f.frames.map((fr, j) => (
                  <figure key={j} className="shrink-0">
                    {/* eslint-disable-next-line @next/next/no-img-element -- frame tách từ video */}
                    <img src={fileUrl(fr.url)} alt={`Khung hình giây ${fr.t}`} className="h-20 rounded border border-rule" />
                    <figcaption className="num text-center text-[11px] text-muted">ảnh {j} · {fr.t}s</figcaption>
                  </figure>
                ))}
              </div>
            </>
          )}
          <div className="num flex flex-wrap gap-x-3 text-[11.5px] text-muted">
            <span>{f.content_type}</span>
            <span>{(f.size / 1024).toFixed(0)} KB</span>
            {f.metadata.width && <span>{f.metadata.width}×{f.metadata.height}</span>}
            {f.metadata.duration_s != null && <span>{f.metadata.duration_s}s</span>}
            {f.metadata.make && <span>máy {String(f.metadata.make)} {String(f.metadata.model ?? "")}</span>}
            {(f.metadata.datetime_original || f.metadata.datetime || f.metadata.creation_time) && (
              <span>chụp {String(f.metadata.datetime_original ?? f.metadata.datetime ?? f.metadata.creation_time)}</span>
            )}
            {f.metadata.software && <span>phần mềm {String(f.metadata.software)}</span>}
            {f.metadata.has_gps && <span>có GPS (không lưu toạ độ)</span>}
          </div>
        </section>
      ))}

      {ext && (
        <section>
          <h4 className="mb-1 text-[12px] font-medium text-muted">Phân tích: {EVIDENCE_TYPE_VI[ext.evidence_type] ?? ext.evidence_type}</h4>
          <p>{ext.summary}</p>
          {ext.quality_issues.length > 0 && <p className="mt-1 text-muted">Chất lượng: {ext.quality_issues.join("; ")}</p>}
        </section>
      )}

      {v && v.fields.length > 0 && (
        <section>
          <h4 className="mb-1 text-[12px] font-medium text-muted">Thông tin trích xuất và đối chiếu</h4>
          <table className="w-full">
            <thead>
              <tr className="border-b border-rule text-left text-[11.5px] text-muted">
                <th className="py-1 font-medium">Trường</th>
                <th className="py-1 font-medium">Giá trị</th>
                <th className="py-1 font-medium">Tin cậy</th>
                <th className="py-1 font-medium">Đối chiếu</th>
              </tr>
            </thead>
            <tbody>
              {v.fields.map((f, i) => (
                <tr key={i} className="border-b border-rule align-top last:border-0">
                  <td className="py-1.5 pr-2">{FIELD_VI[f.field] ?? f.field}</td>
                  <td className="py-1.5 pr-2">
                    <span className="num font-medium">{f.value}</span>
                    <div className="text-[11px] text-muted">
                      nguồn: ảnh {f.source.image_index}{f.source.video_time_s != null ? ` · giây ${f.source.video_time_s}` : ""}{f.source.region ? ` · ${f.source.region}` : ""}
                    </div>
                  </td>
                  <td className="py-1.5 pr-2">
                    <div className="flex items-center gap-1.5" title={`Độ tin cậy ${Math.round(f.confidence * 100)}%`}>
                      <Meter value={f.confidence} width="w-12" />
                      <span className="num">{Math.round(f.confidence * 100)}%</span>
                    </div>
                  </td>
                  <td className="py-1.5">
                    <Badge tone={VERIFY[f.status].tone}>{VERIFY[f.status].label}</Badge>
                    <div className="mt-0.5 text-[11px] text-muted">{f.reason}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {v?.damage && (
        <p>
          <span className="text-muted">Hư hỏng nhìn thấy ({v.damage.severity}, tin cậy {Math.round(v.damage.confidence * 100)}%):</span> {v.damage.description}{" "}
          <span className="text-muted">· {v.damage.reason}</span>
        </p>
      )}

      {v && (v.signals.length > 0 || v.missing.length > 0) && (
        <section className="grid gap-3 sm:grid-cols-2">
          <div>
            <h4 className="mb-1 text-[12px] font-medium text-muted">Tín hiệu cần chú ý</h4>
            {v.signals.length ? (
              <ul className="space-y-1">
                {v.signals.map((s, i) => (
                  <li key={i} className="flex gap-1.5">
                    <Badge tone={s.severity === "high" ? "red" : s.severity === "medium" ? "amber" : "slate"}>
                      {s.severity === "high" ? "cao" : s.severity === "medium" ? "vừa" : "thấp"}
                    </Badge>
                    <span>{s.detail}</span>
                  </li>
                ))}
              </ul>
            ) : <p className="text-muted">Không có.</p>}
          </div>
          <div>
            <h4 className="mb-1 text-[12px] font-medium text-muted">Bằng chứng còn thiếu ({PURPOSE_VI[v.purpose] ?? v.purpose})</h4>
            {v.missing.length ? <ul className="list-disc pl-4">{v.missing.map((m) => <li key={m.item}>{m.label}</li>)}</ul> : <p className="text-muted">Đủ.</p>}
          </div>
        </section>
      )}

      {v?.order && (
        <section className="rounded-[6px] border border-rule px-3 py-2">
          <h4 className="mb-1 text-[12px] font-medium text-muted">Đơn liên quan</h4>
          <div className="num font-medium">
            {v.order.order_id} · {v.order.status} · {vnd(v.order.total)}
          </div>
          <div className="text-muted">
            Đặt {fmtTime(v.order.created_at)}{v.order.delivered_at ? ` · giao ${fmtTime(v.order.delivered_at)}` : ""} · {v.order.payment_method ?? "–"} ({v.order.payment_status ?? "–"})
            {v.order.payment_txn ? ` · GD ${v.order.payment_txn}` : ""}{v.order.tracking_no ? ` · ${v.order.carrier} ${v.order.tracking_no}` : ""}
          </div>
          <ul className="mt-1">{v.order.items.map((it) => <li key={it.sku}>{it.name} × {it.qty} · {vnd(it.unit_price)}</li>)}</ul>
          {v.policy?.refund && (
            <p className="mt-1.5">
              <span className="text-muted">Chính sách hoàn tiền (tham khảo, lý do {v.policy.refund.reason}):</span> {v.policy.refund.decision}
              {v.policy.refund.amount ? ` · ${vnd(v.policy.refund.amount)}` : ""} · {v.policy.refund.reasons.join(" ")}
            </p>
          )}
          {v.policy?.warranty?.map((w) => (
            <p key={w.sku}><span className="text-muted">Bảo hành {w.sku}:</span> {w.months} tháng, đến {w.until} · {w.in_warranty ? "còn hạn" : "hết hạn"}</p>
          ))}
        </section>
      )}
      {v && <p className="text-[11.5px] text-muted">{v.note}</p>}

      {ext?.ocr_text && (
        <details>
          <summary className="cursor-pointer text-[12px] font-medium text-muted">Chữ đọc được (OCR)</summary>
          <pre className="num mt-1 whitespace-pre-wrap rounded-[6px] bg-[var(--panel)] p-2 text-[11.5px]">{ext.ocr_text}</pre>
        </details>
      )}

      {/* ---- duyệt ---- */}
      <section className="space-y-2 rounded-[6px] border border-rule p-3">
        <h4 className="text-[12px] font-medium text-muted">Kết luận của nhân viên về bằng chứng (không hoàn tiền tự động)</h4>
        <textarea value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} rows={2} placeholder="Ghi chú (vd. ảnh rõ, khớp serial trên phiếu xuất kho)" className="field w-full py-1.5" />
        <div className="flex flex-wrap gap-2">
          <button disabled={busy} onClick={() => act(() => api.evidenceReview(d.evidence_id, "approved", note), "Đã chấp nhận bằng chứng")} className="btn-primary h-8 px-3 text-[12.5px]">Chấp nhận</button>
          <button disabled={busy} onClick={() => act(() => api.evidenceReview(d.evidence_id, "more_info_requested", note), "Đã yêu cầu bổ sung")} className="btn-ghost h-8 px-3 text-[12.5px]">Yêu cầu bổ sung</button>
          <button disabled={busy} onClick={() => act(() => api.evidenceReview(d.evidence_id, "rejected", note), "Đã từ chối bằng chứng")} className="btn-ghost h-8 px-3 text-[12.5px] text-rose-600">Từ chối</button>
          <span className="flex-1" />
          <button disabled={busy} onClick={() => act(() => api.evidenceReprocess(d.evidence_id), "Đã phân tích lại")} className="btn-ghost h-8 px-3 text-[12.5px]">Phân tích lại</button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input value={relink} onChange={(e) => setRelink(e.target.value.toUpperCase())} placeholder="Mã đơn DHxxxxx" className="field h-8 w-36 text-[12.5px]" aria-label="Gắn với đơn" />
          <button disabled={busy} onClick={() => act(() => api.evidenceLink(d.evidence_id, relink), "Đã gắn đơn và đối chiếu lại")} className="btn-ghost h-8 px-3 text-[12.5px]">Gắn đơn + đối chiếu lại</button>
        </div>
        {d.review?.by && <p className="text-[11.5px] text-muted">Lần duyệt gần nhất: {d.review.by} · {fmtTime(d.review.at)}{d.review.note ? ` · ${d.review.note}` : ""}</p>}
      </section>

      <details>
        <summary className="cursor-pointer text-[12px] font-medium text-muted">Nhật ký ({d.audit.length})</summary>
        <ol className="mt-1 space-y-0.5">
          {d.audit.map((a, i) => (
            <li key={i} className="num text-[11.5px]">
              {fmtTime(a.at)} · <span className="font-medium">{AUDIT_VI[a.event] ?? a.event}</span> · {a.by}
              {a.detail != null && <span className="text-muted"> · {typeof a.detail === "string" ? a.detail : JSON.stringify(a.detail)}</span>}
            </li>
          ))}
        </ol>
      </details>
    </div>
  );
}
