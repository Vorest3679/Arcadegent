import DOMPurify from "dompurify";

// The backend already strips comments down to text links and line breaks.
// Keep the same whitelist here so a stale or compromised payload still cannot
// introduce markup beyond those elements.
const ARCADE_COMMENT_CONFIG = {
  ALLOWED_TAGS: ["a", "br"],
  ALLOWED_ATTR: ["href", "target", "rel"],
  ALLOW_DATA_ATTR: false,
  ALLOWED_URI_REGEXP: /^https?:/i
};

let commentHookInstalled = false;

function ensureRelHook(): void {
  if (commentHookInstalled || typeof window === "undefined") {
    return;
  }
  commentHookInstalled = true;
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A" && node.hasAttribute("href")) {
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer");
    }
  });
}

export function sanitizeArcadeCommentHtml(html: string): string {
  ensureRelHook();
  return DOMPurify.sanitize(html, ARCADE_COMMENT_CONFIG);
}
