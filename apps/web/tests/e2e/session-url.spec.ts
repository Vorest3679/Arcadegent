import { expect, test, type Page } from "@playwright/test";
import {
  installApiMocks,
  installChatApiMocks,
  installStreamMock,
  sendChat
} from "./test-support";

const SESSIONS = [
  {
    session_id: "s_a",
    title: "会话 A",
    preview: "第一个会话",
    intent: "search",
    status: "completed",
    turn_count: 2,
    created_at: "2026-04-15T00:00:00Z",
    updated_at: "2026-04-15T00:00:40Z"
  },
  {
    session_id: "s_b",
    title: "会话 B",
    preview: "第二个会话",
    intent: "search",
    status: "completed",
    turn_count: 2,
    created_at: "2026-04-15T00:00:00Z",
    updated_at: "2026-04-15T00:00:30Z"
  }
];

function detailFor(sessionId: string) {
  return {
    session_id: sessionId,
    intent: "search",
    active_subagent: "main_agent",
    status: "completed",
    current_run: null,
    last_error: null,
    reply: `回复：${sessionId}`,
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
      { role: "assistant", content: `回复：${sessionId}`, created_at: "2026-04-15T00:00:10Z" }
    ]
  };
}

async function installSessionUrlMocks(page: Page) {
  await page.route("**/api/chat/sessions?**", async (route) => {
    await route.fulfill({ json: SESSIONS });
  });
  await page.route("**/api/chat/sessions/*", async (route) => {
    const sessionId = new URL(route.request().url()).pathname.split("/").pop() ?? "";
    await route.fulfill({ json: detailFor(sessionId) });
  });
}

test("a direct /session link opens the named session", async ({ page }) => {
  await installApiMocks(page);
  await installSessionUrlMocks(page);

  // s_old is not in the recent list: the URL still names the session to open.
  await page.goto("/session?session_id=s_old");

  await expect(page).toHaveURL(/\/session\?session_id=s_old$/);
  await expect(page.getByText("回复：s_old")).toBeVisible();
  await expect(page.getByTestId("session-row")).toHaveCount(SESSIONS.length);

  // Leaving and returning through the sidebar keeps the selected session in the URL.
  await page.getByRole("button", { name: "机厅查找", exact: true }).click();
  await expect(page).toHaveURL(/\/arcades$/);
  await page.getByRole("button", { name: "Agent 对话" }).click();
  await expect(page).toHaveURL(/\/session\?session_id=s_old$/);
  await expect(page.getByText("回复：s_old")).toBeVisible();
});

test("a direct link survives an empty recent list", async ({ page }) => {
  await installApiMocks(page);
  await page.route("**/api/chat/sessions?**", async (route) => {
    await route.fulfill({ json: [] });
  });
  await page.route("**/api/chat/sessions/s_a*", async (route) => {
    await route.fulfill({ json: detailFor("s_a") });
  });

  await page.goto("/session?session_id=s_a");

  await expect(page).toHaveURL(/\/session\?session_id=s_a$/);
  await expect(page.getByText("回复：s_a")).toBeVisible();
});

test("selecting a session writes the URL and browser back restores it", async ({ page }) => {
  await installApiMocks(page);
  await installSessionUrlMocks(page);

  await page.goto("/");
  await expect(page).toHaveURL(/\/session\?session_id=s_a$/);
  await expect(page.getByText("回复：s_a")).toBeVisible();

  await page.getByTestId("session-row").filter({ hasText: "会话 B" }).locator("button").first().click();
  await expect(page).toHaveURL(/\/session\?session_id=s_b$/);
  await expect(page.getByTestId("app-topbar")).toContainText("会话 B");
  await expect(page.getByText("回复：s_b")).toBeVisible();

  await page.getByRole("button", { name: "新建会话" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByText("今天想查哪家机厅？")).toBeVisible();

  await page.goBack();
  await expect(page).toHaveURL(/\/session\?session_id=s_b$/);
  await expect(page.getByTestId("app-topbar")).toContainText("会话 B");
  await expect(page.getByText("回复：s_b")).toBeVisible();

  await page.goForward();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByText("今天想查哪家机厅？")).toBeVisible();
});

test("Ask AI from an arcade detail starts a clean session", async ({ page }) => {
  await installApiMocks(page);
  await installSessionUrlMocks(page);

  await page.goto("/arcade/101");
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade One");
  // The recent session was restored in the background while the detail is open.
  await expect(page.getByTestId("session-row")).toHaveCount(SESSIONS.length);

  await page.getByTestId("arcade-detail-ask-agent").click();

  await expect(page).toHaveURL(/\/$/);
  await expect(page.locator("textarea")).toHaveValue(/Arcade One/);
  await expect(page.getByText("今天想查哪家机厅？")).toBeVisible();
  await expect(page.getByText("回复：s_a")).toHaveCount(0);
});

test("the first message names the new session in the URL", async ({ page }) => {
  await installStreamMock(page);
  await installChatApiMocks(page);

  await sendChat(page);

  await expect(page).toHaveURL(/\/session\?session_id=s_e2e$/);
});
