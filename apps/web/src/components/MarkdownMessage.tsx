import { useMemo } from "react";
import DOMPurify from "dompurify";
import { marked } from "marked";

const MAX_MARKDOWN_CHARS = 100_000;

const MARKDOWN_SANITIZE_CONFIG = {
  USE_PROFILES: { html: true },
  FORBID_TAGS: [
    "style",
    "form",
    "input",
    "button",
    "textarea",
    "select",
    "option",
    "img",
    "picture",
    "source",
    "iframe",
    "object",
    "embed",
    "video",
    "audio"
  ],
  FORBID_ATTR: ["style"],
  ALLOW_DATA_ATTR: false,
  ALLOWED_URI_REGEXP: /^(?:https?|mailto):/i
};

let linkHookInstalled = false;

function ensureSafeLinkHook(): void {
  if (linkHookInstalled || typeof window === "undefined") {
    return;
  }
  linkHookInstalled = true;
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A") {
      if (node.hasAttribute("target")) {
        node.setAttribute("target", "_blank");
        node.setAttribute("rel", "noopener noreferrer");
      } else if (node.hasAttribute("href")) {
        const href = node.getAttribute("href") ?? "";
        if (/^https?:/i.test(href)) {
          node.setAttribute("target", "_blank");
          node.setAttribute("rel", "noopener noreferrer");
        }
      }
    }
  });
}

type MarkdownMessageProps = {
  content: string;
  className?: string;
};

function renderMarkdown(content: string): string {
  ensureSafeLinkHook();
  const bounded =
    content.length > MAX_MARKDOWN_CHARS
      ? `${content.slice(0, MAX_MARKDOWN_CHARS)}\n\n…（内容过长已截断）`
      : content;
  const rawHtml = marked.parse(bounded, {
    async: false,
    breaks: true,
    gfm: true
  }) as string;

  return DOMPurify.sanitize(rawHtml, MARKDOWN_SANITIZE_CONFIG);
}

export function MarkdownMessage({ content, className }: MarkdownMessageProps) {
  const html = useMemo(() => renderMarkdown(content), [content]);
  const classes = ["chat-markdown", className].filter(Boolean).join(" ");

  return <div className={classes} dangerouslySetInnerHTML={{ __html: html }} />;
}
