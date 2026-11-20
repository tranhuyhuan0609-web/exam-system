"use client";

import Link from "next/link";
import React, { useCallback, useEffect, useState } from "react";
import { AuthStatusBadge } from "@/components/auth/AuthStatusBadge";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import {
  AUTH_CHANGED_EVENT,
  buildSessionFromLoginResponse,
  clearAuthSession,
  getAuthSession,
  getProblemReason,
  setAuthSession,
  type AuthSession,
  type LoginPayloadLike,
} from "@/lib/auth-client";
import { workspaceCall } from "@/lib/workspace-api";

export interface ClassInviteInfo {
  readonly invite_code: string;
  readonly class_name: string;
  readonly academic_year: string;
  readonly school_name: string;
  readonly tenant_slug: string;
}

interface RegisterResponsePayload extends LoginPayloadLike {
  readonly account_status?: string;
  readonly tenant_slug?: string;
  readonly invite_class_id?: string | null;
}

interface JoinByCodeResponsePayload {
  readonly class_id: string;
  readonly class_name: string;
  readonly academic_year: string;
  readonly already_member: boolean;
}

export interface JoinClassByInviteShellProps {
  readonly inviteCode: string;
  readonly initialInvite?: ClassInviteInfo | null;
  readonly fetchFn?: typeof fetch;
  readonly apiBase?: string;
}

function mapReasonMessage(reason: string | null, status: number, fallback: string): string {
  if (status === 429) {
    return "Bạn đã gửi quá nhiều yêu cầu. Vui lòng đợi một lát rồi thử lại.";
  }
  switch (reason) {
    case "INVITE_NOT_FOUND":
      return "Mã mời không tồn tại hoặc lớp học đã đóng.";
    case "EMAIL_TAKEN":
      return "Email này đã có tài khoản. Vui lòng chuyển sang tab Đăng nhập bằng mật khẩu hiện có.";
    case "WEAK_PASSWORD":
      return "Mật khẩu phải có tối thiểu 8 ký tự.";
    case "INVALID_EMAIL":
      return "Địa chỉ email không đúng định dạng.";
    case "INVALID_BIRTH_YEAR":
      return "Năm sinh không hợp lệ (ví dụ: 2008).";
    case "TENANT_REQUIRED":
      return "Thiếu mã mời lớp hoặc mã trường hợp lệ.";
    case "REGISTRATION_CLOSED":
      return "Trường học hiện chỉ cho phép đăng ký thông qua mã mời hợp lệ của giáo viên.";
    case "INVITE_OTHER_TENANT":
      return "Tài khoản bạn đang đăng nhập thuộc trường khác. Vui lòng đăng xuất và đăng nhập vào trường của mã mời này.";
    default:
      return fallback;
  }
}

export function JoinClassByInviteShell({
  inviteCode,
  initialInvite = null,
  fetchFn,
  apiBase = "",
}: JoinClassByInviteShellProps) {
  const [inviteInfo, setInviteInfo] = useState<ClassInviteInfo | null>(initialInvite);
  const [inviteLoading, setInviteLoading] = useState<boolean>(initialInvite === null);
  const [inviteError, setInviteError] = useState<string | null>(null);
  const [inviteErrorStatus, setInviteErrorStatus] = useState<number | null>(null);

  const [session, setSession] = useState<AuthSession | null>(null);
  const [authTab, setAuthTab] = useState<"register" | "login">("register");

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [birthYear, setBirthYear] = useState("2008");

  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionErrorStatus, setActionErrorStatus] = useState<number | null>(null);
  const [otherTenantPrompt, setOtherTenantPrompt] = useState<string | null>(null);
  const [parentalConsentPending, setParentalConsentPending] = useState(false);
  const [joinedResult, setJoinedResult] = useState<JoinByCodeResponsePayload | null>(null);

  useEffect(() => {
    const sync = () => setSession(getAuthSession());
    sync();
    window.addEventListener(AUTH_CHANGED_EVENT, sync);
    return () => window.removeEventListener(AUTH_CHANGED_EVENT, sync);
  }, []);

  useEffect(() => {
    if (initialInvite !== null || apiBase === "__OFFLINE__") {
      setInviteLoading(false);
      return;
    }
    let active = true;
    setInviteLoading(true);
    setInviteError(null);
    void workspaceCall<ClassInviteInfo>({
      url: `/api/v1/classes/invite/${encodeURIComponent(inviteCode)}`,
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then((res) => {
      if (!active) return;
      setInviteLoading(false);
      if (!res.ok) {
        const reason = getProblemReason(res.problem);
        setInviteError(mapReasonMessage(reason, res.status, res.error));
        setInviteErrorStatus(res.status);
        return;
      }
      if (res.data) {
        setInviteInfo(res.data);
      }
    });
    return () => {
      active = false;
    };
  }, [apiBase, fetchFn, initialInvite, inviteCode]);

  const executeJoinClass = useCallback(
    async (overrideToken?: string | null) => {
      setOtherTenantPrompt(null);
      const res = await workspaceCall<JoinByCodeResponsePayload>({
        url: "/api/v1/classes/join-by-code",
        method: "POST",
        json: { invite_code: inviteInfo?.invite_code ?? inviteCode },
        fetchFn:
          overrideToken && !fetchFn
            ? (input, init) => {
                const headers = new Headers(init?.headers);
                if (!headers.has("Authorization")) {
                  headers.set("Authorization", `Bearer ${overrideToken}`);
                }
                return fetch(input, { ...init, headers });
              }
            : fetchFn,
        apiBase,
        redirectOn401: false,
      });

      if (!res.ok) {
        const reason = getProblemReason(res.problem);
        const rawTenant = res.problem?.extensions?.tenant_slug;
        if (reason === "INVITE_OTHER_TENANT" && typeof rawTenant === "string") {
          setOtherTenantPrompt(rawTenant);
        }
        setActionError(
          res.status === 403 && !reason
            ? "Chỉ tài khoản Học sinh (LEARNER) mới có thể tham gia lớp bằng mã mời."
            : mapReasonMessage(reason, res.status, res.error),
        );
        setActionErrorStatus(res.status);
        return;
      }
      if (res.data) {
        setJoinedResult(res.data);
      }
    },
    [apiBase, fetchFn, inviteCode, inviteInfo?.invite_code],
  );

  const handleRegisterAndJoin = async (event: React.FormEvent) => {
    event.preventDefault();
    setActionError(null);
    setActionErrorStatus(null);
    setOtherTenantPrompt(null);
    setParentalConsentPending(false);

    const parsedYear = Number(birthYear.trim());
    if (!email.trim() || !password || !displayName.trim() || !Number.isInteger(parsedYear)) {
      setActionError("Vui lòng nhập đầy đủ họ tên, email, năm sinh và mật khẩu (≥ 8 ký tự).");
      return;
    }

    setSubmitting(true);
    const regRes = await workspaceCall<RegisterResponsePayload>({
      url: "/api/v1/auth/register",
      method: "POST",
      json: {
        email: email.trim(),
        password,
        display_name: displayName.trim(),
        birth_year: parsedYear,
        invite_code: inviteInfo?.invite_code ?? inviteCode,
        tenant_slug: null,
      },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });

    if (!regRes.ok) {
      setSubmitting(false);
      const reason = getProblemReason(regRes.problem);
      if (reason === "EMAIL_TAKEN" || regRes.status === 409) {
        setAuthTab("login");
      }
      setActionError(mapReasonMessage(reason, regRes.status, regRes.error));
      setActionErrorStatus(regRes.status);
      return;
    }

    const payload = regRes.data;
    if (!payload || payload.account_status === "PENDING_PARENTAL_CONSENT" || !payload.access_token) {
      setSubmitting(false);
      setParentalConsentPending(true);
      return;
    }

    const builtSession = buildSessionFromLoginResponse(payload, email.trim());
    if (builtSession) {
      setAuthSession(builtSession);
      setSession(builtSession);
    }
    await executeJoinClass(payload.access_token);
    setSubmitting(false);
  };

  const handleLoginAndJoin = async (event: React.FormEvent) => {
    event.preventDefault();
    setActionError(null);
    setActionErrorStatus(null);
    setOtherTenantPrompt(null);

    if (!email.trim() || !password) {
      setActionError("Vui lòng nhập email và mật khẩu.");
      return;
    }

    setSubmitting(true);
    const loginRes = await workspaceCall<LoginPayloadLike>({
      url: "/api/v1/auth/login",
      method: "POST",
      json: {
        email: email.trim(),
        password,
        ...(inviteInfo?.tenant_slug ? { tenant_slug: inviteInfo.tenant_slug } : {}),
      },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });

    if (!loginRes.ok) {
      setSubmitting(false);
      const reason = getProblemReason(loginRes.problem);
      setActionError(mapReasonMessage(reason, loginRes.status, loginRes.error));
      setActionErrorStatus(loginRes.status);
      return;
    }

    const builtSession = loginRes.data ? buildSessionFromLoginResponse(loginRes.data, email.trim()) : null;
    if (!builtSession) {
      setSubmitting(false);
      setActionError("Máy chủ không trả về access_token hợp lệ.");
      return;
    }
    setAuthSession(builtSession);
    setSession(builtSession);
    await executeJoinClass(builtSession.accessToken);
    setSubmitting(false);
  };

  const handleJoinAsSignedIn = async () => {
    setActionError(null);
    setActionErrorStatus(null);
    setSubmitting(true);
    await executeJoinClass();
    setSubmitting(false);
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-4xl items-center justify-between gap-3 px-4 py-3">
          <Link href="/" className="flex items-center gap-2.5">
            <img
              src="/img/logo_transparent_128.png"
              alt="H2Edu Logo"
              className="h-9 w-9 rounded-xl object-contain"
            />
            <div>
              <span className="text-base font-extrabold text-slate-900">H2Edu · Tham gia Lớp học</span>
              <p className="text-[11px] text-slate-500">Học thông minh - Thi bứt phá</p>
            </div>
          </Link>
          <AuthStatusBadge />
        </div>
      </header>

      <main className="mx-auto max-w-2xl space-y-5 px-4 py-8">
        {inviteLoading ? (
          <div data-testid="invite-loading" className="rounded-2xl border border-slate-200 bg-white p-6 text-center text-sm text-slate-600">
            Đang kiểm tra thông tin lớp học từ mã mời <code>{inviteCode}</code>...
          </div>
        ) : inviteError ? (
          <section
            data-testid="invite-error-card"
            className="rounded-2xl border border-rose-200 bg-white p-6 text-center shadow-xs"
          >
            <div className="mx-auto inline-flex h-12 w-12 items-center justify-center rounded-full bg-rose-100 text-xl">
              !
            </div>
            <h1 className="mt-3 text-lg font-extrabold text-slate-900">Không thể dùng mã mời này</h1>
            <p className="mt-1.5 text-sm text-rose-800">
              {inviteError} {inviteErrorStatus ? `(HTTP ${inviteErrorStatus})` : ""}
            </p>
            <Link
              href="/"
              className="mt-5 inline-block rounded-xl bg-slate-900 px-4 py-2 text-xs font-bold text-white hover:bg-slate-800"
            >
              Quay về Trang chủ H2Edu
            </Link>
          </section>
        ) : (
          <>
            {/* Class Card */}
            <section
              data-testid="invite-class-card"
              className="rounded-2xl border border-blue-200 bg-gradient-to-br from-blue-50 via-white to-indigo-50 p-6 shadow-xs"
            >
              <span className="inline-flex rounded-full bg-blue-100 px-2.5 py-0.5 text-[11px] font-bold text-blue-800">
                Lời mời tham gia lớp học
              </span>
              <h1 className="mt-2 text-2xl font-extrabold text-slate-900">
                {inviteInfo?.class_name ?? "Lớp học H2Edu"}
              </h1>
              <div className="mt-2 flex flex-wrap gap-3 text-xs text-slate-700">
                <span>
                  Trường: <strong>{inviteInfo?.school_name}</strong>
                </span>
                <span>·</span>
                <span>
                  Năm học: <strong>{inviteInfo?.academic_year}</strong>
                </span>
                <span>·</span>
                <span>
                  Mã mời: <code className="rounded bg-white px-1.5 py-0.5 font-bold text-blue-800">{inviteInfo?.invite_code ?? inviteCode}</code>
                </span>
              </div>
            </section>

            {actionError && (
              <WorkspaceApiAlert
                message={actionError}
                status={actionErrorStatus}
                onDismiss={() => setActionError(null)}
              />
            )}

            {otherTenantPrompt && (
              <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-950">
                <p className="font-bold">
                  Bạn đang đăng nhập ở trường khác. Trường của lớp này là <code>{otherTenantPrompt}</code>.
                </p>
                <button
                  type="button"
                  data-testid="switch-tenant-login-btn"
                  onClick={() => {
                    clearAuthSession();
                    setSession(null);
                    setAuthTab("login");
                    setOtherTenantPrompt(null);
                    setActionError(null);
                  }}
                  className="mt-2 rounded-lg bg-amber-700 px-3 py-1.5 font-bold text-white hover:bg-amber-800"
                >
                  Đăng xuất &amp; Đăng nhập vào trường {otherTenantPrompt}
                </button>
              </div>
            )}

            {parentalConsentPending ? (
              <section
                data-testid="parental-consent-pending-card"
                className="rounded-2xl border border-amber-300 bg-amber-50 p-6 shadow-xs"
              >
                <h2 className="text-lg font-extrabold text-amber-950">
                  Tài khoản đã tạo — đang chờ phụ huynh xác nhận
                </h2>
                <p className="mt-2 text-sm text-amber-900">
                  Theo quy định bảo vệ học sinh dưới 16 tuổi, tài khoản của bạn đang ở trạng thái{" "}
                  <code>PENDING_PARENTAL_CONSENT</code>. Sau khi phụ huynh xác nhận, bạn có thể đăng nhập lại qua link mời này để vào lớp{" "}
                  <strong>{inviteInfo?.class_name}</strong>.
                </p>
                <Link
                  href="/"
                  className="mt-4 inline-block rounded-xl bg-amber-800 px-4 py-2 text-xs font-bold text-white hover:bg-amber-900"
                >
                  Về Trang chủ
                </Link>
              </section>
            ) : joinedResult ? (
              <section
                data-testid="join-class-success-card"
                className="rounded-2xl border border-emerald-300 bg-emerald-50 p-6 shadow-xs"
              >
                <h2 className="text-lg font-extrabold text-emerald-950">
                  {joinedResult.already_member
                    ? `Bạn đã là thành viên của ${joinedResult.class_name}`
                    : `Tham gia ${joinedResult.class_name} thành công!`}
                </h2>
                <p className="mt-1.5 text-sm text-emerald-900">
                  Năm học {joinedResult.academic_year}. Bạn đã sẵn sàng làm bài kiểm tra và xem lộ trình học của lớp.
                </p>
                <div className="mt-4 flex flex-wrap gap-2.5">
                  <Link
                    href="/lo-trinh"
                    className="rounded-xl bg-emerald-700 px-4 py-2 text-xs font-bold text-white hover:bg-emerald-800"
                  >
                    Xem Lộ trình học
                  </Link>
                  <Link
                    href="/"
                    className="rounded-xl border border-emerald-300 bg-white px-4 py-2 text-xs font-bold text-emerald-900 hover:bg-emerald-100"
                  >
                    Mở Bảng điều khiển / Bài thi
                  </Link>
                </div>
              </section>
            ) : session ? (
              <section
                data-testid="signed-in-join-card"
                className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs space-y-4"
              >
                <div>
                  <h2 className="text-base font-extrabold text-slate-900">Xác nhận tham gia lớp học</h2>
                  <p className="mt-1 text-xs text-slate-600">
                    Đang đăng nhập với tài khoản <strong>{session.displayName || session.email || session.userId}</strong>{" "}
                    ({session.roles.join(", ")}).
                  </p>
                </div>
                <div className="flex flex-wrap gap-2.5">
                  <button
                    type="button"
                    disabled={submitting}
                    data-testid="confirm-join-class-btn"
                    onClick={() => void handleJoinAsSignedIn()}
                    className="rounded-xl bg-blue-700 px-5 py-2.5 text-sm font-bold text-white hover:bg-blue-800 disabled:opacity-50"
                  >
                    {submitting ? "Đang xác nhận..." : `Vào lớp ${inviteInfo?.class_name ?? ""}`}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      clearAuthSession();
                      setSession(null);
                    }}
                    className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-bold text-slate-700 hover:bg-slate-50"
                  >
                    Dùng tài khoản khác
                  </button>
                </div>
              </section>
            ) : (
              <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
                <div role="tablist" className="mb-5 grid grid-cols-2 gap-2 rounded-xl bg-slate-100 p-1">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={authTab === "register"}
                    data-testid="tab-student-register"
                    onClick={() => {
                      setAuthTab("register");
                      setActionError(null);
                    }}
                    className={`rounded-lg py-2 text-xs font-extrabold transition ${
                      authTab === "register"
                        ? "bg-white text-blue-800 shadow-2xs"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    Tạo tài khoản Học sinh mới
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={authTab === "login"}
                    data-testid="tab-student-login"
                    onClick={() => {
                      setAuthTab("login");
                      setActionError(null);
                    }}
                    className={`rounded-lg py-2 text-xs font-extrabold transition ${
                      authTab === "login"
                        ? "bg-white text-blue-800 shadow-2xs"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    Đã có tài khoản — Đăng nhập
                  </button>
                </div>

                {authTab === "register" ? (
                  <form onSubmit={(e) => void handleRegisterAndJoin(e)} className="space-y-3.5">
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <label className="block text-xs font-bold text-slate-700">
                        Họ và tên học sinh
                        <input
                          type="text"
                          required
                          value={displayName}
                          onChange={(e) => setDisplayName(e.target.value)}
                          placeholder="Nguyễn Văn A"
                          data-testid="register-name-input"
                          className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm text-slate-900"
                        />
                      </label>
                      <label className="block text-xs font-bold text-slate-700">
                        Năm sinh
                        <input
                          type="number"
                          min={1950}
                          max={2025}
                          required
                          value={birthYear}
                          onChange={(e) => setBirthYear(e.target.value)}
                          data-testid="register-birthyear-input"
                          className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm text-slate-900"
                        />
                      </label>
                    </div>
                    <label className="block text-xs font-bold text-slate-700">
                      Email
                      <input
                        type="email"
                        required
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder="hocsinh@example.com"
                        data-testid="register-email-input"
                        className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm text-slate-900"
                      />
                    </label>
                    <label className="block text-xs font-bold text-slate-700">
                      Mật khẩu (tối thiểu 8 ký tự)
                      <input
                        type="password"
                        minLength={8}
                        required
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        data-testid="register-password-input"
                        className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm text-slate-900"
                      />
                    </label>
                    <button
                      type="submit"
                      disabled={submitting}
                      data-testid="register-submit-btn"
                      className="w-full rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-extrabold text-white hover:bg-blue-800 disabled:opacity-50"
                    >
                      {submitting ? "Đang tạo tài khoản & vào lớp..." : "Đăng ký & Tham gia lớp ngay"}
                    </button>
                  </form>
                ) : (
                  <form onSubmit={(e) => void handleLoginAndJoin(e)} className="space-y-3.5">
                    <label className="block text-xs font-bold text-slate-700">
                      Email
                      <input
                        type="email"
                        required
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        data-testid="invite-login-email-input"
                        className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm text-slate-900"
                      />
                    </label>
                    <label className="block text-xs font-bold text-slate-700">
                      Mật khẩu
                      <input
                        type="password"
                        required
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        data-testid="invite-login-password-input"
                        className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm text-slate-900"
                      />
                    </label>
                    <button
                      type="submit"
                      disabled={submitting}
                      data-testid="invite-login-submit-btn"
                      className="w-full rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-extrabold text-white hover:bg-blue-800 disabled:opacity-50"
                    >
                      {submitting ? "Đang đăng nhập & vào lớp..." : "Đăng nhập & Vào lớp"}
                    </button>
                  </form>
                )}
              </section>
            )}
          </>
        )}
      </main>
    </div>
  );
}
