/* Shared map SDK runtime handles passed from canvas components to map hooks. */

export type AmapRuntime = {
  AMap: any;
  map: any;
};

export type MapLibreRuntime = {
  maplibregl: any;
  map: any;
};
