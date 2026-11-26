"use client";

import Link from "next/link";
import React, { useState } from "react";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import { clearAuthSession } from "@/lib/auth-client";
import { workspaceCall } from "@/lib/workspace-api";

export interface ErasureCertificateDto {
  certificate_id?: string;
  subject_user_id?: string;
  erased_at?: string;
  key_destroyed?: boolean;
}

export interface PrivacySecurityShellProps {
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function PrivacySecurityShell({ fetchFn, apiBase = "" }: PrivacySecurityShellProps) {
  const [confirmPhrase, setConfirmPhrase] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [apiError, setApiError] = useState<string | null>(null);
  const [certificate, setCertificate] = useState<ErasureCertificateDto | null>(null);

  const handleErase = async (e: React.FormEvent) => {
    e.preventDefault();
    if (confirmPhrase.trim() !== "XOA TAI KHOAN") {
      setApiError("Vui lòng nhập chính xác cụm từ XOA TAI KHOAN để xác nhận.");
      return;
    }
    setSubmitting(true);
    setApiError(null);
    const res = await workspaceCall<ErasureCertificateDto>({
      url: "/api/v1/privacy/data-erasure-requests",
      method: "POST",
      json: {},
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setSubmitting(false);
    if (!res.ok) {
      setApiError(res.error);
      return;
    }
    setCertificate(res.data ?? { key_destroyed: true });
    clearAuthSession();
  };

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <H2EduHeader activeRoute="lo-trinh" userTier="FREE" showTierSwitcher={false} />

      <main className="mx-auto max-w-3xl space-y-6 px-4 py-8 sm:px-6">
        <section className="bento-card rounded-3xl p-6 sm:p-8">
          <span className="inline-flex rounded-full bg-teal-50 px-3 py-1 text-xs font-bold text-teal-800">
            Vault Transit Crypto-Shredding • Nghị định 13/2023 &amp; Luật BVDLCN 91/2025
          </span>
          <h1 className="mt-3 text-2xl font-extrabold text-slate-900">
            Quyền Riêng Tư &amp; An Toàn Dữ Liệu Cá Nhân
          </h1>
          <p className="mt-2 text-sm text-slate-600">
            Thông tin định danh (PII) của bạn được mã hóa bằng khóa riêng (DEK) quản lý bởi HashiCorp Vault.
            Khi gửi yêu cầu xóa tài khoản, hệ thống thực hiện hủy vĩnh viễn khóa DEK để dữ liệu không thể giải mã lại kể cả từ bản sao lưu PITR.
          </p>
        </section>

        {apiError && <WorkspaceApiAlert message={apiError} />}

        {certificate ? (
          <section data-testid="erasure-certificate" className="bento-card rounded-3xl border-teal-200 bg-teal-50/50 p-6">
            <h2 className="text-lg font-extrabold text-teal-900">Đã Xóa Dữ Liệu &amp; Cấp Chứng Chỉ Xác Nhận</h2>
            <dl className="mt-3 space-y-1 text-xs text-slate-700">
              {certificate.certificate_id && (
                <div>
                  <span className="font-bold">Mã chứng chỉ:</span>{" "}
                  <span className="font-mono">{certificate.certificate_id}</span>
                </div>
              )}
              {certificate.erased_at && (
                <div>
                  <span className="font-bold">Thời điểm hủy khóa:</span>{" "}
                  <span className="font-mono">{certificate.erased_at}</span>
                </div>
              )}
            </dl>
            <Link href="/" className="mt-4 inline-flex rounded-xl bg-teal-700 px-4 py-2 text-xs font-bold text-white">
              Quay về trang chủ
            </Link>
          </section>
        ) : (
          <form onSubmit={handleErase} className="bento-card space-y-4 rounded-3xl border-rose-200 p-6">
            <h2 className="text-base font-extrabold text-rose-900">Yêu cầu Xóa Vĩnh viễn Tài khoản (Right to Erasure)</h2>
            <p className="text-xs text-slate-600">
              Hành động này không thể hoàn tác. Nhập <strong className="font-mono text-rose-700">XOA TAI KHOAN</strong> vào ô bên dưới để xác nhận.
            </p>
            <input
              type="text"
              data-testid="erase-confirm-input"
              value={confirmPhrase}
              onChange={(e) => setConfirmPhrase(e.target.value)}
              placeholder="XOA TAI KHOAN"
              className="w-full rounded-xl border border-slate-300 px-3.5 py-2 text-sm font-mono outline-none focus:border-rose-500"
            />
            <button
              type="submit"
              disabled={submitting}
              data-testid="erase-submit-btn"
              className="rounded-xl bg-rose-700 px-4 py-2.5 text-xs font-bold text-white hover:bg-rose-800 disabled:opacity-60"
            >
              {submitting ? "Đang hủy khóa dữ liệu..." : "Xác nhận Xóa Vĩnh viễn Dữ liệu"}
            </button>
          </form>
        )}
      </main>
    </div>
  );
}

