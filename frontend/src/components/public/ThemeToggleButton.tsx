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
    const saved = safeGetTheme();
    // no choice saved yet: follow the system preference (the same rule as the pre-paint script in app/layout.tsx)
    const prefersDark =
      typeof window !== "undefined" && typeof window.matchMedia === "function"
        ? window.matchMedia("(prefers-color-scheme: dark)").matches
        : false;
    const isDark = saved ? saved === "dark" : prefersDark;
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
      className={`btn-icon ${className}`}
    >
      {dark ? <Sun className="h-5 w-5 text-amber-300" /> : <Moon className="h-5 w-5" />}
    </button>
  );
}
