"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { PlusIcon } from "@/components/icons";
import { Avatar, Modal, useToast } from "@/components/ui";
import { api, ApiError, fmtTime } from "@/lib/api";
import type { Staff, StaffRole } from "@/lib/types";

export function StaffPanel({ me, onChanged }: { me: Staff; onChanged?: () => void }) {
  const toast = useToast();
  const [list, setList] = useState<Staff[] | null>(null);
  const [creating, setCreating] = useState(false);
  const [resetting, setResetting] = useState<Staff | null>(null);

  const load = useCallback(() => {
    api
      .staffList()
      .then(setList)
      .catch((e: ApiError) => toast(e.message, "error"));
    onChanged?.();
  }, [toast, onChanged]);

  const approve = async (s: Staff, role: StaffRole) => {
    try {
      await api.approveStaff(s.username, role);
      toast(`Đã duyệt ${s.name}${role === "admin" ? " (quản trị viên)" : ""}`);
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Duyệt thất bại", "error");
    }
  };

  const reject = async (s: Staff) => {
    if (!confirm(`Từ chối và xoá đăng ký của ${s.name} (@${s.username})?`)) return;
    try {
      await api.rejectStaff(s.username);
      toast(`Đã từ chối đăng ký của ${s.name}`);
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thao tác thất bại", "error");
    }
  };

  const pending = list?.filter((s) => s.pending) ?? [];
  const accounts = list?.filter((s) => !s.pending) ?? null;

  useEffect(load, [load]);

  const update = async (s: Staff, body: Parameters<typeof api.updateStaff>[1], msg: string) => {
    try {
      await api.updateStaff(s.username, body);
      toast(msg);
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Cập nhật thất bại", "error");
    }
  };

  return (
    <div className="p-5">
      <div className="mb-4 flex items-center justify-between">
        <div className="text-sm text-muted">Tài khoản đăng nhập dashboard. Khoá tài khoản thì phiên đang dùng mất hiệu lực ngay.</div>
        <button onClick={() => setCreating(true)} className="btn-primary">
          <PlusIcon className="size-4" /> Thêm nhân viên
        </button>
      </div>

      {pending.length > 0 && (
        <section className="mb-5 rounded-[6px] border border-rule bg-[var(--panel)] p-3 animate-fade-up">
          <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold text-amber-700 dark:text-amber-300">
            <span className="relative flex size-2">
              <span className="absolute inline-flex size-full rounded-full bg-amber-400 opacity-70 animate-ping-slow" />
              <span className="relative inline-flex size-2 rounded-full bg-amber-500" />
            </span>
            Chờ duyệt ({pending.length})
          </h3>
          <ul className="space-y-2">
            {pending.map((s) => (
              <PendingRow key={s.username} s={s} onApprove={approve} onReject={reject} />
            ))}
          </ul>
        </section>
      )}

      {!accounts ? (
        <div className="space-y-3">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-12" />)}</div>
      ) : (
        <ul className="divide-y divide-slate-200/70 dark:divide-white/5">
          {accounts.map((s, i) => {
            const self = s.username === me.username;
            return (
              <li key={s.username} className="flex flex-wrap items-center gap-3 py-3 animate-fade-up" style={{ animationDelay: `${i * 40}ms` }}>
                <Avatar name={s.name} className={s.active ? "" : "opacity-40 grayscale"} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 font-medium">
                    {s.name}
                    {self && <Badge tone="sky">Bạn</Badge>}
                    {!s.active && <Badge tone="red">Đã khoá</Badge>}
                  </div>
                  <div className="text-xs text-muted">
                    @{s.username} · tạo {fmtTime(s.created_at)}
                  </div>
                </div>
                <select
                  value={s.role}
                  disabled={self}
                  onChange={(e) => update(s, { role: e.target.value as StaffRole }, `Đã đổi quyền của ${s.name}`)}
                  className="h-7 rounded-[5px] border border-rule bg-[var(--surface)] px-2 text-[12.5px] disabled:opacity-50"
                >
                  <option value="agent">Nhân viên</option>
                  <option value="admin">Quản trị viên</option>
                </select>
                <button onClick={() => setResetting(s)} className="btn-ghost px-3 py-1 text-xs">
                  Đặt lại mật khẩu
                </button>
                <button
                  disabled={self}
                  onClick={() => update(s, { active: !s.active }, s.active ? `Đã khoá ${s.name}` : `Đã mở khoá ${s.name}`)}
                  className={`${s.active ? "btn-ghost" : "btn-primary"} h-7 px-2.5 text-[12px]`}
                >
                  {s.active ? "Khoá" : "Mở khoá"}
                </button>
              </li>
            );
          })}
        </ul>
      )}

      <CreateStaffModal open={creating} onClose={() => setCreating(false)} onCreated={() => { setCreating(false); load(); }} />
      <ResetPasswordModal staff={resetting} onClose={() => setResetting(null)} />
    </div>
  );
}

function PendingRow({
  s,
  onApprove,
  onReject,
}: {
  s: Staff;
  onApprove: (s: Staff, role: StaffRole) => void;
  onReject: (s: Staff) => void;
}) {
  const [role, setRole] = useState<StaffRole>("agent");
  return (
    <li className="flex flex-wrap items-center gap-3 rounded-[6px] border border-rule bg-[var(--surface)] px-3 py-2">
      <Avatar name={s.name} />
      <div className="min-w-0 flex-1">
        <div className="font-medium">{s.name}</div>
        <div className="text-xs text-muted">
          @{s.username} · đăng ký {fmtTime(s.created_at)}
        </div>
      </div>
      <select
        value={role}
        onChange={(e) => setRole(e.target.value as StaffRole)}
        className="h-7 rounded-[5px] border border-rule bg-[var(--surface)] px-2 text-[12.5px]"
      >
        <option value="agent">Nhân viên</option>
        <option value="admin">Quản trị viên</option>
      </select>
      <button onClick={() => onApprove(s, role)} className="btn-primary h-7 px-2.5 text-[12px]">
        Duyệt
      </button>
      <button
        onClick={() => onReject(s)}
        className="btn-ghost h-7 px-2.5 text-[12px]"
      >
        Từ chối
      </button>
    </li>
  );
}

function CreateStaffModal({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: () => void }) {
  const toast = useToast();
  const [form, setForm] = useState({ username: "", name: "", role: "agent" as StaffRole, password: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open) {
      setForm({ username: "", name: "", role: "agent", password: "" });
      setError(null);
    }
  }, [open]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api.createStaff({ ...form, username: form.username.trim().toLowerCase() });
      toast(`Đã tạo tài khoản ${form.name}`);
      onCreated();
    } catch (err) {
      setError(err instanceof ApiError ? (err.status === 422 ? "Tên đăng nhập 3-32 ký tự (a-z, 0-9, . _ -), mật khẩu tối thiểu 8 ký tự" : err.message) : "Tạo thất bại");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="Thêm nhân viên">
      <form onSubmit={submit} className="space-y-3">
        <Field label="Họ tên">
          <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required className="field" autoFocus />
        </Field>
        <Field label="Tên đăng nhập">
          <input value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} required pattern="[a-zA-Z0-9_.\-]{3,32}" className="field" />
        </Field>
        <Field label="Mật khẩu (tối thiểu 8 ký tự)">
          <input type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required minLength={8} className="field" autoComplete="new-password" />
        </Field>
        <Field label="Quyền">
          <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as StaffRole })} className="field">
            <option value="agent">Nhân viên: xử lý phiếu, hoàn tiền, trả lời khách</option>
            <option value="admin">Quản trị viên: thêm quản lý tài khoản</option>
          </select>
        </Field>
        {error && <div className="flex items-center gap-2 text-[13px] before:size-1.5 before:shrink-0 before:rounded-full before:bg-red-500 before:content-['']">{error}</div>}
        <div className="flex justify-end gap-2 pt-2">
          <button type="button" onClick={onClose} className="btn-ghost">Huỷ</button>
          <button type="submit" disabled={busy} className="btn-primary">{busy ? "Đang tạo..." : "Tạo tài khoản"}</button>
        </div>
      </form>
    </Modal>
  );
}

function ResetPasswordModal({ staff, onClose }: { staff: Staff | null; onClose: () => void }) {
  const toast = useToast();
  const [password, setPassword] = useState("");
  useEffect(() => setPassword(""), [staff]);
  if (!staff) return null;
  return (
    <Modal open onClose={onClose} title={`Đặt lại mật khẩu: ${staff.name}`}>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          try {
            await api.updateStaff(staff.username, { password });
            toast(`Đã đặt mật khẩu mới cho ${staff.name}`);
            onClose();
          } catch (err) {
            toast(err instanceof ApiError ? err.message : "Thất bại", "error");
          }
        }}
      >
        <Field label="Mật khẩu mới (tối thiểu 8 ký tự)">
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={8} required autoFocus className="field" autoComplete="new-password" />
        </Field>
        <div className="mt-5 flex justify-end gap-2">
          <button type="button" onClick={onClose} className="btn-ghost">Huỷ</button>
          <button type="submit" className="btn-primary">Lưu</button>
        </div>
      </form>
    </Modal>
  );
}

export function ChangePasswordModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const toast = useToast();
  const [oldPw, setOldPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setOldPw("");
    setNewPw("");
    setError(null);
  }, [open]);
  return (
    <Modal open={open} onClose={onClose} title="Đổi mật khẩu">
      <form
        className="space-y-3"
        onSubmit={async (e) => {
          e.preventDefault();
          try {
            await api.changePassword(oldPw, newPw);
            toast("Đã đổi mật khẩu");
            onClose();
          } catch (err) {
            setError(err instanceof ApiError ? err.message : "Thất bại");
          }
        }}
      >
        <Field label="Mật khẩu hiện tại">
          <input type="password" value={oldPw} onChange={(e) => setOldPw(e.target.value)} required autoFocus className="field" autoComplete="current-password" />
        </Field>
        <Field label="Mật khẩu mới (tối thiểu 8 ký tự)">
          <input type="password" value={newPw} onChange={(e) => setNewPw(e.target.value)} required minLength={8} className="field" autoComplete="new-password" />
        </Field>
        {error && <div className="flex items-center gap-2 text-[13px] before:size-1.5 before:shrink-0 before:rounded-full before:bg-red-500 before:content-['']">{error}</div>}
        <div className="flex justify-end gap-2 pt-2">
          <button type="button" onClick={onClose} className="btn-ghost">Huỷ</button>
          <button type="submit" className="btn-primary">Đổi mật khẩu</button>
        </div>
      </form>
    </Modal>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1.5 block text-sm font-medium">{label}</span>
      {children}
    </label>
  );
}
