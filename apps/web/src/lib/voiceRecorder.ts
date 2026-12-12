// Microphone capture for voice input.
//
// The browser records a compressed container (WebM/Opus where available,
// MP4/AAC on Safari) and the backend transcodes it to the ASR WAV format. This
// keeps uploads an order of magnitude smaller than raw 16 kHz PCM.

const MIME_CANDIDATES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/ogg;codecs=opus",
  "audio/mp4;codecs=mp4a.40.2",
  "audio/mp4"
] as const;

// Speech is intelligible at low bit rates; this keeps a two-minute clip small.
const PREFERRED_BITS_PER_SECOND = 32_000;

export class VoiceRecorderError extends Error {}

type RecorderOptions = {
  /** Clips stop collecting at this duration; onLimit fires once. */
  maxDurationSeconds: number;
  onLimit: () => void;
};

type RecorderSession = {
  recorder: MediaRecorder;
  stream: MediaStream;
  chunks: Blob[];
  startedAt: number;
  limitTimer: number | null;
};

export type RecordedVoice = {
  blob: Blob;
  durationMs: number;
};

function microphoneErrorCopy(error: unknown): string {
  const name = error instanceof DOMException ? error.name : "";
  switch (name) {
    case "NotAllowedError":
    case "SecurityError":
      return "麦克风权限被拒绝，请在浏览器设置中允许后重试。";
    case "NotFoundError":
    case "DevicesNotFoundError":
      return "未检测到麦克风设备。";
    case "NotReadableError":
    case "TrackStartError":
      return "麦克风被其他应用占用，请关闭后重试。";
    case "OverconstrainedError":
      return "当前麦克风不支持所需的录音参数。";
    default:
      return "无法启动麦克风，请检查设备后重试。";
  }
}

function pickMimeType(): string | undefined {
  if (typeof MediaRecorder.isTypeSupported !== "function") {
    return undefined;
  }
  return MIME_CANDIDATES.find((type) => MediaRecorder.isTypeSupported(type));
}

function mergeChunks(chunks: Blob[], mimeType: string): Blob {
  return new Blob(chunks, { type: mimeType });
}

export async function startVoiceRecorder(options: RecorderOptions): Promise<VoiceRecorder> {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    throw new VoiceRecorderError("当前浏览器不支持录音，请使用文本输入。");
  }

  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true
      }
    });
  } catch (error) {
    throw new VoiceRecorderError(microphoneErrorCopy(error));
  }

  const mimeType = pickMimeType();
  let recorder: MediaRecorder;
  try {
    recorder = mimeType
      ? new MediaRecorder(stream, {
          mimeType,
          audioBitsPerSecond: PREFERRED_BITS_PER_SECOND
        })
      : new MediaRecorder(stream);
  } catch {
    // Some browsers reject the bitrate hint; fall back to their defaults.
    try {
      recorder = new MediaRecorder(stream);
    } catch {
      stream.getTracks().forEach((track) => track.stop());
      throw new VoiceRecorderError("无法启动录音，请重试。");
    }
  }

  const chunks: Blob[] = [];
  const startedAt = performance.now();
  recorder.addEventListener("dataavailable", (event) => {
    if (event.data.size > 0) {
      chunks.push(event.data);
    }
  });

  // Stop a little early so container padding never pushes the clip over the
  // backend's duration limit.
  const maxDurationMs = Math.max(1, options.maxDurationSeconds) * 1000;
  const limitTimer = window.setTimeout(() => {
    if (recorder.state === "recording") {
      options.onLimit();
    }
  }, Math.max(100, maxDurationMs - 100));

  try {
    recorder.start();
  } catch {
    window.clearTimeout(limitTimer);
    stream.getTracks().forEach((track) => track.stop());
    throw new VoiceRecorderError("无法启动录音，请重试。");
  }

  return new VoiceRecorder({ recorder, stream, chunks, startedAt, limitTimer });
}

export class VoiceRecorder {
  private readonly session: RecorderSession;
  private released = false;

  constructor(session: RecorderSession) {
    this.session = session;
  }

  /** Stop capture, release the microphone and return the compressed recording. */
  async stop(): Promise<RecordedVoice | null> {
    if (this.released) {
      return null;
    }
    this.released = true;
    const { recorder, stream, chunks, startedAt, limitTimer } = this.session;
    if (limitTimer !== null) {
      window.clearTimeout(limitTimer);
    }
    const durationMs = Math.max(0, Math.round(performance.now() - startedAt));
    const blob = await new Promise<Blob>((resolve) => {
      const finish = () => resolve(mergeChunks(chunks, recorder.mimeType));
      if (recorder.state === "inactive") {
        finish();
        return;
      }
      recorder.addEventListener("stop", finish, { once: true });
      recorder.stop();
    });
    stream.getTracks().forEach((track) => track.stop());
    if (blob.size === 0) {
      return null;
    }
    return { blob, durationMs };
  }

  /** Stop capture and discard everything, e.g. when the press was too short. */
  cancel(): void {
    if (this.released) {
      return;
    }
    this.released = true;
    const { recorder, stream, limitTimer } = this.session;
    if (limitTimer !== null) {
      window.clearTimeout(limitTimer);
    }
    if (recorder.state !== "inactive") {
      recorder.stop();
    }
    stream.getTracks().forEach((track) => track.stop());
  }
}
