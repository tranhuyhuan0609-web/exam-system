import { Mail, MapPin, ShieldCheck } from "lucide-react";
import Link from "next/link";
import React from "react";
import { SiteLogo } from "./SiteHeader";

const COLUMNS: readonly { title: string; links: readonly [string, string][] }[] = [
  {
    title: "Phổ thông 1–12",
    links: [
      ["Kho học liệu 3 bộ sách", "/hoc-lieu"],
      ["Ngân hàng câu hỏi", "/cau-hoi"],
      ["Đề thi thử TN THPT", "/de-thi"],
      ["Tạo đề luyện theo dạng", "/luyen-de"],
    ],
  },
  {
    title: "Ngoại ngữ & Đại học",
    links: [
      ["Tiếng Anh · IELTS · TOEIC", "/ngoai-ngu"],
      ["Flashcard từ vựng FSRS", "/flashcards"],
      ["Đánh giá năng lực HSA · V-ACT · TSA", "/dgnl"],
      ["Học phần Đại học", "/dai-hoc"],
    ],
  },
  {
    title: "Thông tin",
    links: [
      ["Bảng giá học sinh & nhà trường", "/goi-dich-vu"],
      ["Quyền riêng tư (Nghị định 13)", "/tai-khoan/bao-mat"],
      ["Xác nhận phụ huynh (< 16 tuổi)", "/xac-nhan-phu-huynh"],
      ["Cổng giáo viên", "/teacher/exam-builder"],
    ],
  },
];

/** The site footer of the H2Edu design. */
export function SiteFooter() {
  return (
    <footer className="mt-16 border-t border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-950/60" data-testid="site-footer">
      <div className="container-x grid gap-10 py-12 sm:grid-cols-2 lg:grid-cols-5">
        <div className="lg:col-span-2">
          <SiteLogo />
          <p className="muted mt-4 max-w-sm text-sm leading-relaxed">
            Siêu nền tảng học tập phổ thông 1–12, luyện thi THPT/ĐGNL và ngoại ngữ cho học sinh Việt Nam. Không quảng
            cáo, học liệu chuẩn GDPT 2018.
          </p>
          <ul className="muted mt-4 space-y-2 text-sm">
            <li className="flex gap-2">
              <MapPin className="mt-0.5 h-4 w-4 shrink-0" />
              Hà Nội, Việt Nam
            </li>
            <li className="flex gap-2">
              <Mail className="mt-0.5 h-4 w-4 shrink-0" />
              hotro@h2edu.vn
            </li>
            <li className="flex gap-2">
              <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" />
              Bảo vệ dữ liệu theo NĐ 13/2023/NĐ-CP
            </li>
          </ul>
        </div>
        {COLUMNS.map((col) => (
          <div key={col.title}>
            <p className="text-sm font-extrabold">{col.title}</p>
            <ul className="muted mt-3 space-y-2 text-sm">
              {col.links.map(([label, href]) => (
                <li key={href + label}>
                  <Link href={href} className="hover:text-blue-600 dark:hover:text-blue-400">
                    {label}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <div className="border-t border-slate-100 dark:border-slate-800">
        <div className="container-x muted flex flex-col gap-2 py-5 text-xs sm:flex-row sm:justify-between">
          <span>© 2026 H2Edu.</span>
          <span>Điều khoản · Quyền riêng tư · Chính sách nội dung</span>
        </div>
      </div>
    </footer>
  );
}
