"""Repository protocols shared by runtime APIs and builtin tools."""

from __future__ import annotations

from typing import Any, Literal, Protocol

from app.agent.runtime.ports import SessionStore
from app.agent.runtime.session_state import AgentSessionState
from app.protocol.session_dto import ChatSessionSummaryRecord


class ArcadeRepository(Protocol):
    """Read contract for arcade shop repositories."""

    def health(self) -> dict[str, Any]:
        """Return diagnostics for the active repository backend."""
        ...

    def list_shops(
        self,
        *,
        keyword: str | None,
        province_code: str | None,
        city_code: str | None,
        county_code: str | None,
        has_arcades: bool | None,
        page: int,
        page_size: int,
        country_code: str | None = None,
        shop_name: str | None = None,
        title_name: str | None = None,
        province_name: str | None = None,
        city_name: str | None = None,
        county_name: str | None = None,
        sort_by: str = "default",
        sort_order: Literal["asc", "desc"] | str = "desc",
        sort_title_name: str | None = None,
        origin_lng: float | None = None,
        origin_lat: float | None = None,
        origin_coord_system: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Filter and paginate arcade shops."""
        ...

    def get_shop(self, shop_id: int) -> dict[str, Any] | None:
        """Fetch one shop by its merged-catalog id."""
        ...

    def list_countries(self) -> list[dict[str, Any]]:
        """Return available country/region choices with counts."""
        ...

    def list_provinces(self, country_code: str | None = None) -> list[dict[str, Any]]:
        """Return first-level region choices (defaults to China when omitted)."""
        ...

    def list_cities(
        self,
        province_code: str | None = None,
        *,
        country_code: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return city choices under a province code or across a country."""
        ...

    def list_counties(self, city_code: str) -> list[dict[str, Any]]:
        """Return county choices under a city code."""
        ...


class SessionStateRepository(SessionStore, Protocol):
    """Persistence contract of the session store.

    Extends the kernel's ``SessionStore`` port (``get_or_create_session`` and
    ``save_session``) with the reads the HTTP API and history list need.
    """

    def health(self) -> dict[str, Any]:
        """Return diagnostics for the active repository backend."""
        ...

    def get_session_unscoped(self, session_id: str) -> AgentSessionState | None:
        """Internal trusted read bypassing client scope (never call from HTTP handlers)."""
        ...

    def get_session(self, session_id: str, *, client_id: str) -> AgentSessionState | None:
        """Return a deep-copied session state for API serialization.

        Requires a non-empty ``client_id`` matching the session's owner; otherwise
        returns ``None``.
        """
        ...

    def get_session_for_display(
        self, session_id: str, *, client_id: str
    ) -> AgentSessionState | None:
        """Like ``get_session`` but reduced to what the session detail API shows.

        Tool results, worker text and ``worker_runs`` are left out; the result
        must not be saved back or fed to the runtime.
        """
        ...

    def list_session_summaries(
        self,
        *,
        limit: int = 50,
        client_id: str,
    ) -> list[ChatSessionSummaryRecord]:
        """Return summaries for the history list, newest first, without loading turns."""
        ...

    def delete_session(self, session_id: str, *, client_id: str) -> bool:
        """Delete one session by id; return True when it existed and belonged to ``client_id``."""
        ...

    def set_session_pinned(
        self, session_id: str, *, pinned: bool, client_id: str
    ) -> ChatSessionSummaryRecord | None:
        """Pin or unpin one session and return its updated summary.

        Returns ``None`` when the session is missing or owned by another client.
        Pin changes must not alter the session's ``updated_at``.
        """
        ...
