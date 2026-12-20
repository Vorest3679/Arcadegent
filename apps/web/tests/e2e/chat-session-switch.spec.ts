import { expect, test, type Page } from "@playwright/test";
import {
  CHAT_INPUT,
  E2E_RUN_ID,
  eventFrame,
  feedItems,
  installAmapMock,
  installChatApiMocks,
  installStreamMock,
  readStreamUrls,
  releaseStreamFrame,
  runStateFrame,
  streamingReply,
  waitForHandOver
} from "./test-support";

const SESSION_B = {
  session_id: "s_b",
  title: "会话 B",
  preview: "第二个会话",
  intent: "search",
  status: "completed",
  turn_count: 2,
  created_at: "2026-04-15T00:00:00Z",
  updated_at: "2026-04-15T00:00:30Z"
};

const ROWS = [
  {
    session_id: "s_e2e",
    title: "会话 A",
    preview: "第一个会话",
    intent: "navigate",
    status: "completed",
    turn_count: 2,
    created_at: "2026-04-15T00:00:00Z",
    updated_at: "2026-04-15T00:00:40Z"
  },
  SESSION_B
];

function detailForB() {
  return {
    session_id: "s_b",
    intent: "search",
    active_subagent: "main_agent",
    status: "completed",
    current_run: null,
    last_error: null,
    reply: "回复：s_b",
    shops: [],
    route: null,
    client_location: null,
    destination: null,
    view_payload: null,
    turn_count: 2,
    created_at: "2026-04-15T00:00:00Z",
    updated_at: "2026-04-15T00:00:30Z",
    turns: [
      { role: "user", content: "问题", created_at: "2026-04-15T00:00:00Z" },
      { role: "assistant", content: "回复：s_b", created_at: "2026-04-15T00:00:10Z" }
    ]
  };
}

async function installRows(page: Page) {
  await page.route("**/api/chat/sessions?**", async (route) => {
    await route.fulfill({ json: ROWS });
  });
  await page.route("**/api/chat/sessions/s_b", async (route) => {
    await route.fulfill({ json: detailForB() });
  });
}

// The boot and post-dispatch list requests answer at once; the refresh started
// by the run's terminal hand-over is delayed, so its response arrives after the
// user has switched. It never blocks forever.
async function installDelayedRows(page: Page, delayMs: number) {
  let listCalls = 0;
  await page.route("**/api/chat/sessions?**", async (route) => {
    listCalls += 1;
    if (listCalls >= 3) {
      await new Promise((resolve) => setTimeout(resolve, delayMs));
    }
    await route.fulfill({ json: ROWS });
  });
  await page.route("**/api/chat/sessions/s_b", async (route) => {
    await route.fulfill({ json: detailForB() });
  });
  return { listCalls: () => listCalls };
}

async function selectSessionB(page: Page) {
  await page.getByTestId("session-row").filter({ hasText: "会话 B" }).locator("button").first().click();
  await expect(page).toHaveURL(/\/session\?session_id=s_b$/);
  await expect(page.getByText("回复：s_b")).toBeVisible();
}

test("a stale session-list refresh does not pull the view back after switching", async ({ page }) => {
  const reply = "会话 A 的回复。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    { at: 20, envelope: { id: 2, kind: "event", event: "assistant.token", data: { delta: reply }, output_id: "out_a" } },
    { at: 30, envelope: { id: 3, kind: "event", event: "assistant.completed", data: { reply }, output_id: "out_a" } },
    runStateFrame(30, 4, "completed")
  ]]);
  await installChatApiMocks(page, { reply, detailStatus: "completed" });
  const rows = await installDelayedRows(page, 1200);

  await page.goto("/");
  await expect(page.getByTestId("app-topbar")).toContainText("会话 A");
  await page.getByPlaceholder(CHAT_INPUT).fill("问题 A");
  await page.getByRole("button", { name: "发送" }).click();
  await waitForHandOver(page);
  // The terminal hand-over started a delayed list refresh (preferring s_e2e).
  await expect.poll(() => rows.listCalls()).toBeGreaterThanOrEqual(3);

  await selectSessionB(page);
  // The delayed list response arrives after the switch and must be ignored.
  await page.waitForTimeout(1200);
  await expect(page).toHaveURL(/\/session\?session_id=s_b$/);
  await expect(page.getByTestId("app-topbar")).toContainText("会话 B");
  await expect(page.getByText("回复：s_b")).toBeVisible();
  await expect(page.getByText(reply, { exact: true })).toHaveCount(0);
});

test("a dispatch that resolves after switching sessions leaves the new session alone", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    { at: 20, envelope: { id: 2, kind: "event", event: "assistant.token", data: { delta: "迟到的回复" }, output_id: "out_a" } },
    { at: 30, envelope: { id: 3, kind: "event", event: "assistant.completed", data: { reply: "迟到的回复" }, output_id: "out_a" } },
    runStateFrame(30, 4, "completed")
  ]]);
  await installChatApiMocks(page, { reply: "迟到的回复", detailStatus: "completed" });
  await installRows(page);

  let releaseDispatch: (() => void) | null = null;
  const dispatchGate = new Promise<void>((resolve) => { releaseDispatch = resolve; });
  await page.route("**/api/chat/sessions", async (route) => {
    await dispatchGate;
    await route.fulfill({
      status: 202,
      json: { session_id: "s_e2e", run_id: E2E_RUN_ID, status: "running" }
    });
  });

  await page.goto("/");
  await expect(page.getByTestId("app-topbar")).toContainText("会话 A");
  await page.getByPlaceholder(CHAT_INPUT).fill("还在派发的问题");
  await page.getByRole("button", { name: "发送" }).click();

  await selectSessionB(page);
  releaseDispatch!();

  await page.waitForTimeout(600);
  await expect(page).toHaveURL(/\/session\?session_id=s_b$/);
  await expect(page.getByTestId("app-topbar")).toContainText("会话 B");
  await expect(page.getByText("回复：s_b")).toBeVisible();
  // The dispatched run's stream must not attach to the session now displayed.
  expect(await readStreamUrls(page)).toHaveLength(0);
  await expect(streamingReply(page)).toHaveCount(0);
  await expect(feedItems(page)).not.toContainText("迟到的回复");
});

test("a stream.reset snapshot restores the skipped middle of an output", async ({ page }) => {
  const reply = "前半-被跳过的中间部分，后半";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    { at: 20, envelope: { id: 2, kind: "event", event: "assistant.token", data: { delta: "前半-" }, output_id: "out_a" } },
    // Events 3 and 4 were skipped; the snapshot carries the assembled text.
    { at: 100, envelope: { id: 5, kind: "control", event: "stream.reset", data: { head_id: 8, outputs: { out_a: "前半-被跳过的中间部分" } } } },
    { at: 800, envelope: { id: 6, kind: "event", event: "assistant.token", data: { delta: "，后半" }, output_id: "out_a" } },
    // Held so the streaming text is checked before the terminal reply arrives.
    eventFrame(900, 7, "assistant.completed", { reply }, { output_id: "out_a" }, "reset_done"),
    runStateFrame(900, 8, "completed", "reset_done")
  ]]);
  await installChatApiMocks(page, { reply, detailStatus: "follow-stream" });

  await page.goto("/");
  await page.getByPlaceholder(CHAT_INPUT).fill("问题 A");
  await page.getByRole("button", { name: "发送" }).click();

  // Before the terminal frame, the single streaming bubble shows the restored
  // snapshot text plus the subsequent delta — no gap and no duplicate.
  const bubble = streamingReply(page);
  await expect(bubble).toHaveCount(1);
  await expect(bubble).toContainText(reply);

  await releaseStreamFrame(page, "reset_done");
  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
});

test("submitting a message with outer whitespace clears the composer", async ({ page }) => {
  const reply = "已收到。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    { at: 20, envelope: { id: 2, kind: "event", event: "assistant.completed", data: { reply }, output_id: "out_a" } },
    runStateFrame(30, 3, "completed")
  ]]);
  await installChatApiMocks(page, { reply, detailStatus: "completed" });
  await installRows(page);

  await page.goto("/");
  await expect(page.getByTestId("app-topbar")).toContainText("会话 A");
  const input = page.getByPlaceholder(CHAT_INPUT);
  await input.fill("  带首尾空格的问题  ");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(input).toHaveValue("");
  await waitForHandOver(page);
});

test("a failed dispatch after switching sessions does not leak draft or keep a phantom row", async ({ page }) => {
  await installAmapMock(page);
  await installChatApiMocks(page, { detailStatus: "completed" });
  await installRows(page);

  let releaseDispatch: (() => void) | null = null;
  const dispatchGate = new Promise<void>((resolve) => { releaseDispatch = resolve; });
  let markDispatchFulfilled: (() => void) | null = null;
  const dispatchFulfilled = new Promise<void>((resolve) => { markDispatchFulfilled = resolve; });
  await page.route("**/api/chat/sessions", async (route) => {
    await dispatchGate;
    await route.fulfill({ status: 500, json: { detail: "dispatch boom" } });
    markDispatchFulfilled!();
  });

  await page.goto("/");
  await expect(page.getByTestId("app-topbar")).toContainText("会话 A");
  await page.getByRole("button", { name: "新建会话" }).click();
  const prompt = "新会话失败的问题";
  await page.getByPlaceholder(CHAT_INPUT).fill(prompt);
  await page.getByRole("button", { name: "发送" }).click();
  await expect(page.getByTestId("session-row").filter({ hasText: prompt })).toHaveCount(1);

  await selectSessionB(page);
  releaseDispatch!();
  await dispatchFulfilled;

  await expect(page).toHaveURL(/\/session\?session_id=s_b$/);
  await expect(page.getByPlaceholder(CHAT_INPUT)).toHaveValue("");
  await expect(page.getByTestId("session-row").filter({ hasText: prompt })).toHaveCount(0);
  await expect(feedItems(page)).not.toContainText(prompt);
});
