import { useEffect, useState } from "react";
import { getSpeechConfig } from "../api/speechApi";

export type SpeechConfig = {
  enabled: boolean;
  maxDurationSeconds: number;
};

export const DEFAULT_VOICE_MAX_SECONDS = 120;

// Loads the backend speech capability once; a failed request is treated as
// "voice disabled" so the composer keeps working with text only.
export function useSpeechConfig(): SpeechConfig | null {
  const [speech, setSpeech] = useState<SpeechConfig | null>(null);

  useEffect(() => {
    let active = true;
    getSpeechConfig()
      .then((config) => {
        if (active) {
          setSpeech({
            enabled: config.enabled,
            maxDurationSeconds: config.max_duration_seconds
          });
        }
      })
      .catch(() => {
        if (active) {
          setSpeech({ enabled: false, maxDurationSeconds: DEFAULT_VOICE_MAX_SECONDS });
        }
      });
    return () => {
      active = false;
    };
  }, []);

  return speech;
}
