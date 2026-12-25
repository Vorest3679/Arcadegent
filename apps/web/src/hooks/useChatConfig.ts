import { useEffect, useState } from "react";
import { getChatConfig } from "../api/sessionApi";
import { DEFAULT_IMAGE_LIMITS } from "../lib/chat/imageAttachments";
import type { ChatImageInputConfig } from "../types";

export type ChatCapabilities = {
  webFetchEnabled: boolean;
  webSearchEnabled: boolean;
  webToolsEnabled: boolean;
  imageInput: ChatImageInputConfig;
};

function normalizeImageInput(raw?: Partial<ChatImageInputConfig>): ChatImageInputConfig {
  if (!raw) {
    return DEFAULT_IMAGE_LIMITS;
  }
  const allowed = Array.isArray(raw.allowed_mime_types) && raw.allowed_mime_types.length > 0
    ? raw.allowed_mime_types
    : DEFAULT_IMAGE_LIMITS.allowed_mime_types;
  return {
    max_count: typeof raw.max_count === "number" && raw.max_count >= 1 ? raw.max_count : DEFAULT_IMAGE_LIMITS.max_count,
    max_bytes: typeof raw.max_bytes === "number" && raw.max_bytes >= 1024 ? raw.max_bytes : DEFAULT_IMAGE_LIMITS.max_bytes,
    max_total_bytes:
      typeof raw.max_total_bytes === "number" && raw.max_total_bytes >= 1024
        ? raw.max_total_bytes
        : DEFAULT_IMAGE_LIMITS.max_total_bytes,
    allowed_mime_types: allowed,
    allow_url: typeof raw.allow_url === "boolean" ? raw.allow_url : DEFAULT_IMAGE_LIMITS.allow_url
  };
}

// Loads optional chat tool availability once; failures hide the toggle so the
// composer stays usable without advertising an unconfigured feature.
export function useChatConfig(): ChatCapabilities | null {
  const [config, setConfig] = useState<ChatCapabilities | null>(null);

  useEffect(() => {
    let active = true;
    getChatConfig()
      .then((payload) => {
        if (active) {
          const webFetchEnabled = Boolean(payload.web_fetch_enabled);
          const webSearchEnabled = Boolean(payload.web_search_enabled);
          setConfig({
            webFetchEnabled,
            webSearchEnabled,
            webToolsEnabled: webFetchEnabled || webSearchEnabled,
            imageInput: normalizeImageInput(payload.image_input)
          });
        }
      })
      .catch(() => {
        if (active) {
          setConfig({
            webFetchEnabled: false,
            webSearchEnabled: false,
            webToolsEnabled: false,
            imageInput: DEFAULT_IMAGE_LIMITS
          });
        }
      });
    return () => {
      active = false;
    };
  }, []);

  return config;
}
