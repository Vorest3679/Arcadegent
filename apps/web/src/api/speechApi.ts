import { buildUrl, fetchJson, postForm } from "./http";

export type SpeechConfig = {
  enabled: boolean;
  max_duration_seconds: number;
  max_audio_bytes: number;
};

export type SpeechTranscription = {
  text: string;
  duration_ms: number | null;
};

let configRequest: Promise<SpeechConfig> | null = null;

// Cached per page load; a failed probe is retried on the next composer mount.
export function getSpeechConfig(): Promise<SpeechConfig> {
  if (!configRequest) {
    configRequest = fetchJson<SpeechConfig>(buildUrl("/api/speech/config")).catch((error) => {
      configRequest = null;
      throw error;
    });
  }
  return configRequest;
}

function extensionFor(type: string): string {
  const normalized = type.toLowerCase();
  if (normalized.includes("webm")) {
    return "webm";
  }
  if (normalized.includes("ogg")) {
    return "ogg";
  }
  if (normalized.includes("mp4")) {
    return "mp4";
  }
  if (normalized.includes("wav")) {
    return "wav";
  }
  return "webm";
}

export function transcribeSpeech(
  audio: Blob,
  signal?: AbortSignal
): Promise<SpeechTranscription> {
  const form = new FormData();
  form.append("file", audio, `speech.${extensionFor(audio.type)}`);
  return postForm<SpeechTranscription>("/api/speech/transcriptions", form, { signal });
}
