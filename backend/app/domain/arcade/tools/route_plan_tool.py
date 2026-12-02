"""Tool layer: route planning across mainland AMap and global providers."""

from __future__ import annotations

from app.domain.arcade.tools.route_providers import (
    AMapConfig,
    AMapRouteProvider,
    GeoapifyRouteProvider,
    RouteProvider,
    TomTomRouteProvider,
)
from app.protocol.messages import Location, ProviderType, RouteSummaryDto
from app.services.geo.global_map_config import GlobalMapConfig, MapProviderError

__all__ = ["AMapConfig", "RoutePlanTool"]


class RoutePlanTool:
    """Route planner facade over one mainland and two global providers."""

    def __init__(
        self,
        amap_config: AMapConfig | None = None,
        global_map_config: GlobalMapConfig | None = None,
    ) -> None:
        self._global = global_map_config or GlobalMapConfig()
        self._providers: dict[str, RouteProvider] = {
            "amap": AMapRouteProvider(amap_config),
        }
        if self._global.tomtom.configured():
            self._providers["tomtom"] = TomTomRouteProvider(self._global.tomtom)
        if self._global.geoapify.configured():
            self._providers["geoapify"] = GeoapifyRouteProvider(self._global.geoapify)

    def _global_candidates(self, preferred: str) -> list[RouteProvider]:
        if preferred == "geoapify":
            order = ["geoapify", "tomtom"]
        elif preferred == "tomtom":
            order = ["tomtom", "geoapify"]
        elif self._global.route_provider == "geoapify":
            order = ["geoapify", "tomtom"]
        elif self._global.route_provider == "tomtom":
            order = ["tomtom", "geoapify"]
        else:
            order = ["tomtom", "geoapify"]
        return [self._providers[name] for name in order if name in self._providers]

    async def plan_route(
        self,
        *,
        provider: ProviderType,
        mode: str,
        origin: Location,
        destination: Location,
    ) -> RouteSummaryDto:
        """Plan a route, falling back between global providers only."""
        if provider == "none":
            raise RuntimeError("route_unavailable: provider_none")
        if provider == "amap":
            candidates = [self._providers["amap"]]
        else:
            # ``google`` is kept for historical tool calls; it now resolves to
            # the configured global providers.
            candidates = self._global_candidates(provider)
            if not candidates:
                raise RuntimeError("route_unavailable: global_map_key_missing")
        errors: list[str] = []
        for candidate in candidates:
            try:
                return await candidate.plan_route(
                    mode=mode,
                    origin=origin,
                    destination=destination,
                )
            except MapProviderError as exc:
                errors.append(exc.code)
            except RuntimeError as exc:
                errors.append(str(exc))
        raise RuntimeError(errors[-1] if errors else "route_unavailable: online route service unavailable")
