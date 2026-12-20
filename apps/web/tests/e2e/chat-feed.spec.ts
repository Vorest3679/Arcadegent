import { expect, test } from "@playwright/test";
import {
  appendUser,
  applyOutputSnapshot,
  applyOutputText,
  applyRunEvent,
  EMPTY_FEED,
  feedFromTurns,
  finishRun,
  mergeOpenRound,
  sealOutput,
  withoutOpenRound,
  type ChatFeed
} from "../../src/lib/session/feed";
import { assertChatSessionDetail, isStreamEnvelope } from "../../src/lib/session/schema";
import type { ChatHistoryTurn, ChatStreamEnvelope } from "../../src/types";

const user = (at: string, steps: ChatHistoryTurn["steps"] = []): ChatHistoryTurn => ({
  role: "user",
  content: "q",
  created_at: at,
  steps
});
const assistant = (at: string): ChatHistoryTurn => ({ role: "assistant", content: "a", created_at: at });

function envelope(id: number, event: ChatStreamEnvelope["event"], data: Record<string, unknown>, outputId?: string): ChatStreamEnvelope {
  return {
    id,
    session_id: "s",
    run_id: "r",
    kind: "event",
    event,
    output_id: outputId,
    at: `2026-01-01T00:00:0${id}Z`,
    data
  };
}

function toolEvent(id: number, event: ChatStreamEnvelope["event"], callId: string, tool = "db_query_tool"): ChatStreamEnvelope {
  return envelope(id, event, { tool, call_id: callId, active_subagent: "search_worker" });
}

const kinds = (feed: ChatFeed) => feed.items.map((item) => item.kind);

test("history turns become one ordered feed with tool status kept aside", () => {
  const feed = feedFromTurns([
    user("t1", [
      { kind: "text", agent: "main_agent", content: "先查一下", created_at: "t1a" },
      { kind: "tool", call_id: "c1", name: "db_query_tool", agent: "search_worker", status: "failed", created_at: "t1b" }
    ]),
    { ...assistant("t1c"), map_artifacts: { shops: [], route: null, view_payload: { scene: "agent_route" } } },
    user("t2")
  ]);
  expect(kinds(feed)).toEqual(["user", "assistant", "tool", "assistant", "map", "user"]);
  expect(feed.items.map((item) => item.key)).toEqual(["r0:user", "r0:a0", "r0:t:c1", "r0:a1", "r0:map", "r1:user"]);
  expect(feed.items[1]).toMatchObject({ final: false, streaming: false });
  expect(feed.items[3]).toMatchObject({ final: true });
  expect(feed.toolStatus).toEqual({ "r0:t:c1": "failed" });
});

test("live events append in arrival order and keep the keys the history will use", () => {
  let feed = appendUser(EMPTY_FEED, "q", "t0");
  feed = applyOutputText(feed, "out_a", "我先", "t1");
  feed = applyOutputText(feed, "out_a", "我先查一下。", "t1");
  feed = sealOutput(feed, "out_a");
  feed = applyRunEvent(feed, toolEvent(2, "tool.started", "c1"));
  feed = applyOutputText(feed, "out_b", "找到了", "t3");
  feed = applyRunEvent(feed, envelope(4, "assistant.completed", { reply: "找到了 Arcade One。" }, "out_b"));
  expect(kinds(feed)).toEqual(["user", "assistant", "tool", "assistant"]);
  expect(feed.items[1]).toMatchObject({ key: "r0:a0", content: "我先查一下。", streaming: false, final: false });
  expect(feed.items[3]).toMatchObject({ key: "r0:a1", content: "找到了 Arcade One。", streaming: false, final: true });

  const history = feedFromTurns([
    user("t0", [
      { kind: "text", content: "我先查一下。", created_at: "t1" },
      { kind: "tool", call_id: "c1", name: "db_query_tool", status: "completed", created_at: "t2" }
    ]),
    { role: "assistant", content: "找到了 Arcade One。", created_at: "t4" }
  ]);
  expect(history.items.map((item) => item.key)).toEqual(feed.items.map((item) => item.key));
});

test("tool events are idempotent under replay and the run end closes running tools", () => {
  let feed = appendUser(EMPTY_FEED, "q", "t0");
  const events = [
    toolEvent(1, "tool.started", "c1"),
    toolEvent(2, "tool.started", "c2", "geo_resolve_tool"),
    toolEvent(3, "tool.completed", "c1")
  ];
  for (const event of [...events, ...events]) {
    feed = applyRunEvent(feed, event);
  }
  expect(kinds(feed)).toEqual(["user", "tool", "tool"]);
  expect(feed.toolStatus).toEqual({ "r0:t:c1": "completed", "r0:t:c2": "running" });

  feed = finishRun(feed, "cancelled");
  expect(feed.toolStatus).toEqual({ "r0:t:c1": "completed", "r0:t:c2": "cancelled" });
});

test("a failed tool is not overwritten by a late completion", () => {
  let feed = appendUser(EMPTY_FEED, "q", "t0");
  for (const event of [toolEvent(1, "tool.started", "c1"), toolEvent(2, "tool.failed", "c1"), toolEvent(3, "tool.completed", "c1")]) {
    feed = applyRunEvent(feed, event);
  }
  expect(feed.toolStatus["r0:t:c1"]).toBe("failed");
});

test("a failed session keeps its fallback reply and appends the error", () => {
  let feed = appendUser(EMPTY_FEED, "q", "t0");
  feed = applyOutputText(feed, "out_x", "兜底", "t1");
  feed = applyRunEvent(feed, envelope(2, "session.failed", { reply: "兜底回复", error: "provider error" }, "out_x"));
  expect(kinds(feed)).toEqual(["user", "assistant", "error"]);
  expect(feed.items[1]).toMatchObject({ content: "兜底回复", final: true });
  expect(feed.items[2]).toMatchObject({ message: "provider error" });
});

test("route events upsert one map item per round", () => {
  let feed = appendUser(EMPTY_FEED, "q", "t0");
  feed = applyRunEvent(feed, envelope(1, "worker.started", { worker: "navigation_worker" }));
  feed = applyRunEvent(feed, envelope(2, "navigation.route_ready", { provider: "amap", mode: "walking", distance_m: 1200, polyline: [] }));
  const maps = feed.items.filter((item) => item.kind === "map");
  expect(maps).toHaveLength(1);
  expect(maps[0]).toMatchObject({ key: "r0:map", artifacts: { route: { distance_m: 1200 }, route_pending: true } });
});

test("selected shops fill the round's map before the run ends", () => {
  const shop = { id: 7, source: "bemanicn", name: "Arcade Seven", arcade_count: 1 };
  let feed = appendUser(EMPTY_FEED, "q", "t0");
  feed = applyRunEvent(feed, envelope(1, "domain.arcade.results_ready", { shops: [shop, "junk"] }));
  const [map] = feed.items.filter((item) => item.kind === "map");
  expect(map).toMatchObject({ key: "r0:map", artifacts: { shops: [shop], route: null, route_pending: false } });
  expect(map.kind === "map" && map.artifacts.view_payload).toMatchObject({ scene: "agent_candidates" });
  // An empty selection draws nothing.
  expect(applyRunEvent(appendUser(EMPTY_FEED, "q", "t0"), envelope(2, "domain.arcade.results_ready", { shops: [] })).items)
    .toHaveLength(1);

  // A route planned in the same round keeps its scene; the candidates come along.
  let routed = appendUser(EMPTY_FEED, "q", "t0");
  routed = applyRunEvent(routed, envelope(3, "navigation.route_ready", { provider: "amap", mode: "walking", polyline: [] }));
  routed = applyRunEvent(routed, envelope(4, "domain.arcade.results_ready", { shops: [shop] }));
  const routeMap = routed.items.find((item) => item.kind === "map");
  expect(routeMap).toMatchObject({ artifacts: { shops: [shop], route: { mode: "walking" } } });
});

test("a replayed run starts from the bare user message of the open round", () => {
  const feed = withoutOpenRound(feedFromTurns([
    user("t1"),
    assistant("t1a"),
    user("t2", [{ kind: "tool", call_id: "c9", name: "db_query_tool", status: "completed", created_at: "t2a" }])
  ]));
  expect(kinds(feed)).toEqual(["user", "assistant", "user"]);
  expect(feed.toolStatus).toEqual({});
});

test("a finished round is not stripped as the open round before the user turn is saved", () => {
  const feed = feedFromTurns([
    user("t1"),
    assistant("t1a"),
    user("t2"),
    assistant("t2a")
  ]);
  expect(withoutOpenRound(feed)).toBe(feed);
});

test("a reset snapshot replaces the skipped deltas and keeps later tokens on the same item", () => {
  let live = appendUser(EMPTY_FEED, "q", "t0");
  live = applyOutputText(live, "out_a", "我先", "t1");
  live = applyOutputText(live, "out_a", "我先查一下。", "t1");
  live = sealOutput(live, "out_a");
  live = applyOutputText(live, "out_b", "找到", "t3");

  // stream.reset: the server skipped events up to the reset id and sends the
  // full text of every output; out_b is still streaming.
  const reset = applyOutputSnapshot(
    live,
    [["out_a", "我先查一下。"], ["out_b", "找到 Arcade One"]],
    "t4"
  );
  expect(reset.items.map((item) => item.key)).toEqual(["r0:user", "r0:a0", "r0:a1"]);
  expect(reset.items[1]).toMatchObject({ content: "我先查一下。", streaming: false, final: false });
  expect(reset.items[2]).toMatchObject({ content: "找到 Arcade One", streaming: true, final: false });

  // A later delta extends the snapshot text instead of duplicating it.
  const continued = applyOutputText(reset, "out_b", "找到 Arcade One。", "t5");
  expect(continued.items).toHaveLength(3);
  expect(continued.items[2]).toMatchObject({ content: "找到 Arcade One。" });

  // Outputs first seen during the gap are appended in snapshot order.
  const gap = applyOutputSnapshot(
    applyOutputText(appendUser(EMPTY_FEED, "q", "t0"), "out_b", "尾部", "t1"),
    [["out_a", "开头"], ["out_b", "尾部"]],
    "t2"
  );
  expect(gap.items.map((item) => item.kind)).toEqual(["user", "assistant", "assistant"]);
  expect(gap.items[1]).toMatchObject({ content: "开头", streaming: false, outputId: "out_a" });
  expect(gap.items[2]).toMatchObject({ content: "尾部", streaming: true, outputId: "out_b" });
});

test("a reset detail keeps the output still streaming in the open round", () => {
  let live = appendUser(EMPTY_FEED, "q", "t0");
  live = applyOutputText(live, "out_a", "我先查一下。", "t1");
  live = applyRunEvent(live, toolEvent(2, "tool.started", "c1"));
  live = applyOutputText(live, "out_b", "找到", "t3");
  // The server persisted the first reply and the tool, not the output in progress.
  const detail = feedFromTurns([
    user("t0", [
      { kind: "text", content: "我先查一下。", created_at: "t1" },
      { kind: "tool", call_id: "c1", name: "db_query_tool", status: "completed", created_at: "t2" }
    ])
  ]);
  const merged = mergeOpenRound(detail, live);
  expect(merged.items.map((item) => item.key)).toEqual(["r0:user", "r0:a0", "r0:t:c1", "r0:a1"]);
  expect(merged.items[1]).toMatchObject({ content: "我先查一下。", streaming: false, outputId: "out_a" });
  expect(merged.items[3]).toMatchObject({ content: "找到", streaming: true, outputId: "out_b" });
  expect(merged.toolStatus["r0:t:c1"]).toBe("completed");
  // Later tokens of that output update the kept item instead of adding one.
  const continued = applyOutputText(merged, "out_b", "找到了", "t4");
  expect(continued.items).toHaveLength(4);
  // A second stream.reset still containing out_a updates in place instead of duplicating it.
  const resetAgain = applyOutputSnapshot(
    continued,
    [["out_a", "我先查一下。"], ["out_b", "找到了 Arcade One"]],
    "t5"
  );
  expect(resetAgain.items.map((item) => item.key)).toEqual(["r0:user", "r0:a0", "r0:t:c1", "r0:a1"]);
  expect(resetAgain.items[1]).toMatchObject({ content: "我先查一下。", streaming: false, outputId: "out_a" });
  expect(resetAgain.items[3]).toMatchObject({ content: "找到了 Arcade One", streaming: true, outputId: "out_b" });

  // Even when the client never saw out_a before detail loaded (outputId null),
  // a snapshot entry with the same trimmed text claims that step instead of
  // duplicating it or flipping it back to streaming.
  const claimed = applyOutputSnapshot(detail, [["out_a", "我先查一下。"]], "t6");
  expect(claimed.items.map((item) => item.key)).toEqual(["r0:user", "r0:a0", "r0:t:c1"]);
  expect(claimed.items[1]).toMatchObject({ content: "我先查一下。", streaming: false, outputId: "out_a" });
});

test("session schema rejects malformed payloads without echoing them", () => {
  const valid = {
    session_id: "s",
    status: "idle",
    shops: [],
    created_at: "t",
    turns: [user("t1", [{ kind: "tool", name: "x", status: "completed", created_at: "t" }])]
  };
  expect(assertChatSessionDetail(valid)).toBe(valid);
  expect(() => assertChatSessionDetail({ ...valid, turns: [{ role: "robot", content: "secret", created_at: "t" }] }))
    .toThrow(/格式不正确/);
  expect(() => assertChatSessionDetail({ ...valid, turns: [user("t", [{ kind: "tool", name: "x", status: "weird", created_at: "t" } as never])] }))
    .toThrow();
  expect(() => assertChatSessionDetail({ ...valid, current_run: { run_id: "r", status: "bogus" } })).toThrow();
  try {
    assertChatSessionDetail({ session_id: "secret-value" });
  } catch (error) {
    expect(String(error)).not.toContain("secret-value");
  }
  expect(isStreamEnvelope(toolEvent(1, "tool.started", "c"))).toBe(true);
  expect(isStreamEnvelope({ ...toolEvent(1, "tool.failed", "c"), id: "1" })).toBe(false);
});

test("events outside the catalog are not part of the stream contract", () => {
  const base = toolEvent(1, "tool.started", "c");
  expect(isStreamEnvelope({ ...base, event: "tool.progress" })).toBe(false);
  expect(isStreamEnvelope({ ...base, event: "run.state" })).toBe(false);
  expect(isStreamEnvelope({ ...base, kind: "control", event: "tool.started" })).toBe(false);
  expect(isStreamEnvelope({ ...base, kind: "control", event: "run.state", status: "running" })).toBe(true);
});
