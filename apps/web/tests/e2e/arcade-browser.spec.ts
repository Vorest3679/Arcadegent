import { expect, test } from "@playwright/test";
import {
  CHAT_SHOPS,
  DEFAULT_REPLY,
  eventFrame,
  installAmapMock,
  installApiMocks,
  installChatApiMocks,
  installStreamMock,
  openMapPanel,
  runStateFrame,
  sendChat
} from "./test-support";

test("ArcadeBrowser keeps /arcades filter-only and navigates to /arcade/:id for map and detail", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page);

  await page.goto("/arcades");

  const firstRow = page.getByTestId("arcade-list-item-101");
  await expect(firstRow).toBeVisible();
  await expect(firstRow).toHaveAttribute("href", "/arcade/101");
  const titleImg = firstRow.getByTestId("arcade-title-icon").locator("img");
  await expect(titleImg).toHaveAttribute("alt", "maimai DX");
  await expect(titleImg).toHaveAttribute("src", "/icons/titles/maimai-dx.webp");
  await expect(titleImg).toHaveAttribute("loading", "lazy");
  await expect(firstRow.getByTestId("arcade-title-fallback-chip")).toContainText("炸弹少女");
  await expect(page.getByTestId("arcade-map-canvas")).toHaveCount(0);
  await expect(page.getByTestId("browser-detail-title")).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => (window as any).__ARCADEGENT_AMAP_LOADS__)).toBe(0);

  await page.getByTestId("arcade-list-item-101").click();
  await expect(page).toHaveURL(/\/arcade\/101$/);
  await expect(page.getByTestId("arcade-map-canvas")).toBeVisible();
  await expect(page.getByTestId("map-marker-101")).toBeVisible();
  await expect(page.getByTestId("map-marker-103")).toHaveCount(0);
  await expect(page.getByTestId("map-marker-102")).toHaveCount(0);
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade One");
  await expect(page.getByTestId("app-topbar").getByRole("heading", { name: "Arcade One" })).toBeVisible();
  await expect(page.getByText(/地图坐标：/)).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => (window as any).__ARCADEGENT_AMAP_LOADS__)).toBeGreaterThan(0);

  const viewHref = await page.getByTestId("map-action-view").getAttribute("href");
  const navHref = await page.getByTestId("map-action-navigate").getAttribute("href");
  expect(viewHref).toContain("position=121.475%2C31.228");
  expect(viewHref).toContain("src=arcadegent_e2e");
  expect(navHref).toContain("to=121.475%2C31.228%2CArcade+One");
  expect(navHref).toContain("from=121.4065%2C31.206%2C");
  expect(navHref).toContain("callnative=0");

  await page.getByTestId("arcade-detail-back").click();
  await expect(page).toHaveURL(/\/arcades$/);
  await expect(page.getByTestId("arcade-list-item-102")).toBeVisible();

  await page.getByTestId("arcade-list-item-102").click();
  await expect(page).toHaveURL(/\/arcade\/102$/);
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade No Geo");
  await expect(page.getByText(/该机厅暂时没有精确地图坐标/)).toBeVisible();
  await expect(page.getByTestId("map-action-view")).toHaveCount(0);
  await expect(page.getByText("暂无地图定位")).toBeVisible();
});

test("ArcadeBrowser submits filters, paginates results, and preserves state after visiting detail", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page, { totalPages: 2 });

  await page.goto("/arcades");
  await expect(page.getByTestId("arcade-list-item-101")).toBeVisible();

  await page.getByLabel("机厅名称").fill("Arcade One");
  await page.getByLabel("省份").selectOption("310000000000");
  await expect(page.getByLabel("城市")).toBeEnabled();
  await page.getByLabel("城市").selectOption("310100000000");
  await expect(page.getByLabel("区县")).toBeEnabled();
  await page.getByLabel("区县").selectOption("310101000000");
  await page.getByLabel("排序字段").selectOption("title_quantity");
  await page.getByTestId("arcade-title-filter").selectOption({ label: "maimai DX" });

  const searchRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades"
      && url.searchParams.get("shop_name") === "Arcade One"
      && url.searchParams.get("province_code") === "310000000000"
      && url.searchParams.get("city_code") === "310100000000"
      && url.searchParams.get("county_code") === "310101000000"
      && url.searchParams.get("sort_by") === "title_quantity"
      && url.searchParams.get("sort_title_name") === "maimai DX";
  });
  await page.getByRole("button", { name: "检索", exact: true }).click();
  await searchRequest;

  await expect(page.getByText("1-20 / 21")).toBeVisible();
  await page.getByRole("button", { name: "下一页" }).click();
  await expect(page.getByText("21-21 / 21")).toBeVisible();
  await expect(page.getByTestId("arcade-list-item-103")).toBeVisible();

  // Visiting a detail page and going back keeps the filter inputs and page 2 results.
  await page.getByTestId("arcade-list-item-103").click();
  await expect(page).toHaveURL(/\/arcade\/103$/);
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade Three");
  await page.goBack();
  await expect(page).toHaveURL(/\/arcades$/);
  await expect(page.getByLabel("机厅名称")).toHaveValue("Arcade One");
  await expect(page.getByText("21-21 / 21")).toBeVisible();
  await expect(page.getByTestId("arcade-list-item-103")).toBeVisible();
});

test("ArcadeDetailPage supports direct URL load, sanitized comment HTML, and error states", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page);

  await page.goto("/arcade/101");

  await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade One");
  await expect(page.getByText("First detail", { exact: false })).toBeVisible();
  const commentCard = page.getByTestId("arcade-detail-comment");
  await expect(commentCard).toContainText("玩家交流群");
  const commentLink = commentCard.getByRole("link", { name: "玩家交流群" });
  await expect(commentLink).toHaveAttribute("href", /qm\.qq\.com/);
  await expect(commentLink).toHaveAttribute("target", "_blank");
  await expect(commentLink).toHaveAttribute("rel", /noopener noreferrer/);
  await expect(commentCard.locator("script, img")).toHaveCount(0);
  expect(await page.evaluate(() => (window as any).__ARCADE_COMMENT_PWNED__)).toBeUndefined();
  const commentFitsViewport = await commentCard.evaluate((el) => {
    const rect = el.getBoundingClientRect();
    return rect.left >= 0 && rect.right <= window.innerWidth;
  });
  expect(commentFitsViewport).toBe(true);
  const commentDoesNotOverflow = await commentCard.evaluate((el) => el.scrollWidth <= el.clientWidth + 1);
  expect(commentDoesNotOverflow).toBe(true);
  await expect(page.getByRole("heading", { name: "机台信息（1）" })).toBeVisible();
  await expect(page.getByTestId("arcade-title-list").getByTestId("arcade-title-icon").locator("img")).toHaveAttribute(
    "alt",
    "maimai DX"
  );
  await expect(page.getByTestId("arcade-title-list").getByText("maimai DX", { exact: true })).toBeVisible();
  await expect(page.getByText("数量：2", { exact: true })).toBeVisible();
  await expect(page.getByText("版本：2026", { exact: true })).toBeVisible();
  await expect(page.getByTestId("arcade-opening-hours")).toHaveText("营业时间：每天 10:00-次日02:00");

  await page.goto("/arcade/999999");
  await expect(page.getByTestId("arcade-detail-error")).toBeVisible();
  await expect(page.getByText("加载机厅详情失败")).toBeVisible();

  await page.goto("/arcade/invalid-id");
  await expect(page.getByTestId("arcade-detail-error")).toBeVisible();
  await expect(page.getByText("无效的机厅编号")).toBeVisible();
});

test("ArcadeBrowser and ArcadeDetailPage use merged ids for nearcade and bemanicn shops", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page, { withNearcadeOnlyShop: true });
  const detailPaths: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/arcades/")) {
      detailPaths.push(path);
    }
  });

  await page.goto("/arcades");
  const bemanicn = page.getByTestId("arcade-list-item-101");
  const nearcade = page.getByTestId("arcade-list-item-10000101");
  await expect(bemanicn).toBeVisible();
  await expect(nearcade).toBeVisible();

  await nearcade.click();
  await expect(page).toHaveURL(/\/arcade\/10000101$/);
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Tokyo Arcade");
  await expect(page.getByTestId("map-marker-10000101")).toBeVisible();
  await expect(page.getByTestId("map-marker-101")).toHaveCount(0);
  await expect(page.getByTestId("arcade-opening-hours")).toHaveText(
    "营业时间：周一至周五 10:00-21:00；周六至周日 09:30-23:00"
  );

  await page.getByTestId("arcade-detail-back").click();
  await expect(page).toHaveURL(/\/arcades$/);
  await bemanicn.click();
  await expect(page).toHaveURL(/\/arcade\/101$/);
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade One");

  expect(detailPaths).toEqual(["/api/arcades/10000101", "/api/arcades/101"]);
});

test("chat map panel links candidate shops to /arcade/:id", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "tool.started", { tool: "result_selection_tool", call_id: "s1", active_subagent: "search_worker" }),
    eventFrame(40, 3, "domain.arcade.results_ready", { shops: CHAT_SHOPS }),
    eventFrame(60, 4, "tool.completed", { tool: "result_selection_tool", call_id: "s1", active_subagent: "search_worker" }),
    eventFrame(2400, 5, "assistant.completed", { reply: DEFAULT_REPLY, active_subagent: "main_agent" }),
    runStateFrame(2400, 6, "completed")
  ]]);
  await installChatApiMocks(page, { detailDelayMs: 600 });

  await sendChat(page, "上海附近有什么机厅？");
  await openMapPanel(page);
  const detailLink = page.getByTestId("agent-candidate-detail-101");
  await expect(detailLink).toHaveAttribute("href", "/arcade/101");
  await detailLink.click();

  await expect(page).toHaveURL(/\/arcade\/101$/);
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade One");
});

test("sidebar switches between chat, arcades list, and arcade detail views", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page);

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Agent 对话" })).toBeVisible();

  await page.getByRole("button", { name: "机厅查找" }).click();
  await expect(page).toHaveURL(/\/arcades$/);
  await expect(page.getByTestId("app-topbar").getByRole("heading", { name: "机厅查找" })).toBeVisible();

  await page.getByTestId("arcade-list-item-101").click();
  await expect(page).toHaveURL(/\/arcade\/101$/);
  await expect(page.getByRole("button", { name: "机厅查找" })).toHaveAttribute("aria-current", "page");

  await page.getByRole("button", { name: "机厅查找" }).click();
  await expect(page).toHaveURL(/\/arcades$/);

  await page.getByRole("button", { name: "Agent 对话" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByTestId("app-topbar").getByRole("heading", { name: "Agent 对话" })).toBeVisible();
});

test("ArcadeBrowser supports recent searches, title suggestions, title rail, and removable active filters", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page);

  await page.goto("/arcades");
  await expect(page.getByTestId("arcade-list-item-101")).toBeVisible();

  // Submit a keyword search and verify it is saved into recent searches.
  const searchInput = page.getByLabel("机厅名称");
  await searchInput.fill("星际传奇");
  await page.getByRole("button", { name: "检索", exact: true }).click();
  await expect(page.getByTestId("arcade-active-filters")).toContainText("关键词：星际传奇");

  // Clearing input and focusing shows recent searches with delete and clear controls.
  await page.getByRole("button", { name: "清空搜索词" }).click();
  await searchInput.focus();
  const recentSection = page.getByTestId("arcade-recent-searches");
  await expect(recentSection).toBeVisible();
  await expect(recentSection).toContainText("星际传奇");
  await expect(page.getByTestId("arcade-search-popover")).not.toContainText("热门机种直达");

  // Typing a Chinese alias surfaces title suggestions with WebP icons.
  await searchInput.fill("舞萌");
  const popover = page.getByTestId("arcade-search-popover");
  await expect(popover).toContainText("按机种筛选");
  const titleSuggestionRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades" && url.searchParams.get("title_name") === "maimai DX";
  });
  await popover.getByRole("button", { name: "maimai DX" }).click();
  await titleSuggestionRequest;

  // Filtered title is highlighted first on matching result cards and shown as an active filter chip.
  await expect(page.getByTestId("arcade-active-filters")).toContainText("机种：maimai DX");
  await expect(
    page.getByTestId("arcade-list-item-101").locator('[data-testid="arcade-title-icon"][data-highlighted="true"]')
  ).toBeVisible();

  // Removing the title chip immediately clears the title filter.
  const clearTitleRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades" && !url.searchParams.get("title_name");
  });
  await page.getByRole("button", { name: "移除筛选：机种：maimai DX" }).click();
  await clearTitleRequest;
  await expect(page.getByTestId("arcade-active-filters")).toHaveCount(0);

  // Quick-picking from the visual title rail filters immediately.
  const railRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades" && url.searchParams.get("title_name") === "CHUNITHM";
  });
  await page.getByTestId("arcade-title-rail").getByRole("button", { name: "CHUNITHM" }).click();
  await railRequest;
  await expect(page.getByTestId("arcade-active-filters")).toContainText("机种：CHUNITHM");

  // Recent search delete works cleanly.
  await searchInput.focus();
  await page.getByRole("button", { name: "删除搜索记录：星际传奇" }).click();
  await expect(page.getByTestId("arcade-recent-searches")).toHaveCount(0);
  await expect(page.getByTestId("arcade-search-popover")).toHaveCount(0);
});

test("ArcadeBrowser mobile viewport uses bottom filter sheet with draft Reset/Apply and detail sticky bar", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await installAmapMock(page);
  await installApiMocks(page);

  await page.goto("/arcades");
  await expect(page.getByTestId("arcade-list-item-101")).toBeVisible();
  await expect(page.getByTestId("arcade-mobile-toolbar")).toBeVisible();

  // Open mobile bottom filter sheet.
  await page.getByTestId("arcade-mobile-filter-trigger").click();
  const sheet = page.getByTestId("arcade-mobile-filter-sheet");
  await expect(sheet).toBeVisible();

  // Track arcade list requests while editing draft filters: none should fire before Apply.
  let listRequestsDuringDraft = 0;
  const onRequest = (request: { url: () => string }) => {
    if (new URL(request.url()).pathname === "/api/arcades") {
      listRequestsDuringDraft += 1;
    }
  };
  page.on("request", onRequest);

  await sheet.getByLabel("省份").selectOption("310000000000");
  await expect(sheet.getByLabel("城市")).toBeEnabled();
  await sheet.getByLabel("城市").selectOption("310100000000");
  await expect(sheet.getByLabel("区县")).toBeEnabled();
  await sheet.getByLabel("区县").selectOption("310101000000");
  await sheet.getByTestId("arcade-title-filter").selectOption({ label: "maimai DX" });
  expect(listRequestsDuringDraft).toBe(0);
  page.off("request", onRequest);

  const applyRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades"
      && url.searchParams.get("province_code") === "310000000000"
      && url.searchParams.get("city_code") === "310100000000"
      && url.searchParams.get("county_code") === "310101000000"
      && url.searchParams.get("title_name") === "maimai DX";
  });
  // Verify Apply button stays fully visible inside the mobile bottom sheet viewport.
  await expect
    .poll(async () => {
      return sheet.getByTestId("arcade-mobile-filter-apply").evaluate((el) => {
        const rect = el.getBoundingClientRect();
        return rect.bottom <= window.innerHeight && rect.top >= 0;
      });
    })
    .toBe(true);
  await sheet.getByTestId("arcade-mobile-filter-apply").click();
  await applyRequest;
  await expect(sheet).toHaveCount(0);
  await expect(page.getByTestId("arcade-active-filters")).toContainText("地区：上海市 / 黄浦区");

  // Verify no horizontal overflow on mobile search page and search submit button fits in viewport.
  const searchButtonFits = await page.getByRole("button", { name: "检索", exact: true }).evaluate((el) => {
    const rect = el.getBoundingClientRect();
    return rect.left >= 0 && rect.right <= window.innerWidth;
  });
  expect(searchButtonFits).toBe(true);
  const searchNoOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
  expect(searchNoOverflow).toBe(true);

  // Visit detail page and verify mobile sticky bottom bar and zero horizontal overflow.
  await page.getByTestId("arcade-list-item-101").click();
  await expect(page).toHaveURL(/\/arcade\/101$/);
  await expect(page.getByTestId("arcade-detail-mobile-bar")).toBeVisible();
  const detailNoOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
  expect(detailNoOverflow).toBe(true);
});

test("ArcadeDetailPage Ask AI Route prefills chat input and navigates to chat view", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page);

  await page.goto("/arcade/101");
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade One");

  await page.getByTestId("arcade-detail-ask-agent").click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByTestId("app-topbar").getByRole("heading", { name: "Agent 对话" })).toBeVisible();
  await expect(page.locator("textarea")).toHaveValue(/Arcade One/);
});
