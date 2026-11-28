// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StudentBentoDashboard } from "@/components/dashboard/StudentBentoDashboard";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/tong-quan",
}));

afterEach(() => {
  cleanup();
  push.mockReset();
});

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

describe("student dashboard", () => {
  it("shows the learner's real streak, assignments and chapter mastery, and opens an assignment in the exam room", async () => {
    const fetchFn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/learners/me/dashboard")) {
        return json({
          streak_days: 5,
          summary_json: {
            upcoming_assignments: [
              { assignment_id: "as-1", title: "Kiểm tra 15 phút Hàm số", due_at: "2099-01-01T00:00:00Z", attempts_used: 0, max_attempts: 2 },
            ],
            open_error_notes_count: 24,
            chapter_mastery: [{ chapter_code: "c1", chapter_name: "Ứng dụng đạo hàm", mastery_estimate: "0.8" }],
            recent_lessons: [],
          },
        });
      }
      if (url.endsWith("/api/v1/assignments")) return json([{ id: "as-1", assessment_id: "ex-9" }]);
      if (url.includes("/exam-sessions/start")) {
        expect(JSON.parse(String(init?.body))).toEqual({ assessment_id: "ex-9", assignment_id: "as-1" });
        return json({ attempt_id: "att-1" });
      }
      return json({ items: [] });
    });

    render(<StudentBentoDashboard fetchFn={fetchFn as unknown as typeof fetch} />);
    await waitFor(() => expect(screen.getByText("Kiểm tra 15 phút Hàm số")).toBeTruthy());
    expect(screen.getByText("Ứng dụng đạo hàm")).toBeTruthy();
    expect(screen.getByText("80%")).toBeTruthy();
    expect(screen.getByText("5")).toBeTruthy();
    expect(screen.getByText("24")).toBeTruthy();
    // no sample chart numbers for a learner who has not practised
    expect(screen.queryByText("Hàm số")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Làm bài" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/phong-thi/att-1"));
  });
});
