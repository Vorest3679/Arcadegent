import fs from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";
import {
  CHAT_INPUT,
  eventFrame,
  finalReply,
  installApiMocks,
  installChatApiMocks,
  installStreamMock,
  runStateFrame,
  waitForHandOver
} from "./test-support";

type RecordedDispatch = {
  session_id?: string;
  message?: string;
  session_snapshot?: Record<string, unknown>;
  base_revision?: number;
};

async function readIdbSnapshot(page: Page) {
  return page.evaluate(async () => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open("arcadegent_sessions_v1", 1);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    const readAll = (storeName: string) =>
      new Promise<unknown[]>((resolve, reject) => {
        const tx = db.transaction([storeName], "readonly");
        const req = tx.objectStore(storeName).getAll();
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
    const [summaries, sessions, pending, meta] = await Promise.all([
      readAll("summaries"),
      readAll("sessions"),
      readAll("pending"),
      readAll("meta")
    ]);
    db.close();
    return { summaries, sessions, pending, meta };
  });
}

test("client 模式：多轮携带快照、IndexedDB 落盘、刷新恢复、置顶与导出 Markdown", async ({ page }) => {
  const dispatches: RecordedDispatch[] = [];
  const ackedRuns: string[] = [];
  let serverListRequests = 0;

  await installApiMocks(page);
  await installChatApiMocks(page, { sessionStorage: "client" });

  // Override remote session endpoints to mimic SESSION_STORAGE=client (404).
  await page.route("**/api/chat/sessions?*", async (route) => {
    serverListRequests += 1;
    await route.fulfill({ status: 404, json: { code: "session_storage_client" } });
  });

  let runCounter = 0;
  const checkpoints = new Map<string, Record<string, unknown>>();

  await page.route("**/api/chat/sessions", async (route) => {
    if (route.request().method() !== "POST") {
      await route.continue();
      return;
    }
    const body = route.request().postDataJSON() as RecordedDispatch;
    dispatches.push(body);
    runCounter += 1;
    const runId = `r_client_${runCounter}`;
    const sessionId = body.session_id || "s_client_e2e";
    const baseRevision = body.base_revision ?? 0;
    const revision = baseRevision + 1;

    const priorTurns = Array.isArray(body.session_snapshot?.turns)
      ? (body.session_snapshot?.turns as Array<Record<string, unknown>>)
      : [];
    const userTurn = {
      role: "user",
      content: body.message ?? "",
      created_at: `2026-12-25T10:0${runCounter}:00Z`
    };
    const replyText =
      runCounter === 1 ? "上海推荐去 Arcade One。" : "Arcade One 离南京东路站步行 5 分钟。";
    const assistantTurn = {
      role: "assistant",
      content: replyText,
      created_at: `2026-12-25T10:0${runCounter}:05Z`
    };
    const nextTurns = [...priorTurns, userTurn, assistantTurn];

    checkpoints.set(`${sessionId}:${runId}`, {
      session_id: sessionId,
      run_id: runId,
      revision,
      state: {
        session_id: sessionId,
        client_id: null,
        turn_index: runCounter,
        active_subagent: "main_agent",
        intent: "search",
        status: "completed",
        last_error: null,
        turns: nextTurns,
        working_memory: {
          artifacts: {},
          worker_runs: [],
          reply: replyText,
          usage_totals: {
            calls: runCounter * 2,
            input_tokens: runCounter * 4000,
            output_tokens: runCounter * 600,
            cached_input_tokens: runCounter * 3000,
            reasoning_tokens: runCounter * 250,
            usage_missing: 0
          }
        },
        previous_response_id: null,
        created_at: "2026-12-25T10:01:00Z",
        updated_at: assistantTurn.created_at
      },
      detail: {
        session_id: sessionId,
        intent: "search",
        active_subagent: "main_agent",
        status: "completed",
        current_run: { run_id: runId, status: "completed" },
        last_error: null,
        reply: replyText,
        shops: [],
        route: null,
        client_location: null,
        destination: null,
        view_payload: null,
        reasoning_effort: "medium",
        turn_count: nextTurns.length,
        created_at: "2026-12-25T10:01:00Z",
        updated_at: assistantTurn.created_at,
        turns: nextTurns.map((t, idx) =>
          idx === 0
            ? {
                ...t,
                steps: [
                  {
                    kind: "tool",
                    call_id: "c_1",
                    name: "db_query_tool",
                    agent: "search_worker",
                    status: "completed",
                    created_at: "2026-12-25T10:01:02Z"
                  },
                  {
                    kind: "compaction",
                    compaction_id: "cmp_hidden",
                    agent: "main_agent",
                    status: "completed",
                    created_at: "2026-12-25T10:01:03Z"
                  }
                ]
              }
            : t
        )
      },
      summary: {
        session_id: sessionId,
        title: "上海有什么机厅？",
        preview: replyText,
        intent: "search",
        status: "completed",
        turn_count: nextTurns.length,
        artifact_shops: [],
        created_at: "2026-12-25T10:01:00Z",
        updated_at: assistantTurn.created_at,
        pinned_at: null
      }
    });

    await route.fulfill({
      status: 202,
      json: { session_id: sessionId, run_id: runId, status: "running" }
    });
  });

  await page.route("**/api/chat/sessions/*/runs/*/checkpoint", async (route) => {
    const parts = new URL(route.request().url()).pathname.split("/");
    const sessionId = parts[parts.length - 4] ?? "";
    const runId = parts[parts.length - 2] ?? "";
    const key = `${sessionId}:${runId}`;
    if (route.request().method() === "DELETE") {
      ackedRuns.push(runId);
      checkpoints.delete(key);
      await route.fulfill({ status: 204 });
      return;
    }
    const payload = checkpoints.get(key);
    if (!payload) {
      await route.fulfill({ status: 404, json: { detail: "not found" } });
      return;
    }
    await route.fulfill({ json: payload });
  });

  await installStreamMock(page, [
    [
      eventFrame(5, 1, "session.started", { active_subagent: "main_agent" }),
      eventFrame(15, 2, "assistant.completed", {
        reply: "上海推荐去 Arcade One。",
        active_subagent: "main_agent"
      }),
      eventFrame(20, 3, "session.checkpoint_ready", { revision: 1, status: "completed" }),
      runStateFrame(25, 4, "completed")
    ],
    [
      eventFrame(5, 1, "session.started", { active_subagent: "main_agent" }),
      eventFrame(15, 2, "assistant.completed", {
        reply: "Arcade One 离南京东路站步行 5 分钟。",
        active_subagent: "main_agent"
      }),
      eventFrame(20, 3, "session.checkpoint_ready", { revision: 2, status: "completed" }),
      runStateFrame(25, 4, "completed")
    ]
  ]);

  // Turn 1
  await page.goto("/");
  await expect(page.getByTestId("storage-mode-notice")).toHaveCount(0);
  await page.getByPlaceholder(CHAT_INPUT).fill("上海有什么机厅？");
  await page.getByRole("button", { name: "发送" }).click();
  await waitForHandOver(page);
  await expect(finalReply(page)).toContainText("上海推荐去 Arcade One。");
  await expect(page.locator('[data-kind="error"]')).toHaveCount(0);

  expect(dispatches).toHaveLength(1);
  expect(dispatches[0].session_snapshot).toBeUndefined();
  expect(dispatches[0].base_revision).toBe(0);
  expect(ackedRuns).toContain("r_client_1");

  // Turn 2: submits Turn 1 snapshot from IndexedDB.
  await page.getByPlaceholder(CHAT_INPUT).fill("离地铁近吗？");
  await page.getByRole("button", { name: "发送" }).click();
  await waitForHandOver(page);
  await expect(finalReply(page).last()).toContainText("Arcade One 离南京东路站步行 5 分钟。");

  expect(dispatches).toHaveLength(2);
  expect(dispatches[1].base_revision).toBe(1);
  expect(dispatches[1].session_snapshot?.session_id).toBe(dispatches[0].session_id);
  expect((dispatches[1].session_snapshot?.turns as unknown[])?.length).toBe(2);

  // Verify IndexedDB contents.
  const idb = await readIdbSnapshot(page);
  expect(idb.summaries).toHaveLength(1);
  expect(idb.sessions).toHaveLength(1);
  expect(idb.pending).toHaveLength(0);
  expect(serverListRequests).toBe(0);

  // Pin locally in IndexedDB, reload page, verify persistence without server list calls.
  await page.getByRole("button", { name: "会话操作：上海有什么机厅？", exact: true }).click();
  await page.getByRole("menuitem", { name: "置顶", exact: true }).click();
  await expect(page.getByTestId("session-row").first()).toHaveAttribute("data-pinned", "true");

  await page.reload();
  await expect(page.getByTestId("session-row")).toHaveCount(1);
  await expect(page.getByTestId("session-row").first()).toHaveAttribute("data-pinned", "true");
  await expect(finalReply(page)).toHaveCount(2);
  await expect(finalReply(page).last()).toContainText("Arcade One 离南京东路站步行 5 分钟。");
  expect(serverListRequests).toBe(0);

  // Export Markdown directly from IndexedDB via sidebar "..." menu.
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "会话操作：上海有什么机厅？", exact: true }).click();
  await page.getByRole("menuitem", { name: "导出 Markdown", exact: true }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe(`arcadegent-session-${dispatches[0].session_id}.md`);
  const downloadPath = await download.path();
  expect(downloadPath).toBeTruthy();
  const markdown = await fs.readFile(downloadPath!, "utf-8");
  expect(markdown).toContain("# 上海有什么机厅？");
  expect(markdown).toContain("- LLM calls: 4");
  expect(markdown).toContain("- Tokens: 9,200 total (8,000 input / 1,200 output / 500 reasoning)");
  expect(markdown).toContain("- Cache hit rate: 75.0% (6,000 / 8,000 cached input tokens)");
  expect(markdown).toContain("## User");
  expect(markdown).toContain("上海有什么机厅？");
  expect(markdown).toContain("## Assistant");
  expect(markdown).toContain("Arcade One 离南京东路站步行 5 分钟。");
  expect(markdown).toContain("Tool `db_query_tool` — completed (agent: search_worker)");
  expect(markdown).not.toContain("cmp_hidden");
});

test("client 模式：刷新时若检查点已过期则保留原快照并提示中断重发", async ({ page }) => {
  await installApiMocks(page);
  await installChatApiMocks(page, { sessionStorage: "client" });

  await page.route("**/api/chat/sessions/*/runs/*/checkpoint", async (route) => {
    await route.fulfill({ status: 404, json: { detail: "checkpoint expired" } });
  });

  await page.goto("/");
  // Seed an existing session with 2 prior turns + an unresolved pending run in IndexedDB.
  await page.evaluate(async () => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open("arcadegent_sessions_v1", 1);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    const tx = db.transaction(["summaries", "sessions", "pending"], "readwrite");
    tx.objectStore("summaries").put({
      session_id: "s_recover_exp",
      title: "历史对话",
      preview: "第一轮回复",
      intent: "search",
      status: "running",
      turn_count: 2,
      artifact_shops: [],
      created_at: "2026-12-25T10:00:00Z",
      updated_at: "2026-12-25T10:00:05Z",
      pinned_at: null,
      revision: 1
    });
    tx.objectStore("sessions").put({
      session_id: "s_recover_exp",
      revision: 1,
      state: {
        session_id: "s_recover_exp",
        client_id: null,
        turn_index: 1,
        active_subagent: "main_agent",
        intent: "search",
        status: "completed",
        last_error: null,
        turns: [
          { role: "user", content: "历史问题", created_at: "2026-12-25T10:00:00Z" },
          { role: "assistant", content: "第一轮回复", created_at: "2026-12-25T10:00:05Z" }
        ],
        working_memory: { artifacts: {}, worker_runs: [] },
        created_at: "2026-12-25T10:00:00Z",
        updated_at: "2026-12-25T10:00:05Z"
      },
      detail: {
        session_id: "s_recover_exp",
        intent: "search",
        active_subagent: "main_agent",
        status: "completed",
        current_run: null,
        last_error: null,
        reply: "第一轮回复",
        shops: [],
        route: null,
        client_location: null,
        destination: null,
        view_payload: null,
        reasoning_effort: "medium",
        turn_count: 2,
        created_at: "2026-12-25T10:00:00Z",
        updated_at: "2026-12-25T10:00:05Z",
        turns: [
          { role: "user", content: "历史问题", created_at: "2026-12-25T10:00:00Z" },
          { role: "assistant", content: "第一轮回复", created_at: "2026-12-25T10:00:05Z" }
        ]
      },
      updated_at: "2026-12-25T10:00:05Z"
    });
    tx.objectStore("pending").put({
      session_id: "s_recover_exp",
      run_id: "r_expired_1",
      base_revision: 1,
      started_at: "2026-12-25T10:01:00Z"
    });
    await new Promise<void>((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
    db.close();
  });

  await page.reload();
  await expect(finalReply(page)).toContainText("第一轮回复");
  await expect(page.locator('[data-kind="error"]')).toContainText("重新发送");
  const idb = await readIdbSnapshot(page);
  expect(idb.pending).toHaveLength(0);
});

test("remote 模式：通过侧边栏更多选项导出 Markdown", async ({ page }) => {
  await installApiMocks(page);
  await installChatApiMocks(page, { sessionStorage: "memory", sessionVisible: true });

  let exportRequestedUrl = "";
  await page.route("**/api/chat/sessions/*/export**", async (route) => {
    exportRequestedUrl = route.request().url();
    await route.fulfill({
      status: 200,
      headers: {
        "Content-Type": "text/markdown; charset=utf-8",
        "Content-Disposition": 'attachment; filename="arcadegent-session-s_e2e.md"'
      },
      body: "# 给我一条到 Arcade One 的路线\n\n## User\n\n给我一条到 Arcade One 的路线\n"
    });
  });

  await page.goto("/");
  await expect(page.getByTestId("session-row")).toHaveCount(1);
  // Non-local storage shows a one-time first-visit notice outside the chat feed.
  await expect(page.getByTestId("storage-mode-notice")).toBeVisible();
  await expect(page.locator('[data-kind="error"]')).toHaveCount(0);

  const downloadPromise = page.waitForEvent("download");
  await page
    .getByRole("button", { name: "会话操作：给我一条到 Arcade One 的路线", exact: true })
    .click();
  await page.getByRole("menuitem", { name: "导出 Markdown", exact: true }).click();
  const download = await downloadPromise;

  expect(exportRequestedUrl).toContain("/api/chat/sessions/s_e2e/export?format=markdown");
  expect(download.suggestedFilename()).toBe("arcadegent-session-s_e2e.md");
  const downloadPath = await download.path();
  const content = await fs.readFile(downloadPath!, "utf-8");
  expect(content).toContain("# 给我一条到 Arcade One 的路线");

  // Reloading should not repeat the first-visit non-local storage notice.
  await page.reload();
  await expect(page.getByTestId("session-row")).toHaveCount(1);
  await expect(page.getByTestId("storage-mode-notice")).toHaveCount(0);
});

test("能力探测失败时会重试，全部失败则明确提示而不静默切到 memory 模式", async ({ page }) => {
  await installApiMocks(page);
  let capabilityCalls = 0;
  let serverListCalls = 0;

  await page.route("**/api/capabilities", async (route) => {
    capabilityCalls += 1;
    await route.fulfill({ status: 503, json: { detail: "unavailable" } });
  });
  await page.route("**/api/chat/sessions**", async (route) => {
    serverListCalls += 1;
    await route.fulfill({ json: [] });
  });

  await page.goto("/");
  await expect(page.locator('[data-kind="error"]')).toContainText("无法确认服务端会话存储模式");
  expect(capabilityCalls).toBeGreaterThanOrEqual(3);
  expect(serverListCalls).toBe(0);
});

test("client 模式：旧版本检查点不会覆盖 IndexedDB 中的新版本或清除新 pending run", async ({ page }) => {
  await installApiMocks(page);
  await installChatApiMocks(page, { sessionStorage: "client" });

  // Return a stale revision=1 checkpoint when recovering r_stale_1.
  await page.route("**/api/chat/sessions/s_race/runs/r_stale_1/checkpoint", async (route) => {
    if (route.request().method() === "DELETE") {
      await route.fulfill({ status: 204 });
      return;
    }
    await route.fulfill({
      json: {
        session_id: "s_race",
        run_id: "r_stale_1",
        revision: 1,
        state: {
          session_id: "s_race",
          client_id: null,
          turn_index: 1,
          active_subagent: "main_agent",
          intent: "search",
          status: "completed",
          last_error: null,
          turns: [
            { role: "user", content: "旧问题", created_at: "2026-12-25T10:00:00Z" },
            { role: "assistant", content: "旧回复（不应覆盖）", created_at: "2026-12-25T10:00:05Z" }
          ],
          working_memory: { artifacts: {}, worker_runs: [] },
          created_at: "2026-12-25T10:00:00Z",
          updated_at: "2026-12-25T10:00:05Z"
        },
        detail: {
          session_id: "s_race",
          intent: "search",
          active_subagent: "main_agent",
          status: "completed",
          current_run: { run_id: "r_stale_1", status: "completed" },
          last_error: null,
          reply: "旧回复（不应覆盖）",
          shops: [],
          route: null,
          client_location: null,
          destination: null,
          view_payload: null,
          reasoning_effort: "medium",
          turn_count: 2,
          created_at: "2026-12-25T10:00:00Z",
          updated_at: "2026-12-25T10:00:05Z",
          turns: [
            { role: "user", content: "旧问题", created_at: "2026-12-25T10:00:00Z" },
            { role: "assistant", content: "旧回复（不应覆盖）", created_at: "2026-12-25T10:00:05Z" }
          ]
        },
        summary: {
          session_id: "s_race",
          title: "旧问题",
          preview: "旧回复（不应覆盖）",
          intent: "search",
          status: "completed",
          turn_count: 2,
          artifact_shops: [],
          created_at: "2026-12-25T10:00:00Z",
          updated_at: "2026-12-25T10:00:05Z",
          pinned_at: null
        }
      }
    });
  });

  await page.goto("/");
  await page.evaluate(async () => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open("arcadegent_sessions_v1", 1);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    const tx = db.transaction(["summaries", "sessions", "pending"], "readwrite");
    tx.objectStore("summaries").put({
      session_id: "s_race",
      title: "新版本会话",
      preview: "最新回复 rev2",
      intent: "search",
      status: "completed",
      turn_count: 2,
      artifact_shops: [],
      created_at: "2026-12-25T10:00:00Z",
      updated_at: "2026-12-25T10:02:00Z",
      pinned_at: null,
      revision: 2
    });
    tx.objectStore("sessions").put({
      session_id: "s_race",
      revision: 2,
      state: {
        session_id: "s_race",
        client_id: null,
        turn_index: 2,
        active_subagent: "main_agent",
        intent: "search",
        status: "completed",
        last_error: null,
        turns: [
          { role: "user", content: "新问题", created_at: "2026-12-25T10:01:00Z" },
          { role: "assistant", content: "最新回复 rev2", created_at: "2026-12-25T10:02:00Z" }
        ],
        working_memory: { artifacts: {}, worker_runs: [] },
        created_at: "2026-12-25T10:00:00Z",
        updated_at: "2026-12-25T10:02:00Z"
      },
      detail: {
        session_id: "s_race",
        intent: "search",
        active_subagent: "main_agent",
        status: "completed",
        current_run: { run_id: "r_newer_2", status: "completed" },
        last_error: null,
        reply: "最新回复 rev2",
        shops: [],
        route: null,
        client_location: null,
        destination: null,
        view_payload: null,
        reasoning_effort: "medium",
        turn_count: 2,
        created_at: "2026-12-25T10:00:00Z",
        updated_at: "2026-12-25T10:02:00Z",
        turns: [
          { role: "user", content: "新问题", created_at: "2026-12-25T10:01:00Z" },
          { role: "assistant", content: "最新回复 rev2", created_at: "2026-12-25T10:02:00Z" }
        ]
      },
      updated_at: "2026-12-25T10:02:00Z"
    });
    // Pending points to the stale run to trigger recovery, which must not overwrite rev2.
    tx.objectStore("pending").put({
      session_id: "s_race",
      run_id: "r_stale_1",
      base_revision: 0,
      started_at: "2026-12-25T10:00:00Z"
    });
    await new Promise<void>((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
    db.close();
  });

  await page.reload();
  await expect(finalReply(page)).toContainText("最新回复 rev2");
  await expect(finalReply(page)).not.toContainText("旧回复");
  const idb = await readIdbSnapshot(page);
  expect((idb.sessions[0] as { revision: number }).revision).toBe(2);
  expect(idb.pending).toHaveLength(0);
});

test("client 模式：用户上传图片刷新后从 IndexedDB 本地 data URL 还原且不请求 /images 接口", async ({ page }) => {
  const TINY_PNG_DATA_URL =
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
  let imageEndpointCalls = 0;

  await installApiMocks(page);
  await installChatApiMocks(page, { sessionStorage: "client" });
  await page.route("**/api/chat/sessions/*/images/*", async (route) => {
    imageEndpointCalls += 1;
    await route.fulfill({ status: 404, json: { detail: "not found" } });
  });

  await page.goto("/");
  await page.evaluate(async (dataUrl) => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open("arcadegent_sessions_v1", 1);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    const tx = db.transaction(["summaries", "sessions"], "readwrite");
    tx.objectStore("summaries").put({
      session_id: "s_img_local",
      title: "这是一份成绩图",
      preview: "已识别成绩",
      intent: "search",
      status: "completed",
      turn_count: 2,
      artifact_shops: [],
      created_at: "2026-12-25T18:05:00Z",
      updated_at: "2026-12-25T18:05:10Z",
      pinned_at: null,
      revision: 1
    });
    tx.objectStore("sessions").put({
      session_id: "s_img_local",
      revision: 1,
      state: {
        session_id: "s_img_local",
        client_id: null,
        turn_index: 1,
        active_subagent: "main_agent",
        intent: "search",
        status: "completed",
        last_error: null,
        turns: [
          {
            role: "user",
            content: "这是一份成绩图，你识别一下成绩",
            payload: {
              images: [
                {
                  id: "img_local_1",
                  url: dataUrl,
                  name: "score.png",
                  mime_type: "image/png",
                  size_bytes: 68,
                  width: 1,
                  height: 1
                }
              ]
            },
            created_at: "2026-12-25T18:05:00Z"
          },
          {
            role: "assistant",
            content: "已识别成绩",
            created_at: "2026-12-25T18:05:10Z"
          }
        ],
        working_memory: { artifacts: {}, worker_runs: [] },
        created_at: "2026-12-25T18:05:00Z",
        updated_at: "2026-12-25T18:05:10Z"
      },
      detail: {
        session_id: "s_img_local",
        intent: "search",
        active_subagent: "main_agent",
        status: "completed",
        current_run: { run_id: "r_img_1", status: "completed" },
        last_error: null,
        reply: "已识别成绩",
        shops: [],
        route: null,
        client_location: null,
        destination: null,
        view_payload: null,
        reasoning_effort: "medium",
        turn_count: 2,
        created_at: "2026-12-25T18:05:00Z",
        updated_at: "2026-12-25T18:05:10Z",
        turns: [
          {
            role: "user",
            content: "这是一份成绩图，你识别一下成绩",
            images: [
              {
                id: "img_local_1",
                url: "/api/chat/sessions/s_img_local/images/img_local_1",
                replay_url: "/api/chat/sessions/s_img_local/images/img_local_1",
                name: "score.png",
                mime_type: "image/png",
                size_bytes: 68,
                width: 1,
                height: 1
              }
            ],
            created_at: "2026-12-25T18:05:00Z"
          },
          {
            role: "assistant",
            content: "已识别成绩",
            created_at: "2026-12-25T18:05:10Z"
          }
        ]
      },
      updated_at: "2026-12-25T18:05:10Z"
    });
    await new Promise<void>((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
    db.close();
  }, TINY_PNG_DATA_URL);

  await page.reload();
  const img = page.getByTestId("user-message-images").locator("img");
  await expect(img).toHaveCount(1);
  await expect(img).toHaveAttribute("src", /^data:image\/png;base64,/);
  await expect
    .poll(async () => img.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth > 0))
    .toBe(true);
  expect(imageEndpointCalls).toBe(0);
});

test("client 模式：存在旧服务端会话时首次进入自动迁入 IndexedDB（含图片与置顶）且后续不再重复拉取", async ({ page }) => {
  const TINY_PNG_DATA_URL =
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
  let legacyListCalls = 0;
  let legacyDetailCalls = 0;

  await installApiMocks(page);
  await page.route("**/api/capabilities", async (route) => {
    await route.fulfill({
      json: {
        session_storage: "client",
        llm_configured: true,
        amap_configured: true,
        legacy_import_available: true
      }
    });
  });
  await page.route("**/api/chat/legacy-sessions?*", async (route) => {
    legacyListCalls += 1;
    await route.fulfill({
      json: [
        {
          session_id: "s_supa_old",
          title: "旧 Supabase 成绩图",
          preview: "已识别旧成绩",
          intent: "search",
          status: "completed",
          turn_count: 2,
          artifact_shops: [],
          created_at: "2026-12-25T18:05:00Z",
          updated_at: "2026-12-25T18:05:10Z",
          pinned_at: "2026-12-25T18:06:00Z"
        }
      ]
    });
  });
  await page.route("**/api/chat/legacy-sessions/s_supa_old", async (route) => {
    legacyDetailCalls += 1;
    await route.fulfill({
      json: {
        session_id: "s_supa_old",
        run_id: "legacy_import",
        revision: 1,
        state: {
          session_id: "s_supa_old",
          client_id: null,
          turn_index: 1,
          active_subagent: "main_agent",
          intent: "search",
          status: "completed",
          last_error: null,
          turns: [
            {
              role: "user",
              content: "这是一份成绩图",
              payload: {
                images: [{ id: "img_old", url: TINY_PNG_DATA_URL, name: "old-score.png" }]
              },
              created_at: "2026-12-25T18:05:00Z"
            },
            {
              role: "assistant",
              content: "已识别旧成绩",
              created_at: "2026-12-25T18:05:10Z"
            }
          ],
          working_memory: { artifacts: {}, worker_runs: [] },
          created_at: "2026-12-25T18:05:00Z",
          updated_at: "2026-12-25T18:05:10Z"
        },
        detail: {
          session_id: "s_supa_old",
          intent: "search",
          active_subagent: "main_agent",
          status: "completed",
          current_run: null,
          last_error: null,
          reply: "已识别旧成绩",
          shops: [],
          route: null,
          client_location: null,
          destination: null,
          view_payload: null,
          reasoning_effort: "medium",
          turn_count: 2,
          created_at: "2026-12-25T18:05:00Z",
          updated_at: "2026-12-25T18:05:10Z",
          turns: [
            {
              role: "user",
              content: "这是一份成绩图",
              images: [
                {
                  id: "img_old",
                  url: "/api/chat/sessions/s_supa_old/images/img_old",
                  replay_url: "/api/chat/sessions/s_supa_old/images/img_old",
                  name: "old-score.png"
                }
              ],
              created_at: "2026-12-25T18:05:00Z"
            },
            {
              role: "assistant",
              content: "已识别旧成绩",
              created_at: "2026-12-25T18:05:10Z"
            }
          ]
        },
        summary: {
          session_id: "s_supa_old",
          title: "旧 Supabase 成绩图",
          preview: "已识别旧成绩",
          intent: "search",
          status: "completed",
          turn_count: 2,
          artifact_shops: [],
          created_at: "2026-12-25T18:05:00Z",
          updated_at: "2026-12-25T18:05:10Z",
          pinned_at: null
        }
      }
    });
  });

  await page.goto("/");
  await expect(page.getByTestId("session-row")).toHaveCount(1);
  await expect(page.getByTestId("session-row").first()).toContainText("旧 Supabase 成绩图");
  await expect(page.getByTestId("session-row").first()).toHaveAttribute("data-pinned", "true");
  const img = page.getByTestId("user-message-images").locator("img");
  await expect(img).toHaveAttribute("src", /^data:image\/png;base64,/);
  await expect
    .poll(async () => img.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth > 0))
    .toBe(true);
  expect(legacyListCalls).toBe(1);
  expect(legacyDetailCalls).toBe(1);

  // Subsequent reload reads purely from IndexedDB without hitting legacy endpoints again.
  await page.reload();
  await expect(page.getByTestId("session-row")).toHaveCount(1);
  await expect(finalReply(page)).toContainText("已识别旧成绩");
  expect(legacyListCalls).toBe(1);
  expect(legacyDetailCalls).toBe(1);
});

test("client 模式：服务端发版更换密钥导致 Cookie 失效后，不丢历史且自动换证续聊", async ({ page }) => {
  let cookieVersion = 1;
  let browserCookieVersion = 0;
  let identityCalls = 0;
  let rejected401Count = 0;
  let runCounter = 0;
  const dispatches: RecordedDispatch[] = [];
  const checkpoints = new Map<string, Record<string, unknown>>();

  await installApiMocks(page);
  await installChatApiMocks(page, { sessionStorage: "client" });

  await page.route("**/api/chat/identity", async (route) => {
    identityCalls += 1;
    browserCookieVersion = cookieVersion;
    await route.fulfill({ json: { authenticated: true } });
  });

  await page.route("**/api/chat/sessions", async (route) => {
    if (route.request().method() !== "POST") {
      await route.continue();
      return;
    }
    if (browserCookieVersion !== cookieVersion) {
      rejected401Count += 1;
      await route.fulfill({ status: 401, json: { detail: "invalid cookie after deploy" } });
      return;
    }
    const body = route.request().postDataJSON() as RecordedDispatch;
    dispatches.push(body);
    runCounter += 1;
    const runId = `r_rot_${runCounter}`;
    const sessionId = body.session_id || "s_rot_e2e";
    const revision = (body.base_revision ?? 0) + 1;
    const priorTurns = Array.isArray(body.session_snapshot?.turns)
      ? (body.session_snapshot?.turns as Array<Record<string, unknown>>)
      : [];
    const replyText = runCounter === 1 ? "发版前保存的回复" : "发版换密钥后继续的回复";
    const nextTurns = [
      ...priorTurns,
      { role: "user", content: body.message ?? "", created_at: `2026-12-25T10:0${runCounter}:00Z` },
      { role: "assistant", content: replyText, created_at: `2026-12-25T10:0${runCounter}:05Z` }
    ];
    checkpoints.set(`${sessionId}:${runId}`, {
      session_id: sessionId,
      run_id: runId,
      revision,
      state: {
        session_id: sessionId,
        client_id: null,
        turn_index: runCounter,
        active_subagent: "main_agent",
        intent: "search",
        status: "completed",
        last_error: null,
        turns: nextTurns,
        working_memory: { artifacts: {}, worker_runs: [], reply: replyText },
        created_at: "2026-12-25T10:01:00Z",
        updated_at: `2026-12-25T10:0${runCounter}:05Z`
      },
      detail: {
        session_id: sessionId,
        intent: "search",
        active_subagent: "main_agent",
        status: "completed",
        current_run: { run_id: runId, status: "completed" },
        last_error: null,
        reply: replyText,
        shops: [],
        route: null,
        client_location: null,
        destination: null,
        view_payload: null,
        reasoning_effort: "medium",
        turn_count: nextTurns.length,
        created_at: "2026-12-25T10:01:00Z",
        updated_at: `2026-12-25T10:0${runCounter}:05Z`,
        turns: nextTurns
      },
      summary: {
        session_id: sessionId,
        title: "发版前的问题",
        preview: replyText,
        intent: "search",
        status: "completed",
        turn_count: nextTurns.length,
        artifact_shops: [],
        created_at: "2026-12-25T10:01:00Z",
        updated_at: `2026-12-25T10:0${runCounter}:05Z`,
        pinned_at: null
      }
    });
    await route.fulfill({ status: 202, json: { session_id: sessionId, run_id: runId, status: "running" } });
  });

  await page.route("**/api/chat/sessions/*/runs/*/checkpoint", async (route) => {
    if (browserCookieVersion !== cookieVersion) {
      await route.fulfill({ status: 401, json: { detail: "invalid cookie" } });
      return;
    }
    const parts = new URL(route.request().url()).pathname.split("/");
    const key = `${parts[parts.length - 4]}:${parts[parts.length - 2]}`;
    if (route.request().method() === "DELETE") {
      checkpoints.delete(key);
      await route.fulfill({ status: 204 });
      return;
    }
    const payload = checkpoints.get(key);
    await route.fulfill(payload ? { json: payload } : { status: 404, json: { detail: "expired" } });
  });

  await installStreamMock(page, [
    [
      eventFrame(5, 1, "session.started", { active_subagent: "main_agent" }),
      eventFrame(15, 2, "assistant.completed", { reply: "发版前保存的回复", active_subagent: "main_agent" }),
      eventFrame(20, 3, "session.checkpoint_ready", { revision: 1, status: "completed" }),
      runStateFrame(25, 4, "completed")
    ],
    [
      eventFrame(5, 1, "session.started", { active_subagent: "main_agent" }),
      eventFrame(15, 2, "assistant.completed", { reply: "发版换密钥后继续的回复", active_subagent: "main_agent" }),
      eventFrame(20, 3, "session.checkpoint_ready", { revision: 2, status: "completed" }),
      runStateFrame(25, 4, "completed")
    ]
  ]);

  // Turn 1 before deploy.
  await page.goto("/");
  await page.getByPlaceholder(CHAT_INPUT).fill("发版前的问题");
  await page.getByRole("button", { name: "发送" }).click();
  await waitForHandOver(page);
  await expect(finalReply(page)).toContainText("发版前保存的回复");
  expect(identityCalls).toBe(1);

  // Simulate server redeploy + rotated SESSION_TOKEN_SECRET + wiped server memory/TTL.
  cookieVersion = 2;
  checkpoints.clear();

  // Even WITHOUT reloading the tab, sending Turn 2 gets 401 -> auto re-mints cookie -> succeeds with full Turn 1 snapshot.
  await page.getByPlaceholder(CHAT_INPUT).fill("发版后继续追问");
  await page.getByRole("button", { name: "发送" }).click();
  await waitForHandOver(page);
  await expect(finalReply(page).last()).toContainText("发版换密钥后继续的回复");

  expect(rejected401Count).toBe(1);
  expect(identityCalls).toBe(2);
  expect(dispatches).toHaveLength(2);
  expect(dispatches[1].base_revision).toBe(1);
  expect((dispatches[1].session_snapshot?.turns as unknown[])?.length).toBe(2);

  // Reloading after deploy preserves both turns locally in IndexedDB.
  await page.reload();
  await expect(finalReply(page)).toHaveCount(2);
  await expect(finalReply(page).first()).toContainText("发版前保存的回复");
  await expect(finalReply(page).last()).toContainText("发版换密钥后继续的回复");
});
