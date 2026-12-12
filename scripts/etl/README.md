# ETL Scripts

`merge_arcade_sources.py` 将 [nearcade](https://github.com/Naptie/nearcade) 在 GitHub 公开的种子快照（`data/seed/shops.json`、`regions.json`，MPL-2.0）转换为 Arcadegent 兼容的 JSONL 读模型与公开数据集：

```bash
python scripts/etl/merge_arcade_sources.py \
  --nearcade-shops <nearcade>/data/seed/shops.json \
  --nearcade-regions <nearcade>/data/seed/regions.json \
  --seed-commit <nearcade commit> \
  --runtime-output data/processed/merged/arcade_shops.jsonl \
  --dataset-dir datasets/arcades \
  --report data/processed/merged/qa_report.json
```

- `--runtime-output`：后端 JSONL 读模型（完整字段，私有，不提交），每行带统一整数 `id`。
- `--dataset-dir`：脱敏的公开数据集 `arcades.jsonl` 与 `manifest.json`（MPL-2.0）。
- `--bemanicn`：可选，如需与本地兼容目录合并时传入；不传时仅基于 nearcade 公开种子快照生成。
- 编号、字段与来源署名见 [datasets/arcades/README.md](../../datasets/arcades/README.md)。测试在 `backend/app/tests/integration/catalog/test_arcade_multi_source.py`。

### 导入 Supabase

推荐使用根目录一键命令（支持云端或本地 Docker Supabase）：

```bash
# 云端 Supabase（推送迁移 + 导入）
pnpm run supabase:init --dry-run
pnpm run supabase:init

# 本地 Docker Supabase（推送迁移 + 导入）
pnpm run supabase:init:local -- --start
```

如需手动分批验证：

```bash
# 小批量预览（去掉 --dry-run 写入）
python -m scripts.etl.sync_supabase --merged \
  --shops-path datasets/arcades/arcades.jsonl \
  --shop-ids 1,2,10000002,10000012 \
  --skip-geo-cache \
  --dry-run
```

`--merged` 从每家门店内嵌的 `arcades` 生成 `arcade_titles`，`catalog_id` 使用合并 `id`，`source_id` 按编号规则还原。`--limit` 可限制首个批次行数。
