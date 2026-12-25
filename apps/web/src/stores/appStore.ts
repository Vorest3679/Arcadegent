import { create } from "zustand";
import { totalImageBytes } from "../lib/chat/imageAttachments";
import { readInitialRoute, syncRouteInUrl, viewModeForRoute } from "../lib/viewMode";
import type { AppRoute, PendingChatImage, ViewMode } from "../types";

const initialRoute = readInitialRoute();

export type CommitPendingImageResult =
  | "added"
  | "stale"
  | "count_limit"
  | "total_bytes_limit"
  | "duplicate";

// View-level state only; chat session state lives in sessionStore.
type AppStore = {
  route: AppRoute;
  viewMode: ViewMode;
  sidebarOpen: boolean;
  inputValue: string;
  pendingImages: PendingChatImage[];
  // Monotonic token incremented whenever the draft's attachment scope resets
  // (new session, session switch, submit clear), so late async image decodes
  // cannot leak attachments into a different session.
  pendingImagesGeneration: number;
  navigate: (route: AppRoute, options?: { replace?: boolean; syncUrl?: boolean }) => void;
  setViewMode: (viewMode: ViewMode, options?: { replace?: boolean; syncUrl?: boolean }) => void;
  openArcadeDetail: (shopId: number, options?: { replace?: boolean }) => void;
  setSidebarOpen: (open: boolean) => void;
  toggleSidebar: () => void;
  setInputValue: (value: string) => void;
  setPendingImages: (images: PendingChatImage[]) => void;
  commitPendingImage: (
    generation: number,
    image: PendingChatImage,
    limits: { maxCount: number; maxTotalBytes: number }
  ) => CommitPendingImageResult;
  removePendingImage: (id: string) => void;
  clearPendingImages: () => void;
};

export const useAppStore = create<AppStore>((set) => ({
  route: initialRoute,
  viewMode: viewModeForRoute(initialRoute),
  sidebarOpen: false,
  inputValue: "",
  pendingImages: [],
  pendingImagesGeneration: 0,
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
  setInputValue: (inputValue) => set({ inputValue }),
  setPendingImages: (pendingImages) =>
    set((state) => ({
      pendingImages,
      pendingImagesGeneration: state.pendingImagesGeneration + 1
    })),
  commitPendingImage: (generation, image, limits) => {
    let outcome: CommitPendingImageResult = "stale";
    set((state) => {
      if (state.pendingImagesGeneration !== generation) {
        outcome = "stale";
        return state;
      }
      if (image.size_bytes == null && state.pendingImages.some((item) => item.url === image.url)) {
        outcome = "duplicate";
        return state;
      }
      if (state.pendingImages.length >= limits.maxCount) {
        outcome = "count_limit";
        return state;
      }
      const nextBytes = totalImageBytes(state.pendingImages) + (image.size_bytes ?? 0);
      if (nextBytes > limits.maxTotalBytes) {
        outcome = "total_bytes_limit";
        return state;
      }
      outcome = "added";
      return { pendingImages: [...state.pendingImages, image] };
    });
    return outcome;
  },
  removePendingImage: (id) =>
    set((state) => ({ pendingImages: state.pendingImages.filter((item) => item.id !== id) })),
  clearPendingImages: () =>
    set((state) => ({
      pendingImages: [],
      pendingImagesGeneration: state.pendingImagesGeneration + 1
    }))
}));
