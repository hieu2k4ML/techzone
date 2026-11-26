"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Empty, Toolbar } from "@/components/ops/common";
import { Stat } from "@/components/insights/charts";
import { api } from "@/lib/api";
import type { SatisfactionOut } from "@/lib/insights";
import { pct } from "@/lib/insights";

// Mô hình ước lượng khả năng hài lòng: hồi quy logistic, khởi đầu từ giả định nghiệp vụ, học dần từ 👍/👎 và kết quả sau xử lý
// (khách có quay lại khiếu nại không). Hiển thị trọng số học được so với giả định + bảng hiệu chỉnh dự đoán / thực tế.

export function SatisfactionPanel() {
  const [d, setD] = useState<SatisfactionOut | null | undefined>(undefined);
  useEffect(() => {
    api.satisfaction().then(setD).catch(() => setD(null));
  }, []);
  if (d === undefined) return <div className="space-y-2 p-4">{[0, 1].map((i) => <div key={i} className="skeleton h-20" />)}</div>;
  if (!d) return <Empty>Không tải được mô hình.</Empty>;
  const maxW = Math.max(0.5, ...d.weights.filter((w) => w.feature !== "bias").flatMap((w) => [Math.abs(w.weight), Math.abs(w.prior)]));
  const ev = d.evaluation;
  return (
    <div>
      <Toolbar title="Dự báo mức hài lòng" hint="Ước lượng xác suất khách hài lòng sau khi xử lý, học từ đánh giá 👍/👎 và việc khách có quay lại khiếu nại hay không">
        <Badge tone={d.mode === "learned" ? "green" : "amber"}>{d.mode === "learned" ? `Đã học từ ${d.samples} phản hồi` : "Đang dùng giả định ban đầu"}</Badge>
      </Toolbar>
      <div className="space-y-5 p-4">
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
          <Stat label="Mẫu huấn luyện" value={d.samples} hint={Object.entries(d.sources).map(([k, n]) => `${k === "feedback" ? "👍/👎" : "kết quả xử lý"} ${n}`).join(" · ") || "chưa có"} />
          <Stat label="CSAT thực tế" value={pct(d.csat_actual)} hint={`${d.feedback_total} đánh giá`} />
          <Stat label="Sai số Brier (kiểm định chéo)" value={ev ? ev.brier.toFixed(3) : "–"} hint={ev ? `chỉ đoán tỉ lệ chung: ${ev.brier_baseline.toFixed(3)}` : "cần ≥ 20 phản hồi"} />
          <Stat label="AUC" value={ev?.auc != null ? ev.auc.toFixed(2) : "–"} hint={ev ? `${ev.folds} phần, ${ev.samples} mẫu` : undefined} />
        </div>
        {d.mode === "prior" && (
          <p className="rounded-[6px] border border-rule bg-[var(--panel)] px-3 py-2 text-[12.5px]">
            Chưa có phản hồi thật nên dự đoán dựa trên giả định nghiệp vụ (cột “Giả định”). Mỗi đánh giá 👍/👎 của khách và mỗi phiếu đã xử lý xong
            (khách có quay lại khiếu nại trong 7 ngày hay không) sẽ kéo trọng số về theo dữ liệu thật.
          </p>
        )}
        <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
          <div>
            <div className="mb-1.5 text-[12px] font-medium text-muted">Ảnh hưởng của từng yếu tố (log-odds; phải = tăng hài lòng, trái = giảm)</div>
            <table className="w-full text-[12.5px]">
              <thead>
                <tr className="border-b border-rule text-left text-[11.5px] text-muted">
                  <th className="py-1.5 font-medium">Yếu tố</th>
                  <th className="py-1.5 font-medium">Mức ảnh hưởng</th>
                  <th className="py-1.5 text-right font-medium">Giả định</th>
                  <th className="py-1.5 text-right font-medium">Hiện tại</th>
                </tr>
              </thead>
              <tbody>
                {d.weights.filter((w) => w.feature !== "bias").map((w) => (
                  <tr key={w.feature} className="border-b border-rule last:border-0">
                    <td className="py-1.5 pr-2">{w.label}</td>
                    <td className="w-[45%] py-1.5 pr-2"><Diverging value={w.weight} prior={w.prior} max={maxW} /></td>
                    <td className="num py-1.5 text-right text-muted">{w.prior.toFixed(2)}</td>
                    <td className="num py-1.5 text-right font-medium">{w.weight.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div>
            <div className="mb-1.5 text-[12px] font-medium text-muted">Hiệu chỉnh: dự đoán so với thực tế</div>
            <table className="w-full text-[12.5px]">
              <thead>
                <tr className="border-b border-rule text-left text-[11.5px] text-muted">
                  <th className="py-1.5 font-medium">Nhóm dự đoán</th><th className="py-1.5 text-right font-medium">Mẫu</th>
                  <th className="py-1.5 text-right font-medium">Dự đoán</th><th className="py-1.5 text-right font-medium">Thực tế</th>
                </tr>
              </thead>
              <tbody>
                {d.calibration.map((b) => (
                  <tr key={b.range} className="border-b border-rule last:border-0">
                    <td className="num py-1.5">{b.range}</td><td className="num py-1.5 text-right">{b.n}</td>
                    <td className="num py-1.5 text-right">{pct(b.predicted)}</td><td className="num py-1.5 text-right">{pct(b.actual)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-[11.5px] text-muted">Mô hình tốt khi cột “Dự đoán” gần cột “Thực tế” ở mọi nhóm.</p>
          </div>
        </div>
      </div>
    </div>
  );
}

/** Thanh hai phía quanh 0: khối = trọng số hiện tại, vạch dọc = giả định ban đầu. */
function Diverging({ value, prior, max }: { value: number; prior: number; max: number }) {
  const half = (v: number) => `${(Math.min(1, Math.abs(v) / max) * 50).toFixed(1)}%`;
  return (
    <div className="relative h-3" aria-label={`hiện tại ${value.toFixed(2)}, giả định ${prior.toFixed(2)}`}>
      <div className="absolute inset-y-0 left-1/2 w-px bg-[var(--rule-strong)]" />
      <div className="absolute top-1/2 h-1.5 -translate-y-1/2 rounded-full"
        style={{ background: value >= 0 ? "var(--viz-1)" : "var(--viz-2)", width: half(value), left: value >= 0 ? "50%" : undefined, right: value < 0 ? "50%" : undefined }} />
      <div className="absolute inset-y-0 w-0.5 bg-[var(--ink)] opacity-60" style={{ left: `calc(50% + ${prior >= 0 ? "" : "-"}${half(prior)})` }} title={`Giả định ${prior}`} />
    </div>
  );
}
