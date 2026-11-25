// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ContentBankShell } from "@/components/studio-bank/ContentBankShell";
import { StudioHeader } from "@/components/studio/StudioHeader";
import { buildSessionFromRawToken, clearAuthSession, setAuthSession } from "@/lib/auth-client";
import {
  buildContentBankUrl,
  countsBySubtree,
  editedBlockPayload,
  statsRows,
  toStudioBlock,
  type ContentBankDetail,
  type ContentBankListItem,
} from "@/lib/content-bank";
import { buildTaxonomyTree } from "@/lib/taxonomy-tree";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

function signIn(roles: string[]) {
  const header = Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url");
  const body = Buffer.from(
    JSON.stringify({
      sub: "11111111-1111-4111-8111-111111111111",
      tenant_id: "22222222-2222-4222-8222-222222222222",
      membership_id: "33333333-3333-4333-8333-333333333333",
      roles,
      entitlement_tier: "TEACHER_PRO",
      exp: Math.floor(Date.now() / 1000) + 3600,
    }),
  ).toString("base64url");
  setAuthSession(buildSessionFromRawToken(`${header}.${body}.sig`)!);
}

afterEach(() => {
  cleanup();
  clearAuthSession();
});

const NODES = [
  { id: "n-subject", code: "toan_10", name: "Toán 10", node_type: "SUBJECT", code_path: "k12.math.toan_10" },
  { id: "n-c7", code: "c7", name: "Chương 7", node_type: "TOPIC", code_path: "k12.math.toan_10.c7", parent_id: "n-subject" },
  { id: "n-b22", code: "b22", name: "Bài 22 Ba đường conic", node_type: "TOPIC", code_path: "k12.math.toan_10.c7.b22", parent_id: "n-c7" },
  { id: "n-d1", code: "d1", name: "Dạng 1: Hypebol", node_type: "SKILL", code_path: "k12.math.toan_10.c7.b22.d1", parent_id: "n-b22" },
  { id: "n-d2", code: "d2", name: "Dạng 2: Elip", node_type: "SKILL", code_path: "k12.math.toan_10.c7.b22.d2", parent_id: "n-b22" },
] as const;

const ITEM_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1";
const VERSION_ID = "cccccccc-cccc-4ccc-8ccc-ccccccccccc1";

function listItem(): ContentBankListItem {
  return {
    item: {
      id: ITEM_ID, tenant_id: "22222222-2222-4222-8222-222222222222", visibility_scope: "TENANT_PRIVATE",
      content_type: "LESSON", slug: "hypebol-dang-1", curriculum_node_id: null, primary_taxonomy_node_id: "n-d1",
      current_version_id: null, acquisition_status: "NORMALIZED", verification_status: "UNCHECKED",
      rights_status: "PENDING_REVIEW", publication_status: "DRAFT", access_tier: "FREE",
      created_at: "2026-11-24T00:00:00Z",
    },
    taxonomy_code_path: "k12.math.toan_10.c7.b22.d1",
    version_id: VERSION_ID, version_no: 1, title: "Dạng 1: Hypebol", summary_md: null, status: "DRAFT",
    is_immutable: false, block_count: 2,
    blocks_preview: [{ block_order: 0, block_type: "METHOD_STEPS", text: "Đưa về $\\frac{x^2}{a^2}$" }],
  };
}

function detail(): ContentBankDetail {
  const li = listItem();
  return {
    item: li.item,
    taxonomy_code_path: li.taxonomy_code_path,
    shown_version: {
      id: VERSION_ID, content_item_id: ITEM_ID, version_no: 1, title: li.title, summary_md: null, status: "DRAFT",
      is_immutable: false, created_at: li.item.created_at,
      blocks: [
        { block_order: 0, block_type: "METHOD_STEPS", payload_json: { text: "### 1. Phương pháp\n\nĐưa về **chính tắc**" } },
        {
          block_order: 1, block_type: "WORKED_EXAMPLE",
          payload_json: { heading: "Ví dụ 1", text: "Tìm tiêu cự.", solution_md: "$2c = 10$", source: { drive_file_id: "f" } },
        },
      ],
    },
    versions: [{ id: VERSION_ID, version_no: 1, title: li.title, status: "DRAFT", is_immutable: false, created_at: li.item.created_at }],
    can_edit: true,
  };
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

describe("content bank helpers", () => {
  it("adds every count up its branch and lists the children of the chosen level", () => {
    const tree = buildTaxonomyTree(NODES);
    const counts = [
      { taxonomy_node_id: "n-d1", code_path: "k12.math.toan_10.c7.b22.d1", content_type: "LESSON", publication_status: "DRAFT", available: 2 },
      { taxonomy_node_id: "n-b22", code_path: "k12.math.toan_10.c7.b22", content_type: "DOCUMENT", publication_status: "PUBLISHED", available: 1 },
    ];
    const all = countsBySubtree(counts, tree);
    expect([all.get("n-subject"), all.get("n-c7"), all.get("n-b22"), all.get("n-d1"), all.get("n-d2")]).toEqual([3, 3, 3, 2, undefined]);
    expect(countsBySubtree(counts, tree, "LESSON").get("n-b22")).toBe(2);
    expect(statsRows(tree, all, "n-b22").map((r) => [r.node.id, r.count])).toEqual([["n-d1", 2], ["n-d2", 0]]);
    expect(statsRows(tree, all, "").map((r) => r.node.id)).toEqual(["n-subject"]);
  });

  it("builds the list URL and keeps untouched keys when a block is edited", () => {
    expect(
      buildContentBankUrl({ q: " hypebol ", contentType: "LESSON", publicationStatus: "", verificationStatus: "VERIFIED", taxonomyNodeId: "n-b22" }, "cur"),
    ).toBe("/api/v1/content?limit=30&q=hypebol&content_type=LESSON&verification_status=VERIFIED&primary_taxonomy_node_id=n-b22&cursor=cur");
    const example = detail().shown_version.blocks[1]!;
    expect(editedBlockPayload(example, "Tìm 2c.", "")).toEqual({ heading: "Ví dụ 1", text: "Tìm 2c.", source: { drive_file_id: "f" } });
    expect(toStudioBlock(example)).toEqual({ blockOrder: 1, blockType: "WORKED_EXAMPLE", markdown: "Tìm tiêu cự.\n\nLời giải:\n$2c = 10$" });
    const formula = { block_order: 0, block_type: "FORMULA_BOX", payload_json: { latex: "$$a$$" } };
    expect(editedBlockPayload(formula, "$$b$$")).toEqual({ latex: "$$b$$" });
  });
});

describe("ContentBankShell (/studio/content)", () => {
  it("asks for sign-in and calls nothing without a session", () => {
    const fetchMock = vi.fn();
    render(<ContentBankShell fetchFn={fetchMock as unknown as typeof fetch} />);
    expect(screen.getByTestId("content-bank-auth-prompt")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("lists, filters by the statistics table, inspects, edits a draft and approves & publishes", async () => {
    signIn(["TENANT_ADMIN"]);
    const calls: { url: string; method: string; body?: unknown }[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (url.startsWith("/api/v1/taxonomy/nodes")) return json({ items: NODES, next_cursor: null, has_more: false, limit: 100 });
      if (url === "/api/v1/content/stats") {
        return json([{ taxonomy_node_id: "n-d1", code_path: "k12.math.toan_10.c7.b22.d1", content_type: "LESSON", publication_status: "DRAFT", available: 1 }]);
      }
      if (url.startsWith("/api/v1/content?")) return json({ items: [listItem()], next_cursor: null, has_more: false, limit: 30 });
      if (url === `/api/v1/content/${ITEM_ID}` && method === "GET") return json(detail());
      if (url === `/api/v1/content/${ITEM_ID}/topic` && method === "PATCH") return json(listItem().item);
      if (url === `/api/v1/content-versions/${VERSION_ID}` && method === "PATCH") return json(detail().shown_version);
      if (url === `/api/v1/content/${ITEM_ID}/approve-and-publish`) {
        return json({ item: { ...listItem().item, publication_status: "PUBLISHED", verification_status: "VERIFIED" }, published_version_id: VERSION_ID });
      }
      return json({}, 404);
    });
    render(<ContentBankShell fetchFn={fetchMock as unknown as typeof fetch} />);

    await waitFor(() => expect(screen.getByTestId(`cb-card-${ITEM_ID}`)).toBeTruthy());
    expect(screen.getByTestId(`cb-card-trail-${ITEM_ID}`).textContent).toBe("Toán 10 › Chương 7 › Bài 22 Ba đường conic › Dạng 1: Hypebol");
    await waitFor(() => expect(screen.getByTestId("cb-stats-row-n-subject").textContent).toContain("1"));

    fireEvent.click(screen.getByTestId("cb-stats-row-n-subject"));
    await waitFor(() =>
      expect(calls.some((c) => c.url.includes("primary_taxonomy_node_id=n-subject"))).toBe(true),
    );
    expect(screen.getByTestId("cb-stats-row-n-c7")).toBeTruthy();

    fireEvent.click(screen.getByTestId(`cb-card-${ITEM_ID}`));
    await waitFor(() => expect(screen.getByTestId("cb-inspector")).toBeTruthy());
    const inspector = screen.getByTestId("cb-inspector");
    expect(inspector.className).toContain("overflow-y-auto");
    expect(inspector.className).toContain("top-36");
    expect(screen.getByTestId("cb-block-1-solution").textContent).toContain("Lời giải");
    expect(screen.getByTestId("cb-block-0").querySelector("h3")?.textContent).toContain("Phương pháp");
    expect(screen.getByTestId("cb-block-0").querySelector("strong")?.textContent).toBe("chính tắc");
    expect(screen.getByTestId("cb-open-studio-link").getAttribute("href")).toBe(`/studio/content/${ITEM_ID}`);
    expect(screen.getByTestId("cb-student-view-link").getAttribute("href")).toBe("/hoc-lieu/hypebol-dang-1");

    fireEvent.click(screen.getByTestId("cb-edit-btn"));
    fireEvent.change(screen.getByLabelText("Lời giải khối 2"), { target: { value: "$2c = 12$" } });
    fireEvent.click(screen.getByTestId("cb-save-draft-btn"));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.url.includes("content-versions"))).toBe(true));
    const patch = calls.find((c) => c.method === "PATCH")!.body as { blocks: { payload_json: Record<string, unknown> }[] };
    expect(patch.blocks[1]!.payload_json).toEqual({ heading: "Ví dụ 1", text: "Tìm tiêu cự.", solution_md: "$2c = 12$", source: { drive_file_id: "f" } });

    await waitFor(() => expect(screen.getByTestId("cb-publish-btn")).toBeTruthy());
    fireEvent.click(screen.getByTestId("cb-publish-btn"));
    await waitFor(() => expect(screen.getByTestId("content-bank-feedback").textContent).toContain("xuất bản"));
    expect(calls.find((c) => c.url.endsWith("/approve-and-publish"))!.body).toEqual({ publish: true });

    // Bulk select + publish from list, and moving item back to parent lesson ("")
    fireEvent.change(screen.getByTestId("cb-move-dang-select"), { target: { value: "" } });
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.url.endsWith(`/content/${ITEM_ID}/topic`))).toBe(true));
    const topicPatch = calls.find((c) => c.method === "PATCH" && c.url.endsWith(`/content/${ITEM_ID}/topic`))!.body as {
      primary_taxonomy_node_id: string;
    };
    expect(topicPatch.primary_taxonomy_node_id).toBe("n-b22");

    fireEvent.click(screen.getByTestId("cb-select-all-checkbox"));
    expect(screen.getByTestId("cb-bulk-bar")).toBeTruthy();
    fireEvent.click(screen.getByTestId("cb-bulk-publish-btn"));
    await waitFor(() => expect(screen.getByTestId("cb-bulk-summary").textContent).toContain("1/1 thành công"));
  });
});

describe("StudioHeader links", () => {
  it("points the bank tab at /studio/content and the catalogue at /hoc-lieu", () => {
    render(<StudioHeader activeRoute="ws4-content" userTier="TEACHER_PRO" showTierSwitcher={false} />);
    expect(screen.getByText("Ngân hàng học liệu").closest("a")!.getAttribute("href")).toBe("/studio/content");
    expect(screen.getByText("Học liệu").closest("a")!.getAttribute("href")).toBe("/hoc-lieu");
  });
});
