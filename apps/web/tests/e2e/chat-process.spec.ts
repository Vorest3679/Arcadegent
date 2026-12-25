import { expect, test } from "@playwright/test";
import {
  CHAT_INPUT,
  clickDeleteSession,
  DEFAULT_REPLY,
  CHAT_SHOPS,
  eventFrame,
  feedItems,
  finalReply,
  installAmapMock,
  installChatApiMocks,
  installSpeechMocks,
  installStreamMock,
  mapCards,
  releaseStreamFrame,
  openMapPanel,
  routeRunScript,
  runStateFrame,
  sendChat,
  expandToolGroups,
  toolGroups,
  toolRows,
  waitForHandOver
} from "./test-support";

const HISTORY_STEPS = [
  { kind: "text", agent: "main_agent", content: "我先查一下。", created_at: "2026-04-15T00:00:05Z" },
  { kind: "tool", call_id: "c1", name: "db_query_tool", agent: "search_worker", status: "failed", created_at: "2026-04-15T00:00:06Z" },
  { kind: "tool", call_id: "c2", name: "route_plan_tool", agent: "navigation_worker", status: "completed", created_at: "2026-04-15T00:00:07Z" },
  { kind: "tool", call_id: "c3", name: "mcp_weather", agent: "", status: "completed", created_at: "2026-04-15T00:00:08Z" }
];

test("a reloaded session folds tool calls and lists names, agents and status icons when opened", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { sessionVisible: true, steps: HISTORY_STEPS });

  await page.goto("/");
  // History tool calls start folded; the intermediate reply stays visible.
  const group = toolGroups(page);
  await expect(group).toHaveCount(1);
  await expect(group).toContainText("调用了 3 个工具");
  await expect(group).toContainText("1 个失败");
  await expect(toolRows(page)).toHaveCount(0);
  await expandToolGroups(page);
  const rows = toolRows(page);
  await expect(rows).toHaveCount(3);
  await expect(rows.nth(0)).toContainText("数据检索");
  await expect(rows.nth(0)).toContainText("检索执行");
  await expect(rows.nth(0).getByRole("img", { name: "失败" })).toBeVisible();
  await expect(rows.nth(1)).toContainText("路线规划");
  await expect(rows.nth(1)).toContainText("导航执行");
  await expect(rows.nth(1).getByRole("img", { name: "已完成" })).toBeVisible();
  // Whitelisted tools carry their own icon; any other tool shows its own name
  // with the generic (pickaxe) icon.
  await expect(rows.nth(0).getByTestId("tool-icon")).toBeVisible();
  await expect(rows.nth(2)).toContainText("mcp_weather");
  await expect(rows.nth(2)).toHaveAttribute("title", "mcp_weather");
  await expect(rows.nth(2).getByTestId("tool-icon")).toBeVisible();
  await expect(feedItems(page)).toContainText("我先查一下。");
});

test("a running tool turns completed in place", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "tool.started", { tool: "db_query_tool", call_id: "c1", active_subagent: "search_worker" }),
    eventFrame(1200, 3, "tool.completed", { tool: "db_query_tool", call_id: "c1", active_subagent: "search_worker" }),
    // The run stays open long enough to see the completed row before the group folds.
    eventFrame(3500, 4, "assistant.completed", { reply: "好了。" }),
    runStateFrame(3500, 5, "completed")
  ]]);
  // The history the hand-over loads holds the same call, as the server would.
  await installChatApiMocks(page, {
    reply: "好了。",
    detailDelayMs: 1000,
    steps: [{ kind: "tool", call_id: "c1", name: "db_query_tool", agent: "search_worker", status: "completed", created_at: "2026-04-15T00:00:06Z" }]
  });

  await sendChat(page);
  const row = toolRows(page);
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("数据检索");
  await expect(row.getByRole("img", { name: "执行中" })).toBeVisible();
  await expect(row).toHaveAttribute("data-status", "running");
  await expect(row.getByRole("img", { name: "已完成" })).toBeVisible();
  // The stream ended: the group folds into one line.
  await expect(toolGroups(page).locator("> button")).toHaveAttribute("aria-expanded", "false");
  await expect(toolGroups(page)).toContainText("调用了 1 个工具");
  await expandToolGroups(page);
  await expect(row.getByRole("img", { name: "已完成" })).toBeVisible();
});

test("cancelling the run marks the running tool as cancelled", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "tool.started", { tool: "route_plan_tool", call_id: "c1", active_subagent: "navigation_worker" }),
    runStateFrame(400, 3, "cancelled", "cancel")
  ]]);
  // Keep the history hand-over far away: this test asserts the live cancelled state.
  await installChatApiMocks(page, { detailDelayMs: 8000 });

  await sendChat(page);
  await expect(toolRows(page).getByRole("img", { name: "执行中" })).toBeVisible();
  await releaseStreamFrame(page, "cancel");
  await expect(toolGroups(page).locator("> button")).toHaveAttribute("aria-expanded", "false");
  await expandToolGroups(page);
  await expect(toolRows(page).getByRole("img", { name: "已取消" })).toBeVisible();
});

test("a planned route shows its map thumbnail before the run ends", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page, [routeRunScript({ routeAt: 1200, doneAt: 2600 })]);
  await installChatApiMocks(page, { detailDelayMs: 600 });

  await sendChat(page);
  const card = mapCards(page);
  // While the route is being planned the card is one compact line.
  await expect(card).toHaveAccessibleName(/查看地图：路线规划中/);
  expect(await page.getByTestId("map-preview").count()).toBe(0);
  await expect(page.getByTestId("agent-route-card")).toHaveCount(0);

  // The route arrived: the thumbnail is drawn while the run still works.
  await expect(page.getByTestId("map-preview")).toBeVisible();
  await expect(card).toHaveAccessibleName(/查看地图：路线 1.3 公里/);
  expect(await finalReply(page).count()).toBe(0);

  await waitForHandOver(page);
  await expect(card).toHaveCount(1);
  await expect(page.getByTestId("map-preview").locator("[data-mock-amap-root]")).toHaveCount(1);
  await openMapPanel(page);
  await expect(page.getByTestId("agent-route-card")).toHaveCount(1);
  await expect(page.getByTestId("map-panel").getByText("Arcade One", { exact: true })).toBeVisible();

  await page.getByTestId("map-panel").getByRole("button", { name: "关闭" }).click();
  await expect(page.getByTestId("map-panel")).toHaveCount(0);
  await expect(page.getByTestId("agent-route-card")).toHaveCount(0);
});

test("selected shops draw the candidate map before the final reply", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "tool.started", { tool: "result_selection_tool", call_id: "s1", active_subagent: "search_worker" }),
    eventFrame(40, 3, "domain.arcade.results_ready", { shops: [CHAT_SHOPS[0], CHAT_SHOPS[2]] }),
    eventFrame(50, 4, "tool.completed", { tool: "result_selection_tool", call_id: "s1", active_subagent: "search_worker" }),
    eventFrame(2500, 5, "assistant.completed", { reply: DEFAULT_REPLY }),
    runStateFrame(2500, 6, "completed")
  ]]);
  await installChatApiMocks(page, { detailDelayMs: 600 });

  await sendChat(page);
  // Long before the reply and the session detail, the candidates are on the map.
  const preview = page.getByTestId("map-preview");
  await expect(preview).toBeVisible();
  await expect(mapCards(page)).toHaveAccessibleName(/2 家机厅/);
  await expect(preview.locator(".mock-amap-marker")).toHaveCount(2);
  expect(await finalReply(page).count()).toBe(0);

  // The hand-over swaps in the detail's map without remounting the thumbnail.
  await preview.evaluate((node) => node.setAttribute("data-marker", "same-node"));
  await waitForHandOver(page);
  await expect(page.getByTestId("map-preview")).toHaveAttribute("data-marker", "same-node");
});

test("the map panel is a side panel on desktop and a bottom drawer on phones", async ({ page, isMobile }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { sessionVisible: true });
  await page.goto("/");

  const viewport = page.viewportSize()!;
  await openMapPanel(page);
  const panel = page.getByTestId("map-panel");
  await panel.evaluate((node) => Promise.all(node.getAnimations().map((animation) => animation.finished.catch(() => {}))));
  const box = (await panel.boundingBox())!;
  if (isMobile) {
    expect(Math.abs(box.y + box.height - viewport.height)).toBeLessThanOrEqual(1);
    expect(Math.abs(box.width - viewport.width)).toBeLessThanOrEqual(1);
    expect(box.height).toBeLessThanOrEqual(viewport.height * 0.88 + 1);
  } else {
    expect(Math.abs(box.x + box.width - viewport.width)).toBeLessThanOrEqual(1);
    expect(box.width).toBeLessThanOrEqual(576);
  }
  await expect(page.getByTestId("agent-route-card")).toBeVisible();
  // The AMap links stay reachable inside the panel.
  await panel.evaluate((node) => { node.scrollTop = node.scrollHeight; });
  await expect(panel.getByRole("link", { name: "网页打开" })).toBeInViewport();
  await expect(panel.getByRole("link", { name: "打开高德 App" })).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewport.width);

  // Escape closes it and gives the chat back.
  await page.keyboard.press("Escape");
  await expect(panel).toHaveCount(0);
  await expect(page.getByPlaceholder(CHAT_INPUT)).toBeInViewport();
});

test("the composer stays reachable and the feed scrolls", async ({ page, isMobile }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { sessionVisible: true, steps: HISTORY_STEPS });

  await page.goto("/");
  await expect(page.getByText(DEFAULT_REPLY)).toBeVisible();
  const viewport = page.viewportSize()!;
  const input = await page.getByPlaceholder(CHAT_INPUT).boundingBox();
  expect(input).not.toBeNull();
  expect(input!.y + input!.height).toBeLessThanOrEqual(viewport.height);
  if (isMobile) {
    expect(input!.height).toBeGreaterThanOrEqual(44);
  }
  const scroll = await page.getByTestId("chat-scroll").boundingBox();
  expect(scroll!.height).toBeGreaterThan(200);
  await expect(page.locator('[data-kind="user"]').first()).toBeVisible();
  await page.getByTestId("chat-scroll").evaluate((node) => { node.scrollTop = node.scrollHeight; });
  await expect(mapCards(page)).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewport.width);
});

test("a tool group opened by hand stays open when a new round starts", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "tool.started", { tool: "geo_resolve_tool", call_id: "n1" }),
    eventFrame(40, 3, "tool.completed", { tool: "geo_resolve_tool", call_id: "n1" }),
    eventFrame(3000, 4, "assistant.completed", { reply: "第二轮。" }),
    runStateFrame(3000, 5, "completed")
  ]]);
  await installChatApiMocks(page, { sessionVisible: true, steps: HISTORY_STEPS, detailStatus: "completed" });
  await page.goto("/");
  await expect(toolGroups(page)).toHaveCount(1);
  await expandToolGroups(page);
  await expect(toolRows(page)).toHaveCount(3);

  await page.getByPlaceholder(CHAT_INPUT).fill("再找一家");
  await page.getByRole("button", { name: "发送" }).click();
  // The new round's tools are expanded while its stream is open, the earlier
  // group keeps the state the user chose.
  await expect(toolGroups(page)).toHaveCount(2);
  await expect(toolGroups(page).nth(0).locator("> button")).toHaveAttribute("aria-expanded", "true");
  await expect(toolGroups(page).nth(1).locator("> button")).toHaveAttribute("aria-expanded", "true");
  await expect(toolRows(page)).toHaveCount(4);
});

test("deleting a session updates locally without re-listing sessions", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { sessionVisible: true });
  await page.goto("/");
  await expect(page.getByText(DEFAULT_REPLY)).toBeVisible();

  const calls: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/chat/sessions")) {
      calls.push(`${request.method()} ${url.pathname}`);
    }
  });
  page.on("dialog", (dialog) => void dialog.accept());
  // On small screens the history list lives in a drawer.
  const menu = page.getByRole("button", { name: "打开侧边栏" });
  const drawer = await menu.isVisible();
  if (drawer) {
    await menu.click();
  }
  await expect(page.getByTestId("session-row")).toHaveCount(1);
  await page.getByRole("button", { name: /会话操作/ }).first().click();
  await page.getByRole("menuitem", { name: "删除会话", exact: true }).click();

  await expect(page.getByTestId("session-row")).toHaveCount(0);
  if (drawer) {
    await page.keyboard.press("Escape");
  }
  await expect(page.getByText("今天想查哪家机厅？")).toBeVisible();
  expect(calls).toEqual(["DELETE /api/chat/sessions/s_e2e"]);
});

test("deleting the open session shows the start panel before the server answers", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { sessionVisible: true });
  await page.goto("/");
  await expect(page.getByText(DEFAULT_REPLY)).toBeVisible();

  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/chat/sessions/s_e2e", async (route) => {
    if (route.request().method() === "DELETE") {
      await gate;
      await route.fulfill({ status: 204 });
    } else {
      await route.fallback();
    }
  });
  page.on("dialog", (dialog) => void dialog.accept());
  await clickDeleteSession(page);
  try {
    await expect(page.getByText("今天想查哪家机厅？")).toBeVisible();
    await expect(page.getByText(DEFAULT_REPLY)).toHaveCount(0);
  } finally {
    release();
  }
});

test("opening a session highlights it at once and shows a spinner while loading", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { sessionVisible: true, detailDelayMs: 1500 });
  await page.goto("/");

  await expect(page.getByRole("status", { name: "加载会话中" })).toBeVisible();
  await expect(page.getByText("今天想查哪家机厅？")).toHaveCount(0);
  // On small screens the history list lives in a drawer.
  const menu = page.getByRole("button", { name: "打开侧边栏" });
  if (await menu.isVisible()) {
    await menu.click();
  }
  await expect(page.locator('[data-testid="session-row"][data-active="true"]')).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("status", { name: "加载会话中" })).toHaveCount(0);
  await expect(page.getByText(DEFAULT_REPLY)).toBeVisible();
});

test("a failed delete alerts and does not reopen the session", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { sessionVisible: true });
  await page.goto("/");
  await expect(page.getByText(DEFAULT_REPLY)).toBeVisible();
  await page.route("**/api/chat/sessions/s_e2e", async (route) => {
    if (route.request().method() === "DELETE") {
      await route.fulfill({ status: 500, body: "boom" });
    } else {
      await route.fallback();
    }
  });
  const dialogs: string[] = [];
  page.on("dialog", (dialog) => {
    dialogs.push(`${dialog.type()}:${dialog.message()}`);
    void dialog.accept();
  });
  await clickDeleteSession(page);
  await expect.poll(() => dialogs.length).toBe(2);
  expect(dialogs[1]).toMatch(/^alert:删除会话失败/);
  await expect(page.getByText("今天想查哪家机厅？")).toBeVisible();
  await expect(page.getByText(DEFAULT_REPLY)).toHaveCount(0);
});

test("turning thinking off is sent with the next message", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page);

  let submitted: Record<string, unknown> | null = null;
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (request.method() === "POST" && url.pathname === "/api/chat/sessions") {
      submitted = request.postDataJSON();
    }
  });

  await page.goto("/");
  const toggle = page.getByTestId("thinking-toggle");
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await expect(toggle).toHaveAttribute("title", "开启思考模式");

  await page.getByPlaceholder(CHAT_INPUT).fill("这次先别思考");
  await page.getByRole("button", { name: "发送" }).click();

  await expect.poll(() => submitted?.reasoning_effort).toBe("none");
});

test("a session restores its stored thinking mode", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { sessionVisible: true, reasoningEffort: "none" });

  await page.goto("/");
  await expect(page.getByText(DEFAULT_REPLY)).toBeVisible();
  await expect(page.getByTestId("thinking-toggle")).toHaveAttribute("aria-pressed", "false");
});

test("the web fetch toggle sends the selected setting and persists across reload", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { serverWebFetchEnabled: true, serverWebSearchEnabled: true });

  let submitted: Record<string, unknown> | null = null;
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (request.method() === "POST" && url.pathname === "/api/chat/sessions") {
      submitted = request.postDataJSON();
    }
  });

  await page.goto("/");
  const toggle = page.getByTestId("web-fetch-toggle");
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect(toggle).toHaveAttribute("title", "关闭联网搜索与抓取");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await expect(toggle).toHaveAttribute("title", "开启联网搜索与抓取");

  await page.getByPlaceholder(CHAT_INPUT).fill("这次不要联网");
  await page.getByRole("button", { name: "发送" }).click();

  await expect.poll(() => submitted?.disabled_tools).toEqual(["web_search", "web_fetch"]);
});

test("a reloaded session labels web_search and web_fetch tool steps", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, {
    sessionVisible: true,
    serverWebFetchEnabled: true,
    serverWebSearchEnabled: true,
    steps: [
      { kind: "tool", call_id: "ws_1", name: "web_search", agent: "main_agent", status: "completed", created_at: "2026-04-15T00:00:04Z" },
      { kind: "tool", call_id: "wf_1", name: "web_fetch", agent: "main_agent", status: "completed", created_at: "2026-04-15T00:00:05Z" }
    ]
  });

  await page.goto("/");
  await expect(page.getByText(DEFAULT_REPLY)).toBeVisible();
  await expect(page.getByTestId("web-fetch-toggle")).toHaveAttribute("aria-pressed", "true");
  await expandToolGroups(page);
  await expect(toolRows(page).nth(0)).toContainText("网页搜索");
  await expect(toolRows(page).nth(1)).toContainText("网页抓取");
});

test("the web fetch toggle stays hidden when disabled on the server", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { serverWebFetchEnabled: false });

  await page.goto("/");
  await expect(page.getByTestId("thinking-toggle")).toBeVisible();
  await expect(page.getByTestId("web-fetch-toggle")).toHaveCount(0);
});

test("thinking and web toggles render as small left-aligned pills above the input", async ({
  page,
  isMobile
}) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installChatApiMocks(page, { serverWebFetchEnabled: true, serverWebSearchEnabled: true });
  await installSpeechMocks(page);

  await page.goto("/");
  const form = page.getByTestId("chat-composer");
  const options = page.getByTestId("composer-options");
  const thinking = page.getByTestId("thinking-toggle");
  const web = page.getByTestId("web-fetch-toggle");

  await expect(options.getByText("思考模式", { exact: true })).toBeVisible();
  await expect(options.getByText("联网搜索与抓取", { exact: true })).toBeVisible();
  await expect(form.getByTestId("thinking-toggle")).toHaveCount(0);
  await expect(form.getByTestId("web-fetch-toggle")).toHaveCount(0);
  // Image attachment import, voice mode switch, and send remain inside the input row.
  await expect(form.getByTestId("image-upload-button")).toBeVisible();
  await expect(form.locator("button")).toHaveCount(3);

  const formBox = (await form.boundingBox())!;
  const thinkingBox = (await thinking.boundingBox())!;
  const webBox = (await web.boundingBox())!;
  expect(thinkingBox.y + thinkingBox.height).toBeLessThanOrEqual(formBox.y);
  expect(Math.abs(thinkingBox.x - formBox.x)).toBeLessThanOrEqual(1);
  expect(thinkingBox.height).toBe(32);
  expect(webBox.height).toBe(32);
  expect(webBox.x).toBeGreaterThanOrEqual(thinkingBox.x + thinkingBox.width);
  expect(webBox.y).toBe(thinkingBox.y);

  if (isMobile) {
    // The pseudo element extends the tap target 8px above the 32px pill.
    await page.touchscreen.tap(
      thinkingBox.x + thinkingBox.width / 2,
      thinkingBox.y - 4
    );
  } else {
    await thinking.click();
  }
  await expect(thinking).toHaveAttribute("aria-pressed", "false");
  await expect(thinking.getByText("思考模式", { exact: true })).toBeVisible();

  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    page.viewportSize()!.width
  );
});

test("memory compaction shows only its call status during live stream and after reload", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "context.compaction_started", { compaction_id: "cmp_1", active_subagent: "main_agent" }),
    eventFrame(1200, 3, "context.compaction_completed", { compaction_id: "cmp_1", active_subagent: "main_agent" }),
    eventFrame(2200, 4, "assistant.completed", { reply: "压缩完成后继续回答。" }),
    runStateFrame(2200, 5, "completed")
  ]]);
  await installChatApiMocks(page, {
    reply: "压缩完成后继续回答。",
    detailDelayMs: 600,
    steps: [
      { kind: "compaction", compaction_id: "cmp_1", agent: "main_agent", status: "completed", created_at: "2026-04-15T00:00:06Z" }
    ]
  });

  await sendChat(page);
  const row = page.locator('[data-kind="compaction"]');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("正在压缩上下文记忆");
  await expect(row).toHaveAttribute("data-status", "running");
  await expect(row).toHaveAttribute("data-status", "completed");
  await expect(row).toContainText("上下文记忆压缩");
  await expect(row.getByRole("img", { name: "已完成" })).toBeVisible();

  await waitForHandOver(page);
  await expect(row).toHaveCount(1);
  await expect(row).toHaveAttribute("data-status", "completed");
  await expect(page.getByText("压缩完成后继续回答。")).toBeVisible();
});
