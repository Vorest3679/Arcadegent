# 机厅查询 SQL 与检索性能优化

本文记录机厅目录检索接口（`/api/arcades`、`/api/regions/*`）与 Agent `db_query_tool` 共用的数据库查询链路的性能诊断、核心优化原理、SQL 迁移改造、后端缓存配套与验证结果。对应源码：`supabase/migrations/20261210_000001_optimize_arcade_search_indexes_and_rpc.sql`、`backend/app/infra/db/online/arcade_repository.py`、`backend/app/infra/db/online/config.py`、`backend/app/infra/db/local/arcade_store.py`。

---

## 现象

目录升级为全球多源合并读模型后，机厅浏览页与 Agent 检索共用同一套 Supabase RPC（`arcadegent_search_shops`、`arcadegent_list_regions`），暴露出以下性能问题：

- 首页冷启动首屏列表请求可达近 2 秒，叠加地区级联请求后整体感官接近 3 秒。
- 关键词组合检索（如“城市 + 机种”）、按机台数量排序（`sort_by=title_quantity`）、按机种数排序（`sort_by=arcade_count`）以及 Agent 高频使用的自然语言地区名查询（`city_name`/`province_name`）在数据库侧耗时显著高于网络 RTT。
- 8 并发混合读压测下，吞吐在 ~10 RPS 即出现饱和，p99 延迟飙升至 1.68 秒，而后端应用容器 CPU 占用不到 1%，瓶颈集中在数据库 CPU 与重复地区聚合请求。

## 诊断方法

1. **分离网络 RTT 与数据库计算耗时**：先测主键查单店 `GET /api/arcades/1` 作为远端 PostgREST RTT 参照（约 135–148 ms），再对比各列表/筛选/排序/地区接口的延迟差值，定位纯数据库开销。
2. **本地同版本 PostgreSQL 剖析**：使用与线上同版本的 Supabase PostgreSQL 17 + PostGIS + `pg_trgm` 临时容器，完整重放全部迁移并导入目录测试集，对 29 组覆盖首页、地区级联、关键词、机种、排序、距离与边界条件的查询执行 `EXPLAIN (ANALYZE, BUFFERS)` 与纯 SQL 耗时采样，同时保存优化前后的完整 JSON 快照做逐字节等价校验。
3. **并发饱和度测试**：在 4 / 8 并发下运行混合读压测，结合后端容器 CPU/内存占用定位吞吐瓶颈。

## 根因

对比旧版 RPC（`20261130_000001_fix_merged_catalog_search.sql` 与 `20261129_000001_arcade_merged_catalog.sql`），慢查询集中在以下 6 个环节：

| 位置 | 问题与机制影响 |
| --- | --- |
| 地区与国家过滤（谓词不可索引） | `upper(coalesce(nullif(btrim(s.country_code), ''), 'CN')) = v_country_code` 与 `arcadegent_normalize_region_name(s.city_name) = ...` 对列包裹函数，导致普通索引失效，只能全表逐行执行 PL/pgSQL 循环；可选过滤写成 `(p_col is null or s.col = p_col)` 易干扰规划器选型 |
| 关键词与机种检索（全表字符串扫描 + N+1） | `filtered_shops` 无论是否传关键词都逐行展开 `region_path` JSONB 拼接大文本，再用 `position(...)` 过滤无法命中索引；`p_has_arcades`、机种过滤与 `arcade_count`/`title_quantity` 排序均通过相关子查询逐店扫描 `arcade_titles` 并逐行执行正则归一化 |
| 排序与分页（全量物化排序） | `ranked as materialized` 配合 `count(*) over()` 与 20 分支 `CASE WHEN` 窗口函数 `row_number()`，强制对全部命中行排序物化后再切片；`sort_by=distance` 逐行动态构造 `geography` 点算 `st_distance`，未利用 PostGIS GiST KNN 索引 |
| 分页水合与 JSON 序列化（宽行分组 + TOAST 解压） | 水合阶段 `GROUP BY p.shop_row` 对整行复合类型分组；`arcadegent_shop_runtime_json` 调用 `to_jsonb(p_shop) - 'raw' ...` 会先展开整行，触发行外压缩的 `raw` JSONB（TOAST）解压后再丢弃 |
| 地区级联无缓存 | 每次打开首页或切换筛选都向远端数据库发起 `arcadegent_list_regions`，其中 `country` 级别对整表逐行执行 `LATERAL jsonb_array_elements(region_path)` 聚合 |
| 本地存储热循环 | `LocalArcadeStore.list_shops` 在循环内无条件计算 `_build_shop_name_search_blob(row)`，且地区名与机种归一化未在加载时预计算 |

---

## 核心优化思路

本次改造并非单一加索引，而是针对“读多写少”的目录查询场景做系统性重构，核心遵循六个工程原则：

1. **计算前移（物化派生数据）**：将 `lower`、`normalize`、`count`、`string_agg` 与坐标构造从查询时前移到写入时，落盘为可索引的生成列与冗余统计列。
2. **谓词可索引（Sargable）**：消除列上的函数包裹，并以动态 SQL 按需拼接活跃过滤条件，避免万能 `OR` 干扰执行计划。
3. **索引匹配“查询形状”**：按高频查询路径（默认列表、机种数排序、地区级联、模糊检索、空间近邻、机种过滤）分组设计复合 B-tree、覆盖列（`INCLUDE`）、GIN trigram 与 GiST 索引，而非试图用单一索引覆盖整表。
4. **分阶段执行与早停（Top-N + 延迟水合）**：先计数短路、再走索引顺序 / GiST KNN / `top-N heapsort` 取出当前页 ≤ `page_size` 个 `shop_id`，最后仅对当页做主键回表与 `LATERAL` 机台聚合。
5. **减少数据移动（投影裁剪与防 Detoast）**：返回 JSON 时显式列举公开字段，避免触碰 `raw` 大 JSONB 与内部检索大文本列。
6. **批处理与多层缓存**：跨表统计改用语句级触发器批量去重更新；极低频变动的地区级联在后端增加进程内 TTL 缓存。

---

## 优化方案与核心实现

### 1. 持久化归一化列、检索列与语句级触发器

为保证与现有 ETL 批量写入 100% 兼容（写入侧无需感知派生列）：

- **单表派生字段**：全部采用 PostgreSQL `GENERATED ALWAYS AS (...) STORED` 持久化生成列，写入时计算一次，查询时零函数开销且可直接建索引。PostgreSQL 要求生成列表达式必须为 `IMMUTABLE`，而内置 `concat_ws` 标记为 `STABLE`，因此封装纯 `text[]` 入参的 `IMMUTABLE` 函数 `arcadegent_lower_concat_ws`（以及 `arcadegent_extract_country_name`、`arcadegent_escape_like`）。
- **跨表聚合字段**：生成列不能引用其他表，因此 `arcade_count`（机种条目数）与 `titles_search_text`（机台拼接搜索串）放在 `arcade_shops` 上，由 `arcade_titles` 的 `AFTER INSERT / UPDATE / DELETE` **语句级触发器**配合 transition tables（`REFERENCING NEW/OLD TABLE`）维护。单批导入上千条 `arcade_titles` 时，仅对受影响的 `(source, source_id)` 去重聚合一次，避免逐行触发 N+1 更新；`titles_search_text` 更新后，依赖它的生成列 `combined_search_text` 会自动重算。
- **空间坐标列**：扩展原有 `BEFORE INSERT OR UPDATE` 触发器，写入时同步维护 `geo_gcj02` 与 `geo_wgs84_fallback`（`coalesce(geo_wgs84, geo_gcj02)`），消除查询期逐行 `st_makepoint`。

```sql
create extension if not exists pg_trgm;

create or replace function arcadegent_lower_concat_ws(variadic p_parts text[])
returns text
language sql
immutable
as $$
  select lower(coalesce(string_agg(part, ' '), ''))
  from unnest(p_parts) as part
  where part is not null;
$$;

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
        name, name_pinyin, address, transport, comment,
        country_code, province_name, city_name, county_name,
        province_code, city_code, county_code,
        arcadegent_region_path_text(region_path),
        nullif(titles_search_text, '')
      )
    ) stored;

alter table arcade_titles
  add column if not exists title_name_norm text
    generated always as (arcadegent_normalize_title_name(title_name)) stored,
  add column if not exists title_search_text text
    generated always as (arcadegent_lower_concat_ws(title_name, version, comment)) stored;
```

跨表统计刷新函数（由三个语句级触发器调用，迁移末尾执行一次全量回填）：

```sql
create or replace function arcadegent_refresh_shop_title_stats(p_pairs jsonb)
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
```

### 2. 索引设计：复合 B-tree、覆盖列、GIN Trigram 与 GiST

PostgreSQL 的复合 B-tree 索引是一棵按多列字典序排列的 B-tree，遵循**最左前缀原则**，且要求排序方向、NULL 顺序及表达式键与 `ORDER BY` 匹配（`INCLUDE` 列仅作为叶子页载荷，不参与比较与定位，用于支撑 `Index Only Scan`）。由于不同查询的前导列与排序方向互斥，且 B-tree 条目存在大小上限不适合直接索引大文本，因此按查询模式分组建索引：

| 索引类别 | 核心索引 | 服务的查询路径与机制 |
| --- | --- | --- |
| 默认/数量排序复合索引 | `idx_arcade_shops_country_norm_default`、`idx_arcade_shops_global_default`、`idx_arcade_shops_country_arcade_count` | 键顺序对齐 `country_code_norm` + 表达式键 `(updated_at_src is null) asc` + `updated_at_src desc, catalog_id desc`（或 `arcade_count desc`），使高频首页/列表查询顺着索引叶子链表早停取 Top-N；`INCLUDE (arcade_count)` 支撑计数与 `has_arcades` 过滤减少回表 |
| 覆盖与地区级联索引 | `idx_arcade_shops_country_region_codes`、`idx_arcade_shops_country_names`、`idx_arcade_shops_province_city`、`idx_arcade_shops_city_county`、`idx_arcade_shops_country_source` | 分别以 `country_code_norm`、`province_code`、`city_code` 为前导列复用前缀，配合 `INCLUDE` 名称/统计列让 `arcadegent_list_regions` 与 `title_quantity` 合并连接走 `Index Only Scan` |
| 自然语言地区名索引 | `idx_arcade_shops_province_name_norm`、`idx_arcade_shops_city_name_norm`、`idx_arcade_shops_county_name_norm` | 支撑 Agent 传入的归一化省/市/区县名等值过滤 |
| 机种过滤与数量覆盖索引 | `idx_arcade_titles_title_norm_shop (title_name_norm, source, source_id) include (quantity)` | 支撑按归一化机种过滤与 `sum(quantity)` 聚合无需回表 |
| GIN Trigram 索引 | `idx_arcade_shops_name_search_trgm`、`idx_arcade_shops_combined_search_trgm` | 将文本拆分为 3-gram 倒排索引，使前后通配符 `LIKE '%term%'` 可走 `Bitmap Index Scan` 缩小候选集 |
| PostGIS GiST 空间索引 | `idx_arcade_shops_geo_gcj02`、`idx_arcade_shops_geo_wgs84_fallback` | 支撑 `<->` KNN 最近邻优先队列搜索，配合 `LIMIT` 提前停止 |

```sql
-- 默认排序与机种数排序（首页与国家维度高频路径）
create index if not exists idx_arcade_shops_country_norm_default
  on arcade_shops (country_code_norm, (updated_at_src is null) asc, updated_at_src desc, catalog_id desc)
  include (arcade_count);

create index if not exists idx_arcade_shops_global_default
  on arcade_shops ((updated_at_src is null) asc, updated_at_src desc, catalog_id desc)
  include (arcade_count);

create index if not exists idx_arcade_shops_country_arcade_count
  on arcade_shops (country_code_norm, arcade_count desc, updated_at_src desc, catalog_id desc);

-- 覆盖索引：支撑 title_quantity 排序的 Merge Join Index-Only Scan 与地区级联 Index-Only 聚合
create index if not exists idx_arcade_shops_country_source
  on arcade_shops (country_code_norm, source, source_id)
  include (id, updated_at_src, catalog_id, arcade_count);

create index if not exists idx_arcade_shops_country_names
  on arcade_shops (country_code_norm)
  include (country_name_zh, country_name_en);

create index if not exists idx_arcade_titles_title_norm_shop
  on arcade_titles (title_name_norm, source, source_id)
  include (quantity);

-- Agent 自然语言地区名过滤
create index if not exists idx_arcade_shops_province_name_norm on arcade_shops (province_name_norm);
create index if not exists idx_arcade_shops_city_name_norm     on arcade_shops (city_name_norm);
create index if not exists idx_arcade_shops_county_name_norm   on arcade_shops (county_name_norm);

-- 店名与综合关键词模糊匹配
create index if not exists idx_arcade_shops_name_search_trgm
  on arcade_shops using gin (shop_name_search_text gin_trgm_ops);

create index if not exists idx_arcade_shops_combined_search_trgm
  on arcade_shops using gin (combined_search_text gin_trgm_ops);

-- PostGIS 距离 KNN 索引
create index if not exists idx_arcade_shops_geo_gcj02          on arcade_shops using gist (geo_gcj02);
create index if not exists idx_arcade_shops_geo_wgs84_fallback on arcade_shops using gist (geo_wgs84_fallback);
```

### 3. 重写 `arcadegent_search_shops`、`arcadegent_list_regions` 与 JSON 投影

核心改动有五点：

1. **按需拼装 `WHERE` 与 `ORDER BY`**：只把实际传入的非空筛选条件拼接进动态 SQL（所有外部字面量通过 `format('%L', ...)` 安全转义，关键词通过 `arcadegent_escape_like` 转义 `%`/`_`/`\`，分页上限夹紧在 `1..100`），彻底消除万能 `(p_col is null or ...)` 与 20 分支 `CASE WHEN` 排序，让规划器直接命中索引并执行 Top-N 提前终止（无合适索引且 `LIMIT` 较小时也会触发 PostgreSQL `top-N heapsort` 而非全量排序）。
2. **区分“两段式快计数 + 索引切片”与“单趟物化扫描”**：
   - 普通索引路径（首页默认列表、地区/机种/距离筛选）：先走一次轻量的 `Index Only Scan` 计数；若 `total = 0` 或 `offset >= total` 直接短路返回；否则按精确 `ORDER BY ... OFFSET ... LIMIT ...` 只取当前页 ID。
   - 文本扫描与 `title_quantity` 排序路径：使用 `matched as materialized` 单趟 CTE 同时拿到 `total` 与当页行，避免重复扫描文本或机台表；当过滤机种与排序机种一致时，将 `EXISTS + LEFT JOIN` 合并为单次 `INNER JOIN`（`EXPLAIN` 为双 `Index Only Scan` + `Merge Join`，缓冲页从 3,288 降至 80）。
3. **PostGIS GiST KNN 短名单复排**：`sort_by = 'distance' AND sort_order = 'asc'` 且 `offset + page_size <= 200` 时，先按 `geo_col <-> $1` 通过 GiST 索引做最佳优先搜索取 `offset + page_size + 25` 条候选，再按精确椭球 `round(st_distance(geo_col, $1))` 复排并按需补齐无坐标行；超过 200 的深分页退回普通排序，避免大偏移下 KNN 退化。
4. **延迟水合（Nested Loop + 主键回表 + `LATERAL`）**：分页得到 ≤ `page_size` 个 `shop_id` 后，小驱动表 `paged` 通过 `Nested Loop + 主键 B-tree（arcade_shops_pkey）` 逐行回表取店铺行，再通过 `LEFT JOIN LATERAL` 走 `idx_arcade_titles_lookup (source, source_id, title_id)` 仅对当前页聚合机台列表。相比旧版对全量命中行做 `GROUP BY p.shop_row`，回表与聚合行数从全量降至一页（如 20 行）。
5. **显式 JSON 投影避免 TOAST 解压**：`arcadegent_shop_runtime_json` 从 `to_jsonb(p_shop) - 'raw' ...` 改为显式列 `jsonb_build_object(...)`，跳过行外压缩存储的 `raw` JSONB、大检索文本列和内部生成列；`arcadegent_list_regions` 直接对持久化归一化列分组聚合，消除逐行 `jsonb_array_elements(region_path)`。

```sql
-- 分页水合：仅对当页 <= page_size 家机厅做主键回表与 LATERAL 聚合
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
) t_agg on true;
```

### 4. 后端地区级联 TTL 缓存与本地存储预索引

- **`SupabaseArcadeRepository`**（`backend/app/infra/db/online/arcade_repository.py`）：地区列表变化频率极低，新增基于 `threading.Lock` 与 `time.monotonic` 的进程内 TTL 缓存（通过 `SupabaseRepositoryConfig.region_cache_ttl_seconds` 配置，默认 300 秒）。仅缓存成功结果，异常不缓存，读取与写入均做 `deepcopy` 隔离调用方修改：

```python
def _cached_regions(
    self,
    cache_key: tuple[str, str | None],
    loader: Callable[[], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    if self._region_cache_ttl <= 0:
        return loader()
    now = self._clock()
    with self._region_cache_lock:
        cached = self._region_cache.get(cache_key)
        if cached is not None and cached[0] > now:
            return deepcopy(cached[1])
    rows = loader()
    expires_at = self._clock() + self._region_cache_ttl
    with self._region_cache_lock:
        self._region_cache[cache_key] = (expires_at, deepcopy(rows))
    return rows
```

- **`LocalArcadeStore`**（`backend/app/infra/db/local/arcade_store.py`）：构造时建立独立的 `_ShopSearchIndex` 只读列表（预计算归一化国家/地区名、店名检索串与 `title_quantities` 字典），不修改原始行字典，确保本地检索提速的同时不破坏既有契约与金样本。

---

## 部署与迁移约束

- **兼容性**：迁移文件 `supabase/migrations/20261210_000001_optimize_arcade_search_indexes_and_rpc.sql` 保持原有 RPC 签名与返回 JSON 结构 100% 兼容，可先推送数据库迁移，再平滑更新后端服务。
- **锁表与写入窗口**：`ADD COLUMN ... GENERATED ALWAYS AS (...) STORED` 会触发一次表重写，且迁移事务内的 `CREATE INDEX` 未加 `CONCURRENTLY`（会短暂持有写锁）；大表线上执行建议选在低峰期。
- **刷新可见性位图**：迁移包含全表回填与索引构建，建议在迁移完成后等待 autovacuum 或手动执行 `VACUUM ANALYZE arcade_shops; VACUUM ANALYZE arcade_titles;`，刷新统计信息与 Visibility Map，使 `Index Only Scan` 达到零堆回表效果。
- **一致性约束**：`arcade_count` 与 `titles_search_text` 依赖 `arcade_titles` 触发器维护；若后续有绕过触发器的底层批量导入，需重新执行回填 SQL 校准。
- **回滚方式**：如需要回退，只需重新应用上一版 `arcadegent_search_shops`、`arcadegent_list_regions` 与 `arcadegent_shop_runtime_json` 定义即可恢复旧执行路径，新增的触发器、索引与派生列可按需安全清理。

---

## 验证结果

### 1. 等价性与功能回归

- **SQL 等价性**：在本地 PostgreSQL 17 临时容器内对 29 组覆盖首页、地区级联、关键词、机种、机台数排序、距离排序与边界分页的查询做优化前后对比，**29 / 29 组结果 100% 逐字节一致（0 mismatch）**。
- **触发器与边界断言**：验证了 `arcade_titles` 的 `INSERT`/`UPDATE`/`DELETE` 自动同步 `arcade_count` 与 `titles_search_text`、`%`/`_` 特殊字符 `LIKE` 转义、越界分页与空原点排序，以及内部派生列不泄漏至响应 JSON。
- **后端自动化测试**：执行 `backend/.venv/bin/python -m pytest` 覆盖机厅仓储、本地存储、API 集成、多源目录与运行时测试，**270 passed**（含新增的地区 TTL 缓存命中、过期刷新、深拷贝隔离与失败不缓存用例）。

### 2. 本地 PostgreSQL 17 纯 SQL 性能对比（每组 5 轮中位数）

| 查询场景 | 优化前 p50 (ms) | 优化后 p50 (ms) | 提速倍数 |
| --- | ---: | ---: | ---: |
| 首页默认（CN + 有机台） | 27.75 | **6.66** | 4.2× |
| 首页默认（全局） | 26.80 | **3.39** | 7.9× |
| Agent 自然语言地区 + 机种（广州 / 上海 / 天河） | 50.64 – 54.68 | **1.63 – 2.73** | **18.5× – 32.0×** |
| 全局机种过滤（`title_name=maimai`） | 70.50 | **4.35** | **16.2×** |
| 多词关键词（`keyword=广州 maimai`） | 226.53 | **42.13** | 5.4× |
| 海外关键词（`keyword=Tokyo`） | 138.49 | **3.28** | **42.2×** |
| 店名 + 机种联合过滤 | 82.24 | **3.38** | **24.3×** |
| 按机种数排序（CN） | 150.34 | **5.25** | **28.6×** |
| 按机台数量排序（CN / 全局） | 99.84 – 119.93 | **7.43 – 8.77** | **11.4× – 16.1×** |
| 距离排序（全局 WGS84 / 市内 GCJ-02） | 49.04 / 143.53 | **4.79 / 4.51** | **10.2× – 31.8×** |
| 地区级联（国家 / 省份 / 国家城市） | 4.85 – 15.03 | **0.34 – 2.29** | **5.5× – 14.3×** |

### 3. 线上联调实测对比（含远端数据库网络 RTT ~135 ms）

单请求 p50（每项 5 次，优化前后响应字节与命中总数逐项一致）：

| 场景 | 优化前 p50 (ms) | 优化后 p50 (ms) | 变化 |
| --- | ---: | ---: | ---: |
| 多词关键词（`keyword=广州 maimai`） | 687.8 | **209.4** | **-69.6%** |
| 按机台数排序（`title_quantity`） | 409.8 | **197.5** | **-51.8%** |
| 机种 + 关键词联动 | 369.5 | **208.0** | **-43.7%** |
| 全局距离排序（WGS84） | 308.9 | **182.0** | **-41.1%** |
| 全局机种过滤 | 310.1（max 1,186） | **190.9**（max 200） | **-38.4%** |
| 机种数排序（`arcade_count`） | 260.4 | **189.7** | **-27.2%** |
| 首页 3 请求并发突发（国家 + 省份 + 列表） | 283.3（max 496.3） | **158.5**（max 197.7） | **-44.1%** |
| 地区级联（国家 / 省份 / 城市 / 区县，命中 TTL 缓存） | 152.6 – 205.7 | **8.7 – 9.6** | **-94% ~ -96%** |

混合读并发压测（后端容器 CPU 0.23%，内存 101.1 MiB，错误数 0）：

| 并发数 | 优化前 RPS | 优化后 RPS | 优化前 p50 / p95 / p99 (ms) | 优化后 p50 / p95 / p99 (ms) |
| ---: | ---: | ---: | ---: | ---: |
| 4 并发（36 请求） | 10.33 | **21.21（2.05×）** | 397.0 / 591.3 / 636.0 | **194.3 / 488.1 / 702.3** |
| 8 并发（48 请求） | 9.97 | **36.58（3.67×）** | 760.1 / 1488.6 / 1681.8 | **203.8 / 608.8 / 932.4** |

### 4. 后续排障与验证方法

新增查询路径或怀疑索引失效时，使用 `EXPLAIN (ANALYZE, BUFFERS)` 重点检查四项信号：

- 是否出现意外的 `Seq Scan`（应命中 `Index Scan` / `Index Only Scan` / `Bitmap Index Scan`）。
- 关键过滤条件落在 `Index Cond`（索引定位）还是 `Filter`（回表或索引内逐行过滤）。
- 排序是否消除，或退化为 `Sort Method: top-N heapsort` / 外部排序；`actual rows` 是否远超 `LIMIT`。
- 缓冲页读取（`shared hit / read`）是否显著偏高（如 `Index Only Scan` 出现大量 `Heap Fetches` 说明需执行 `VACUUM`）。

---

## 权衡与仍存在的限制

- **写放大与存储膨胀**：新增生成列、跨表触发器与 10+ 索引（含 GIN trigram）会增加写入开销与索引体积，属于典型的“读多写少”权衡；若后续大批量导入 `arcade_titles`，可评估分批导入并监控 GIN pending list 与 TOAST 膨胀。
- **`pg_trgm` 短词局限**：`pg_trgm` 对 3 字符及以上的关键词/英文/店名加速最明显；对 1–2 字中文词（如单独的“广州”）因难以提取完整 3-gram，仍需借助其他条件的索引过滤或堆内二次过滤。
- **深分页成本**：当前仍采用 `OFFSET / LIMIT` 分页，且距离排序超过 200 条后退回全量排序；若后续需要深度翻页，可演进为 Keyset（游标）分页。
- **网络 RTT 下限**：远端数据库部署在公网区域，单次未缓存列表请求的下限仍受 ~135 ms 跨网 RTT 约束；数据库侧优化已将热点查询压至接近 RTT 下限。
- **大字段演进空间**：目前通过显式投影避免列表路径触碰 `raw` JSONB；若后续 `raw` 体积继续膨胀，可进一步冷热分离（拆至独立 `arcade_shop_raw` 表或对象存储）。
- **地区缓存可见延迟**：地区 TTL 缓存在进程内生效（默认 5 分钟），若刚完成目录数据同步，最长需等待 TTL 过期或重启后端才能看到新增地区计数变化。
