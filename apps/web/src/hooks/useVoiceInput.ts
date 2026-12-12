import { useCallback, useEffect, useRef, useState } from "react";
import { transcribeSpeech } from "../api/speechApi";
import { toUserErrorText } from "../lib/errorText";
import { startVoiceRecorder, VoiceRecorder, VoiceRecorderError, type RecordedVoice } from "../lib/voiceRecorder";

export type VoicePhase = "idle" | "starting" | "recording" | "transcribing" | "error";

export type VoiceInput = {
  phase: VoicePhase;
  message: string | null;
  active: boolean;
  start: () => Promise<void>;
  stop: () => void;
  cancel: () => void;
};

type VoiceInputOptions = {
  enabled: boolean;
  disabled: boolean;
  maxDurationSeconds: number;
  onTranscript: (text: string) => void;
};

const MIN_RECORDING_MS = 400;
const ERROR_VISIBLE_MS = 6_000;
const DEFAULT_MAX_DURATION_SECONDS = 120;

// Push-to-talk state machine: press starts capture, release uploads and fills
// the composer. Errors stay in the composer status area for a few seconds.
export function useVoiceInput(options: VoiceInputOptions): VoiceInput {
  const optionsRef = useRef(options);
  optionsRef.current = options;

  const [state, setState] = useState<{ phase: VoicePhase; message: string | null }>({
    phase: "idle",
    message: null
  });
  const phaseRef = useRef<VoicePhase>("idle");
  const mountedRef = useRef(true);
  const pressedRef = useRef(false);
  const startingRef = useRef(false);
  const recorderRef = useRef<VoiceRecorder | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const operationRef = useRef(0);
  const errorTimerRef = useRef<number | null>(null);

  const update = useCallback((phase: VoicePhase, message: string | null = null) => {
    phaseRef.current = phase;
    if (mountedRef.current) {
      setState({ phase, message });
    }
  }, []);

  const clearErrorTimer = useCallback(() => {
    if (errorTimerRef.current !== null) {
      window.clearTimeout(errorTimerRef.current);
      errorTimerRef.current = null;
    }
  }, []);

  const showError = useCallback(
    (message: string) => {
      if (!mountedRef.current) {
        return;
      }
      clearErrorTimer();
      update("error", message);
      errorTimerRef.current = window.setTimeout(() => {
        errorTimerRef.current = null;
        if (mountedRef.current && phaseRef.current === "error") {
          update("idle");
        }
      }, ERROR_VISIBLE_MS);
    },
    [clearErrorTimer, update]
  );

  const finishRecording = useCallback(async () => {
    pressedRef.current = false;
    const recorder = recorderRef.current;
    if (!recorder) {
      // The microphone request is still pending; start() discards it.
      return;
    }
    recorderRef.current = null;
    const operation = operationRef.current;
    // MediaRecorder flushes its final chunk asynchronously; block new captures
    // and show the transcribing state while that is in flight.
    update("transcribing");
    let recorded: RecordedVoice | null = null;
    try {
      recorded = await recorder.stop();
    } catch {
      recorded = null;
    }
    if (!mountedRef.current || operationRef.current !== operation) {
      return;
    }
    if (!recorded) {
      showError("没有采集到音频，请检查麦克风后重试。");
      return;
    }
    if (recorded.durationMs < MIN_RECORDING_MS) {
      showError("录音时间太短，请按住多说一会儿。");
      return;
    }
    const controller = new AbortController();
    controllerRef.current = controller;
    try {
      const result = await transcribeSpeech(recorded.blob, controller.signal);
      const text = result.text.trim();
      if (controller.signal.aborted || !mountedRef.current) {
        return;
      }
      if (!text) {
        showError("没有识别到内容，请靠近麦克风重试。");
        return;
      }
      optionsRef.current.onTranscript(text);
      update("idle");
    } catch (error) {
      if (!controller.signal.aborted) {
        showError(toUserErrorText(error, "语音识别失败，请稍后重试。"));
      }
    } finally {
      if (controllerRef.current === controller) {
        controllerRef.current = null;
      }
    }
  }, [showError, update]);

  const stop = useCallback(() => {
    void finishRecording();
  }, [finishRecording]);

  const start = useCallback(async () => {
    const current = optionsRef.current;
    if (
      !current.enabled ||
      current.disabled ||
      startingRef.current ||
      recorderRef.current !== null ||
      phaseRef.current === "transcribing"
    ) {
      return;
    }
    pressedRef.current = true;
    startingRef.current = true;
    clearErrorTimer();
    update("starting");
    try {
      const configured = optionsRef.current.maxDurationSeconds;
      const maxDurationSeconds =
        Number.isFinite(configured) && configured > 0
          ? configured
          : DEFAULT_MAX_DURATION_SECONDS;
      const recorder = await startVoiceRecorder({
        maxDurationSeconds,
        onLimit: () => {
          // Capture stopped itself at the provider's duration limit.
          void finishRecording();
        }
      });
      if (!pressedRef.current || !mountedRef.current || !optionsRef.current.enabled) {
        recorder.cancel();
        if (mountedRef.current) {
          update("idle");
        }
        return;
      }
      recorderRef.current = recorder;
      update("recording");
    } catch (error) {
      pressedRef.current = false;
      showError(
        error instanceof VoiceRecorderError ? error.message : "无法启动麦克风，请重试。"
      );
    } finally {
      startingRef.current = false;
    }
  }, [clearErrorTimer, finishRecording, showError, update]);

  const cancel = useCallback(() => {
    operationRef.current += 1;
    pressedRef.current = false;
    clearErrorTimer();
    controllerRef.current?.abort();
    controllerRef.current = null;
    const recorder = recorderRef.current;
    recorderRef.current = null;
    recorder?.cancel();
    update("idle");
  }, [clearErrorTimer, update]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (errorTimerRef.current !== null) {
        window.clearTimeout(errorTimerRef.current);
        errorTimerRef.current = null;
      }
      controllerRef.current?.abort();
      controllerRef.current = null;
      recorderRef.current?.cancel();
      recorderRef.current = null;
    };
  }, []);

  return {
    phase: state.phase,
    message: state.message,
    active: state.phase === "starting" || state.phase === "recording" || state.phase === "transcribing",
    start,
    stop,
    cancel
  };
}
