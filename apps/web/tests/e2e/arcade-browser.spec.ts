import { expect, test, type Locator, type Page } from "@playwright/test";
import {
  CHAT_SHOPS,
  DEFAULT_REPLY,
  DETAILS,
  eventFrame,
  installAmapMock,
  installApiMocks,
  installChatApiMocks,
  installStreamMock,
  openMapPanel,
  runStateFrame,
  sendChat
} from "./test-support";

async function pickCustomSelect(page: Page, trigger: Locator, optionLabel: string | RegExp) {
  await trigger.click();
  const option =
    typeof optionLabel === "string"
      ? page.getByRole("option", { name: optionLabel, exact: true })
      : page.getByRole("option", { name: optionLabel });
  await expect(option).toBeVisible();
  await option.click();
}

test("ArcadeBrowser keeps /arcades filter-only and navigates to /arcade/:id for map and detail", async ({ page }) => {
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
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

  // The share action and back entry live in the top bar; the old detail header strip is gone.
  const topbar = page.getByTestId("app-topbar");
  const topbarShare = topbar.getByTestId("arcade-detail-copy-link");
  const topbarBack = topbar.getByTestId("arcade-detail-back");
  await expect(topbarShare).toBeVisible();
  await expect(topbarBack).toBeVisible();
  await topbarShare.click();
  await expect(topbarShare).toContainText("已复制链接");
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(page.url());

  await topbarBack.click();
  await expect(page).toHaveURL(/\/arcades$/);
  await expect(topbarShare).toHaveCount(0);
  await expect(topbarBack).toHaveCount(0);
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
  await pickCustomSelect(page, page.getByLabel("省份"), "上海市");
  await expect(page.getByLabel("城市")).toBeEnabled();
  await pickCustomSelect(page, page.getByLabel("城市"), "上海市");
  await expect(page.getByLabel("区县")).toBeEnabled();
  await pickCustomSelect(page, page.getByLabel("区县"), "黄浦区");

  // With "全部游戏种类" selected, the title-quantity sort is hidden.
  await page.getByLabel("排序字段").click();
  await expect(page.getByRole("option", { name: /指定游戏种类/ })).toHaveCount(0);
  await page.keyboard.press("Escape");

  await pickCustomSelect(page, page.getByTestId("arcade-title-filter"), "maimai DX");
  await pickCustomSelect(page, page.getByLabel("排序字段"), "maimai DX机台数");
  await expect(page.getByTestId("arcade-result-summary")).toContainText("maimai DX机台数 · 降序");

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
  // Hero no longer duplicates the copy-address action; desktop keeps the count summary.
  await expect(page.getByTestId("arcade-detail-copy-address")).toHaveCount(0);
  await expect(page.getByTestId("arcade-detail-hero-count")).toBeVisible();

  // Desktop keeps the map in the right column, level with the machine list.
  const mapHeadingBox = await page.getByRole("heading", { name: "位置地图" }).boundingBox();
  const machinesHeadingBox = await page.getByRole("heading", { name: "机台信息（1）" }).boundingBox();
  expect(mapHeadingBox?.x ?? 0).toBeGreaterThan(machinesHeadingBox?.x ?? 0);
  expect(Math.abs((mapHeadingBox?.y ?? 0) - (machinesHeadingBox?.y ?? 0))).toBeLessThanOrEqual(8);

  await page.goto("/arcade/999999");
  await expect(page.getByTestId("arcade-detail-error")).toBeVisible();
  await expect(page.getByText("加载机厅详情失败")).toBeVisible();
  await expect(page.getByTestId("arcade-detail-error")).toContainText("请求的资源不存在或已被删除。");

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
  await expect(nearcade).not.toContainText("Nearcade");
  await expect(bemanicn).not.toContainText("BEMANICN");

  await nearcade.click();
  await expect(page).toHaveURL(/\/arcade\/10000101$/);
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Tokyo Arcade");
  await expect(page.getByTestId("map-marker-10000101")).toBeVisible();
  await expect(page.getByTestId("map-marker-101")).toHaveCount(0);
  await expect(page.getByTestId("arcade-opening-hours")).toHaveText(
    "营业时间：周一至周五 10:00-21:00；周六至周日 09:30-23:00"
  );

  await page.getByTestId("app-topbar").getByTestId("arcade-detail-back").click();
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

  await page.getByRole("button", { name: "机厅查找", exact: true }).click();
  await expect(page).toHaveURL(/\/arcades$/);
  await expect(page.getByTestId("app-topbar").getByRole("heading", { name: "机厅查找" })).toBeVisible();

  await page.getByTestId("arcade-list-item-101").click();
  await expect(page).toHaveURL(/\/arcade\/101$/);
  await expect(page.getByRole("button", { name: "机厅查找", exact: true })).toHaveAttribute("aria-current", "page");

  await page.getByRole("button", { name: "机厅查找", exact: true }).click();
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
  await expect(page.getByTestId("arcade-search-popover")).not.toContainText("热门游戏种类直达");

  // Typing a Chinese alias surfaces title suggestions with WebP icons.
  await searchInput.fill("舞萌");
  const popover = page.getByTestId("arcade-search-popover");
  await expect(popover).toContainText("按游戏种类筛选");
  const titleSuggestionRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades" && url.searchParams.get("title_name") === "maimai DX";
  });
  await popover.getByRole("button", { name: "maimai DX" }).click();
  await titleSuggestionRequest;

  // Filtered title is highlighted first on matching result cards and shown as an active filter chip.
  await expect(page.getByTestId("arcade-active-filters")).toContainText("游戏种类：maimai DX");
  await expect(
    page.getByTestId("arcade-list-item-101").locator('[data-testid="arcade-title-icon"][data-highlighted="true"]')
  ).toBeVisible();

  // Removing the title chip immediately clears the title filter.
  const clearTitleRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades" && !url.searchParams.get("title_name");
  });
  await page.getByRole("button", { name: "移除筛选：游戏种类：maimai DX" }).click();
  await clearTitleRequest;
  await expect(page.getByTestId("arcade-active-filters")).toHaveCount(0);

  // Quick-picking from the visual title rail filters immediately.
  const railRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades" && url.searchParams.get("title_name") === "CHUNITHM";
  });
  await page.getByTestId("arcade-title-rail").getByRole("button", { name: "CHUNITHM" }).click();
  await railRequest;
  await expect(page.getByTestId("arcade-active-filters")).toContainText("游戏种类：CHUNITHM");

  // The title-quantity sort option follows the selected title, and the legacy id sort is gone.
  await page.getByLabel("排序字段").click();
  await expect(page.getByRole("option", { name: "CHUNITHM机台数", exact: true })).toBeVisible();
  await expect(page.getByRole("option", { name: "编号", exact: true })).toHaveCount(0);
  await page.keyboard.press("Escape");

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

  // The title rail stays a single row: "全部游戏种类" is pinned while the rest scrolls horizontally.
  const titleRail = page.getByTestId("arcade-title-rail");
  const titleRailScroll = page.getByTestId("arcade-title-rail-scroll");
  const railMetrics = await titleRailScroll.evaluate((el) => ({
    scrollWidth: el.scrollWidth,
    clientWidth: el.clientWidth
  }));
  expect(railMetrics.scrollWidth).toBeGreaterThan(railMetrics.clientWidth);
  const railHeight = (await titleRail.boundingBox())?.height ?? Number.POSITIVE_INFINITY;
  expect(railHeight).toBeLessThanOrEqual(56);
  const allTitlesButton = titleRail.getByRole("button", { name: "全部游戏种类" });
  const allTitlesBeforeScroll = await allTitlesButton.boundingBox();
  await titleRailScroll.evaluate((el) => {
    el.scrollLeft = 300;
  });
  const allTitlesAfterScroll = await allTitlesButton.boundingBox();
  expect(allTitlesAfterScroll?.x).toBeCloseTo(allTitlesBeforeScroll?.x ?? Number.NaN, 0);
  await titleRailScroll.evaluate((el) => {
    el.scrollLeft = 0;
  });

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

  await pickCustomSelect(page, sheet.getByLabel("省份"), "上海市");
  await expect(sheet.getByLabel("城市")).toBeEnabled();
  await pickCustomSelect(page, sheet.getByLabel("城市"), "上海市");
  await expect(sheet.getByLabel("区县")).toBeEnabled();
  await pickCustomSelect(page, sheet.getByLabel("区县"), "黄浦区");
  await expect(sheet.getByRole("button", { name: "指定游戏种类台数" })).toHaveCount(0);
  await pickCustomSelect(page, sheet.getByTestId("arcade-title-filter"), "maimai DX");
  await expect(sheet.getByRole("button", { name: "maimai DX机台数" })).toBeVisible();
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

  // The hero stays compact: the count summary lives in the bottom bar, and both actions share one row.
  const hero = page.getByTestId("arcade-detail-hero");
  await expect(hero).toBeVisible();
  await expect(page.getByTestId("arcade-detail-hero-count")).toBeHidden();
  await expect(page.getByTestId("arcade-detail-copy-address")).toHaveCount(0);
  await expect(page.getByTestId("arcade-detail-mobile-bar")).toContainText("1 个游戏种类");
  const heroNavBox = await hero.getByRole("link", { name: "高德导航" }).boundingBox();
  const heroAskBox = await hero.getByRole("button", { name: "问 AI 路线" }).boundingBox();
  expect(Math.abs((heroNavBox?.y ?? 0) - (heroAskBox?.y ?? 0))).toBeLessThanOrEqual(2);

  // The map card follows the hero on mobile, before machine and visit info.
  await expect(page.getByRole("heading", { name: "位置地图" })).toBeVisible();
  const sectionTops = await page.evaluate(() => {
    const topOf = (label: string) => {
      const heading = [...document.querySelectorAll("h3")].find((node) => node.textContent?.includes(label));
      return heading ? Math.round(heading.getBoundingClientRect().top) : null;
    };
    return {
      map: topOf("位置地图"),
      machines: topOf("机台信息"),
      visit: topOf("到店与营业信息")
    };
  });
  expect(sectionTops.map).not.toBeNull();
  expect(sectionTops.map ?? Number.MAX_SAFE_INTEGER).toBeLessThan(sectionTops.machines ?? -1);
  expect(sectionTops.machines ?? Number.MAX_SAFE_INTEGER).toBeLessThan(sectionTops.visit ?? -1);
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

test("ArcadeBrowser global destination picker defaults to China, adapts overseas cascade, and denoises Nearcade detail", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page, { withNearcadeOnlyShop: true });

  const initialCnRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades" && url.searchParams.get("country_code") === "CN";
  });
  await page.goto("/arcades");
  await initialCnRequest;
  await expect(page.getByTestId("arcade-list-item-10000101")).toBeVisible();
  // Default destination is China without flag emojis, and overseas cards display clean country prefix.
  await expect(page.getByTestId("arcade-destination-trigger")).toHaveText("中国");
  await expect(page.getByTestId("arcade-list-item-10000101")).toContainText("日本 · 东京都 · 东京");
  await expect(page.getByTestId("arcade-list-item-10000101")).not.toContainText("🇯🇵");

  // Open Airbnb-style Destination Picker: typing a stale keyword first should be cleared on destination pick.
  await page.getByLabel("机厅名称").fill("上海");
  await page.getByTestId("arcade-destination-trigger").click();
  const picker = page.getByTestId("arcade-destination-popover");
  await expect(picker).toBeVisible();
  await expect(picker.getByTestId("destination-country-CN")).not.toContainText("🇨🇳");
  await expect(picker.getByTestId("destination-country-CL")).toBeVisible();

  const jpRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades"
      && url.searchParams.get("country_code") === "JP"
      && !url.searchParams.get("shop_name");
  });
  await picker.getByTestId("destination-country-JP").click();
  await jpRequest;
  await expect(page.getByLabel("机厅名称")).toHaveValue("");

  // Sidebar adapts labels to 都道府县, hides 区县, and surfaces hot overseas cities.
  await expect(page.getByLabel("都道府县")).toBeVisible();
  await expect(page.getByLabel("区县")).toHaveCount(0);
  const hotCities = page.getByTestId("arcade-overseas-hot-cities");
  await expect(hotCities).toBeVisible();
  await expect(hotCities).toContainText("东京");
  await expect(page.getByTestId("arcade-active-filters")).toContainText("国家：日本");
  await expect(page.getByTestId("arcade-active-filters")).not.toContainText("🇯🇵");

  // Clicking a hot city pill filters immediately by city_code without requiring a province first.
  const tokyoCityRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades"
      && url.searchParams.get("country_code") === "JP"
      && url.searchParams.get("city_code") === "JP:64500";
  });
  await hotCities.getByRole("button", { name: /东京/ }).click();
  await tokyoCityRequest;

  // Sidebar custom Select can switch to Global ("全球全部") and China is listed first.
  const countrySelect = page.getByTestId("arcade-country-filter");
  await countrySelect.click();
  await expect(page.getByRole("option").first()).toContainText("中国");
  const globalRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades" && !url.searchParams.get("country_code");
  });
  await page.getByRole("option", { name: "全球全部", exact: true }).click();
  await globalRequest;
  await expect(page.getByTestId("arcade-active-filters")).toContainText("国家：全球全部");

  // Switching to Singapore (city-state) hides redundant province/city cascade.
  await page.getByTestId("arcade-destination-trigger").click();
  const sgRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades" && url.searchParams.get("country_code") === "SG";
  });
  await page.getByTestId("destination-country-SG").click();
  await sgRequest;
  await expect(page.getByText("该地区已直接展示全部机厅")).toBeVisible();

  // Visiting an overseas Nearcade shop omits empty transport & empty shop comment noise.
  await page.getByTestId("arcade-list-item-10000101").click();
  await expect(page).toHaveURL(/\/arcade\/10000101$/);
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Tokyo Arcade");
  await expect(page.getByText("暂无交通信息")).toHaveCount(0);
  await expect(page.getByTestId("arcade-detail-comment")).toHaveCount(0);
});

test("ArcadeBrowser mobile destination sheet supports one-tap pilgrimage shortcut without overflow", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await installAmapMock(page);
  await installApiMocks(page, { withNearcadeOnlyShop: true });

  await page.goto("/arcades");
  await expect(page.getByTestId("arcade-list-item-101")).toBeVisible();

  await page.getByTestId("arcade-destination-trigger").click();
  const sheet = page.getByTestId("arcade-destination-sheet");
  await expect(sheet).toBeVisible();

  const tokyoShortcutRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades"
      && url.searchParams.get("country_code") === "JP"
      && url.searchParams.get("province_code") === "JP-13"
      && url.searchParams.get("city_code") === "JP:64500";
  });
  await sheet.getByTestId("destination-shortcut-tokyo").click();
  await tokyoShortcutRequest;
  await expect(sheet).toHaveCount(0);
  await expect(page.getByTestId("arcade-destination-trigger")).toContainText("日本 · 东京");

  const noOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
  expect(noOverflow).toBe(true);
});

test("ArcadeBrowser mobile filter sheet does not leak stale CN provinces when applying right after country switch", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await installAmapMock(page);
  await installApiMocks(page, { withNearcadeOnlyShop: true });

  // Delay JP province responses to simulate clicking Apply before draft province fetch finishes.
  let releaseFirstJpProvinces!: () => void;
  let jpProvinceCalls = 0;
  await page.route("**/api/regions/provinces**", async (route) => {
    const requestUrl = new URL(route.request().url());
    const cc = requestUrl.searchParams.get("country_code")?.toUpperCase();
    if (cc === "JP") {
      jpProvinceCalls += 1;
      if (jpProvinceCalls === 1) {
        await new Promise<void>((resolve) => {
          releaseFirstJpProvinces = resolve;
        });
      }
      await route.fulfill({
        json: [
          { code: "JP-13", name: "东京都", count: 67 },
          { code: "JP-27", name: "大阪府", count: 14 }
        ]
      });
      return;
    }
    await route.fallback();
  });

  await page.goto("/arcades");
  await expect(page.getByTestId("arcade-list-item-101")).toBeVisible();

  await page.getByTestId("arcade-mobile-filter-trigger").click();
  const sheet = page.getByTestId("arcade-mobile-filter-sheet");
  await expect(sheet).toBeVisible();

  // Switch country to JP and click Apply immediately before the delayed JP provinces fetch completes.
  await pickCustomSelect(page, sheet.getByTestId("arcade-country-filter"), /日本/);
  const jpSearchReq = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/arcades" && url.searchParams.get("country_code") === "JP";
  });
  await sheet.getByTestId("arcade-mobile-filter-apply").click();
  await jpSearchReq;
  await expect(sheet).toHaveCount(0);

  // Release the earlier sheet request after apply; ArcadeBrowser should still fetch JP provinces cleanly.
  releaseFirstJpProvinces();

  await page.getByTestId("arcade-mobile-filter-trigger").click();
  await expect(sheet).toBeVisible();
  await sheet.getByLabel("都道府县").click();
  await expect(page.getByRole("option", { name: /东京都/ })).toBeVisible();
  await expect(page.getByRole("option", { name: /上海市/ })).toHaveCount(0);
});

const MANY_TITLES = [
  "maimai DX",
  "CHUNITHM",
  "SOUND VOLTEX",
  "音击",
  "beatmania IIDX",
  "太鼓之达人",
  "DanceDanceRevolution",
  "PUMP IT UP",
  "GITADORA",
  "jubeat",
  "Nostalgia",
  "Dance Dance Revolution"
].map((titleName, index) => ({
  title_id: index + 1,
  title_name: titleName,
  quantity: index + 1,
  version: "2026"
}));

test("ArcadeDetailHero keeps the title strip on one row with a dynamic overflow counter", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await installAmapMock(page);
  await installApiMocks(page);
  await page.route("**/api/arcades/101", async (route) => {
    await route.fulfill({
      json: {
        ...(DETAILS["101"] ?? {}),
        arcade_count: MANY_TITLES.length,
        titles: MANY_TITLES,
        arcades: MANY_TITLES
      }
    });
  });

  await page.goto("/arcade/101");
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade One");

  const strip = page.getByTestId("arcade-title-strip");
  await expect(strip).toBeVisible();
  const stripBox = await strip.boundingBox();
  expect(stripBox?.height ?? 999).toBeLessThanOrEqual(36);

  const overflowChip = strip.locator("span[aria-label^='还有']");
  await expect(overflowChip).toBeVisible();
  const total = Number(await strip.getAttribute("data-total-count"));
  const visible = Number(await strip.getAttribute("data-visible-count"));
  expect(total).toBe(MANY_TITLES.length);
  expect(visible).toBeGreaterThan(0);
  expect(visible).toBeLessThan(total);
  await expect(overflowChip).toHaveText(`+${total - visible}`);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);

  // Widening the viewport expands the strip again instead of keeping the mobile cut.
  await page.setViewportSize({ width: 1280, height: 900 });
  await expect
    .poll(async () => Number(await strip.getAttribute("data-visible-count")))
    .toBe(MANY_TITLES.length);
  await expect(overflowChip).toHaveCount(0);
});

test("ArcadeDetailPage keeps the map card inside the first viewport", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page);

  for (const size of [
    { width: 390, height: 844 },
    { width: 1280, height: 800 }
  ]) {
    await page.setViewportSize(size);
    await page.goto("/arcade/101");
    await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade One");
    await expect(page.getByTestId("arcade-map-canvas")).toBeVisible();

    const metrics = await page.evaluate(() => {
      const card = document.querySelector('[data-testid="arcade-detail-map-card"]');
      const bar = document.querySelector('[data-testid="arcade-detail-mobile-bar"]');
      const canvas = document.querySelector(".amap-canvas-shell, .maplibre-canvas-shell");
      const barRect = bar?.getBoundingClientRect() ?? null;
      const barTop = barRect && barRect.height > 0 ? barRect.top : window.innerHeight;
      return {
        cardBottom: card?.getBoundingClientRect().bottom ?? Number.POSITIVE_INFINITY,
        canvasHeight: canvas?.getBoundingClientRect().height ?? 0,
        limit: Math.min(barTop, window.innerHeight)
      };
    });

    expect(metrics.cardBottom).toBeLessThanOrEqual(metrics.limit + 0.5);
    expect(metrics.canvasHeight).toBeGreaterThanOrEqual(120);
    // The compact map chrome gives most of the card to the canvas.
    expect(metrics.canvasHeight).toBeGreaterThanOrEqual(size.width >= 1024 ? 340 : 280);
    await expect(page.getByTestId("arcade-detail-map-card")).not.toContainText("数据更新");
    const actionBox = await page
      .getByTestId("arcade-detail-map-card")
      .getByTestId("map-action-view")
      .boundingBox();
    expect(actionBox?.height ?? Number.POSITIVE_INFINITY).toBeLessThanOrEqual(24.5);
  }
});

test("ArcadeDetailPage renders a share card preview and downloads the PNG", async ({ page }) => {
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await installAmapMock(page);
  await installApiMocks(page);

  await page.goto("/arcade/101");
  await expect(page.getByTestId("browser-detail-title")).toHaveText("Arcade One");

  await page.getByTestId("arcade-detail-share-card").click();

  const dialog = page.getByTestId("arcade-share-card-dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("heading", { name: "分享机厅卡片" })).toBeVisible();

  const preview = page.getByTestId("arcade-share-card-preview");
  await expect(preview).toBeVisible();
  await expect(preview).toHaveAttribute("width", "1080");
  await expect(preview).toHaveAttribute("height", "1080");
  await expect
    .poll(() => preview.evaluate((img) => (img as HTMLImageElement).naturalWidth))
    .toBe(1080);

  // The close button must sit in the header row, clear of the preview bitmap.
  const closeBox = await dialog.getByRole("button", { name: "关闭" }).boundingBox();
  const previewBox = await preview.boundingBox();
  expect(closeBox && previewBox).toBeTruthy();
  expect(closeBox!.y + closeBox!.height).toBeLessThanOrEqual(previewBox!.y + 1);

  const downloadPromise = page.waitForEvent("download");
  await page.getByTestId("arcade-share-card-download").click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe("arcadegent-101.png");
  await expect(page.getByTestId("arcade-share-card-feedback")).toContainText("已保存图片");

  // Desktop Chromium has no Web Share API, so the link fallback must work even
  // before/without a share target.
  const hasShare = await page.evaluate(() => typeof (navigator as Navigator & { share?: unknown }).share === "function");
  if (!hasShare) {
    await page.getByRole("button", { name: "复制链接" }).click();
    await expect(page.getByTestId("arcade-share-card-feedback")).toContainText("机厅链接已复制");
  }

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
});

test("Share card keeps long arcade names inside the canvas", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page);
  const longName = "SilverCity CrossIron Mills Cinemas & Xscape Entertainment Centre";
  const detail = { ...DETAILS["101"], name: longName };
  await page.route("**/api/arcades/101", async (route) => {
    await route.fulfill({ json: detail });
  });

  await page.goto("/arcade/101");
  await expect(page.getByTestId("browser-detail-title")).toHaveText(longName);
  await page.getByTestId("arcade-detail-share-card").click();

  const dialog = page.getByTestId("arcade-share-card-dialog");
  const preview = page.getByTestId("arcade-share-card-preview");
  await expect.poll(() => preview.evaluate((img) => (img as HTMLImageElement).naturalWidth)).toBe(1080);
  const metrics = await dialog.evaluate((el) => ({
    scrollWidth: el.scrollWidth,
    clientWidth: el.clientWidth
  }));
  expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.clientWidth + 1);
});

test("Share card renders all 6 titles for a 2-line overseas arcade without dropping rows", async ({ page }) => {
  await page.addInitScript(() => {
    const drawn: string[] = [];
    (window as unknown as { __SHARE_CARD_TEXTS__: string[] }).__SHARE_CARD_TEXTS__ = drawn;
    const origFillText = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function (text: string, x: number, y: number, maxWidth?: number) {
      drawn.push(String(text));
      return origFillText.call(this, text, x, y, maxWidth);
    };
  });
  await installAmapMock(page);
  await installApiMocks(page);

  const uniqueTitles = [
    { title_name: "beatmania IIDX", quantity: 3 },
    { title_name: "CHUNITHM", quantity: 2 },
    { title_name: "SOUND VOLTEX", quantity: 2 },
    { title_name: "太鼓の達人", quantity: 3 },
    { title_name: "GITADORA", quantity: 2 },
    { title_name: "pop'n music", quantity: 1 }
  ];
  const detail = {
    ...DETAILS["101"],
    id: 10000012,
    source: "nearcade",
    country_code: "JP",
    name: "HEY Taito (Hirose Entertainment Yard)",
    province_name: "東京都",
    city_name: "千代田区",
    county_name: null,
    address: "東京都千代田区外神田1-10-5 廣瀬本社ビル",
    price: null,
    opening_hours: [
      { day: "mon", open: "10:00", close: "23:30" },
      { day: "tue", open: "10:00", close: "23:30" }
    ],
    arcade_count: 7,
    titles: uniqueTitles,
    arcades: [
      { title_id: 5, title_name: "beatmania IIDX", quantity: 3, version: "33 Sparkle Shower" },
      { title_id: 3, title_name: "CHUNITHM", quantity: 2, version: "X-VERSE-X" },
      { title_id: 4, title_name: "SOUND VOLTEX", quantity: 2, version: null },
      { title_id: 31, title_name: "太鼓の達人", quantity: 3, version: null },
      { title_id: 9, title_name: "GITADORA", quantity: 1, version: "DrumMania" },
      { title_id: 9, title_name: "GITADORA", quantity: 1, version: "GuitarFreaks" },
      { title_id: 12, title_name: "pop'n music", quantity: 1, version: "Jam&Fizz" }
    ]
  };
  await page.route("**/api/arcades/10000012", async (route) => {
    await route.fulfill({ json: detail });
  });

  await page.goto("/arcade/10000012");
  await expect(page.getByTestId("browser-detail-title")).toHaveText(detail.name);
  await page.getByTestId("arcade-detail-share-card").click();

  const preview = page.getByTestId("arcade-share-card-preview");
  await expect(preview).toBeVisible();
  await expect.poll(() => preview.evaluate((img) => (img as HTMLImageElement).naturalWidth)).toBe(1080);
  await expect.poll(() => preview.evaluate((img) => (img as HTMLImageElement).naturalHeight)).toBe(1080);

  const drawnTexts = await page.evaluate(
    () => (window as unknown as { __SHARE_CARD_TEXTS__: string[] }).__SHARE_CARD_TEXTS__
  );
  for (const item of uniqueTitles) {
    expect(drawnTexts).toContain(item.title_name);
  }
  expect(drawnTexts).toContain("共 6 种");
});

test("Share card keeps 1080x1080 with 6 titles and ellipsis hint for large overseas arcades", async ({ page }) => {
  await page.addInitScript(() => {
    const drawn: string[] = [];
    (window as unknown as { __SHARE_CARD_TEXTS__: string[] }).__SHARE_CARD_TEXTS__ = drawn;
    const origFillText = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function (text: string, x: number, y: number, maxWidth?: number) {
      drawn.push(String(text));
      return origFillText.call(this, text, x, y, maxWidth);
    };
  });
  await installAmapMock(page);
  await installApiMocks(page);

  const uniqueTitles = [
    { title_name: "beatmania IIDX", quantity: 4 },
    { title_name: "CHUNITHM", quantity: 6 },
    { title_name: "maimai でらっくす", quantity: 4 },
    { title_name: "SOUND VOLTEX", quantity: 4 },
    { title_name: "オンゲキ", quantity: 4 },
    { title_name: "太鼓の達人", quantity: 3 },
    { title_name: "GITADORA", quantity: 2 },
    { title_name: "pop'n music", quantity: 2 },
    { title_name: "jubeat", quantity: 2 },
    { title_name: "WACCA", quantity: 1 }
  ];
  const detail = {
    ...DETAILS["101"],
    id: 10020698,
    source: "nearcade",
    country_code: "JP",
    name: "Taito Station Akihabara (タイトーステーション秋葉原店)",
    province_name: "東京都",
    city_name: "千代田区",
    county_name: null,
    address: "東京都千代田区外神田4-2-2 貴三ビル",
    price: null,
    opening_hours: [
      { day: "mon", open: "10:00", close: "23:59" },
      { day: "sun", open: "10:00", close: "23:59" }
    ],
    arcade_count: 12,
    titles: uniqueTitles,
    arcades: [
      ...uniqueTitles.map((item, idx) => ({
        title_id: idx + 1,
        title_name: item.title_name,
        quantity: item.quantity,
        version: null
      })),
      { title_id: 7, title_name: "GITADORA", quantity: 1, version: "GuitarFreaks" },
      { title_id: 2, title_name: "CHUNITHM", quantity: 2, version: "SILVER" }
    ]
  };
  await page.route("**/api/arcades/10020698", async (route) => {
    await route.fulfill({ json: detail });
  });

  await page.goto("/arcade/10020698");
  await expect(page.getByTestId("browser-detail-title")).toHaveText(detail.name);
  await page.getByTestId("arcade-detail-share-card").click();

  const dialog = page.getByTestId("arcade-share-card-dialog");
  const preview = page.getByTestId("arcade-share-card-preview");
  await expect(preview).toBeVisible();
  await expect.poll(() => preview.evaluate((img) => (img as HTMLImageElement).naturalWidth)).toBe(1080);
  await expect.poll(() => preview.evaluate((img) => (img as HTMLImageElement).naturalHeight)).toBe(1080);

  const drawnTexts = await page.evaluate(
    () => (window as unknown as { __SHARE_CARD_TEXTS__: string[] }).__SHARE_CARD_TEXTS__
  );
  for (const item of uniqueTitles.slice(0, 6)) {
    expect(drawnTexts).toContain(item.title_name);
  }
  for (const item of uniqueTitles.slice(6)) {
    expect(drawnTexts).not.toContain(item.title_name);
  }
  expect(drawnTexts).toContain("共 10 种");
  expect(drawnTexts).toContain("... 还有 4 种");

  const metrics = await dialog.evaluate((el) => ({
    scrollWidth: el.scrollWidth,
    clientWidth: el.clientWidth
  }));
  expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.clientWidth + 1);
});
