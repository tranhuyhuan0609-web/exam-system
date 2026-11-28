// @vitest-environment jsdom

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TeacherHome } from "@/components/teacher-home/TeacherHome";
import { SiteHeader } from "@/components/site/SiteHeader";
import { buildSessionFromRawToken, clearAuthSession, setAuthSession } from "@/lib/auth-client";
import { isStaffRole, roleHomeOf, roleOf } from "@/lib/role-home";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/",
}));

function fakeJwt(claims: Record<string, unknown>): string {
  const b64 = (o: unknown) => Buffer.from(JSON.stringify(o), "utf-8").toString("base64url");
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64({ exp: 4102444800, ...claims })}.sig`;
}

function signIn(roles: string[]): void {
  setAuthSession(buildSessionFromRawToken(fakeJwt({ sub: "u1", tenant_id: "t1", roles, name: "Trần Thu Lan" }))!);
}

afterEach(() => {
  cleanup();
  clearAuthSession();
});

describe("role homes", () => {
  it("sends each role to its own workspace, the strongest role first", () => {
    expect(roleHomeOf({ roles: ["LEARNER"] })).toBe("/tong-quan");
    expect(roleHomeOf({ roles: ["TEACHER"] })).toBe("/giao-vien");
    expect(roleHomeOf({ roles: ["CONTENT_AUTHOR"] })).toBe("/studio/questions");
    expect(roleHomeOf({ roles: ["ADMIN"] })).toBe("/admin/ops");
    expect(roleHomeOf({ roles: ["LEARNER", "TEACHER"] })).toBe("/giao-vien");
    expect(roleHomeOf(null)).toBe("/");
    expect(roleOf({ roles: ["student"] })).toBe("LEARNER");
    expect(isStaffRole("TEACHER")).toBe(true);
    expect(isStaffRole("LEARNER")).toBe(false);
  });

  it("shows a teacher the teacher workspace bar instead of the public learning menus", () => {
    signIn(["TEACHER"]);
    render(<SiteHeader />);
    expect(screen.getByRole("navigation", { name: "Không gian Giáo viên" })).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Danh mục chính" })).toBeNull();
    cleanup();

    signIn(["LEARNER"]);
    render(<SiteHeader />);
    expect(screen.getByRole("navigation", { name: "Danh mục chính" })).toBeTruthy();
  });

  it("lists the teacher's real classes on the teacher home", async () => {
    signIn(["TEACHER"]);
    const fetchFn = vi.fn(async () =>
      new Response(
        JSON.stringify([
          { id: "c1", name: "12A1", academic_year: "2026-2027", invite_code: "ABCD1234", status: "ACTIVE", active_student_count: 38 },
        ]),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    render(<TeacherHome fetchFn={fetchFn as unknown as typeof fetch} />);
    await waitFor(() => expect(screen.getByTestId("teacher-class-list")).toBeTruthy());
    expect(screen.getByText("12A1")).toBeTruthy();
    expect(screen.getByText("38 học sinh")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Vào lớp/ }).getAttribute("href")).toBe("/teacher/classes/c1");
    expect(fetchFn).toHaveBeenCalledWith("/api/v1/classes", expect.anything());
  });

  it("asks a signed-out visitor to sign in as a teacher", () => {
    render(<TeacherHome />);
    expect(screen.getByRole("link", { name: /Đăng nhập giáo viên/ }).getAttribute("href")).toBe("/dang-nhap?next=/giao-vien");
  });
});
