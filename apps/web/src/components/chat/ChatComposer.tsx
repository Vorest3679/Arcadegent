import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type ClipboardEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode
} from "react";
import {
  ArrowUp,
  Brain,
  BrainOff,
  Globe,
  ImagePlus,
  Keyboard,
  Loader2,
  Mic,
  X
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useChatConfig } from "@/hooks/useChatConfig";
import { useVoiceComposer } from "@/hooks/useVoiceComposer";
import type { VoiceInput } from "@/hooks/useVoiceInput";
import {
  DEFAULT_IMAGE_LIMITS,
  formatImageByteSize,
  prepareImageFile
} from "@/lib/chat/imageAttachments";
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
  const pendingImages = useAppStore((state) => state.pendingImages);
  const pendingImagesGeneration = useAppStore((state) => state.pendingImagesGeneration);
  const commitPendingImage = useAppStore((state) => state.commitPendingImage);
  const removePendingImage = useAppStore((state) => state.removePendingImage);
  const reasoningEffort = useSessionStore((state) => state.reasoningEffort);
  const setReasoningEffort = useSessionStore((state) => state.setReasoningEffort);
  const webFetchEnabled = useSessionStore((state) => state.webFetchEnabled);
  const setWebFetchEnabled = useSessionStore((state) => state.setWebFetchEnabled);
  const chatConfig = useChatConfig();
  const chatConfigLoaded = chatConfig !== null;
  const webToolsAvailable = chatConfig?.webToolsEnabled ?? false;
  const imageLimits = chatConfig?.imageInput ?? DEFAULT_IMAGE_LIMITS;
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
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [inFlightGenerations, setInFlightGenerations] = useState<number[]>([]);
  const [imageError, setImageError] = useState<string | null>(null);
  const [draggingFiles, setDraggingFiles] = useState(false);
  const processingImages = inFlightGenerations.includes(pendingImagesGeneration);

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
  const imageSlotsLeft = Math.max(0, imageLimits.max_count - pendingImages.length);

  // Grow with the text up to a few lines.
  useEffect(() => {
    const element = textareaRef.current;
    if (!element) {
      return;
    }
    element.style.height = "auto";
    element.style.height = `${Math.min(element.scrollHeight, 168)}px`;
  }, [activeMode, inputValue]);

  // Reset transient attachment UI state whenever the draft attachment scope resets.
  useEffect(() => {
    setImageError(null);
    setDraggingFiles(false);
  }, [pendingImagesGeneration]);

  async function importImageFiles(rawFiles: FileList | File[]): Promise<void> {
    const files = Array.from(rawFiles);
    if (files.length === 0 || busy) {
      return;
    }
    const generation = useAppStore.getState().pendingImagesGeneration;
    setImageError(null);
    const existing = useAppStore.getState().pendingImages;
    const remaining = imageLimits.max_count - existing.length;
    if (remaining <= 0) {
      setImageError(`单次最多上传 ${imageLimits.max_count} 张图片。`);
      return;
    }

    let firstError: string | null = null;
    if (files.length > remaining) {
      firstError = `单次最多上传 ${imageLimits.max_count} 张图片，已保留前 ${remaining} 张。`;
    }

    setInFlightGenerations((current) => [...current, generation]);
    try {
      for (const file of files.slice(0, remaining)) {
        if (useAppStore.getState().pendingImagesGeneration !== generation) {
          return;
        }
        try {
          const prepared = await prepareImageFile(file, imageLimits);
          const outcome = commitPendingImage(generation, prepared, {
            maxCount: imageLimits.max_count,
            maxTotalBytes: imageLimits.max_total_bytes
          });
          if (outcome === "stale") {
            return;
          }
          if (outcome === "count_limit") {
            firstError ??= `单次最多上传 ${imageLimits.max_count} 张图片。`;
            break;
          }
          if (outcome === "total_bytes_limit") {
            const totalLimitLabel = formatImageByteSize(imageLimits.max_total_bytes) ?? "上限";
            firstError ??= `图片总大小不能超过 ${totalLimitLabel}，请减少图片或压缩后重试。`;
          }
        } catch (err) {
          if (useAppStore.getState().pendingImagesGeneration !== generation) {
            return;
          }
          firstError ??= err instanceof Error ? err.message : "图片处理失败，请重试。";
        }
      }
      if (firstError && useAppStore.getState().pendingImagesGeneration === generation) {
        setImageError(firstError);
      }
    } finally {
      setInFlightGenerations((current) => {
        const index = current.indexOf(generation);
        if (index < 0) {
          return current;
        }
        return [...current.slice(0, index), ...current.slice(index + 1)];
      });
    }
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>): void {
    const { files } = event.target;
    if (files && files.length > 0) {
      void importImageFiles(files);
    }
    // Reset value so picking the same file again still triggers onChange.
    event.target.value = "";
  }

  function handlePaste(event: ClipboardEvent<HTMLTextAreaElement>): void {
    const items = event.clipboardData?.items;
    if (!items) {
      return;
    }
    const imageFiles: File[] = [];
    for (const item of Array.from(items)) {
      if (item.kind === "file" && item.type.startsWith("image/")) {
        const file = item.getAsFile();
        if (file) {
          imageFiles.push(file);
        }
      }
    }
    if (imageFiles.length === 0) {
      return;
    }
    const plainText = event.clipboardData.getData("text/plain");
    if (!plainText) {
      event.preventDefault();
    }
    void importImageFiles(imageFiles);
  }

  function handleDragOver(event: DragEvent<HTMLFormElement>): void {
    if (busy || activeMode === "voice") {
      return;
    }
    if (Array.from(event.dataTransfer.types).includes("Files")) {
      event.preventDefault();
      if (!draggingFiles) {
        setDraggingFiles(true);
      }
    }
  }

  function handleDragLeave(event: DragEvent<HTMLFormElement>): void {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
      setDraggingFiles(false);
    }
  }

  function handleDrop(event: DragEvent<HTMLFormElement>): void {
    setDraggingFiles(false);
    if (busy || activeMode === "voice") {
      return;
    }
    const files = event.dataTransfer.files;
    if (!files || files.length === 0) {
      return;
    }
    event.preventDefault();
    void importImageFiles(files);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>): void {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (voiceInProgress || processingImages) {
        return;
      }
      formRef.current?.requestSubmit();
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>): void {
    if (voiceMode || voiceInProgress || processingImages) {
      event.preventDefault();
      return;
    }
    setImageError(null);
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
  const canSubmit = inputValue.trim().length > 0 || pendingImages.length > 0;
  const uploadButtonLabel =
    imageSlotsLeft <= 0
      ? `已达单次 ${imageLimits.max_count} 张图片上限`
      : "添加图片（支持选择、粘贴或拖拽）";

  return (
    <div className="relative">
      <VoiceStatus voice={voice} />
      <input
        ref={fileInputRef}
        type="file"
        accept={imageLimits.allowed_mime_types.join(",")}
        multiple
        tabIndex={-1}
        aria-hidden="true"
        data-testid="image-file-input"
        onChange={handleFileChange}
        className="hidden"
      />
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

      {imageError ? (
        <div
          role="alert"
          data-testid="image-error"
          className="mb-2 flex items-center justify-between gap-2 rounded-xl border border-destructive/30 bg-destructive/5 px-3 py-1.5 text-xs text-destructive"
        >
          <span>{imageError}</span>
          <button
            type="button"
            aria-label="关闭提示"
            onClick={() => setImageError(null)}
            className="rounded p-0.5 hover:bg-destructive/10"
          >
            <X className="size-3.5" aria-hidden="true" />
          </button>
        </div>
      ) : null}

      <form
        ref={formRef}
        data-testid="chat-composer"
        onSubmit={handleSubmit}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className={cn(
          "flex flex-col gap-2 rounded-2xl border bg-card p-2 shadow-md transition-colors focus-within:border-primary/50 focus-within:ring-[3px] focus-within:ring-ring/20",
          draggingFiles && "border-primary bg-accent/25 ring-[3px] ring-primary/20"
        )}
      >
        {pendingImages.length > 0 || processingImages ? (
          <div
            data-testid="pending-images"
            className="flex flex-wrap items-center gap-2 px-1 pt-1"
          >
            {pendingImages.map((image) => {
              const sizeText = formatImageByteSize(image.size_bytes);
              return (
                <div
                  key={image.id}
                  data-testid="pending-image-item"
                  className="group relative size-16 overflow-hidden rounded-xl border bg-muted shadow-xs"
                  title={[image.name, sizeText].filter(Boolean).join(" · ") || "待发送图片"}
                >
                  <img
                    src={image.url}
                    alt={image.name || "待发送图片"}
                    referrerPolicy="no-referrer"
                    className="size-full object-cover"
                  />
                  {sizeText ? (
                    <span className="pointer-events-none absolute inset-x-0 bottom-0 truncate bg-black/55 px-1 py-0.5 text-center text-[10px] leading-tight text-white">
                      {sizeText}
                    </span>
                  ) : null}
                  <button
                    type="button"
                    aria-label={`移除图片 ${image.name || ""}`.trim()}
                    data-testid="remove-pending-image"
                    disabled={busy}
                    onClick={() => {
                      removePendingImage(image.id);
                      setImageError(null);
                    }}
                    className="absolute top-1 right-1 grid size-5 place-items-center rounded-full bg-black/65 text-white transition hover:bg-black/85 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none disabled:opacity-50"
                  >
                    <X className="size-3" aria-hidden="true" />
                  </button>
                </div>
              );
            })}
            {processingImages ? (
              <div className="inline-flex h-16 items-center gap-1.5 rounded-xl border border-dashed px-3 text-xs text-muted-foreground">
                <Loader2 className="size-4 animate-spin text-primary" aria-hidden="true" />
                <span>处理图片中…</span>
              </div>
            ) : null}
          </div>
        ) : null}

        <div className="flex items-end gap-2">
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
            <>
              <Button
                type="button"
                size="icon"
                variant="ghost"
                aria-label="添加图片"
                title={uploadButtonLabel}
                data-testid="image-upload-button"
                className="size-11 shrink-0 rounded-xl"
                disabled={busy || processingImages || imageSlotsLeft <= 0}
                onClick={() => fileInputRef.current?.click()}
              >
                <ImagePlus className="size-5" aria-hidden="true" />
              </Button>
              <Textarea
                ref={textareaRef}
                rows={1}
                value={inputValue}
                onChange={(event) => setInputValue(event.target.value)}
                onKeyDown={onKeyDown}
                onPaste={handlePaste}
                placeholder={pendingImages.length > 0 ? "可补充问题，或直接发送图片" : CHAT_PLACEHOLDER}
                disabled={busy}
                className="max-h-42 min-h-11 flex-1 resize-none border-0 bg-transparent px-2 py-2.5 text-base shadow-none focus-visible:ring-0 md:text-[0.95rem]"
              />
            </>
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
              disabled={busy || voiceInProgress || processingImages || !canSubmit}
              className="size-11 shrink-0"
            >
              {busy ? <Loader2 className="size-5 animate-spin" aria-hidden="true" /> : <ArrowUp className="size-5" aria-hidden="true" />}
            </Button>
          )}
        </div>
      </form>
    </div>
  );
}
