# ETL Scripts

`ingest_arcades.py` 用于将 `data/raw/bemanicn/shops_detail.jsonl` 规范化为入仓产物，并输出质量报告：

```bash
python scripts/etl/ingest_arcades.py \
  --input data/raw/bemanicn/shops_detail.jsonl \
  --run-summary data/raw/bemanicn/run_summary.json \
  --output-dir data/processed/bemanicn \
  --sqlite-path data/processed/arcadegent.db
```

产物：

- `arcade_shops.jsonl`
- `arcade_titles.jsonl`
- `bad_rows.jsonl`
- `qa_report.json`
- `ingest_run.json`

`merge_arcade_sources.py` 把 BEMANICN 数据与 nearcade 种子快照（`data/seed/shops.json`、`regions.json`）合并：

```bash
python scripts/etl/merge_arcade_sources.py \
  --bemanicn data/raw/bemanicn/shops_detail.jsonl \
  --nearcade-shops <nearcade>/data/seed/shops.json \
  --nearcade-regions <nearcade>/data/seed/regions.json \
  --seed-commit <nearcade commit> \
  --runtime-output data/processed/merged/arcade_shops.jsonl \
  --dataset-dir datasets/arcades \
  --report data/processed/merged/qa_report.json
```

- `--runtime-output`：后端 JSONL 读模型（完整字段，私有，不提交），每行带统一整数 `id`。
- `--dataset-dir`：脱敏的公开数据集 `arcades.jsonl` 与 `manifest.json`（MPL-2.0）。
- 编号：有 BEMANICN 记录的门店沿用 BEMANICN ID；仅 nearcade 门店使用 `10000000 + nearcade_id`。`source_id` 只在合并时使用，输出只保留顶层 `source`。
- 合并规则、字段与署名见 [datasets/arcades/README.md](../../datasets/arcades/README.md)。测试在 `backend/app/tests/integration/catalog/test_arcade_multi_source.py`。

### 导入 Supabase

先应用 `supabase/migrations/` 下全部待执行迁移（`supabase db push --linked`），再使用合并模式：

```bash
# 小批量验证（先 dry-run 可加 --dry-run）
python -m scripts.etl.sync_supabase --merged \
  --shops-path data/processed/merged/arcade_shops.jsonl \
  --shop-ids 1,2,10000002,10000012 \
  --skip-geo-cache \
  --batch-id merged-preview-$(date +%Y%m%dT%H%M%S)

# 全量
python -m scripts.etl.sync_supabase --merged \
  --shops-path data/processed/merged/arcade_shops.jsonl \
  --skip-geo-cache \
  --batch-id merged-full-$(date +%Y%m%dT%H%M%S)
```

`--merged` 从每家门店内嵌的 `arcades` 生成 `arcade_titles`，不再要求 BEMANICN 的独立 titles 文件；`catalog_id` 使用合并 `id`，`source_id` 按编号规则还原。`--limit` 可限制首个批次行数。

