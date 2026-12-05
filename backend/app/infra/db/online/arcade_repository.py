"""Supabase-backed arcade repository using PostgREST RPC endpoints."""

from __future__ import annotations

from typing import Any, Literal

import httpx

from app.infra.db.identity import shop_id_of
from app.infra.db.online.config import SupabaseRepositoryConfig


def _with_shop_id(row: dict[str, Any]) -> dict[str, Any]:
    """Expose the single-source ``source_id`` as the merged catalog ``id``.

    Per-row upstream refs are dropped so online and JSONL rows have the same
    ``id`` + ``source`` shape.
    """
    cleaned = {
        key: value
        for key, value in row.items()
        if key not in {"source_id", "source_url", "sources", "shop_key"}
    }
    if cleaned.get("id") is not None:
        return cleaned
    shop_id = shop_id_of(row)
    return {**cleaned, "id": shop_id} if shop_id is not None else cleaned


class SupabaseArcadeRepository:
    """Read arcade data through versioned Supabase RPC functions."""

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
        self._client = client or httpx.Client(timeout=config.timeout_seconds)

    def health(self) -> dict[str, Any]:
        payload = self._rpc("arcadegent_data_health", {})
        if not isinstance(payload, dict):
            raise RuntimeError("supabase_rpc_invalid_response:arcadegent_data_health")
        payload.setdefault("backend", "supabase")
        return payload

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
        rpc_payload = {
            "p_keyword": keyword,
            "p_province_code": province_code,
            "p_city_code": city_code,
            "p_county_code": county_code,
            "p_province_name": province_name,
            "p_city_name": city_name,
            "p_county_name": county_name,
            "p_has_arcades": has_arcades,
            "p_page": page,
            "p_page_size": page_size,
            "p_sort_by": sort_by,
            "p_sort_order": sort_order,
            "p_sort_title_name": sort_title_name,
            "p_origin_lng": origin_lng,
            "p_origin_lat": origin_lat,
            "p_origin_coord_system": origin_coord_system,
        }
        if country_code is not None and country_code.strip():
            rpc_payload["p_country_code"] = country_code.strip().upper()
        if shop_name is not None and shop_name.strip():
            rpc_payload["p_shop_name"] = shop_name
        if title_name is not None and title_name.strip():
            rpc_payload["p_title_name"] = title_name

        try:
            payload = self._rpc(
                "arcadegent_search_shops",
                rpc_payload,
            )
        except RuntimeError:
            has_optional_params = any(
                key in rpc_payload for key in ("p_country_code", "p_shop_name", "p_title_name")
            )
            if not has_optional_params:
                raise
            # Step down gracefully when an older deployed RPC signature lacks newer params.
            fallback_payload = dict(rpc_payload)
            if "p_country_code" in fallback_payload:
                fallback_payload.pop("p_country_code", None)
                try:
                    payload = self._rpc("arcadegent_search_shops", fallback_payload)
                except RuntimeError:
                    if "p_shop_name" not in fallback_payload and "p_title_name" not in fallback_payload:
                        raise
                    fallback_payload.pop("p_shop_name", None)
                    fallback_payload.pop("p_title_name", None)
                    fallback_payload["p_keyword"] = " ".join(
                        dict.fromkeys(
                            term.strip()
                            for term in (keyword, shop_name, title_name)
                            if isinstance(term, str) and term.strip()
                        )
                    )
                    payload = self._rpc("arcadegent_search_shops", fallback_payload)
            else:
                fallback_payload.pop("p_shop_name", None)
                fallback_payload.pop("p_title_name", None)
                fallback_payload["p_keyword"] = " ".join(
                    dict.fromkeys(
                        term.strip()
                        for term in (keyword, shop_name, title_name)
                        if isinstance(term, str) and term.strip()
                    )
                )
                payload = self._rpc("arcadegent_search_shops", fallback_payload)
        if not isinstance(payload, dict):
            raise RuntimeError(
                f"supabase_rpc_invalid_response:arcadegent_search_shops:{type(payload).__name__}"
            )
        rows = payload.get("rows")
        total = payload.get("total")
        if not isinstance(rows, list) or not isinstance(total, int):
            import json

            preview = json.dumps(payload, ensure_ascii=False)[:500]
            raise RuntimeError(
                f"supabase_rpc_invalid_shape:arcadegent_search_shops:{preview}"
            )
        return [_with_shop_id(row) for row in rows if isinstance(row, dict)], total

    def get_shop(self, shop_id: int) -> dict[str, Any] | None:
        # The deployed RPC stays single-source and keys rows by ``source_id``;
        # BEMANICN ids are preserved in the merged catalog, so the lookup is
        # unchanged for the online read model.
        payload = self._rpc("arcadegent_get_shop", {"p_source_id": shop_id})
        if payload is None:
            return None
        if not isinstance(payload, dict):
            raise RuntimeError("supabase_rpc_invalid_response:arcadegent_get_shop")
        return _with_shop_id(payload)

    def list_countries(self) -> list[dict[str, Any]]:
        try:
            payload = self._rpc(
                "arcadegent_list_regions",
                {"p_level": "country", "p_parent_code": None},
            )
        except RuntimeError:
            # Older deployed RPC only supports province/city/county for China.
            return [{"code": "CN", "name": "中国", "name_en": "China", "count": 0}]
        if not isinstance(payload, list):
            raise RuntimeError("supabase_rpc_invalid_response:arcadegent_list_regions")
        countries: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            code = item.get("code")
            name = item.get("name")
            if isinstance(code, str) and isinstance(name, str):
                entry: dict[str, Any] = {
                    "code": code,
                    "name": name,
                    "name_en": item.get("name_en") if isinstance(item.get("name_en"), str) else None,
                    "count": int(item.get("count") or 0),
                }
                countries.append(entry)
        return countries

    def list_provinces(self, country_code: str | None = None) -> list[dict[str, Any]]:
        parent = country_code.strip().upper() if country_code and country_code.strip() else None
        return self._list_regions(level="province", parent_code=parent)

    def list_cities(
        self,
        province_code: str | None = None,
        *,
        country_code: str | None = None,
    ) -> list[dict[str, Any]]:
        if province_code:
            return self._list_regions(level="city", parent_code=province_code)
        if country_code and country_code.strip():
            try:
                return self._list_regions(level="country_cities", parent_code=country_code.strip().upper())
            except RuntimeError:
                return []
        return []

    def list_counties(self, city_code: str) -> list[dict[str, Any]]:
        return self._list_regions(level="county", parent_code=city_code)

    def _list_regions(self, *, level: str, parent_code: str | None) -> list[dict[str, Any]]:
        payload = self._rpc(
            "arcadegent_list_regions",
            {
                "p_level": level,
                "p_parent_code": parent_code,
            },
        )
        if not isinstance(payload, list):
            raise RuntimeError("supabase_rpc_invalid_response:arcadegent_list_regions")
        regions: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            code = item.get("code")
            name = item.get("name")
            if isinstance(code, str) and isinstance(name, str):
                entry: dict[str, Any] = {"code": code, "name": name}
                if isinstance(item.get("count"), int) and not isinstance(item.get("count"), bool):
                    entry["count"] = item["count"]
                regions.append(entry)
        return regions

    def _rpc(self, function_name: str, payload: dict[str, Any]) -> Any:
        response = self._client.post(
            f"{self._base_url}/rest/v1/rpc/{function_name}",
            headers={
                "apikey": self._key,
                "Authorization": f"Bearer {self._key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        if response.status_code >= 400:
            message = response.text[:500]
            raise RuntimeError(
                f"supabase_rpc_failed:{function_name}:{response.status_code}:{message}"
            )
        if not response.content:
            return None
        return response.json()
