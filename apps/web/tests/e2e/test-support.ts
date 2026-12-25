import { expect, type Page } from "@playwright/test";

const ARCADES = [
  {
    id: 101,
    source: "bemanicn",
    name: "Arcade One",
    address: "Nanjing East Road",
    province_code: "310000000000",
    province_name: "上海市",
    city_code: "310100000000",
    city_name: "上海市",
    county_code: "310101000000",
    county_name: "黄浦区",
    updated_at: "2026-04-13T00:00:00Z",
    arcade_count: 2,
    titles: [
      { title_name: "maimai DX", quantity: 2 },
      { title_name: "炸弹少女", quantity: 1 }
    ],
    geo: {
      gcj02: {
        lng: 121.475,
        lat: 31.228,
        coord_system: "gcj02",
        source: "geocode",
        precision: "approx"
      },
      source: "geocode",
      precision: "approx"
    }
  },
  {
    id: 102,
    source: "bemanicn",
    name: "Arcade No Geo",
    address: "Unknown Mall",
    province_code: "310000000000",
    province_name: "上海市",
    city_code: "310100000000",
    city_name: "上海市",
    county_code: "310104000000",
    county_name: "徐汇区",
    updated_at: "2026-04-13T00:00:00Z",
    arcade_count: 1,
    geo: null
  },
  {
    id: 103,
    source: "bemanicn",
    name: "Arcade Three",
    address: "People Square",
    province_code: "310000000000",
    province_name: "上海市",
    city_code: "310100000000",
    city_name: "上海市",
    county_code: "310101000000",
    county_name: "黄浦区",
    updated_at: "2026-04-13T00:00:00Z",
    arcade_count: 4,
    geo: {
      gcj02: {
        lng: 121.482,
        lat: 31.236,
        coord_system: "gcj02",
        source: "geocode",
        precision: "approx"
      },
      source: "geocode",
      precision: "approx"
    }
  }
];

// A nearcade-only shop lives in the reserved id block (10000000 + nearcade id).
const NEARCADE_ONLY = {
  id: 10000101,
  source: "nearcade",
  country_code: "JP",
  name: "Tokyo Arcade",
  address: "Akihabara",
  province_code: "JP-13",
  province_name: "东京都",
  city_code: "JP:64500",
  city_name: "东京",
  county_code: null,
  county_name: null,
  updated_at: "2026-07-01T00:00:00Z",
  arcade_count: 1,
  geo: {
    gcj02: { lng: 139.77, lat: 35.69, coord_system: "gcj02", source: "catalog", precision: "exact" },
    wgs84: { lng: 139.77, lat: 35.69, coord_system: "wgs84", source: "catalog", precision: "exact" },
    source: "catalog",
    precision: "exact"
  }
};

export const DETAILS: Record<string, Record<string, unknown>> = {
  "101": {
    ...ARCADES[0],
    transport: "Line 2",
    comment:
      'First detail <a href="http://qm.qq.com/cgi-bin/qm/qr?_wv=1027&k=h4abIDffFPIhLdBNNIZgJySXtCQDbzKjx&authKey=zvHROVi4UrqEb4%2FZxyCxH4y2wW9aQ0k&noverify=0&group_code=1001069741">玩家交流群</a>',
    comment_html:
      'First detail <a href="http://qm.qq.com/cgi-bin/qm/qr?_wv=1027&k=h4abIDffFPIhLdBNNIZgJySXtCQDbzKjx&authKey=zvHROVi4UrqEb4%2FZxyCxH4y2wW9aQ0k&noverify=0&group_code=1001069741" target="_blank" rel="noopener noreferrer">玩家交流群</a>' +
      '<script>window.__ARCADE_COMMENT_PWNED__ = 1</script>' +
      '<img src="/x" onerror="window.__ARCADE_COMMENT_PWNED__ = 2">',
    opening_hours: ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].map((day) => ({
      day,
      open: "10:00",
      close: "+1 02:00"
    })),
    arcades: [{ title_id: 1, title_name: "maimai DX", quantity: 2, version: "2026" }]
  },
  "102": {
    ...ARCADES[1],
    transport: "Bus",
    comment: "No geo detail",
    arcades: [{ title_id: 2, title_name: "CHUNITHM", quantity: 1, version: "2026" }]
  },
  "103": {
    ...ARCADES[2],
    transport: "Line 1",
    comment: "Third detail",
    arcades: [{ title_id: 3, title_name: "SDVX", quantity: 4, version: "2026" }]
  },
  "10000101": {
    ...NEARCADE_ONLY,
    comment: null,
    opening_hours: [
      ...["mon", "tue", "wed", "thu", "fri"].map((day) => ({ day, open: "10:00", close: "21:00" })),
      ...["sat", "sun"].map((day) => ({ day, open: "09:30", close: "23:00" }))
    ],
    arcades: [{ title_id: 1, title_name: "maimai DX", quantity: 4, version: "PRiSM" }]
  }
};

export const CHAT_SHOPS = ARCADES;

const CHAT_ROUTE = {
  provider: "amap",
  mode: "walking",
  distance_m: 1280,
  duration_s: 960,
  origin: {
    lng: 121.4,
    lat: 31.2,
    coord_system: "wgs84",
    source: "client",
    precision: "approx"
  },
  destination: {
    lng: 121.475,
    lat: 31.228,
    coord_system: "gcj02",
    source: "route",
    precision: "approx"
  },
  polyline: [
    {
      lng: 121.4,
      lat: 31.2,
      coord_system: "wgs84",
      source: "client",
      precision: "approx"
    },
    {
      lng: 121.475,
      lat: 31.228,
      coord_system: "gcj02",
      source: "route",
      precision: "approx"
    }
  ],
  hint: null
};

export async function installAmapMock(page: Page) {
  await page.addInitScript(() => {
    (window as any).__ARCADEGENT_AMAP_LOADS__ = 0;

    class MockMap {
      container: HTMLElement;
      overlays: any[] = [];
      controls: any[] = [];
      center: [number, number] | null;

      constructor(container: HTMLElement, options: { center?: [number, number] }) {
        this.container = container;
        this.center = options.center ?? null;
        this.container.setAttribute("data-mock-amap-root", "true");
      }

      add(items: any[] | any) {
        const list = Array.isArray(items) ? items : [items];
        list.forEach((item) => {
          this.overlays.push(item);
          item.setMap?.(this);
        });
      }

      remove(items: any[] | any) {
        const list = Array.isArray(items) ? items : [items];
        list.forEach((item) => {
          this.overlays = this.overlays.filter((current) => current !== item);
          item.setMap?.(null);
        });
      }

      addControl(control: any) {
        this.controls.push(control);
      }

      setCenter(center: [number, number]) {
        this.center = center;
      }

      setFitView() {}

      destroy() {
        this.overlays.forEach((item) => item.setMap?.(null));
        this.overlays = [];
        this.container.innerHTML = "";
      }
    }

    class MockMarker {
      private map: MockMap | null = null;
      private handlers = new Map<string, () => void>();
      private element: HTMLElement | null = null;
      private options: any;

      constructor(options: any) {
        this.options = options;
      }

      on(eventName: string, handler: () => void) {
        this.handlers.set(eventName, handler);
      }

      setMap(map: MockMap | null) {
        if (this.element && this.element.parentElement) {
          this.element.parentElement.removeChild(this.element);
        }
        this.map = map;
        if (!map) {
          this.element = null;
          return;
        }
        const wrapper = document.createElement("div");
        wrapper.className = "mock-amap-marker";
        wrapper.innerHTML = this.options.content;
        const button = wrapper.firstElementChild as HTMLElement | null;
        if (button) {
          button.addEventListener("click", () => {
            this.handlers.get("click")?.();
          });
        }
        map.container.appendChild(wrapper);
        this.element = wrapper;
      }
    }

    class MockPolyline {
      private map: MockMap | null = null;

      constructor(_options: any) {}

      setMap(map: MockMap | null) {
        this.map = map;
      }
    }

    window.__ARCADEGENT_AMAP_MOCK__ = {
      async load() {
        (window as any).__ARCADEGENT_AMAP_LOADS__ += 1;
        return {
          Map: MockMap,
          Marker: MockMarker,
          Polyline: MockPolyline,
          Scale: class {},
          ToolBar: class {},
          convertFrom([lng, lat]: [number, number], _source: string, callback: (status: string, result: any) => void) {
            callback("complete", {
              locations: [{ lng: lng + 0.0065, lat: lat + 0.006 }]
            });
          }
        };
      }
    };

    window.sessionStorage.setItem(
      "arcadegent.client_location.v1",
      JSON.stringify({
        savedAt: Date.now(),
        location: {
          lng: 121.4,
          lat: 31.2,
          accuracy_m: 25,
          city: "上海市"
        }
      })
    );
  });
}

export async function installMapLibreMock(page: Page) {
  await page.addInitScript(() => {
    (window as any).__ARCADEGENT_MAPLIBRE_LOADS__ = 0;

    class MockMap {
      container: HTMLElement;
      center: [number, number] | null;
      zoom: number;
      sources = new Set<string>();
      layers = new Set<string>();

      constructor(options: any) {
        this.container = options.container;
        this.center = options.center ?? null;
        this.zoom = options.zoom ?? 10;
        this.container.setAttribute("data-mock-maplibre-root", "true");
      }

      on(eventName: string, handler: () => void) {
        if (eventName === "load") {
          window.setTimeout(handler, 0);
        }
      }

      once(eventName: string, handler: () => void) {
        this.on(eventName, handler);
      }

      off() {}

      isStyleLoaded() {
        return true;
      }

      addSource(id: string) {
        this.sources.add(id);
      }

      getSource(id: string) {
        return this.sources.has(id) ? {} : undefined;
      }

      removeSource(id: string) {
        this.sources.delete(id);
      }

      addLayer(layer: { id: string }) {
        this.layers.add(layer.id);
      }

      getLayer(id: string) {
        return this.layers.has(id) ? {} : undefined;
      }

      removeLayer(id: string) {
        this.layers.delete(id);
      }

      jumpTo(view: { center?: [number, number] }) {
        if (view.center) {
          this.center = view.center;
        }
      }

      setCenter(center: [number, number]) {
        this.center = center;
      }

      setZoom(zoom: number) {
        this.zoom = zoom;
      }

      fitBounds() {}

      remove() {
        this.container.innerHTML = "";
      }
    }

    class MockMarker {
      element: HTMLElement;
      coords: [number, number] | null = null;

      constructor(options: { element: HTMLElement }) {
        this.element = options.element;
      }

      setLngLat(coords: [number, number]) {
        this.coords = coords;
        return this;
      }

      addTo(map: MockMap) {
        map.container.appendChild(this.element);
        return this;
      }

      remove() {
        this.element.remove();
      }
    }

    window.__ARCADEGENT_MAPLIBRE_MOCK__ = {
      Map: MockMap,
      Marker: MockMarker
    };
    (window as any).__ARCADEGENT_MAPLIBRE_LOADS__ += 1;
    window.sessionStorage.setItem(
      "arcadegent.client_location.v1",
      JSON.stringify({
        savedAt: Date.now(),
        location: {
          lng: 139.76,
          lat: 35.68,
          accuracy_m: 25,
          country_code: "JP",
          province: "東京都",
          city: "千代田区",
          region_text: "东京 / 千代田区"
        }
      })
    );
  });
}


// One scripted SSE connection: frames are emitted `at` ms after the
// connection opens. Envelope fields left out (session_id, run_id, kind, at)
// are filled from the connection URL, so a frame may override run_id to
// simulate a late frame of another run. `error` drops the connection.
export type StreamFrame = (
  | { at: number; envelope: Record<string, unknown> }
  | { at: number; error: true }
) & { hold?: string };

export const E2E_RUN_ID = "r_e2e1";
export const DEFAULT_REPLY = "路线已经准备好了，建议步行前往 Arcade One。";

export function eventFrame(
  at: number,
  id: number,
  event: string,
  data: object = {},
  extra: object = {},
  hold?: string
): StreamFrame {
  return { at, envelope: { id, kind: "event", event, data, ...extra }, hold };
}

export function runStateFrame(at: number, id: number, status: string, hold?: string): StreamFrame {
  return { at, envelope: { id, kind: "control", event: "run.state", status, data: {} }, hold };
}

// Route run, in ms after the connection opens. The "route pending" card exists only
// between worker.started and route_ready, so a test asserting it must delay `routeAt`
// enough for a slow machine to still see it.
export function routeRunScript({
  routeAt = 180,
  doneAt = 500,
  holdRoute,
  holdDone
}: {
  routeAt?: number;
  doneAt?: number;
  holdRoute?: string;
  holdDone?: string;
} = {}): StreamFrame[] {
  return [
    runStateFrame(10, 1, "running"),
    eventFrame(20, 2, "worker.started", { worker: "navigation_worker" }),
    eventFrame(routeAt, 3, "navigation.route_ready", CHAT_ROUTE, {}, holdRoute),
    eventFrame(doneAt, 4, "assistant.completed", { reply: DEFAULT_REPLY, active_subagent: "main_agent" }, {}, holdDone),
    runStateFrame(doneAt, 5, "completed", holdDone)
  ];
}

const DEFAULT_SCRIPT: StreamFrame[][] = [routeRunScript()];

// Each new EventSource plays the next script; the last one repeats.
export async function installStreamMock(page: Page, scripts: StreamFrame[][] = DEFAULT_SCRIPT) {
  await page.addInitScript((connectionScripts) => {
    const urls: string[] = [];
    (window as any).__ARCADEGENT_SSE_URLS__ = urls;

    class MockEventSource {
      static CONNECTING = 0;
      static OPEN = 1;
      static CLOSED = 2;

      url: string;
      readyState = MockEventSource.CONNECTING;
      onopen: ((event: Event) => void) | null = null;
      onerror: ((event: Event) => void) | null = null;
      private listeners = new Map<string, Set<(event: MessageEvent<string>) => void>>();

      constructor(url: string) {
        this.url = url;
        urls.push(url);
        const parsed = new URL(url);
        const sessionId = decodeURIComponent(parsed.pathname.split("/").pop() ?? "");
        const runId = parsed.searchParams.get("run_id");
        const script = connectionScripts[Math.min(urls.length - 1, connectionScripts.length - 1)];

        window.setTimeout(() => {
          if (this.readyState === MockEventSource.CLOSED) {
            return;
          }
          this.readyState = MockEventSource.OPEN;
          this.onopen?.(new Event("open"));
        }, 5);
        const held = new Map<string, Array<() => void>>();
        (window as any).__ARCADEGENT_RELEASE__ = (key: string) => {
          const callbacks = held.get(key) ?? [];
          held.delete(key);
          callbacks.forEach((callback) => callback());
        };
        script.forEach((frame: any) => {
          const dispatch = () => {
            if (this.readyState === MockEventSource.CLOSED) {
              return;
            }
            if (frame.error) {
              this.onerror?.(new Event("error"));
              return;
            }
            const envelope = {
              session_id: sessionId,
              run_id: runId,
              kind: "event",
              at: new Date().toISOString(),
              ...frame.envelope
            };
            if (envelope.event === "run.state" && ["completed", "failed", "cancelled"].includes(envelope.status)) {
              (window as any).__ARCADEGENT_SSE_TERMINAL__ = true;
            }
            const event = new MessageEvent("message", { data: JSON.stringify(envelope) });
            this.listeners.get("message")?.forEach((handler) => handler(event));
          };
          if (frame.hold) {
            const callbacks = held.get(frame.hold) ?? [];
            callbacks.push(dispatch);
            held.set(frame.hold, callbacks);
          } else {
            window.setTimeout(dispatch, 5 + frame.at);
          }
        });
      }

      addEventListener(eventName: string, handler: (event: MessageEvent<string>) => void) {
        const bucket = this.listeners.get(eventName) ?? new Set();
        bucket.add(handler);
        this.listeners.set(eventName, bucket);
      }

      removeEventListener(eventName: string, handler: (event: MessageEvent<string>) => void) {
        this.listeners.get(eventName)?.delete(handler);
      }

      close() {
        this.readyState = MockEventSource.CLOSED;
      }
    }

    window.EventSource = MockEventSource as typeof EventSource;
  }, scripts);
}

export async function readStreamUrls(page: Page): Promise<string[]> {
  return page.evaluate(() => (window as any).__ARCADEGENT_SSE_URLS__ as string[]);
}

/// Releases frames declared with `hold` (both event and control frames).
export async function releaseStreamFrame(page: Page, key: string) {
  await page.evaluate((name) => (window as any).__ARCADEGENT_RELEASE__?.(name), key);
}

export async function installApiMocks(
  page: Page,
  options: {
    totalPages?: number;
    withNearcadeOnlyShop?: boolean;
    serverWebFetchEnabled?: boolean;
    serverWebSearchEnabled?: boolean;
    sessionStorage?: "client" | "memory" | "supabase";
  } = {}
) {
  const totalPages = options.totalPages ?? 1;
  const firstPage = options.withNearcadeOnlyShop ? [...ARCADES, NEARCADE_ONLY] : ARCADES;

  await page.route("**/api/capabilities", async (route) => {
    await route.fulfill({
      json: {
        session_storage: options.sessionStorage ?? "memory",
        llm_configured: true,
        amap_configured: true
      }
    });
  });
  await page.route("**/api/chat/config", async (route) => {
    const fetchEnabled = options.serverWebFetchEnabled ?? true;
    const searchEnabled = options.serverWebSearchEnabled ?? fetchEnabled;
    await route.fulfill({
      json: { web_fetch_enabled: fetchEnabled, web_search_enabled: searchEnabled }
    });
  });
  await page.route("**/api/chat/identity", async (route) => {
    await route.fulfill({ json: { authenticated: true } });
  });
  await page.route("**/api/chat/sessions**", async (route) => {
    await route.fulfill({ json: [] });
  });
  await page.route("**/api/regions/countries", async (route) => {
    await route.fulfill({
      json: [
        { code: "CN", name: "中国", name_en: "China", count: 4152 },
        { code: "US", name: "美国", name_en: "United States", count: 960 },
        { code: "JP", name: "日本", name_en: "Japan", count: 305 },
        { code: "GB", name: "英国", name_en: "United Kingdom", count: 218 },
        { code: "SG", name: "新加坡", name_en: "Singapore", count: 33 },
        { code: "CL", name: "智利", name_en: "Chile", count: 12 }
      ]
    });
  });
  await page.route("**/api/regions/provinces**", async (route) => {
    const requestUrl = new URL(route.request().url());
    const cc = requestUrl.searchParams.get("country_code")?.toUpperCase();
    if (cc === "JP") {
      await route.fulfill({
        json: [
          { code: "JP-13", name: "东京都", count: 67 },
          { code: "JP-27", name: "大阪府", count: 14 }
        ]
      });
      return;
    }
    if (cc === "SG") {
      await route.fulfill({
        json: [{ code: "SG-01", name: "中区社区发展理事会", count: 33 }]
      });
      return;
    }
    await route.fulfill({ json: [{ code: "310000000000", name: "上海市", count: 120 }] });
  });
  await page.route("**/api/regions/cities**", async (route) => {
    const requestUrl = new URL(route.request().url());
    const cc = requestUrl.searchParams.get("country_code")?.toUpperCase();
    const prov = requestUrl.searchParams.get("province_code");
    if (cc === "JP" || prov === "JP-13") {
      await route.fulfill({
        json: [
          { code: "JP:64500", name: "东京", count: 45 },
          { code: "JP:64078", name: "名古屋", count: 30 }
        ]
      });
      return;
    }
    if (cc === "SG") {
      await route.fulfill({ json: [{ code: "SG:104057", name: "新加坡", count: 33 }] });
      return;
    }
    await route.fulfill({ json: [{ code: "310100000000", name: "上海市", count: 120 }] });
  });
  await page.route("**/api/regions/counties**", async (route) => {
    await route.fulfill({
      json: [
        { code: "310101000000", name: "黄浦区" },
        { code: "310104000000", name: "徐汇区" }
      ]
    });
  });
  await page.route("**/api/location/reverse-geocode", async (route) => {
    await route.fulfill({
      json: {
        lng: 121.4,
        lat: 31.2,
        resolved: true,
        city: "上海市"
      }
    });
  });
  await page.route("**/api/arcades?**", async (route) => {
    const requestUrl = new URL(route.request().url());
    const pageNumber = Number(requestUrl.searchParams.get("page") ?? "1");
    const items = totalPages > 1 && pageNumber > 1 ? [ARCADES[2]] : firstPage;
    await route.fulfill({
      json: {
        items,
        page: pageNumber,
        page_size: 20,
        total: totalPages > 1 ? 21 : firstPage.length,
        total_pages: totalPages
      }
    });
  });
  // Details are served by the single merged-id route; a regression to the
  // composite route would hit an unmocked URL and fail loudly.
  await page.route("**/api/arcades/*", async (route) => {
    const rawId = new URL(route.request().url()).pathname.split("/").pop() ?? "";
    const detail = DETAILS[rawId];
    if (!detail) {
      await route.fulfill({ status: 404, json: { detail: "not found" } });
      return;
    }
    await route.fulfill({ json: detail });
  });
}

export type ChatApiMockOptions = {
  reply?: string;
  // Steps the server attaches to the user turn of the round (see ChatTurnStep).
  steps?: object[];
  // Steps already persisted while the run is still running (a mid-run reload).
  runningSteps?: object[];
  // "follow-stream": running until the mocked stream sent its terminal state.
  detailStatus?: "running" | "completed" | "follow-stream";
  // A number delays every detail response; an array delays by request index.
  detailDelayMs?: number | number[];
  sessionVisible?: boolean;
  // The session's stored thinking mode; defaults to the server's "medium".
  reasoningEffort?: "none" | "medium";
  // Server-side /api/chat/config capability; defaults to true.
  serverWebFetchEnabled?: boolean;
  serverWebSearchEnabled?: boolean;
  // Session storage mode returned by /api/capabilities; defaults to "memory" for remote-mocked specs.
  sessionStorage?: "client" | "memory" | "supabase";
};

export async function installChatApiMocks(page: Page, options: ChatApiMockOptions = {}) {
  const reply = options.reply ?? DEFAULT_REPLY;
  const detailStatus = options.detailStatus ?? "completed";
  let sessionVisible = options.sessionVisible ?? false;
  let detailCalls = 0;
  const userTurn = {
    role: "user",
    content: "给我一条到 Arcade One 的路线",
    created_at: "2026-04-15T00:00:00Z"
  };

  await page.route("**/api/capabilities", async (route) => {
    await route.fulfill({
      json: {
        session_storage: options.sessionStorage ?? "memory",
        llm_configured: true,
        amap_configured: true
      }
    });
  });
  await page.route("**/api/chat/config", async (route) => {
    const fetchEnabled = options.serverWebFetchEnabled ?? true;
    const searchEnabled = options.serverWebSearchEnabled ?? fetchEnabled;
    await route.fulfill({
      json: { web_fetch_enabled: fetchEnabled, web_search_enabled: searchEnabled }
    });
  });
  await page.route("**/api/chat/identity", async (route) => {
    await route.fulfill({ json: { authenticated: true } });
  });
  await page.route("**/api/chat/sessions/s_e2e", async (route) => {
    detailCalls += 1;
    const status = detailStatus !== "follow-stream"
      ? detailStatus
      : await page.evaluate(() => (window as any).__ARCADEGENT_SSE_TERMINAL__ === true)
        ? "completed"
        : "running";
    const delays = options.detailDelayMs;
    const delayMs = Array.isArray(delays) ? delays[Math.min(detailCalls - 1, delays.length - 1)] : delays;
    if (delayMs) {
      await new Promise((resolve) => setTimeout(resolve, delayMs));
    }
    const running = status === "running";
    await route.fulfill({
      json: {
        session_id: "s_e2e",
        intent: "navigate",
        active_subagent: "main_agent",
        status: running ? "running" : "completed",
        current_run: { run_id: E2E_RUN_ID, status },
        last_error: null,
        reply: running ? null : reply,
        shops: running ? [] : [ARCADES[0], ARCADES[2]],
        route: running ? null : CHAT_ROUTE,
        client_location: {
          lng: 121.4,
          lat: 31.2,
          accuracy_m: 25,
          city: "上海市",
          region_text: "上海市"
        },
        destination: running ? null : ARCADES[0],
        view_payload: running
          ? null
          : {
            version: 1,
            scene: "agent_route",
            title: "从当前位置前往 Arcade One"
          },
        turn_count: running ? 1 : 2,
        created_at: "2026-04-15T00:00:00Z",
        updated_at: "2026-04-15T00:00:10Z",
        reasoning_effort: options.reasoningEffort ?? "medium",
        turns: running
          ? [{ ...userTurn, steps: options.runningSteps ?? [] }]
          : [
            { ...userTurn, steps: options.steps ?? [] },
            {
              role: "assistant",
              content: reply,
              created_at: "2026-04-15T00:00:10Z"
            }
          ]
      }
    });
  });
  await page.route("**/api/chat/sessions?**", async (route) => {
    await route.fulfill({
      json: sessionVisible
        ? [
          {
            session_id: "s_e2e",
            title: "给我一条到 Arcade One 的路线",
            preview: "路线已经准备好了",
            intent: "navigate",
            status: "completed",
            turn_count: 2,
            created_at: "2026-04-15T00:00:00Z",
            updated_at: "2026-04-15T00:00:10Z"
          }
        ]
        : []
    });
  });
  await page.route("**/api/chat/sessions", async (route) => {
    sessionVisible = true;
    await route.fulfill({
      status: 202,
      json: {
        session_id: "s_e2e",
        run_id: E2E_RUN_ID,
        status: "running"
      }
    });
  });
  await page.route("**/api/location/reverse-geocode", async (route) => {
    await route.fulfill({
      json: {
        lng: 121.4,
        lat: 31.2,
        resolved: true,
        city: "上海市",
        region_text: "上海市"
      }
    });
  });
  // Voice input is off unless a test installs explicit speech mocks.
  await page.route("**/api/speech/config", async (route) => {
    await route.fulfill({
      json: { enabled: false, max_duration_seconds: 120, max_audio_bytes: 8 * 1024 * 1024 }
    });
  });

  return {
    detailCalls: () => detailCalls
  };
}

export type SpeechMockOptions = {
  enabled?: boolean;
  transcript?: string;
  failureStatus?: number;
  failureDetail?: string;
  maxDurationSeconds?: number;
};

// Records every upload so tests can assert the browser sent a recorded audio container.
export async function installSpeechMocks(page: Page, options: SpeechMockOptions = {}) {
  const uploads: Buffer[] = [];
  await page.route("**/api/speech/config", async (route) => {
    await route.fulfill({
      json: {
        enabled: options.enabled ?? true,
        max_duration_seconds: options.maxDurationSeconds ?? 120,
        max_audio_bytes: 8 * 1024 * 1024
      }
    });
  });
  await page.route("**/api/speech/transcriptions", async (route) => {
    const body = route.request().postDataBuffer();
    if (body) {
      uploads.push(body);
    }
    if (options.failureDetail) {
      await route.fulfill({
        status: options.failureStatus ?? 500,
        json: { detail: options.failureDetail }
      });
      return;
    }
    await route.fulfill({
      json: { text: options.transcript ?? "上海有哪些机厅", duration_ms: 1200 }
    });
  });
  return { uploads };
}

// Feed items carry their kind and state as data attributes.
export const feedItems = (page: Page) => page.getByTestId("chat-feed");
export const streamingReply = (page: Page) => page.locator('[data-kind="assistant"][data-streaming="true"]');
export const finalReply = (page: Page) => page.locator('[data-kind="assistant"][data-final="true"]');
export const intermediateReplies = (page: Page) =>
  page.locator('[data-kind="assistant"][data-final="false"][data-streaming="false"]');
export const toolRows = (page: Page) => page.locator('[data-kind="tool"]');
export const mapCards = (page: Page) => page.locator('[data-kind="map"]').getByRole("button", { name: /查看地图/ });
export const toolGroups = (page: Page) => page.getByTestId("tool-group");

// Opens every folded tool group.
export async function expandToolGroups(page: Page) {
  const folded = page.locator('[data-testid="tool-group"] > button[aria-expanded="false"]');
  while (await folded.count()) {
    await folded.first().click();
  }
}

// Opens the large map of the last map item of the feed.
export async function openMapPanel(page: Page) {
  await mapCards(page).last().click();
  await expect(page.getByTestId("map-panel")).toBeVisible();
}

export const CHAT_INPUT = "尽管问机厅相关问题";

export async function sendChat(page: Page, message = "给我一条到 Arcade One 的路线") {
  await page.goto("/");
  await page.getByPlaceholder(CHAT_INPUT).fill(message);
  await page.getByRole("button", { name: "发送" }).click();
}

// The run was handed over to history: the composer is released.
export async function waitForHandOver(page: Page) {
  await expect(page.getByTestId("run-indicator")).toHaveCount(0);
  await expect(page.getByPlaceholder(CHAT_INPUT)).toBeEnabled();
  await expect(streamingReply(page)).toHaveCount(0);
}

// Every session detail request fails, so the run cannot be handed over.
export async function failSessionDetail(page: Page) {
  await page.route("**/api/chat/sessions/s_e2e", async (route) => {
    await route.fulfill({ status: 500, body: "boom" });
  });
}

// Opens the row actions menu, then clicks its delete item; small screens open
// the drawer first.
export async function clickDeleteSession(page: Page) {
  const menu = page.getByRole("button", { name: "打开侧边栏" });
  if (await menu.isVisible()) {
    await menu.click();
  }
  await page.getByRole("button", { name: /会话操作/ }).first().click();
  await page.getByRole("menuitem", { name: "删除会话", exact: true }).click();
}
