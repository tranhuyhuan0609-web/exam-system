export interface DragDropSlotSpec {
  readonly key: string;
  readonly prompt: string;
}

export interface DragDropSpec {
  readonly kind: "FILL_BLANK" | "MATCHING";
  readonly bank: readonly string[];
  readonly slots: readonly DragDropSlotSpec[];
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

