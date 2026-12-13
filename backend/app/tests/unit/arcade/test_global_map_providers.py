"""Global provider parsing, fallback, and coordinate-prep tests (no network)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.agent.tools.base import ToolOutcome
from app.agent.tools.spec import ToolContext
from app.core.arcade_wiring import build_arcade_services
from app.core.config import Settings
from app.domain.arcade.tools.executors import place_geocode as place_geocode_executor
from app.domain.arcade.tools.executors.route_plan import _shop_point, prepare_arguments
from app.domain.arcade.tools.geo_resolve_tool import GeoResolveTool
from app.domain.arcade.tools.place_geocode_tool import PlaceGeocodeTool
from app.domain.arcade.tools.place_providers import (
    GeocodedPlace,
    GeoapifyPlaceGeocoder,
    TomTomGeocoder,
)
from app.domain.arcade.tools.route_plan_tool import RoutePlanTool
from app.domain.arcade.tools.route_providers import (
    GeoapifyRouteProvider,
    TomTomRouteProvider,
)
from app.protocol.messages import (
    Location,
    ReverseGeocodeRequest,
    ReverseGeocodeResponse,
    RouteSummaryDto,
)
from app.services.arcade.arcade_geo_resolver import ArcadeGeoResolver, ArcadeGeoResolverConfig
from app.services.geo.coordinate_transform import wgs84_to_gcj02
from app.services.geo.global_map_config import MapProviderError, TomTomConfig
from app.services.geo.global_reverse_geocoder import (
    CompositeReverseGeocoder,
    GeoapifyReverseGeocoder,
    TomTomReverseGeocoder,
)


def _route(provider: str) -> RouteSummaryDto:
    return RouteSummaryDto(
        provider=provider,  # type: ignore[arg-type]
        mode="walking",
        distance_m=100,
        duration_s=60,
    )


def test_tomtom_route_parse() -> None:
    payload = {
        "routes": [
            {
                "summary": {"lengthInMeters": 1250, "travelTimeInSeconds": 900},
                "legs": [
                    {
                        "points": [
                            {"latitude": 35.6812, "longitude": 139.7671},
                            {"latitude": 35.6820, "longitude": 139.7690},
                        ]
                    }
                ],
            }
        ]
    }
    route = TomTomRouteProvider._parse_route(
        payload,
        mode="walking",
        origin=Location(lng=139.76, lat=35.68),
        destination=Location(lng=139.77, lat=35.69),
    )
    assert route.provider == "tomtom"
    assert route.distance_m == 1250
    assert route.duration_s == 900
    assert route.polyline[0].coord_system == "wgs84"
    assert route.origin is not None and route.origin.coord_system == "wgs84"


def test_geoapify_route_parse_multiline() -> None:
    payload = {
        "features": [
            {
                "properties": {"distance": 800.4, "time": 600.2},
                "geometry": {
                    "type": "MultiLineString",
                    "coordinates": [[[139.76, 35.68], [139.761, 35.681]], [[139.762, 35.682]]],
                },
            }
        ]
    }
    route = GeoapifyRouteProvider._parse_route(
        payload,
        mode="walking",
        origin=Location(lng=139.76, lat=35.68),
        destination=Location(lng=139.77, lat=35.69),
    )
    assert route.provider == "geoapify"
    assert route.distance_m == 800
    assert route.duration_s == 600
    assert len(route.polyline) == 3


def test_geoapify_place_parse_accepts_both_json_and_geojson() -> None:
    json_payload = {
        "results": [
            {
                "lon": 139.7745,
                "lat": 35.6984,
                "name": "秋葉原駅",
                "formatted": "秋葉原駅, 千代田区, 東京都, 日本",
                "country_code": "jp",
            }
        ]
    }
    place_json = GeoapifyPlaceGeocoder._parse_place(json_payload)
    assert place_json is not None
    assert (place_json.lng, place_json.lat) == (139.7745, 35.6984)
    assert place_json.country_code == "JP"
    assert place_json.provider == "geoapify"

    geojson_payload = {
        "features": [
            {
                "geometry": {"type": "Point", "coordinates": [139.7745, 35.6984]},
                "properties": {
                    "lon": 139.7745,
                    "lat": 35.6984,
                    "name": "秋葉原駅",
                    "formatted": "秋葉原駅, 千代田区, 東京都, 日本",
                    "country_code": "jp",
                },
            }
        ]
    }
    place_geojson = GeoapifyPlaceGeocoder._parse_place(geojson_payload)
    assert place_geojson is not None
    assert (place_geojson.lng, place_geojson.lat) == (139.7745, 35.6984)
    assert place_geojson.country_code == "JP"


def test_geoapify_reverse_parse_accepts_format_json_results() -> None:
    payload = {
        "results": [
            {
                "country_code": "jp",
                "state": "東京都",
                "city": "千代田区",
                "district": "外神田",
                "formatted": "東京都千代田区外神田",
            }
        ]
    }
    resp = GeoapifyReverseGeocoder._parse_reverse(
        payload,
        ReverseGeocodeRequest(lng=139.771, lat=35.700),
    )
    assert resp.resolved is True
    assert resp.country_code == "JP"
    assert resp.city == "千代田区"


@pytest.mark.parametrize(
    ("payload", "expected_city"),
    [
        (
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [139.771, 35.700]},
                "properties": {
                    "address": {
                        "countryCodeISO3": "JPN",
                        "countrySubdivision": "Tokyo",
                        "municipality": "Chiyoda",
                        "freeformAddress": "Chiyoda, Tokyo",
                    }
                },
            },
            "Chiyoda",
        ),
        (
            {
                "results": [
                    {
                        "address": {
                            "country": "日本",
                            "countryCodeIso2": "JP",
                            "countrySubdivision": "関東",
                            "municipalitySubdivision": "東京",
                        }
                    }
                ]
            },
            "東京",
        ),
    ],
    ids=["feature-iso3", "results-iso2"],
)
def test_tomtom_reverse_parse_handles_orbis_variants(payload: dict, expected_city: str) -> None:
    resp = TomTomReverseGeocoder._parse_reverse(payload, ReverseGeocodeRequest(lng=139.771, lat=35.700))
    assert resp.resolved is True
    assert resp.country_code == "JP"
    assert resp.city == expected_city


def test_tomtom_orbis_requests_send_required_attributes_header(monkeypatch) -> None:
    import httpx

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"results": []})

    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )

    config = TomTomConfig(api_key="test-key")
    TomTomReverseGeocoder(config).reverse_geocode(ReverseGeocodeRequest(lng=139.76, lat=35.68))
    TomTomGeocoder(config).geocode(query="Tokyo Station", country_code="JP")

    assert len(captured) == 2
    for request in captured:
        assert request.headers["TomTom-Api-Version"] == "2"
        assert request.headers["TomTom-Api-Key"] == "test-key"
        assert request.headers["Attributes"] == "results"


@pytest.mark.parametrize(
    ("payload", "expected_name", "expected_coords"),
    [
        (
            {
                "results": [
                    {
                        "title": "Tokyo Station, Tokyo",
                        "position": {"type": "Point", "coordinates": [139.76601, 35.6823609]},
                        "address": {"country": "日本", "countryCodeIso2": "JP"},
                    }
                ]
            },
            "Tokyo Station, Tokyo",
            (139.76601, 35.6823609),
        ),
        (
            {
                "results": [
                    {
                        "title": "Akihabara Station",
                        "position": {"type": "Point", "coordinates": [139.7745, 35.6984]},
                        "address": {"countryCodeISO3": "JPN", "freeformAddress": "Akihabara, Chiyoda, Tokyo"},
                    }
                ]
            },
            "Akihabara Station",
            (139.7745, 35.6984),
        ),
    ],
    ids=["iso2", "iso3-geojson-point"],
)
def test_tomtom_geocoder_parse_handles_orbis_variants(
    payload: dict, expected_name: str, expected_coords: tuple[float, float]
) -> None:
    place = TomTomGeocoder._parse_place(payload)
    assert place is not None
    assert (place.lng, place.lat) == expected_coords
    assert place.country_code == "JP"
    assert place.name == expected_name


class _FakeReverse:
    def __init__(self, *, resolved: bool = True, country_code: str | None = None, **fields) -> None:
        self.calls = 0
        self._resolved = resolved
        self._country_code = country_code
        self._fields = fields

    def reverse_geocode(self, lookup: ReverseGeocodeRequest) -> ReverseGeocodeResponse:
        self.calls += 1
        return ReverseGeocodeResponse(
            lng=lookup.lng,
            lat=lookup.lat,
            country_code=self._country_code,
            resolved=self._resolved,
            **self._fields,
        )


def test_composite_reverse_geocoder_routes_mainland_caches_and_falls_back_on_unresolved() -> None:
    amap = _FakeReverse(country_code="CN", province="北京市", formatted_address="北京市")
    unresolved_tomtom = _FakeReverse(resolved=False)
    working_geoapify = _FakeReverse(country_code="JP", province="東京都", city="千代田区", formatted_address="東京都千代田区")
    geocoder = CompositeReverseGeocoder(amap=amap, max_cache_entries=2)  # type: ignore[arg-type]
    geocoder._tomtom = unresolved_tomtom  # type: ignore[assignment]
    geocoder._geoapify = working_geoapify  # type: ignore[assignment]

    first = geocoder.reverse_geocode(ReverseGeocodeRequest(lng=116.4074, lat=39.9042))
    second = geocoder.reverse_geocode(ReverseGeocodeRequest(lng=116.40745, lat=39.90425))
    assert first.country_code == "CN"
    assert second.country_code == "CN"
    assert (second.lng, second.lat) == (116.40745, 39.90425)
    assert amap.calls == 1

    overseas = geocoder.reverse_geocode(ReverseGeocodeRequest(lng=139.6917, lat=35.6895))
    assert overseas.resolved is True
    assert overseas.country_code == "JP"
    assert unresolved_tomtom.calls == 1
    assert working_geoapify.calls == 1


def test_composite_reverse_geocoder_never_sends_mainland_coords_overseas() -> None:
    overseas_provider = _FakeReverse(country_code="JP", province="東京都", city="千代田区")
    geocoder = CompositeReverseGeocoder(amap=None)
    geocoder._tomtom = overseas_provider  # type: ignore[assignment]
    geocoder._geoapify = None

    result = geocoder.reverse_geocode(ReverseGeocodeRequest(lng=116.4074, lat=39.9042))
    assert result.resolved is False
    assert overseas_provider.calls == 0


class _FakePlace:
    def __init__(
        self,
        *,
        provider: str = "geoapify",
        coords: tuple[float, float] = (139.77, 35.69),
        coord_system: str = "wgs84",
        default_country: str = "JP",
        return_none: bool = False,
    ) -> None:
        self.calls = 0
        self._provider = provider
        self._coords = coords
        self._coord_system = coord_system
        self._default_country = default_country
        self._return_none = return_none

    def geocode(self, *, query: str, country_code: str | None = None, city_name: str | None = None):
        self.calls += 1
        if self._return_none:
            return None
        return GeocodedPlace(
            lng=self._coords[0],
            lat=self._coords[1],
            coord_system=self._coord_system,
            provider=self._provider,
            formatted_address=query,
            country_code=country_code or self._default_country,
        )


def test_place_geocoder_prefers_amap_for_cn_and_never_falls_back_to_amap_for_overseas() -> None:
    amap = _FakePlace(provider="amap", coords=(116.4, 39.9), coord_system="gcj02", default_country="CN")
    global_place = _FakePlace()
    tool = PlaceGeocodeTool(amap=amap)
    tool._geoapify = global_place
    tool._tomtom = None

    mainland = tool.geocode(query="北京站", country_code="CN")
    assert mainland is not None and mainland.provider == "amap"
    assert amap.calls == 1

    overseas = tool.geocode(query="秋叶原站", country_code="JP")
    assert overseas is not None and overseas.provider == "geoapify"
    assert global_place.calls == 1

    # When explicit non-CN lookup finds nothing, AMap must NOT be called.
    amap_guard = _FakePlace(provider="amap", coords=(116.4, 39.9), coord_system="gcj02", default_country="CN")
    missing_tool = PlaceGeocodeTool(amap=amap_guard)
    missing_tool._geoapify = _FakePlace(return_none=True)
    missing_tool._tomtom = None
    assert missing_tool.geocode(query="Unknown Tokyo Place", country_code="JP") is None
    assert amap_guard.calls == 0


def test_place_geocode_executor_emits_resolved_locations_artifact() -> None:
    tool = PlaceGeocodeTool()
    tool._geoapify = _FakePlace()
    tool._tomtom = None
    ctx = ToolContext({"place_geocode_tool": tool}.get)
    outcome = place_geocode_executor.execute(ctx, {"query": "秋叶原站", "country_code": "JP"})
    assert isinstance(outcome, ToolOutcome)
    assert outcome.output["place"]["provider"] == "geoapify"
    assert len(outcome.artifacts) == 1
    assert outcome.artifacts[0].key == "resolved_locations"
    assert outcome.artifacts[0].scope == "turn"


def test_geo_resolve_tool_handles_country_province_and_coordinates() -> None:
    tool = GeoResolveTool(global_provider="tomtom")
    assert tool.resolve_provider("110000000000") == "amap"
    assert tool.resolve_provider("810000000000") == "tomtom"
    assert tool.resolve_provider("710000000000") == "tomtom"
    assert tool.resolve_provider(None, country_code="JP") == "tomtom"
    assert tool.resolve_provider("310000000000", country_code="CN") == "amap"
    assert tool.resolve_provider(None, lng=116.4, lat=39.9) == "amap"
    assert tool.resolve_provider(None, lng=118.0894, lat=24.4798) == "amap"
    assert tool.resolve_provider(None, lng=139.7, lat=35.7) == "tomtom"
    assert tool.resolve_provider(None) == "none"


class _FailingProvider:
    name = "tomtom"

    async def plan_route(self, **_: object) -> RouteSummaryDto:
        raise MapProviderError("route_unavailable: tomtom_quota_429")


class _WorkingProvider:
    name = "geoapify"

    async def plan_route(self, **_: object) -> RouteSummaryDto:
        return _route("geoapify")


def test_route_tool_falls_back_from_tomtom_to_geoapify() -> None:
    tool = RoutePlanTool()
    tool._providers = {"tomtom": _FailingProvider(), "geoapify": _WorkingProvider()}  # type: ignore[assignment]
    route = asyncio.run(
        tool.plan_route(
            provider="tomtom",
            mode="walking",
            origin=Location(lng=139.7, lat=35.7),
            destination=Location(lng=139.8, lat=35.8),
        )
    )
    assert route.provider == "geoapify"


def test_route_prepare_arguments_does_not_double_shift_explicit_wgs84_origin() -> None:
    raw_lng, raw_lat = 116.4074, 39.9042
    expected_lng, expected_lat = wgs84_to_gcj02(raw_lng, raw_lat)
    args, _ = prepare_arguments(
        {
            "provider": "amap",
            "mode": "walking",
            "origin": {"lng": raw_lng, "lat": raw_lat, "coord_system": "wgs84"},
            "destination": {"lng": 116.42, "lat": 39.91, "coord_system": "gcj02"},
        },
        {
            "artifacts": {
                "client_location": {"lng": raw_lng, "lat": raw_lat, "accuracy_m": 25.0}
            }
        },
    )
    assert abs(args["origin"]["lng"] - expected_lng) < 1e-9
    assert abs(args["origin"]["lat"] - expected_lat) < 1e-9


def test_route_shop_point_uses_provider_coordinate_system() -> None:
    tokyo = {
        "geo": {
            "wgs84": {"lng": 139.7, "lat": 35.7, "coord_system": "wgs84"},
            "gcj02": None,
        }
    }
    assert _shop_point(tokyo, "tomtom") == {"lng": 139.7, "lat": 35.7}

    hong_kong = {
        "geo": {
            "gcj02": {"lng": 114.174727, "lat": 22.317087, "coord_system": "gcj02"},
            "wgs84": None,
        }
    }
    converted = _shop_point(hong_kong, "tomtom")
    assert converted is not None
    assert converted["lng"] < 114.174727
    assert converted["lat"] > 22.317087

    mainland = {
        "geo": {
            "wgs84": {"lng": 116.4074, "lat": 39.9042, "coord_system": "wgs84"},
            "gcj02": None,
        }
    }
    gcj = _shop_point(mainland, "amap")
    assert gcj is not None
    assert gcj["lng"] > 116.4074


def test_arcade_geo_resolver_does_not_send_overseas_shops_to_amap(tmp_path: Path) -> None:
    resolver = ArcadeGeoResolver(
        config=ArcadeGeoResolverConfig(
            api_key="dummy-amap-key",
            base_url="https://example.invalid",
            cache_path=tmp_path / "geo_cache.json",
        )
    )
    called = False

    def _fail_if_called(**_: object):
        nonlocal called
        called = True
        return None

    resolver._request_geocode = _fail_if_called  # type: ignore[method-assign]
    result = resolver.resolve_one(
        {
            "id": 910001,
            "country_code": "JP",
            "province_code": "JP-13",
            "name": "GiGO Akihabara",
            "address": "Chiyoda, Tokyo",
        }
    )
    assert result is None
    assert called is False


def test_arcade_wiring_keeps_settings_global_keys_when_plugin_config_is_empty(tmp_path: Path) -> None:
    from pydantic import SecretStr

    from app.domain.arcade.plugin import GlobalMapSettings

    settings = Settings(
        tomtom_api_key="settings-tomtom-key",
        tomtom_base_url="https://custom-tomtom.example",
        geoapify_api_key="settings-geoapify-key",
        global_map_timeout_seconds=12.5,
        arcade_geo_cache_path=tmp_path / "geo_cache.json",
    )
    # Default GlobalMapSettings has no explicit overrides -> Settings values win.
    services = build_arcade_services(
        settings,
        global_map_overrides=GlobalMapSettings().explicit_overrides(),
    )
    assert services.reverse_geocoder._tomtom is not None
    assert services.reverse_geocoder._geoapify is not None
    assert services.global_map.tomtom.base_url == "https://custom-tomtom.example"
    assert services.global_map.tomtom.timeout_seconds == 12.5

    # Explicit plugin overrides replace only the explicitly configured fields.
    plugin_settings = GlobalMapSettings(
        tomtom_api_key=SecretStr("plugin-tomtom-key"),
        timeout_seconds=4.0,
    )
    merged = build_arcade_services(
        settings,
        global_map_overrides=plugin_settings.explicit_overrides(),
    )
    assert merged.global_map.tomtom.api_key == "plugin-tomtom-key"
    assert merged.global_map.tomtom.base_url == "https://custom-tomtom.example"
    assert merged.global_map.geoapify.api_key == "settings-geoapify-key"
    assert merged.global_map.tomtom.timeout_seconds == 4.0


def test_container_passes_unified_global_map_config_to_plugin_and_host(tmp_path: Path) -> None:
    from app.agent.plugins import CoreConfig
    from app.core.container import build_container
    from app.domain.arcade.plugin import ArcadeConfig

    jsonl = tmp_path / "arcades.jsonl"
    jsonl.write_text("", encoding="utf-8")
    settings = Settings(
        arcade_data_source="jsonl",
        data_jsonl_path=jsonl,
        tomtom_api_key="settings-tomtom-key",
        arcade_geo_cache_path=tmp_path / "geo_cache.json",
    )
    container = build_container(
        settings,
        plugin_configs={"core": CoreConfig(), "arcade": ArcadeConfig()},
        session_store=object(),  # type: ignore[arg-type]
    )
    assert container.reverse_geocoder._tomtom is not None
    arcade_provider = container.tool_registry.providers()["arcade"]
    geo_tool = arcade_provider._services["geo_resolve_tool"]  # type: ignore[attr-defined]
    route_tool = arcade_provider._services["route_plan_tool"]  # type: ignore[attr-defined]
    assert geo_tool.resolve_provider(None, country_code="JP") == "tomtom"
    assert "tomtom" in route_tool._providers
