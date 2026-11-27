"use client";

import Link from "next/link";
import React, { useEffect, useState } from "react";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";
import { workspaceCall } from "@/lib/workspace-api";

export interface DgnlFrameworkDto {
  code: string;
  name: string;
  description?: string | null;
  total_questions?: number | null;
  duration_minutes?: number | null;
  scale_label?: string | null;
}

const DEFAULT_DGNL_TRACKS: readonly DgnlFrameworkDto[] = [
  {
    code: "DGNL_HSA",
    name: "ĐGNL ĐHQG Hà Nội (HSA)",
    description: "150 câu / 195 phút • Toán học & Xử lý số liệu, Văn học - Ngôn ngữ, Phần 3 tự chọn Khoa học hoặc Tiếng Anh.",
    total_questions: 150,
    duration_minutes: 195,
    scale_label: "Thang 150 điểm",
  },
  {
    code: "DGNL_VACT",
    name: "ĐGNL ĐHQG TP.HCM (V-ACT)",
    description: "120 câu / 150 phút • Sử dụng ngôn ngữ, Toán học - Tư duy logic & Phân tích số liệu, Giải quyết vấn đề.",
    total_questions: 120,
    duration_minutes: 150,
    scale_label: "Thang 1.200 điểm (IRT)",
  },
  {
    code: "DGTD_TSA",
    name: "Đánh giá Tư duy ĐHBK Hà Nội (TSA)",
    description: "100 câu / 150 phút • Tư duy Toán học, Tư duy Đọc hiểu và Tư duy Khoa học / Giải quyết vấn đề.",
    total_questions: 100,
    duration_minutes: 150,
    scale_label: "Thang 100 điểm",
  },
];

export interface DgnlHubShellProps {
  initialFrameworks?: readonly DgnlFrameworkDto[];
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function DgnlHubShell({
  initialFrameworks = [],
  fetchFn,
  apiBase = "",
}: DgnlHubShellProps) {
  const [frameworks, setFrameworks] = useState<readonly DgnlFrameworkDto[]>(
    initialFrameworks.length > 0 ? initialFrameworks : DEFAULT_DGNL_TRACKS,
  );
  const [selectedCode, setSelectedCode] = useState<string | null>(null);
  const [detailMatricesCount, setDetailMatricesCount] = useState<number | null>(null);

  useEffect(() => {
    if (initialFrameworks.length > 0) return;
    let active = true;
    void workspaceCall<DgnlFrameworkDto[]>({
      url: "/api/v1/assessment-frameworks",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then((res) => {
      if (active && res.ok && Array.isArray(res.data)) {
        const filtered = res.data.filter(
          (item) => item.code.startsWith("DGNL_") || item.code.startsWith("DGTD_"),
        );
        if (filtered.length > 0) {
          setFrameworks(filtered);
        }
      }
    });
    return () => {
      active = false;
    };
  }, [apiBase, fetchFn, initialFrameworks.length]);

  const inspectFramework = async (code: string) => {
    setSelectedCode(code);
    setDetailMatricesCount(null);
    const res = await workspaceCall<{ blueprint_templates?: unknown[]; templates?: unknown[] }>({
      url: `/api/v1/assessment-frameworks/${encodeURIComponent(code)}`,
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    if (res.ok && res.data) {
      const list = res.data.blueprint_templates ?? res.data.templates ?? [];
      setDetailMatricesCount(Array.isArray(list) ? list.length : 0);
    }
  };

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <H2EduHeader activeRoute="dgnl" userTier="FREE" showTierSwitcher={false} />

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-6">
        <section className="bento-card rounded-3xl p-6 sm:p-8">
          <span className="inline-flex rounded-full bg-indigo-50 px-3 py-1 text-xs font-bold text-indigo-700">
            Luyện thi Đánh giá Năng lực &amp; Đánh giá Tư duy
          </span>
          <h1 className="mt-3 text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">
            Cổng Luyện thi HSA · V-ACT · TSA Chuẩn Ma trận 2025
          </h1>
          <p className="mt-2 max-w-2xl text-sm text-slate-600">
            Cấu trúc đề thi mô phỏng đúng thời gian, số câu và thang điểm quy đổi của ĐHQGHN, ĐHQG-HCM và ĐHBK Hà Nội.
          </p>
        </section>

        <div className="grid gap-5 md:grid-cols-3">
          {frameworks.map((fw) => (
            <article key={fw.code} className="bento-card flex flex-col justify-between rounded-3xl p-6">
              <div>
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-bold">
                  <span className="rounded-full bg-teal-50 px-2.5 py-0.5 text-teal-800">{fw.code}</span>
                  {fw.scale_label && (
                    <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-amber-900">{fw.scale_label}</span>
                  )}
                </div>
                <h2 className="mt-3 text-lg font-extrabold text-slate-900">{fw.name}</h2>
                {fw.description && <p className="mt-2 text-xs leading-relaxed text-slate-600">{fw.description}</p>}
                {(fw.total_questions || fw.duration_minutes) && (
                  <div className="mt-3 flex gap-3 text-xs font-semibold text-indigo-700">
                    {fw.total_questions && <span>{fw.total_questions} câu</span>}
                    {fw.duration_minutes && <span>· {fw.duration_minutes} phút</span>}
                  </div>
                )}
              </div>

              <div className="mt-5 flex flex-wrap gap-2">
                <button
                  type="button"
                  data-testid={`inspect-fw-${fw.code}`}
                  onClick={() => void inspectFramework(fw.code)}
                  className="flex-1 rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs font-bold text-indigo-800 hover:bg-indigo-100"
                >
                  Xem ma trận chuẩn
                </button>
                <Link
                  href="/de-thi"
                  className="rounded-xl bg-indigo-600 px-3 py-2 text-xs font-bold text-white hover:bg-indigo-700"
                >
                  Thi thử
                </Link>
              </div>
            </article>
          ))}
        </div>

        {selectedCode && (
          <section data-testid="dgnl-matrix-detail" className="bento-card rounded-2xl border-indigo-200 bg-indigo-50/40 p-5 text-xs">
            <span className="font-extrabold text-indigo-900">Khung đề {selectedCode}:</span>{" "}
            {detailMatricesCount !== null
              ? `Tìm thấy ${detailMatricesCount} mẫu ma trận chuẩn hóa trên hệ thống.`
              : "Đang tải chi tiết cấu trúc ma trận..."}
          </section>
        )}
      </main>
    </div>
  );
}

