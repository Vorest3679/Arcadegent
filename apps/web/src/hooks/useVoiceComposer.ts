import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent
} from "react";
import { useSpeechConfig, DEFAULT_VOICE_MAX_SECONDS } from "./useSpeechConfig";
import { useVoiceInput, type VoiceInput } from "./useVoiceInput";

export type ComposerMode = "text" | "voice";

// Microphone capture needs getUserMedia and MediaRecorder in a secure context
// (HTTPS or localhost).
function microphoneAvailable(): boolean {
  return (
    typeof navigator !== "undefined" &&
    typeof MediaRecorder !== "undefined" &&
    Boolean(navigator.mediaDevices?.getUserMedia) &&
    (typeof window === "undefined" || window.isSecureContext)
  );
}

const MICROPHONE_AVAILABLE = microphoneAvailable();

export type VoiceComposer = {
  voice: VoiceInput;
  voiceMode: boolean;
  voiceInProgress: boolean;
  capturing: boolean;
  configLoaded: boolean;
  speechEnabled: boolean;
  microphoneAvailable: boolean;
  toggleDisabled: boolean;
  toggleMode: () => void;
  onVoicePressStart: (event: ReactPointerEvent<HTMLButtonElement>) => void;
  onVoicePressEnd: (event: ReactPointerEvent<HTMLButtonElement>) => void;
};

type UseVoiceComposerOptions = {
  busy: boolean;
  onTranscript: (text: string) => void;
  /** Focus management after a mode switch, including the automatic return to text. */
  onModeChange?: (mode: ComposerMode) => void;
};

// Composer-level voice interaction: text/voice mode, push-to-talk gestures,
// the Space shortcut, and the return to text input after a transcript.
export function useVoiceComposer({
  busy,
  onTranscript,
  onModeChange
}: UseVoiceComposerOptions): VoiceComposer {
  const config = useSpeechConfig();
  const speechEnabled = config?.enabled ?? false;
  const [inputMode, setInputMode] = useState<ComposerMode>("text");

  const onTranscriptRef = useRef(onTranscript);
  onTranscriptRef.current = onTranscript;
  const onModeChangeRef = useRef(onModeChange);
  onModeChangeRef.current = onModeChange;

  const voice = useVoiceInput({
    enabled: speechEnabled,
    disabled: busy,
    maxDurationSeconds: config?.maxDurationSeconds ?? DEFAULT_VOICE_MAX_SECONDS,
    onTranscript: (text) => {
      onTranscriptRef.current(text);
      // The transcript belongs in the text field, so leave voice mode.
      setInputMode("text");
      onModeChangeRef.current?.("text");
    }
  });
  const voiceInProgress =
    voice.phase === "starting" || voice.phase === "recording" || voice.phase === "transcribing";
  const capturing = voice.phase === "starting" || voice.phase === "recording";
  const voiceMode = inputMode === "voice" && speechEnabled && MICROPHONE_AVAILABLE;
  const toggleDisabled =
    config === null || busy || voiceInProgress || !MICROPHONE_AVAILABLE;

  const inputModeRef = useRef(inputMode);
  inputModeRef.current = inputMode;
  const toggleDisabledRef = useRef(toggleDisabled);
  toggleDisabledRef.current = toggleDisabled;

  const toggleMode = useCallback(() => {
    if (toggleDisabledRef.current) {
      return;
    }
    const next: ComposerMode = inputModeRef.current === "voice" ? "text" : "voice";
    setInputMode(next);
    onModeChangeRef.current?.(next);
  }, []);

  // In voice mode Space is push-to-talk when focus is not inside a form control
  // or another interactive element. The focused hold-to-talk button has its own
  // keyboard handler.
  useEffect(() => {
    if (!speechEnabled || inputMode !== "voice") {
      return;
    }
    function spaceBelongsToVoice(target: EventTarget | null): boolean {
      if (!(target instanceof HTMLElement)) {
        return true;
      }
      if (
        target instanceof HTMLInputElement ||
        target instanceof HTMLSelectElement ||
        target instanceof HTMLTextAreaElement
      ) {
        return false;
      }
      if (
        target.isContentEditable ||
        target.closest("button, a, [role='button'], [role='textbox']")
      ) {
        return false;
      }
      return true;
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.code !== "Space" || !spaceBelongsToVoice(event.target)) {
        return;
      }
      if (
        event.repeat ||
        event.isComposing ||
        // keyCode 229 covers IME interception where isComposing lags.
        event.keyCode === 229 ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey ||
        event.shiftKey ||
        event.defaultPrevented ||
        busy ||
        (voice.phase !== "idle" && voice.phase !== "error")
      ) {
        return;
      }
      event.preventDefault();
      void voice.start();
    }
    function handleKeyUp(event: KeyboardEvent) {
      if (event.code === "Space") {
        voice.stop();
      }
    }
    window.addEventListener("keydown", handleKeyDown, true);
    window.addEventListener("keyup", handleKeyUp, true);
    return () => {
      window.removeEventListener("keydown", handleKeyDown, true);
      window.removeEventListener("keyup", handleKeyUp, true);
    };
  }, [busy, inputMode, speechEnabled, voice.phase, voice.start, voice.stop]);

  // A focus loss may swallow pointerup; never leave the microphone open.
  useEffect(() => {
    const handleBlur = () => voice.cancel();
    window.addEventListener("blur", handleBlur);
    return () => window.removeEventListener("blur", handleBlur);
  }, [voice.cancel]);

  // Pointer capture may fail (older browsers, synthetic events). While a press
  // is in flight, a document-level release always ends or cancels capture.
  useEffect(() => {
    if (voice.phase !== "starting" && voice.phase !== "recording") {
      return;
    }
    const handlePointerUp = () => voice.stop();
    const handlePointerCancel = () => voice.cancel();
    window.addEventListener("pointerup", handlePointerUp, true);
    window.addEventListener("pointercancel", handlePointerCancel, true);
    return () => {
      window.removeEventListener("pointerup", handlePointerUp, true);
      window.removeEventListener("pointercancel", handlePointerCancel, true);
    };
  }, [voice.cancel, voice.phase, voice.stop]);

  const onVoicePressStart = useCallback(
    (event: ReactPointerEvent<HTMLButtonElement>) => {
      if (!voiceMode || busy || voice.phase === "transcribing") {
        return;
      }
      event.preventDefault();
      try {
        event.currentTarget.setPointerCapture(event.pointerId);
      } catch {
        // Some browsers release capture immediately; pointerup still lands here.
      }
      void voice.start();
    },
    [busy, voice.phase, voice.start, voiceMode]
  );

  const onVoicePressEnd = useCallback(
    (event: ReactPointerEvent<HTMLButtonElement>) => {
      event.preventDefault();
      voice.stop();
    },
    [voice.stop]
  );

  return {
    voice,
    voiceMode,
    voiceInProgress,
    capturing,
    configLoaded: config !== null,
    speechEnabled,
    microphoneAvailable: MICROPHONE_AVAILABLE,
    toggleDisabled,
    toggleMode,
    onVoicePressStart,
    onVoicePressEnd
  };
}
