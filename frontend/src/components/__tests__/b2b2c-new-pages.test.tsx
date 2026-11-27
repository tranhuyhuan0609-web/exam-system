// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RegisterShell } from "@/components/auth/RegisterShell";
import { PricingPlansShell } from "@/components/billing/PricingPlansShell";
import { StudentBentoDashboard } from "@/components/dashboard/StudentBentoDashboard";
import { FlashcardFsrsShell, type DueCardDto } from "@/components/flashcards/FlashcardFsrsShell";
import { LanguageStudioShell } from "@/components/language/LanguageStudioShell";
import { NotificationsShell } from "@/components/notifications/NotificationsShell";
import { ParentalConsentShell } from "@/components/auth/ParentalConsentShell";
import { PrivacySecurityShell } from "@/components/privacy/PrivacySecurityShell";
import { DgnlHubShell } from "@/components/higher-ed/DgnlHubShell";
import { HigherEdHubShell } from "@/components/higher-ed/HigherEdHubShell";
import { H2EduInteractiveHome } from "@/components/home/H2EduInteractiveHome";
import { ThemeToggleButton } from "@/components/public/ThemeToggleButton";
import { LiveProctorPanel } from "@/components/teacher-lms/LiveProctorPanel";
import { clearAuthSession, getAuthSession } from "@/lib/auth-client";
import { parseSseBlock } from "@/lib/sse-client";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

afterEach(() => {
  cleanup();
  clearAuthSession();
});

describe("B2B2C New Pages: /tong-quan, /flashcards, /ngoai-ngu, /dang-ky, /tai-khoan/bao-mat, /goi-dich-vu, /thong-bao", () => {
  it("FlashcardFsrsShell flips card and submits FSRS v5 rating", async () => {
    const dueCard: DueCardDto = {
      schedule_id: "sched-1",
      deck_title: "IELTS Core Vocabulary",
      reps: 1,
      lapses: 0,
      due_at: "2026-11-26T00:00:00Z",
      is_new: false,
      card: {
        id: "card-1",
        deck_id: "deck-1",
        front_md: "What does **ubiquitous** mean?",
        back_md: "Có mặt ở khắp mọi nơi.",
        headword: "ubiquitous",
        part_of_speech: "adj",
        cefr_level: "C1",
        lexical: {
          phonetic_ipa: "/juːˈbɪk.wɪ.təs/",
          example_sentence: "Smartphones have become ubiquitous in modern classrooms.",
        },
      },
    };

    const mockFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ next_review_date: "2026-11-29" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(<FlashcardFsrsShell initialDueCards={[dueCard]} fetchFn={mockFetch} />);

    expect(screen.getAllByText("ubiquitous").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("/juːˈbɪk.wɪ.təs/")).toBeTruthy();

    fireEvent.click(screen.getByTestId("fsrs-flip-btn"));
    expect(screen.getByTestId("fsrs-card-back")).toBeTruthy();

    fireEvent.click(screen.getByTestId("fsrs-rate-3"));
    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        expect.stringContaining("/api/v1/flashcards/card-1/review"),
        expect.objectContaining({ method: "POST" }),
      );
    });
  });

  it("StudentBentoDashboard renders Bento KPIs and published papers", async () => {
    const mockFetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("due-today")) {
        return Promise.resolve(
          new Response(JSON.stringify({ due_count: 14 }), { status: 200, headers: { "Content-Type": "application/json" } }),
        );
      }
      if (url.includes("published")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ items: [{ id: "p1", slug: "de-toan-1", title: "Đề Toán Sở HN 2025", subject_code: "MATH" }] }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    });

    render(<StudentBentoDashboard fetchFn={mockFetch} />);

    await waitFor(() => {
      expect(screen.getByText("14")).toBeTruthy();
      expect(screen.getByText("Đề Toán Sở HN 2025")).toBeTruthy();
    });
  });

  it("LanguageStudioShell renders 4 skills and public decks", () => {
    render(
      <LanguageStudioShell
        initialDecks={[
          {
            id: "d1",
            title: "3000 Từ vựng THPTQG",
            description: "Tổng hợp từ vựng trọng tâm",
            visibility_scope: "SYSTEM_PUBLIC",
            access_tier: "FREE",
            card_count: 120,
            due_count: 0,
          },
        ]}
      />,
    );

    expect(screen.getByText("Từ vựng Thông minh")).toBeTruthy();
    expect(screen.getByText("Luyện Nghe (Listening)")).toBeTruthy();
    expect(screen.getByText("3000 Từ vựng THPTQG")).toBeTruthy();
  });

  it("RegisterShell shows under-16 parental consent box when birth year < 16 years ago", () => {
    render(<RegisterShell />);
    fireEvent.change(screen.getByTestId("reg-birth-year"), { target: { value: "2014" } });
    expect(screen.getByTestId("under-16-consent-box")).toBeTruthy();
  });

  it("RegisterShell sends invite_code + birth_year, auto-joins class, and saves real JWT session", async () => {
    const header = Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url");
    const body = Buffer.from(
      JSON.stringify({ sub: "new-hs-1", tenant_id: "tenant-demo-uuid", roles: ["LEARNER"] }),
    ).toString("base64url");
    const regJwt = `${header}.${body}.sig`;

    const mockFetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/v1/auth/register")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              access_token: regJwt,
              account_status: "ACTIVE",
              tenant_id: "tenant-demo-uuid",
              tenant_slug: "h2edu-demo",
              membership_id: "mem-new-1",
              user_id: "new-hs-1",
              roles: ["LEARNER"],
              entitlement_tier: "FREE",
              invite_class_id: "cls-12a1",
              expires_in: 3600,
            }),
            { status: 201, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ class_id: "cls-12a1", already_member: false }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    });

    render(<RegisterShell fetchFn={mockFetch} />);
    fireEvent.change(screen.getByPlaceholderText("Nguyễn Minh Anh"), { target: { value: "Lê Bảo Ngọc" } });
    fireEvent.change(screen.getByPlaceholderText("hocsinh@h2edu.vn"), { target: { value: "ngoc@h2edu.vn" } });
    fireEvent.change(screen.getByTestId("reg-password"), { target: { value: "MatKhau@123" } });
    fireEvent.change(screen.getByTestId("reg-birth-year"), { target: { value: "2007" } });
    fireEvent.click(screen.getByRole("button", { name: /Tạo tài khoản miễn phí/i }));

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        "/api/v1/auth/register",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            email: "ngoc@h2edu.vn",
            password: "MatKhau@123",
            display_name: "Lê Bảo Ngọc",
            birth_year: 2007,
            invite_code: "class-12a1",
          }),
        }),
      );
    });

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        "/api/v1/classes/join-by-code",
        expect.objectContaining({
          method: "POST",
          headers: expect.objectContaining({ Authorization: `Bearer ${regJwt}` }),
        }),
      );
    });
    expect(getAuthSession()?.accessToken).toBe(regJwt);
    clearAuthSession();
  });

  it("PrivacySecurityShell calls data-erasure-requests on exact confirmation phrase", async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ certificate_id: "CERT-999", key_destroyed: true }), {
        status: 201,
        headers: { "Content-Type": "application/json" },
      }),
    );
    render(<PrivacySecurityShell fetchFn={mockFetch} />);
    fireEvent.change(screen.getByTestId("erase-confirm-input"), { target: { value: "XOA TAI KHOAN" } });
    fireEvent.click(screen.getByTestId("erase-submit-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("erasure-certificate")).toBeTruthy();
    });
  });

  it("PricingPlansShell and NotificationsShell render plans and mark read", async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "Content-Type": "application/json" } }),
    );
    render(<PricingPlansShell />);
    expect(screen.getByText("Học sinh Bứt phá PRO")).toBeTruthy();

    render(
      <NotificationsShell
        initialItems={[{ id: "n1", title: "Bài thi Toán đã có điểm", is_read: false }]}
        fetchFn={mockFetch}
      />,
    );
    fireEvent.click(screen.getByTestId("mark-read-n1"));
    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        expect.stringContaining("/api/v1/inbox/n1/read"),
        expect.objectContaining({ method: "POST" }),
      );
    });
  });

  it("DgnlHubShell and HigherEdHubShell render DGNL frameworks and 3 Higher-Ed groups", async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ blueprint_templates: [{ id: "m1" }, { id: "m2" }] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(<DgnlHubShell initialFrameworks={[{ code: "DGNL_HSA", name: "ĐGNL ĐHQG Hà Nội (HSA)" }]} fetchFn={mockFetch} />);
    fireEvent.click(screen.getByTestId("inspect-fw-DGNL_HSA"));
    await waitFor(() => {
      expect(screen.getByTestId("dgnl-matrix-detail").textContent).toContain("2 mẫu ma trận");
    });

    render(<HigherEdHubShell />);
    expect(screen.getByText("Giải tích 1")).toBeTruthy();
    expect(screen.getByText("Cấu trúc dữ liệu & Giải thuật")).toBeTruthy();
    expect(screen.getByText("Kinh tế học Vi mô")).toBeTruthy();
  });

  it("parseSseBlock parses SSE frames cleanly and ignores keep-alives", () => {
    expect(parseSseBlock(": keep-alive")).toBeNull();
    const frame = parseSseBlock('id: 3\nevent: snapshot\ndata: {"counts":{"in_progress":12,"submitted":4}}');
    expect(frame).toEqual({
      event: "snapshot",
      id: "3",
      data: { counts: { in_progress: 12, submitted: 4 } },
    });
  });

  it("ParentalConsentShell and LiveProctorPanel render and handle actions", async () => {
    const consentFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: "pc-123" }), { status: 201, headers: { "Content-Type": "application/json" } }),
    );
    render(<ParentalConsentShell fetchFn={consentFetch} />);
    fireEvent.change(screen.getByTestId("pc-learner-id"), { target: { value: "01a1df80-8cec-70cb-9590-b7b1ad435674" } });
    fireEvent.change(screen.getByTestId("pc-guardian-email"), { target: { value: "phuhuynh@h2edu.vn" } });
    fireEvent.click(screen.getByTestId("pc-submit-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("parental-consent-success").textContent).toContain("pc-123");
    });

    const encoder = new TextEncoder();
    const sseBody = new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode('event: snapshot\ndata: {"counts":{"in_progress":7,"submitted":3,"overdue":0,"expired":0}}\n\n'));
        controller.enqueue(encoder.encode('event: end\ndata: {"reason":"FINAL"}\n\n'));
        controller.close();
      },
    });
    const sseFetch = vi.fn().mockResolvedValue(
      new Response(sseBody, { status: 200, headers: { "Content-Type": "text/event-stream" } }),
    );
    render(<LiveProctorPanel assessmentId="01a1df80-8cec-70cb-9590-b7b1ad435674" fetchFn={sseFetch} />);
    fireEvent.click(screen.getByTestId("live-proctor-toggle"));
    await waitFor(() => {
      expect(screen.getByText("Đang thi")).toBeTruthy();
      expect(screen.getByText("7")).toBeTruthy();
    });
  });

  it("H2EduInteractiveHome switches languages, flips Word of the Day, switches Grades 1-12, and ThemeToggleButton toggles dark mode", () => {
    render(<H2EduInteractiveHome />);
    expect(screen.getByText("Resilience")).toBeTruthy();

    fireEvent.click(screen.getByTestId("home-lang-tab-ZH"));
    expect(screen.getByText(/Jiānchí/)).toBeTruthy();

    const card = screen.getByTestId("home-wotd-flip-card");
    fireEvent.click(card);
    expect(card.className).toContain("rotate-y-180");

    fireEvent.click(screen.getByTestId("home-grade-tab-8"));
    expect(screen.getByText("Toán lớp 8")).toBeTruthy();

    render(<ThemeToggleButton />);
    fireEvent.click(screen.getByTestId("theme-toggle-btn"));
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });
});
