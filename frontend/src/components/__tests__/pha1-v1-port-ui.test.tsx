// @vitest-environment jsdom
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { JoinClassByInviteShell } from "@/components/portal/JoinClassByInviteShell";
import { TeacherSimilarPanel } from "@/components/teacher-lms/TeacherSimilarPanel";
import { MatrixExamBuilderShell } from "@/components/teacher-lms/MatrixExamBuilderShell";
import { StudyHubShell } from "@/components/study-hub/StudyHubShell";
import { createDemoStudyDocument } from "@/components/study-hub/types";
import { ImportsHubShell } from "@/components/studio-imports/ImportsHubShell";
import { mapPaperPayloadToExamAttempt } from "@/components/exam-room/paper-adapter";
import { ExamQuestionCard } from "@/components/exam-room/ExamQuestionCard";
import { ExamRoomShell } from "@/components/exam-room/ExamRoomShell";
import { createEmptyAnswerState } from "@/components/exam-room/types";
import {
  ExamResultReportShell,
  createDemoExamResultReport,
} from "@/components/exam-room/ExamResultReportShell";
import { AdminHeader } from "@/components/admin-ops/AdminHeader";
import { SourcesLiveIngestPanel } from "@/components/admin-ops/SourcesLiveIngestPanel";
import { TeacherClassLmsShell } from "@/components/teacher-lms/TeacherClassLmsShell";
import { clearAuthSession, setAuthSession } from "@/lib/auth-client";

const VALID_UUID_1 = "11111111-1111-4111-8111-111111111111";
const VALID_UUID_2 = "22222222-2222-4222-8222-222222222222";

describe("Pha 1 V1 -> V11.3 UI Handoff Integrations", () => {
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;

  beforeEach(() => {
    clearAuthSession();
    if (typeof window !== "undefined" && window.sessionStorage) {
      window.sessionStorage.clear();
    }
    URL.createObjectURL = vi.fn(() => "blob:mock-object-url");
    URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    URL.createObjectURL = originalCreateObjectURL;
    URL.revokeObjectURL = originalRevokeObjectURL;
  });

  it("1. JoinClassByInviteShell handles invite lookup, <16y parental consent, 409 EMAIL_TAKEN, and join-by-code", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/api/v1/classes/invite/12A1-2026")) {
        return new Response(
          JSON.stringify({
            invite_code: "12A1-2026",
            class_name: "Lớp 12A1",
            academic_year: "2025-2026",
            school_name: "THPT H2Edu",
            tenant_slug: "h2edu-demo",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/auth/register")) {
        const body = JSON.parse(String(init?.body ?? "{}")) as { birth_year?: number; email?: string };
        if (body.email === "taken@example.com") {
          return new Response(
            JSON.stringify({ status: 409, title: "Conflict", detail: "Email taken", reason: "EMAIL_TAKEN" }),
            { status: 409, headers: { "content-type": "application/problem+json" } },
          );
        }
        if ((body.birth_year ?? 2008) > 2012) {
          return new Response(
            JSON.stringify({
              access_token: null,
              token_type: "bearer",
              expires_in: null,
              account_status: "PENDING_PARENTAL_CONSENT",
              tenant_id: VALID_UUID_1,
              tenant_slug: "h2edu-demo",
              membership_id: VALID_UUID_2,
              user_id: VALID_UUID_1,
              roles: ["LEARNER"],
              entitlement_tier: "FREE",
              invite_class_id: null,
            }),
            { status: 201, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            access_token: "fake.jwt.token",
            token_type: "bearer",
            expires_in: 3600,
            account_status: "ACTIVE",
            tenant_id: VALID_UUID_1,
            tenant_slug: "h2edu-demo",
            membership_id: VALID_UUID_2,
            user_id: VALID_UUID_1,
            roles: ["LEARNER"],
            entitlement_tier: "FREE",
            invite_class_id: VALID_UUID_2,
          }),
          { status: 201, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/classes/join-by-code")) {
        return new Response(
          JSON.stringify({
            class_id: VALID_UUID_2,
            class_name: "Lớp 12A1",
            academic_year: "2025-2026",
            already_member: false,
            member: { id: VALID_UUID_1, status: "ACTIVE" },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("{}", { status: 404 });
    });

    // Test 409 EMAIL_TAKEN switches to Login tab
    const { unmount } = render(
      <JoinClassByInviteShell inviteCode="12A1-2026" fetchFn={fetchMock as unknown as typeof fetch} />,
    );
    await screen.findByTestId("invite-class-card");
    expect(screen.getByText(/Lớp 12A1/)).toBeTruthy();

    fireEvent.change(screen.getByTestId("register-name-input"), { target: { value: "Minh" } });
    fireEvent.change(screen.getByTestId("register-birthyear-input"), { target: { value: "2015" } });
    fireEvent.change(screen.getByTestId("register-email-input"), { target: { value: "taken@example.com" } });
    fireEvent.change(screen.getByTestId("register-password-input"), { target: { value: "Password123" } });
    fireEvent.click(screen.getByTestId("register-submit-btn"));

    await waitFor(() => {
      expect(screen.getByTestId("invite-login-submit-btn")).toBeTruthy();
    });
    unmount();

    // Test >= 16y active registration + join-by-code
    render(<JoinClassByInviteShell inviteCode="12A1-2026" fetchFn={fetchMock as unknown as typeof fetch} />);
    await screen.findByTestId("invite-class-card");
    fireEvent.change(screen.getByTestId("register-name-input"), { target: { value: "Lan" } });
    fireEvent.change(screen.getByTestId("register-birthyear-input"), { target: { value: "2008" } });
    fireEvent.change(screen.getByTestId("register-email-input"), { target: { value: "lan@example.com" } });
    fireEvent.change(screen.getByTestId("register-password-input"), { target: { value: "Password123" } });
    fireEvent.click(screen.getByTestId("register-submit-btn"));

    await screen.findByTestId("join-class-success-card");
    expect(screen.getByText(/Tham gia Lớp 12A1 thành công/i)).toBeTruthy();
  });

  it("2. TeacherSimilarPanel runs draft -> blocks DISPUTED until Keep Original -> commits -> downloads clean PDF", async () => {
    const createObjectUrlSpy = vi.mocked(URL.createObjectURL);
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/v1/teacher/assessments/similar/draft")) {
        return new Response(
          JSON.stringify({
            source_filename: "de-goc.pdf",
            subject_code: "math",
            grade_band: "GRADE_12",
            variation_count: 1,
            slot_count: 1,
            total_points: "0.25",
            sections: [
              { section_code: "PART_I", item_type: "SINGLE_CHOICE", question_count: 1, points: "0.25" },
            ],
            slots: [
              {
                slot_no: 1,
                section_code: "PART_I",
                item_type: "SINGLE_CHOICE",
                points: "0.25",
                has_figure: false,
                figure_asset_ids: [],
                slot_flag: null,
                original_label: "Câu 1",
                original: {
                  item_type: "SINGLE_CHOICE",
                  stem_text: "Đạo hàm của $x^2$ là?",
                  options: [
                    { key: "A", text: "$2x$" },
                    { key: "B", text: "$x$" },
                  ],
                  answer_schema: { correct_option: "A" },
                  solution_steps: "Áp dụng công thức",
                  difficulty_level: "NB",
                  taxonomy_node_id: null,
                },
                candidates: [
                  {
                    variant_no: 1,
                    question: {
                      item_type: "SINGLE_CHOICE",
                      stem_text: "Đạo hàm của $x^3$ là?",
                      options: [
                        { key: "A", text: "$3x^2$" },
                        { key: "B", text: "$x^2$" },
                      ],
                      answer_schema: { correct_option: "B" },
                      solution_steps: "Sửa lại",
                      difficulty_level: "NB",
                      taxonomy_node_id: null,
                    },
                    verification_flag: "DISPUTED",
                    dispute_reasons: ["SYMPY_MISMATCH"],
                    checker_answer: { correct_option: "A" },
                    numeric_check: "MISMATCH",
                  },
                ],
              },
            ],
            warnings: [],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/teacher/assessments/similar/commit")) {
        return new Response(
          JSON.stringify({
            assessment_id: VALID_UUID_1,
            assessment_version_id: VALID_UUID_2,
            assignment_id: null,
            title: "Đề tương tự — de-goc",
            question_count: 1,
            skipped_question_count: 0,
            duration_minutes: 90,
            exam_room_url: `/phong-thi/${VALID_UUID_1}`,
            assignment_url: null,
          }),
          { status: 201, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes(`/api/v1/assessments/${VALID_UUID_1}/pdf`)) {
        return new Response(new Blob(["%PDF-1.4"], { type: "application/pdf" }), {
          status: 200,
          headers: { "content-type": "application/pdf", "content-disposition": 'attachment; filename="de-tuong-tu.pdf"' },
        });
      }
      return new Response("{}", { status: 404 });
    });

    render(
      <TeacherSimilarPanel
        classes={[{ id: VALID_UUID_2, name: "12A1" }]}
        fetchFn={fetchMock as unknown as typeof fetch}
      />,
    );

    const file = new File(["%PDF"], "de-goc.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByTestId("similar-file-input"), { target: { files: [file] } });
    fireEvent.click(screen.getByTestId("generate-similar-draft-btn"));

    await screen.findByTestId("similar-slot-1");
    expect((screen.getByTestId("commit-similar-paper-btn") as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByTestId("keep-original-btn-1"));
    expect((screen.getByTestId("commit-similar-paper-btn") as HTMLButtonElement).disabled).toBe(false);

    fireEvent.click(screen.getByTestId("commit-similar-paper-btn"));
    await screen.findByTestId("similar-committed-result");

    fireEvent.click(screen.getByTestId("download-clean-pdf-btn"));
    await waitFor(() => {
      expect(createObjectUrlSpy).toHaveBeenCalled();
    });

    // Also verify MatrixExamBuilderShell shows Tab 3 SIMILAR
    cleanup();
    render(<MatrixExamBuilderShell apiBase="__OFFLINE__" />);
    fireEvent.click(screen.getByTestId("tab-similar"));
    expect(screen.getByTestId("teacher-similar-panel")).toBeTruthy();
  });

  it("3. StudyHubShell exposes 2-page PDF preview button calling /api/v1/content/{id}/preview.pdf", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes(`/api/v1/content/${VALID_UUID_1}/preview.pdf`)) {
        return new Response(new Blob(["%PDF-1.4"], { type: "application/pdf" }), {
          status: 200,
          headers: {
            "content-type": "application/pdf",
            "x-total-pages": "14",
            "x-access-tier": "FREE",
          },
        });
      }
      return new Response("{}", { status: 404 });
    });

    const doc = { ...createDemoStudyDocument("cong-thuc-bayes"), contentItemId: VALID_UUID_1 };
    render(
      <StudyHubShell
        slug="cong-thuc-bayes"
        initialDocument={doc}
        fetchFn={fetchMock as unknown as typeof fetch}
      />,
    );

    fireEvent.click(screen.getByTestId("open-content-preview-pdf-btn"));
    await screen.findByTestId("content-preview-pdf-modal");
    expect(screen.getByText(/Tổng số trang gốc: 14/)).toBeTruthy();
  });

  it("4. ImportsHubShell Tab 2 Bulk Import downloads template, previews .txt/.xlsx, and confirms into bank", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/v1/questions/bulk-import/template.xlsx")) {
        return new Response(new Blob(["xlsx"], { type: "application/octet-stream" }), { status: 200 });
      }
      if (url.includes("/api/v1/questions/bulk-import/preview")) {
        return new Response(
          JSON.stringify({
            filename: "de-nhap.txt",
            total_count: 1,
            importable_count: 1,
            error_count: 0,
            duplicate_count: 0,
            questions: [
              {
                index: 0,
                label: "Câu 1",
                item_type: "SINGLE_CHOICE",
                stem_text: "Tính đạo hàm $y = x^2$",
                options: [
                  { key: "A", text: "$2x$" },
                  { key: "B", text: "$x$" },
                ],
                answer_schema: { correct_option: "A" },
                difficulty_level: "NB",
                explanation: "Nhân số mũ",
                errors: [],
                warnings: [],
                duplicate_question_id: null,
                duplicate_of_index: null,
                importable: true,
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/questions/bulk-import/confirm")) {
        return new Response(
          JSON.stringify({
            created_count: 1,
            duplicate_count: 0,
            rejected_count: 0,
            question_ids: [VALID_UUID_1],
            duplicate_question_ids: [],
            rejected: [],
            review_task_ids: [],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    });

    render(
      <ImportsHubShell
        initialExamImports={[]}
        initialImportJobs={[]}
        fetchFn={fetchMock as unknown as typeof fetch}
      />,
    );

    fireEvent.click(screen.getByTestId("tab-imports-bulk-template"));
    expect(screen.getByTestId("bulk-import-template-panel")).toBeTruthy();

    fireEvent.click(screen.getByTestId("download-bulk-template-xlsx"));
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([u]) =>
          String(u).includes("/api/v1/questions/bulk-import/template.xlsx"),
        ),
      ).toBe(true);
    });

    const txtFile = new File(["Câu 1: ..."], "de-nhap.txt", { type: "text/plain" });
    fireEvent.change(screen.getByTestId("bulk-import-file-input"), { target: { files: [txtFile] } });
    fireEvent.click(screen.getByTestId("bulk-import-preview-btn"));

    await screen.findByTestId("bulk-preview-row-0");
    fireEvent.click(screen.getByTestId("bulk-import-confirm-btn"));
    await screen.findByTestId("bulk-import-confirm-result");
    expect(screen.getByText(/Đã tạo/)).toBeTruthy();
  });

  it("5. Exam room supports ESSAY input, ExamResultReportShell renders AI rubric status, and AdminHeader links Studio", () => {
    const mapped = mapPaperPayloadToExamAttempt(
      {
        attempt_id: VALID_UUID_1,
        title: "Đề có tự luận",
        questions: [
          {
            question_version_id: VALID_UUID_2,
            display_position: 1,
            section_code: "ESSAY",
            item_type: "ESSAY",
            stem_json: { text: "Chứng minh bất đẳng thức Cauchy." },
          },
        ],
      },
      VALID_UUID_1,
    );
    expect(mapped.questions[0]?.part).toBe("ESSAY");

    const onEssay = vi.fn();
    render(
      <ExamQuestionCard
        question={mapped.questions[0]!}
        totalQuestions={1}
        answerState={createEmptyAnswerState()}
        onSelectChoice={vi.fn()}
        onToggleEliminate={vi.fn()}
        onToggleClusterValue={vi.fn()}
        onChangeShortNumeric={vi.fn()}
        onChangeEssayText={onEssay}
        onToggleFlag={vi.fn()}
        onPrev={vi.fn()}
        onNext={vi.fn()}
        canPrev={false}
        canNext={false}
      />,
    );
    fireEvent.change(screen.getByTestId("essay-answer-input"), { target: { value: "Ta có (a-b)^2 >= 0" } });
    expect(onEssay).toHaveBeenCalledWith("Ta có (a-b)^2 >= 0");

    const demoReport = {
      ...createDemoExamResultReport(VALID_UUID_1),
      essayItems: [
        {
          questionLabel: "Câu tự luận #1",
          status: "RUBRIC_AI",
          earnedPoints: 1.75,
          maxPoints: 2,
          rubricFeedback: "Trình bày đúng bước biến đổi, thiếu điều kiện dấu bằng.",
          referenceSolution: "Dấu bằng xảy ra khi a = b.",
          gradedByAi: true,
        },
      ],
    };
    render(<ExamResultReportShell attemptId={VALID_UUID_1} initialReport={demoReport} apiBase="__OFFLINE__" />);
    expect(screen.getByTestId("result-essay-rubric-section")).toBeTruthy();
    expect(screen.getByText(/AI đã chấm \(RUBRIC_AI\)/)).toBeTruthy();

    render(<AdminHeader activeRoute="sources" userTier="SCHOOL_ENTERPRISE" />);
    expect(screen.getByTestId("admin-nav-studio-questions").getAttribute("href")).toBe("/studio/questions");
    expect(screen.getByTestId("admin-nav-studio-imports").getAttribute("href")).toBe("/studio/imports");
  });

  it("6. SourcesLiveIngestPanel loads GET /crawler/sources, ExamResultReportShell handles 409 GRADE_NOT_RELEASED, and TeacherClassLmsShell toggles reveal_policy", async () => {
    // 6a. GET /api/v1/crawler/sources + /site-adapters + POST /discover + POST /site-crawl
    const crawlerFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/v1/crawler/sources/site-adapters")) {
        return new Response(
          JSON.stringify([
            {
              adapter_key: "vietjack",
              name: "VietJack",
              base_url: "https://vietjack.com",
              parser: "vietjack",
              seed_count: 14,
              refresh_days: 7,
              allowed_domain: "vietjack.com",
            },
          ]),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/discover")) {
        return new Response(
          JSON.stringify({
            source_id: VALID_UUID_1,
            url: "https://vietjack.com/toan-12",
            http_status: 200,
            found: 18,
            queued_count: 15,
            queued: ["https://vietjack.com/toan-12/bai-1"],
            already_known: 3,
            drift_detected: false,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/site-crawl")) {
        return new Response(
          JSON.stringify({
            source_id: VALID_UUID_1,
            queued_count: 14,
            queued: ["https://vietjack.com/toan-12"],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/crawler/sources")) {
        return new Response(
          JSON.stringify({
            total: 1,
            items: [
              {
                id: VALID_UUID_1,
                name: "Kho Đề Toán THPT",
                base_uri: "https://de.example.edu.vn",
                adapter_key: "vietjack",
                rights_status: "LICENSED",
                policy_status: "ACTIVE",
                allowed_domains: ["de.example.edu.vn"],
                url_count: 12,
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("{}", { status: 404 });
    });
    const { unmount } = render(<SourcesLiveIngestPanel fetchFn={crawlerFetch as unknown as typeof fetch} />);
    await screen.findByTestId("crawler-source-select");
    expect(screen.getByText(/Kho Đề Toán THPT/)).toBeTruthy();
    expect(screen.getByText(/vietjack · VietJack/)).toBeTruthy();
    expect((screen.getByTestId("crawler-source-id-input") as HTMLInputElement).value).toBe(VALID_UUID_1);

    fireEvent.change(screen.getByTestId("crawler-fetch-url-input"), {
      target: { value: "https://vietjack.com/toan-12" },
    });
    fireEvent.click(screen.getByTestId("crawler-discover-btn"));
    await screen.findByTestId("crawler-discover-result");

    fireEvent.click(screen.getByTestId("crawler-site-crawl-btn"));
    await screen.findByTestId("crawler-site-crawl-result");
    unmount();

    // 6b. 409 GRADE_NOT_RELEASED in ExamResultReportShell
    setAuthSession({
      accessToken: "fake.jwt.learner",
      userId: VALID_UUID_1,
      tenantId: VALID_UUID_1,
      roles: ["LEARNER"],
    });
    const blockedFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes(`/api/v1/attempts/${VALID_UUID_1}/paper`)) {
        return new Response(JSON.stringify({ title: "Đề Toán 12 Chương 1", items: [{ id: "1" }] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url.includes(`/api/v1/attempts/${VALID_UUID_1}/grade`)) {
        return new Response(
          JSON.stringify({ status: 409, title: "Conflict", detail: "Grade not released", reason: "GRADE_NOT_RELEASED" }),
          { status: 409, headers: { "content-type": "application/problem+json" } },
        );
      }
      return new Response("{}", { status: 404 });
    });
    const r2 = render(
      <ExamResultReportShell attemptId={VALID_UUID_1} fetchFn={blockedFetch as unknown as typeof fetch} />,
    );
    await screen.findByTestId("result-grade-not-released-banner");
    expect(screen.getByTestId("result-score-value").textContent).toBe("--");
    r2.unmount();

    // 6c. TeacherClassLmsShell updates reveal_policy via PATCH /api/v1/assignments/{id}
    const patchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes(`/api/v1/classes/${VALID_UUID_1}`) && !url.includes("gradebook") && !url.includes("item-analysis")) {
        return new Response(
          JSON.stringify({ classroom: { id: VALID_UUID_1, name: "12A1", invite_code: "INV-12A1" }, members: [] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes(`/api/v1/assignments/${VALID_UUID_2}`) && init?.method === "PATCH") {
        return new Response(JSON.stringify({ id: VALID_UUID_2, reveal_policy: "IMMEDIATE" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url.includes("/api/v1/assignments")) {
        return new Response(
          JSON.stringify([
            {
              id: VALID_UUID_2,
              class_id: VALID_UUID_1,
              assessment_id: VALID_UUID_1,
              assessment_version_id: VALID_UUID_2,
              assessment_title: "Đề 15p",
              due_at: null,
              max_attempts: 1,
              reveal_policy: "AFTER_DUE",
            },
          ]),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/assessments")) {
        return new Response(JSON.stringify([]), { status: 200, headers: { "content-type": "application/json" } });
      }
      return new Response("{}", { status: 200, headers: { "content-type": "application/json" } });
    });

    render(<TeacherClassLmsShell classId={VALID_UUID_1} fetchFn={patchMock as unknown as typeof fetch} />);
    await screen.findByTestId("release-assignment-scores-now-btn");
    fireEvent.click(screen.getByTestId("release-assignment-scores-now-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("class-lms-feedback").textContent).toContain("IMMEDIATE");
    });
  });

  it("7. Hydrates StudyHubShell by slug, clears demo metadata on ExamResultReportShell, and accepts uppercase SUBMITTED / 409 closed on ExamRoomShell", async () => {
    setAuthSession({
      accessToken: "fake.jwt.student",
      userId: VALID_UUID_1,
      tenantId: VALID_UUID_1,
      roles: ["LEARNER"],
    });

    const slugFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/v1/content/by-slug/de-cuong-on-tap-toan-12")) {
        return new Response(
          JSON.stringify({
            item: {
              id: VALID_UUID_2,
              slug: "de-cuong-on-tap-toan-12",
              access_tier: "STUDENT_PRO",
            },
            version: {
              title: "Đề cương ôn tập Toán 12 (PDF)",
              summary_md: "Tài liệu ôn tập",
              blocks: [
                {
                  block_order: 0,
                  block_type: "THEORY_SUMMARY",
                  payload_json: { title: "Nội dung chính", content: "Tóm tắt hàm số & nguyên hàm" },
                },
              ],
            },
            has_pdf: true,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/error-notes")) {
        return new Response(JSON.stringify([]), { status: 200, headers: { "content-type": "application/json" } });
      }
      return new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "content-type": "application/json" } });
    });

    const studyRender = render(
      <StudyHubShell slug="de-cuong-on-tap-toan-12" fetchFn={slugFetch as unknown as typeof fetch} />,
    );
    await screen.findByTestId("open-content-preview-pdf-btn");
    expect(studyRender.container.textContent).toContain("Đề cương ôn tập Toán 12 (PDF)");
    studyRender.unmount();

    const reportFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes(`/api/v1/attempts/${VALID_UUID_1}/paper`)) {
        return new Response(
          JSON.stringify({ status: 409, reason: "ATTEMPT_ALREADY_SUBMITTED_OR_CLOSED" }),
          { status: 409, headers: { "content-type": "application/problem+json" } },
        );
      }
      if (url.includes(`/api/v1/attempts/${VALID_UUID_1}/grade`)) {
        return new Response(
          JSON.stringify({
            total_score: 0,
            max_score: 5,
            pending_essay_count: 1,
            items: [
              { is_correct: false, item_type: "SINGLE_CHOICE", difficulty_level: "NB" },
              { is_correct: null, item_type: "ESSAY", status: "REQUIRES_RUBRIC_GRADING", difficulty_level: "VD" },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("{}", { status: 404 });
    });

    const reportRender = render(
      <ExamResultReportShell attemptId={VALID_UUID_1} fetchFn={reportFetch as unknown as typeof fetch} />,
    );
    await screen.findByTestId("result-pending-grade-note");
    expect(reportRender.container.textContent).toContain("0");
    expect(reportRender.container.textContent).not.toContain("34 phút 12 giây");
    expect(reportRender.container.textContent).not.toContain("Công thức Bayes");
    reportRender.unmount();

    const examFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes(`/api/v1/attempts/${VALID_UUID_2}/paper`)) {
        return new Response(
          JSON.stringify({
            attempt_id: VALID_UUID_2,
            title: "Đề kiểm tra E2E",
            duration_seconds: 1800,
            questions: [
              {
                question_version_id: VALID_UUID_1,
                display_position: 1,
                section_code: "PART_1",
                item_type: "SINGLE_CHOICE",
                stem_json: { text: "Câu 1: $1+1=?$" },
                options_json: [{ key: "A", text: "2" }, { key: "B", text: "3" }],
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes(`/api/v1/attempts/${VALID_UUID_2}/submit`) && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            status: "SUBMITTED",
            attempt_id: VALID_UUID_2,
            replayed: false,
            receipt_id: "RCPT-UPPER-01",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200, headers: { "content-type": "application/json" } });
    });

    const examRender = render(
      <ExamRoomShell attemptId={VALID_UUID_2} fetchFn={examFetch as unknown as typeof fetch} />,
    );
    await screen.findByTestId("open-submit-modal-btn");
    fireEvent.click(screen.getByTestId("open-submit-modal-btn"));
    await screen.findByTestId("confirm-submit-btn");
    fireEvent.click(screen.getByTestId("confirm-submit-btn"));
    await screen.findByTestId("exam-submitted-receipt");
    expect(examRender.container.textContent).toContain("Nộp bài thành công");
  });
});
