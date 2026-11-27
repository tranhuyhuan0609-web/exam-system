"use client";

import React, { useEffect, useRef, useState } from "react";
import { subscribeAuthenticatedSse } from "@/lib/sse-client";

export interface ProctorCounts {
  in_progress?: number;
  submitted?: number;
  expired?: number;
  overdue?: number;
}

export interface LiveProctorPanelProps {
  assessmentId: string | null;
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function LiveProctorPanel({ assessmentId, fetchFn, apiBase = "" }: LiveProctorPanelProps) {
  const [active, setActive] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string>("Chưa kết nối luồng giám thị");
  const [counts, setCounts] = useState<ProctorCounts | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  if (!assessmentId) return null;

  const toggleStream = () => {
    if (active) {
      abortRef.current?.abort();
      abortRef.current = null;
      setActive(false);
      setStatusMsg("Đã ngắt luồng trực tiếp");
      return;
    }

    const controller = new AbortController();
    abortRef.current = controller;
    setActive(true);
    setStatusMsg("Đang kết nối SSE phòng thi...");

    void subscribeAuthenticatedSse({
      url: `${apiBase}/api/v1/assessments/${encodeURIComponent(assessmentId)}/live-proctor/stream`,
      fetchFn,
      signal: controller.signal,
      onEvent: (frame) => {
        if (frame.data && typeof frame.data === "object") {
          const payload = frame.data as { counts?: ProctorCounts };
          if (payload.counts) {
            setCounts(payload.counts);
            setStatusMsg("Đang đồng bộ trực tiếp (SSE)");
          }
        }
      },
      onError: () => {
        setStatusMsg("Không thể kết nối luồng SSE giám thị.");
        setActive(false);
      },
      onComplete: () => {
        setStatusMsg("Phiên giám thị đã kết thúc.");
        setActive(false);
      },
    });
  };

  return (
    <div data-testid="live-proctor-panel" className="rounded-2xl border border-teal-200 bg-teal-50/40 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-xs font-extrabold text-teal-900">Giám thị Phòng thi Trực tiếp (SSE)</div>
          <div className="text-[11px] text-slate-600">{statusMsg}</div>
        </div>
        <button
          type="button"
          data-testid="live-proctor-toggle"
          onClick={toggleStream}
          className="rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-bold text-white hover:bg-teal-800"
        >
          {active ? "Dừng theo dõi" : "Bật Giám thị Trực tiếp"}
        </button>
      </div>
      {counts && (
        <div className="mt-3 grid grid-cols-4 gap-2 text-center text-xs">
          <div className="rounded-lg bg-white p-2">
            <div className="font-extrabold text-indigo-700">{counts.in_progress ?? 0}</div>
            <div className="text-[10px] text-slate-500">Đang thi</div>
          </div>
          <div className="rounded-lg bg-white p-2">
            <div className="font-extrabold text-teal-700">{counts.submitted ?? 0}</div>
            <div className="text-[10px] text-slate-500">Đã nộp</div>
          </div>
          <div className="rounded-lg bg-white p-2">
            <div className="font-extrabold text-amber-700">{counts.overdue ?? 0}</div>
            <div className="text-[10px] text-slate-500">Quá giờ</div>
          </div>
          <div className="rounded-lg bg-white p-2">
            <div className="font-extrabold text-slate-700">{counts.expired ?? 0}</div>
            <div className="text-[10px] text-slate-500">Hết hạn</div>
          </div>
        </div>
      )}
    </div>
  );
}
