# Frontend Chat Feed and UI Architecture

[简体中文](../../dev-details/前端聊天信息流与UI架构.md) · English · [日本語](../../ja/dev-details/前端聊天信息流与UI架构.md)

This note explains the Web chat view's data structures (a single feed array plus a tool-status table), how SSE events fold into the feed, the handoff between a live run and history, and the UI-layer conventions (Tailwind CSS v4 + shadcn/ui).

## Goals

- A chat displays what arrives in order from the moment the user sends: user message → intermediate reply → tool call → final reply → map → error.
- All entries live in one array; SSE events fold into it (append or update in place). Multiple arrays no longer separately hold history, live steps, progress, and streaming text only to be merged later.
- Tool completion/failure arrives asynchronously and is tracked in a separate status table; the entries themselves store only identity information.
- Intermediate replies are not collapsed when the final reply arrives; all remain visible.

## State Layout

| Store | Contents |
| --- | --- |
| `stores/chatFeedStore.ts` | The current session's `items: FeedItem[]` and `toolStatus: Record<key, ToolStatus>` |
| `stores/runStore.ts` | Transport state of the run being followed: connection, current phase, `awaitingAssistant` (locks the input), run id, reconnect hints |
| `stores/sessionStore.ts` | Session list, current session id/state, loading and sending flags |
| `stores/appStore.ts` | View mode, sidebar, input content |

## Sidebar: Session Search

- A search entry sits to the right of "Historical sessions"; clicking expands the entry into an input to the right, moves the icon toward the left edge, and shows a cancel button on the right. Canceling or pressing Escape clears the keyword and restores the history list.
- Search state exists only in `AppSidebar` (`searchOpen`, `inputValue`, `keyword`, `searchResults`). `inputValue` follows the input in real time; `keyword` is the committed search term. A keyword change triggers a `useEffect` that filters the current session list with `lib/session/search.ts`; when the session list changes because of sending, deletion, or a background refresh, the same effect recomputes.
- During a keyboard pinyin/Chinese IME composition, only `inputValue` updates and `keyword` is not committed; it is committed after `compositionend` (with blur as a mobile fallback), so an unconverted pinyin string such as `xingji` does not trigger filtering early. Pinyin typed directly in English mode is still searched immediately.
- Hits cover the title, preview, and `ChatSessionSummary.artifact_shops`. Arcade names match as plain text; arcades with pinyin go through a separate branch that first removes separators such as `-` and spaces, then compares `name_pinyin`, so both `yin-he` and `yinhe` match "银河电玩城".
- Search results reuse the normal session-row styling rather than a separate inverted style; the selected row uses the normal active style. Whether or not the input has a keyword, selecting a session exits search mode and collapses the input. When nothing matches, "No matching sessions" is shown.

## Feed Items

Defined in `lib/session/feed.ts`:

```ts
type FeedItem =
  | { kind: "user"; content }
  | { kind: "assistant"; content; outputId; streaming; final }
  | { kind: "tool"; callId; name; agent }
  | { kind: "map"; artifacts }
  | { kind: "error"; message };
// Each entry also has key, round (the index of the user message it belongs to), and at
```

- `assistant.final=false` is an intermediate reply, `final=true` is that turn's final reply; `streaming=true` means text is still arriving.
- Tool entries do not store status. `toolStatus[item.key]` is `running | completed | failed | cancelled`, and `ToolCallRow` subscribes only to its own entry.

### Stable Keys

Keys derive from the round and the entry's position within the round, and the live and historical paths generate the same key:

| Entry | Key |
| --- | --- |
| User message | `r{n}:user` |
| Reply (intermediate or final) | `r{n}:a{j}`, where j is the reply index within the round |
| Tool | `r{n}:t:{call_id}` |
| Map | `r{n}:map` |
| Error | `r{n}:e{j}` |

At handoff, history replaces the live feed, and React reuses existing nodes by key, so user bubbles and already displayed replies do not remount or flicker.

## SSE Folding Rules

The transport layer `lib/session/sse/runStream.ts` validates envelopes, deduplicates by cursor, reconnects a limited number of times, and assembles `assistant.token` by `output_id`. `hooks/useRunStream.ts` turns callbacks into pure updates of the feed:

| Input | Handling |
| --- | --- |
| `onText(outputId, text)` | `applyOutputText`: find the current round's reply by `output_id` and write the **full text**; otherwise append a `streaming` reply. Passing full text rather than a delta keeps results consistent after replay or reload |
| `onOutputSealed(outputId)` | `sealOutput`: a new `output_id` appeared, so the previous segment ended |
| `tool.started` | Append a tool entry with status `running`; also end any text still streaming (text before the tool call is already complete) |
| `tool.completed` / `tool.failed` | Update only `toolStatus`; only tools that are `running` or not yet present change, and replayed started or late completed events do not overwrite a terminal state |
| `assistant.completed` | Overwrite the text of the matching `output_id` (or the last streaming reply) with `reply` and mark it `final`; append if nothing matches |
| `session.failed` | Handle the fallback `reply` as above, then append an error entry |
| Map-related events | `mapArtifactsForEvent` computes the result and upserts the single `map` entry for the current round |
| Terminal `run.state` | `finishRun`: stop all streaming; mark tools still running as `failed` (`cancelled` when cancelled) |

`useSmoothText` only smooths the presentation layer: during streaming it reveals part of the remaining text each frame and shows the full text as soon as streaming ends; the feed always stores the real text.

## Display Grouping

The feed array itself stays flat; grouping happens only in the render layer (`toSegments` in `components/chat/ChatFeedList.tsx`):

- **Tool group**: Consecutive tool calls between two reply segments in the same round form one group (`ToolGroup`), whose key is `g:` plus the key of the group's first tool entry; it stays the same as the group grows or after handoff.
- **Default expanded state**: Only the tool group of the round whose SSE stream is still open (`runStore.runOpen`: set to true by `startStream`, false on a terminal state, abandoned reconnect, or local commit) is expanded by default. After the stream ends, it collapses to "called n tools", with "n failed" when there are failures. History and later new rounds also default to collapsed.
- **Manual toggle takes precedence**: States manually expanded or collapsed by the user are recorded per group key in `ChatFeedList` and cleared when switching sessions. Because keys are stable, handoff and later new rounds do not change the user's choice.
- **Map position**: A round's map entry always appears after all entries in that round, so a map inserted mid-run does not split the tool group.

As soon as the map card has drawable content (candidate arcades from `domain.arcade.results_ready`, or a route from `navigation.route_ready`), it shows a non-interactive AMap thumbnail above the card without waiting for the run to end; while a route is being planned it shows only a compact line. The thumbnail is the `preview` variant of `AgentMapCard` (drag and zoom disabled, no controls, with the route or markers), and clicking it opens the full map panel. The thumbnail mounts only when the card approaches the viewport (`useInView`), so long sessions do not create many map instances at once.

## Handoff and Recovery

- **Sending**: Optimistically append the user entry and set `awaitingAssistant=true` to lock the input; if dispatch fails, restore the feed snapshot from before sending, put the text back into the input, and append an error entry.
- **Terminal state**: Refetch the session detail, replace the feed with `feedFromDetail`, then release the input. If the detail load fails, `commitRunLocally` treats the current feed as history directly.
- **Run still running on refresh**: A subscription without a cursor replays the entire run from the start, so first use `withoutOpenRound` to remove steps of the unfinished round from history, then rebuild from the replay, avoiding duplicate intermediate replies.
- **`stream.reset`**: The server cannot replay (the cursor was evicted or the pending replay exceeded the cap) and `data.outputs` gives the full text of every `output_id` seen up to the reset id. The client first folds these into the feed with `applyOutputSnapshot` (same `output_id` updated in place, outputs first seen during the gap inserted in order) and marks the last output `streaming`; `runStream` then seeds its assembly buffer with the snapshot's last text so subsequent deltas extend it. The detail is loaded without reconnecting and the stream continues from the reset id; `mergeOpenRound` keeps live entries of the open round the detail still lacks, along with their tool status. Without a snapshot (older server) the behavior degrades to loading the detail and keeping the locally assembled text.
- **Errors**: Run failures, load failures, send failures, and exhausted reconnects all enter the feed as `error` entries; no separate error banner is used.

## Tool Allowlist

`TOOL_LABEL` in `lib/session/sse/chatStream.ts` is an allowlist: allowlisted tools show a Chinese alias and the corresponding lucide icon before the name (`TOOL_ICON` in `FeedItems.tsx`). While running, the icon is highlighted with a pulse animation and becomes static when finished. Non-allowlisted tools (such as MCP tools) are still listed, showing their original name without an icon. Status icons at the end of the row all have `role="img"` and a Chinese `aria-label` (running/completed/failed/cancelled).

When adding a built-in tool, register it in both `TOOL_LABEL` and `TOOL_ICON`.

## UI-Layer Conventions

- **Styling**: Tailwind CSS v4 (`@tailwindcss/vite`) + shadcn/ui (`components.json`, components under `src/components/ui/`), with animation classes from `tw-animate-css`. The previous per-module CSS has been removed; global styles remain only in `src/styles.css`.
- **Theme**: Retains the original brand colors, written as shadcn tokens in oklch (`--primary` brand green, `--accent` light-green selected surface, `--highlight` amber emphasis, `--destructive` error color), with the original background gradient preserved.
- **Fonts**: The whole site uses the `--font-sans` system font stack (PingFang SC / Noto Sans SC / Microsoft YaHei, etc.) and `--font-mono` for code; no remote fonts are loaded.
- **React 18 compatibility**: shadcn-generated components are written for React 19 (where `ref` is a normal prop). Under React 18, any component that needs to receive a ref must use `forwardRef`; currently these are `Textarea` and `SheetOverlay`. `SheetOverlay` is a direct child of a Radix Portal, and `Presence` needs its DOM node to decide whether the exit transition has finished; without it, the Sheet may never unmount after closing, and the console shows a "Function components cannot be given refs" warning. Watch for this warning after adding shadcn components.
- **Layout**: On wide screens (≥1024px) the sidebar is fixed on the left; on narrow screens it becomes a left-side Sheet drawer opened by the "Open sidebar" button in the top bar. Chat content is centered with a maximum width of 3xl, and the input is fixed at the bottom (Enter sends, Shift+Enter inserts a newline, IME composition does not send). Above the input, left-aligned small pill toggles for "思考模式" (thinking) and "联网搜索与抓取" (web tools) sit in a row (32px tall, icon + 12px label, `bg-accent` when on and `bg-card/90` with `text-muted-foreground` when off, with a pseudo element extending the touch hit area to 48px); the input row itself keeps only the text/voice area, the voice mode switch, and send. See [Rendering Agent Map Results](./智能体地图结果渲染.md) for the full map view.
- **Test selectors**: E2E uses `data-testid` and `data-kind` / `data-final` / `data-streaming` / `data-status` attributes rather than styling class names. Helper functions are in `apps/web/tests/e2e/test-support.ts`.

## Using shadcn/ui in This Project

Official entry points: [shadcn/ui](https://ui.shadcn.com/), [component directory](https://ui.shadcn.com/docs/components), [Vite installation guide](https://ui.shadcn.com/docs/installation/vite).

This project uses shadcn/ui's local component-source mode. Base components live in `apps/web/src/components/ui/`, and business components import them through `@/components/ui/...`. `@/` maps to `apps/web/src/`, not an npm package name. `apps/web/components.json` is configured with the `new-york` style, TypeScript, Lucide icons, CSS-variable theming, and `rsc: false`. The current components use the Radix UI family; when consulting the official site, choose the Radix UI version, and all links below point explicitly to that version.

> In one sentence: there is no `shadcn` npm package in the repository; components are copied-in source. New dependencies fall into four layers—Tailwind (styling), Radix (behavior), Lucide (icons), and the `cn` class-name utility. Removing any layer requires rewriting the corresponding capability. See the full list and review notes below.

### Components Introduced and Where They Are Used

Component files in the table are relative to `apps/web/src/components/ui/`; usage locations are relative to `apps/web/src/components/`.

| Component file | Usage and purpose in this project | Underlying implementation | Official docs |
| --- | --- | --- | --- |
| `button.tsx` | `AppSidebar`, `AppTopbar`, `chat/ChatComposer`, `arcade/ArcadeSearchPanel`, `map/MapActionBar`: new, search, send, pagination, and map action buttons | Native button; local variant table; `asChild` uses Radix Slot | [Button](https://ui.shadcn.com/docs/components/radix/button) |
| `input.tsx` | `arcade/ArcadeSearchPanel`: arcade name, page number, and other inputs | Native input | [Input](https://ui.shadcn.com/docs/components/radix/input) |
| `textarea.tsx` | `chat/ChatComposer`: multi-line chat input, with a business component handling height, sending, and IME behavior | Native textarea; locally adapted to React 18 with `forwardRef` | [Textarea](https://ui.shadcn.com/docs/components/radix/textarea) |
| `native-select.tsx` | `arcade/ArcadeSearchPanel`: province/city/district, game, and sorting selects | Native select, option, optgroup with a Lucide dropdown icon | [Native Select](https://ui.shadcn.com/docs/components/radix/native-select) |
| `checkbox.tsx` | `arcade/ArcadeSearchPanel`: arcade filter conditions | Radix Checkbox | [Checkbox](https://ui.shadcn.com/docs/components/radix/checkbox) |
| `label.tsx` | `arcade/ArcadeSearchPanel`: associates form fields through `htmlFor` | Radix Label | [Label](https://ui.shadcn.com/docs/components/radix/label) |
| `card.tsx` | `arcade/ArcadeSearchPanel`, `arcade/ArcadeDetailPage`: search and detail containers | Structural and styling wrapper around a native div | [Card](https://ui.shadcn.com/docs/components/radix/card) |
| `badge.tsx` | `arcade/ArcadeSearchPanel`, `chat/FeedItems`, `map/AgentMapCard`: result, phase, and map status labels | Native span; local variant table; supports Radix Slot | [Badge](https://ui.shadcn.com/docs/components/radix/badge) |
| `alert.tsx` | `ErrorMessage` in `chat/FeedItems`: error messages in the feed | Container with alert semantics; local variant table | [Alert](https://ui.shadcn.com/docs/components/radix/alert) |
| `sheet.tsx` | `AppSidebar`: narrow-screen left navigation; `chat/MapPanel`: wide-screen right map and narrow-screen bottom map panel | Radix Dialog, wrapping overlay, Portal, title, description, and close button | [Sheet](https://ui.shadcn.com/docs/components/radix/sheet) |

Similar component names do not mean the same-named official component is used: `AppSidebar` is a project-composed sidebar and does not use the official Sidebar; the `Field` inside `ArcadeSearchPanel` is a local label wrapper and does not use the official Field. The map bottom panel uses `Sheet side="bottom"` and does not use Drawer. `ChatComposer`, `ChatFeedList`, `FeedItems`, `ToolGroup`, and the chat feed model are all project implementations and do not use AI Elements chat or Prompt Input components.

### Where Dependencies Come From: shadcn Is Not an npm Dependency

shadcn/ui uses a "copy component source into the repository" model; `package.json` contains no `shadcn` runtime package. What is actually installed is the infrastructure supporting that source. Compared with before the change, `package.json` gained 6 runtime dependencies and 1 development dependency, all traceable to current official documentation:

| Dependency | Layer | Responsibility in this project | Consequence of removal |
| --- | --- | --- | --- |
| `tailwindcss`, `@tailwindcss/vite` | Style engine (build time) | Generates utility-class CSS and connects to Vite through the plugin in `vite.config.ts` | All `className` values stop working |
| `tw-animate-css` | Animation utilities (build time) | Provides Sheet enter/exit animation classes such as `animate-in` and `slide-in-from-*` (no longer built into Tailwind v4) | Sheet loses enter/exit animations |
| `radix-ui` | Behavior primitives (runtime) | Sheet (Dialog), Checkbox, Label, and Button/Badge `asChild` (Slot) | Would need native elements plus custom focus trapping, ESC closing, and scroll locking |
| `lucide-react` | Icons (runtime) | Business UI, tool status, and shadcn template icons; `components.json`'s `iconLibrary` is also Lucide | Would revert to inline SVG and diverge from component templates |
| `cn` | Class-name utility (runtime) | `cn()` in `src/lib/utils.ts`: conditional joining plus Tailwind conflict resolution (zero dependencies; the official replacement for `clsx` + `tailwind-merge`) | `className` overrides in business components would conflict |
| `@types/node` | Types (development) | Types for `node:path` and `node:url` in `vite.config.ts` | Affects editor hints only, not the build |

Official basis: the [Vite installation guide](https://ui.shadcn.com/docs/installation/vite) (the two Tailwind packages, `@types/node`, and the `@/*` alias) and [manual installation](https://ui.shadcn.com/docs/installation/manual) (`cn`, `lucide-react`, `tw-animate-css`, etc.; this project does not adopt its `class-variance-authority`, see below); the component registry (entries such as Button and Sheet declare `radix-ui`).

The official component source uses `cva`, but it is not in the Demo/Usage snippets: the demo only shows how to call `<Alert>`, and the Manual tab is needed to see `alert.tsx`. All three templates (radix / base / aria) begin with `import { cva } from "class-variance-authority"`, for example [aria-nova/alert.json](https://ui.shadcn.com/r/styles/aria-nova/alert.json). This project omits `cva` to reduce dependencies and uses local variant tables in Button/Badge/Alert; these three components therefore differ from the official templates. See the review notes for the trade-off.

The official "manual installation" page also mentions the `shadcn` and `cn` package names: this project calls the CLI temporarily with `pnpm dlx shadcn@latest` and does not add `shadcn` to dependencies; `cn` is already a project dependency, and the trade-off is covered in the dependency review notes below.

Runtime requirement: the frontend requires Node >= 22 (`cn`'s engines requirement). Both `.github/workflows/ci.yml` and `apps/web/Dockerfile` pin Node 22; local Node 20 receives an engine warning during installation.

Business components configure base components with `variant`, `size`, and `className`; shared appearance lives in `components/ui/`, while business state and interactions stay in business components, hooks, and stores. Prefer theme tokens such as `bg-card`, `text-primary`, and `text-muted-foreground` for colors; theme variables are maintained centrally in `src/styles.css`.

### Why `node_modules` Looks Larger

There are only 7 more dependency entries, but the installed tree grows noticeably, mainly for two reasons:

- `radix-ui` is Radix's aggregate package; one entry pulls in 55 transitive `@radix-ui/*` packages. Installing individual `@radix-ui/react-*` packages would turn 1 entry into 4 in `package.json` while reducing transitive packages only slightly; future `shadcn add` runs would still install the aggregate package, so it stays.
- Tailwind v4's build chain pulls in build-time packages such as `lightningcss` and `jiti`; `lucide-react` is about 48 MB installed, but Vite bundles only the icons actually imported.

The production build (`pnpm run build`) is about 392 KB of JS (130 KB gzip) and 49 KB of CSS (9.6 KB gzip); most of the size comes from React, the AMap loader, and chat logic, not shadcn components.

### Dependency Review Notes

- 2026-11: Removed the unused `src/components/ui/separator.tsx`. No business component referenced it; the Separator primitive from `radix-ui` still exists in the aggregate package, so `package.json` did not need to change.
- 2026-11: Node 20 → 22 (`.github/workflows/ci.yml`, `apps/web/Dockerfile`), and switched to the official recommendation of `cn` instead of `clsx` + `tailwind-merge`. Direct dependencies dropped from 2 to 1. The bundle grew by about 2.8 KB gzip, in exchange for one fewer direct dependency and faster class-name merging.
- 2026-11: Removed `class-variance-authority`. Button/Badge/Alert now use local variant tables, and `clsx` also disappeared from the dependency tree (previously only cva depended on it), reducing the bundle by another ~0.4 KB gzip. The cost is that these three components diverge from the official templates; when a future `shadcn add` brings in a component that uses cva, either reinstall cva or rewrite it the same way.
- Did not remove `radix-ui`: replacing Sheet/Checkbox/Label/Slot with native implementations would lose focus trapping, ESC closing, scroll locking, and similar behavior; the benefit is not worth it.
- Did not remove `lucide-react`: the installed size is large, but the production bundle tree-shakes on demand; reverting to inline SVG would make business components harder to maintain.

### `"use client"` and React 18 Compatibility

`label.tsx` currently keeps `"use client"` at the top, matching shadcn's [Label upstream template](https://github.com/shadcn-ui/ui/blob/main/apps/v4/registry/new-york-v4/ui/label.tsx).

It is the [client-boundary directive for React Server Components](https://react.dev/reference/rsc/use-client), recognized by environments that support RSC, such as the Next.js App Router. This project uses React 18, Vite, and `ReactDOM.createRoot`, with no RSC build chain configured, so the line has no effect and can be removed; it is neither syntax sugar from Radix or shadcn nor an indication that the project depends on Next.js.

When adding or updating templates, also check React version compatibility: `ChatComposer` currently needs access to the textarea DOM, so `Textarea` already forwards the ref with `forwardRef`. Do not directly copy React 19's style of treating ref as a normal prop; see the [React forwardRef documentation](https://react.dev/reference/react/forwardRef).

## shadcn CLI Notes

- This repository's `tsconfig.json` configures the `@/*` path alias, and Vite has a corresponding alias.
- The component registry declares `cn`, and this project has it installed. Project components import `cn` from `@/lib/utils` (that file re-exports the `cn` package); components generated by `shadcn add` that directly `import { cn } from "cn"` work as-is, or can be changed to `@/lib/utils` for consistency.
- If a new component generated by `shadcn add` imports `cva`, this project currently does not have it installed: either change the component's variants to a local mapping like Button/Badge/Alert, or re-add `cva` and update this document.
- After adding a component, confirm that `package.json` has not picked up unrelated dependencies.
