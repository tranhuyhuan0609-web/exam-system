"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useEffect, useMemo, useState } from "react";
import { AuthLayout } from "@/components/auth/AuthLayout";
import {
  apiFetch,
  buildSessionFromLoginResponse,
  formatProblemMessage,
  getProblemReason,
  parseProblemDetail,
  sanitizeRedirectTarget,
  setAuthSession,
  type LoginPayloadLike,
} from "@/lib/auth-client";

export interface RegisterShellProps {
  fetchFn?: typeof fetch;
}

const DEFAULT_DEMO_INVITE_CODE = "class-12a1";

export function RegisterShell({ fetchFn }: RegisterShellProps) {
  const router = useRouter();
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [birthYear, setBirthYear] = useState<string>("2007");
  const [inviteCode, setInviteCode] = useState<string>(DEFAULT_DEMO_INVITE_CODE);
  const [tenantSlug, setTenantSlug] = useState<string>("");
  const [nextTarget, setNextTarget] = useState<string>("/");
  const [parentEmail, setParentEmail] = useState("");
  const [parentConsentChecked, setParentConsentChecked] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [audience, setAudience] = useState<"student" | "teacher">("student");

  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const paramInvite = params.get("invite") ?? params.get("invite_code");
    const paramTenant = params.get("tenant") ?? params.get("tenant_slug");
    const paramNext = params.get("next");
    if (paramInvite) setInviteCode(paramInvite);
    if (paramTenant) {
      setTenantSlug(paramTenant);
      if (!paramInvite) setInviteCode("");
    }
    if (paramNext) setNextTarget(sanitizeRedirectTarget(paramNext));
    if (params.get("role") === "teacher") setAudience("teacher");
  }, []);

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
    if (new TextEncoder().encode(password).length > 72) {
      setErrorMsg("Mật khẩu tối đa 72 bytes. Vui lòng rút gọn bớt.");
      return;
    }
    const cleanInvite = inviteCode.trim();
    const cleanTenant = tenantSlug.trim();
    if (!cleanInvite && !cleanTenant) {
      setErrorMsg("Vui lòng nhập Mã mời lớp (VD: class-12a1) hoặc Mã trường đã mở tự đăng ký.");
      return;
    }
    if (isUnder16 && (!parentEmail.trim() || !parentConsentChecked)) {
      setErrorMsg("Học sinh dưới 16 tuổi cần email phụ huynh và xác nhận đồng ý theo Luật BVDLCN.");
      return;
    }

    const parsedYear = Number(birthYear);
    const payload: Record<string, unknown> = {
      email: email.trim(),
      password,
      display_name: displayName.trim(),
      ...(Number.isInteger(parsedYear) && parsedYear >= 1900 ? { birth_year: parsedYear } : {}),
      ...(cleanInvite ? { invite_code: cleanInvite } : { tenant_slug: cleanTenant }),
    };

    setSubmitting(true);
    try {
      const res = await apiFetch("/api/v1/auth/register", {
        method: "POST",
        fetchFn,
        redirectOn401: false,
        throwOnError: false,
        json: payload,
      });
      if (!res.ok) {
        const problem = await parseProblemDetail(res);
        const reason = getProblemReason(problem);
        if (reason === "EMAIL_TAKEN") {
          setErrorMsg("Email này đã được đăng ký trước đó. Vui lòng chuyển sang trang Đăng nhập.");
        } else if (reason === "INVITE_NOT_FOUND") {
          setErrorMsg("Mã mời lớp không tồn tại hoặc lớp đã đóng (gợi ý demo: class-12a1).");
        } else if (reason === "REGISTRATION_CLOSED") {
          setErrorMsg("Trường này chưa mở tự đăng ký tự do. Hãy nhập Mã mời lớp (VD: class-12a1).");
        } else {
          setErrorMsg(formatProblemMessage(problem));
        }
        return;
      }

      const data = (await res.json()) as LoginPayloadLike & {
        account_status?: string;
        tenant_slug?: string;
        invite_class_id?: string | null;
      };

      const session = buildSessionFromLoginResponse(
        {
          ...data,
          email: email.trim(),
          display_name: displayName.trim(),
        },
        email.trim(),
      );

      if (session) {
        if (cleanInvite) {
          try {
            await apiFetch("/api/v1/classes/join-by-code", {
              method: "POST",
              fetchFn,
              token: session.accessToken,
              redirectOn401: false,
              throwOnError: false,
              json: { invite_code: cleanInvite },
            });
          } catch {
            // Optional auto-join should never block finished registration
          }
        }
        setAuthSession(session);
        setSuccessMsg("Đăng ký & đăng nhập tài khoản H2Edu thành công! Đang chuyển hướng...");
        setTimeout(() => {
          router.push(nextTarget);
        }, 500);
        return;
      }

      setSuccessMsg(
        isUnder16 || data.account_status === "PENDING_PARENTAL_CONSENT"
          ? "Đăng ký thành công! Học sinh dưới 16 tuổi cần phụ huynh xác nhận đồng ý trước khi đăng nhập (tại /phu-huynh/dong-y)."
          : "Đăng ký tài khoản H2Edu thành công! Bạn có thể đăng nhập ngay.",
      );
      if (!isUnder16) {
        setTimeout(() => {
          router.push("/dang-nhap");
        }, 900);
      }
    } catch {
      setErrorMsg("Không thể kết nối máy chủ đăng ký. Vui lòng thử lại.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      title="Tạo tài khoản"
      subtitle="Miễn phí cho học sinh. Vào lớp bằng mã mời thầy cô gửi."
      aside={
        <span className="muted">
          Đã có tài khoản?{" "}
          <Link href="/dang-nhap" className="font-bold text-blue-600 hover:underline dark:text-blue-400">
            Đăng nhập
          </Link>
        </span>
      }
    >
      <div className="tabbar mb-4 w-full" role="tablist" aria-label="Bạn là">
        <button
          type="button"
          role="tab"
          aria-selected={audience === "student"}
          onClick={() => setAudience("student")}
          className="tab flex-1 justify-center"
        >
          Học sinh
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={audience === "teacher"}
          data-testid="reg-teacher-tab"
          onClick={() => setAudience("teacher")}
          className="tab flex-1 justify-center"
        >
          Giáo viên
        </button>
      </div>

      {audience === "teacher" ? (
        <div className="card space-y-3 p-6 text-sm" data-testid="reg-teacher-info">
          <p className="font-extrabold">Tài khoản giáo viên do nhà trường cấp</p>
          <p className="muted leading-relaxed">
            Nhà trường tạo tài khoản và gán lớp cho thầy cô, nên thầy cô không cần đăng ký ở đây. Khi đã có tài khoản, đăng
            nhập là vào thẳng <b>Không gian giáo viên</b>: tạo đề, giao bài và xem kết quả lớp.
          </p>
          <ul className="muted space-y-1 text-xs">
            <li>• Trường chưa dùng H2Edu? Gửi email cho chúng tôi để mở tài khoản trường.</li>
            <li>• Đã có tài khoản nhưng quên mật khẩu? Liên hệ quản trị của trường.</li>
          </ul>
          <div className="flex flex-wrap gap-2 pt-1">
            <Link href="/dang-nhap?next=/giao-vien" className="btn btn-primary">
              Đăng nhập giáo viên
            </Link>
            <a href="mailto:hotro@h2edu.vn" className="btn btn-ghost">
              Liên hệ mở tài khoản trường
            </a>
          </div>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="card space-y-4 p-6">
          {errorMsg && (
            <div
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-semibold text-rose-800 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-200"
            >
              {errorMsg}
            </div>
          )}
          {successMsg && (
            <div
              role="status"
              className="rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs font-semibold text-emerald-900 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-200"
            >
              {successMsg}
            </div>
          )}

          <div>
            <label htmlFor="reg-name" className="label">
              Họ và tên
            </label>
            <input
              id="reg-name"
              type="text"
              required
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="Nguyễn Minh Anh"
              className="input"
            />
          </div>

          <div>
            <label htmlFor="reg-email" className="label">
              Email
            </label>
            <input
              id="reg-email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="hocsinh@h2edu.vn"
              className="input"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="reg-birth-year" className="label">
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
                className="input"
              />
            </div>
            <div>
              <label htmlFor="reg-password" className="label">
                Mật khẩu (≥ 8 ký tự)
              </label>
              <input
                id="reg-password"
                data-testid="reg-password"
                type="password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="input"
              />
            </div>
          </div>

          <div>
            <div className="flex items-center justify-between">
              <label htmlFor="reg-invite-code" className="label">
                Mã mời lớp học
              </label>
              {inviteCode.trim() !== DEFAULT_DEMO_INVITE_CODE && (
                <button
                  type="button"
                  data-testid="reg-use-demo-invite"
                  onClick={() => setInviteCode(DEFAULT_DEMO_INVITE_CODE)}
                  className="mb-1.5 text-[11px] font-semibold text-blue-600 hover:underline dark:text-blue-400"
                >
                  Dùng {DEFAULT_DEMO_INVITE_CODE}
                </button>
              )}
            </div>
            <input
              id="reg-invite-code"
              data-testid="reg-invite-code"
              type="text"
              value={inviteCode}
              onChange={(e) => setInviteCode(e.target.value)}
              placeholder="class-12a1"
              className="input"
            />
            <p className="muted mt-1 text-[11px]">Thầy cô gửi mã này để bạn vào đúng lớp ngay khi tạo tài khoản.</p>
          </div>

          <details className="group" open={Boolean(tenantSlug) || undefined}>
            <summary className="muted cursor-pointer list-none text-xs font-semibold hover:text-blue-600">
              <span className="group-open:hidden">+ Không có mã lớp? Dùng mã trường</span>
              <span className="hidden group-open:inline">− Mã trường</span>
            </summary>
            <div className="mt-2">
              <label htmlFor="reg-tenant-slug" className="label">
                Mã trường (nếu trường mở tự đăng ký)
              </label>
              <input
                id="reg-tenant-slug"
                data-testid="reg-tenant-slug"
                type="text"
                disabled={Boolean(inviteCode.trim())}
                value={tenantSlug}
                onChange={(e) => setTenantSlug(e.target.value)}
                placeholder={inviteCode.trim() ? "Xóa mã mời lớp để dùng mã trường" : "ma-truong"}
                className="input disabled:opacity-60"
              />
            </div>
          </details>

          {isUnder16 && (
            <div
              data-testid="under-16-consent-box"
              className="space-y-2.5 rounded-2xl border border-amber-200 bg-amber-50/70 p-3.5 text-xs dark:border-amber-400/30 dark:bg-amber-400/5"
            >
              <div className="font-bold text-amber-900 dark:text-amber-200">
                Bảo vệ dữ liệu người dưới 16 tuổi (Nghị định 13 &amp; Luật BVDLCN)
              </div>
              <div>
                <label htmlFor="reg-parent-email" className="label">
                  Email Phụ huynh / Người giám hộ
                </label>
                <input
                  id="reg-parent-email"
                  type="email"
                  required
                  value={parentEmail}
                  onChange={(e) => setParentEmail(e.target.value)}
                  placeholder="phuhuynh@gmail.com"
                  className="input"
                />
              </div>
              <label className="flex items-start gap-2">
                <input
                  type="checkbox"
                  checked={parentConsentChecked}
                  onChange={(e) => setParentConsentChecked(e.target.checked)}
                  className="mt-0.5 h-4 w-4 accent-blue-600"
                />
                <span>Phụ huynh đã đọc và đồng ý cho học sinh sử dụng tài khoản học tập trên H2Edu.</span>
              </label>
            </div>
          )}

          <button type="submit" disabled={submitting} className="btn btn-primary btn-lg w-full disabled:opacity-60">
            {submitting ? "Đang tạo tài khoản..." : "Tạo tài khoản miễn phí"}
          </button>
        </form>
      )}
    </AuthLayout>
  );
}
