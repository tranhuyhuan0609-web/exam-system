/**
 * One place for "who is signed in, and where do they belong": the role a session acts as (from the server-issued JWT
 * roles: the client never decides permissions, it only picks the matching screens), the home page of that role, and
 * its workspace shortcuts. The header, the login redirect and the role home pages all read from here.
 */
import type { AuthSession } from "./auth-client";

export type RoleKey = "LEARNER" | "TEACHER" | "CONTENT_AUTHOR" | "TENANT_ADMIN";

const ROLE_ALIASES: Record<string, RoleKey> = {
  LEARNER: "LEARNER",
  STUDENT: "LEARNER",
  USER: "LEARNER",
  TEACHER: "TEACHER",
  CONTENT_AUTHOR: "CONTENT_AUTHOR",
  EDITOR: "CONTENT_AUTHOR",
  TENANT_ADMIN: "TENANT_ADMIN",
  ADMIN: "TENANT_ADMIN",
  PLATFORM_ADMIN: "TENANT_ADMIN",
};

/** When an account holds several roles, the most powerful workspace wins. */
const ROLE_ORDER: readonly RoleKey[] = ["TENANT_ADMIN", "CONTENT_AUTHOR", "TEACHER", "LEARNER"];

export const ROLE_LABEL: Record<RoleKey, string> = {
  LEARNER: "Học sinh",
  TEACHER: "Giáo viên",
  CONTENT_AUTHOR: "Biên tập viên",
  TENANT_ADMIN: "Quản trị",
};

export const ROLE_HOME: Record<RoleKey, string> = {
  LEARNER: "/tong-quan",
  TEACHER: "/giao-vien",
  CONTENT_AUTHOR: "/studio/questions",
  TENANT_ADMIN: "/admin/ops",
};

export function roleOf(session: Pick<AuthSession, "roles"> | null | undefined): RoleKey | null {
  if (!session) return null;
  const roles = new Set(session.roles.map((r) => ROLE_ALIASES[r.toUpperCase()]).filter(Boolean));
  return ROLE_ORDER.find((r) => roles.has(r)) ?? null;
}

/** Where a session lands after signing in (no `?next=`): its role's home, or the site home. */
export function roleHomeOf(session: Pick<AuthSession, "roles"> | null | undefined): string {
  const role = roleOf(session);
  return role ? ROLE_HOME[role] : "/";
}

/** The staff roles work in their own workspace: the public learning menus are hidden from their header. */
export function isStaffRole(role: RoleKey | null): boolean {
  return role === "TEACHER" || role === "CONTENT_AUTHOR" || role === "TENANT_ADMIN";
}
