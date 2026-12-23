import {
  useEffect,
  useRef,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode
} from "react";
import { ArrowUp, Brain, BrainOff, Globe, Keyboard, Loader2, Mic } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useChatConfig } from "@/hooks/useChatConfig";
import { useVoiceComposer } from "@/hooks/useVoiceComposer";
import type { VoiceInput } from "@/hooks/useVoiceInput";
import { cn } from "@/lib/utils";
import { useAppStore } from "@/stores/appStore";
import { useSessionStore } from "@/stores/sessionStore";

export const CHAT_PLACEHOLDER = "尽管问机厅相关问题";

const VOICE_BARS = [0.5, 0.85, 0.65, 1, 0.55];

// Small toggle pills above the input: icon + short label, selected uses the
// sage soft surface, idle stays quiet on the paper background. On touch
// screens a pseudo element widens the tap target to 48px without inflating
// the visual pill.
const OPTION_PILL_CLASS =
  "relative inline-flex h-8 shrink-0 items-center gap-2 rounded-full border px-3 text-xs font-medium whitespace-nowrap transition-colors outline-none after:absolute after:inset-x-0 after:content-[''] pointer-coarse:after:-inset-y-2 focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0";

function optionPillClass(active: boolean): string {
  return cn(
    OPTION_PILL_CLASS,
    active
      ? "border-primary/30 bg-accent text-accent-foreground shadow-xs"
      : "border-border bg-card/90 text-muted-foreground hover:border-primary/40 hover:bg-accent/50 hover:text-foreground"
  );
}

function appendTranscript(current: string, transcript: string): string {
  return current.trim().length === 0 ? transcript : `${current.trimEnd()} ${transcript}`;
}

function VoiceStatus({ voice }: { voice: VoiceInput }) {
  if (voice.phase === "idle") {
    return null;
  }
  const capturing = voice.phase === "starting" || voice.phase === "recording";
  const failed = voice.phase === "error";
  let content: ReactNode;
  if (capturing) {
    content = (
      <>
        <span className="voice-wave" aria-hidden="true">
          {VOICE_BARS.map((height, index) => (
            <span
              key={index}
              style={{ height: `${height * 100}%`, animationDelay: `${index * -0.12}s` }}
            />
          ))}
        </span>
        <span>{voice.phase === "starting" ? "正在准备麦克风…" : "正在聆听，松开结束"}</span>
      </>
    );
  } else if (voice.phase === "transcribing") {
    content = (
      <>
        <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
        <span>正在识别语音…</span>
      </>
    );
  } else {
    content = <span>{voice.message ?? "语音识别失败，请重试。"}</span>;
  }
  return (
    <div className="pointer-events-none absolute inset-x-0 bottom-full mb-2 flex justify-center">
      <div
        data-testid="voice-indicator"
        role={failed ? "alert" : "status"}
        className={[
          "inline-flex max-w-full items-center gap-2 rounded-full border px-3 py-1.5 text-xs shadow-sm backdrop-blur",
          failed
            ? "border-destructive/30 bg-card/95 text-destructive"
            : "border-primary/25 bg-card/95 text-primary"
        ].join(" ")}
      >
        {content}
      </div>
    </div>
  );
}

// Enter sends, Shift+Enter breaks the line; IME composition never sends.
// The composer has two modes: text (textarea) and voice (hold the button, or
// hold Space while in voice mode). The toggle on the right switches modes.
export function ChatComposer({ busy, sending, onSubmit }: {
  busy: boolean;
  sending: boolean;
  onSubmit: (event: FormEvent) => Promise<void>;
}) {
  const inputValue = useAppStore((state) => state.inputValue);
  const setInputValue = useAppStore((state) => state.setInputValue);
  const reasoningEffort = useSessionStore((state) => state.reasoningEffort);
  const setReasoningEffort = useSessionStore((state) => state.setReasoningEffort);
  const webFetchEnabled = useSessionStore((state) => state.webFetchEnabled);
  const setWebFetchEnabled = useSessionStore((state) => state.setWebFetchEnabled);
  const chatConfig = useChatConfig();
  const chatConfigLoaded = chatConfig !== null;
  const webToolsAvailable = chatConfig?.webToolsEnabled ?? false;
  const webToolsLabel =
    chatConfig?.webSearchEnabled && chatConfig?.webFetchEnabled
      ? "联网搜索与抓取"
      : chatConfig?.webSearchEnabled
        ? "网页搜索"
        : "网页抓取";
  const thinkingEnabled = reasoningEffort !== "none";
  const formRef = useRef<HTMLFormElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const voiceButtonRef = useRef<HTMLButtonElement | null>(null);

  const {
    voice,
    voiceMode,
    voiceInProgress,
    capturing,
    configLoaded,
    speechEnabled,
    microphoneAvailable,
    toggleDisabled,
    toggleMode,
    onVoicePressStart,
    onVoicePressEnd
  } = useVoiceComposer({
    busy,
    onTranscript: (text) => {
      const current = useAppStore.getState().inputValue;
      setInputValue(appendTranscript(current, text));
    },
    onModeChange: (mode) => {
      window.requestAnimationFrame(() => {
        if (mode === "text") {
          textareaRef.current?.focus();
        } else {
          voiceButtonRef.current?.focus();
        }
      });
    }
  });
  const activeMode = voiceMode ? "voice" : "text";

  // Grow with the text up to a few lines.
  useEffect(() => {
    const element = textareaRef.current;
    if (!element) {
      return;
    }
    element.style.height = "auto";
    element.style.height = `${Math.min(element.scrollHeight, 168)}px`;
  }, [activeMode, inputValue]);

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>): void {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (voiceInProgress) {
        return;
      }
      formRef.current?.requestSubmit();
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>): void {
    if (voiceMode || voiceInProgress) {
      event.preventDefault();
      return;
    }
    void onSubmit(event);
  }

  const label = sending ? "发送中" : busy ? "处理中" : "发送";
  const voiceLabel =
    voice.phase === "recording" || voice.phase === "starting"
      ? "松开结束录音"
      : voice.phase === "transcribing"
        ? "正在识别语音"
        : "按住说话";
  const toggleLabel = !microphoneAvailable
    ? "当前浏览器环境无法使用麦克风，请使用文字输入"
    : voiceMode
      ? "切换到文字输入"
      : "切换到语音输入";
  return (
    <div className="relative">
      <VoiceStatus voice={voice} />
      <div
        data-testid="composer-options"
        className="mb-2 flex flex-wrap items-center justify-start gap-2"
      >
        <button
          type="button"
          aria-label="思考模式"
          aria-pressed={thinkingEnabled}
          title={thinkingEnabled ? "关闭思考模式" : "开启思考模式"}
          data-testid="thinking-toggle"
          disabled={busy}
          onClick={() => setReasoningEffort(thinkingEnabled ? "none" : "medium")}
          className={optionPillClass(thinkingEnabled)}
        >
          {thinkingEnabled ? (
            <Brain className="size-4" aria-hidden="true" />
          ) : (
            <BrainOff className="size-4" aria-hidden="true" />
          )}
          <span>思考模式</span>
        </button>
        {chatConfigLoaded && webToolsAvailable ? (
          <button
            type="button"
            aria-label={webToolsLabel}
            aria-pressed={webFetchEnabled}
            title={webFetchEnabled ? `关闭${webToolsLabel}` : `开启${webToolsLabel}`}
            data-testid="web-fetch-toggle"
            disabled={busy}
            onClick={() => setWebFetchEnabled(!webFetchEnabled)}
            className={optionPillClass(webFetchEnabled)}
          >
            <Globe className="size-4" aria-hidden="true" />
            <span>{webToolsLabel}</span>
          </button>
        ) : null}
      </div>
      <form
        ref={formRef}
        data-testid="chat-composer"
        onSubmit={handleSubmit}
        className="flex items-end gap-2 rounded-2xl border bg-card p-2 shadow-md focus-within:border-primary/50 focus-within:ring-[3px] focus-within:ring-ring/20"
      >
        {activeMode === "voice" ? (
          <button
            ref={voiceButtonRef}
            type="button"
            data-testid="voice-button"
            aria-label={voiceLabel}
            title={`${voiceLabel}（电脑端也可按住空格）`}
            disabled={busy || voice.phase === "transcribing"}
            onPointerDown={onVoicePressStart}
            onPointerUp={onVoicePressEnd}
            onPointerCancel={() => voice.cancel()}
            onKeyDown={(event) => {
              if ((event.key !== "Enter" && event.code !== "Space") || event.repeat) {
                return;
              }
              event.preventDefault();
              if (busy || voice.phase === "transcribing") {
                return;
              }
              void voice.start();
            }}
            onKeyUp={(event) => {
              if (event.key !== "Enter" && event.code !== "Space") {
                return;
              }
              event.preventDefault();
              voice.stop();
            }}
            onContextMenu={(event) => event.preventDefault()}
            className={[
              "inline-flex h-11 min-h-11 flex-1 touch-none select-none items-center justify-center gap-2 rounded-xl border px-3 text-sm font-medium transition-colors outline-none",
              "focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50",
              "disabled:pointer-events-none disabled:opacity-50",
              capturing
                ? "border-destructive/30 bg-destructive/10 text-destructive"
                : "border-input bg-background text-foreground hover:bg-accent hover:text-accent-foreground"
            ].join(" ")}
          >
            {voice.phase === "transcribing" ? (
              <>
                <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                <span>正在识别语音…</span>
              </>
            ) : capturing ? (
              <>
                <span className="voice-wave" aria-hidden="true">
                  {VOICE_BARS.map((height, index) => (
                    <span
                      key={index}
                      style={{ height: `${height * 100}%`, animationDelay: `${index * -0.12}s` }}
                    />
                  ))}
                </span>
                <span>松开结束</span>
              </>
            ) : (
              <span>按住说话</span>
            )}
          </button>
        ) : (
          <Textarea
            ref={textareaRef}
            rows={1}
            value={inputValue}
            onChange={(event) => setInputValue(event.target.value)}
            onKeyDown={onKeyDown}
            placeholder={CHAT_PLACEHOLDER}
            disabled={busy}
            className="max-h-42 min-h-11 flex-1 resize-none border-0 bg-transparent px-2 py-2.5 text-base shadow-none focus-visible:ring-0 md:text-[0.95rem]"
          />
        )}
        {!configLoaded || speechEnabled ? (
          <Button
            type="button"
            size="icon"
            variant="ghost"
            aria-label={toggleLabel}
            aria-pressed={voiceMode}
            title={toggleLabel}
            data-testid="voice-toggle"
            className="size-11 shrink-0 rounded-xl"
            disabled={toggleDisabled}
            onClick={toggleMode}
          >
            {activeMode === "voice" ? (
              <Keyboard className="size-5" aria-hidden="true" />
            ) : (
              <Mic className="size-5" aria-hidden="true" />
            )}
          </Button>
        ) : null}
        {activeMode === "voice" ? null : (
          <Button
            type="submit"
            size="icon"
            variant="primaryIcon"
            aria-label={label}
            title={label}
            disabled={busy || voiceInProgress || inputValue.trim().length === 0}
            className="size-11 shrink-0"
          >
            {busy ? <Loader2 className="size-5 animate-spin" aria-hidden="true" /> : <ArrowUp className="size-5" aria-hidden="true" />}
          </Button>
        )}
      </form>
    </div>
  );
}
