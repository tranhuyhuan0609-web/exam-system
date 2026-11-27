import { getAccessToken } from "@/lib/auth-client";

export interface SseFrameEvent {
  readonly event: string;
  readonly id?: string;
  readonly data: unknown;
}

export interface SubscribeSseOptions {
  readonly url: string;
  readonly fetchFn?: typeof fetch;
  readonly onEvent: (frame: SseFrameEvent) => void;
  readonly onError?: (err: unknown) => void;
  readonly onComplete?: (reason: "end" | "gone" | "closed") => void;
  readonly signal?: AbortSignal;
}

/**
 * Parse one raw SSE block (`event:`, `id:`, `data:`) into an event frame.
 * Ignores comment keep-alives (lines starting with `:`).
 */
export function parseSseBlock(rawBlock: string): SseFrameEvent | null {
  const lines = rawBlock.split(/\r?\n/);
  let eventName = "message";
  let id: string | undefined;
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) continue;
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim() || "message";
    } else if (line.startsWith("id:")) {
      id = line.slice(3).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }

  if (dataLines.length === 0) return null;
  const rawData = dataLines.join("\n");
  let parsed: unknown = rawData;
  try {
    parsed = JSON.parse(rawData);
  } catch {
    // Keep raw string when payload is plain text
  }
  return { event: eventName, id, data: parsed };
}

/**
 * Subscribe to a Backend `text/event-stream` endpoint using `fetch` with
 * `Authorization: Bearer ...` (browser `EventSource` cannot send auth headers).
 */
export async function subscribeAuthenticatedSse({
  url,
  fetchFn,
  onEvent,
  onError,
  onComplete,
  signal,
}: SubscribeSseOptions): Promise<void> {
  const activeFetch = fetchFn ?? globalThis.fetch.bind(globalThis);
  const token = getAccessToken();
  const headers: Record<string, string> = {
    Accept: "text/event-stream",
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  try {
    const res = await activeFetch(url, {
      method: "GET",
      headers,
      signal,
    });
    if (!res.ok || !res.body) {
      throw new Error(`SSE stream HTTP ${res.status}`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        onComplete?.("closed");
        return;
      }
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() ?? "";
      for (const part of parts) {
        const frame = parseSseBlock(part);
        if (!frame) continue;
        onEvent(frame);
        if (frame.event === "end" || frame.event === "gone") {
          onComplete?.(frame.event);
          await reader.cancel().catch(() => undefined);
          return;
        }
      }
    }
  } catch (err) {
    if (signal?.aborted) return;
    onError?.(err);
  }
}
