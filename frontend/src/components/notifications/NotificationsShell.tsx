"use client";

import React, { useCallback, useEffect, useState } from "react";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import { hasAuthToken } from "@/lib/auth-client";
import { workspaceCall } from "@/lib/workspace-api";

export interface InboxNotificationDto {
  id: string;
  title: string;
  body?: string | null;
  category?: string | null;
  is_read?: boolean;
  created_at?: string | null;
}

export interface NotificationsShellProps {
  initialItems?: readonly InboxNotificationDto[];
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function NotificationsShell({
  initialItems = [],
  fetchFn,
  apiBase = "",
}: NotificationsShellProps) {
  const [items, setItems] = useState<readonly InboxNotificationDto[]>(initialItems);
  const [loading, setLoading] = useState(initialItems.length === 0);
  const [apiError, setApiError] = useState<string | null>(null);

  const loadInbox = useCallback(async () => {
    if (!hasAuthToken() && !fetchFn) {
      setLoading(false);
      return;
    }
    setLoading(true);
    const res = await workspaceCall<{ items?: InboxNotificationDto[] }>({
      url: "/api/v1/inbox",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setLoading(false);
    if (!res.ok) {
      if (res.status !== 401) setApiError(res.error);
      return;
    }
    if (Array.isArray(res.data?.items)) {
      setItems(res.data.items);
    }
  }, [apiBase, fetchFn]);

  useEffect(() => {
    if (initialItems.length > 0) return;
    void loadInbox();
  }, [initialItems.length, loadInbox]);

  const markRead = async (id: string) => {
    const res = await workspaceCall({
      url: `/api/v1/inbox/${encodeURIComponent(id)}/read`,
      method: "POST",
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    if (res.ok) {
      setItems((prev) => prev.map((it) => (it.id === id ? { ...it, is_read: true } : it)));
    }
  };

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <H2EduHeader activeRoute="thong-bao" userTier="FREE" showTierSwitcher={false} />

      <main className="mx-auto max-w-3xl space-y-5 px-4 py-8 sm:px-6">
        <div className="bento-card rounded-2xl p-5">
          <h1 className="text-xl font-extrabold text-slate-900">Hộp thư Thông báo H2Edu</h1>
          <p className="mt-1 text-xs text-slate-600">
            Cập nhật bài thi được giao, kết quả chấm tự luận và nhắc ôn tập FSRS v5.
          </p>
        </div>

        {apiError && <WorkspaceApiAlert message={apiError} />}

        {loading ? (
          <div className="bento-card rounded-2xl p-6 text-center text-xs text-slate-500">Đang tải thông báo...</div>
        ) : items.length === 0 ? (
          <div className="bento-card rounded-2xl p-6 text-center text-xs text-slate-500">
            Chưa có thông báo mới.
          </div>
        ) : (
          <div className="space-y-3">
            {items.map((item) => (
              <article
                key={item.id}
                className={`bento-card flex items-start justify-between gap-4 rounded-2xl p-4 ${
                  item.is_read ? "opacity-75" : "border-indigo-200 bg-indigo-50/30"
                }`}
              >
                <div>
                  <h2 className="text-sm font-bold text-slate-900">{item.title}</h2>
                  {item.body && <p className="mt-1 text-xs text-slate-600">{item.body}</p>}
                </div>
                {!item.is_read && (
                  <button
                    type="button"
                    data-testid={`mark-read-${item.id}`}
                    onClick={() => void markRead(item.id)}
                    className="shrink-0 rounded-lg border border-indigo-200 bg-white px-3 py-1 text-xs font-bold text-indigo-700 hover:bg-indigo-50"
                  >
                    Đánh dấu đã đọc
                  </button>
                )}
              </article>
            ))}
          </div>
        )}
      </main>
    </div>
  );
}

