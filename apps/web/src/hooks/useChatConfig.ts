import { useEffect, useState } from "react";
import { getChatConfig } from "../api/sessionApi";

export type ChatCapabilities = {
  webFetchEnabled: boolean;
  webSearchEnabled: boolean;
  webToolsEnabled: boolean;
};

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
            webToolsEnabled: webFetchEnabled || webSearchEnabled
          });
        }
      })
      .catch(() => {
        if (active) {
          setConfig({
            webFetchEnabled: false,
            webSearchEnabled: false,
            webToolsEnabled: false
          });
        }
      });
    return () => {
      active = false;
    };
  }, []);

  return config;
}
