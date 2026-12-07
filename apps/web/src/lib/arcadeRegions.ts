import type { ArcadeSummary, CountryItem, RegionItem } from "@/types";

export const DEFAULT_COUNTRY_CODE = "CN";

export type ContinentKey =
  | "all"
  | "east_asia"
  | "southeast_asia"
  | "north_america"
  | "europe"
  | "oceania"
  | "other";

export type ContinentTab = {
  key: ContinentKey;
  label: string;
};

export const CONTINENT_TABS: ContinentTab[] = [
  { key: "all", label: "全部" },
  { key: "east_asia", label: "东亚" },
  { key: "southeast_asia", label: "东南亚" },
  { key: "north_america", label: "北美" },
  { key: "europe", label: "欧洲" },
  { key: "oceania", label: "大洋洲" },
  { key: "other", label: "其他地区" }
];

const COUNTRY_CONTINENT: Record<string, Exclude<ContinentKey, "all">> = {
  CN: "east_asia",
  JP: "east_asia",
  KR: "east_asia",
  MN: "east_asia",
  SG: "southeast_asia",
  MY: "southeast_asia",
  TH: "southeast_asia",
  ID: "southeast_asia",
  PH: "southeast_asia",
  VN: "southeast_asia",
  KH: "southeast_asia",
  BN: "southeast_asia",
  LA: "southeast_asia",
  MM: "southeast_asia",
  US: "north_america",
  CA: "north_america",
  MX: "north_america",
  PR: "north_america",
  GB: "europe",
  FR: "europe",
  DE: "europe",
  IT: "europe",
  ES: "europe",
  NL: "europe",
  BE: "europe",
  SE: "europe",
  NO: "europe",
  FI: "europe",
  DK: "europe",
  PL: "europe",
  PT: "europe",
  IE: "europe",
  CH: "europe",
  AT: "europe",
  CZ: "europe",
  HU: "europe",
  GR: "europe",
  RU: "europe",
  UA: "europe",
  RO: "europe",
  BG: "europe",
  HR: "europe",
  RS: "europe",
  SK: "europe",
  SI: "europe",
  EE: "europe",
  LV: "europe",
  LT: "europe",
  CY: "europe",
  AU: "oceania",
  NZ: "oceania",
  GU: "oceania"
};

const COUNTRY_FALLBACK_NAMES: Record<string, { zh: string; en: string; aliases: string[] }> = {
  CN: { zh: "中国", en: "China", aliases: ["zhongguo", "china", "cn", "大陆"] },
  JP: { zh: "日本", en: "Japan", aliases: ["riben", "japan", "jp", "霓虹"] },
  US: { zh: "美国", en: "United States", aliases: ["meiguo", "usa", "us", "america"] },
  KR: { zh: "韩国", en: "South Korea", aliases: ["hanguo", "korea", "kr"] },
  GB: { zh: "英国", en: "United Kingdom", aliases: ["yingguo", "uk", "gb", "britain", "england"] },
  SG: { zh: "新加坡", en: "Singapore", aliases: ["xinjiapo", "singapore", "sg"] },
  MY: { zh: "马来西亚", en: "Malaysia", aliases: ["malaixiya", "malaysia", "my", "大马"] },
  TH: { zh: "泰国", en: "Thailand", aliases: ["taiguo", "thailand", "th"] },
  ID: { zh: "印度尼西亚", en: "Indonesia", aliases: ["yinni", "indonesia", "id", "印尼"] },
  PH: { zh: "菲律宾", en: "Philippines", aliases: ["feilvbin", "philippines", "ph"] },
  AU: { zh: "澳大利亚", en: "Australia", aliases: ["aodaliya", "australia", "au", "澳洲"] },
  CA: { zh: "加拿大", en: "Canada", aliases: ["jianada", "canada", "ca"] },
  FR: { zh: "法国", en: "France", aliases: ["faguo", "france", "fr"] },
  DE: { zh: "德国", en: "Germany", aliases: ["deguo", "germany", "de"] },
  IT: { zh: "意大利", en: "Italy", aliases: ["yidali", "italy", "it"] },
  ES: { zh: "西班牙", en: "Spain", aliases: ["xibanya", "spain", "es"] },
  NL: { zh: "荷兰", en: "Netherlands", aliases: ["helan", "netherlands", "nl"] },
  NZ: { zh: "新西兰", en: "New Zealand", aliases: ["xinxilan", "new zealand", "nz"] },
  VN: { zh: "越南", en: "Vietnam", aliases: ["yuenan", "vietnam", "vn"] },
  MX: { zh: "墨西哥", en: "Mexico", aliases: ["moxige", "mexico", "mx"] },
  BR: { zh: "巴西", en: "Brazil", aliases: ["baxi", "brazil", "br"] }
};

export type DestinationShortcut = {
  id: string;
  label: string;
  countryCode: string;
  provinceCode?: string;
  cityCode?: string;
  keywords: string[];
};

export const HOT_DESTINATIONS: DestinationShortcut[] = [
  { id: "shanghai", label: "上海", countryCode: "CN", provinceCode: "310000000000", keywords: ["上海", "shanghai"] },
  { id: "beijing", label: "北京", countryCode: "CN", provinceCode: "110000000000", keywords: ["北京", "beijing"] },
  { id: "guangzhou", label: "广州", countryCode: "CN", provinceCode: "440000000000", cityCode: "440100000000", keywords: ["广州", "guangzhou"] },
  { id: "hongkong", label: "香港", countryCode: "CN", provinceCode: "810000000000", keywords: ["香港", "hongkong", "hk"] },
  { id: "taiwan", label: "台湾", countryCode: "CN", provinceCode: "710000000000", keywords: ["台湾", "台北", "taiwan", "taipei"] },
  { id: "tokyo", label: "东京", countryCode: "JP", provinceCode: "JP-13", cityCode: "JP:64500", keywords: ["东京", "秋叶原", "新宿", "tokyo", "akihabara"] },
  { id: "osaka", label: "大阪", countryCode: "JP", provinceCode: "JP-27", keywords: ["大阪", "osaka"] },
  { id: "nagoya", label: "名古屋", countryCode: "JP", provinceCode: "JP-23", cityCode: "JP:64078", keywords: ["名古屋", "nagoya"] },
  { id: "seoul", label: "首尔", countryCode: "KR", provinceCode: "KR-11", keywords: ["首尔", "seoul"] },
  { id: "singapore", label: "新加坡", countryCode: "SG", keywords: ["新加坡", "singapore"] },
  { id: "london", label: "伦敦", countryCode: "GB", cityCode: "GB:50388", keywords: ["伦敦", "london"] },
  { id: "losangeles", label: "洛杉矶", countryCode: "US", cityCode: "US:120784", keywords: ["洛杉矶", "los angeles", "la"] },
  { id: "sydney", label: "悉尼", countryCode: "AU", provinceCode: "AU-NSW", keywords: ["悉尼", "sydney"] }
];

export function orderCountriesChinaFirst(countries: CountryItem[]): CountryItem[] {
  return countries
    .map((item) => {
      const code = item.code.trim().toUpperCase();
      const fallback = COUNTRY_FALLBACK_NAMES[code];
      const rawName = item.name?.trim() || code;
      const resolvedName = rawName.toUpperCase() === code && fallback?.zh ? fallback.zh : rawName;
      const resolvedEn = item.name_en?.trim() || fallback?.en || null;
      return {
        ...item,
        code,
        name: resolvedName,
        name_en: resolvedEn
      };
    })
    .sort((a, b) => {
      const aIsCn = a.code === DEFAULT_COUNTRY_CODE;
      const bIsCn = b.code === DEFAULT_COUNTRY_CODE;
      if (aIsCn !== bIsCn) {
        return aIsCn ? -1 : 1;
      }
      return b.count - a.count || a.code.localeCompare(b.code);
    });
}

export function getCountryDisplayName(code?: string | null, countries?: CountryItem[]): string {
  const normalized = code?.trim().toUpperCase();
  if (!normalized) {
    return "全球";
  }
  const found = countries?.find((item) => item.code.toUpperCase() === normalized);
  if (found?.name && found.name.trim().toUpperCase() !== normalized) {
    return found.name;
  }
  return COUNTRY_FALLBACK_NAMES[normalized]?.zh ?? found?.name ?? normalized;
}

export function getCountryContinent(code: string): Exclude<ContinentKey, "all"> {
  return COUNTRY_CONTINENT[code.toUpperCase()] ?? "other";
}

export function filterCountriesByContinent(countries: CountryItem[], continent: ContinentKey): CountryItem[] {
  const ordered = orderCountriesChinaFirst(countries);
  if (continent === "all") {
    return ordered;
  }
  return ordered.filter((item) => getCountryContinent(item.code) === continent);
}

export function matchCountries(countries: CountryItem[], query: string): CountryItem[] {
  const q = query.trim().toLowerCase();
  const ordered = orderCountriesChinaFirst(countries);
  if (!q) {
    return ordered;
  }
  return ordered.filter((item) => {
    const code = item.code.toUpperCase();
    const fallback = COUNTRY_FALLBACK_NAMES[code];
    const haystack = [
      code.toLowerCase(),
      item.name.toLowerCase(),
      (item.name_en ?? "").toLowerCase(),
      ...(fallback?.aliases ?? [])
    ];
    return haystack.some((entry) => entry && entry.includes(q));
  });
}

export function matchDestinationShortcuts(query: string): DestinationShortcut[] {
  const q = query.trim().toLowerCase();
  if (!q) {
    return [];
  }
  return HOT_DESTINATIONS.filter((item) =>
    item.label.toLowerCase().includes(q) || item.keywords.some((kw) => kw.toLowerCase().includes(q))
  ).slice(0, 4);
}

export type AdminLevelLabels = {
  primary: string;
  secondary: string;
  tertiary: string | null;
};

export function getAdminLevelLabels(countryCode?: string | null): AdminLevelLabels {
  const code = countryCode?.trim().toUpperCase();
  if (!code || code === "CN") {
    return { primary: "省份", secondary: "城市", tertiary: "区县" };
  }
  if (code === "JP") {
    return { primary: "都道府县", secondary: "城市", tertiary: null };
  }
  if (code === "US" || code === "AU" || code === "MX" || code === "BR") {
    return { primary: "州", secondary: "城市", tertiary: null };
  }
  if (code === "KR") {
    return { primary: "道 / 广域市", secondary: "城市", tertiary: null };
  }
  if (code === "CA") {
    return { primary: "省 / 地区", secondary: "城市", tertiary: null };
  }
  return { primary: "州 / 省 / 地区", secondary: "城市", tertiary: null };
}

export function isOverseasCountry(countryCode?: string | null): boolean {
  const code = countryCode?.trim().toUpperCase();
  return Boolean(code && code !== "CN");
}

// City-states and single-region overseas countries (e.g. Singapore, Qatar, Cyprus)
// have redundant or single-option provinces like "中区社区发展理事会"; skip province cascade for them.
export function shouldHideOverseasProvinceCascade(
  countryCode: string,
  provinces: RegionItem[],
  countryCities: RegionItem[]
): boolean {
  if (!isOverseasCountry(countryCode)) {
    return false;
  }
  if (countryCode.toUpperCase() === "SG") {
    return true;
  }
  return provinces.length <= 1 && countryCities.length <= 1;
}

export function formatShopLocationLabel(
  shop: Pick<ArcadeSummary, "country_code" | "province_name" | "city_name" | "county_name">,
  countries?: CountryItem[]
): string {
  const parts: string[] = [];
  const cc = shop.country_code?.trim().toUpperCase();
  if (cc && cc !== "CN") {
    parts.push(getCountryDisplayName(cc, countries));
  }
  for (const raw of [shop.province_name, shop.city_name, shop.county_name]) {
    const trimmed = raw?.trim();
    if (trimmed && !parts.includes(trimmed)) {
      parts.push(trimmed);
    }
  }
  return parts.length > 0 ? parts.join(" · ") : "未知地区";
}
