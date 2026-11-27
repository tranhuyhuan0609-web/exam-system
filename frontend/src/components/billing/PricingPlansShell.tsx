"use client";

import Link from "next/link";
import React, { useEffect, useState } from "react";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";
import { hasAuthToken } from "@/lib/auth-client";
import { workspaceCall } from "@/lib/workspace-api";

export interface PlanDto {
  code?: string;
  name: string;
  price_vnd?: number;
  billing_cycle?: string;
  features?: readonly string[];
}

const DEFAULT_PUBLIC_PLANS: readonly PlanDto[] = [
  {
    code: "FREE",
    name: "Học sinh Miễn phí",
    price_vnd: 0,
    billing_cycle: "Trọn đời",
    features: ["100% Học liệu 3 bộ sách K12 & Giải SGK", "Ngân hàng câu hỏi & Đề thi thử công khai", "Flashcards FSRS v5 cơ bản"],
  },
  {
    code: "PRO_STUDENT",
    name: "Học sinh Bứt phá PRO",
    price_vnd: 79000,
    billing_cycle: "tháng",
    features: ["Gia sư AI Socratic không giới hạn", "Lộ trình IRT & Sổ tay câu sai tự động D05", "Luyện Ngoại ngữ 4 kỹ năng & ĐGNL HSA/V-ACT/TSA"],
  },
  {
    code: "SCHOOL_B2B",
    name: "Nhà trường & Trung tâm",
    price_vnd: 0,
    billing_cycle: "Theo sĩ số",
    features: ["Tách đề PDF thông minh & Studio BBox", "Phòng thi 5.000 CCU chống mất bài + Live Proctor", "Chấm tự luận Rubric co-grading & Sổ điểm LMS"],
  },
];

export interface PricingPlansShellProps {
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function PricingPlansShell({ fetchFn, apiBase = "" }: PricingPlansShellProps) {
  const [plans, setPlans] = useState<readonly PlanDto[]>(DEFAULT_PUBLIC_PLANS);

  useEffect(() => {
    if (!hasAuthToken() && !fetchFn) return;
    let active = true;
    void workspaceCall<{ items?: PlanDto[] } | PlanDto[]>({
      url: "/api/v1/plans",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then((res) => {
      if (!active || !res.ok || !res.data) return;
      const list = Array.isArray(res.data) ? res.data : res.data.items;
      if (Array.isArray(list) && list.length > 0) {
        setPlans(list);
      }
    });
    return () => {
      active = false;
    };
  }, [apiBase, fetchFn]);

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <H2EduHeader activeRoute="goi-dich-vu" userTier="FREE" showTierSwitcher={false} />

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-6">
        <div className="text-center">
          <span className="inline-flex rounded-full bg-indigo-50 px-3 py-1 text-xs font-bold text-indigo-700">
            Minh bạch • Thanh toán VietQR / PayOS
          </span>
          <h1 className="mt-2.5 text-3xl font-extrabold tracking-tight text-slate-900">
            Gói Dịch vụ Học tập &amp; Trường học H2Edu
          </h1>
          <p className="mt-2 text-sm text-slate-600">
            Học liệu chuẩn hóa K12 luôn miễn phí. Nâng cấp PRO để mở khóa Gia sư AI và phân tích năng lực chuyên sâu.
          </p>
        </div>

        <div className="grid gap-5 md:grid-cols-3">
          {plans.map((plan, idx) => {
            const highlight = idx === 1 || plan.code === "PRO_STUDENT";
            return (
              <article
                key={plan.code ?? plan.name}
                className={`bento-card flex flex-col justify-between rounded-3xl p-6 ${
                  highlight ? "border-indigo-400 ring-2 ring-indigo-100" : ""
                }`}
              >
                <div>
                  <h2 className="text-lg font-extrabold text-slate-900">{plan.name}</h2>
                  <div className="mt-3 flex items-baseline gap-1">
                    <span className="text-3xl font-extrabold tabular-nums text-indigo-700">
                      {typeof plan.price_vnd === "number" && plan.price_vnd > 0
                        ? `${plan.price_vnd.toLocaleString("vi-VN")}đ`
                        : plan.code === "SCHOOL_B2B"
                          ? "Liên hệ"
                          : "0đ"}
                    </span>
                    {plan.billing_cycle && <span className="text-xs text-slate-500">/ {plan.billing_cycle}</span>}
                  </div>
                  <ul className="mt-4 space-y-2 text-xs text-slate-700">
                    {(plan.features ?? []).map((f) => (
                      <li key={f} className="flex items-start gap-2">
                        <span className="font-bold text-teal-600">✓</span>
                        <span>{f}</span>
                      </li>
                    ))}
                  </ul>
                </div>
                <Link
                  href={plan.code === "FREE" ? "/hoc-lieu" : "/dang-ky"}
                  className={`mt-6 inline-flex w-full items-center justify-center rounded-xl py-2.5 text-xs font-bold transition ${
                    highlight
                      ? "bg-indigo-600 text-white hover:bg-indigo-700"
                      : "border border-slate-300 bg-white text-slate-800 hover:bg-slate-50"
                  }`}
                >
                  {plan.code === "FREE" ? "Học miễn phí ngay" : "Chọn gói này"}
                </Link>
              </article>
            );
          })}
        </div>
      </main>
    </div>
  );
}

