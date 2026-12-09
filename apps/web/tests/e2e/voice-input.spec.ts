import { expect, test, type Page } from "@playwright/test";
import { CHAT_INPUT, installChatApiMocks, installSpeechMocks } from "./test-support";

// Chromium exposes a synthetic microphone so the real capture + WAV path runs.
test.use({
  permissions: ["microphone"],
  launchOptions: {
    args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"]
  }
});

async function setup(
  page: Page,
  speechOptions: Parameters<typeof installSpeechMocks>[1] = {}
) {
  await installChatApiMocks(page);
  const speech = await installSpeechMocks(page, speechOptions);
  await page.goto("/");
  return speech;
}

async function enterVoiceMode(page: Page) {
  const toggle = page.getByTestId("voice-toggle");
  await expect(toggle).toBeEnabled();
  await toggle.click();
  const button = page.getByTestId("voice-button");
  await expect(button).toBeVisible();
  await expect(button).toBeEnabled();
  // Mode switches move focus asynchronously; wait for it before tests interact
  // with the page or blur the button.
  await expect(button).toBeFocused();
  return button;
}

async function holdVoiceButton(page: Page, holdMs = 700) {
  const button = await enterVoiceMode(page);
  await button.hover();
  await page.mouse.down();
  await expect(page.getByTestId("voice-indicator")).toContainText("正在聆听");
  await page.waitForTimeout(holdMs);
  await page.mouse.up();
}

function expectCompressedPayload(body: Buffer): void {
  // MediaRecorder emits WebM/Opus in Chromium; the multipart body must carry
  // both the EBML magic and the recorded MIME type.
  const ebml = Buffer.from([0x1a, 0x45, 0xdf, 0xa3]);
  expect(body.indexOf(ebml)).toBeGreaterThanOrEqual(0);
  expect(body.toString("latin1")).toContain("audio/webm");
}

test("holding the microphone button uploads compressed audio and fills the composer", async ({
  page
}) => {
  const speech = await setup(page, { transcript: "上海有哪些机厅" });

  await holdVoiceButton(page);

  await expect(page.getByPlaceholder(CHAT_INPUT)).toHaveValue("上海有哪些机厅");
  await expect(page.getByTestId("voice-indicator")).toHaveCount(0);
  // A finished transcript returns the composer to text mode.
  await expect(page.getByTestId("voice-button")).toHaveCount(0);
  await expect(page.getByTestId("voice-toggle")).toHaveAttribute("aria-pressed", "false");
  expect(speech.uploads).toHaveLength(1);
  expectCompressedPayload(speech.uploads[0]);
});

test("the toggle switches the composer between text and voice input", async ({ page }) => {
  await setup(page);
  const input = page.getByPlaceholder(CHAT_INPUT);
  const toggle = page.getByTestId("voice-toggle");

  await expect(toggle).toBeEnabled();
  await expect(input).toBeVisible();
  await expect(page.getByTestId("voice-button")).toHaveCount(0);

  await enterVoiceMode(page);
  await expect(input).toHaveCount(0);
  await expect(page.getByTestId("voice-button")).toContainText("按住说话");
  await expect(toggle).toHaveAttribute("aria-pressed", "true");

  await toggle.click();
  await expect(input).toBeVisible();
  await expect(page.getByTestId("voice-button")).toHaveCount(0);
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
});

test("releasing outside the button still ends capture", async ({ page }) => {
  const speech = await setup(page, { transcript: "松开后识别" });
  const button = await enterVoiceMode(page);
  await button.hover();
  await page.mouse.down();
  await expect(page.getByTestId("voice-indicator")).toContainText("正在聆听");
  await page.waitForTimeout(600);
  await page.mouse.move(10, 10);
  await page.mouse.up();

  await expect(page.getByPlaceholder(CHAT_INPUT)).toHaveValue("松开后识别");
  expect(speech.uploads).toHaveLength(1);
});

test("the focused hold-to-talk button supports keyboard capture", async ({ page }) => {
  await setup(page, { transcript: "键盘语音输入" });
  const button = await enterVoiceMode(page);
  await button.focus();

  await page.keyboard.down("Space");
  await expect(page.getByTestId("voice-indicator")).toContainText("正在聆听");
  await page.waitForTimeout(700);
  await page.keyboard.up("Space");

  await expect(page.getByPlaceholder(CHAT_INPUT)).toHaveValue("键盘语音输入");
});

test("capture stops automatically at the configured duration", async ({ page }) => {
  const speech = await setup(page, {
    transcript: "自动停止的语音",
    maxDurationSeconds: 1
  });
  const button = await enterVoiceMode(page);
  await button.hover();
  await page.mouse.down();
  await expect(page.getByTestId("voice-indicator")).toContainText("正在聆听");

  await expect(page.getByPlaceholder(CHAT_INPUT)).toHaveValue("自动停止的语音", {
    timeout: 10_000
  });
  await page.mouse.up();
  expect(speech.uploads).toHaveLength(1);
});

test("holding Space outside form controls records voice input in voice mode", async ({
  page
}) => {
  await setup(page, { transcript: "找一家有舞萌的机厅" });
  await enterVoiceMode(page);
  await page.evaluate(() => {
    if (document.activeElement instanceof HTMLElement) {
      document.activeElement.blur();
    }
  });

  await page.keyboard.down("Space");
  await expect(page.getByTestId("voice-indicator")).toContainText("正在聆听");
  await page.waitForTimeout(700);
  await page.keyboard.up("Space");

  await expect(page.getByPlaceholder(CHAT_INPUT)).toHaveValue("找一家有舞萌的机厅");
});

test("modifier+Space does not start voice capture", async ({ page }) => {
  await setup(page);
  await enterVoiceMode(page);
  await page.evaluate(() => {
    if (document.activeElement instanceof HTMLElement) {
      document.activeElement.blur();
    }
  });

  await page.keyboard.down("Shift");
  await page.keyboard.down("Space");
  await expect(page.getByTestId("voice-indicator")).toHaveCount(0);
  await page.keyboard.up("Space");
  await page.keyboard.up("Shift");
});

test("Space still types a space when the composer already has text", async ({ page }) => {
  await setup(page);
  const input = page.getByPlaceholder(CHAT_INPUT);

  await input.fill("maimai");
  await input.press("Space");

  await expect(input).toHaveValue("maimai ");
  await expect(page.getByTestId("voice-indicator")).toHaveCount(0);
});

test("transcription failure keeps the composer usable and shows Chinese copy", async ({
  page
}) => {
  await setup(page, {
    failureStatus: 503,
    failureDetail: "语音识别服务繁忙，请稍后重试。"
  });

  await holdVoiceButton(page);

  await expect(page.getByRole("alert")).toContainText("语音识别服务繁忙");
  // Voice mode stays active so the user can retry, and text input still works.
  await page.getByTestId("voice-toggle").click();
  const input = page.getByPlaceholder(CHAT_INPUT);
  await expect(input).toHaveValue("");
  await expect(input).toBeEnabled();
});

test("denied microphone permission shows an actionable error", async ({ page }) => {
  await installChatApiMocks(page);
  await installSpeechMocks(page);
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = () =>
      Promise.reject(new DOMException("denied", "NotAllowedError"));
  });
  await page.goto("/");

  const button = await enterVoiceMode(page);
  await button.hover();
  await page.mouse.down();

  await expect(page.getByRole("alert")).toContainText("麦克风权限被拒绝");
  await page.mouse.up();
});

test("the voice toggle is hidden when the backend reports ASR disabled", async ({ page }) => {
  await setup(page, { enabled: false });

  await expect(page.getByPlaceholder(CHAT_INPUT)).toBeVisible();
  await expect(page.getByTestId("voice-toggle")).toHaveCount(0);
  await expect(page.getByTestId("voice-button")).toHaveCount(0);
});

test("the voice toggle is disabled and muted when the browser cannot record", async ({
  page
}) => {
  await installChatApiMocks(page);
  await installSpeechMocks(page);
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: undefined
    });
  });
  await page.goto("/");

  const toggle = page.getByTestId("voice-toggle");
  await expect(toggle).toBeVisible();
  await expect(toggle).toBeDisabled();
  await expect(toggle).toHaveCSS("opacity", "0.5");
  await expect(page.getByPlaceholder(CHAT_INPUT)).toBeVisible();
});
