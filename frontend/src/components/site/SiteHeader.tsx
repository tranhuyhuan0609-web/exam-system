"use client";

import {
  BadgeCheck,
  BookMarked,
  BookOpen,
  ChevronDown,
  ClipboardList,
  FileText,
  FolderInput,
  GraduationCap,
  Languages,
  LayoutDashboard,
  Library,
  LogIn,
  LogOut,
  Menu,
  NotebookPen,
  Search,
  ShieldCheck,
  Sparkles,
  Timer,
  Trash2,
  Users,
  WandSparkles,
  X,
} from "lucide-react";
import Link from "next/link";
import React, { useEffect, useState } from "react";
import { ThemeToggleButton } from "@/components/public/ThemeToggleButton";
import {
  AUTH_CHANGED_EVENT,
  AUTH_STORAGE_KEY,
  clearAuthSession,
  getAuthSession,
  type AuthSession,
} from "@/lib/auth-client";
import { isStaffRole, ROLE_LABEL, roleOf, type RoleKey } from "@/lib/role-home";

type IconType = React.ComponentType<{ className?: string }>;

/** The sections of the site (the old header's `active` keys still map onto them). */
export type SiteSection = "hoc-lieu" | "cau-hoi" | "de-thi" | "tim-kiem" | "ngoai-ngu" | "tong-quan" | "dai-hoc" | null;

interface NavItem {
  readonly href: string;
  readonly label: string;
  readonly desc: string;
  readonly icon: IconType;
  readonly tone: string;
}

interface NavGroup {
  readonly label: string;
  readonly href: string;
  readonly icon: IconType;
  readonly iconClass: string;
  readonly sections: readonly SiteSection[];
  readonly items: readonly NavItem[];
}

const TONE = {
  blue: "bg-blue-50 text-blue-600 dark:bg-blue-500/10 dark:text-blue-300",
  emerald: "bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-300",
  amber: "bg-amber-50 text-amber-600 dark:bg-amber-400/10 dark:text-amber-300",
  indigo: "bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-300",
  violet: "bg-violet-50 text-violet-600 dark:bg-violet-500/10 dark:text-violet-300",
  rose: "bg-rose-50 text-rose-600 dark:bg-rose-500/10 dark:text-rose-300",
} as const;

export const SITE_NAV: readonly NavGroup[] = [
  {
    label: "Phổ thông Lớp 1-12",
    href: "/hoc-lieu",
    icon: BookOpen,
    iconClass: "text-blue-600 dark:text-blue-400",
    sections: ["hoc-lieu"],
    items: [
      { href: "/hoc-lieu", label: "Kho học liệu 3 bộ sách", desc: "Lý thuyết, công thức, phương pháp theo từng dạng", icon: BookOpen, tone: TONE.blue },
      { href: "/cau-hoi", label: "Ngân hàng câu hỏi", desc: "Câu mẫu công khai, có lời giải từng bước", icon: Library, tone: TONE.indigo },
      { href: "/flashcards", label: "Flashcard ôn tập", desc: "Lặp lại ngắt quãng FSRS cho công thức, định nghĩa", icon: BookMarked, tone: TONE.amber },
    ],
  },
  {
    label: "Ngoại ngữ & Chứng chỉ",
    href: "/ngoai-ngu",
    icon: Languages,
    iconClass: "text-emerald-500",
    sections: ["ngoai-ngu"],
    items: [
      { href: "/ngoai-ngu", label: "Tiếng Anh · Trung · Nhật · Hàn", desc: "IELTS, TOEIC, HSK, JLPT, TOPIK", icon: Languages, tone: TONE.emerald },
      { href: "/flashcards", label: "Từ vựng theo chủ đề", desc: "Thẻ từ có phát âm, câu ví dụ", icon: BookMarked, tone: TONE.blue },
    ],
  },
  {
    label: "Đề thi & Luyện đề",
    href: "/de-thi",
    icon: FileText,
    iconClass: "text-indigo-500",
    sections: ["de-thi", "cau-hoi"],
    items: [
      { href: "/de-thi", label: "Phòng luyện thi", desc: "Đề thi thử TN THPT, học kỳ, có tính giờ", icon: Timer, tone: TONE.indigo },
      { href: "/luyen-de", label: "Tạo đề luyện theo dạng", desc: "Chọn từng dạng của bài hoặc bốc ngẫu nhiên", icon: WandSparkles, tone: TONE.emerald },
      { href: "/cau-hoi", label: "Ngân hàng câu hỏi", desc: "Câu mẫu công khai, có lời giải", icon: Library, tone: TONE.blue },
    ],
  },
  {
    label: "ĐGNL & Đại học",
    href: "/dgnl",
    icon: GraduationCap,
    iconClass: "text-amber-500",
    sections: ["dai-hoc"],
    items: [
      { href: "/dgnl", label: "Đánh giá năng lực", desc: "HSA · V-ACT · TSA theo cấu trúc mới", icon: Sparkles, tone: TONE.amber },
      { href: "/dai-hoc", label: "Học phần Đại học", desc: "Toán cao cấp, Vật lý đại cương…", icon: GraduationCap, tone: TONE.violet },
    ],
  },
];

interface RoleSpace {
  readonly role: RoleKey;
  readonly label: string;
  readonly tone: string;
  readonly links: readonly { href: string; label: string; icon: IconType }[];
}

/** The workspace links of a role: the server decides the role (JWT roles), the header only shows the way in. */
const ROLE_LINKS: Record<RoleKey, { tone: string; links: RoleSpace["links"] }> = {
  LEARNER: {
    tone: "text-blue-600 dark:text-blue-400",
    links: [
      { href: "/tong-quan", label: "Tổng quan", icon: LayoutDashboard },
      { href: "/luyen-de", label: "Tạo đề luyện", icon: WandSparkles },
      { href: "/so-tay-cau-sai", label: "Sổ tay câu sai", icon: NotebookPen },
      { href: "/de-thi", label: "Phòng thi", icon: Timer },
    ],
  },
  TEACHER: {
    tone: "text-emerald-600 dark:text-emerald-400",
    links: [
      { href: "/giao-vien", label: "Bảng điều khiển", icon: LayoutDashboard },
      { href: "/giao-vien#lop-hoc", label: "Lớp học", icon: Users },
      { href: "/teacher/exam-builder", label: "Tạo đề & giao bài", icon: ClipboardList },
      { href: "/de-thi", label: "Kho đề thi", icon: FileText },
    ],
  },
  CONTENT_AUTHOR: {
    tone: "text-violet-600 dark:text-violet-400",
    links: [
      { href: "/studio/questions", label: "Ngân hàng câu hỏi", icon: Library },
      { href: "/studio/imports", label: "Nạp file đề", icon: FolderInput },
      { href: "/studio/content", label: "Học liệu", icon: BookOpen },
    ],
  },
  TENANT_ADMIN: {
    tone: "text-amber-600 dark:text-amber-400",
    links: [
      { href: "/admin/ops", label: "Vận hành", icon: ShieldCheck },
      { href: "/admin/sources", label: "Nguồn dữ liệu", icon: FolderInput },
      { href: "/admin/takedowns", label: "Gỡ nội dung", icon: Trash2 },
    ],
  },
};

export function roleSpaceOf(session: AuthSession | null): RoleSpace | null {
  const role = roleOf(session);
  return role ? { role, label: ROLE_LABEL[role], ...ROLE_LINKS[role] } : null;
}

function useAuthSession(): AuthSession | null {
  const [session, setSession] = useState<AuthSession | null>(null);
  useEffect(() => {
    const sync = () => setSession(getAuthSession());
    sync();
    const onStorage = (e: StorageEvent) => {
      if (e.key === null || e.key === AUTH_STORAGE_KEY) sync();
    };
    window.addEventListener(AUTH_CHANGED_EVENT, sync);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener(AUTH_CHANGED_EVENT, sync);
      window.removeEventListener("storage", onStorage);
    };
  }, []);
  return session;
}

export function SiteLogo() {
  return (
    <Link href="/" className="flex shrink-0 items-center gap-2.5" aria-label="H2Edu – Trang chủ">
      <img src="/img/logo_transparent_128.png" alt="" className="h-9 w-9 rounded-xl object-contain" />
      <span className="hidden leading-tight sm:block">
        <span className="block text-[17px] font-extrabold tracking-tight text-slate-900 dark:text-white">H2Edu</span>
        <span className="muted block text-[10px] font-semibold">Học thông minh · Thi bứt phá</span>
      </span>
    </Link>
  );
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const first = parts[0] ?? "?";
  const last = parts[parts.length - 1] ?? "";
  return (parts.length > 1 ? `${first[0] ?? ""}${last[0] ?? ""}` : first.slice(0, 2)).toUpperCase();
}

function UserMenu({ session }: { session: AuthSession | null }) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!(e.target as HTMLElement).closest("[data-user-menu]")) setOpen(false);
    };
    document.addEventListener("click", close);
    return () => document.removeEventListener("click", close);
  }, [open]);

  if (!session) {
    return (
      <div className="flex items-center gap-1.5" data-testid="auth-status-badge">
        <Link href="/dang-nhap" data-testid="auth-login-link" className="btn btn-primary btn-sm ml-1 sm:px-4 sm:py-2 sm:text-sm">
          <LogIn className="h-4 w-4" />
          <span>Đăng nhập</span>
        </Link>
        <Link href="/dang-ky" data-testid="auth-register-link" className="btn btn-ghost btn-sm hidden sm:inline-flex sm:px-4 sm:py-2 sm:text-sm">
          Đăng ký
        </Link>
      </div>
    );
  }
  const space = roleSpaceOf(session);
  const name = session.displayName || session.email || "Tài khoản";
  const primaryRole = session.roles[0] ?? "USER";
  return (
    <div className="relative" data-user-menu data-testid="auth-status-badge">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-label="Tài khoản"
        className="flex items-center gap-2 rounded-xl py-1 pl-1 pr-2 transition hover:bg-slate-100 dark:hover:bg-slate-800"
      >
        <span className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-blue-600 to-emerald-500 text-[11px] font-extrabold text-white">
          {initials(name)}
        </span>
        <span className="hidden text-left leading-tight xl:block">
          <span className="block max-w-[140px] truncate text-xs font-bold">{name}</span>
          <span className={`block text-[10px] font-bold ${space?.tone ?? "muted"}`}>{space?.label ?? primaryRole}</span>
        </span>
        <ChevronDown className="muted hidden h-3.5 w-3.5 xl:block" />
      </button>
      <div
        className={`anim-pop absolute right-0 top-full z-50 mt-2 w-72 rounded-2xl border border-slate-200 bg-white p-2 shadow-2xl dark:border-slate-700 dark:bg-slate-900 ${open ? "" : "hidden"}`}
      >
        <div className="rounded-xl p-2.5">
          <p className="truncate text-sm font-extrabold">{name}</p>
          {session.email && <p className="muted truncate text-xs">{session.email}</p>}
        </div>
        <div
          data-testid="auth-session-pill"
          title={`User: ${session.userId} | Tenant: ${session.tenantId}`}
          className="mx-2.5 mb-2 flex items-center gap-2 rounded-lg bg-emerald-50 px-2.5 py-2 text-xs font-bold text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300"
        >
          <BadgeCheck className="h-4 w-4" />
          <span>{primaryRole}</span>
          <span className="muted truncate font-semibold">· {session.tenantId}</span>
        </div>
        {space && (
          <div className="border-t border-slate-100 py-1 dark:border-slate-800">
            {space.links.map((l) => {
              const Icon = l.icon;
              return (
                <Link key={l.href + l.label} href={l.href} className="menu-item">
                  <Icon className="muted h-4 w-4" />
                  {l.label}
                </Link>
              );
            })}
          </div>
        )}
        <div className="border-t border-slate-100 pt-1 dark:border-slate-800">
          <button
            type="button"
            data-testid="auth-logout-btn"
            onClick={() => {
              clearAuthSession();
              setOpen(false);
            }}
            className="menu-item text-rose-600 dark:text-rose-400"
          >
            <LogOut className="h-4 w-4" />
            Đăng xuất
          </button>
        </div>
      </div>
    </div>
  );
}

function MobileDrawer({ session, onClose }: { session: AuthSession | null; onClose: () => void }) {
  const space = roleSpaceOf(session);
  return (
    <div className="fixed inset-0 z-[55] lg:hidden" role="dialog" aria-modal="true" aria-label="Menu">
      <button type="button" className="absolute inset-0 bg-slate-950/40" onClick={onClose} aria-label="Đóng menu" />
      <div className="anim-pop absolute inset-y-0 left-0 flex w-[86%] max-w-sm flex-col overflow-y-auto bg-white p-4 shadow-2xl dark:bg-slate-900">
        <div className="mb-4 flex items-center justify-between">
          <SiteLogo />
          <button type="button" className="btn-icon" onClick={onClose} aria-label="Đóng menu">
            <X className="h-5 w-5" />
          </button>
        </div>
        {space ? (
          <div className="mb-4 grid grid-cols-2 gap-1.5 rounded-2xl border border-slate-200 p-3 dark:border-slate-800">
            {space.links.map((l) => {
              const Icon = l.icon;
              return (
                <Link key={l.href + l.label} href={l.href} onClick={onClose} className="flex items-center gap-2 rounded-lg bg-slate-50 px-2.5 py-2 text-xs font-bold dark:bg-slate-800">
                  <Icon className="h-3.5 w-3.5" />
                  {l.label}
                </Link>
              );
            })}
          </div>
        ) : (
          <Link href="/dang-nhap" onClick={onClose} className="btn btn-primary mb-4 w-full">
            <LogIn className="h-4 w-4" />
            Đăng nhập / Đăng ký
          </Link>
        )}
        {SITE_NAV.map((g) => {
          const Icon = g.icon;
          return (
            <div key={g.label} className="mb-3">
              <p className="muted mb-1 flex items-center gap-2 px-2 text-[11px] font-extrabold uppercase tracking-wider">
                <Icon className={`h-3.5 w-3.5 ${g.iconClass}`} />
                {g.label}
              </p>
              {g.items.map((it) => (
                <Link key={it.href + it.label} href={it.href} onClick={onClose} className="block rounded-lg px-2 py-2 text-sm font-semibold hover:bg-slate-100 dark:hover:bg-slate-800">
                  {it.label}
                  <span className="muted block text-xs font-normal">{it.desc}</span>
                </Link>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export interface SiteHeaderProps {
  /** The section the page belongs to (highlighted in the navigation). */
  active?: SiteSection;
  /** The query to show in the search box. */
  query?: string;
}

/** The site header of the H2Edu design: brand, search (a plain GET form: works without JavaScript and can be
 * crawled), theme, account; a second row of section menus and the shortcuts of the signed-in role. */
export function SiteHeader({ active = null, query = "" }: SiteHeaderProps) {
  const session = useAuthSession();
  const [drawer, setDrawer] = useState(false);
  const [mobileSearch, setMobileSearch] = useState(false);
  const space = roleSpaceOf(session);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        const input = document.getElementById("site-search-q") as HTMLInputElement | null;
        if (input) {
          e.preventDefault();
          input.focus();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <header className="sticky top-0 z-40" data-testid="public-site-header">
      <div className="border-b border-slate-200/80 bg-white/85 backdrop-blur-xl dark:border-slate-800 dark:bg-[#0B1120]/85">
        <div className="container-x flex h-16 items-center gap-3">
          <button type="button" className="btn-icon -ml-2 lg:hidden" onClick={() => setDrawer(true)} aria-label="Mở menu">
            <Menu className="h-5 w-5" />
          </button>
          <SiteLogo />
          <form action="/tim-kiem" method="get" role="search" className="relative mx-auto hidden w-full max-w-xl md:block">
            <label htmlFor="site-search-q" className="sr-only">
              Tìm kiếm
            </label>
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              id="site-search-q"
              data-testid="public-search-input"
              name="q"
              type="search"
              defaultValue={query}
              maxLength={200}
              placeholder="Tìm lời giải SGK, từ vựng, đề thi..."
              autoComplete="off"
              className="input rounded-full bg-slate-50 py-2 pl-10 pr-16 dark:bg-slate-900"
            />
            <kbd className="pointer-events-none absolute right-3 top-1/2 hidden -translate-y-1/2 rounded-md border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] font-bold text-slate-400 lg:block dark:border-slate-700 dark:bg-slate-800">
              Ctrl K
            </kbd>
          </form>
          <div className="ml-auto flex items-center gap-1 md:ml-0">
            <button type="button" className="btn-icon md:hidden" onClick={() => setMobileSearch((v) => !v)} aria-label="Tìm kiếm">
              <Search className="h-5 w-5" />
            </button>
            <ThemeToggleButton />
            <UserMenu session={session} />
          </div>
        </div>
        {mobileSearch && (
          <form action="/tim-kiem" method="get" role="search" className="container-x pb-3 md:hidden">
            <div className="relative">
              <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <input name="q" type="search" defaultValue={query} placeholder="Tìm lời giải, từ vựng, đề thi..." aria-label="Tìm kiếm" className="input rounded-full pl-10" autoFocus />
            </div>
          </form>
        )}
        <div className="hidden border-t border-slate-100 lg:block dark:border-slate-800/80">
          <div className="container-x flex h-12 items-center justify-between gap-4">
            {space && isStaffRole(space.role) ? (
              <nav className="flex items-center gap-1" aria-label={`Không gian ${space.label}`}>
                <span className={`mr-2 whitespace-nowrap text-[11px] font-extrabold uppercase tracking-wider ${space.tone}`}>
                  Không gian {space.label}
                </span>
                {space.links.map((l) => {
                  const Icon = l.icon;
                  return (
                    <Link key={l.href + l.label} href={l.href} className="nav-top">
                      <Icon className={`h-4 w-4 ${space.tone}`} />
                      {l.label}
                    </Link>
                  );
                })}
              </nav>
            ) : (
            <nav className="flex items-center gap-0.5" aria-label="Danh mục chính">
              {SITE_NAV.map((g) => {
                const Icon = g.icon;
                const isActive = g.sections.includes(active);
                return (
                  <div key={g.label} className="group relative">
                    <Link href={g.href} aria-current={isActive ? "page" : undefined} className={`nav-top ${isActive ? "nav-active" : ""}`}>
                      <Icon className={`h-4 w-4 ${g.iconClass}`} />
                      {g.label}
                      <ChevronDown className="h-3.5 w-3.5 opacity-50 transition group-hover:rotate-180" />
                    </Link>
                    <div className="invisible absolute left-0 top-full z-50 w-80 translate-y-1 pt-2 opacity-0 transition group-focus-within:visible group-focus-within:opacity-100 group-hover:visible group-hover:translate-y-0 group-hover:opacity-100">
                      <div className="rounded-2xl border border-slate-200 bg-white p-2 shadow-2xl dark:border-slate-700 dark:bg-slate-900">
                        {g.items.map((it) => {
                          const ItIcon = it.icon;
                          return (
                            <Link key={it.href + it.label} href={it.href} className="flex items-start gap-3 rounded-xl p-2.5 hover:bg-slate-50 dark:hover:bg-slate-800">
                              <span className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${it.tone}`}>
                                <ItIcon className="h-4 w-4" />
                              </span>
                              <span>
                                <span className="block text-sm font-bold">{it.label}</span>
                                <span className="muted block text-xs">{it.desc}</span>
                              </span>
                            </Link>
                          );
                        })}
                      </div>
                    </div>
                  </div>
                );
              })}
            </nav>
            )}
            {space && isStaffRole(space.role) ? (
              <Link href="/hoc-lieu" className="nav-top text-xs">
                <BookOpen className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                Học liệu
              </Link>
            ) : space ? (
              <div className="flex items-center gap-0.5">
                <span className={`mr-1 hidden whitespace-nowrap text-[11px] font-extrabold uppercase tracking-wider 2xl:inline ${space.tone}`}>
                  Không gian {space.label}
                </span>
                {space.links.map((l) => {
                  const Icon = l.icon;
                  return (
                    <Link key={l.href + l.label} href={l.href} title={l.label} aria-label={l.label} className="nav-top px-2.5 py-1.5 text-xs">
                      <Icon className={`h-4 w-4 ${space.tone}`} />
                      <span className="hidden 2xl:inline">{l.label}</span>
                    </Link>
                  );
                })}
              </div>
            ) : (
              <p className="muted flex items-center gap-1.5 text-xs font-semibold">
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-500" />
                Không quảng cáo · Học liệu chuẩn GDPT 2018
              </p>
            )}
          </div>
        </div>
      </div>
      {drawer && <MobileDrawer session={session} onClose={() => setDrawer(false)} />}
    </header>
  );
}
