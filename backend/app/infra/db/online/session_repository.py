"""Supabase-backed session repository using PostgREST table and RPC endpoints."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import re
from typing import Any
from urllib.parse import quote

import httpx

from app.agent.runtime.session_state import (
    AgentSessionState,
    client_can_access,
    client_matches_list_scope,
)
from app.infra.db.online.config import SupabaseRepositoryConfig
from app.infra.db.protocols import SessionStateRepository
from app.protocol.session_dto import (
    ChatSessionArtifactShopRecord,
    ChatSessionCreateDto,
    ChatSessionRecord,
    ChatSessionSummaryRecord,
)
from app.services.chat.chat_session_mapper import ChatSessionMapper
from app.services.chat.chat_session_summary import summary_record_from_state


_SAFE_POSTGREST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _encode_postgrest_eq(value: str) -> str:
    """Safely encode a PostgREST ``eq.<value>`` filter parameter."""
    return f"eq.{quote(value, safe='')}"


def _encode_postgrest_in(values: list[str]) -> str | None:
    """Build a safe PostgREST ``in.(...)`` filter from validated identifiers."""
    encoded: list[str] = []
    for item in values:
        if not isinstance(item, str) or not _SAFE_POSTGREST_ID_RE.fullmatch(item):
            continue
        encoded.append(f'"{item}"')
    if not encoded:
        return None
    return f"in.({','.join(encoded)})"


def _parse_artifact_shops(raw: Any) -> list[ChatSessionArtifactShopRecord]:
    """Parse the compact search index stored on a summary row."""
    if not isinstance(raw, list):
        return []
    shops: list[ChatSessionArtifactShopRecord] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        raw_pinyin = item.get("name_pinyin")
        pinyin = raw_pinyin.strip() if isinstance(raw_pinyin, str) and raw_pinyin.strip() else None
        shops.append(ChatSessionArtifactShopRecord(name=name.strip(), name_pinyin=pinyin))
    return shops


class SupabaseSessionStateRepository:
    """Persist chat sessions to the Supabase `chat_sessions` table and 1-RTT RPCs."""

    def __init__(
        self,
        config: SupabaseRepositoryConfig,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        base_url = config.url.rstrip("/")
        if not base_url:
            raise ValueError("supabase_url_required")
        if not config.key:
            raise ValueError("supabase_key_required")
        self._base_url = base_url
        self._key = config.key
        self._timeout = config.timeout_seconds
        self._limits = httpx.Limits(max_connections=100, max_keepalive_connections=50)
        self._client = client or httpx.Client(timeout=self._timeout, limits=self._limits)
        self._async_client: httpx.AsyncClient | None = None
        self._async_client_loop: asyncio.AbstractEventLoop | None = None

    def _get_async_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if (
            self._async_client is None
            or self._async_client.is_closed
            or self._async_client_loop is not loop
        ):
            self._async_client = httpx.AsyncClient(timeout=self._timeout, limits=self._limits)
            self._async_client_loop = loop
        return self._async_client

    async def aclose(self) -> None:
        if self._async_client is not None and not self._async_client.is_closed:
            await self._async_client.aclose()
        self._async_client = None
        self._async_client_loop = None

    def health(self) -> dict[str, Any]:
        response = self._http_get("/chat_sessions", params={"select": "count()"})
        payload = response.json()
        count = 0
        if isinstance(payload, list) and payload and isinstance(payload[0], dict):
            count = int(payload[0].get("count") or 0)
        return {"backend": "supabase", "reachable": True, "rows": count}

    def get_or_create_session(self, session_id: str) -> AgentSessionState:
        existing = self._fetch_by_id(session_id)
        if existing is not None:
            return deepcopy(existing)
        self._http_post(
            "/chat_sessions",
            payload=ChatSessionCreateDto(session_id=session_id).model_dump(mode="json"),
            params={"on_conflict": "session_id"},
            prefer="resolution=ignore-duplicates,return=minimal",
        )
        return AgentSessionState(session_id=session_id)

    def get_session_unscoped(self, session_id: str) -> AgentSessionState | None:
        """Internal trusted read bypassing client scope."""
        state = self._fetch_by_id(session_id)
        return deepcopy(state) if state is not None else None

    def get_session(self, session_id: str, *, client_id: str) -> AgentSessionState | None:
        """Read one session with strict client-scope access control."""
        if not client_id:
            return None
        state = self._fetch_by_id(session_id)
        if state is None or not client_can_access(state.client_id, client_id):
            return None
        return deepcopy(state)

    async def aget_session(self, session_id: str, *, client_id: str) -> AgentSessionState | None:
        """Async read of one session with strict client-scope access control."""
        if not client_id:
            return None
        state = await self._afetch_by_id(session_id)
        if state is None or not client_can_access(state.client_id, client_id):
            return None
        return deepcopy(state)

    async def averify_session_owner(self, session_id: str, *, client_id: str) -> bool:
        """Async lightweight ownership check selecting only session_id and client_id."""
        if not client_id:
            return False
        response = await self._ahttp_get(
            "/chat_sessions",
            params={
                "select": "session_id,client_id",
                "session_id": _encode_postgrest_eq(session_id),
                "limit": "1",
            },
        )
        rows = response.json()
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return False
        return client_can_access(rows[0].get("client_id"), client_id)

    def get_session_for_display(
        self, session_id: str, *, client_id: str
    ) -> AgentSessionState | None:
        """Read one session from the slim `chat_session_details` view."""
        if not client_id:
            return None
        response = self._http_get(
            "/chat_session_details",
            params={"select": "*", "session_id": _encode_postgrest_eq(session_id), "limit": "1"},
        )
        states = self._parse_state_list(response.json())
        if not states or not client_can_access(states[0].client_id, client_id):
            return None
        return states[0]

    async def aget_session_for_display(
        self, session_id: str, *, client_id: str
    ) -> AgentSessionState | None:
        """Async read of one session from the slim `chat_session_details` view."""
        if not client_id:
            return None
        response = await self._ahttp_get(
            "/chat_session_details",
            params={"select": "*", "session_id": _encode_postgrest_eq(session_id), "limit": "1"},
        )
        states = self._parse_state_list(response.json())
        if not states or not client_can_access(states[0].client_id, client_id):
            return None
        return states[0]

    def list_session_summaries(
        self, *, limit: int = 50, client_id: str
    ) -> list[ChatSessionSummaryRecord]:
        """History list via 1-RTT `arcadegent_list_session_summaries` RPC."""
        if not client_id:
            return []
        safe_limit = max(1, min(limit, 200))
        rpc_rows = self._rpc(
            "arcadegent_list_session_summaries",
            {"p_client_id": client_id, "p_limit": safe_limit},
        )
        rows = self._filter_summary_rows(rpc_rows, client_id=client_id)
        legacy_ids = [row["session_id"] for row in rows if row.get("title") is None]
        legacy: dict[str, ChatSessionSummaryRecord] = {}
        in_filter = _encode_postgrest_in(legacy_ids) if legacy_ids else None
        if in_filter is not None:
            pins = {r["session_id"]: str(r["pinned_at"]) for r in rows if r.get("pinned_at")}
            response = self._http_get("/chat_sessions", params={"select": "*", "session_id": in_filter})
            for state in self._parse_state_list(response.json()):
                legacy[state.session_id] = summary_record_from_state(state).model_copy(
                    update={"pinned_at": pins.get(state.session_id)}
                )
        return self._assemble_summaries(rows, legacy=legacy)

    async def alist_session_summaries(
        self, *, limit: int = 50, client_id: str
    ) -> list[ChatSessionSummaryRecord]:
        """Async history list via 1-RTT `arcadegent_list_session_summaries` RPC."""
        if not client_id:
            return []
        safe_limit = max(1, min(limit, 200))
        rpc_rows = await self._arun_rpc(
            "arcadegent_list_session_summaries",
            {"p_client_id": client_id, "p_limit": safe_limit},
        )
        rows = self._filter_summary_rows(rpc_rows, client_id=client_id)
        legacy_ids = [row["session_id"] for row in rows if row.get("title") is None]
        legacy: dict[str, ChatSessionSummaryRecord] = {}
        in_filter = _encode_postgrest_in(legacy_ids) if legacy_ids else None
        if in_filter is not None:
            pins = {r["session_id"]: str(r["pinned_at"]) for r in rows if r.get("pinned_at")}
            response = await self._ahttp_get("/chat_sessions", params={"select": "*", "session_id": in_filter})
            for state in self._parse_state_list(response.json()):
                legacy[state.session_id] = summary_record_from_state(state).model_copy(
                    update={"pinned_at": pins.get(state.session_id)}
                )
        return self._assemble_summaries(rows, legacy=legacy)

    def set_session_pinned(
        self, session_id: str, *, pinned: bool, client_id: str
    ) -> ChatSessionSummaryRecord | None:
        """Pin/unpin via 1-RTT `arcadegent_set_session_pinned` RPC."""
        if not client_id:
            return None
        rpc_rows = self._rpc(
            "arcadegent_set_session_pinned",
            {"p_session_id": session_id, "p_client_id": client_id, "p_pinned": pinned},
        )
        row = self._extract_owned_pin_row(rpc_rows, client_id=client_id)
        if row is None:
            return None
        pin_val = str(row["pinned_at"]) if row.get("pinned_at") else None
        if row.get("title") is None:
            state = self._fetch_by_id(session_id)
            return None if state is None else summary_record_from_state(state).model_copy(update={"pinned_at": pin_val})
        return self._summary_from_row(row, pinned_at=pin_val)

    async def aset_session_pinned(
        self, session_id: str, *, pinned: bool, client_id: str
    ) -> ChatSessionSummaryRecord | None:
        """Async pin/unpin via 1-RTT `arcadegent_set_session_pinned` RPC."""
        if not client_id:
            return None
        rpc_rows = await self._arun_rpc(
            "arcadegent_set_session_pinned",
            {"p_session_id": session_id, "p_client_id": client_id, "p_pinned": pinned},
        )
        row = self._extract_owned_pin_row(rpc_rows, client_id=client_id)
        if row is None:
            return None
        pin_val = str(row["pinned_at"]) if row.get("pinned_at") else None
        if row.get("title") is None:
            state = await self._afetch_by_id(session_id)
            return None if state is None else summary_record_from_state(state).model_copy(update={"pinned_at": pin_val})
        return self._summary_from_row(row, pinned_at=pin_val)

    def delete_session(self, session_id: str, *, client_id: str) -> bool:
        if not client_id:
            return False
        response = self._http_get(
            "/chat_sessions",
            params={
                "select": "session_id,client_id",
                "session_id": _encode_postgrest_eq(session_id),
                "limit": "1",
            },
        )
        rows = response.json()
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return False
        if not client_can_access(rows[0].get("client_id"), client_id):
            return False
        self._http_delete(f"/chat_sessions?session_id={_encode_postgrest_eq(session_id)}")
        return True

    def save_session(self, state: AgentSessionState) -> None:
        record = ChatSessionMapper.to_record(state)
        self._http_post(
            "/chat_sessions",
            payload=record.model_dump(mode="json"),
            params={"on_conflict": "session_id"},
            prefer="resolution=merge-duplicates,return=minimal",
        )

    @staticmethod
    def _filter_summary_rows(payload: Any, *, client_id: str) -> list[dict[str, Any]]:
        if not isinstance(payload, list):
            raise RuntimeError("supabase_session_invalid_response")
        return [
            row
            for row in payload
            if isinstance(row, dict) and client_matches_list_scope(row.get("client_id"), client_id)
        ]

    @staticmethod
    def _extract_owned_pin_row(payload: Any, *, client_id: str) -> dict[str, Any] | None:
        if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
            return None
        row = payload[0]
        return row if client_can_access(row.get("client_id"), client_id) else None

    @classmethod
    def _assemble_summaries(
        cls,
        rows: list[dict[str, Any]],
        *,
        legacy: dict[str, ChatSessionSummaryRecord],
    ) -> list[ChatSessionSummaryRecord]:
        summaries: list[ChatSessionSummaryRecord] = []
        for row in rows:
            sid = row["session_id"]
            if sid in legacy:
                summaries.append(legacy[sid])
            elif row.get("title") is not None:
                pin_val = str(row["pinned_at"]) if row.get("pinned_at") else None
                summaries.append(cls._summary_from_row(row, pinned_at=pin_val))
        return summaries

    @staticmethod
    def _summary_from_row(row: dict[str, Any], *, pinned_at: str | None) -> ChatSessionSummaryRecord:
        return ChatSessionSummaryRecord(
            session_id=row["session_id"],
            client_id=row.get("client_id"),
            intent=row.get("intent") or "search",
            status=row.get("status") or "idle",
            title=row["title"],
            preview=row.get("preview"),
            turn_count=int(row.get("visible_turn_count") or 0),
            artifact_shops=_parse_artifact_shops(row.get("artifact_shops")),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            pinned_at=pinned_at,
        )

    def _fetch_by_id(self, session_id: str) -> AgentSessionState | None:
        response = self._http_get(
            "/chat_sessions",
            params={"select": "*", "session_id": _encode_postgrest_eq(session_id), "limit": "1"},
        )
        states = self._parse_state_list(response.json())
        return states[0] if states else None

    async def _afetch_by_id(self, session_id: str) -> AgentSessionState | None:
        response = await self._ahttp_get(
            "/chat_sessions",
            params={"select": "*", "session_id": _encode_postgrest_eq(session_id), "limit": "1"},
        )
        states = self._parse_state_list(response.json())
        return states[0] if states else None

    def _parse_state_list(self, payload: Any) -> list[AgentSessionState]:
        if not isinstance(payload, list):
            raise RuntimeError("supabase_session_invalid_response")
        states: list[AgentSessionState] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            record = ChatSessionRecord.model_validate(item)
            states.append(ChatSessionMapper.from_record(record))
        return states

    def _headers(self, prefer: str | None = None) -> dict[str, str]:
        headers: dict[str, str] = {
            "apikey": self._key,
            "Authorization": f"Bearer {self._key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        return headers

    def _http_get(self, path: str, params: dict[str, str] | None = None) -> httpx.Response:
        response = self._client.get(
            f"{self._base_url}/rest/v1{path}",
            headers=self._headers(),
            params=params,
        )
        self._raise_for_status("GET", path, response)
        return response

    def _http_post(
        self,
        path: str,
        *,
        payload: dict[str, Any],
        params: dict[str, str] | None = None,
        prefer: str | None = None,
    ) -> httpx.Response:
        response = self._client.post(
            f"{self._base_url}/rest/v1{path}",
            headers=self._headers(prefer=prefer),
            params=params,
            json=payload,
        )
        self._raise_for_status("POST", path, response)
        return response

    def _http_delete(self, path: str) -> httpx.Response:
        response = self._client.delete(
            f"{self._base_url}/rest/v1{path}",
            headers=self._headers(),
        )
        self._raise_for_status("DELETE", path, response)
        return response

    def _rpc(self, function_name: str, payload: dict[str, Any]) -> Any:
        response = self._http_post(f"/rpc/{function_name}", payload=payload)
        return response.json() if response.content else None

    async def _ahttp_get(self, path: str, params: dict[str, str] | None = None) -> httpx.Response:
        client = self._get_async_client()
        response = await client.get(
            f"{self._base_url}/rest/v1{path}",
            headers=self._headers(),
            params=params,
        )
        self._raise_for_status("GET", path, response)
        return response

    async def _arun_rpc(self, function_name: str, payload: dict[str, Any]) -> Any:
        client = self._get_async_client()
        response = await client.post(
            f"{self._base_url}/rest/v1/rpc/{function_name}",
            headers=self._headers(),
            json=payload,
        )
        self._raise_for_status("POST", f"/rpc/{function_name}", response)
        return response.json() if response.content else None

    @staticmethod
    def _raise_for_status(method: str, path: str, response: httpx.Response) -> None:
        if response.status_code >= 400:
            message = response.text[:500]
            raise RuntimeError(
                f"supabase_session_request_failed:{method}:{path}:{response.status_code}:{message}"
            )


def build_supabase_session_repository(config: SupabaseRepositoryConfig) -> SessionStateRepository:
    """Factory that returns the repository typed as the protocol."""
    return SupabaseSessionStateRepository(config)
