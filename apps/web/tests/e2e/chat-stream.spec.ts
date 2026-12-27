import { expect, test } from "@playwright/test";
import {
  CHAT_INPUT,
  E2E_RUN_ID,
  eventFrame,
  failSessionDetail,
  feedItems,
  finalReply,
  installAmapMock,
  installChatApiMocks,
  installStreamMock,
  intermediateReplies,
  readStreamUrls,
  releaseStreamFrame,
  runStateFrame,
  sendChat,
  streamingReply,
  expandToolGroups,
  toolGroups,
  toolRows,
  waitForHandOver,
  type StreamFrame
} from "./test-support";

function token(at: number, id: number, delta: string, outputId = "out_a"): StreamFrame {
  return eventFrame(at, id, "assistant.token", { delta }, { output_id: outputId });
}

test("sending stays locked through dispatch, first token and run completion", async ({ page }) => {
  const reply = "收到";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(0, 1, "running"),
    { ...token(0, 2, reply), hold: "first" },
    eventFrame(0, 3, "assistant.completed", { reply }, { output_id: "out_a" }, "done"),
    runStateFrame(0, 4, "completed", "done")
  ]]);
  await installChatApiMocks(page, { reply });
  let accept!: () => void;
  const pending = new Promise<void>((resolve) => { accept = resolve; });
  let submissions = 0;
  await page.route("**/api/chat/sessions", async (route) => {
    submissions += 1;
    await pending;
    await route.fallback();
  });

  await page.goto("/");
  const input = page.getByPlaceholder(CHAT_INPUT);
  await input.fill("测试连发");
  await page.getByRole("button", { name: "发送", exact: true }).dblclick();
  await page.keyboard.press("Enter");
  await expect.poll(() => submissions).toBe(1);
  await expect(page.getByRole("button", { name: "发送中" })).toBeDisabled();
  await expect(input).toBeDisabled();
  accept();

  await expect.poll(async () => (await readStreamUrls(page)).length).toBe(1);
  const processing = page.getByRole("button", { name: "处理中" });
  await expect(processing).toBeDisabled();
  await expect(input).toBeDisabled();
  await releaseStreamFrame(page, "first");
  await expect(streamingReply(page)).toContainText(reply);
  await expect(processing).toBeDisabled();
  await releaseStreamFrame(page, "done");
  await waitForHandOver(page);
  await input.fill("下一条");
  await expect(page.getByRole("button", { name: "发送", exact: true })).toBeEnabled();
  expect(submissions).toBe(1);
});

test("reply text appears progressively before assistant.completed", async ({ page }) => {
  const reply = "第一段，第二段。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    token(100, 2, "第一段，"),
    token(1200, 3, "第二段。"),
    eventFrame(1300, 4, "assistant.completed", { reply }, { output_id: "out_a" }),
    runStateFrame(1300, 5, "completed")
  ]]);
  await installChatApiMocks(page, { reply });

  await sendChat(page);
  const bubble = streamingReply(page);
  await expect(bubble).toContainText("第一段，");
  await expect(bubble).not.toContainText("第二段。");

  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
});

test("reconnect replays from the cursor without duplicating text", async ({ page }) => {
  const reply = "你好，世界！";
  await installAmapMock(page);
  await installStreamMock(page, [
    [
      runStateFrame(10, 1, "running"),
      token(20, 2, "你好，"),
      token(30, 3, "世界"),
      { at: 60, error: true }
    ],
    [
      // The server replays from last_event_id; ids 2 and 3 overlap.
      token(10, 2, "你好，"),
      token(10, 3, "世界"),
      token(20, 4, "！"),
      eventFrame(1500, 5, "assistant.completed", { reply }, { output_id: "out_a" }),
      runStateFrame(1500, 6, "completed")
    ]
  ]);
  await installChatApiMocks(page, { reply });

  await sendChat(page);
  const streamed = streamingReply(page).locator(".chat-markdown");
  await expect(streamed).toContainText("！");
  // Snapshot before assistant.completed overwrites the assembled text.
  expect(await streamed.innerText()).toBe(reply);

  const urls = await readStreamUrls(page);
  expect(urls).toHaveLength(2);
  const resumed = new URL(urls[1]);
  expect(resumed.searchParams.get("run_id")).toBe(E2E_RUN_ID);
  expect(resumed.searchParams.get("last_event_id")).toBe("3");

  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
});

test("frames of another run are ignored", async ({ page }) => {
  const reply = "这是新的回复。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "assistant.token", { delta: "旧回复" }, { run_id: "r_old", output_id: "out_old" }),
    token(40, 3, reply),
    eventFrame(60, 4, "assistant.completed", { reply: "旧回复" }, { run_id: "r_old" }),
    eventFrame(80, 5, "assistant.completed", { reply }, { output_id: "out_a" }),
    runStateFrame(80, 6, "completed")
  ]]);
  await installChatApiMocks(page, { reply, detailDelayMs: 800 });

  await sendChat(page);
  await expect(feedItems(page)).toContainText(reply);
  // One-shot check while the run is still live, before the detail reload.
  expect(await feedItems(page).innerText()).not.toContain("旧回复");
  await waitForHandOver(page);
  expect(await feedItems(page).innerText()).not.toContain("旧回复");
});

test("a second output_id seals the first as an intermediate reply", async ({ page }) => {
  const reply = "找到了 Arcade One。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    token(20, 2, "我先查一下。", "out_a"),
    eventFrame(40, 3, "tool.started", { tool: "db_query_tool", call_id: "c1" }),
    eventFrame(60, 4, "tool.completed", { tool: "db_query_tool", call_id: "c1" }),
    token(80, 5, reply, "out_b"),
    eventFrame(100, 6, "assistant.completed", { reply }, { output_id: "out_b" }),
    runStateFrame(100, 7, "completed")
  ]]);
  await installChatApiMocks(page, { reply, detailDelayMs: 5000 });

  await sendChat(page);
  // Everything stays visible in arrival order: nothing folds when the round ends.
  await expect(intermediateReplies(page)).toHaveCount(1);
  await expect(intermediateReplies(page)).toContainText("我先查一下。");
  // The tool call folds into one line once the stream ended.
  await expect(toolGroups(page)).toContainText("调用了 1 个工具");
  await expect(toolGroups(page).locator("> button")).toHaveAttribute("aria-expanded", "false");
  await expect(toolRows(page)).toHaveCount(0);
  await expandToolGroups(page);
  await expect(toolRows(page)).toHaveCount(1);
  await expect(finalReply(page)).toContainText(reply);
  await expect(finalReply(page)).not.toContainText("我先查一下");
});

test("stream.reset reloads the session detail while the run continues", async ({ page }) => {
  const reply = "重置后完成。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    { at: 100, envelope: { id: 9, kind: "control", event: "stream.reset", data: { head_id: 12 } } },
    token(200, 10, reply),
    eventFrame(1200, 11, "assistant.completed", { reply }, { output_id: "out_a" }),
    runStateFrame(1200, 12, "completed")
  ]]);
  const api = await installChatApiMocks(page, { reply, detailStatus: "follow-stream" });

  await sendChat(page);
  await expect(feedItems(page)).toContainText(reply);
  expect(api.detailCalls()).toBe(1);
  await waitForHandOver(page);
  expect(api.detailCalls()).toBe(2);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
});

test("giving up on reconnects cancels the current run by run_id", async ({ page }) => {
  // The retry schedule (1s, 4s, 15s, 30s, 60s) is fast-forwarded on the fake clock.
  await page.clock.install();
  await installAmapMock(page);
  await installStreamMock(page, [[{ at: 20, error: true }]]);
  await installChatApiMocks(page, { detailStatus: "running" });

  // Hold the cancel response so the give-up error is visible before the
  // cancelled detail replaces the feed.
  let releaseCancel: (() => void) | null = null;
  const cancelGate = new Promise<void>((resolve) => { releaseCancel = resolve; });
  await page.route("**/api/chat/sessions/s_e2e/runs/*/cancel", async (route) => {
    await cancelGate;
    await route.fulfill({
      json: {
        session_id: "s_e2e",
        intent: "navigate",
        active_subagent: "main_agent",
        status: "failed",
        current_run: { run_id: E2E_RUN_ID, status: "cancelled" },
        last_error: "已停止",
        reply: null,
        shops: [],
        turn_count: 1,
        created_at: "2026-04-15T00:00:00Z",
        updated_at: "2026-04-15T00:00:10Z",
        turns: [{ role: "user", content: "给我一条到 Arcade One 的路线", created_at: "2026-04-15T00:00:00Z" }]
      }
    });
  });

  const cancelRequest = page.waitForRequest("**/api/chat/sessions/s_e2e/runs/*/cancel", { timeout: 10_000 });
  await sendChat(page);
  await expect.poll(() => readStreamUrls(page)).toHaveLength(1);
  // Each connection fails 20 ms after opening; advance through every wait.
  for (const [index, delay] of [1000, 4000, 15000, 30000, 60000].entries()) {
    await page.clock.runFor(50);
    await page.clock.runFor(delay);
    await expect.poll(() => readStreamUrls(page)).toHaveLength(index + 2);
  }
  // The last connection fails too: retries are exhausted and the run is cancelled.
  await page.clock.runFor(50);

  const request = await cancelRequest;
  const url = new URL(request.url());
  expect(url.pathname).toBe(`/api/chat/sessions/s_e2e/runs/${E2E_RUN_ID}/cancel`);
  expect(url.searchParams.has("client_id")).toBe(false);
  expect(await readStreamUrls(page)).toHaveLength(6);
  await expect(page.locator('[data-kind="error"]')).toContainText("已尝试重连 5 次");
  releaseCancel!();
  await expect(streamingReply(page)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "发送" })).toBeVisible();
});

test("resuming a running session after reload leaves no run indicator behind", async ({ page }) => {
  const reply = "刷新后完成的回复。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "session.started", { active_subagent: "main_agent" }),
    token(200, 3, reply),
    eventFrame(2000, 4, "assistant.completed", { reply }, { output_id: "out_a" }),
    runStateFrame(2000, 5, "completed")
  ]]);
  await installChatApiMocks(page, {
    reply,
    sessionVisible: true,
    detailStatus: "follow-stream"
  });

  await page.goto("/");
  await expect(page.getByTestId("run-indicator")).toContainText("主控阶段");
  const urls = await readStreamUrls(page);
  expect(new URL(urls[0]).searchParams.get("run_id")).toBe(E2E_RUN_ID);
  expect(new URL(urls[0]).searchParams.has("last_event_id")).toBe(false);

  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
  await page.waitForTimeout(300);
  expect(await page.getByTestId("run-indicator").count()).toBe(0);
});

test("the composer stays locked until the finished run is handed over", async ({ page }) => {
  const reply = "交接前不能再发送。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    token(20, 2, reply),
    eventFrame(60, 3, "assistant.completed", { reply }, { output_id: "out_a" }),
    runStateFrame(60, 4, "completed")
  ]]);
  await installChatApiMocks(page, { reply, detailDelayMs: 1500 });

  await sendChat(page);
  await expect(feedItems(page)).toContainText(reply);
  await page.waitForTimeout(300);
  // The run is over but its reply is not a history turn yet.
  expect(await page.getByPlaceholder(CHAT_INPUT).isDisabled()).toBe(true);

  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
});

test("a model-failure fallback reply survives a failed hand-over", async ({ page }) => {
  const reply = "模型暂时不可用，这是兜底回复。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    token(20, 2, reply, "out_fallback"),
    eventFrame(60, 3, "session.failed", { reply, error: "provider error" }, { output_id: "out_fallback" }),
    runStateFrame(60, 4, "completed")
  ]]);
  await installChatApiMocks(page, { reply });
  await failSessionDetail(page);

  await sendChat(page);
  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
  await expect(page.locator('[data-kind="error"]').filter({ hasText: "模型服务暂时不可用" })).toHaveCount(1);
  await expect(page.getByPlaceholder(CHAT_INPUT)).toBeEnabled();
});

test("a stale stream.reset snapshot cannot overwrite the finished run", async ({ page }) => {
  const reply = "终态详情不被覆盖。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    { at: 50, envelope: { id: 5, kind: "control", event: "stream.reset", data: { head_id: 8 } } },
    token(100, 6, reply),
    eventFrame(300, 7, "assistant.completed", { reply }, { output_id: "out_a" }),
    runStateFrame(300, 8, "completed")
  ]]);
  // The reset request (running snapshot) answers after the terminal one.
  await installChatApiMocks(page, { reply, detailStatus: "follow-stream", detailDelayMs: [1500, 0] });

  await sendChat(page);
  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
  await page.waitForTimeout(1800);
  expect(await streamingReply(page).count()).toBe(0);
  expect(await page.getByPlaceholder(CHAT_INPUT).isDisabled()).toBe(false);
  expect(await page.getByText(reply, { exact: true }).count()).toBe(1);
});

const INTERMEDIATE_STEPS = [
  { kind: "text", agent: "main_agent", content: "我先查一下。", created_at: "2026-04-15T00:00:05Z" },
  { kind: "tool", call_id: "c1", name: "db_query_tool", agent: "search_worker", status: "completed", created_at: "2026-04-15T00:00:06Z" }
];

function twoOutputScript(reply: string, doneAt = 400): StreamFrame[] {
  return [
    runStateFrame(10, 1, "running"),
    token(20, 2, "我先查一下。", "out_a"),
    eventFrame(40, 3, "tool.started", { tool: "db_query_tool", call_id: "c1" }),
    eventFrame(60, 4, "tool.completed", { tool: "db_query_tool", call_id: "c1" }),
    token(80, 5, reply, "out_b"),
    eventFrame(doneAt, 6, "assistant.completed", { reply }, { output_id: "out_b" }),
    runStateFrame(doneAt, 7, "completed")
  ];
}

test("intermediate replies stay in the history after the run is handed over", async ({ page }) => {
  const reply = "找到了 Arcade One。";
  await installAmapMock(page);
  await installStreamMock(page, [twoOutputScript(reply)]);
  await installChatApiMocks(page, { reply, steps: INTERMEDIATE_STEPS });

  await sendChat(page);
  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
  // The intermediate reply is now a history item, exactly once, before the final reply.
  await expect(intermediateReplies(page)).toHaveCount(1);
  await expect(intermediateReplies(page)).toContainText("我先查一下。");
  const order = await feedItems(page).locator("[data-kind]").evaluateAll((nodes) =>
    nodes.map((node) => (node as HTMLElement).dataset.kind)
  );
  expect(order).toEqual(["user", "assistant", "tool-group", "assistant", "map"]);
});

test("a mid-run reload shows each intermediate reply once", async ({ page }) => {
  const reply = "找到了 Arcade One。";
  await installAmapMock(page);
  // The server already persisted the first intermediate reply; the replay delivers it again.
  await installStreamMock(page, [twoOutputScript(reply, 1500)]);
  await installChatApiMocks(page, {
    reply,
    sessionVisible: true,
    detailStatus: "follow-stream",
    runningSteps: INTERMEDIATE_STEPS,
    steps: INTERMEDIATE_STEPS
  });

  await page.goto("/");
  await expect(feedItems(page)).toContainText(reply);
  expect(await intermediateReplies(page).count()).toBe(1);
  await waitForHandOver(page);
  await expect(intermediateReplies(page)).toHaveCount(1);
});

test("handing over does not reload the page content", async ({ page }) => {
  const reply = "找到了 Arcade One。";
  await installAmapMock(page);
  await installStreamMock(page, [twoOutputScript(reply)]);
  await installChatApiMocks(page, { reply, steps: INTERMEDIATE_STEPS, detailDelayMs: 600 });

  await sendChat(page);
  const userBubble = page.locator('[data-kind="user"]').first();
  await expect(intermediateReplies(page)).toHaveCount(1);
  await userBubble.evaluate((node) => node.setAttribute("data-marker", "same-node"));
  // Watch for the loading banner while the detail is fetched in the background,
  // and sample every frame for a moment where the reply is missing or not opaque.
  await page.evaluate((replyText) => {
    const frames = { total: 0, hidden: 0 };
    let seen = false;
    (window as any).__FRAMES__ = frames;
    const sample = () => {
      const bubbles = Array.from(document.querySelectorAll('[data-kind="assistant"]'))
        .filter((node) => node.textContent?.includes(replyText));
      const visible = bubbles.some((node) => Number(getComputedStyle(node).opacity) > 0.99);
      // Count from the first frame the reply is visible; before that it is not streamed yet.
      if (visible) seen = true;
      if (seen) {
        frames.total += 1;
        if (!visible) frames.hidden += 1;
      }
      requestAnimationFrame(sample);
    };
    requestAnimationFrame(sample);
    (window as any).__SAW_LOADING__ = false;
    new MutationObserver(() => {
      if (document.querySelector('[aria-label="加载会话中"]')) (window as any).__SAW_LOADING__ = true;
    }).observe(document.body, { childList: true, subtree: true });
  }, reply);

  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
  expect(await page.evaluate(() => (window as any).__SAW_LOADING__)).toBe(false);
  await expect(page.locator('[data-kind="user"]').first()).toHaveAttribute("data-marker", "same-node");
  // Every frame of the hand-over showed the full reply in a fully opaque bubble.
  const frames = await page.evaluate(() => (window as any).__FRAMES__ as { total: number; hidden: number });
  expect(frames.total).toBeGreaterThan(10);
  expect(frames.hidden).toBe(0);
});

test("a failed hand-over keeps the intermediate replies too", async ({ page }) => {
  const reply = "找到了 Arcade One。";
  await installAmapMock(page);
  await installStreamMock(page, [twoOutputScript(reply)]);
  await installChatApiMocks(page, { reply });
  await failSessionDetail(page);

  await sendChat(page);
  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
  await expect(intermediateReplies(page)).toHaveCount(1);
  await expect(intermediateReplies(page)).toContainText("我先查一下。");
  await expect(page.getByPlaceholder(CHAT_INPUT)).toBeEnabled();
});
