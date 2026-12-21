import { useEffect, useState } from "react";
import { getChatConfig } from "../api/sessionApi";

export type ChatCapabilities = {
  webFetchEnabled: boolean;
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
          setConfig({ webFetchEnabled: Boolean(payload.web_fetch_enabled) });
        }
      })
      .catch(() => {
        if (active) {
          setConfig({ webFetchEnabled: false });
        }
      });
    return () => {
      active = false;
    };
  }, []);

  return config;
}
