"use client";

import { Moon, Sun } from "lucide-react";
import React, { useEffect, useState } from "react";

const THEME_STORAGE_KEY = "h2edu_theme";

function safeGetTheme(): string | null {
  try {
    if (typeof window === "undefined") return null;
    const store = window.localStorage;
    return store && typeof store.getItem === "function" ? store.getItem(THEME_STORAGE_KEY) : null;
  } catch {
    return null;
  }
}

function safeSetTheme(value: string): void {
  try {
    if (typeof window === "undefined") return;
    const store = window.localStorage;
    if (store && typeof store.setItem === "function") {
      store.setItem(THEME_STORAGE_KEY, value);
    }
  } catch {
    // Ignore storage unavailability in sandboxed/jsdom environments
  }
}

export function ThemeToggleButton({ className = "" }: { className?: string }) {
  const [dark, setDark] = useState(false);

  useEffect(() => {
    const isDark = safeGetTheme() === "dark";
    setDark(isDark);
    if (typeof document !== "undefined") {
      document.documentElement.classList.toggle("dark", isDark);
    }
  }, []);

  const toggle = () => {
    const next = !dark;
    setDark(next);
    if (typeof document !== "undefined") {
      document.documentElement.classList.toggle("dark", next);
    }
    safeSetTheme(next ? "dark" : "light");
  };

  return (
    <button
      type="button"
      data-testid="theme-toggle-btn"
      onClick={toggle}
      aria-label={dark ? "Chuyển sang chế độ sáng" : "Chuyển sang chế độ tối"}
      title={dark ? "Chế độ Sáng" : "Chế độ Tối"}
      className={`inline-flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 transition hover:border-blue-300 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-amber-300 dark:hover:bg-slate-700 ${className}`}
    >
      {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
    </button>
  );
}
