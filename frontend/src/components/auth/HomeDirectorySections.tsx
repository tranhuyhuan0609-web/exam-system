"use client";

import Link from "next/link";
import React, { useEffect, useState } from "react";
import {
  AUTH_CHANGED_EVENT,
  canAccessAdminOps,
  canAccessStudioBank,
  canAccessTeacherLms,
  getAuthSession,
  type AuthSession,
} from "@/lib/auth-client";
import { StudentSelfQuizWidget } from "@/components/portal/StudentSelfQuizWidget";

export function HomeDirectorySections() {
  const [session, setSession] = useState<AuthSession | null>(null);

  useEffect(() => {
    const sync = () => setSession(getAuthSession());
    sync();
    window.addEventListener(AUTH_CHANGED_EVENT, sync);
    return () => window.removeEventListener(AUTH_CHANGED_EVENT, sync);
  }, []);

  // Signed-out visitors see every demo workspace link; signed-in users see only what their role may open.
  const isSignedIn = session !== null;
  const showBankStudio = !isSignedIn || canAccessStudioBank(session);
  const showTeacherTools = !isSignedIn || canAccessTeacherLms(session);
  const showAdminOps = !isSignedIn || canAccessAdminOps(session);

  return (
    <div className="mt-7 space-y-6">
      {/* 4 Portal Hub Cards (from V1 index.html upgraded to Tailwind) */}
      <section aria-label="4 mục học tập trọng tâm">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-xs font-extrabold uppercase tracking-wider text-slate-500">
            Cổng học tập H2Edu · Chọn lộ trình của bạn
          </h2>
          <span className="text-xs font-semibold text-blue-700">Trọng tâm: Toán 12 · THPTQG 2025</span>
        </div>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
          <Link
            href="/phong-thi/demo-attempt?demo=1"
            className="group flex flex-col justify-between rounded-2xl border border-blue-200 bg-white p-4 shadow-2xs transition hover:border-blue-500 hover:shadow-sm"
          >
            <div>
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-blue-100 text-lg">
                  📝
                </span>
                <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[11px] font-bold text-blue-700">
                  Thi thử 3 phần
                </span>
              </div>
              <h3 className="mt-3 text-sm font-extrabold text-slate-900 group-hover:text-blue-700">
                Luyện đề THPTQG 2025
              </h3>
              <p className="mt-1 text-xs text-slate-600">
                Phòng thi chuẩn ABCD, Đúng/Sai 4 ý, Trả lời ngắn kèm auto-save 2 tầng.
              </p>
            </div>
            <span className="mt-3 text-xs font-bold text-blue-700">Vào phòng thi mẫu →</span>
          </Link>

          <Link
            href="/hoc-lieu/cong-thuc-bayes"
            className="group flex flex-col justify-between rounded-2xl border border-indigo-200 bg-white p-4 shadow-2xs transition hover:border-indigo-500 hover:shadow-sm"
          >
            <div>
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-100 text-lg">
                  📚
                </span>
                <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-bold text-indigo-700">
                  SGK KNTT 4 cấp
                </span>
              </div>
              <h3 className="mt-3 text-sm font-extrabold text-slate-900 group-hover:text-indigo-700">
                Học liệu &amp; Lý thuyết Bayes
              </h3>
              <p className="mt-1 text-xs text-slate-600">
                Công thức đóng khung, phương pháp giải, ví dụ mẫu và bài luyện tương tác.
              </p>
            </div>
            <span className="mt-3 text-xs font-bold text-indigo-700">Mở học liệu 4 cấp →</span>
          </Link>

          <Link
            href="/lo-trinh"
            className="group flex flex-col justify-between rounded-2xl border border-emerald-200 bg-white p-4 shadow-2xs transition hover:border-emerald-500 hover:shadow-sm"
          >
            <div>
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-100 text-lg">
                  🧠
                </span>
                <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-bold text-emerald-700">
                  Khắc phục lỗ hổng
                </span>
              </div>
              <h3 className="mt-3 text-sm font-extrabold text-slate-900 group-hover:text-emerald-700">
                Lộ trình &amp; Sổ tay câu sai
              </h3>
              <p className="mt-1 text-xs text-slate-600">
                Theo dõi điểm yếu từng chuyên đề và ôn lại câu sai đến khi làm đúng 2 lần liên tiếp.
              </p>
            </div>
            <span className="mt-3 text-xs font-bold text-emerald-700">Xem lộ trình học →</span>
          </Link>

          <Link
            href="/teacher/exam-builder"
            className="group flex flex-col justify-between rounded-2xl border border-amber-200 bg-white p-4 shadow-2xs transition hover:border-amber-500 hover:shadow-sm"
          >
            <div>
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-amber-100 text-lg">
                  🎓
                </span>
                <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-bold text-amber-800">
                  Dành cho Giáo viên
                </span>
              </div>
              <h3 className="mt-3 text-sm font-extrabold text-slate-900 group-hover:text-amber-700">
                Tạo đề &amp; Quản lý Lớp
              </h3>
              <p className="mt-1 text-xs text-slate-600">
                Chọn chủ đề &amp; số câu, upload PDF cho AI tự giải, phổ điểm &amp; xuất CSV.
              </p>
            </div>
            <span className="mt-3 text-xs font-bold text-amber-800">Mở Teacher LMS →</span>
          </Link>
        </div>
      </section>

      <StudentSelfQuizWidget />

      <section aria-label="Không gian Học sinh">
        <h2 className="mb-2.5 text-xs font-extrabold uppercase tracking-wider text-slate-500">
          1. Không gian Học sinh (Workspace 1 – 2)
        </h2>
        <div className="flex flex-wrap gap-2.5">
          <Link
            href="/hoc-lieu/cong-thuc-bayes"
            className="inline-flex items-center rounded-lg bg-indigo-700 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-800"
          >
            Mở Học liệu Bayes (Workspace 1)
          </Link>
          <Link
            href="/lo-trinh"
            className="inline-flex items-center rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-800 transition hover:bg-slate-50"
          >
            Lộ trình học
          </Link>
          <Link
            href="/so-tay-cau-sai"
            className="inline-flex items-center rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-800 transition hover:bg-slate-50"
          >
            Sổ tay câu sai
          </Link>
          <Link
            href="/phong-thi/demo-attempt?demo=1"
            className="inline-flex items-center rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white transition hover:bg-blue-800"
          >
            Mở Phòng thi mẫu (Workspace 2)
          </Link>
        </div>
      </section>

      {(showBankStudio || showTeacherTools) && (
        <section aria-label="Không gian Giáo viên và Studio">
          <h2 className="mb-2.5 text-xs font-extrabold uppercase tracking-wider text-slate-500">
            2. Không gian Giáo viên, Ngân hàng đề &amp; Studio (Workspace 3 – 5)
          </h2>
          <div className="flex flex-wrap gap-2.5">
            {showBankStudio && (
              <>
                <Link
                  href="/studio/questions"
                  className="inline-flex items-center rounded-lg bg-emerald-700 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-800"
                >
                  Ngân hàng Câu hỏi C01
                </Link>
                <Link
                  href="/studio/imports"
                  className="inline-flex items-center rounded-lg bg-sky-700 px-4 py-2 text-sm font-semibold text-white transition hover:bg-sky-800"
                >
                  Nạp file đề PDF &amp; Hàng đợi
                </Link>
                <Link
                  href="/studio/imports/demo-run/review"
                  className="inline-flex items-center rounded-lg border border-indigo-300 bg-indigo-50 px-4 py-2 text-sm font-semibold text-indigo-800 transition hover:bg-indigo-100"
                >
                  Duyệt BBox đề nhập (Workspace 3)
                </Link>
                <Link
                  href="/studio/content/cong-thuc-bayes"
                  className="inline-flex items-center rounded-lg border border-emerald-300 bg-emerald-50 px-4 py-2 text-sm font-semibold text-emerald-800 transition hover:bg-emerald-100"
                >
                  Block Studio (Workspace 4)
                </Link>
                <Link
                  href="/studio/questions/new"
                  className="inline-flex items-center rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-800 transition hover:bg-slate-50"
                >
                  Soạn câu hỏi C01
                </Link>
              </>
            )}
            {showTeacherTools && (
              <>
                <Link
                  href="/teacher/exam-builder"
                  className="inline-flex items-center rounded-lg border border-amber-300 bg-amber-50 px-4 py-2 text-sm font-semibold text-amber-900 transition hover:bg-amber-100"
                >
                  Tạo đề &amp; Ma trận Toán 12 (Workspace 5)
                </Link>
                <Link
                  href="/teacher/classes/class-12a1"
                  className="inline-flex items-center rounded-lg border border-amber-300 bg-white px-4 py-2 text-sm font-semibold text-amber-900 transition hover:bg-amber-50"
                >
                  Lớp học 12A1 LMS (Workspace 5)
                </Link>
              </>
            )}
          </div>
        </section>
      )}

      {showAdminOps && (
        <section aria-label="Quản trị Hệ thống">
          <h2 className="mb-2.5 text-xs font-extrabold uppercase tracking-wider text-slate-500">
            3. Quản trị Vận hành &amp; Nguồn dữ liệu (Workspace 6)
          </h2>
          <div className="flex flex-wrap gap-2.5">
            <Link
              href="/admin/ops"
              className="inline-flex items-center rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 text-sm font-semibold text-white transition hover:bg-slate-800"
            >
              Admin Ops &amp; SLO (Workspace 6)
            </Link>
            <Link
              href="/admin/sources"
              className="inline-flex items-center rounded-lg border border-slate-300 bg-slate-100 px-4 py-2 text-sm font-semibold text-slate-800 transition hover:bg-slate-200"
            >
              Drive Pairing &amp; Drift (Workspace 6)
            </Link>
            <Link
              href="/admin/takedowns"
              className="inline-flex items-center rounded-lg border border-rose-300 bg-rose-50 px-4 py-2 text-sm font-semibold text-rose-900 transition hover:bg-rose-100"
            >
              DMCA &amp; Takedowns (Workspace 6)
            </Link>
          </div>
        </section>
      )}
    </div>
  );
}
