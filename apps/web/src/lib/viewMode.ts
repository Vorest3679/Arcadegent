import type { MouseEvent } from "react";
import type { AppRoute, ViewMode } from "../types";

const VIEW_MODE_PATHS: Record<ViewMode, string> = {
  chat: "/",
  arcades: "/arcades"
};

const CHAT_SESSION_PATH = "/session";
const SESSION_ID_MAX_LENGTH = 128;

export function arcadeDetailPath(shopId: number): string {
  return `/arcade/${encodeURIComponent(String(shopId))}`;
}

export function chatSessionPath(sessionId: string): string {
  return `${CHAT_SESSION_PATH}?session_id=${encodeURIComponent(sessionId)}`;
}

function readSessionIdFromSearch(search: string): string | null {
  const raw = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search).get("session_id");
  const sessionId = raw?.trim();
  return sessionId && sessionId.length <= SESSION_ID_MAX_LENGTH ? sessionId : null;
}

export function viewModeForRoute(route: AppRoute): ViewMode {
  return route.view === "chat" ? "chat" : "arcades";
}

function parsePositiveShopId(raw: string): number | null {
  if (!/^\d+$/.test(raw)) {
    return null;
  }
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export function readRouteFromPath(pathname: string, search = ""): AppRoute {
  const detailMatch = pathname.match(/^\/arcade\/([^/]+)\/?$/);
  if (detailMatch) {
    let rawShopId = detailMatch[1];
    try {
      rawShopId = decodeURIComponent(rawShopId);
    } catch {
      // Keep the raw segment when malformed percent-encoding appears in the URL.
    }
    return {
      view: "arcade_detail",
      shopId: parsePositiveShopId(rawShopId),
      rawShopId
    };
  }
  if (pathname === VIEW_MODE_PATHS.arcades || pathname.startsWith(`${VIEW_MODE_PATHS.arcades}/`)) {
    return { view: "arcades" };
  }
  if (pathname === CHAT_SESSION_PATH || pathname === `${CHAT_SESSION_PATH}/`) {
    return { view: "chat", sessionId: readSessionIdFromSearch(search) };
  }
  return { view: "chat" };
}

export function readInitialRoute(): AppRoute {
  if (typeof window === "undefined") {
    return { view: "chat" };
  }
  return readRouteFromPath(window.location.pathname, window.location.search);
}

export function pathForRoute(route: AppRoute): string {
  if (route.view === "chat") {
    return route.sessionId ? chatSessionPath(route.sessionId) : VIEW_MODE_PATHS.chat;
  }
  if (route.view === "arcade_detail") {
    return route.shopId !== null
      ? arcadeDetailPath(route.shopId)
      : `/arcade/${encodeURIComponent(route.rawShopId)}`;
  }
  return VIEW_MODE_PATHS[route.view];
}

export function syncRouteInUrl(route: AppRoute, options: { replace?: boolean } = {}): void {
  if (typeof window === "undefined") {
    return;
  }
  const url = new URL(window.location.href);
  const routePath = pathForRoute(route);
  const queryIndex = routePath.indexOf("?");
  url.pathname = queryIndex === -1 ? routePath : routePath.slice(0, queryIndex);
  url.search = queryIndex === -1 ? "" : routePath.slice(queryIndex);
  const nextHref = `${url.pathname}${url.search}${url.hash}`;
  const currentHref = `${window.location.pathname}${window.location.search}${window.location.hash}`;
  if (nextHref !== currentHref) {
    const action = options.replace ? "replaceState" : "pushState";
    window.history[action]({}, "", nextHref);
  }
}

export function readViewModeFromPath(pathname: string): ViewMode {
  return viewModeForRoute(readRouteFromPath(pathname));
}

export function readInitialViewMode(): ViewMode {
  return viewModeForRoute(readInitialRoute());
}

export function syncViewModeInUrl(viewMode: ViewMode, options: { replace?: boolean } = {}): void {
  syncRouteInUrl({ view: viewMode }, options);
}

export function isPlainLeftClick(event: MouseEvent): boolean {
  return (
    event.button === 0
    && !event.metaKey
    && !event.ctrlKey
    && !event.shiftKey
    && !event.altKey
  );
}
