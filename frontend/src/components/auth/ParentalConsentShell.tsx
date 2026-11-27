"use client";

import Link from "next/link";
import React, { useState } from "react";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import { workspaceCall } from "@/lib/workspace-api";

export interface ParentalConsentShellProps {
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function ParentalConsentShell({ fetchFn, apiBase = "" }: ParentalConsentShellProps) {
  const [learnerUserId, setLearnerUserId] = useState("");
  const [guardianEmail, setGuardianEmail] = useState("");
  const [relationship, setRelationship] = useState<"PARENT" | "LEGAL_GUARDIAN" | "SCHOOL_CONTRACT">("PARENT");
  const [method, setMethod] = useState<"OTP_EMAIL" | "SIGNED_SCHOOL_AGREEMENT">("OTP_EMAIL");
  const [submitting, setSubmitting] = useState(false);
  const [apiError, setApiError] = useState<string | null>(null);
  const [recordedId, setRecordedId] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setApiError(null);
    if (!learnerUserId.trim() || !guardianEmail.trim()) {
      setApiError("Vui lòng nhập đầy đủ mã định danh học sinh và email phụ huynh.");
      return;
    }
    setSubmitting(true);
    const res = await workspaceCall<{ id?: string }>({
      url: "/api/v1/privacy/parental-consents",
      method: "POST",
      json: {
        learner_user_id: learnerUserId.trim(),
        guardian_email: guardianEmail.trim(),
        guardian_relationship: relationship,
        verification_method: method,
        consent_scope_json: { learning_analytics: true, personalized_path: true },
      },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setSubmitting(false);
    if (!res.ok) {
      setApiError(res.error);
      return;
    }
    setRecordedId(res.data?.id ?? "CONSENT_RECORDED");
  };

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] px-4 py-10 text-[var(--text-primary)]">
      <div className="mx-auto max-w-lg">
        <div className="mb-6 flex items-center justify-between">
          <Link href="/" className="text-base font-extrabold text-slate-900">
            H2Edu • Xác nhận Phụ huynh
          </Link>
          <Link href="/dang-ky" className="text-xs font-bold text-indigo-700 hover:underline">
            ← Quay lại Đăng ký
          </Link>
        </div>

        <form onSubmit={handleSubmit} className="bento-card space-y-4 rounded-3xl p-6 sm:p-8">
          <span className="inline-flex rounded-full bg-amber-50 px-3 py-1 text-xs font-bold text-amber-900">
            Nghị định 13/2023/NĐ-CP &amp; Luật BVDLCN 91/2025/QH15
          </span>
          <h1 className="text-xl font-extrabold text-slate-900">
            Xác nhận Đồng ý của Phụ huynh (Học sinh &lt; 16 tuổi)
          </h1>

          {apiError && <WorkspaceApiAlert message={apiError} />}
          {recordedId && (
            <div data-testid="parental-consent-success" className="rounded-xl border border-teal-200 bg-teal-50 p-3 text-xs font-bold text-teal-900">
              Đã ghi nhận đồng ý phụ huynh thành công (Mã: <span className="font-mono">{recordedId}</span>).
            </div>
          )}

          <div>
            <label htmlFor="pc-learner-id" className="block text-xs font-bold text-slate-700">
              Mã người dùng học sinh (UUID)
            </label>
            <input
              id="pc-learner-id"
              data-testid="pc-learner-id"
              type="text"
              required
              value={learnerUserId}
              onChange={(e) => setLearnerUserId(e.target.value)}
              placeholder="00000000-0000-0000-0000-000000000000"
              className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 font-mono text-xs outline-none focus:border-indigo-500"
            />
          </div>

          <div>
            <label htmlFor="pc-guardian-email" className="block text-xs font-bold text-slate-700">
              Email Phụ huynh / Người giám hộ
            </label>
            <input
              id="pc-guardian-email"
              data-testid="pc-guardian-email"
              type="email"
              required
              value={guardianEmail}
              onChange={(e) => setGuardianEmail(e.target.value)}
              placeholder="phuhuynh@gmail.com"
              className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="pc-rel" className="block text-xs font-bold text-slate-700">
                Quan hệ
              </label>
              <select
                id="pc-rel"
                value={relationship}
                onChange={(e) => setRelationship(e.target.value as "PARENT" | "LEGAL_GUARDIAN" | "SCHOOL_CONTRACT")}
                className="mt-1 w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs font-semibold"
              >
                <option value="PARENT">Cha / Mẹ</option>
                <option value="LEGAL_GUARDIAN">Người giám hộ</option>
                <option value="SCHOOL_CONTRACT">Ủy quyền Nhà trường</option>
              </select>
            </div>
            <div>
              <label htmlFor="pc-method" className="block text-xs font-bold text-slate-700">
                Phương thức xác thực
              </label>
              <select
                id="pc-method"
                value={method}
                onChange={(e) => setMethod(e.target.value as "OTP_EMAIL" | "SIGNED_SCHOOL_AGREEMENT")}
                className="mt-1 w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs font-semibold"
              >
                <option value="OTP_EMAIL">OTP qua Email</option>
                <option value="SIGNED_SCHOOL_AGREEMENT">Hợp đồng Nhà trường</option>
              </select>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting}
            data-testid="pc-submit-btn"
            className="w-full rounded-xl bg-teal-700 py-2.5 text-xs font-bold text-white transition hover:bg-teal-800 disabled:opacity-60"
          >
            {submitting ? "Đang ghi nhận..." : "Ghi nhận Đồng ý Phụ huynh"}
          </button>
        </form>
      </div>
    </div>
  );
}
