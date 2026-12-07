-- Global regions cascade, country_code filtering, region_path full-text search,
-- and cross-language rhythm game title normalization (CN / JP / EN).

create or replace function arcadegent_normalize_title_name(p_value text)
returns text
language plpgsql
immutable
as $$
declare
  v_text text := lower(regexp_replace(btrim(coalesce(p_value, '')), '[[:space:]_\-./()（）·''’"]+', '', 'g'));
begin
  if v_text = '' then
    return '';
  end if;
  if position('舞萌' in v_text) > 0 or v_text like 'maimai%' then
    return 'maimai';
  end if;
  if v_text like 'soundvoltex%' or v_text in ('sdvx', '音律炫动') then
    return 'sdvx';
  end if;
  if v_text like 'chunithm%' or position('中二节奏' in v_text) > 0 then
    return 'chunithm';
  end if;
  if v_text in ('音击', '音击手台', 'ongeki', 'オンゲキ') or v_text like 'ongeki%' then
    return 'ongeki';
  end if;
  if v_text like '太鼓%' or v_text in ('taiko', 'taikonotatsujin', 'wadaikomaster') then
    return 'taiko';
  end if;
  if v_text like 'gitadora%' or v_text in ('gddrummania', 'gdguitarfreaks', 'drummania', 'guitarfreaks') then
    return 'gitadora';
  end if;
  if v_text in ('dancedancerevolution', 'ddr', 'dance', 'dancing', 'dancingstage')
    or v_text like 'dancedancerevolution%'
    or v_text like 'dancingstage%' then
    return 'ddr';
  end if;
  if v_text in ('pumpitup', 'piu', '泵动巅峰') then
    return 'pumpitup';
  end if;
  if v_text in ('beatmaniaiidx', 'iidx') or v_text like 'beatmaniaiidx%' then
    return 'beatmaniaiidx';
  end if;
  if v_text in ('jubeat', 'jubeat音乐魔方', 'ubeat', '乐动魔方') then
    return 'jubeat';
  end if;
  if v_text in ('popnmusic', 'popn') then
    return 'popnmusic';
  end if;
  if position('projectdiva' in v_text) > 0 then
    return 'projectdiva';
  end if;
  if v_text in ('groovecoaster', '音炫轨道') then
    return 'groovecoaster';
  end if;
  if v_text in ('wacca', '华卡音舞') then
    return 'wacca';
  end if;
  if v_text in ('nostalgia', 'ノスタルジア') then
    return 'nostalgia';
  end if;
  if v_text in ('reflecbeat', 'rb') then
    return 'reflecbeat';
  end if;
  if v_text like '舞立方%' or v_text in ('dance3evo', 'dance³evo') then
    return 'dance3evo';
  end if;
  return v_text;
end;
$$;

create or replace function arcadegent_region_path_text(p_region_path jsonb)
returns text
language sql
immutable
as $$
  select coalesce(
    string_agg(concat_ws(' ', elem->>'name_zh', elem->>'name_en'), ' '),
    ''
  )
  from jsonb_array_elements(
    case
      when jsonb_typeof(p_region_path) = 'array' then p_region_path
      else '[]'::jsonb
    end
  ) as elem;
$$;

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
        upper(coalesce(nullif(btrim(s.country_code), ''), 'CN')) as code,
        coalesce(
          max(nullif(btrim(country_node->>'name_zh'), '')),
          case when upper(coalesce(nullif(btrim(s.country_code), ''), 'CN')) = 'CN' then '中国' end,
          max(nullif(btrim(country_node->>'name_en'), '')),
          upper(coalesce(nullif(btrim(s.country_code), ''), 'CN'))
        ) as name,
        coalesce(
          max(nullif(btrim(country_node->>'name_en'), '')),
          case when upper(coalesce(nullif(btrim(s.country_code), ''), 'CN')) = 'CN' then 'China' end
        ) as name_en,
        count(*)::integer as shop_count
      from arcade_shops s
      left join lateral (
        select elem
        from jsonb_array_elements(
          case
            when jsonb_typeof(s.region_path) = 'array' then s.region_path
            else '[]'::jsonb
          end
        ) as elem
        where elem->>'level' = 'country'
           or upper(coalesce(elem->>'id', '')) = upper(coalesce(nullif(btrim(s.country_code), ''), 'CN'))
        limit 1
      ) as cn_node(country_node) on true
      group by 1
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
      where province_code is not null
        and province_name is not null
        and upper(coalesce(nullif(btrim(country_code), ''), 'CN')) = v_country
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
        max(upper(coalesce(nullif(btrim(country_code), ''), 'CN'))) as max_country,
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
      where upper(coalesce(nullif(btrim(country_code), ''), 'CN')) = v_country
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

drop function if exists arcadegent_search_shops(
  text, text, text, text, text, text, text, text, text, boolean, integer, integer,
  text, text, text, double precision, double precision, text
);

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
  v_page integer := greatest(coalesce(p_page, 1), 1);
  v_page_size integer := least(greatest(coalesce(p_page_size, 20), 1), 100);
  v_offset integer;
  v_sort_by text := lower(coalesce(nullif(btrim(p_sort_by), ''), 'default'));
  v_sort_order text := lower(coalesce(nullif(btrim(p_sort_order), ''), 'desc'));
  v_title_name_norm text := arcadegent_normalize_title_name(p_sort_title_name);
  v_filter_title_name_norm text := arcadegent_normalize_title_name(p_title_name);
  v_origin_coord_system text := lower(coalesce(nullif(btrim(p_origin_coord_system), ''), 'wgs84'));
  v_has_origin boolean := arcadegent_valid_lng_lat(p_origin_lng, p_origin_lat);
  v_result jsonb;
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

  with filtered_shops as (
    select
      s.id as shop_id,
      s.catalog_id,
      s.source,
      s.source_id,
      s.updated_at_src,
      s.longitude_gcj02,
      s.latitude_gcj02,
      s.longitude_wgs84,
      s.latitude_wgs84,
      lower(concat_ws(
        ' ',
        s.name,
        s.name_pinyin
      )) as shop_name_search_text,
      lower(concat_ws(
        ' ',
        s.name,
        s.name_pinyin,
        s.address,
        s.transport,
        s.comment,
        s.country_code,
        s.province_name,
        s.city_name,
        s.county_name,
        s.province_code,
        s.city_code,
        s.county_code,
        arcadegent_region_path_text(s.region_path)
      )) as shop_search_text
    from arcade_shops s
    where (
        v_country_code = ''
        or upper(coalesce(nullif(btrim(s.country_code), ''), 'CN')) = v_country_code
      )
      and (p_province_code is null or s.province_code = p_province_code)
      and (p_city_code is null or s.city_code = p_city_code)
      and (p_county_code is null or s.county_code = p_county_code)
      and (
        p_province_name is null
        or arcadegent_normalize_region_name(s.province_name) = arcadegent_normalize_region_name(p_province_name)
      )
      and (
        p_city_name is null
        or arcadegent_normalize_region_name(s.city_name) = arcadegent_normalize_region_name(p_city_name)
      )
      and (
        p_county_name is null
        or arcadegent_normalize_region_name(s.county_name) = arcadegent_normalize_region_name(p_county_name)
      )
      and (
        p_has_arcades is null
        or (
          p_has_arcades is true
          and exists (
            select 1
            from arcade_titles ht
            where ht.source = s.source
              and ht.source_id = s.source_id
          )
        )
        or (
          p_has_arcades is false
          and not exists (
            select 1
            from arcade_titles ht
            where ht.source = s.source
              and ht.source_id = s.source_id
          )
        )
      )
      and (
        v_filter_title_name_norm = ''
        or exists (
          select 1
          from arcade_titles ft
          where ft.source = s.source
            and ft.source_id = s.source_id
            and arcadegent_normalize_title_name(ft.title_name) = v_filter_title_name_norm
        )
      )
  ),
  keyword_filtered as (
    select fs.*
    from filtered_shops fs
    where (
        cardinality(v_terms) = 0
        or not exists (
          select 1
          from unnest(v_terms) as terms(term)
          where position(terms.term in fs.shop_search_text) = 0
            and not exists (
              select 1
              from arcade_titles kt
              where kt.source = fs.source
                and kt.source_id = fs.source_id
                and position(
                  terms.term in lower(concat_ws(' ', kt.title_name, kt.version, kt.comment))
                ) > 0
            )
          )
      )
      and (
        cardinality(v_shop_name_terms) = 0
        or not exists (
          select 1
          from unnest(v_shop_name_terms) as shop_name_terms(term)
          where position(shop_name_terms.term in fs.shop_name_search_text) = 0
        )
      )
  ),
  scored as (
    select
      k.*,
      case
        when v_sort_by = 'arcade_count' then (
          select count(*)::integer
          from arcade_titles ct
          where ct.source = k.source
            and ct.source_id = k.source_id
        )
        else null
      end as sort_arcade_count,
      case
        when v_sort_by = 'title_quantity' and v_title_name_norm <> '' then (
          select coalesce(sum(coalesce(tq.quantity, 0)), 0)::integer
          from arcade_titles tq
          where tq.source = k.source
            and tq.source_id = k.source_id
            and arcadegent_normalize_title_name(tq.title_name) = v_title_name_norm
        )
        when v_sort_by = 'title_quantity' then 0
        else null
      end as sort_title_quantity,
      case
        when v_sort_by <> 'distance' or not v_has_origin then null
        when v_origin_coord_system = 'gcj02'
          and arcadegent_valid_lng_lat(k.longitude_gcj02, k.latitude_gcj02)
          then round(st_distance(
            st_setsrid(st_makepoint(k.longitude_gcj02, k.latitude_gcj02), 4326)::geography,
            st_setsrid(st_makepoint(p_origin_lng, p_origin_lat), 4326)::geography
          ))::integer
        when v_origin_coord_system = 'wgs84'
          and arcadegent_valid_lng_lat(k.longitude_wgs84, k.latitude_wgs84)
          then round(st_distance(
            st_setsrid(st_makepoint(k.longitude_wgs84, k.latitude_wgs84), 4326)::geography,
            st_setsrid(st_makepoint(p_origin_lng, p_origin_lat), 4326)::geography
          ))::integer
        when arcadegent_valid_lng_lat(k.longitude_gcj02, k.latitude_gcj02)
          then round(st_distance(
            st_setsrid(st_makepoint(k.longitude_gcj02, k.latitude_gcj02), 4326)::geography,
            st_setsrid(st_makepoint(p_origin_lng, p_origin_lat), 4326)::geography
          ))::integer
        else null
      end as distance_m
    from keyword_filtered k
  ),
  ranked as materialized (
    select
      scored.shop_id,
      scored.distance_m,
      (count(*) over ())::integer as total_count,
      row_number() over (
        order by
          case when v_sort_by = 'distance' then distance_m is null else false end asc,
          case when v_sort_by = 'distance' and v_sort_order = 'asc' then distance_m end asc,
          case when v_sort_by = 'distance' and v_sort_order = 'desc' then distance_m end desc,
          case when v_sort_by = 'title_quantity' and v_sort_order = 'asc' then sort_title_quantity end asc,
          case when v_sort_by = 'title_quantity' and v_sort_order = 'desc' then sort_title_quantity end desc,
          case when v_sort_by = 'arcade_count' and v_sort_order = 'asc' then sort_arcade_count end asc,
          case when v_sort_by = 'arcade_count' and v_sort_order = 'desc' then sort_arcade_count end desc,
          case when v_sort_by = 'updated_at' and v_sort_order = 'asc' then updated_at_src end asc,
          case when v_sort_by = 'updated_at' and v_sort_order = 'desc' then updated_at_src end desc,
          case when v_sort_by in ('id', 'source_id') and v_sort_order = 'asc' then catalog_id end asc,
          case when v_sort_by in ('id', 'source_id') and v_sort_order = 'desc' then catalog_id end desc,
          case when v_sort_by = 'default' then updated_at_src is null else false end asc,
          case when v_sort_by = 'default' then updated_at_src end desc,
          case when v_sort_by = 'default' and updated_at_src is not null then catalog_id end desc,
          case when v_sort_by = 'default' and updated_at_src is null then catalog_id end asc,
          case when v_sort_by in ('arcade_count', 'title_quantity') and v_sort_order = 'asc' then updated_at_src end asc,
          case when v_sort_by in ('arcade_count', 'title_quantity') and v_sort_order = 'desc' then updated_at_src end desc,
          case when v_sort_by in ('arcade_count', 'title_quantity') and v_sort_order = 'asc' then catalog_id end asc,
          case when v_sort_by in ('arcade_count', 'title_quantity') and v_sort_order = 'desc' then catalog_id end desc,
          catalog_id asc
      ) as row_order
    from scored
  ),
  paged as (
    select *
    from ranked
    where row_order > v_offset
      and row_order <= v_offset + v_page_size
    order by row_order
  ),
  paged_shops as (
    select
      p.row_order,
      p.total_count,
      p.distance_m,
      s as shop_row
    from paged p
    join arcade_shops s
      on s.id = p.shop_id
  ),
  paged_with_titles as (
    select
      p.row_order,
      p.total_count,
      p.shop_row,
      p.distance_m,
      coalesce(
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
        ) filter (where t.id is not null),
        '[]'::jsonb
      ) as arcades,
      count(t.id)::integer as arcade_count
    from paged_shops p
    left join arcade_titles t
      on t.source = (p.shop_row).source
     and t.source_id = (p.shop_row).source_id
    group by p.row_order, p.total_count, p.shop_row, p.distance_m
  )
  select jsonb_build_object(
    'rows',
    coalesce(
      jsonb_agg(
        arcadegent_shop_runtime_json(
          paged_with_titles.shop_row,
          paged_with_titles.arcades,
          paged_with_titles.arcade_count,
          case when v_sort_by = 'distance' then paged_with_titles.distance_m else null end
        )
        order by paged_with_titles.row_order
      ),
      '[]'::jsonb
    ),
    'total',
    coalesce(
      (select max(total_count) from ranked),
      0
    )
  )
  into v_result
  from paged_with_titles;

  return coalesce(v_result, jsonb_build_object('rows', '[]'::jsonb, 'total', 0));
end;
$$;

grant execute on function arcadegent_list_regions(text, text)
  to anon, authenticated, service_role;
grant execute on function arcadegent_search_shops(
  text, text, text, text, text, text, text, text, text, text, boolean, integer, integer,
  text, text, text, double precision, double precision, text
) to anon, authenticated, service_role;
