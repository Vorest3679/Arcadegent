import { expect, test } from "@playwright/test";
import {
  E2E_RUN_ID,
  eventFrame,
  installAmapMock,
  installStreamMock,
  runStateFrame,
  waitForHandOver
} from "./test-support";

const E2E_SESSION_ID = "s_e2e";

// Minimal valid 1x1 red PNG image.
const TINY_PNG_BUFFER = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC",
  "base64"
);

async function installImageChatMocks(
  page: Parameters<typeof installAmapMock>[0],
  reply: string,
  options?: { detailImageMode?: "replay" | "empty" }
) {
  const detailImageMode = options?.detailImageMode ?? "replay";
  const dispatchedBodies: Array<Record<string, unknown>> = [];
  let savedTurnImages: Array<Record<string, unknown>> = [];
  let savedMessage = "";

  await page.route("**/api/capabilities", (route) =>
    route.fulfill({ json: { session_storage: "memory", llm_configured: true, amap_configured: true } })
  );
  await page.route("**/api/speech/config", (route) =>
    route.fulfill({ json: { enabled: false, max_duration_seconds: 120, max_audio_bytes: 8 * 1024 * 1024 } })
  );
  await page.route("**/api/chat/config", (route) =>
    route.fulfill({
      json: {
        web_fetch_enabled: false,
        web_search_enabled: false,
        image_input: {
          max_count: 4,
          max_bytes: 4 * 1024 * 1024,
          max_total_bytes: 12 * 1024 * 1024,
          allowed_mime_types: ["image/png", "image/jpeg", "image/webp", "image/gif"],
          allow_url: true
        }
      }
    })
  );
  await page.route("**/api/chat/identity", (route) => route.fulfill({ json: { authenticated: true } }));
  await page.route(`**/api/chat/sessions/${E2E_SESSION_ID}/images/*`, (route) =>
    route.fulfill({
      status: 200,
      contentType: "image/png",
      body: TINY_PNG_BUFFER
    })
  );
  await page.route("**/api/chat/sessions?*", (route) =>
    route.fulfill({
      json: dispatchedBodies.length > 0
        ? [
          {
            session_id: E2E_SESSION_ID,
            title: savedMessage || "[图片]",
            preview: reply,
            intent: "search",
            status: "completed",
            turn_count: 2,
            created_at: "2026-12-25T00:00:00Z",
            updated_at: "2026-12-25T00:00:05Z"
          }
        ]
        : []
    })
  );
  await page.route("**/api/chat/sessions", async (route) => {
    if (route.request().method() !== "POST") {
      await route.fallback();
      return;
    }
    const body = JSON.parse(route.request().postData() ?? "{}") as Record<string, unknown>;
    dispatchedBodies.push(body);
    savedMessage = typeof body.message === "string" ? body.message : "";
    savedTurnImages = Array.isArray(body.images) ? (body.images as Array<Record<string, unknown>>) : [];
    await route.fulfill({
      status: 202,
      json: { session_id: E2E_SESSION_ID, run_id: E2E_RUN_ID, status: "running" }
    });
  });
  await page.route(`**/api/chat/sessions/${E2E_SESSION_ID}`, (route) => {
    const projectedImages = detailImageMode === "empty"
      ? []
      : savedTurnImages.map((img, idx) => {
        const id = `img_e2e_${idx}`;
        const replayUrl = `/api/chat/sessions/${E2E_SESSION_ID}/images/${id}`;
        return {
          id,
          url: replayUrl,
          replay_url: replayUrl,
          name: img.name ?? "cabinet.png",
          mime_type: img.mime_type ?? "image/png",
          size_bytes: img.size_bytes ?? TINY_PNG_BUFFER.length
        };
      });
    return route.fulfill({
      json: {
        session_id: E2E_SESSION_ID,
        intent: "search",
        active_subagent: "main_agent",
        status: "completed",
        current_run: { run_id: E2E_RUN_ID, status: "completed" },
        reply,
        shops: [],
        turn_count: 2,
        created_at: "2026-12-25T00:00:00Z",
        updated_at: "2026-12-25T00:00:05Z",
        turns: [
          {
            role: "user",
            content: savedMessage,
            images: projectedImages,
            created_at: "2026-12-25T00:00:00Z"
          },
          {
            role: "assistant",
            content: reply,
            created_at: "2026-12-25T00:00:05Z"
          }
        ]
      }
    });
  });

  return { dispatchedBodies };
}

test("upload local image, send image-only turn, render history and open lightbox", async ({ page }) => {
  const reply = "这是一张测试图片。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(30, 2, "assistant.token", { delta: reply }, { output_id: "out_a" }),
    eventFrame(60, 3, "assistant.completed", { reply }, { output_id: "out_a" }),
    runStateFrame(60, 4, "completed")
  ]]);
  const { dispatchedBodies } = await installImageChatMocks(page, reply);

  await page.goto("/");
  await page.getByTestId("image-file-input").setInputFiles({
    name: "cabinet.png",
    mimeType: "image/png",
    buffer: TINY_PNG_BUFFER
  });

  await expect(page.getByTestId("pending-image-item")).toHaveCount(1);
  const sendButton = page.getByRole("button", { name: "发送" });
  await expect(sendButton).toBeEnabled();
  await sendButton.click();

  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
  await expect(page.getByTestId("pending-images")).toHaveCount(0);

  expect(dispatchedBodies).toHaveLength(1);
  expect(dispatchedBodies[0].message).toBe("");
  const sentImages = dispatchedBodies[0].images as Array<Record<string, unknown>>;
  expect(sentImages).toHaveLength(1);
  expect(String(sentImages[0].url)).toMatch(/^data:image\/png;base64,/);
  expect(sentImages[0].name).toBe("cabinet.png");

  const imageButtons = page.getByTestId("user-message-image-button");
  await expect(imageButtons).toHaveCount(1);
  await imageButtons.first().click();
  await expect(page.getByTestId("image-lightbox")).toBeVisible();
  await expect(page.getByTestId("image-lightbox")).toContainText("cabinet.png");

  // Full page reload restores the image through its replay_url endpoint.
  await page.reload();
  await expect(page.getByTestId("user-message-image-button")).toHaveCount(1);
  const reloadedImg = page.getByTestId("user-message-image-button").locator("img").first();
  await expect(reloadedImg).toHaveAttribute("src", /\/api\/chat\/sessions\/s_e2e\/images\/img_e2e_0$/);
  await expect.poll(() => reloadedImg.evaluate((el: HTMLImageElement) => el.naturalWidth)).toBeGreaterThan(0);
});

test("images survive intermediate-to-final hand-over even if detail omits them", async ({ page }) => {
  const reply = "已收到你的图片。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(30, 2, "assistant.token", { delta: reply }, { output_id: "out_a" }),
    eventFrame(60, 3, "assistant.completed", { reply }, { output_id: "out_a" }),
    runStateFrame(60, 4, "completed")
  ]]);
  await installImageChatMocks(page, reply, { detailImageMode: "empty" });

  await page.goto("/");
  await page.getByTestId("image-file-input").setInputFiles({
    name: "keep-on-handover.png",
    mimeType: "image/png",
    buffer: TINY_PNG_BUFFER
  });
  await page.getByRole("button", { name: "发送" }).click();

  await waitForHandOver(page);
  await expect(page.getByText(reply, { exact: true })).toHaveCount(1);
  await expect(page.getByTestId("user-message-image-button")).toHaveCount(1);
});

test("corrupted image file is rejected before entering pending attachments", async ({ page }) => {
  await installAmapMock(page);
  await installStreamMock(page);
  await installImageChatMocks(page, "unused");

  await page.goto("/");
  await page.getByTestId("image-file-input").setInputFiles({
    name: "broken.png",
    mimeType: "image/png",
    buffer: Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
  });

  await expect(page.getByTestId("image-error")).toContainText("损坏");
  await expect(page.getByTestId("pending-image-item")).toHaveCount(0);
});

test("in-flight image read does not leak into a newly started session", async ({ page }) => {
  await page.addInitScript(() => {
    const original = FileReader.prototype.readAsDataURL;
    const queue: Array<() => void> = [];
    (window as any).__RELEASE_READERS__ = () => {
      while (queue.length > 0) {
        queue.shift()?.();
      }
    };
    FileReader.prototype.readAsDataURL = function (this: FileReader, blob: Blob) {
      queue.push(() => original.call(this, blob));
    };
  });
  await installAmapMock(page);
  await installStreamMock(page);
  await installImageChatMocks(page, "unused");

  await page.goto("/");
  await page.getByTestId("image-file-input").setInputFiles({
    name: "old-session.png",
    mimeType: "image/png",
    buffer: TINY_PNG_BUFFER
  });
  await expect(page.getByText("处理图片中…")).toBeVisible();

  // Start a new session while FileReader is still paused.
  await page.getByRole("button", { name: "新建会话" }).click();
  await expect(page.getByText("处理图片中…")).toHaveCount(0);

  // Release the stale FileReader and verify the new session stays completely clean.
  await page.evaluate(() => (window as any).__RELEASE_READERS__());
  await page.waitForTimeout(250);
  await expect(page.getByTestId("pending-image-item")).toHaveCount(0);
  await expect(page.getByTestId("image-error")).toHaveCount(0);
});

test("concurrent file select and drag-drop cannot exceed max_count", async ({ page }) => {
  await page.addInitScript(() => {
    const original = FileReader.prototype.readAsDataURL;
    const queue: Array<() => void> = [];
    (window as any).__RELEASE_READERS__ = () => {
      while (queue.length > 0) {
        queue.shift()?.();
      }
    };
    FileReader.prototype.readAsDataURL = function (this: FileReader, blob: Blob) {
      queue.push(() => original.call(this, blob));
    };
  });
  await installAmapMock(page);
  await installStreamMock(page);
  await installImageChatMocks(page, "unused");

  await page.goto("/");
  // Batch 1: select 3 images (paused in FileReader).
  await page.getByTestId("image-file-input").setInputFiles([
    { name: "a1.png", mimeType: "image/png", buffer: TINY_PNG_BUFFER },
    { name: "a2.png", mimeType: "image/png", buffer: TINY_PNG_BUFFER },
    { name: "a3.png", mimeType: "image/png", buffer: TINY_PNG_BUFFER }
  ]);
  await expect(page.getByText("处理图片中…")).toBeVisible();

  // Batch 2: concurrently drop 3 more images while Batch 1 is still in flight.
  await page.evaluate((b64) => {
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const dt = new DataTransfer();
    for (const name of ["b1.png", "b2.png", "b3.png"]) {
      dt.items.add(new File([bytes], name, { type: "image/png" }));
    }
    const form = document.querySelector('[data-testid="chat-composer"]')!;
    form.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: dt }));
  }, TINY_PNG_BUFFER.toString("base64"));

  // Release readers iteratively as each sequential await in both concurrent batches starts.
  for (let i = 0; i < 8; i += 1) {
    await page.evaluate(() => (window as any).__RELEASE_READERS__());
    await page.waitForTimeout(80);
  }

  await expect(page.getByText("处理图片中…")).toHaveCount(0);
  await expect(page.getByTestId("pending-image-item")).toHaveCount(4);
  await expect(page.getByTestId("image-error")).toContainText("最多上传 4 张");
});

test("oversized static image is proportionally downscaled to 1080p WebP before upload", async ({ page }) => {
  const reply = "已收到缩放后的图片。";
  await installAmapMock(page);
  await installStreamMock(page, [[
    runStateFrame(10, 1, "running"),
    eventFrame(30, 2, "assistant.token", { delta: reply }, { output_id: "out_a" }),
    eventFrame(60, 3, "assistant.completed", { reply }, { output_id: "out_a" }),
    runStateFrame(60, 4, "completed")
  ]]);
  const { dispatchedBodies } = await installImageChatMocks(page, reply);

  await page.goto("/");
  // Generate a real 2560x1440 (1440p) PNG in browser memory and drop it into the composer.
  await page.evaluate(async () => {
    const canvas = document.createElement("canvas");
    canvas.width = 2560;
    canvas.height = 1440;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = "#4f7c58";
    ctx.fillRect(0, 0, 2560, 1440);
    const blob = await new Promise<Blob>((resolve) => canvas.toBlob((b) => resolve(b!), "image/png"));
    const dt = new DataTransfer();
    dt.items.add(new File([blob], "qhd.png", { type: "image/png" }));
    const form = document.querySelector('[data-testid="chat-composer"]')!;
    form.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: dt }));
  });

  await expect(page.getByTestId("pending-image-item")).toHaveCount(1);
  await page.getByRole("button", { name: "发送" }).click();
  await waitForHandOver(page);

  expect(dispatchedBodies).toHaveLength(1);
  const sentImages = dispatchedBodies[0].images as Array<Record<string, unknown>>;
  expect(sentImages).toHaveLength(1);
  expect(sentImages[0].mime_type).toBe("image/webp");
  expect(String(sentImages[0].url)).toMatch(/^data:image\/webp;base64,/);
  expect(sentImages[0].width).toBe(1920);
  expect(sentImages[0].height).toBe(1080);
});
