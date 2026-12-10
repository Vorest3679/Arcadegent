import type { ArcadeSummary } from "../../types";

type ShopIdentity = Pick<ArcadeSummary, "id"> & { source_id?: number | null };

// The merged catalog gives every shop one integer id. Sessions saved before the
// merge only contain the old single-source `source_id`, whose value equals the
// merged id for BEMANICN shops.
export function shopIdOf(shop?: ShopIdentity | null): number | null {
  if (!shop) {
    return null;
  }
  if (typeof shop.id === "number") {
    return shop.id;
  }
  return typeof shop.source_id === "number" ? shop.source_id : null;
}
