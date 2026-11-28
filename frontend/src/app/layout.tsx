import type { Metadata } from "next";
import { Be_Vietnam_Pro, Plus_Jakarta_Sans } from "next/font/google";
import type { ReactNode } from "react";
import { resolveSiteUrl } from "@/lib/public-seo";
import "./globals.css";

const plusJakartaSans = Plus_Jakarta_Sans({
  subsets: ["latin", "vietnamese"],
  weight: ["400", "500", "600", "700", "800"],
  variable: "--font-jakarta",
  display: "swap",
});

const beVietnamPro = Be_Vietnam_Pro({
  subsets: ["latin", "vietnamese"],
  weight: ["400", "500", "600", "700", "800"],
  variable: "--font-vietnam",
  display: "swap",
});

export const metadata: Metadata = {
  // absolute canonical / Open Graph URLs for every page (a relative `alternates.canonical` resolves against it)
  metadataBase: new URL(resolveSiteUrl()),
  title: "H2Edu — Học thông minh - Thi bứt phá",
  description: "Siêu nền tảng học tập Phổ thông Lớp 1-12, luyện thi THPT/ĐGNL và Ngoại ngữ tương tác (IELTS, TOEIC, HSK, JLPT) trên H2Edu.",
  icons: {
    icon: "/img/favicon.png",
  },
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="vi" className={`${plusJakartaSans.variable} ${beVietnamPro.variable}`} suppressHydrationWarning>
      <head>
        {/* the saved theme before the first paint (no light flash in dark mode); ThemeToggleButton keeps it in sync */}
        <script
          dangerouslySetInnerHTML={{
            __html:
              "try{var t=localStorage.getItem('h2edu_theme');if(t==='dark'||(!t&&matchMedia('(prefers-color-scheme: dark)').matches))document.documentElement.classList.add('dark')}catch(e){}",
          }}
        />
      </head>
      <body className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)] antialiased">{children}</body>
    </html>
  );
}
