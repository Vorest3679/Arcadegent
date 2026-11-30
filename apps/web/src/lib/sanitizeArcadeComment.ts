import DOMPurify from "dompurify";

// The backend already strips comments down to text links and line breaks.
// Keep the same whitelist here so a stale or compromised payload still cannot
// introduce markup beyond those elements.
const ARCADE_COMMENT_CONFIG = {
  ALLOWED_TAGS: ["a", "br"],
  ALLOWED_ATTR: ["href", "target", "rel"],
  ALLOW_DATA_ATTR: false
};

export function sanitizeArcadeCommentHtml(html: string): string {
  return DOMPurify.sanitize(html, ARCADE_COMMENT_CONFIG);
}
