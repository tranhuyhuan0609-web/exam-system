"use client";

import React, { useEffect, useState } from "react";
import { apiFetch } from "@/lib/auth-client";
import type { ExamFigure } from "./types";

type FigureState =
  | { readonly status: "loading" }
  | { readonly status: "ready"; readonly url: string }
  | { readonly status: "failed" };

async function loadSignedUrl(assetId: string): Promise<string> {
  const response = await apiFetch(`/api/v1/assets/${encodeURIComponent(assetId)}/signed-url`, {
    redirectOn401: false,
  });
  if (typeof response.ok === "boolean" && !response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }
  const body = (await response.json()) as { signed_url?: unknown };
  if (typeof body.signed_url !== "string" || !body.signed_url) {
    throw new Error("missing signed_url");
  }
  return body.signed_url;
}

function Figure({ figure }: { readonly figure: ExamFigure }) {
  const [state, setState] = useState<FigureState>({ status: "loading" });
  const [zoomOpen, setZoomOpen] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setState({ status: "loading" });
    setZoomOpen(false);
    loadSignedUrl(figure.assetId).then(
      (url) => {
        if (!cancelled) setState({ status: "ready", url });
      },
      () => {
        if (!cancelled) setState({ status: "failed" });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [figure.assetId]);

  useEffect(() => {
    if (!zoomOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setZoomOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [zoomOpen]);

  if (state.status === "ready") {
    return (
      <>
        <button
          type="button"
          data-testid={`figure-zoom-btn-${figure.assetId}`}
          aria-label={`Phóng to ${figure.alt}`}
          onClick={() => setZoomOpen(true)}
          className="group inline-flex max-w-full flex-col items-start rounded-lg border border-slate-200 bg-white p-1.5 text-left transition hover:border-blue-400 hover:shadow-xs focus:outline-none focus:ring-2 focus:ring-blue-400"
        >
          {/* eslint-disable-next-line @next/next/no-img-element -- signed, short-lived URL of a private asset */}
          <img
            src={state.url}
            alt={figure.alt}
            className="max-h-80 max-w-full cursor-zoom-in rounded object-contain"
            onError={() => {
              setZoomOpen(false);
              setState({ status: "failed" });
            }}
          />
          <span className="mt-1 inline-flex items-center gap-1 text-[11px] font-medium text-slate-500 group-hover:text-blue-700">
            {figure.alt} · Bấm để phóng to
          </span>
        </button>

        {zoomOpen && (
          <div
            role="dialog"
            aria-modal="true"
            aria-label={figure.alt}
            data-testid="figure-lightbox-modal"
            onClick={() => setZoomOpen(false)}
            className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-xs"
          >
            <div
              onClick={(e) => e.stopPropagation()}
              className="relative max-h-[92vh] max-w-4xl overflow-auto rounded-2xl border border-slate-200 bg-white p-4 shadow-2xl"
            >
              <div className="mb-3 flex items-center justify-between gap-4 border-b border-slate-100 pb-2">
                <span className="text-sm font-bold text-slate-900">{figure.alt}</span>
                <button
                  type="button"
                  data-testid="figure-lightbox-close-btn"
                  onClick={() => setZoomOpen(false)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1 text-xs font-bold text-slate-700 hover:bg-slate-100"
                >
                  Đóng (Esc)
                </button>
              </div>
              {/* eslint-disable-next-line @next/next/no-img-element -- zoomed view of signed private asset */}
              <img
                src={state.url}
                alt={figure.alt}
                className="mx-auto max-h-[80vh] max-w-full rounded-lg bg-white object-contain"
                onError={() => {
                  setZoomOpen(false);
                  setState({ status: "failed" });
                }}
              />
            </div>
          </div>
        )}
      </>
    );
  }
  return (
    <div
      role={state.status === "failed" ? "alert" : "status"}
      className="flex min-h-24 w-48 shrink-0 items-center justify-center rounded-lg border border-dashed border-slate-300 bg-slate-50 px-3 text-center text-xs text-slate-500"
    >
      {state.status === "failed"
        ? `Không tải được ${figure.alt.toLowerCase()}`
        : `Đang tải ${figure.alt.toLowerCase()}…`}
    </div>
  );
}

/** The pictures of a question (figures cut from the source paper), fetched through the signed URL of each asset. */
export function QuestionFigures({ figures }: { readonly figures: readonly ExamFigure[] }) {
  if (figures.length === 0) return null;
  return (
    <div data-testid="question-figures" className="mt-4 flex flex-wrap items-start gap-3">
      {figures.map((figure) => (
        <Figure key={figure.assetId} figure={figure} />
      ))}
    </div>
  );
}
