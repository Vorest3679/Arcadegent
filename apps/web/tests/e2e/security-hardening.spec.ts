import { expect, test } from "@playwright/test";
import { installAmapMock, installApiMocks, installChatApiMocks, installStreamMock } from "./test-support";

test("Markdown sanitizes style, form, input and remote images while enforcing safe link rel", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  const hostileReply = [
    '<div style="position:fixed;inset:0;z-index:99999">overlay</div>',
    '<form action="https://evil.example/phish"><input name="pwd" /><button>Submit</button></form>',
    '<img src="https://evil.example/pixel.png" alt="tracker" />',
    '[安全链接](https://example.com/docs)'
  ].join("\n\n");

  await installChatApiMocks(page, { sessionVisible: true, reply: hostileReply });

  const sessionUrls: string[] = [];
  page.on("request", (req) => {
    const url = req.url();
    if (url.includes("/api/chat/") || url.includes("/api/stream/")) {
      sessionUrls.push(url);
    }
  });

  await page.goto("/");
  const md = page.locator(".chat-markdown").last();
  await expect(md).toBeVisible();
  await expect(md.locator("form")).toHaveCount(0);
  await expect(md.locator("input")).toHaveCount(0);
  await expect(md.locator("button")).toHaveCount(0);
  await expect(md.locator("img")).toHaveCount(0);
  await expect(md.locator("[style]")).toHaveCount(0);

  const link = md.locator('a[href="https://example.com/docs"]');
  await expect(link).toHaveAttribute("rel", "noopener noreferrer");
  await expect(link).toHaveAttribute("target", "_blank");

  expect(sessionUrls.length).toBeGreaterThan(0);
  for (const url of sessionUrls) {
    expect(new URL(url).searchParams.has("client_id")).toBe(false);
  }
});

test("arcade detail share link copies canonical URL without query or hash", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page);

  await page.addInitScript(() => {
    (window as unknown as { __copiedText?: string }).__copiedText = "";
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: async (text: string) => {
          (window as unknown as { __copiedText?: string }).__copiedText = text;
        }
      }
    });
  });

  await page.goto("/arcade/101?session_id=s_private&utm=track#secret");
  await page.getByTestId("arcade-detail-copy-link").click();
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { __copiedText?: string }).__copiedText))
    .toMatch(/^http:\/\/127\.0\.0\.1:\d+\/arcade\/101$/);
});

test("session API refreshes identity and retries once on 401", async ({ page }) => {
  await installAmapMock(page);
  await installApiMocks(page);

  let identityCalls = 0;
  let listCalls = 0;
  await page.route("**/api/chat/identity", async (route) => {
    identityCalls += 1;
    await route.fulfill({ json: { authenticated: true } });
  });
  await page.route("**/api/chat/sessions**", async (route) => {
    listCalls += 1;
    if (listCalls === 1) {
      await route.fulfill({ status: 401, json: { detail: "missing cookie" } });
      return;
    }
    await route.fulfill({ json: [] });
  });

  await page.goto("/");
  await expect.poll(() => identityCalls).toBe(2);
  await expect.poll(() => listCalls).toBe(2);
  await expect(page.locator('[data-kind="error"]')).toHaveCount(0);
});
