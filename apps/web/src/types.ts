export type CountryItem = {
  code: string;
  name: string;
  name_en?: string | null;
  count: number;
};

export type RegionItem = {
  code: string;
  name: string;
  count?: number | null;
};

export type ViewMode = "chat" | "arcades";

export type AppRoute =
  | { view: "chat"; sessionId?: string | null }
  | { view: "arcades" }
  | { view: "arcade_detail"; shopId: number | null; rawShopId: string };

export type ArcadeSortBy = "default" | "updated_at" | "id" | "arcade_count" | "title_quantity" | "distance";
export type SortOrder = "asc" | "desc";
export type CoordSystem = "gcj02" | "wgs84";
export type GeoSource = "catalog" | "geocode" | "client" | "route";
export type GeoPrecision = "exact" | "approx";

export type GeoPoint = {
  lng: number;
  lat: number;
  coord_system: CoordSystem;
  source: GeoSource;
  precision: GeoPrecision;
};

export type ArcadeGeo = {
  gcj02?: GeoPoint | null;
  wgs84?: GeoPoint | null;
  source: GeoSource;
  precision: GeoPrecision;
};

export type ArcadeOpeningHours = {
  day: "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";
  open: string;
  // "HH:MM", or "+1 HH:MM" when the shop closes after midnight.
  close: string;
};

export type ArcadeTitleSummary = {
  title_name: string;
  quantity?: number | null;
};

export type ArcadeSummary = {
  id: number;
  source: string;
  // Legacy single-source sessions stored only this field; new rows use `id`.
  source_id?: number;
  country_code?: string | null;
  name: string;
  name_pinyin?: string | null;
  address?: string | null;
  transport?: string | null;
  province_code?: string | null;
  province_name?: string | null;
  city_code?: string | null;
  city_name?: string | null;
  county_code?: string | null;
  county_name?: string | null;
  status?: string | number | null;
  type?: string | number | null;
  pay_type?: string | number | null;
  locked?: string | number | null;
  ea_status?: string | number | null;
  price?: string | number | null;
  start_time?: string | number | null;
  end_time?: string | number | null;
  fav_count?: number | null;
  updated_at?: string | null;
  arcade_count: number;
  titles?: ArcadeTitleSummary[];
  distance_m?: number | null;
  geo?: ArcadeGeo | null;
};

export type ArcadeTitle = {
  id?: number | null;
  title_id?: string | number | null;
  title_name?: string | null;
  quantity?: number | null;
  version?: string | null;
  coin?: string | number | null;
  eacoin?: string | number | null;
  comment?: string | null;
};

export type ArcadeDetail = ArcadeSummary & {
  comment?: string | null;
  comment_html?: string | null;
  url?: string | null;
  opening_hours?: ArcadeOpeningHours[] | null;
  image_thumb?: Record<string, unknown> | null;
  events: Array<Record<string, unknown>>;
  arcades: ArcadeTitle[];
  collab?: boolean | null;
};

export type PagedArcades = {
  items: ArcadeSummary[];
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
};

export type IntentType = "search" | "search_nearby" | "navigate";
export type ChatSessionStatus = "idle" | "running" | "completed" | "failed";
export type SessionStorageMode = "client" | "memory" | "supabase";

export type AppCapabilities = {
  session_storage: SessionStorageMode;
  llm_configured: boolean;
  amap_configured: boolean;
  legacy_import_available?: boolean;
};

export type ClientSessionTurnSnapshot = {
  role: "user" | "assistant" | "tool";
  content: string;
  agent?: string | null;
  name?: string | null;
  call_id?: string | null;
  worker_run_id?: string | null;
  scope?: "conversation" | "worker";
  payload?: Record<string, unknown>;
  created_at: string;
};

export type ClientSessionStateSnapshot = {
  session_id: string;
  client_id?: string | null;
  turn_index: number;
  active_subagent: string;
  intent: string;
  status: ChatSessionStatus;
  last_error?: string | null;
  turns: ClientSessionTurnSnapshot[];
  working_memory: Record<string, unknown>;
  previous_response_id?: string | null;
  created_at: string;
  updated_at: string;
};

export type ChatSessionUsage = {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cached_input_tokens: number;
  reasoning_tokens: number;
  total_tokens: number;
  cache_hit_rate: number | null;
};

export type ClientSessionCheckpoint = {
  session_id: string;
  run_id: string;
  revision: number;
  state: ClientSessionStateSnapshot;
  detail: ChatSessionDetail;
  summary: ChatSessionSummary;
};

export type ClientLocationContext = {
  lng: number;
  lat: number;
  accuracy_m?: number | null;
  country_code?: string | null;
  province?: string | null;
  city?: string | null;
  district?: string | null;
  township?: string | null;
  adcode?: string | null;
  formatted_address?: string | null;
  region_text?: string | null;
};

export type ReverseGeocodeRequest = {
  lng: number;
  lat: number;
  accuracy_m?: number | null;
};

export type ReverseGeocodeResponse = ClientLocationContext & {
  resolved: boolean;
};

export type ThinkingEffort = "none" | "medium";
export type ImageMimeType = "image/png" | "image/jpeg" | "image/webp" | "image/gif";

export type ChatImageAttachment = {
  id?: string | null;
  url: string;
  replay_url?: string | null;
  name?: string | null;
  mime_type?: ImageMimeType | null;
  size_bytes?: number | null;
  width?: number | null;
  height?: number | null;
};

export type PendingChatImage = ChatImageAttachment & {
  id: string;
};

export type ChatImageInputConfig = {
  max_count: number;
  max_bytes: number;
  max_total_bytes: number;
  allowed_mime_types: ImageMimeType[];
  allow_url: boolean;
};

export type ChatRequest = {
  session_id?: string;
  client_id?: string;
  message: string;
  images?: ChatImageAttachment[];
  intent?: IntentType;
  shop_id?: number;
  location?: ClientLocationContext;
  keyword?: string;
  province_code?: string;
  city_code?: string;
  county_code?: string;
  page_size?: number;
  reasoning_effort?: ThinkingEffort;
  disabled_tools?: string[];
  session_snapshot?: ClientSessionStateSnapshot;
  base_revision?: number;
};

export type ChatConfig = {
  web_fetch_enabled: boolean;
  web_search_enabled?: boolean;
  image_input?: ChatImageInputConfig;
};

export type MapEngine = "amap" | "maplibre";
export type MapProvider = "amap" | "tomtom" | "geoapify" | "google" | "none";

export type RouteSummary = {
  provider: MapProvider;
  mode: string;
  distance_m?: number | null;
  duration_s?: number | null;
  origin?: GeoPoint | null;
  destination?: GeoPoint | null;
  polyline: GeoPoint[];
  hint?: string | null;
};

export type AgentMapScene = "agent_candidates" | "agent_route";

export type ChatMapArtifacts = {
  shops: ArcadeSummary[];
  route?: RouteSummary | null;
  client_location?: ClientLocationContext | null;
  destination?: ArcadeSummary | null;
  view_payload?: Record<string, unknown> | null;
  route_pending?: boolean;
};

export type ChatRunStatus = "pending" | "running" | "cancelling" | "completed" | "failed" | "cancelled";

export type ChatRun = {
  run_id: string;
  status: ChatRunStatus;
};

export type ChatSessionDispatch = {
  session_id: string;
  run_id: string;
  status: ChatSessionStatus;
};

// One step of the round a user message started, in the order it happened.
export type ChatTurnStep =
  | { kind: "text"; agent?: string | null; content: string; created_at: string }
  | {
    kind: "tool";
    call_id?: string | null;
    name: string;
    agent?: string | null;
    status: "completed" | "failed";
    created_at: string;
  }
  | {
    kind: "compaction";
    compaction_id?: string | null;
    agent?: string | null;
    status: "completed" | "failed";
    created_at: string;
  };

export type ChatHistoryTurn = {
  role: "user" | "assistant" | "tool";
  content: string;
  images?: ChatImageAttachment[];
  name?: string | null;
  call_id?: string | null;
  map_artifacts?: ChatMapArtifacts | null;
  // Only on user turns: the intermediate replies and tool calls of that round.
  steps?: ChatTurnStep[];
  created_at: string;
};

export type ChatSessionArtifactShop = {
  name: string;
  name_pinyin?: string | null;
};

export type ChatSessionSummary = {
  session_id: string;
  title: string;
  preview?: string | null;
  intent: IntentType;
  status: ChatSessionStatus;
  turn_count: number;
  // Arcade names/pinyin from the session's map artifacts, projected by the
  // summary API so the sidebar can match them without loading details.
  artifact_shops?: ChatSessionArtifactShop[];
  created_at: string;
  updated_at: string;
  // Server-side pin timestamp; the sidebar lists pinned sessions first.
  pinned_at?: string | null;
};

export type ChatSessionDetail = {
  session_id: string;
  intent: IntentType;
  active_subagent: string;
  status: ChatSessionStatus;
  current_run?: ChatRun | null;
  last_error?: string | null;
  reply?: string | null;
  shops: ArcadeSummary[];
  route?: RouteSummary | null;
  client_location?: ClientLocationContext | null;
  destination?: ArcadeSummary | null;
  view_payload?: Record<string, unknown> | null;
  reasoning_effort?: ThinkingEffort;
  turn_count: number;
  created_at: string;
  updated_at: string;
  turns: ChatHistoryTurn[];
};

// Closed event catalog of the run stream; mirrors backend `app.session.events`
// (which also documents each event's data fields). Anything else is dropped.
export const RUN_EVENT_NAMES = [
  "session.started",
  "subagent.changed",
  "worker.started",
  "worker.completed",
  "worker.failed",
  "tool.started",
  "tool.completed",
  "tool.failed",
  "context.compaction_started",
  "context.compaction_completed",
  "context.compaction_failed",
  "navigation.route_ready",
  // The arcade domain's selected shops, before the final reply.
  "domain.arcade.results_ready",
  "assistant.token",
  "assistant.completed",
  "session.failed",
  "session.checkpoint_ready"
] as const;
export const CONTROL_EVENT_NAMES = ["run.state", "stream.reset"] as const;

export type ChatRunEventName = (typeof RUN_EVENT_NAMES)[number];
export type ChatControlEventName = (typeof CONTROL_EVENT_NAMES)[number];

// Transport envelope of one run event: kind "event" carries a business
// event, kind "control" a control event (run.state, stream.reset).
export type ChatStreamEnvelope = {
  id: number;
  session_id: string;
  run_id: string;
  kind: "event" | "control";
  event: ChatRunEventName | ChatControlEventName;
  output_id?: string;
  status?: ChatRunStatus;
  at: string;
  data: Record<string, unknown>;
};
