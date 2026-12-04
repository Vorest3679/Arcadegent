import { create } from "zustand";
import { readInitialRoute, syncRouteInUrl, viewModeForRoute } from "../lib/viewMode";
import type { AppRoute, ViewMode } from "../types";

const initialRoute = readInitialRoute();

// View-level state only; chat session state lives in sessionStore.
type AppStore = {
  route: AppRoute;
  viewMode: ViewMode;
  sidebarOpen: boolean;
  inputValue: string;
  navigate: (route: AppRoute, options?: { replace?: boolean; syncUrl?: boolean }) => void;
  setViewMode: (viewMode: ViewMode, options?: { replace?: boolean; syncUrl?: boolean }) => void;
  openArcadeDetail: (shopId: number, options?: { replace?: boolean }) => void;
  setSidebarOpen: (open: boolean) => void;
  toggleSidebar: () => void;
  setInputValue: (value: string) => void;
};

export const useAppStore = create<AppStore>((set) => ({
  route: initialRoute,
  viewMode: viewModeForRoute(initialRoute),
  sidebarOpen: false,
  inputValue: "",
  navigate: (route, options = {}) => {
    if (options.syncUrl !== false) {
      syncRouteInUrl(route, { replace: options.replace });
    }
    set({ route, viewMode: viewModeForRoute(route) });
  },
  setViewMode: (viewMode, options = {}) => {
    const route: AppRoute = { view: viewMode };
    if (options.syncUrl !== false) {
      syncRouteInUrl(route, { replace: options.replace });
    }
    set({ route, viewMode });
  },
  openArcadeDetail: (shopId, options = {}) => {
    const route: AppRoute = { view: "arcade_detail", shopId, rawShopId: String(shopId) };
    syncRouteInUrl(route, { replace: options.replace });
    set({ route, viewMode: "arcades", sidebarOpen: false });
  },
  setSidebarOpen: (sidebarOpen) => set({ sidebarOpen }),
  toggleSidebar: () => set((state) => ({ sidebarOpen: !state.sidebarOpen })),
  setInputValue: (inputValue) => set({ inputValue })
}));
