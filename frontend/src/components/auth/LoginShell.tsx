"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import React, { useEffect, useState } from "react";
import {
  ApiRequestError,
  apiFetch,
  buildSessionFromLoginResponse,
  buildSessionFromRawToken,
  clearAuthSession,
  DEMO_ACCOUNTS,
  getAuthSession,
  hasDemoQueryFlag,
  isDevAuthShortcutsEnabled,
  sanitizeRedirectTarget,
  setAuthSession,
  type AuthSession,
  type DemoAccountPreset,
  type LoginPayloadLike,
} from "@/lib/auth-client";
import { AuthLayout } from "@/components/auth/AuthLayout";
import { roleHomeOf } from "@/lib/role-home";
import { isDemoFallbackAllowed } from "@/lib/runtime-mode";

export interface LoginShellProps {
  fetchFn?: typeof fetch;
  onAuthenticated?: (session: AuthSession, redirectTarget: string) => void;
  demoMode?: boolean;
}

export function LoginShell({ fetchFn, onAuthenticated, demoMode }: LoginShellProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const nextRaw = searchParams.get("next");
  const nextTarget = sanitizeRedirectTarget(nextRaw);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [tenantSlug, setTenantSlug] = useState("");
  const [rawJwtInput, setRawJwtInput] = useState("");
  const [showJwtPanel, setShowJwtPanel] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submittingPresetId, setSubmittingPresetId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [endpointMissing404, setEndpointMissing404] = useState(false);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [currentSession, setCurrentSession] = useState<AuthSession | null>(null);
  const [showDemoShortcuts, setShowDemoShortcuts] = useState(Boolean(demoMode));

  useEffect(() => {
    setCurrentSession(getAuthSession());
    const search = typeof window !== "undefined" ? window.location.search : "";
    setShowDemoShortcuts(
      isDemoFallbackAllowed(search) &&
        (Boolean(demoMode) || hasDemoQueryFlag(search) || isDevAuthShortcutsEnabled(search)),
    );
  }, [demoMode]);

  const completeLogin = (session: AuthSession, message: string) => {
    setAuthSession(session);
    setCurrentSession(session);
    setSuccessMsg(message);
    setErrorMsg(null);
    setEndpointMissing404(false);
    // an explicit `?next=` wins; otherwise each role lands in its own workspace (teacher, student, author, admin)
    const target = nextRaw ? nextTarget : roleHomeOf(session);
    if (onAuthenticated) {
      onAuthenticated(session, target);
      return;
    }
    router.push(target);
  };

  const createLocalDemoSession = (preset: DemoAccountPreset): AuthSession => {
    const headerB64 = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9";
    const claims = {
      sub: preset.fallbackSession.userId,
      tenant_id: preset.fallbackSession.tenantId,
      membership_id: preset.fallbackSession.membershipId,
      roles: preset.fallbackSession.roles,
      entitlement_tier: preset.fallbackSession.entitlementTier,
      email: preset.email,
      name: preset.fallbackSession.displayName,
    };
    const jsonClaims = JSON.stringify(claims);
    const encodedClaims =
      typeof window !== "undefined" && typeof window.btoa === "function"
        ? window.btoa(unescape(encodeURIComponent(jsonClaims))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")
        : "demo_payload";
    const demoToken = `${headerB64}.${encodedClaims}.demo_local_signature`;
    return {
      accessToken: demoToken,
      ...preset.fallbackSession,
    };
  };

  const performPasswordLogin = async (
    loginEmail: string,
    loginPassword: string,
    loginTenant: string,
    demoFallbackPreset?: DemoAccountPreset,
  ) => {
    setSubmitting(true);
    if (demoFallbackPreset) {
      setSubmittingPresetId(demoFallbackPreset.id);
    }
    try {
      const response = await apiFetch("/api/v1/auth/login", {
        method: "POST",
        fetchFn,
        redirectOn401: false,
        json: {
          email: loginEmail.trim(),
          password: loginPassword,
          ...(loginTenant.trim() ? { tenant_slug: loginTenant.trim() } : {}),
        },
      });
      const payload = (await response.json()) as LoginPayloadLike;
      const session = buildSessionFromLoginResponse(payload, loginEmail.trim());
      if (!session) {
        setErrorMsg("Máy chủ không trả về access_token hợp lệ.");
        return;
      }
      completeLogin(session, `Đăng nhập thành công (${session.roles.join(", ")}). Đang chuyển hướng...`);
    } catch (error) {
      const search = typeof window !== "undefined" ? window.location.search : "";
      const canFallbackOffline =
        Boolean(demoFallbackPreset) &&
        (Boolean(demoMode) || isDemoFallbackAllowed(search)) &&
        ((error instanceof ApiRequestError && error.status === 404) || !(error instanceof ApiRequestError));

      if (canFallbackOffline && demoFallbackPreset) {
        completeLogin(
          createLocalDemoSession(demoFallbackPreset),
          `Backend không phản hồi nên đã bật phiên Demo Offline (${demoFallbackPreset.roleBadge}). Lưu ý: các API cần JWT backend sẽ yêu cầu đăng nhập khi server sẵn sàng.`,
        );
        return;
      }

      if (error instanceof ApiRequestError) {
        if (error.status === 404) {
          setEndpointMissing404(true);
          setShowJwtPanel(true);
          setErrorMsg(
            "Backend hiện chưa kích hoạt route POST /api/v1/auth/login (HTTP 404). Vui lòng dùng JWT Dev/Test bên dưới hoặc bật chế độ ?demo=1.",
          );
        } else {
          setErrorMsg(error.message);
        }
      } else {
        setErrorMsg("Không thể kết nối tới máy chủ xác thực (/api/v1/auth/login).");
      }
    } finally {
      setSubmitting(false);
      setSubmittingPresetId(null);
    }
  };

  const handlePasswordLogin = async (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    setSuccessMsg(null);
    setEndpointMissing404(false);

    if (!email.trim() || !password) {
      setErrorMsg("Vui lòng nhập đầy đủ email và mật khẩu.");
      return;
    }

    await performPasswordLogin(email, password, tenantSlug);
  };

  const handleJwtPasteLogin = (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    setSuccessMsg(null);

    const session = buildSessionFromRawToken(rawJwtInput);
    if (!session) {
      setErrorMsg("Token JWT không hợp lệ (cần dạng header.payload.signature base64url).");
      return;
    }
    completeLogin(session, `Đã nạp phiên JWT (${session.roles.join(", ")} · Tenant ${session.tenantId}).`);
  };

  const handleQuickFillPreset = (preset: DemoAccountPreset) => {
    setEmail(preset.email);
    setPassword(preset.password);
    setTenantSlug(preset.tenantSlug);
    setErrorMsg(null);
    setSuccessMsg(null);
  };

  const handleDemoSessionSignIn = async (preset: DemoAccountPreset) => {
    setEmail(preset.email);
    setPassword(preset.password);
    setTenantSlug(preset.tenantSlug);
    setErrorMsg(null);
    setSuccessMsg(null);
    setEndpointMissing404(false);
    await performPasswordLogin(preset.email, preset.password, preset.tenantSlug, preset);
  };

  const isLocalDemoToken = Boolean(currentSession?.accessToken?.endsWith(".demo_local_signature"));

  const handleLogout = () => {
    clearAuthSession();
    setCurrentSession(null);
    setSuccessMsg("Đã đăng xuất khỏi phiên hiện tại.");
    setErrorMsg(null);
  };

  return (
    <AuthLayout
      title="Đăng nhập"
      subtitle="Chào mừng bạn quay lại. Đăng nhập để tiếp tục học, luyện đề hoặc quản lý lớp."
      aside={
        <span className="muted">
          Chưa có tài khoản?{" "}
          <Link href="/dang-ky" className="font-bold text-blue-600 hover:underline dark:text-blue-400">
            Đăng ký miễn phí
          </Link>
        </span>
      }
    >
      {currentSession && (
        <div
          data-testid="active-session-card"
          className={`mb-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border px-4 py-3 text-sm ${
            isLocalDemoToken
              ? "border-amber-300 bg-amber-50 dark:border-amber-400/30 dark:bg-amber-400/10"
              : "border-emerald-200 bg-emerald-50 dark:border-emerald-500/30 dark:bg-emerald-500/10"
          }`}
        >
          <div className="min-w-0">
            <p className={`font-bold ${isLocalDemoToken ? "text-amber-900 dark:text-amber-200" : "text-emerald-900 dark:text-emerald-200"}`}>
              {isLocalDemoToken ? "Đang dùng phiên Demo Offline: " : "Bạn đang đăng nhập: "}
              {currentSession.displayName || currentSession.email || currentSession.userId}
            </p>
            <p className="muted truncate text-xs">Vai trò: {currentSession.roles.join(", ")}</p>
            {isLocalDemoToken && (
              <p className="mt-1 text-xs font-medium text-amber-900 dark:text-amber-200">
                Token offline chưa được backend ký nên API sẽ trả 401. Hãy bấm &ldquo;Vào nhanh&rdquo; bên dưới để lấy JWT thật
                từ backend.
              </p>
            )}
          </div>
          <div className="flex gap-2">
            {!isLocalDemoToken && (
              <Link href={roleHomeOf(currentSession)} className="btn btn-primary btn-sm">
                Vào không gian của tôi
              </Link>
            )}
            <button type="button" data-testid="login-page-logout-btn" onClick={handleLogout} className="btn btn-ghost btn-sm">
              Đăng xuất
            </button>
          </div>
        </div>
      )}

      {errorMsg && (
        <div
          role="alert"
          data-testid="login-error-banner"
          className="mb-5 rounded-2xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-200"
        >
          <p className="font-bold">Không thể đăng nhập</p>
          <p className="mt-0.5">{errorMsg}</p>
          {endpointMissing404 && (
            <p className="mt-1 text-xs">
              Gợi ý dev: Tạo JWT HS256 bằng secret backend và dán vào mục &ldquo;Dán JWT Dev/Test&rdquo; bên dưới.
            </p>
          )}
        </div>
      )}

      {successMsg && (
        <div
          data-testid="login-success-banner"
          className="mb-5 rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-semibold text-emerald-900 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-200"
        >
          {successMsg}
        </div>
      )}

      <form onSubmit={handlePasswordLogin} className="card space-y-4 p-6">
        <div>
          <label htmlFor="login-email" className="label">
            Email
          </label>
          <input
            id="login-email"
            data-testid="login-email-input"
            type="email"
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="ban@truong.edu.vn"
            className="input"
          />
        </div>

        <div>
          <label htmlFor="login-password" className="label">
            Mật khẩu
          </label>
          <input
            id="login-password"
            data-testid="login-password-input"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="••••••••"
            className="input"
          />
        </div>

        <details className="group" open={Boolean(tenantSlug) || undefined}>
          <summary className="muted cursor-pointer list-none text-xs font-semibold hover:text-blue-600">
            <span className="group-open:hidden">+ Đăng nhập bằng mã trường</span>
            <span className="hidden group-open:inline">− Mã trường</span>
          </summary>
          <div className="mt-2">
            <label htmlFor="login-tenant" className="label">
              Mã trường (nếu nhà trường cấp)
            </label>
            <input
              id="login-tenant"
              data-testid="login-tenant-input"
              type="text"
              value={tenantSlug}
              onChange={(e) => setTenantSlug(e.target.value)}
              placeholder="vd: thpt-chu-van-an"
              className="input"
            />
          </div>
        </details>

        <button type="submit" data-testid="login-submit-btn" disabled={submitting} className="btn btn-primary btn-lg w-full disabled:opacity-60">
          {submitting ? "Đang đăng nhập..." : "Đăng nhập"}
        </button>
      </form>

      {/* developer tools: only in demo / dev mode, or when the login route itself is missing */}
      {(showDemoShortcuts || endpointMissing404) && (
        <div className="mt-5 rounded-2xl border border-dashed border-slate-300 p-4 dark:border-slate-700">
          <button
            type="button"
            data-testid="toggle-jwt-panel-btn"
            onClick={() => setShowJwtPanel((prev) => !prev)}
            className="flex w-full items-center justify-between text-left text-sm font-bold hover:text-blue-600"
          >
            <span>Dán JWT Dev/Test</span>
            <span className="muted text-xs">{showJwtPanel ? "Thu gọn ▲" : "Mở rộng ▼"}</span>
          </button>
          {showJwtPanel && (
            <form onSubmit={handleJwtPasteLogin} className="mt-3 space-y-3">
              <textarea
                data-testid="raw-jwt-input"
                rows={3}
                value={rawJwtInput}
                onChange={(e) => setRawJwtInput(e.target.value)}
                placeholder="eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
                className="input font-mono text-xs"
              />
              <button type="submit" data-testid="raw-jwt-submit-btn" className="btn btn-ghost btn-sm">
                Lưu phiên từ Access Token JWT
              </button>
            </form>
          )}
        </div>
      )}

      {showDemoShortcuts && (
        <section
          data-testid="demo-accounts-panel"
          className="mt-5 rounded-2xl border border-amber-200 bg-amber-50/70 p-4 dark:border-amber-400/30 dark:bg-amber-400/5"
        >
          <h2 className="text-sm font-extrabold text-amber-900 dark:text-amber-200">Tài khoản demo</h2>
          <p className="mt-0.5 text-xs text-amber-900 dark:text-amber-200/80">
            Mật khẩu chung <code className="rounded bg-white px-1.5 py-0.5 font-mono font-bold dark:bg-slate-900">Demo@12345</code>{" "}
            · Mã trường <code className="rounded bg-white px-1.5 py-0.5 font-mono font-bold dark:bg-slate-900">h2edu-demo</code>
          </p>
          <div className="mt-3 grid gap-2">
            {DEMO_ACCOUNTS.map((preset) => (
              <div
                key={preset.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-white p-3 dark:border-slate-700 dark:bg-slate-900"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="chip bg-slate-900 text-white dark:bg-slate-700">{preset.roleBadge}</span>
                    <span className="text-sm font-bold">{preset.label}</span>
                  </div>
                  <p className="muted mt-0.5 truncate text-xs">{preset.email}</p>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    data-testid={`demo-fill-${preset.id}`}
                    disabled={submitting}
                    onClick={() => handleQuickFillPreset(preset)}
                    className="btn btn-ghost btn-sm disabled:opacity-60"
                  >
                    Điền form
                  </button>
                  <button
                    type="button"
                    data-testid={`demo-instant-${preset.id}`}
                    disabled={submitting}
                    onClick={() => void handleDemoSessionSignIn(preset)}
                    className="btn btn-amber btn-sm disabled:opacity-60"
                  >
                    {submittingPresetId === preset.id ? "Đang vào..." : "Vào nhanh"}
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </AuthLayout>
  );
}
