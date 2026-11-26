"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useMemo, useState } from "react";
import { apiFetch, formatProblemMessage, parseProblemDetail } from "@/lib/auth-client";

export interface RegisterShellProps {
  fetchFn?: typeof fetch;
}

export function RegisterShell({ fetchFn }: RegisterShellProps) {
  const router = useRouter();
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [birthYear, setBirthYear] = useState<string>("2009");
  const [parentEmail, setParentEmail] = useState("");
  const [parentConsentChecked, setParentConsentChecked] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const isUnder16 = useMemo(() => {
    const yr = Number(birthYear);
    if (!Number.isFinite(yr) || yr < 1900) return false;
    return new Date().getFullYear() - yr < 16;
  }, [birthYear]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setSuccessMsg(null);

    if (!displayName.trim() || !email.trim() || password.length < 8) {
      setErrorMsg("Vui lòng nhập đầy đủ họ tên, email và mật khẩu tối thiểu 8 ký tự.");
      return;
    }
    if (isUnder16 && (!parentEmail.trim() || !parentConsentChecked)) {
      setErrorMsg("Học sinh dưới 16 tuổi cần email phụ huynh và xác nhận đồng ý theo Luật BVDLCN.");
      return;
    }

    setSubmitting(true);
    try {
      const res = await apiFetch("/api/v1/auth/register", {
        method: "POST",
        fetchFn,
        redirectOn401: false,
        throwOnError: false,
        json: {
          email: email.trim(),
          password,
          display_name: displayName.trim(),
        },
      });
      if (!res.ok) {
        const problem = await parseProblemDetail(res);
        setErrorMsg(formatProblemMessage(problem));
        return;
      }
      setSuccessMsg(
        isUnder16
          ? "Đăng ký thành công! Đã ghi nhận thông tin phụ huynh cho học sinh dưới 16 tuổi."
          : "Đăng ký tài khoản H2Edu thành công!",
      );
      setTimeout(() => {
        router.push("/dang-nhap");
      }, 900);
    } catch {
      setErrorMsg("Không thể kết nối máy chủ đăng ký. Vui lòng thử lại.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] px-4 py-10 text-[var(--text-primary)]">
      <div className="mx-auto max-w-md">
        <div className="mb-6 flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2.5">
            <img src="/img/logo_transparent_128.png" alt="H2Edu" className="h-9 w-9 rounded-xl object-contain" />
            <div>
              <div className="text-base font-extrabold text-slate-900">H2Edu</div>
              <div className="text-[11px] text-slate-500">Tạo tài khoản học tập</div>
            </div>
          </Link>
          <Link href="/dang-nhap" className="text-xs font-bold text-indigo-700 hover:underline">
            Đã có tài khoản? Đăng nhập
          </Link>
        </div>

        <form onSubmit={handleSubmit} className="bento-card space-y-4 rounded-3xl p-6 sm:p-7">
          <div>
            <span className="inline-flex rounded-full bg-indigo-50 px-2.5 py-0.5 text-[11px] font-bold text-indigo-700">
              Miễn phí • K12 &amp; Ngoại ngữ
            </span>
            <h1 className="mt-2 text-xl font-extrabold text-slate-900">Đăng ký Tài khoản H2Edu</h1>
          </div>

          {errorMsg && (
            <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-semibold text-rose-800">
              {errorMsg}
            </div>
          )}
          {successMsg && (
            <div role="status" className="rounded-xl border border-teal-200 bg-teal-50 px-3.5 py-2.5 text-xs font-semibold text-teal-900">
              {successMsg}
            </div>
          )}

          <div>
            <label htmlFor="reg-name" className="block text-xs font-bold text-slate-700">
              Họ và tên
            </label>
            <input
              id="reg-name"
              type="text"
              required
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="Nguyễn Minh Anh"
              className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
            />
          </div>

          <div>
            <label htmlFor="reg-email" className="block text-xs font-bold text-slate-700">
              Email học sinh / giáo viên
            </label>
            <input
              id="reg-email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="hocsinh@h2edu.vn"
              className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="reg-birth-year" className="block text-xs font-bold text-slate-700">
                Năm sinh
              </label>
              <input
                id="reg-birth-year"
                data-testid="reg-birth-year"
                type="number"
                min={1950}
                max={2022}
                value={birthYear}
                onChange={(e) => setBirthYear(e.target.value)}
                className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
              />
            </div>
            <div>
              <label htmlFor="reg-password" className="block text-xs font-bold text-slate-700">
                Mật khẩu (≥ 8 ký tự)
              </label>
              <input
                id="reg-password"
                type="password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
              />
            </div>
          </div>

          {isUnder16 && (
            <div data-testid="under-16-consent-box" className="space-y-2.5 rounded-2xl border border-amber-200 bg-amber-50/70 p-3.5 text-xs">
              <div className="font-bold text-amber-900">
                Bảo vệ dữ liệu người dưới 16 tuổi (Nghị định 13 &amp; Luật BVDLCN)
              </div>
              <div>
                <label htmlFor="reg-parent-email" className="block font-semibold text-slate-700">
                  Email Phụ huynh / Người giám hộ
                </label>
                <input
                  id="reg-parent-email"
                  type="email"
                  required
                  value={parentEmail}
                  onChange={(e) => setParentEmail(e.target.value)}
                  placeholder="phuhuynh@gmail.com"
                  className="mt-1 w-full rounded-lg border border-amber-300 bg-white px-2.5 py-1.5 text-sm outline-none focus:border-indigo-500"
                />
              </div>
              <label className="flex items-start gap-2 text-slate-700">
                <input
                  type="checkbox"
                  checked={parentConsentChecked}
                  onChange={(e) => setParentConsentChecked(e.target.checked)}
                  className="mt-0.5"
                />
                <span>Phụ huynh đã đọc và đồng ý cho học sinh sử dụng tài khoản học tập trên H2Edu.</span>
              </label>
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-xl bg-indigo-600 py-2.5 text-sm font-bold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-60"
          >
            {submitting ? "Đang tạo tài khoản..." : "Tạo tài khoản miễn phí"}
          </button>
        </form>
      </div>
    </div>
  );
}

