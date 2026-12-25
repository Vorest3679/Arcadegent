import { useEffect, useState } from "react";
import { Info, X } from "lucide-react";
import { useSessionStore } from "@/stores/sessionStore";
import type { SessionStorageMode } from "@/types";

const SEEN_KEY_PREFIX = "arcadegent.storageNoticeSeen.v1:";
const AUTO_HIDE_MS = 8000;

const NON_LOCAL_NOTICE_COPY: Readonly<Record<Exclude<SessionStorageMode, "client">, string>> = {
  memory: "当前会话仅保存在服务端临时内存，服务重启后对话记录将清空。",
  supabase: "当前会话保存在服务端数据库，而非仅存本机浏览器。"
};

function hasSeenNotice(mode: Exclude<SessionStorageMode, "client">): boolean {
  try {
    return window.localStorage.getItem(`${SEEN_KEY_PREFIX}${mode}`) === "1";
  } catch {
    return false;
  }
}

function markNoticeSeen(mode: Exclude<SessionStorageMode, "client">): void {
  try {
    window.localStorage.setItem(`${SEEN_KEY_PREFIX}${mode}`, "1");
  } catch {
    // Ignore restricted storage environments.
  }
}

// Shown once on first visit only when sessions are stored remotely (non-local).
// Client-side IndexedDB mode stays completely silent.
export function StorageNoticeToast() {
  const storageMode = useSessionStore((state) => state.storageMode);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (!storageMode || storageMode === "client") {
      setMessage(null);
      return;
    }
    if (hasSeenNotice(storageMode)) {
      return;
    }
    markNoticeSeen(storageMode);
    setMessage(NON_LOCAL_NOTICE_COPY[storageMode]);
    const timer = window.setTimeout(() => {
      setMessage(null);
    }, AUTO_HIDE_MS);
    return () => window.clearTimeout(timer);
  }, [storageMode]);

  if (!message) {
    return null;
  }

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="storage-mode-notice"
      className="pointer-events-auto fixed top-16 right-4 z-40 flex max-w-sm items-start gap-2.5 rounded-xl border border-border/80 bg-card/95 px-3.5 py-2.5 text-xs text-foreground shadow-md backdrop-blur-md"
    >
      <Info className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
      <span className="leading-relaxed">{message}</span>
      <button
        type="button"
        onClick={() => setMessage(null)}
        aria-label="关闭提示"
        className="-mr-1 inline-flex size-5 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
      >
        <X className="size-3.5" aria-hidden="true" />
      </button>
    </div>
  );
}
