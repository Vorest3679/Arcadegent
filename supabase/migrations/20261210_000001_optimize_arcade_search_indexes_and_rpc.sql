-- Optimize arcade catalog search and region listing queries.
-- Adds stored normalized/search columns, trigram/B-Tree/GiST indexes,
-- trigger-maintained arcade_count and title search text, and replaces
-- arcadegent_search_shops / arcadegent_list_regions with index-friendly SQL.

create extension if not exists pg_trgm;

-- ---------------------------------------------------------------------------
-- 1. Helper functions (immutable so they can back stored generated columns)
-- ---------------------------------------------------------------------------

create or replace function arcadegent_extract_country_name(
  p_region_path jsonb,
  p_country_code text,
  p_field text
)
returns text
language sql
immutable
as $$
  select nullif(btrim(elem->>p_field), '')
  from jsonb_array_elements(
    case
      when jsonb_typeof(p_region_path) = 'array' then p_region_path
      else '[]'::jsonb
    end
  ) as elem
  where elem->>'level' = 'country'
     or upper(coalesce(elem->>'id', '')) = upper(coalesce(nullif(btrim(p_country_code), ''), 'CN'))
  limit 1;
$$;

create or replace function arcadegent_escape_like(p_value text)
returns text
language sql
immutable
as $$
  select replace(replace(replace(p_value, E'\\', E'\\\\'), '%', E'\\%'), '_', E'\\_');
$$;

create or replace function arcadegent_lower_concat_ws(variadic p_parts text[])
returns text
language sql
immutable
as $$
  select lower(
    coalesce(
      string_agg(part, ' '),
      ''
    )
  )
  from unnest(p_parts) as part
  where part is not null;
$$;

-- ---------------------------------------------------------------------------
-- 2. Derived columns on arcade_shops and arcade_titles
-- ---------------------------------------------------------------------------

alter table arcade_shops
  add column if not exists country_code_norm text
    generated always as (upper(coalesce(nullif(btrim(country_code), ''), 'CN'))) stored,
  add column if not exists province_name_norm text
    generated always as (arcadegent_normalize_region_name(province_name)) stored,
  add column if not exists city_name_norm text
    generated always as (arcadegent_normalize_region_name(city_name)) stored,
  add column if not exists county_name_norm text
    generated always as (arcadegent_normalize_region_name(county_name)) stored,
  add column if not exists shop_name_search_text text
    generated always as (arcadegent_lower_concat_ws(name, name_pinyin)) stored,
  add column if not exists country_name_zh text
    generated always as (arcadegent_extract_country_name(region_path, country_code, 'name_zh')) stored,
  add column if not exists country_name_en text
    generated always as (arcadegent_extract_country_name(region_path, country_code, 'name_en')) stored,
  add column if not exists arcade_count integer not null default 0,
  add column if not exists titles_search_text text not null default '',
  add column if not exists geo_gcj02 geography(Point, 4326),
  add column if not exists geo_wgs84_fallback geography(Point, 4326);

alter table arcade_shops
  add column if not exists combined_search_text text
    generated always as (
      arcadegent_lower_concat_ws(
        name,
        name_pinyin,
        address,
        transport,
        comment,
        country_code,
        province_name,
        city_name,
        county_name,
        province_code,
        city_code,
        county_code,
        arcadegent_region_path_text(region_path),
        nullif(titles_search_text, '')
      )
    ) stored;

alter table arcade_titles
  add column if not exists title_name_norm text
    generated always as (arcadegent_normalize_title_name(title_name)) stored,
  add column if not exists title_search_text text
    generated always as (arcadegent_lower_concat_ws(title_name, version, comment)) stored;

-- ---------------------------------------------------------------------------
-- 3. Triggers keeping geo columns, arcade_count, and titles_search_text in sync
-- ---------------------------------------------------------------------------

create or replace function arcadegent_refresh_geo_wgs84()
returns trigger
language plpgsql
as $$
begin
  if arcadegent_valid_lng_lat(new.longitude_wgs84, new.latitude_wgs84) then
    new.geo_wgs84 := st_setsrid(
      st_makepoint(new.longitude_wgs84, new.latitude_wgs84),
      4326
    )::geography;
  else
    new.geo_wgs84 := null;
  end if;

  if arcadegent_valid_lng_lat(new.longitude_gcj02, new.latitude_gcj02) then
    new.geo_gcj02 := st_setsrid(
      st_makepoint(new.longitude_gcj02, new.latitude_gcj02),
      4326
    )::geography;
  else
    new.geo_gcj02 := null;
  end if;

  new.geo_wgs84_fallback := coalesce(new.geo_wgs84, new.geo_gcj02);
  return new;
end;
$$;

drop trigger if exists trg_arcade_shops_refresh_geo_wgs84 on arcade_shops;
create trigger trg_arcade_shops_refresh_geo_wgs84
before insert or update of longitude_wgs84, latitude_wgs84, longitude_gcj02, latitude_gcj02
on arcade_shops
for each row
execute function arcadegent_refresh_geo_wgs84();

create or replace function arcadegent_refresh_shop_title_stats(
  p_pairs jsonb
)
returns void
language sql
as $$
  with affected as (
    select distinct
      elem->>'source' as source,
      (elem->>'source_id')::bigint as source_id
    from jsonb_array_elements(p_pairs) as elem
    where elem->>'source' is not null
      and elem->>'source_id' is not null
  ),
  agg as (
    select
      a.source,
      a.source_id,
      count(t.id)::integer as arcade_count,
      coalesce(string_agg(t.title_search_text, ' ' order by t.id), '') as titles_search_text
    from affected a
    left join arcade_titles t
      on t.source = a.source
     and t.source_id = a.source_id
    group by a.source, a.source_id
  )
  update arcade_shops s
  set
    arcade_count = agg.arcade_count,
    titles_search_text = agg.titles_search_text
  from agg
  where s.source = agg.source
    and s.source_id = agg.source_id;
$$;

create or replace function arcadegent_trg_titles_after_insert()
returns trigger
language plpgsql
as $$
declare
  v_pairs jsonb;
begin
  select coalesce(
    jsonb_agg(distinct jsonb_build_object('source', source, 'source_id', source_id)),
    '[]'::jsonb
  )
  into v_pairs
  from new_rows;
  if jsonb_array_length(v_pairs) > 0 then
    perform arcadegent_refresh_shop_title_stats(v_pairs);
  end if;
  return null;
end;
$$;

create or replace function arcadegent_trg_titles_after_delete()
returns trigger
language plpgsql
as $$
declare
  v_pairs jsonb;
begin
  select coalesce(
    jsonb_agg(distinct jsonb_build_object('source', source, 'source_id', source_id)),
    '[]'::jsonb
  )
  into v_pairs
  from old_rows;
  if jsonb_array_length(v_pairs) > 0 then
    perform arcadegent_refresh_shop_title_stats(v_pairs);
  end if;
  return null;
end;
$$;

create or replace function arcadegent_trg_titles_after_update()
returns trigger
language plpgsql
as $$
declare
  v_pairs jsonb;
begin
  select coalesce(
    jsonb_agg(distinct pair),
    '[]'::jsonb
  )
  into v_pairs
  from (
    select jsonb_build_object('source', source, 'source_id', source_id) as pair from new_rows
    union
    select jsonb_build_object('source', source, 'source_id', source_id) as pair from old_rows
  ) q;
  if jsonb_array_length(v_pairs) > 0 then
    perform arcadegent_refresh_shop_title_stats(v_pairs);
  end if;
  return null;
end;
$$;

drop trigger if exists trg_arcade_titles_stats_ins on arcade_titles;
create trigger trg_arcade_titles_stats_ins
after insert on arcade_titles
referencing new table as new_rows
for each statement
execute function arcadegent_trg_titles_after_insert();

drop trigger if exists trg_arcade_titles_stats_del on arcade_titles;
create trigger trg_arcade_titles_stats_del
after delete on arcade_titles
referencing old table as old_rows
for each statement
execute function arcadegent_trg_titles_after_delete();

drop trigger if exists trg_arcade_titles_stats_upd on arcade_titles;
create trigger trg_arcade_titles_stats_upd
after update on arcade_titles
referencing old table as old_rows new table as new_rows
for each statement
execute function arcadegent_trg_titles_after_update();

-- Backfill derived geo and title stats for existing rows.
update arcade_shops s
set
  geo_gcj02 = case
    when arcadegent_valid_lng_lat(s.longitude_gcj02, s.latitude_gcj02)
      then st_setsrid(st_makepoint(s.longitude_gcj02, s.latitude_gcj02), 4326)::geography
    else null
  end,
  geo_wgs84_fallback = coalesce(
    case
      when arcadegent_valid_lng_lat(s.longitude_wgs84, s.latitude_wgs84)
        then st_setsrid(st_makepoint(s.longitude_wgs84, s.latitude_wgs84), 4326)::geography
      else null
    end,
    case
      when arcadegent_valid_lng_lat(s.longitude_gcj02, s.latitude_gcj02)
        then st_setsrid(st_makepoint(s.longitude_gcj02, s.latitude_gcj02), 4326)::geography
      else null
    end
  ),
  arcade_count = coalesce(t.cnt, 0),
  titles_search_text = coalesce(t.title_text, '')
from (
  select
    sh.id,
    count(ti.id)::integer as cnt,
    coalesce(string_agg(ti.title_search_text, ' ' order by ti.id), '') as title_text
  from arcade_shops sh
  left join arcade_titles ti
    on ti.source = sh.source
   and ti.source_id = sh.source_id
  group by sh.id
) t
where s.id = t.id;

-- ---------------------------------------------------------------------------
-- 4. Indexes
-- ---------------------------------------------------------------------------

create index if not exists idx_arcade_shops_country_norm_default
  on arcade_shops (country_code_norm, (updated_at_src is null) asc, updated_at_src desc, catalog_id desc)
  include (arcade_count);

create index if not exists idx_arcade_shops_global_default
  on arcade_shops ((updated_at_src is null) asc, updated_at_src desc, catalog_id desc)
  include (arcade_count);

create index if not exists idx_arcade_shops_country_arcade_count
  on arcade_shops (country_code_norm, arcade_count desc, updated_at_src desc, catalog_id desc);

create index if not exists idx_arcade_shops_country_region_codes
  on arcade_shops (country_code_norm, province_code, city_code, county_code)
  include (province_name, city_name, county_name);

create index if not exists idx_arcade_shops_country_names
  on arcade_shops (country_code_norm)
  include (country_name_zh, country_name_en);

create index if not exists idx_arcade_shops_province_city
  on arcade_shops (province_code, city_code)
  include (city_name, country_code_norm);

create index if not exists idx_arcade_shops_city_county
  on arcade_shops (city_code, county_code)
  include (county_name);

create index if not exists idx_arcade_shops_province_name_norm
  on arcade_shops (province_name_norm);

create index if not exists idx_arcade_shops_city_name_norm
  on arcade_shops (city_name_norm);

create index if not exists idx_arcade_shops_county_name_norm
  on arcade_shops (county_name_norm);

create index if not exists idx_arcade_shops_name_search_trgm
  on arcade_shops using gin (shop_name_search_text gin_trgm_ops);

create index if not exists idx_arcade_shops_combined_search_trgm
  on arcade_shops using gin (combined_search_text gin_trgm_ops);

create index if not exists idx_arcade_shops_geo_gcj02
  on arcade_shops using gist (geo_gcj02);

create index if not exists idx_arcade_shops_geo_wgs84_fallback
  on arcade_shops using gist (geo_wgs84_fallback);

create index if not exists idx_arcade_shops_country_source
  on arcade_shops (country_code_norm, source, source_id)
  include (id, updated_at_src, catalog_id, arcade_count);

create index if not exists idx_arcade_titles_title_norm_shop
  on arcade_titles (title_name_norm, source, source_id)
  include (quantity);

-- ---------------------------------------------------------------------------
-- 5. Build runtime JSON directly from public columns (avoids detoasting raw/search columns)
-- ---------------------------------------------------------------------------

create or replace function arcadegent_shop_runtime_json(
  p_shop arcade_shops,
  p_arcades jsonb,
  p_arcade_count integer,
  p_distance_m integer default null
)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select jsonb_build_object(
    'id', p_shop.catalog_id,
    'source', p_shop.source,
    'country_code', p_shop.country_code,
    'name', p_shop.name,
    'name_pinyin', p_shop.name_pinyin,
    'address', p_shop.address,
    'transport', p_shop.transport,
    'url', p_shop.url,
    'comment', p_shop.comment,
    'province_code', p_shop.province_code,
    'province_name', p_shop.province_name,
    'city_code', p_shop.city_code,
    'city_name', p_shop.city_name,
    'county_code', p_shop.county_code,
    'county_name', p_shop.county_name,
    'longitude_gcj02', p_shop.longitude_gcj02,
    'latitude_gcj02', p_shop.latitude_gcj02,
    'longitude_wgs84', p_shop.longitude_wgs84,
    'latitude_wgs84', p_shop.latitude_wgs84,
    'coord_system', p_shop.coord_system,
    'status', p_shop.status,
    'type', p_shop.type,
    'pay_type', p_shop.pay_type,
    'locked', p_shop.locked,
    'ea_status', p_shop.ea_status,
    'price', p_shop.price,
    'start_time', p_shop.start_time,
    'end_time', p_shop.end_time,
    'fav_count', p_shop.fav_count,
    'created_at', p_shop.created_at_src,
    'updated_at', p_shop.updated_at_src,
    'option1', p_shop.option1,
    'option2', p_shop.option2,
    'option3', p_shop.option3,
    'option4', p_shop.option4,
    'option5', p_shop.option5,
    'collab', p_shop.collab,
    'image_thumb', p_shop.image_thumb,
    'events', p_shop.events,
    'opening_hours', p_shop.opening_hours,
    'region_path', coalesce(p_shop.region_path, '[]'::jsonb),
    'arcades', coalesce(p_arcades, '[]'::jsonb),
    'arcade_count', coalesce(p_arcade_count, 0)
  )
  || case
    when p_distance_m is null then '{}'::jsonb
    else jsonb_build_object('distance_m', p_distance_m)
  end;
$$;

-- ---------------------------------------------------------------------------
-- 6. Optimized arcadegent_list_regions (uses stored normalized columns & indexes)
-- ---------------------------------------------------------------------------

create or replace function arcadegent_list_regions(
  p_level text,
  p_parent_code text default null
)
returns jsonb
language plpgsql
stable
security definer
set search_path = public
as $$
declare
  v_level text := lower(coalesce(p_level, ''));
  v_parent text := nullif(btrim(coalesce(p_parent_code, '')), '');
  v_country text := upper(coalesce(v_parent, 'CN'));
  v_result jsonb;
begin
  if v_level = 'country' then
    select coalesce(
      jsonb_agg(
        jsonb_build_object(
          'code', code,
          'name', name,
          'name_en', name_en,
          'count', shop_count
        )
        order by shop_count desc, code asc
      ),
      '[]'::jsonb
    )
    into v_result
    from (
      select
        s.country_code_norm as code,
        coalesce(
          max(s.country_name_zh),
          case when s.country_code_norm = 'CN' then '中国' end,
          max(s.country_name_en),
          s.country_code_norm
        ) as name,
        coalesce(
          max(s.country_name_en),
          case when s.country_code_norm = 'CN' then 'China' end
        ) as name_en,
        count(*)::integer as shop_count
      from arcade_shops s
      group by s.country_code_norm
    ) q;
    return v_result;
  end if;

  if v_level = 'province' then
    select coalesce(
      jsonb_agg(
        jsonb_build_object('code', code, 'name', name, 'count', shop_count)
        order by
          case when v_country = 'CN' then 0 else -shop_count end asc,
          case when v_country = 'CN' then code else name end asc,
          code asc
      ),
      '[]'::jsonb
    )
    into v_result
    from (
      select
        province_code as code,
        max(province_name) as name,
        count(*)::integer as shop_count
      from arcade_shops
      where country_code_norm = v_country
        and province_code is not null
        and province_name is not null
      group by province_code
    ) q;
    return v_result;
  end if;

  if v_level = 'city' then
    select coalesce(
      jsonb_agg(
        jsonb_build_object('code', code, 'name', name, 'count', shop_count)
        order by
          case when max_country = 'CN' then 0 else -shop_count end asc,
          case when max_country = 'CN' then code else name end asc,
          code asc
      ),
      '[]'::jsonb
    )
    into v_result
    from (
      select
        city_code as code,
        max(city_name) as name,
        max(country_code_norm) as max_country,
        count(*)::integer as shop_count
      from arcade_shops
      where province_code = v_parent
        and city_code is not null
        and city_name is not null
      group by city_code
    ) q;
    return v_result;
  end if;

  if v_level = 'country_cities' then
    select coalesce(
      jsonb_agg(
        jsonb_build_object('code', code, 'name', name, 'count', shop_count)
        order by shop_count desc, name asc, code asc
      ),
      '[]'::jsonb
    )
    into v_result
    from (
      select
        city_code as code,
        max(city_name) as name,
        count(*)::integer as shop_count
      from arcade_shops
      where country_code_norm = v_country
        and city_code is not null
        and city_name is not null
      group by city_code
    ) q;
    return v_result;
  end if;

  if v_level = 'county' then
    select coalesce(
      jsonb_agg(
        jsonb_build_object('code', code, 'name', name, 'count', shop_count)
        order by code asc
      ),
      '[]'::jsonb
    )
    into v_result
    from (
      select
        county_code as code,
        max(county_name) as name,
        count(*)::integer as shop_count
      from arcade_shops
      where city_code = v_parent
        and county_code is not null
        and county_name is not null
      group by county_code
    ) q;
    return v_result;
  end if;

  raise exception 'invalid_region_level:%', p_level;
end;
$$;

-- ---------------------------------------------------------------------------
-- 7. Optimized arcadegent_search_shops (dynamic indexed predicates + Top-N)
-- ---------------------------------------------------------------------------

create or replace function arcadegent_search_shops(
  p_keyword text default null,
  p_shop_name text default null,
  p_title_name text default null,
  p_country_code text default null,
  p_province_code text default null,
  p_city_code text default null,
  p_county_code text default null,
  p_province_name text default null,
  p_city_name text default null,
  p_county_name text default null,
  p_has_arcades boolean default null,
  p_page integer default 1,
  p_page_size integer default 20,
  p_sort_by text default 'default',
  p_sort_order text default 'desc',
  p_sort_title_name text default null,
  p_origin_lng double precision default null,
  p_origin_lat double precision default null,
  p_origin_coord_system text default 'wgs84'
)
returns jsonb
language plpgsql
stable
security definer
set search_path = public
as $$
declare
  v_terms text[] := array[]::text[];
  v_shop_name_terms text[] := array[]::text[];
  v_country_code text := upper(coalesce(nullif(btrim(p_country_code), ''), ''));
  v_province_name_norm text := case when p_province_name is not null then arcadegent_normalize_region_name(p_province_name) else null end;
  v_city_name_norm text := case when p_city_name is not null then arcadegent_normalize_region_name(p_city_name) else null end;
  v_county_name_norm text := case when p_county_name is not null then arcadegent_normalize_region_name(p_county_name) else null end;
  v_page integer := greatest(coalesce(p_page, 1), 1);
  v_page_size integer := least(greatest(coalesce(p_page_size, 20), 1), 100);
  v_offset integer;
  v_sort_by text := lower(coalesce(nullif(btrim(p_sort_by), ''), 'default'));
  v_sort_order text := lower(coalesce(nullif(btrim(p_sort_order), ''), 'desc'));
  v_title_name_norm text := arcadegent_normalize_title_name(p_sort_title_name);
  v_filter_title_name_norm text := arcadegent_normalize_title_name(p_title_name);
  v_origin_coord_system text := lower(coalesce(nullif(btrim(p_origin_coord_system), ''), 'wgs84'));
  v_has_origin boolean := arcadegent_valid_lng_lat(p_origin_lng, p_origin_lat);
  v_origin_geog geography := null;
  v_geo_col text;
  v_where text := 'true';
  v_where_no_title text := 'true';
  v_term text;
  v_total integer := 0;
  v_order_clause text;
  v_page_sql text;
  v_rows jsonb := '[]'::jsonb;
  v_use_single_pass boolean := false;
  v_join_type text;
  v_knn_limit integer;
begin
  if v_sort_by not in ('default', 'updated_at', 'id', 'source_id', 'arcade_count', 'title_quantity', 'distance') then
    v_sort_by := 'default';
  end if;
  if v_sort_order not in ('asc', 'desc') then
    v_sort_order := 'desc';
  end if;
  if v_origin_coord_system not in ('wgs84', 'gcj02') then
    v_origin_coord_system := 'wgs84';
  end if;
  v_offset := (v_page - 1) * v_page_size;

  if v_has_origin then
    v_origin_geog := st_setsrid(st_makepoint(p_origin_lng, p_origin_lat), 4326)::geography;
  end if;

  if p_keyword is not null and btrim(p_keyword) <> '' then
    select coalesce(array_agg(distinct term), array[]::text[])
    into v_terms
    from regexp_split_to_table(lower(btrim(p_keyword)), E'[[:space:],.;!?|/\\\\，。；！？、]+') as term
    where btrim(term) <> '';
  end if;

  if p_shop_name is not null and btrim(p_shop_name) <> '' then
    select coalesce(array_agg(distinct term), array[]::text[])
    into v_shop_name_terms
    from regexp_split_to_table(lower(btrim(p_shop_name)), E'[[:space:],.;!?|/\\\\，。；！？、]+') as term
    where btrim(term) <> '';
  end if;

  -- Build predicate list containing only active filters so Postgres picks tight indexes.
  if v_country_code <> '' then
    v_where := v_where || format(' and s.country_code_norm = %L', v_country_code);
  end if;
  if p_province_code is not null then
    v_where := v_where || format(' and s.province_code = %L', p_province_code);
  end if;
  if p_city_code is not null then
    v_where := v_where || format(' and s.city_code = %L', p_city_code);
  end if;
  if p_county_code is not null then
    v_where := v_where || format(' and s.county_code = %L', p_county_code);
  end if;
  if v_province_name_norm is not null then
    v_where := v_where || format(' and s.province_name_norm = %L', v_province_name_norm);
  end if;
  if v_city_name_norm is not null then
    v_where := v_where || format(' and s.city_name_norm = %L', v_city_name_norm);
  end if;
  if v_county_name_norm is not null then
    v_where := v_where || format(' and s.county_name_norm = %L', v_county_name_norm);
  end if;
  if p_has_arcades is true then
    v_where := v_where || ' and s.arcade_count > 0';
  elsif p_has_arcades is false then
    v_where := v_where || ' and s.arcade_count = 0';
  end if;
  foreach v_term in array v_terms loop
    v_where := v_where || format(
      ' and s.combined_search_text like %L escape %L',
      '%' || arcadegent_escape_like(v_term) || '%',
      E'\\'
    );
  end loop;
  foreach v_term in array v_shop_name_terms loop
    v_where := v_where || format(
      ' and s.shop_name_search_text like %L escape %L',
      '%' || arcadegent_escape_like(v_term) || '%',
      E'\\'
    );
  end loop;

  v_where_no_title := v_where;
  if v_filter_title_name_norm <> '' then
    v_where := v_where || format(
      ' and exists (select 1 from arcade_titles ft where ft.title_name_norm = %L and ft.source = s.source and ft.source_id = s.source_id)',
      v_filter_title_name_norm
    );
  end if;

  -- For keyword/shop_name/title_quantity scans, compute total and page in one pass
  -- so we do not repeat text or title-join scans twice.
  v_use_single_pass := (
    cardinality(v_terms) > 0
    or cardinality(v_shop_name_terms) > 0
    or (v_sort_by = 'title_quantity' and v_title_name_norm <> '')
  ) and not (v_sort_by = 'distance' and v_has_origin);

  if not v_use_single_pass then
    -- Fast Index-Only / Bitmap count before Top-N index scan.
    execute 'select count(*)::integer from arcade_shops s where ' || v_where
      into v_total;

    if v_total = 0 or v_offset >= v_total then
      return jsonb_build_object('rows', '[]'::jsonb, 'total', v_total);
    end if;
  end if;

  -- Step 2: Page selection using the exact active sort order.
  if v_sort_by = 'distance' and v_has_origin then
    v_geo_col := case when v_origin_coord_system = 'gcj02' then 's.geo_gcj02' else 's.geo_wgs84_fallback' end;
    if v_sort_order = 'asc' then
      if v_offset + v_page_size <= 200 then
        v_knn_limit := v_offset + v_page_size + 25;
        v_page_sql := format(
          $q$
          with knn_candidates as (
            select
              s.id as shop_id,
              s.catalog_id,
              round(st_distance(%s, $1))::integer as distance_m
            from arcade_shops s
            where %s
              and %s is not null
            order by %s <-> $1, s.catalog_id asc
            limit %s
          ),
          located_ordered as (
            select shop_id, distance_m, catalog_id, 0 as is_null
            from knn_candidates
            order by distance_m asc, catalog_id asc
          ),
          null_fill as (
            select s.id as shop_id, null::integer as distance_m, s.catalog_id, 1 as is_null
            from arcade_shops s
            where (select count(*) from located_ordered) < %s
              and %s
              and %s is null
            order by s.catalog_id asc
            limit %s
          ),
          combined as (
            select shop_id, distance_m, catalog_id, is_null from located_ordered
            union all
            select shop_id, distance_m, catalog_id, is_null from null_fill
          ),
          page_ids as (
            select shop_id, distance_m
            from combined
            order by is_null asc, distance_m asc nulls last, catalog_id asc
            offset %s limit %s
          ),
          paged as (
            select shop_id, distance_m, row_number() over () as row_order
            from page_ids
          )
          $q$,
          v_geo_col,
          v_where, v_geo_col, v_geo_col,
          v_knn_limit,
          v_offset + v_page_size,
          v_where, v_geo_col,
          v_offset + v_page_size,
          v_offset, v_page_size
        );
      else
        v_page_sql := format(
          $q$
          with page_ids as (
            select
              s.id as shop_id,
              case when %s is not null then round(st_distance(%s, $1))::integer else null end as distance_m
            from arcade_shops s
            where %s
            order by (%s is null) asc,
                     case when %s is not null then round(st_distance(%s, $1))::integer end asc,
                     s.catalog_id asc
            offset %s limit %s
          ),
          paged as (
            select shop_id, distance_m, row_number() over () as row_order
            from page_ids
          )
          $q$,
          v_geo_col, v_geo_col,
          v_where,
          v_geo_col, v_geo_col, v_geo_col,
          v_offset, v_page_size
        );
      end if;
    else
      v_page_sql := format(
        $q$
        with scored as (
          select
            s.id as shop_id,
            s.catalog_id,
            case when %s is not null then round(st_distance(%s, $1))::integer else null end as distance_m
          from arcade_shops s
          where %s
        ),
        page_ids as (
          select shop_id, distance_m
          from scored
          order by (distance_m is null) asc, distance_m desc, catalog_id asc
          offset %s limit %s
        ),
        paged as (
          select shop_id, distance_m, row_number() over () as row_order
          from page_ids
        )
        $q$,
        v_geo_col, v_geo_col,
        v_where,
        v_offset, v_page_size
      );
    end if;
  elsif v_sort_by = 'title_quantity' and v_title_name_norm <> '' then
    -- When filtering and sorting by the same title, INNER JOIN title_qty once instead of EXISTS + LEFT JOIN.
    if v_filter_title_name_norm = v_title_name_norm then
      v_join_type := 'join';
      v_where := v_where_no_title;
    else
      v_join_type := 'left join';
    end if;
    v_page_sql := format(
      $q$
      with title_qty as (
        select
          t.source,
          t.source_id,
          coalesce(sum(coalesce(t.quantity, 0)), 0)::integer as qty
        from arcade_titles t
        where t.title_name_norm = %L
        group by t.source, t.source_id
      ),
      matched as (
        select
          s.id as shop_id,
          coalesce(tq.qty, 0) as qty,
          s.updated_at_src,
          s.catalog_id
        from arcade_shops s
        %s title_qty tq
          on tq.source = s.source
         and tq.source_id = s.source_id
        where %s
      ),
      counted as (
        select count(*)::integer as total_count from matched
      ),
      page_ids as (
        select
          shop_id,
          null::integer as distance_m
        from matched
        order by qty %s, updated_at_src %s, catalog_id %s, catalog_id asc
        offset %s limit %s
      ),
      paged as (
        select
          shop_id,
          distance_m,
          row_number() over () as row_order
        from page_ids
      )
      $q$,
      v_title_name_norm,
      v_join_type,
      v_where,
      v_sort_order, v_sort_order, v_sort_order,
      v_offset, v_page_size
    );
  else
    if v_sort_by = 'default' then
      v_order_clause := '(s.updated_at_src is null) asc, s.updated_at_src desc, (case when s.updated_at_src is not null then s.catalog_id end) desc, (case when s.updated_at_src is null then s.catalog_id end) asc, s.catalog_id asc';
    elsif v_sort_by = 'arcade_count' then
      v_order_clause := format('s.arcade_count %s, s.updated_at_src %s, s.catalog_id %s, s.catalog_id asc', v_sort_order, v_sort_order, v_sort_order);
    elsif v_sort_by = 'title_quantity' then
      v_order_clause := format('s.updated_at_src %s, s.catalog_id %s, s.catalog_id asc', v_sort_order, v_sort_order);
    elsif v_sort_by = 'updated_at' then
      v_order_clause := format('s.updated_at_src %s, s.catalog_id asc', v_sort_order);
    elsif v_sort_by in ('id', 'source_id') then
      v_order_clause := format('s.catalog_id %s, s.catalog_id asc', v_sort_order);
    else
      v_order_clause := 's.catalog_id asc';
    end if;

    if v_use_single_pass then
      v_page_sql := format(
        $q$
        with matched as materialized (
          select
            s.id as shop_id,
            s.updated_at_src,
            s.catalog_id,
            s.arcade_count
          from arcade_shops s
          where %s
        ),
        counted as (
          select count(*)::integer as total_count from matched
        ),
        page_ids as (
          select
            s.shop_id,
            null::integer as distance_m
          from matched s
          order by %s
          offset %s limit %s
        ),
        paged as (
          select
            shop_id,
            distance_m,
            row_number() over () as row_order
          from page_ids
        )
        $q$,
        v_where,
        v_order_clause,
        v_offset, v_page_size
      );
    else
      v_page_sql := format(
        $q$
        with page_ids as (
          select
            s.id as shop_id,
            null::integer as distance_m
          from arcade_shops s
          where %s
          order by %s
          offset %s limit %s
        ),
        paged as (
          select
            shop_id,
            distance_m,
            row_number() over () as row_order
          from page_ids
        )
        $q$,
        v_where,
        v_order_clause,
        v_offset, v_page_size
      );
    end if;
  end if;

  -- Step 3: Hydrate titles via LATERAL per selected shop (no GROUP BY on wide row).
  if v_use_single_pass then
    v_page_sql := v_page_sql || $tail$
    select
      coalesce(
        (
          select jsonb_agg(
            arcadegent_shop_runtime_json(
              s,
              coalesce(t_agg.arcades, '[]'::jsonb),
              coalesce(t_agg.arcade_count, 0),
              p.distance_m
            )
            order by p.row_order
          )
          from paged p
          join arcade_shops s
            on s.id = p.shop_id
          left join lateral (
            select
              jsonb_agg(
                jsonb_build_object(
                  'id', t.arcade_item_id,
                  'title_id', t.title_id,
                  'title_name', t.title_name,
                  'quantity', t.quantity,
                  'version', t.version,
                  'coin', t.coin,
                  'eacoin', t.eacoin,
                  'comment', t.comment
                )
                order by t.id
              ) as arcades,
              count(*)::integer as arcade_count
            from arcade_titles t
            where t.source = s.source
              and t.source_id = s.source_id
          ) t_agg on true
        ),
        '[]'::jsonb
      ),
      (select total_count from counted)
    $tail$;

    execute v_page_sql into v_rows, v_total;
  else
    v_page_sql := v_page_sql || $tail$
    select coalesce(
      jsonb_agg(
        arcadegent_shop_runtime_json(
          s,
          coalesce(t_agg.arcades, '[]'::jsonb),
          coalesce(t_agg.arcade_count, 0),
          p.distance_m
        )
        order by p.row_order
      ),
      '[]'::jsonb
    )
    from paged p
    join arcade_shops s
      on s.id = p.shop_id
    left join lateral (
      select
        jsonb_agg(
          jsonb_build_object(
            'id', t.arcade_item_id,
            'title_id', t.title_id,
            'title_name', t.title_name,
            'quantity', t.quantity,
            'version', t.version,
            'coin', t.coin,
            'eacoin', t.eacoin,
            'comment', t.comment
          )
          order by t.id
        ) as arcades,
        count(*)::integer as arcade_count
      from arcade_titles t
      where t.source = s.source
        and t.source_id = s.source_id
    ) t_agg on true
    $tail$;

    if v_sort_by = 'distance' and v_has_origin then
      execute v_page_sql into v_rows using v_origin_geog;
    else
      execute v_page_sql into v_rows;
    end if;
  end if;

  return jsonb_build_object(
    'rows', coalesce(v_rows, '[]'::jsonb),
    'total', coalesce(v_total, 0)
  );
end;
$$;

grant execute on function arcadegent_shop_runtime_json(arcade_shops, jsonb, integer, integer)
  to anon, authenticated, service_role;
grant execute on function arcadegent_list_regions(text, text)
  to anon, authenticated, service_role;
grant execute on function arcadegent_search_shops(
  text, text, text, text, text, text, text, text, text, text, boolean, integer, integer,
  text, text, text, double precision, double precision, text
) to anon, authenticated, service_role;
