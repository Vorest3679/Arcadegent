import { expect, test } from "@playwright/test";
import {
  CHAT_SHOPS,
  DEFAULT_REPLY,
  eventFrame,
  installChatApiMocks,
  installMapLibreMock,
  installStreamMock,
  mapCards,
  openMapPanel,
  runStateFrame,
  sendChat
} from "./test-support";

const GLOBAL_ROUTE = {
  provider: "tomtom",
  mode: "walking",
  distance_m: 1300,
  duration_s: 900,
  origin: {
    lng: 139.76,
    lat: 35.68,
    coord_system: "wgs84",
    source: "client",
    precision: "approx"
  },
  destination: {
    lng: 139.7701,
    lat: 35.6902,
    coord_system: "wgs84",
    source: "route",
    precision: "approx"
  },
  polyline: [
    { lng: 139.76, lat: 35.68, coord_system: "wgs84", source: "route", precision: "approx" },
    { lng: 139.765, lat: 35.685, coord_system: "wgs84", source: "route", precision: "approx" },
    { lng: 139.7701, lat: 35.6902, coord_system: "wgs84", source: "route", precision: "approx" }
  ],
  hint: null
};

const TOKYO_SHOP = {
  ...CHAT_SHOPS[0],
  id: 910001,
  source_id: 910001,
  name: "GiGO 秋叶原",
  country_code: "JP",
  province_code: "JP-13",
  province_name: "东京都",
  city_name: "千代田区",
  address: "东京都千代田区外神田",
  geo: {
    gcj02: null,
    wgs84: {
      lng: 139.771,
      lat: 35.700,
      coord_system: "wgs84",
      source: "catalog",
      precision: "exact"
    },
    source: "catalog",
    precision: "exact"
  }
};

test("an overseas route renders on MapLibre and links to Google/Apple Maps", async ({ page }) => {
  await installMapLibreMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "worker.started", { worker: "navigation_worker" }),
    eventFrame(600, 3, "navigation.route_ready", GLOBAL_ROUTE),
    eventFrame(2400, 4, "assistant.completed", { reply: DEFAULT_REPLY, active_subagent: "main_agent" }),
    runStateFrame(2400, 5, "completed")
  ]]);
  await installChatApiMocks(page, { detailDelayMs: 600 });

  await sendChat(page);
  await expect(mapCards(page)).toHaveAccessibleName(/查看地图/);
  await expect(page.getByTestId("map-preview")).toBeVisible();
  await openMapPanel(page);
  const panel = page.getByTestId("map-panel");

  await expect(panel.getByTestId("arcade-maplibre-canvas")).toBeVisible();
  await expect(panel.locator("[data-mock-maplibre-root]")).toHaveCount(1);
  await expect(page.getByTestId("map-action-route-google")).toHaveAttribute("href", /google\.com\/maps\/dir/);
  await expect(page.getByTestId("map-action-route-apple")).toHaveAttribute("href", /maps\.apple\.com/);
});

test("an overseas candidate renders a WGS-84 marker on MapLibre", async ({ page }) => {
  await installMapLibreMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "tool.started", { tool: "result_selection_tool", call_id: "s1", active_subagent: "search_worker" }),
    eventFrame(50, 3, "domain.arcade.results_ready", { shops: [TOKYO_SHOP] }),
    eventFrame(60, 4, "tool.completed", { tool: "result_selection_tool", call_id: "s1", active_subagent: "search_worker" }),
    eventFrame(2400, 5, "assistant.completed", { reply: DEFAULT_REPLY, active_subagent: "main_agent" }),
    runStateFrame(2400, 6, "completed")
  ]]);
  await installChatApiMocks(page, { detailDelayMs: 600 });

  await sendChat(page, "秋叶原附近有什么机厅？");
  await openMapPanel(page);
  const panel = page.getByTestId("map-panel");

  await expect(panel.getByTestId("arcade-maplibre-canvas")).toBeVisible();
  await expect(panel.locator("[data-mock-maplibre-root]")).toHaveCount(1);
  await expect(panel.getByTestId("map-marker-910001")).toBeVisible();
  await expect(page.getByTestId("map-action-candidate-google")).toHaveAttribute("href", /google\.com\/maps\/search/);
  await expect(page.getByTestId("map-action-candidate-apple")).toHaveAttribute("href", /maps\.apple\.com/);
});
