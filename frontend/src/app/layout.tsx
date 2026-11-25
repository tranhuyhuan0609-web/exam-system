import type { Metadata } from "next";
import type { ReactNode } from "react";
import { resolveSiteUrl } from "@/lib/public-seo";
import "./globals.css";

export const metadata: Metadata = {
  // absolute canonical / Open Graph URLs for every page (a relative `alternates.canonical` resolves against it)
  metadataBase: new URL(resolveSiteUrl()),
  title: "H2Edu — Học thông minh - Thi bứt phá",
  description: "Nền tảng luyện thi THPTQG 2025 chuẩn hóa — Học liệu 4 cấp & Không gian phòng thi trực tuyến H2Edu.",
  icons: {
    icon: "/img/favicon.png",
  },
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="vi">
      <body className="min-h-screen bg-slate-50 text-slate-900 antialiased">{children}</body>
    </html>
  );
}
