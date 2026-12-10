/*
Shared SVG & DOM builders for map markers (shop location pins and route
origin/destination markers), used by both AMap and MapLibre hooks so both
engines share one consistent visual language.
*/
import type { ArcadeSummary } from "../../types";
import { shopIdOf } from "../arcade/shopId";

let svgUidCounter = 0;

function nextSvgUid(prefix: string): string {
  svgUidCounter += 1;
  return `${prefix}-${svgUidCounter}`;
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// Smooth teardrop silhouette centered at x=20 with tip at (20, 41.5).
const TEARDROP_PATH =
  "M20 4C12.27 4 6 10.27 6 18C6 27.45 16.35 38.4 19.16 41.35C19.62 41.83 20.38 41.83 20.84 41.35C23.65 38.4 34 27.45 34 18C34 10.27 27.73 4 20 4Z";

// Subtle top highlight arc inside the teardrop head for dimensional sheen.
const TEARDROP_SHEEN_PATH = "M10.5 14.8C11.6 10.2 15.4 7.1 20 7.1C24.6 7.1 28.4 10.2 29.5 14.8";

export function buildShopMarkerSvg(selected: boolean): string {
  const gradId = nextSvgUid("ag-shop-pin");
  const topColor = selected ? "#F9B43E" : "#2EB098";
  const midColor = selected ? "#E47D18" : "#1D8975";
  const bottomColor = selected ? "#C85D0C" : "#156C5C";
  const shadowFill = selected ? "rgba(146, 68, 10, 0.28)" : "rgba(15, 58, 49, 0.24)";
  const ringRadius = selected ? 7.4 : 6.8;
  const ringFill = selected ? "rgba(255, 255, 255, 0.22)" : "rgba(255, 255, 255, 0.18)";
  const dotRadius = selected ? 4.8 : 4.4;

  return `
    <svg class="map-pin-svg" viewBox="0 0 40 48" fill="none" aria-hidden="true" focusable="false">
      <defs>
        <linearGradient id="${gradId}" x1="20" y1="4" x2="20" y2="42" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="${topColor}" />
          <stop offset="58%" stop-color="${midColor}" />
          <stop offset="100%" stop-color="${bottomColor}" />
        </linearGradient>
      </defs>
      <ellipse cx="20" cy="44.8" rx="6.2" ry="2.2" fill="${shadowFill}" />
      <path
        d="${TEARDROP_PATH}"
        fill="url(#${gradId})"
        stroke="#FFFFFF"
        stroke-width="2.6"
        stroke-linejoin="round"
        paint-order="stroke"
      />
      <path
        d="${TEARDROP_SHEEN_PATH}"
        stroke="rgba(255, 255, 255, 0.28)"
        stroke-width="1.15"
        stroke-linecap="round"
      />
      <circle cx="20" cy="18" r="${ringRadius}" fill="${ringFill}" />
      <circle cx="20" cy="18" r="${dotRadius}" fill="#FFFFFF" />
    </svg>
  `;
}

export function buildAmapShopMarkerHtml(shop: ArcadeSummary, selected: boolean): string {
  const shopId = escapeHtml(String(shopIdOf(shop) ?? "legacy"));
  const safeName = escapeHtml(shop.name);
  const pulse = selected ? `<span class="map-pin-pulse" aria-hidden="true"></span>` : "";
  return `
    <button
      type="button"
      class="amap-shop-marker${selected ? " is-selected" : ""}"
      data-testid="map-marker-${shopId}"
      data-shop-id="${shopId}"
      aria-label="${safeName}"
      title="${safeName}"
    >
      ${pulse}
      <span class="map-pin-visual">${buildShopMarkerSvg(selected)}</span>
    </button>
  `;
}

export function createMapLibreShopMarkerElement(shop: ArcadeSummary, selected: boolean): HTMLButtonElement {
  // Keep transforms off the root element because MapLibre positions markers
  // with inline `transform: translate(...)` on the root node.
  const wrapper = document.createElement("button");
  wrapper.type = "button";
  wrapper.className = "maplibre-shop-marker-wrap";
  wrapper.dataset.testid = `map-marker-${shopIdOf(shop) ?? "legacy"}`;
  wrapper.dataset.shopId = String(shopIdOf(shop) ?? "");
  wrapper.setAttribute("aria-label", shop.name);
  wrapper.title = shop.name;

  const pin = document.createElement("span");
  pin.className = `maplibre-shop-marker${selected ? " is-selected" : ""}`;
  pin.innerHTML = `${selected ? `<span class="map-pin-pulse" aria-hidden="true"></span>` : ""}<span class="map-pin-visual">${buildShopMarkerSvg(selected)}</span>`;
  wrapper.appendChild(pin);
  return wrapper;
}

export type RoutePinKind = "origin" | "destination";

function buildOriginPinInnerHtml(): string {
  const gradId = nextSvgUid("ag-route-origin");
  const haloId = nextSvgUid("ag-route-origin-halo");
  return `
    <svg class="map-route-pin-svg" viewBox="0 0 40 40" fill="none" aria-hidden="true" focusable="false">
      <defs>
        <radialGradient id="${haloId}" cx="20" cy="20" r="19" gradientUnits="userSpaceOnUse">
          <stop offset="58%" stop-color="#14967f" stop-opacity="0.28" />
          <stop offset="100%" stop-color="#14967f" stop-opacity="0" />
        </radialGradient>
        <linearGradient id="${gradId}" x1="20" y1="8" x2="20" y2="32" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#28B298" />
          <stop offset="100%" stop-color="#147563" />
        </linearGradient>
      </defs>
      <circle cx="20" cy="20" r="19" fill="url(#${haloId})" />
      <circle cx="20" cy="20" r="13.5" fill="#FFFFFF" />
      <circle cx="20" cy="20" r="11" fill="url(#${gradId})" />
      <circle cx="20" cy="20" r="10.1" stroke="rgba(255, 255, 255, 0.28)" stroke-width="0.9" />
    </svg>
    <span class="map-route-pin-label">起</span>
  `;
}

function buildDestinationPinInnerHtml(): string {
  const gradId = nextSvgUid("ag-route-dest");
  const haloId = nextSvgUid("ag-route-dest-halo");
  return `
    <svg class="map-route-pin-svg" viewBox="0 0 40 48" fill="none" aria-hidden="true" focusable="false">
      <defs>
        <radialGradient id="${haloId}" cx="20" cy="44.2" r="6.8" gradientUnits="userSpaceOnUse">
          <stop offset="35%" stop-color="#E47D18" stop-opacity="0.34" />
          <stop offset="100%" stop-color="#E47D18" stop-opacity="0" />
        </radialGradient>
        <linearGradient id="${gradId}" x1="20" y1="3.5" x2="20" y2="41.5" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#F9B43E" />
          <stop offset="58%" stop-color="#E47D18" />
          <stop offset="100%" stop-color="#C85D0C" />
        </linearGradient>
      </defs>
      <circle cx="20" cy="44.2" r="6.8" fill="url(#${haloId})" />
      <circle cx="20" cy="44.2" r="2.7" fill="#FFFFFF" stroke="#D86E13" stroke-width="1.7" />
      <path
        d="${TEARDROP_PATH}"
        fill="url(#${gradId})"
        stroke="#FFFFFF"
        stroke-width="2.6"
        stroke-linejoin="round"
        paint-order="stroke"
      />
      <path
        d="${TEARDROP_SHEEN_PATH}"
        stroke="rgba(255, 255, 255, 0.28)"
        stroke-width="1.15"
        stroke-linecap="round"
      />
    </svg>
    <span class="map-route-pin-label">终</span>
  `;
}

export function buildAmapRoutePinHtml(kind: RoutePinKind): string {
  const isOrigin = kind === "origin";
  const label = isOrigin ? "起点" : "终点";
  const inner = isOrigin ? buildOriginPinInnerHtml() : buildDestinationPinInnerHtml();
  return `<span class="amap-route-pin ${isOrigin ? "is-origin" : "is-destination"}" aria-label="${label}">${inner}</span>`;
}

export function createMapLibreRoutePinElement(kind: RoutePinKind): HTMLSpanElement {
  const isOrigin = kind === "origin";
  const wrapper = document.createElement("span");
  wrapper.className = `maplibre-route-pin-wrap ${isOrigin ? "is-origin" : "is-destination"}`;
  wrapper.setAttribute("aria-label", isOrigin ? "起点" : "终点");

  const pin = document.createElement("span");
  pin.className = `maplibre-route-pin ${isOrigin ? "is-origin" : "is-destination"}`;
  pin.innerHTML = isOrigin ? buildOriginPinInnerHtml() : buildDestinationPinInnerHtml();
  wrapper.appendChild(pin);
  return wrapper;
}
