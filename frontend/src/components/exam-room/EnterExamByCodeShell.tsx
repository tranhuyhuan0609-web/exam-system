"use client";

import Link from "next/link";
import React, { useCallback, useEffect, useState } from "react";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import {
  AUTH_CHANGED_EVENT,
  getAuthSession,
  hasAuthToken,
  type AuthSession,
} from "@/lib/auth-client";
import { isUuid, workspaceCall } from "@/lib/workspace-api";

interface ShareAssessmentPayload {
  readonly id: string;
  readonly title: string;
  readonly subject_code: string;
  readonly grade_band: string;
  readonly exam_type_code: string;
  readonly visibility_scope: string;
  readonly access_tier: string;
  readonly share_code: string | null;
  readonly publication_status: string;
  readonly duration_seconds: number;
  readonly question_count: number;
}

export interface EnterExamByCodeShellProps {
  readonly code: string;
  readonly fetchFn?: typeof fetch;
  readonly apiBase?: string;
  readonly onOpenAttempt?: (attemptId: string) => void;
  /** Where sign-in brings the learner back (default `/de-thi/<code>`); a public paper passes its "Làm bài" URL. */
  readonly returnPath?: string;
}

export function EnterExamByCodeShell({
  code,
  returnPath,
  fetchFn,
  apiBase = "",
  onOpenAttempt,
}: EnterExamByCodeShellProps) {
  const [session, setSession] = useState<AuthSession | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [paper, setPaper] = useState<ShareAssessmentPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);

  useEffect(() => {
    const sync = () => {
      setSession(getAuthSession());
      setAuthChecked(true);
    };
    sync();
    window.addEventListener(AUTH_CHANGED_EVENT, sync);
    return () => window.removeEventListener(AUTH_CHANGED_EVENT, sync);
  }, []);

  const loadPaper = useCallback(async () => {
    if (!hasAuthToken()) return;
    setLoading(true);
    setError(null);
    setErrorStatus(null);
    const res = await workspaceCall<ShareAssessmentPayload>({
      url: `/api/v1/assessments/by-code/${encodeURIComponent(code.trim())}`,
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setLoading(false);
    if (!res.ok || !res.data) {
      setError(res.ok ? "Không tìm thấy đề thi theo mã hoặc liên kết này." : res.error);
      setErrorStatus(res.ok ? 404 : res.status);
      return;
    }
    setPaper(res.data);
  }, [apiBase, code, fetchFn]);

  useEffect(() => {
    if (!authChecked || !session) return;
    void loadPaper();
  }, [authChecked, loadPaper, session]);

  const handleStart = async () => {
    if (!paper) return;
    setStarting(true);
    setError(null);
    setErrorStatus(null);
    const res = await workspaceCall<{ attempt_id?: string }>({
      url: "/api/v1/exam-sessions/start",
      method: "POST",
      json: { assessment_id: paper.id },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setStarting(false);
    if (!res.ok || !isUuid(res.data?.attempt_id)) {
      setError(res.ok ? "Không thể mở phòng thi." : res.error);
      setErrorStatus(res.ok ? 500 : res.status);
      return;
    }
    const attemptId = res.data!.attempt_id!;
    if (onOpenAttempt) {
      onOpenAttempt(attemptId);
    } else if (typeof window !== "undefined") {
      window.location.assign(`/phong-thi/${attemptId}`);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <H2EduHeader activeRoute="hoc-lieu" userTier="STUDENT_PRO" showTierSwitcher={false} />
      <main className="mx-auto max-w-xl px-4 py-10">
        {!authChecked ? (
          <div className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-600 shadow-xs">
            Đang kiểm tra phiên đăng nhập...
          </div>
        ) : !session ? (
          <section
            data-testid="enter-exam-auth-prompt"
            className="rounded-2xl border border-amber-200 bg-white p-6 text-center shadow-xs"
          >
            <h1 className="text-lg font-extrabold text-slate-900">Đăng nhập để vào làm bài thi</h1>
            <p className="mt-2 text-xs text-slate-600">
              Mã đề / liên kết: <code className="rounded bg-slate-100 px-2 py-0.5 font-mono">{code}</code>
            </p>
            <Link
              href={`/dang-nhap?next=${encodeURIComponent(returnPath ?? `/de-thi/${code}`)}`}
              className="mt-4 inline-block rounded-xl bg-blue-700 px-5 py-2.5 text-sm font-bold text-white hover:bg-blue-800"
            >
              Đăng nhập ngay
            </Link>
          </section>
        ) : (
          <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
            <WorkspaceApiAlert
              message={error}
              status={errorStatus}
              onDismiss={() => {
                setError(null);
                setErrorStatus(null);
              }}
            />
            {loading && <p className="text-sm text-slate-600">Đang tìm đề thi...</p>}
            {paper && (
              <div data-testid="enter-exam-paper-card" className="space-y-4">
                <div>
                  <span className="inline-block rounded-full bg-blue-50 px-2.5 py-0.5 text-[11px] font-bold text-blue-700">
                    Đề thi từ giáo viên · Mã {paper.share_code ?? code}
                  </span>
                  <h1 className="mt-2 text-xl font-extrabold text-slate-900">{paper.title}</h1>
                  <p className="mt-1 text-xs text-slate-600">
                    Môn: <strong>{paper.subject_code}</strong> · Khối: <strong>{paper.grade_band}</strong> ·{" "}
                    <strong>{paper.question_count}</strong> câu hỏi ·{" "}
                    <strong>{Math.round(paper.duration_seconds / 60)}</strong> phút
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    data-testid="enter-exam-start-btn"
                    disabled={starting}
                    onClick={() => void handleStart()}
                    className="rounded-xl bg-blue-700 px-5 py-2.5 text-sm font-bold text-white hover:bg-blue-800 disabled:opacity-50"
                  >
                    {starting ? "Đang mở phòng thi..." : "Bắt đầu / Tiếp tục làm bài →"}
                  </button>
                  <Link
                    href="/"
                    className="rounded-xl border border-slate-300 px-4 py-2.5 text-xs font-bold text-slate-700 hover:bg-slate-50"
                  >
                    Về Trang chủ
                  </Link>
                </div>
              </div>
            )}
          </section>
        )}
      </main>
    </div>
  );
}
