// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import HomePage from "@/app/page";
import { LiveWorkspacePanel } from "@/components/auth/LiveWorkspacePanel";
import { EnterExamByCodeShell } from "@/components/exam-room/EnterExamByCodeShell";
import { StudioHeader } from "@/components/studio/StudioHeader";
import { QuestionBankShell } from "@/components/studio-bank/QuestionBankShell";
import { ImportsHubShell } from "@/components/studio-imports/ImportsHubShell";
import { MatrixExamBuilderShell } from "@/components/teacher-lms/MatrixExamBuilderShell";
import { TeacherClassLmsShell } from "@/components/teacher-lms/TeacherClassLmsShell";
import { TeacherHeader } from "@/components/teacher-lms/TeacherHeader";
import { buildSessionFromRawToken, clearAuthSession, setAuthSession } from "@/lib/auth-client";
import { createDemoMatrixBuilderData, createDemoTeacherClassData } from "@/components/teacher-lms/types";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

function encodeFakeJwt(payload: Record<string, unknown>): string {
  const header = Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url");
  const body = Buffer.from(JSON.stringify(payload), "utf-8").toString("base64url");
  return `${header}.${body}.sig`;
}

function signInTeacher(roles: string[] = ["TEACHER", "EDITOR"]) {
  const jwt = encodeFakeJwt({
    sub: "11111111-1111-4111-8111-111111111111",
    tenant_id: "22222222-2222-4222-8222-222222222222",
    membership_id: "33333333-3333-4333-8333-333333333333",
    roles,
    entitlement_tier: "TEACHER_PRO",
    exp: Math.floor(Date.now() / 1000) + 3600,
  });
  setAuthSession(buildSessionFromRawToken(jwt)!);
}

afterEach(() => {
  cleanup();
  clearAuthSession();
});

describe("QuestionBankShell (/studio/questions)", () => {
  it("prompts for sign-in when unauthenticated and does not hit protected endpoints", () => {
    const fetchMock = vi.fn();
    render(<QuestionBankShell fetchFn={fetchMock as unknown as typeof fetch} />);
    expect(screen.getByTestId("question-bank-auth-prompt")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("hydrates taxonomy + questions, supports filters, cursor pagination, detail inspection, and draft version fork", async () => {
    signInTeacher();
    const q1Id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1";
    const q2Id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2";
    const forkCreatedCalls: unknown[] = [];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url.startsWith("/api/v1/taxonomy/nodes")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1",
                code: "TOAN12_BAYES",
                name: "Xác suất Bayes",
                node_type: "TOPIC",
                code_path: "TOAN.12.BAYES",
              },
            ],
            next_cursor: null,
            has_more: false,
            limit: 100,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.startsWith(`/api/v1/questions/${q1Id}/versions`) && method === "POST") {
        forkCreatedCalls.push(JSON.parse(String(init?.body ?? "{}")));
        return new Response(
          JSON.stringify({
            id: "cccccccc-cccc-4ccc-8ccc-ccccccccccc2",
            question_id: q1Id,
            version_no: 2,
            stem: { text: "Nội dung đã cập nhật v2" },
            options: [{ key: "A", text: "1/2" }],
            is_immutable: false,
            content_hash: "hash-v2",
            change_reason: "Cập nhật diễn đạt thử",
            created_at: "2026-11-16T00:00:00Z",
          }),
          { status: 201, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url === `/api/v1/questions/${q1Id}` && method === "GET") {
        return new Response(
          JSON.stringify({
            question: {
              id: q1Id,
              tenant_id: "22222222-2222-4222-8222-222222222222",
              visibility_scope: "TENANT_PRIVATE",
              stable_code: "C01_SAMPLE_MCQ_1",
              item_type: "SINGLE_CHOICE",
              primary_taxonomy_node_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1",
              curriculum_node_id: null,
              exam_framework_tags: ["THPTQG_2025"],
              difficulty_level: "TH",
              current_version_id: "cccccccc-cccc-4ccc-8ccc-ccccccccccc1",
              acquisition_status: "AUTHORED",
              verification_status: "UNVERIFIED",
              rights_status: "OWNED",
              publication_status: "DRAFT",
              access_tier: "FREE",
              created_at: "2026-11-15T00:00:00Z",
            },
            shown_version: {
              id: "cccccccc-cccc-4ccc-8ccc-ccccccccccc1",
              question_id: q1Id,
              version_no: 1,
              stem: { text: "Tính xác suất có điều kiện $P(A|B)$" },
              options: [
                { key: "A", text: "0.7" },
                { key: "B", text: "0.3" },
              ],
              is_immutable: false,
              content_hash: "hash-v1",
              change_reason: "Khởi tạo",
              created_at: "2026-11-15T00:00:00Z",
            },
            versions: [
              {
                id: "cccccccc-cccc-4ccc-8ccc-ccccccccccc1",
                version_no: 1,
                is_immutable: false,
                is_current: true,
                change_reason: "Khởi tạo",
                created_by: null,
                created_at: "2026-11-15T00:00:00Z",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.startsWith("/api/v1/questions?") && url.includes("cursor=cur-page-2")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: q2Id,
                tenant_id: "22222222-2222-4222-8222-222222222222",
                visibility_scope: "TENANT_PRIVATE",
                stable_code: "C01_SAMPLE_ESSAY_2",
                item_type: "ESSAY",
                primary_taxonomy_node_id: null,
                curriculum_node_id: null,
                exam_framework_tags: [],
                difficulty_level: "VD",
                current_version_id: null,
                acquisition_status: "AUTHORED",
                verification_status: "UNVERIFIED",
                rights_status: "OWNED",
                publication_status: "DRAFT",
                access_tier: "FREE",
                created_at: "2026-11-15T00:00:00Z",
                version_id: "cccccccc-cccc-4ccc-8ccc-ccccccccccc9",
                version_no: 1,
                is_immutable: false,
                stimulus_id: null,
                stem_text: "Chứng minh công thức Bayes",
                options: [],
              },
            ],
            next_cursor: null,
            has_more: false,
            limit: 20,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.startsWith("/api/v1/questions?")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: q1Id,
                tenant_id: "22222222-2222-4222-8222-222222222222",
                visibility_scope: "TENANT_PRIVATE",
                stable_code: "C01_SAMPLE_MCQ_1",
                item_type: "SINGLE_CHOICE",
                primary_taxonomy_node_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1",
                curriculum_node_id: null,
                exam_framework_tags: ["THPTQG_2025"],
                difficulty_level: "TH",
                current_version_id: "cccccccc-cccc-4ccc-8ccc-ccccccccccc1",
                acquisition_status: "AUTHORED",
                verification_status: "UNVERIFIED",
                rights_status: "OWNED",
                publication_status: "DRAFT",
                access_tier: "FREE",
                created_at: "2026-11-15T00:00:00Z",
                version_id: "cccccccc-cccc-4ccc-8ccc-ccccccccccc1",
                version_no: 1,
                is_immutable: false,
                stimulus_id: null,
                stem_text: "Tính xác suất có điều kiện $P(A|B)$",
                options: [
                  { key: "A", text: "0.7" },
                  { key: "B", text: "0.3" },
                ],
              },
            ],
            next_cursor: "cur-page-2",
            has_more: true,
            limit: 20,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response("{}", { status: 404 });
    });

    render(<QuestionBankShell fetchFn={fetchMock as unknown as typeof fetch} />);

    await waitFor(() => {
      expect(screen.getByTestId("qb-card-C01_SAMPLE_MCQ_1")).toBeTruthy();
    });
    expect(screen.getByText(/Zero Answer Leak/i)).toBeTruthy();

    // Pagination appends page 2
    fireEvent.click(screen.getByTestId("qb-load-more-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("qb-card-C01_SAMPLE_ESSAY_2")).toBeTruthy();
    });

    // Click card -> inspect detail & fork draft version
    fireEvent.click(screen.getByTestId("qb-card-C01_SAMPLE_MCQ_1"));
    await waitFor(() => {
      expect(screen.getByTestId("qb-detail-panel")).toBeTruthy();
    });

    fireEvent.change(screen.getByTestId("qb-fork-reason-input"), {
      target: { value: "Cập nhật diễn đạt thử" },
    });
    fireEvent.change(screen.getByTestId("qb-fork-stem-input"), {
      target: { value: "Nội dung đã cập nhật v2" },
    });
    fireEvent.click(screen.getByTestId("qb-fork-submit-btn"));

    await waitFor(() => {
      expect(screen.getByTestId("question-bank-feedback").textContent).toContain("v2");
    });
    expect(forkCreatedCalls).toEqual([
      { change_reason: "Cập nhật diễn đạt thử", stem_text: "Nội dung đã cập nhật v2" },
    ]);
  });

  it("displays 5-axis status badges and supports client-side verification/rights filtering without invalid query params", async () => {
    signInTeacher();
    const taxId = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1";
    const autoId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa11";
    const pubId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa12";
    const requestedUrls: string[] = [];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      requestedUrls.push(`${method} ${url}`);

      if (url.startsWith("/api/v1/taxonomy/nodes")) {
        return new Response(
          JSON.stringify({ items: [], next_cursor: null, has_more: false, limit: 100 }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url === `/api/v1/questions/${pubId}` && method === "GET") {
        return new Response(
          JSON.stringify({
            question: {
              id: pubId,
              tenant_id: "22222222-2222-4222-8222-222222222222",
              visibility_scope: "TENANT_PRIVATE",
              stable_code: "V1_PUBLISHED_READY",
              item_type: "SINGLE_CHOICE",
              primary_taxonomy_node_id: taxId,
              curriculum_node_id: null,
              exam_framework_tags: ["THPTQG_2025"],
              difficulty_level: "TH",
              current_version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc12",
              acquisition_status: "AUTHORED",
              verification_status: "VERIFIED",
              rights_status: "OWNED",
              publication_status: "PUBLISHED",
              access_tier: "FREE",
              created_at: "2026-11-18T00:00:00Z",
            },
            shown_version: {
              id: "cccccccc-cccc-4ccc-8ccc-cccccccccc12",
              question_id: pubId,
              version_no: 1,
              stem: { text: "Câu đã duyệt" },
              options: [
                { key: "A", text: "1" },
                { key: "B", text: "2" },
              ],
              is_immutable: true,
              content_hash: "hash-pub",
              change_reason: "Xuất bản",
              created_at: "2026-11-18T00:00:00Z",
            },
            versions: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.startsWith("/api/v1/questions?")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: autoId,
                tenant_id: "22222222-2222-4222-8222-222222222222",
                visibility_scope: "SYSTEM_PUBLIC",
                stable_code: "V1_MIGRATED_AUTO",
                item_type: "SINGLE_CHOICE",
                primary_taxonomy_node_id: null,
                curriculum_node_id: null,
                exam_framework_tags: ["THPTQG_2025"],
                difficulty_level: "NB",
                current_version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc11",
                acquisition_status: "NORMALIZED",
                verification_status: "AUTO_VERIFIED",
                rights_status: "PENDING_REVIEW",
                publication_status: "DRAFT",
                access_tier: "FREE",
                created_at: "2026-11-18T00:00:00Z",
                version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc11",
                version_no: 1,
                is_immutable: false,
                stimulus_id: null,
                stem_text: "Câu V1 chờ duyệt",
                options: [],
              },
              {
                id: pubId,
                tenant_id: "22222222-2222-4222-8222-222222222222",
                visibility_scope: "TENANT_PRIVATE",
                stable_code: "V1_PUBLISHED_READY",
                item_type: "SINGLE_CHOICE",
                primary_taxonomy_node_id: taxId,
                curriculum_node_id: null,
                exam_framework_tags: ["THPTQG_2025"],
                difficulty_level: "TH",
                current_version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc12",
                acquisition_status: "AUTHORED",
                verification_status: "VERIFIED",
                rights_status: "OWNED",
                publication_status: "PUBLISHED",
                access_tier: "FREE",
                created_at: "2026-11-18T00:00:00Z",
                version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc12",
                version_no: 1,
                is_immutable: true,
                stimulus_id: null,
                stem_text: "Câu đã duyệt",
                options: [],
              },
            ],
            next_cursor: null,
            has_more: false,
            limit: 20,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response("{}", { status: 404 });
    });

    render(<QuestionBankShell fetchFn={fetchMock as unknown as typeof fetch} />);

    await waitFor(() => {
      expect(screen.getByTestId("qb-card-V1_MIGRATED_AUTO")).toBeTruthy();
      expect(screen.getByTestId("qb-card-V1_PUBLISHED_READY")).toBeTruthy();
    });

    const autoAxes = screen.getByTestId("qb-card-axes-V1_MIGRATED_AUTO").textContent ?? "";
    expect(autoAxes).toContain("XB: DRAFT");
    expect(autoAxes).toContain("TD: AUTO_VERIFIED");
    expect(autoAxes).toContain("BQ: PENDING_REVIEW");
    expect(autoAxes).toContain("PV: SYSTEM_PUBLIC");
    expect(autoAxes).toContain("NK: NORMALIZED");

    // Client-side filter by verification_status does NOT invent backend query params
    fireEvent.change(screen.getByTestId("qb-verification-select"), { target: { value: "VERIFIED" } });
    expect(screen.queryByTestId("qb-card-V1_MIGRATED_AUTO")).toBeNull();
    expect(screen.getByTestId("qb-card-V1_PUBLISHED_READY")).toBeTruthy();
    for (const req of requestedUrls) {
      expect(req).not.toContain("verification_status=");
      expect(req).not.toContain("rights_status=");
    }

    // Reset verification and filter by rights_status
    fireEvent.change(screen.getByTestId("qb-verification-select"), { target: { value: "" } });
    fireEvent.change(screen.getByTestId("qb-rights-select"), { target: { value: "PENDING_REVIEW" } });
    expect(screen.getByTestId("qb-card-V1_MIGRATED_AUTO")).toBeTruthy();
    expect(screen.queryByTestId("qb-card-V1_PUBLISHED_READY")).toBeNull();

    // Reset all filters and inspect detail panel 5 axes
    fireEvent.click(screen.getByRole("button", { name: "Xóa bộ lọc" }));
    fireEvent.click(screen.getByTestId("qb-card-V1_PUBLISHED_READY"));
    await waitFor(() => {
      expect(screen.getByTestId("qb-detail-panel")).toBeTruthy();
    });
    const detailAxes = screen.getByTestId("qb-detail-axes").textContent ?? "";
    expect(detailAxes).toContain("XB: PUBLISHED");
    expect(detailAxes).toContain("TD: VERIFIED");
    expect(detailAxes).toContain("BQ: OWNED");
    expect(detailAxes).toContain("PV: TENANT_PRIVATE");
    expect(detailAxes).toContain("NK: AUTHORED");
  });

  it("supports single Publish with 422 PUBLISH_GATE_BLOCKED blocking_codes handling, UI badge update, bulk publish, and j/k shortcuts", async () => {
    signInTeacher();
    const blockedId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa21";
    const readyId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa22";
    const publishedIds: string[] = [];

    const qBlocked = {
      id: blockedId,
      tenant_id: "22222222-2222-4222-8222-222222222222",
      visibility_scope: "TENANT_PRIVATE",
      stable_code: "PILOT_Q_BLOCKED",
      item_type: "SINGLE_CHOICE",
      primary_taxonomy_node_id: null,
      curriculum_node_id: null,
      exam_framework_tags: ["THPTQG_2025"],
      difficulty_level: "TH",
      current_version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc21",
      acquisition_status: "NORMALIZED",
      verification_status: "UNCHECKED",
      rights_status: "PENDING_REVIEW",
      publication_status: "DRAFT",
      access_tier: "FREE",
      created_at: "2026-11-18T00:00:00Z",
      version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc21",
      version_no: 1,
      is_immutable: false,
      stimulus_id: null,
      stem_text: "Câu hỏi crawler chưa duyệt bản quyền",
      options: [
        { key: "A", text: "1" },
        { key: "B", text: "2" },
      ],
    };

    const qReady = {
      ...qBlocked,
      id: readyId,
      stable_code: "PILOT_Q_READY",
      current_version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc22",
      version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc22",
      verification_status: "VERIFIED",
      rights_status: "OWNED",
      stem_text: "Câu hỏi đã đạt chuẩn Publish Gate",
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.startsWith("/api/v1/taxonomy/nodes")) {
        return new Response(
          JSON.stringify({ items: [], next_cursor: null, has_more: false, limit: 100 }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.startsWith("/api/v1/questions?")) {
        return new Response(
          JSON.stringify({ items: [qBlocked, qReady], next_cursor: null, has_more: false, limit: 20 }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url === `/api/v1/questions/${blockedId}` && method === "GET") {
        return new Response(
          JSON.stringify({
            question: qBlocked,
            shown_version: {
              id: qBlocked.version_id,
              question_id: blockedId,
              version_no: 1,
              stem: { text: qBlocked.stem_text },
              options: qBlocked.options,
              is_immutable: false,
              content_hash: "h-b",
              change_reason: "Crawler",
              created_at: qBlocked.created_at,
            },
            versions: [
              {
                id: qBlocked.version_id,
                version_no: 1,
                is_immutable: false,
                is_current: true,
                change_reason: "Crawler",
                created_by: null,
                created_at: qBlocked.created_at,
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url === `/api/v1/questions/${readyId}` && method === "GET") {
        const isNowPublished = publishedIds.includes(readyId);
        return new Response(
          JSON.stringify({
            question: {
              ...qReady,
              ...(isNowPublished ? { publication_status: "PUBLISHED" } : {}),
            },
            shown_version: {
              id: qReady.version_id,
              question_id: readyId,
              version_no: 1,
              stem: { text: qReady.stem_text },
              options: qReady.options,
              is_immutable: isNowPublished,
              content_hash: "h-r",
              change_reason: "Reviewer verified",
              created_at: qReady.created_at,
            },
            versions: [
              {
                id: qReady.version_id,
                version_no: 1,
                is_immutable: isNowPublished,
                is_current: true,
                change_reason: "Reviewer verified",
                created_by: null,
                created_at: qReady.created_at,
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url === `/api/v1/questions/${blockedId}/publish` && method === "POST") {
        return new Response(
          JSON.stringify({
            type: "https://errors.ulp.edu.vn/problems/PUBLISH_GATE_BLOCKED",
            title: "Publish Gate Check Failed",
            status: 422,
            detail: "Question cannot be published until verification and rights gates clear.",
            error_code: "PUBLISH_GATE_BLOCKED",
            blocking_codes: ["PUBLISH_NOT_VERIFIED", "PUBLISH_RIGHTS_BLOCKED"],
          }),
          { status: 422, headers: { "Content-Type": "application/problem+json" } },
        );
      }

      if (url === `/api/v1/questions/${readyId}/publish` && method === "POST") {
        publishedIds.push(readyId);
        return new Response(
          JSON.stringify({
            question: { ...qReady, publication_status: "PUBLISHED" },
            version: {
              id: qReady.version_id,
              question_id: readyId,
              version_no: 1,
              stem: { text: qReady.stem_text },
              options: qReady.options,
              is_immutable: true,
              content_hash: "h-r",
              change_reason: "Reviewer verified",
              created_at: qReady.created_at,
            },
            publication_id: "99999999-9999-4999-8999-999999999901",
            event_id: "99999999-9999-4999-8999-999999999902",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response("{}", { status: 404 });
    });

    render(<QuestionBankShell fetchFn={fetchMock as unknown as typeof fetch} />);

    await waitFor(() => {
      expect(screen.getByTestId("qb-card-PILOT_Q_BLOCKED")).toBeTruthy();
      expect(screen.getByTestId("qb-card-PILOT_Q_READY")).toBeTruthy();
    });

    // 1) Keyboard shortcut `j` selects first question (PILOT_Q_BLOCKED)
    fireEvent.keyDown(window, { key: "j" });
    await waitFor(() => {
      expect(screen.getByTestId("qb-detail-panel").textContent).toContain("PILOT_Q_BLOCKED");
    });

    // Clicking Publish on blocked question surfaces 422 PUBLISH_GATE_BLOCKED & blocking_codes
    fireEvent.click(screen.getByTestId("qb-publish-btn"));
    await waitFor(() => {
      const blockedBox = screen.getByTestId("qb-publish-gate-blocked").textContent ?? "";
      expect(blockedBox).toContain("PUBLISH_NOT_VERIFIED");
      expect(blockedBox).toContain("PUBLISH_RIGHTS_BLOCKED");
    });
    expect(screen.getByTestId("workspace-api-error").textContent).toContain("PUBLISH_GATE_BLOCKED");

    // Typing `j` inside search input MUST NOT jump to next question
    fireEvent.keyDown(screen.getByTestId("qb-search-input"), { key: "j" });
    expect(screen.getByTestId("qb-detail-panel").textContent).toContain("PILOT_Q_BLOCKED");

    // 2) Keyboard `j` advances to PILOT_Q_READY, and `k` goes back
    fireEvent.keyDown(window, { key: "j" });
    await waitFor(() => {
      expect(screen.getByTestId("qb-detail-panel").textContent).toContain("PILOT_Q_READY");
    });
    fireEvent.keyDown(window, { key: "k" });
    await waitFor(() => {
      expect(screen.getByTestId("qb-detail-panel").textContent).toContain("PILOT_Q_BLOCKED");
    });

    // 3) Bulk select both questions & run sequential bulk publish
    fireEvent.click(screen.getByTestId("qb-select-checkbox-PILOT_Q_BLOCKED"));
    fireEvent.click(screen.getByTestId("qb-select-checkbox-PILOT_Q_READY"));
    expect(screen.getByTestId("qb-bulk-publish-btn").textContent).toContain("Xuất bản hàng loạt (2 câu)");

    fireEvent.click(screen.getByTestId("qb-bulk-publish-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("qb-bulk-result-summary")).toBeTruthy();
    });

    const summaryText = screen.getByTestId("qb-bulk-result-summary").textContent ?? "";
    expect(summaryText).toContain("Thành công: 1 câu");
    expect(summaryText).toContain("Bị chặn gate: 1 câu");
    expect(summaryText).toContain("PUBLISH_NOT_VERIFIED");
    expect(summaryText).toContain("PUBLISH_RIGHTS_BLOCKED");
    expect(publishedIds).toEqual([readyId]);

    // PILOT_Q_READY badge updates immediately on UI to XB: PUBLISHED
    expect(screen.getByTestId("qb-card-axes-PILOT_Q_READY").textContent).toContain("XB: PUBLISHED");

    // Single publish on ready question reflects Published state
    fireEvent.keyDown(window, { key: "j" });
    await waitFor(() => {
      expect(screen.getByTestId("qb-detail-axes").textContent).toContain("XB: PUBLISHED");
    });
    expect((screen.getByTestId("qb-publish-btn") as HTMLButtonElement).disabled).toBe(true);
  });

  it("updates card & detail XB: PUBLISHED badges immediately after single Publish succeeds", async () => {
    signInTeacher();
    const readyId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa33";
    const baseItem = {
      id: readyId,
      tenant_id: "22222222-2222-4222-8222-222222222222",
      visibility_scope: "TENANT_PRIVATE",
      stable_code: "PILOT_SINGLE_PUB_OK",
      item_type: "SINGLE_CHOICE",
      primary_taxonomy_node_id: null,
      curriculum_node_id: null,
      exam_framework_tags: ["THPTQG_2025"],
      difficulty_level: "TH",
      current_version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc33",
      acquisition_status: "AUTHORED",
      verification_status: "VERIFIED",
      rights_status: "OWNED",
      publication_status: "DRAFT",
      access_tier: "FREE",
      created_at: "2026-11-18T00:00:00Z",
      version_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc33",
      version_no: 1,
      is_immutable: false,
      stimulus_id: null,
      stem_text: "Câu hỏi sẵn sàng xuất bản đơn lẻ",
      options: [{ key: "A", text: "Đúng" }],
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.startsWith("/api/v1/taxonomy/nodes")) {
        return new Response(JSON.stringify({ items: [] }), { status: 200 });
      }
      if (url.startsWith("/api/v1/questions?")) {
        return new Response(
          JSON.stringify({ items: [baseItem], next_cursor: null, has_more: false, limit: 20 }),
          { status: 200 },
        );
      }
      if (url === `/api/v1/questions/${readyId}` && method === "GET") {
        return new Response(
          JSON.stringify({
            question: baseItem,
            shown_version: {
              id: baseItem.version_id,
              question_id: readyId,
              version_no: 1,
              stem: { text: baseItem.stem_text },
              options: baseItem.options,
              is_immutable: false,
              content_hash: "h-33",
              change_reason: "Author",
              created_at: baseItem.created_at,
            },
            versions: [
              {
                id: baseItem.version_id,
                version_no: 1,
                is_immutable: false,
                is_current: true,
                change_reason: "Author",
                created_by: null,
                created_at: baseItem.created_at,
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url === `/api/v1/questions/${readyId}/publish` && method === "POST") {
        return new Response(
          JSON.stringify({
            question: { ...baseItem, publication_status: "PUBLISHED" },
            version: {
              id: baseItem.version_id,
              question_id: readyId,
              version_no: 1,
              stem: { text: baseItem.stem_text },
              options: baseItem.options,
              is_immutable: true,
              content_hash: "h-33",
              change_reason: "Author",
              created_at: baseItem.created_at,
            },
            publication_id: "99999999-9999-4999-8999-999999999933",
            event_id: "99999999-9999-4999-8999-999999999934",
          }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });

    render(<QuestionBankShell fetchFn={fetchMock as unknown as typeof fetch} />);
    await waitFor(() => {
      expect(screen.getByTestId("qb-card-PILOT_SINGLE_PUB_OK")).toBeTruthy();
    });

    fireEvent.click(screen.getByTestId("qb-card-PILOT_SINGLE_PUB_OK"));
    await waitFor(() => {
      expect(screen.getByTestId("qb-detail-axes").textContent).toContain("XB: DRAFT");
    });

    fireEvent.click(screen.getByTestId("qb-publish-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("question-bank-feedback").textContent).toContain("PILOT_SINGLE_PUB_OK");
    });
    expect(screen.getByTestId("qb-card-axes-PILOT_SINGLE_PUB_OK").textContent).toContain("XB: PUBLISHED");
    expect(screen.getByTestId("qb-detail-axes").textContent).toContain("XB: PUBLISHED");
    expect((screen.getByTestId("qb-publish-btn") as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("ImportsHubShell (/studio/imports)", () => {
  it("runs PDF -> documents -> extract -> exam-imports pipeline, supports FormData /imports queue, retry, and rejects .docx client-side", async () => {
    signInTeacher();
    const importId = "dddddddd-dddd-4ddd-8ddd-ddddddddddd1";
    const docId = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1";
    const extractId = "ffffffff-ffff-4fff-8fff-fffffffffff1";
    const createdBboxId = "99999999-9999-4999-8999-999999999991";
    const jobId = "77777777-7777-4777-8777-777777777771";

    const calledUrls: string[] = [];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calledUrls.push(`${method} ${url}`);

      if (url.startsWith("/api/v1/exam-imports?") && method === "GET") {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: importId,
                extraction_run_id: extractId,
                document_version_id: null,
                title: "Đề Minh Họa Seeded",
                mime_type: "application/pdf",
                page_count: 1,
                status: "PENDING_REVIEW",
                rights_status: "OWNED",
                section_count: 1,
                question_count: 3,
                created_at: "2026-11-15T00:00:00Z",
              },
            ],
            next_cursor: null,
            has_more: false,
            limit: 20,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.startsWith("/api/v1/imports?") && method === "GET") {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: jobId,
                source_id: null,
                document_version_id: null,
                job_type: "EXAM_IMPORT",
                job_status: "FAILED",
                current_stage: "EXTRACT",
                attempt_count: 1,
                last_error_code: "TIMEOUT",
                title: "De_Thi_Loi.pdf",
                mime_type: "application/pdf",
                page_count: 2,
                rights_status: "OWNED",
                created_at: "2026-11-15T00:00:00Z",
                updated_at: "2026-11-15T00:01:00Z",
              },
            ],
            next_cursor: null,
            has_more: false,
            limit: 20,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url === "/api/v1/documents" && method === "POST") {
        expect(init?.body instanceof FormData).toBe(true);
        const headers = init?.headers as Record<string, string> | undefined;
        expect(headers?.["Content-Type"]).toBeUndefined();
        return new Response(
          JSON.stringify({
            source_document_id: docId,
            document_version_id: "88888888-8888-4888-8888-888888888881",
            acquisition_job_id: jobId,
          }),
          { status: 201, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url === `/api/v1/documents/${docId}/extract` && method === "POST") {
        return new Response(JSON.stringify({ id: extractId }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url === "/api/v1/exam-imports" && method === "POST") {
        return new Response(JSON.stringify({ id: createdBboxId, status: "PENDING_REVIEW" }), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url === "/api/v1/imports" && method === "POST") {
        expect(init?.body instanceof FormData).toBe(true);
        return new Response(
          JSON.stringify({
            is_duplicate: false,
            idempotent_replay: false,
            job: { id: jobId, job_status: "QUEUED", job_type: "EXAM_IMPORT" },
            document_version: { id: "v1", title: "Queue Test", mime_type: "application/pdf" },
          }),
          { status: 201, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url === `/api/v1/imports/${jobId}/retry` && method === "POST") {
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      return new Response("{}", { status: 404 });
    });

    render(<ImportsHubShell fetchFn={fetchMock as unknown as typeof fetch} />);

    await waitFor(() => {
      expect(screen.getByTestId(`review-link-${importId}`).getAttribute("href")).toBe(
        `/studio/imports/${importId}/review`,
      );
      expect(screen.getByTestId(`retry-job-${jobId}`)).toBeTruthy();
    });

    // Reject .zip before upload, allow .docx now
    const badFile = new File(["PK"], "goi-de.zip", {
      type: "application/zip",
    });
    fireEvent.change(screen.getByTestId("imports-file-input"), { target: { files: [badFile] } });
    fireEvent.click(screen.getByTestId("imports-upload-submit-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("workspace-api-error").textContent).toContain(".zip");
    });

    // Verify .docx proceeds through /documents -> /extract -> /exam-imports
    const docxFile = new File(["PK\x03\x04"], "de-cu.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });
    fireEvent.change(screen.getByTestId("imports-file-input"), { target: { files: [docxFile] } });
    fireEvent.change(screen.getByTestId("imports-title-input"), { target: { value: "Đề Word Test" } });
    fireEvent.click(screen.getByTestId("imports-upload-submit-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("open-created-bbox-link").getAttribute("href")).toBe(
        `/studio/imports/${createdBboxId}/review`,
      );
    });

    // Upload valid PDF through BBox pipeline
    const pdfFile = new File(["%PDF-1.4\n"], "de-toan.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByTestId("imports-file-input"), { target: { files: [pdfFile] } });
    fireEvent.change(screen.getByTestId("imports-title-input"), { target: { value: "Đề Toán Test" } });
    fireEvent.click(screen.getByTestId("imports-upload-submit-btn"));

    await waitFor(() => {
      expect(screen.getByTestId("open-created-bbox-link").getAttribute("href")).toBe(
        `/studio/imports/${createdBboxId}/review`,
      );
    });
    expect(calledUrls).toContain("POST /api/v1/documents");
    expect(calledUrls).toContain(`POST /api/v1/documents/${docId}/extract`);
    expect(calledUrls).toContain("POST /api/v1/exam-imports");

    // Test retry button on failed job
    fireEvent.click(screen.getByTestId(`retry-job-${jobId}`));
    await waitFor(() => {
      expect(calledUrls).toContain(`POST /api/v1/imports/${jobId}/retry`);
    });

    // Test direct A01 queue upload via FormData to /api/v1/imports
    const queueRadio = screen.getByRole("radio", { name: /Chỉ đẩy vào Hàng đợi Ingestion A01/i });
    fireEvent.click(queueRadio);
    fireEvent.click(screen.getByTestId("imports-upload-submit-btn"));
    await waitFor(() => {
      expect(calledUrls).toContain("POST /api/v1/imports");
    });
  });

  it("forwards multi-question extracted_structure sections and bbox_json from /extract to POST /api/v1/exam-imports", async () => {
    signInTeacher();
    const docId = "66666666-6666-4666-8666-666666666602";
    const extractId = "77777777-7777-4777-8777-777777777702";
    const createdBboxId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa02";
    let postedExamImportBody: Record<string, unknown> | null = null;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();

      if ((url.startsWith("/api/v1/exam-imports?") || url.startsWith("/api/v1/imports?")) && method === "GET") {
        return new Response(
          JSON.stringify({ items: [], next_cursor: null, has_more: false, limit: 20 }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url === "/api/v1/documents" && method === "POST") {
        return new Response(
          JSON.stringify({ source_document_id: docId, document_version_id: "88888888-8888-4888-8888-888888888882" }),
          { status: 201, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url === `/api/v1/documents/${docId}/extract` && method === "POST") {
        return new Response(
          JSON.stringify({
            id: extractId,
            extracted_structure: {
              pages: [{ page_no: 1, width_pt: 595, height_pt: 842, heading: "Trang 1" }],
              sections: [
                {
                  section_code: "PART_I_MCQ",
                  title: "PHẦN I",
                  questions: [
                    {
                      question_no: 1,
                      points: 0.25,
                      page_number: 1,
                      item_type: "SINGLE_CHOICE",
                      stem_md: "Câu 1: Giá trị của 1 + 1 bằng?",
                      options_md: ["1", "2", "3", "4"],
                      paired_answer: "B",
                      bbox_json: { x0: 42, y0: 100, x1: 520, y1: 185 },
                      original_question_label: "Câu 1",
                    },
                    {
                      question_no: 2,
                      points: 0.25,
                      page_number: 1,
                      item_type: "SINGLE_CHOICE",
                      stem_md: "Câu 2: Thủ đô Việt Nam là?",
                      options_md: ["Huế", "Đà Nẵng", "Hà Nội", "TP.HCM"],
                      paired_answer: "C",
                      bbox_json: { x0: 42, y0: 210, x1: 520, y1: 295 },
                      original_question_label: "Câu 2",
                    },
                  ],
                },
              ],
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url === "/api/v1/exam-imports" && method === "POST") {
        postedExamImportBody = JSON.parse(String(init?.body)) as Record<string, unknown>;
        return new Response(JSON.stringify({ id: createdBboxId, status: "PENDING_REVIEW" }), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", { status: 404 });
    });

    render(<ImportsHubShell fetchFn={fetchMock as unknown as typeof fetch} />);
    const pdfFile = new File(["%PDF-1.4\n"], "de-minh-hoa.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByTestId("imports-file-input"), { target: { files: [pdfFile] } });
    fireEvent.click(screen.getByTestId("imports-upload-submit-btn"));

    await waitFor(() => {
      expect(screen.getByTestId("open-created-bbox-link").getAttribute("href")).toBe(
        `/studio/imports/${createdBboxId}/review`,
      );
    });
    expect(postedExamImportBody).not.toBeNull();
    const sent = postedExamImportBody as unknown as {
      expected_total_points: number;
      sections: Array<{ section_code: string; questions: Array<{ question_no: number; paired_answer: string; bbox_json: Record<string, number> }> }>;
    };
    expect(sent.expected_total_points).toBe(0.5);
    expect(sent.sections[0]?.questions).toHaveLength(2);
    expect(sent.sections[0]?.questions[0]?.paired_answer).toBe("B");
    expect(sent.sections[0]?.questions[1]?.bbox_json).toEqual({ x0: 42, y0: 210, x1: 520, y1: 295 });
  });
});

describe("Unified Studio, Home & Exam Builder Navigation Integration", () => {
  it("exposes /studio/questions and /studio/imports across HomePage, Headers, LiveWorkspacePanel, and hydrates MatrixExamBuilderShell", async () => {
    render(<HomePage />);
    const hrefs = screen.getAllByRole("link").map((el) => el.getAttribute("href"));
    expect(hrefs).toContain("/studio/questions");
    expect(hrefs).toContain("/studio/imports");
    expect(hrefs).toContain("/teacher/exam-builder");
    expect(hrefs).toContain("/admin/ops");
    cleanup();

    render(<StudioHeader activeRoute="ws4-question-bank" userTier="TEACHER_PRO" />);
    expect(screen.getByRole("link", { name: "Ngân hàng câu hỏi" }).getAttribute("href")).toBe(
      "/studio/questions",
    );
    expect(screen.getByRole("link", { name: "Nạp file đề" }).getAttribute("href")).toBe(
      "/studio/imports",
    );
    cleanup();

    // Teacher-only session hides Studio/Bank/Admin links in TeacherHeader
    signInTeacher(["TEACHER"]);
    render(<TeacherHeader activeRoute="exam-builder" userTier="TEACHER_PRO" />);
    expect(screen.queryByRole("link", { name: "Ngân hàng câu hỏi" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Nạp file đề" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Admin Ops" })).toBeNull();
    cleanup();

    // Content author / Admin session exposes Studio links
    signInTeacher(["CONTENT_AUTHOR"]);
    render(<TeacherHeader activeRoute="exam-builder" userTier="TEACHER_PRO" />);
    expect(screen.getByRole("link", { name: "Ngân hàng câu hỏi" }).getAttribute("href")).toBe(
      "/studio/questions",
    );
    expect(screen.getByRole("link", { name: "Nạp file đề" }).getAttribute("href")).toBe(
      "/studio/imports",
    );
    cleanup();

    signInTeacher();
    const emptyArraysFetch = vi.fn(
      async () => new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } }),
    );
    render(<LiveWorkspacePanel fetchFn={emptyArraysFetch as unknown as typeof fetch} />);
    await waitFor(() => {
      expect(screen.getByTestId("live-workspace-staff-tools")).toBeTruthy();
      expect(screen.getByTestId("live-workspace-empty")).toBeTruthy();
    });
    cleanup();

    const realPaperId = "12121212-1212-4121-8121-121212121212";
    const assessmentsFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/v1/assessments") {
        return new Response(
          JSON.stringify([
            { id: realPaperId, title: "Đề Toán Thử Real UUID", publication_status: "PUBLISHED" },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
    });

    render(<MatrixExamBuilderShell fetchFn={assessmentsFetch as unknown as typeof fetch} />);
    await waitFor(() => {
      const selector = screen.getByTestId("live-assessment-select") as HTMLSelectElement;
      expect(selector.value).toBe(realPaperId);
      expect(selector.selectedOptions[0]?.textContent).toContain("(PUBLISHED)");
    });
  });
});

describe("V1 Migration Teacher Readiness Fixes (Matrix AI Gap Filler & Class CSV Download)", () => {
  it("submits live POST /api/v1/ai/generations in MatrixExamBuilderShell without an explicit fetchFn prop", async () => {
    signInTeacher();
    const topicUuid = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1";
    const baseData = createDemoMatrixBuilderData("MATH");
    const liveData = {
      ...baseData,
      examId: "11111111-1111-4111-8111-111111111111",
      topics: [{ topicId: topicUuid, chapterCode: "TOAN.12.01", topicName: "Hàm số" }],
      availability: { [`${topicUuid}::NB::SINGLE_CHOICE`]: 0 },
      initialDesired: { [`${topicUuid}::NB::SINGLE_CHOICE`]: 2 },
    };

    const aiPayloads: unknown[] = [];
    const globalFetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/v1/ai/generations" && init?.method === "POST") {
        aiPayloads.push(JSON.parse(String(init.body ?? "{}")));
        return new Response(JSON.stringify({ queued: true }), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
    });
    vi.stubGlobal("fetch", globalFetchMock);

    try {
      render(<MatrixExamBuilderShell initialData={liveData} />);
      const triggerBtn = await screen.findByTestId("trigger-ai-gap-fill-btn");
      fireEvent.click(triggerBtn);

      await waitFor(() => {
        expect(aiPayloads).toHaveLength(1);
      });
      expect(globalFetchMock).toHaveBeenCalledWith(
        "/api/v1/ai/generations",
        expect.objectContaining({ method: "POST" }),
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("triggers Blob download via triggerBlobDownload alongside CSV preview in TeacherClassLmsShell", async () => {
    const createObjectUrlMock = vi.fn(() => "blob:mock-csv-url");
    const revokeObjectUrlMock = vi.fn();
    const prevCreate = URL.createObjectURL;
    const prevRevoke = URL.revokeObjectURL;
    URL.createObjectURL = createObjectUrlMock;
    URL.revokeObjectURL = revokeObjectUrlMock;
    const anchorClickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    try {
      const demoClass = createDemoTeacherClassData("class-12a1");
      render(<TeacherClassLmsShell classId="class-12a1" initialData={demoClass} />);
      fireEvent.click(screen.getByTestId("export-gradebook-csv-btn"));

      await waitFor(() => {
        expect(screen.getByTestId("exported-csv-preview")).toBeTruthy();
      });
      expect(createObjectUrlMock).toHaveBeenCalledTimes(1);
      const blobArg = (createObjectUrlMock.mock.calls as unknown[][])[0]?.[0];
      expect(blobArg).toBeInstanceOf(Blob);
      expect(anchorClickSpy).toHaveBeenCalledTimes(1);
    } finally {
      URL.createObjectURL = prevCreate;
      URL.revokeObjectURL = prevRevoke;
      anchorClickSpy.mockRestore();
    }
  });
});

describe("Hierarchical Taxonomy Selector & Breadcrumbs", () => {
  it("drills down Lớp -> Chương -> Bài -> Dạng cleanly, sorts naturally, and renders clickable card breadcrumbs", async () => {
    signInTeacher();
    const tMath = "10000000-0000-4000-8000-000000000001";
    const tToan10 = "10000000-0000-4000-8000-000000000002";
    const tC1 = "10000000-0000-4000-8000-000000000003";
    const tC2 = "10000000-0000-4000-8000-000000000004";
    const tB1 = "10000000-0000-4000-8000-000000000005";
    const tB2 = "10000000-0000-4000-8000-000000000006";
    const tB10 = "10000000-0000-4000-8000-000000000007";
    const tD1 = "10000000-0000-4000-8000-000000000008";
    const tLegacy = "10000000-0000-4000-8000-000000000099";

    const questionCalls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/v1/taxonomy/nodes")) {
        return new Response(
          JSON.stringify({
            items: [
              { id: tLegacy, parent_id: null, code: "CONG_NGHE_6", name: "Công nghệ 6", node_type: "SUBJECT", code_path: "CONG_NGHE_6" },
              { id: tMath, parent_id: null, code: "k12.math", name: "Toán học", node_type: "SUBJECT", code_path: "k12.math" },
              { id: tToan10, parent_id: tMath, code: "toan-10", name: "Toán 10", node_type: "TOPIC", code_path: "k12.math.toan_10" },
              { id: tC1, parent_id: tToan10, code: "toan-10.c1", name: "Chương 1: Mệnh đề", node_type: "TOPIC", code_path: "k12.math.toan_10.c1" },
              { id: tC2, parent_id: tToan10, code: "toan-10.c2", name: "Chương 2: BPT", node_type: "TOPIC", code_path: "k12.math.toan_10.c2" },
              { id: tB10, parent_id: tC1, code: "toan-10.c1.b10", name: "Bài 10: Bổ sung", node_type: "CONCEPT", code_path: "k12.math.toan_10.c1.b10" },
              { id: tB2, parent_id: tC1, code: "toan-10.c1.b2", name: "Bài 2: Tập hợp", node_type: "CONCEPT", code_path: "k12.math.toan_10.c1.b2" },
              { id: tB1, parent_id: tC1, code: "toan-10.c1.b1", name: "Bài 1: Mệnh đề", node_type: "CONCEPT", code_path: "k12.math.toan_10.c1.b1" },
              { id: tD1, parent_id: tB1, code: "toan-10.c1.b1.d1", name: "Dạng 1: Nhận diện", node_type: "SKILL", code_path: "k12.math.toan_10.c1.b1.d1" },
            ],
            next_cursor: null,
            has_more: false,
            limit: 100,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/questions")) {
        questionCalls.push(url);
        return new Response(
          JSON.stringify({
            items: [
              {
                id: "qqqq0001-0000-4000-8000-000000000001",
                tenant_id: "22222222-2222-4222-8222-222222222222",
                visibility_scope: "TENANT_PRIVATE",
                stable_code: "GDRIVE-T10-Q001",
                item_type: "SINGLE_CHOICE",
                primary_taxonomy_node_id: tD1,
                curriculum_node_id: null,
                exam_framework_tags: ["THPTQG_2025"],
                difficulty_level: "NB",
                current_version_id: "vvvv0001-0000-4000-8000-000000000001",
                acquisition_status: "NORMALIZED",
                verification_status: "UNCHECKED",
                rights_status: "PENDING_REVIEW",
                publication_status: "DRAFT",
                access_tier: "FREE",
                created_at: "2026-11-20T10:00:00Z",
                version_id: "vvvv0001-0000-4000-8000-000000000001",
                version_no: 1,
                is_immutable: false,
                stimulus_id: null,
                stem_text: "Câu nào là mệnh đề?",
                options: [{ key: "A", text: "1 + 1 = 2" }],
              },
            ],
            next_cursor: null,
            has_more: false,
            limit: 20,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200 });
    });

    render(<QuestionBankShell fetchFn={fetchMock as unknown as typeof fetch} />);

    // Card topic badge displays full ancestor chain Toán 10 › Chương 1 › Bài 1 › Dạng 1
    const badge = await screen.findByTestId("qb-card-topic-GDRIVE-T10-Q001");
    expect(badge.textContent).toContain("Toán 10");
    expect(badge.textContent).toContain("Chương 1: Mệnh đề");
    expect(badge.textContent).toContain("Bài 1: Mệnh đề");
    expect(badge.textContent).toContain("Dạng 1: Nhận diện");

    // Step 1: Select Lớp 10 -> enables Môn (filtered to grade 10 only), then drill down Toán 10 -> Chương 1 -> Bài 1 -> Dạng 1
    const gradeLevelSelect = screen.getByTestId("qb-taxonomy-grade-select") as HTMLSelectElement;
    expect(Array.from(gradeLevelSelect.options).map((o) => o.textContent)).toEqual(["Tất cả lớp", "Lớp 10"]);
    const subjectSelect = screen.getByTestId("qb-taxonomy-select") as HTMLSelectElement;
    expect(subjectSelect.disabled).toBe(true);

    fireEvent.change(gradeLevelSelect, { target: { value: "10" } });
    expect(subjectSelect.disabled).toBe(false);
    expect(Array.from(subjectSelect.options).map((o) => o.textContent)).toEqual(["Tất cả môn", "Toán 10"]);

    fireEvent.change(subjectSelect, { target: { value: tToan10 } });
    await waitFor(() => expect(questionCalls.some((u) => u.includes(`taxonomy_node_id=${tToan10}`))).toBe(true));

    const chapterSelect = screen.getByTestId("qb-taxonomy-chapter-select") as HTMLSelectElement;
    expect(chapterSelect.disabled).toBe(false);
    fireEvent.change(chapterSelect, { target: { value: tC1 } });
    await waitFor(() => expect(questionCalls.some((u) => u.includes(`taxonomy_node_id=${tC1}`))).toBe(true));

    // Natural sort order for Bài 1, Bài 2, Bài 10
    const lessonSelect = screen.getByTestId("qb-taxonomy-lesson-select") as HTMLSelectElement;
    expect(Array.from(lessonSelect.options).map((o) => o.textContent)).toEqual([
      "Tất cả bài",
      "Bài 1: Mệnh đề",
      "Bài 2: Tập hợp",
      "Bài 10: Bổ sung",
    ]);
    fireEvent.change(lessonSelect, { target: { value: tB1 } });
    await waitFor(() => expect(questionCalls.some((u) => u.includes(`taxonomy_node_id=${tB1}`))).toBe(true));

    const skillSelect = screen.getByTestId("qb-taxonomy-skill-select") as HTMLSelectElement;
    fireEvent.change(skillSelect, { target: { value: tD1 } });
    await waitFor(() => expect(questionCalls.some((u) => u.includes(`taxonomy_node_id=${tD1}`))).toBe(true));

    // Clearing Dạng falls back cleanly to Bài 1
    fireEvent.change(skillSelect, { target: { value: "" } });
    expect((screen.getByTestId("qb-taxonomy-lesson-select") as HTMLSelectElement).value).toBe(tB1);
  });

  it("allows PLATFORM_ADMIN to verify & clear rights before bulk publishing", async () => {
    const adminJwt = encodeFakeJwt({
      sub: "11111111-1111-4111-8111-111111111111",
      tenant_id: "22222222-2222-4222-8222-222222222222",
      membership_id: "33333333-3333-4333-8333-333333333333",
      roles: ["PLATFORM_ADMIN"],
      entitlement_tier: "TEACHER_PRO",
      exp: Math.floor(Date.now() / 1000) + 3600,
    });
    setAuthSession(buildSessionFromRawToken(adminJwt)!);

    const qId = "aaaa1111-0000-4000-8000-000000000001";
    const calledUrls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      calledUrls.push(url);
      if (url.startsWith("/api/v1/taxonomy/nodes")) {
        return new Response(JSON.stringify({ items: [], next_cursor: null, has_more: false, limit: 100 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.startsWith("/api/v1/questions?")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: qId,
                tenant_id: "22222222-2222-4222-8222-222222222222",
                visibility_scope: "TENANT_PRIVATE",
                stable_code: "GDRIVE-GATE-001",
                item_type: "SINGLE_CHOICE",
                primary_taxonomy_node_id: null,
                curriculum_node_id: null,
                exam_framework_tags: ["THPTQG_2025"],
                difficulty_level: "TH",
                current_version_id: null,
                acquisition_status: "NORMALIZED",
                verification_status: "UNCHECKED",
                rights_status: "PENDING_REVIEW",
                publication_status: "DRAFT",
                access_tier: "FREE",
                created_at: "2026-11-21T00:00:00Z",
                version_id: "vvvv1111-0000-4000-8000-000000000001",
                version_no: 1,
                is_immutable: false,
                stimulus_id: null,
                stem_text: "Câu hỏi nháp chờ duyệt",
                options: [{ key: "A", text: "1" }],
              },
            ],
            next_cursor: null,
            has_more: false,
            limit: 20,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith(`/api/v1/questions/${qId}/rights`)) {
        return new Response(
          JSON.stringify({ verification_status: "UNCHECKED", rights_status: "ALLOWED_DERIVATIVE" }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith(`/api/v1/questions/${qId}/verify`)) {
        return new Response(
          JSON.stringify({ verification_status: "VERIFIED", rights_status: "ALLOWED_DERIVATIVE" }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200 });
    });

    render(<QuestionBankShell fetchFn={fetchMock as unknown as typeof fetch} />);
    const checkbox = await screen.findByTestId("qb-select-checkbox-GDRIVE-GATE-001");
    fireEvent.click(checkbox);

    const approveBtn = screen.getByTestId("qb-bulk-approve-btn");
    fireEvent.click(approveBtn);

    await waitFor(() => {
      expect(calledUrls.some((u) => u.endsWith(`/api/v1/questions/${qId}/rights`))).toBe(true);
      expect(calledUrls.some((u) => u.endsWith(`/api/v1/questions/${qId}/verify`))).toBe(true);
    });
    await waitFor(() => {
      const axes = screen.getByTestId("qb-card-axes-GDRIVE-GATE-001").textContent ?? "";
      expect(axes).toContain("VERIFIED");
      expect(axes).toContain("ALLOWED_DERIVATIVE");
    });
  });

  it("supports dual ALSO_ESSAY badge and interactive DRAG_DROP filter + chip placement", async () => {
    const adminJwt = encodeFakeJwt({
      sub: "11111111-1111-4111-8111-111111111111",
      tenant_id: "22222222-2222-4222-8222-222222222222",
      membership_id: "33333333-3333-4333-8333-333333333333",
      roles: ["PLATFORM_ADMIN"],
      entitlement_tier: "TEACHER_PRO",
      exp: Math.floor(Date.now() / 1000) + 3600,
    });
    setAuthSession(buildSessionFromRawToken(adminJwt)!);

    const calledUrls: string[] = [];
    const ddId = "dddd1111-0000-4000-8000-000000000001";
    const dualId = "dddd2222-0000-4000-8000-000000000002";

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      calledUrls.push(url);
      if (url.startsWith("/api/v1/taxonomy/nodes")) {
        return new Response(JSON.stringify({ items: [], next_cursor: null, has_more: false, limit: 100 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.startsWith("/api/v1/questions?")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: dualId,
                tenant_id: "22222222-2222-4222-8222-222222222222",
                visibility_scope: "TENANT_PRIVATE",
                stable_code: "GDRIVE-DUAL-001",
                item_type: "SHORT_NUMERIC",
                primary_taxonomy_node_id: null,
                curriculum_node_id: null,
                exam_framework_tags: ["SGK_KNTT", "ALSO_ESSAY"],
                difficulty_level: "VD",
                current_version_id: "vvvv1111-0000-4000-8000-000000000010",
                acquisition_status: "NORMALIZED",
                verification_status: "VERIFIED",
                rights_status: "ALLOWED_DERIVATIVE",
                publication_status: "PUBLISHED",
                access_tier: "FREE",
                created_at: "2026-11-21T00:00:00Z",
                version_id: "vvvv1111-0000-4000-8000-000000000010",
                version_no: 1,
                is_immutable: true,
                stimulus_id: null,
                stem_text: "Có bao nhiêu giá trị nguyên của m?",
                options: [],
              },
              {
                id: ddId,
                tenant_id: "22222222-2222-4222-8222-222222222222",
                visibility_scope: "TENANT_PRIVATE",
                stable_code: "GDRIVE-DD-001",
                item_type: "ESSAY",
                primary_taxonomy_node_id: null,
                curriculum_node_id: null,
                exam_framework_tags: ["SGK_KNTT", "DRAG_DROP"],
                difficulty_level: "NB",
                current_version_id: "vvvv1111-0000-4000-8000-000000000020",
                acquisition_status: "NORMALIZED",
                verification_status: "VERIFIED",
                rights_status: "ALLOWED_DERIVATIVE",
                publication_status: "PUBLISHED",
                access_tier: "FREE",
                created_at: "2026-11-21T00:00:00Z",
                version_id: "vvvv1111-0000-4000-8000-000000000020",
                version_no: 1,
                is_immutable: true,
                stimulus_id: null,
                stem_text: "Hãy điền từ thích hợp:",
                options: [],
              },
            ],
            next_cursor: null,
            has_more: false,
            limit: 20,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith(`/api/v1/questions/${ddId}`)) {
        return new Response(
          JSON.stringify({
            question: {
              id: ddId,
              tenant_id: "22222222-2222-4222-8222-222222222222",
              visibility_scope: "TENANT_PRIVATE",
              stable_code: "GDRIVE-DD-001",
              item_type: "ESSAY",
              primary_taxonomy_node_id: null,
              curriculum_node_id: null,
              exam_framework_tags: ["SGK_KNTT", "DRAG_DROP"],
              difficulty_level: "NB",
              current_version_id: "vvvv1111-0000-4000-8000-000000000020",
              acquisition_status: "NORMALIZED",
              verification_status: "VERIFIED",
              rights_status: "ALLOWED_DERIVATIVE",
              publication_status: "PUBLISHED",
              access_tier: "FREE",
              created_at: "2026-11-21T00:00:00Z",
            },
            shown_version: {
              id: "vvvv1111-0000-4000-8000-000000000020",
              version_no: 1,
              stem: {
                text: "Hãy điền từ thích hợp:",
                drag_drop: {
                  kind: "FILL_BLANK",
                  bank: ["thực nghiệm", "lí thuyết"],
                  slots: [{ key: "a", prompt: "Phương pháp {{blank}} có tính quyết định." }],
                },
              },
              options: [],
              is_immutable: true,
              content_hash: "h1",
              change_reason: "init",
              created_at: "2026-11-21T00:00:00Z",
            },
            versions: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200 });
    });

    render(<QuestionBankShell fetchFn={fetchMock as unknown as typeof fetch} />);
    const dualCard = await screen.findByTestId("qb-card-GDRIVE-DUAL-001");
    expect(dualCard.textContent).toContain("+ Tự luận");
    const ddCard = await screen.findByTestId("qb-card-GDRIVE-DD-001");
    expect(ddCard.textContent).toContain("Kéo thả (Điền từ / Nối bảng)");

    fireEvent.click(ddCard);
    const chip0 = await screen.findByTestId("dragdrop-chip-0");
    const slotA = await screen.findByTestId("dragdrop-slot-a");
    fireEvent.click(chip0);
    fireEvent.click(slotA);
    expect(slotA.textContent).toContain("thực nghiệm");

    fireEvent.change(screen.getByTestId("qb-item-type-select"), { target: { value: "DRAG_DROP" } });
    await waitFor(() => {
      expect(calledUrls.some((u) => u.includes("tag=DRAG_DROP"))).toBe(true);
    });
  });

  it("blocks TEACHER-only session from QuestionBankShell without fetching /api/v1/questions", async () => {
    signInTeacher(["TEACHER"]);
    const calledUrls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      calledUrls.push(String(input));
      return new Response("{}", { status: 403 });
    });

    render(<QuestionBankShell fetchFn={fetchMock as unknown as typeof fetch} />);
    const blocked = await screen.findByTestId("question-bank-forbidden");
    expect(blocked.textContent).toContain("403");
    expect(calledUrls.some((u) => u.includes("/api/v1/questions"))).toBe(false);
  });

  it("EnterExamByCodeShell resolves teacher share_code and starts exam session", async () => {
    signInTeacher(["LEARNER"]);
    const paperId = "99999999-9999-4999-8999-999999999999";
    const attemptId = "88888888-8888-4888-8888-888888888888";
    const onOpenAttempt = vi.fn();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/v1/assessments/by-code/K9M4P7Q2") {
        return new Response(
          JSON.stringify({
            id: paperId,
            title: "Đề kiểm tra riêng của GV",
            subject_code: "MATH",
            grade_band: "GRADE_12",
            exam_type_code: "QUIZ",
            visibility_scope: "TEACHER_PRIVATE",
            access_tier: "FREE",
            share_code: "K9M4P7Q2",
            publication_status: "PUBLISHED",
            duration_seconds: 1800,
            question_count: 10,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url === "/api/v1/exam-sessions/start" && (init?.method ?? "GET") === "POST") {
        return new Response(
          JSON.stringify({
            attempt_id: attemptId,
            assessment_version_id: "77777777-7777-4777-8777-777777777777",
            status: "IN_PROGRESS",
            started_at: "2026-11-23T12:00:00Z",
            deadline_at: "2026-11-23T12:30:00Z",
            submitted_at: null,
            duration_seconds: 1800,
            resumed: false,
          }),
          { status: 201, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 404 });
    });

    render(
      <EnterExamByCodeShell
        code="K9M4P7Q2"
        fetchFn={fetchMock as unknown as typeof fetch}
        onOpenAttempt={onOpenAttempt}
      />,
    );
    const card = await screen.findByTestId("enter-exam-paper-card");
    expect(card.textContent).toContain("Đề kiểm tra riêng của GV");
    fireEvent.click(screen.getByTestId("enter-exam-start-btn"));
    await waitFor(() => {
      expect(onOpenAttempt).toHaveBeenCalledWith(attemptId);
    });
  });
});
