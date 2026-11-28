import React from "react";
import { HomeDirectorySections } from "@/components/auth/HomeDirectorySections";
import { LiveWorkspacePanel } from "@/components/auth/LiveWorkspacePanel";
import { H2EduInteractiveHome } from "@/components/home/H2EduInteractiveHome";
import { SiteFooter } from "@/components/site/SiteFooter";
import { SiteHeader } from "@/components/site/SiteHeader";

export default function HomePage() {
  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <SiteHeader />
      <main id="noi-dung" className="min-h-[70vh]">
        <H2EduInteractiveHome />

        <section className="container-x mt-16" aria-label="Không gian làm việc">
          <div className="card p-6 sm:p-8">
            <p className="eyebrow">Không gian làm việc</p>
            <h2 className="mt-2 text-2xl font-extrabold tracking-tight">Học sinh · Giáo viên · Studio</h2>
            <p className="muted mt-1 text-sm">
              Vào thẳng lớp học, ngân hàng câu hỏi, ma trận tạo đề hoặc phòng thi.
            </p>
            <LiveWorkspacePanel />
            <HomeDirectorySections />
          </div>
        </section>
      </main>
      <SiteFooter />
    </div>
  );
}
