"use client";

import React, { useEffect, useMemo, useState } from "react";
import { SafeKatexText } from "./SafeKatexText";

export interface DragDropSlotSpec {
  readonly key: string;
  readonly prompt: string;
}

export interface DragDropSpec {
  readonly kind: "FILL_BLANK" | "MATCHING";
  readonly bank: readonly string[];
  readonly slots: readonly DragDropSlotSpec[];
}

export interface DragDropQuestionWidgetProps {
  readonly spec: DragDropSpec;
  readonly questionKey: string;
  readonly disabled?: boolean;
  readonly onChangeSerialized?: (serialized: string) => void;
}

export function resolveDragDropSpec(stem: unknown): DragDropSpec | null {
  if (!stem || typeof stem !== "object") return null;
  const raw = (stem as Record<string, unknown>).drag_drop;
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  const kind = obj.kind === "MATCHING" ? "MATCHING" : obj.kind === "FILL_BLANK" ? "FILL_BLANK" : null;
  if (!kind || !Array.isArray(obj.bank) || !Array.isArray(obj.slots)) return null;
  const bank = obj.bank.map((x) => String(x).trim()).filter(Boolean);
  const slots: DragDropSlotSpec[] = [];
  for (const s of obj.slots) {
    if (!s || typeof s !== "object") continue;
    const item = s as Record<string, unknown>;
    const key = String(item.key ?? "").trim();
    const prompt = String(item.prompt ?? "").trim();
    if (key && prompt) slots.push({ key, prompt });
  }
  if (bank.length === 0 || slots.length === 0) return null;
  return { kind, bank, slots };
}

export function DragDropQuestionWidget({
  spec,
  questionKey,
  disabled = false,
  onChangeSerialized,
}: DragDropQuestionWidgetProps) {
  const [selectedChipIdx, setSelectedChipIdx] = useState<number | null>(null);
  const [assigned, setAssigned] = useState<Record<string, number>>({});

  useEffect(() => {
    setSelectedChipIdx(null);
    setAssigned({});
  }, [questionKey]);

  const usedChipIndices = useMemo(() => new Set(Object.values(assigned)), [assigned]);

  const emitChange = (next: Record<string, number>) => {
    if (!onChangeSerialized) return;
    const parts = spec.slots
      .filter((s) => typeof next[s.key] === "number" && spec.bank[next[s.key]!] !== undefined)
      .map((s) => `${s.key}: ${spec.bank[next[s.key]!]}`);
    onChangeSerialized(parts.join(" ; "));
  };

  const assignChipToSlot = (slotKey: string, chipIdx: number) => {
    if (disabled || chipIdx < 0 || chipIdx >= spec.bank.length) return;
    setAssigned((prev) => {
      const next: Record<string, number> = {};
      for (const [k, v] of Object.entries(prev)) {
        if (k !== slotKey && v !== chipIdx) {
          next[k] = v;
        }
      }
      next[slotKey] = chipIdx;
      emitChange(next);
      return next;
    });
    setSelectedChipIdx(null);
  };

  const clearSlot = (slotKey: string) => {
    if (disabled) return;
    setAssigned((prev) => {
      if (!(slotKey in prev)) return prev;
      const next = { ...prev };
      delete next[slotKey];
      emitChange(next);
      return next;
    });
  };

  const resetAll = () => {
    if (disabled) return;
    setAssigned({});
    setSelectedChipIdx(null);
    onChangeSerialized?.("");
  };

  const renderSlotPrompt = (slot: DragDropSlotSpec) => {
    const chipIdx = assigned[slot.key];
    const placedText = typeof chipIdx === "number" ? spec.bank[chipIdx] : undefined;
    const dropBox = (
      <button
        type="button"
        disabled={disabled}
        data-testid={`dragdrop-slot-${slot.key}`}
        onDragOver={(e) => {
          if (!disabled) e.preventDefault();
        }}
        onDrop={(e) => {
          e.preventDefault();
          const rawIdx = Number(e.dataTransfer.getData("text/plain"));
          if (Number.isInteger(rawIdx)) {
            assignChipToSlot(slot.key, rawIdx);
          }
        }}
        onClick={() => {
          if (selectedChipIdx !== null) {
            assignChipToSlot(slot.key, selectedChipIdx);
          } else if (placedText) {
            clearSlot(slot.key);
          }
        }}
        title={
          placedText
            ? "Bấm để gỡ thẻ về kho"
            : selectedChipIdx !== null
              ? "Bấm để thả thẻ đang chọn vào đây"
              : "Kéo thẻ vào đây hoặc chọn thẻ bên trên rồi bấm"
        }
        className={`mx-1 inline-flex min-h-[28px] min-w-[112px] items-center justify-center gap-1.5 rounded-lg border px-2.5 py-0.5 text-xs font-semibold transition ${
          placedText
            ? "border-indigo-500 bg-indigo-50 text-indigo-950 hover:bg-rose-50 hover:text-rose-900"
            : selectedChipIdx !== null
              ? "border-dashed border-indigo-500 bg-indigo-50/50 text-indigo-700 animate-pulse"
              : "border-dashed border-slate-400 bg-slate-50 text-slate-400"
        }`}
      >
        {placedText ? (
          <>
            <SafeKatexText text={placedText} />
            {!disabled && <span className="text-[11px] opacity-60">×</span>}
          </>
        ) : (
          <span>Kéo thả vào đây</span>
        )}
      </button>
    );

    if (spec.kind === "FILL_BLANK") {
      if (slot.prompt.includes("{{blank}}")) {
        const parts = slot.prompt.split("{{blank}}");
        return (
          <div className="flex flex-wrap items-center gap-1 leading-relaxed text-slate-900">
            <span className="font-bold text-indigo-900">{slot.key}.</span>
            {parts.map((seg, i) => (
              <React.Fragment key={i}>
                {seg && <SafeKatexText text={seg} />}
                {i < parts.length - 1 && dropBox}
              </React.Fragment>
            ))}
          </div>
        );
      }
      return (
        <div className="flex flex-wrap items-center gap-1 leading-relaxed text-slate-900">
          <span className="font-bold text-indigo-900">{slot.key}.</span>
          <SafeKatexText text={slot.prompt} />
          {dropBox}
        </div>
      );
    }

    return (
      <div className="grid items-center gap-2 sm:grid-cols-12">
        <div className="sm:col-span-6 text-slate-900">
          <span className="mr-1.5 font-bold text-indigo-900">{slot.key}.</span>
          <SafeKatexText text={slot.prompt} />
        </div>
        <div className="sm:col-span-1 hidden sm:flex justify-center text-slate-400 font-bold">→</div>
        <div className="sm:col-span-5 flex items-center">{dropBox}</div>
      </div>
    );
  };

  return (
    <div
      data-testid="dragdrop-widget"
      className="mt-3 space-y-3 rounded-xl border border-indigo-200 bg-indigo-50/35 p-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs font-bold text-indigo-950">
          {spec.kind === "FILL_BLANK"
            ? "Tương tác Kéo thả · Điền từ vào chỗ trống"
            : "Tương tác Kéo thả · Ghép nối Cột A – Cột B"}
        </p>
        {Object.keys(assigned).length > 0 && !disabled && (
          <button
            type="button"
            onClick={resetAll}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-0.5 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
          >
            Làm lại
          </button>
        )}
      </div>

      <div className="space-y-1.5">
        <p className="text-[11px] font-semibold text-slate-600">
          Kho thẻ (kéo thả hoặc bấm chọn thẻ rồi bấm vào ô đích):
        </p>
        <div className="flex flex-wrap gap-1.5">
          {spec.bank.map((token, idx) => {
            const isUsed = usedChipIndices.has(idx);
            const isSelected = selectedChipIdx === idx;
            return (
              <button
                key={`${questionKey}-chip-${idx}`}
                type="button"
                draggable={!disabled && !isUsed}
                disabled={disabled || isUsed}
                data-testid={`dragdrop-chip-${idx}`}
                onDragStart={(e) => {
                  e.dataTransfer.setData("text/plain", String(idx));
                  setSelectedChipIdx(idx);
                }}
                onClick={() => setSelectedChipIdx(isSelected ? null : idx)}
                className={`rounded-lg border px-2.5 py-1 text-xs font-semibold transition ${
                  isUsed
                    ? "cursor-not-allowed border-slate-200 bg-slate-100 text-slate-400 line-through"
                    : isSelected
                      ? "border-indigo-700 bg-indigo-700 text-white shadow-xs"
                      : "cursor-grab border-indigo-200 bg-white text-indigo-950 hover:border-indigo-400 hover:bg-indigo-50"
                }`}
              >
                <SafeKatexText text={token} />
              </button>
            );
          })}
        </div>
      </div>

      <div className="space-y-2">
        {spec.slots.map((slot) => (
          <div
            key={`${questionKey}-slot-${slot.key}`}
            className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
          >
            {renderSlotPrompt(slot)}
          </div>
        ))}
      </div>
    </div>
  );
}
