"use client";

import Link from "next/link";
import React from "react";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";

const HIGHER_ED_GROUPS = [
  {
    group: "Khối Toán – Kỹ thuật",
    badge: "4 học phần cốt lõi",
    accent: "bg-indigo-50 text-indigo-700 border-indigo-200",
    courses: [
      { code: "CALC1", title: "Giải tích 1", desc: "Giới hạn, đạo hàm, tích phân hàm một biến & chuỗi số." },
      { code: "CALC2", title: "Giải tích 2", desc: "Hàm nhiều biến, tích phân bội, tích phân đường & mặt." },
      { code: "LALG", title: "Đại số tuyến tính", desc: "Ma trận, định thức, không gian vectơ, ánh xạ tuyến tính." },
      { code: "PROB", title: "Xác suất thống kê", desc: "Biến ngẫu nhiên, phân phối chuẩn, ước lượng & kiểm định giả thuyết." },
      { code: "PHYS1", title: "Vật lý đại cương", desc: "Cơ học, Nhiệt động lực học, Điện từ học cơ bản." },
    ],
  },
  {
    group: "Khối Công nghệ Thông tin",
    badge: "3 học phần nền tảng",
    accent: "bg-teal-50 text-teal-800 border-teal-200",
    courses: [
      { code: "PROG_C", title: "Nhập môn Lập trình C / Python", desc: "Biến, hàm, con trỏ, mảng, tệp tin và tư duy thuật toán." },
      { code: "DSA", title: "Cấu trúc dữ liệu & Giải thuật", desc: "Danh sách liên kết, cây, đồ thị, sắp xếp & quy hoạch động." },
      { code: "DB", title: "Cơ sở dữ liệu", desc: "Mô hình quan hệ, SQL chuẩn hóa, chuẩn BCNF & giao dịch ACID." },
    ],
  },
  {
    group: "Khối Kinh tế & Quản trị",
    badge: "3 học phần đại cương",
    accent: "bg-amber-50 text-amber-900 border-amber-200",
    courses: [
      { code: "MICRO", title: "Kinh tế học Vi mô", desc: "Cung cầu, độ co giãn, hành vi người tiêu dùng & cấu trúc thị trường." },
      { code: "MACRO", title: "Kinh tế học Vĩ mô", desc: "GDP, lạm phát, chính sách tài khóa & tiền tệ." },
      { code: "ACC", title: "Nguyên lý Kế toán", desc: "Tài khoản, bảng cân đối kế toán & báo cáo kết quả kinh doanh." },
    ],
  },
] as const;

export function HigherEdHubShell() {
  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <H2EduHeader activeRoute="hoc-lieu" userTier="FREE" showTierSwitcher={false} />

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-6">
        <section className="bento-card rounded-3xl p-6 sm:p-8">
          <span className="inline-flex rounded-full bg-teal-50 px-3 py-1 text-xs font-bold text-teal-800">
            H2Edu University • 11 Học phần Đại học Đại cương
          </span>
          <h1 className="mt-3 text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">
            Chương trình Đại học Đại cương &amp; Ôn thi Giữa kỳ / Cuối kỳ
          </h1>
          <p className="mt-2 max-w-2xl text-sm text-slate-600">
            Hệ thống hóa giáo trình tóm tắt công thức KaTeX và ngân hàng đề thi thử cho sinh viên năm 1–2 khối Kỹ thuật, CNTT và Kinh tế.
          </p>
        </section>

        <div className="space-y-6">
          {HIGHER_ED_GROUPS.map((grp) => (
            <section key={grp.group} className="bento-card rounded-3xl p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-lg font-extrabold text-slate-900">{grp.group}</h2>
                <span className={`rounded-full border px-2.5 py-0.5 text-xs font-bold ${grp.accent}`}>
                  {grp.badge}
                </span>
              </div>
              <div className="mt-4 grid gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
                {grp.courses.map((course) => (
                  <Link
                    key={course.code}
                    href={`/tim-kiem?q=${encodeURIComponent(course.title)}`}
                    className="rounded-2xl border border-slate-200/90 bg-slate-50/70 p-4 transition hover:border-indigo-300 hover:bg-white hover:shadow-xs"
                  >
                    <div className="font-mono text-[11px] font-bold text-indigo-700">{course.code}</div>
                    <div className="mt-1 text-sm font-bold text-slate-900">{course.title}</div>
                    <p className="mt-1 text-xs leading-relaxed text-slate-600">{course.desc}</p>
                  </Link>
                ))}
              </div>
            </section>
          ))}
        </div>
      </main>
    </div>
  );
}

