# Arcadegent 合并机厅数据集

音游机厅目录，由 BEMANICN 全国音游地图与 nearcade 种子快照按确定性规则合并、脱敏后发布。本目录是一次性快照，不随上游自动更新。

## 数据来源与署名

使用、转载或再分发本数据集时，请保留以下署名：

| 来源 | 地址 | 说明 |
| --- | --- | --- |
| nearcade | <https://nearcade.cn> · <https://github.com/Naptie/nearcade> | 种子快照 `data/seed/shops.json`、`regions.json`，固定在提交 `fcbfd555c7b81c3d10a1ccc2460836ea55a9a90a`（数据截至 2026-08-18），以 MPL-2.0 发布 |
| BEMANICN 全国音游地图 | <https://map.bemanicn.com> | 国内机厅目录；nearcade 国内门店也采集自此站 |
| Zenius -I- vanisher.com | <https://zenius-i-vanisher.com/v5.2/arcades.php> | nearcade 海外门店的上游，经 nearcade 种子间接收录 |

数据集不保留逐行上游链接；来源归属、快照版本与许可以上方清单和 `manifest.json` 为准。

## 许可

本目录下的数据文件（`arcades.jsonl`、`manifest.json`）作为 nearcade 种子数据的衍生作品，以 **Mozilla Public License 2.0** 提供，全文见同目录 [LICENSE](LICENSE)；仓库其余代码仍为根目录的 MIT License。

其中来自 BEMANICN 全国音游地图的字段，以及仅见于 BEMANICN 的 216 家门店，按原站署名收录，不在 nearcade 的 MPL 授权范围内。若相关权利人提出异议，将按 `manifest.json` 记录的范围移除或替换。

MPL-2.0 是文件级许可：再分发本数据文件或其修改版时，需随附 MPL-2.0 文本、保留来源与许可声明，修改后的文件仍须以 MPL-2.0 提供。数据中的机台说明为社区用户贡献内容，请勿将其用于识别或联系个人。

## 脱敏范围

与 nearcade 种子的脱敏口径一致，并在此基础上收紧为字段白名单：

- 已删除：门店级说明（`comment`）、原始抓取载荷、图片与缩略图链接、认领者与 `ownerId`、收藏数、营业状态与内部标记（`status`/`type`/`pay_type`/`locked`/`ea_status`/`option*`/`collab`）、活动信息。
- 保留：机台级说明（`arcades[].comment`），与 nearcade 种子相同。

## 文件

| 文件 | 内容 |
| --- | --- |
| `arcades.jsonl` | 每行一个门店 |
| `manifest.json` | 生成时间、行数与 SHA-256、各来源快照时间、合并统计、按国家计数 |
| `LICENSE` | MPL-2.0 全文 |

本版共 7,543 家门店：3,434 家由两源合并，216 家仅见于 BEMANICN，3,893 家仅见于 nearcade（中国 4,152 家，其余覆盖 80 余个国家和地区）。准确数字以 `manifest.json` 为准。

## 字段

| 字段 | 说明 |
| --- | --- |
| `id` | 全局唯一整数标识。有 BEMANICN 记录的门店沿用 BEMANICN ID；仅 nearcade 门店为 `10000000 + nearcade_id` |
| `source` | 主记录来源：`bemanicn` 或 `nearcade` |
| `name`, `name_pinyin`, `address`, `transport` | 名称、拼音、详细地址、交通说明 |
| `country_code` | ISO 3166-1 国家代码（港澳台归入 `CN`，与 nearcade 地区树一致） |
| `province_*`, `city_*`, `county_*` | 中国门店为 12 位行政区划代码与名称；海外门店为 nearcade 地区 ID 与中文名 |
| `region_path` | nearcade 地区链：`[{id, level, name_zh, name_en}]` |
| `longitude`, `latitude`, `coord_system` | 坐标及其坐标系：中国大陆与港澳为 `gcj02`，台湾与海外为 `wgs84`。未做坐标转换 |
| `opening_hours` | 按周一至周日的 7 个区间 `[{day, open, close}]`；`close` 为 `"+1 HH:MM"` 表示次日 |
| `start_time`, `end_time` | 每周作息一致时的小时数投影（`26` 表示次日 02:00）；作息不一致时为空 |
| `price` | 代币单价（仅 BEMANICN 提供） |
| `created_at`, `updated_at` | 上游记录的创建与更新时间（UTC） |
| `arcades` | 机台：`[{title_id, title_name, quantity, version, coin, comment}]`。`title_id` 两源同一套编号；`coin` 为 BEMANICN 的币数或 nearcade 的价格说明文本 |

## 合并规则

nearcade 国内门店从 BEMANICN 迁移而来，迁移时保留了 `nearcade_id = 10000 + bemanicn_id` 与原始创建时间。两条记录仅在 **ID 满足该规则且创建时间到秒一致** 时合并，不做名称或坐标模糊匹配：

- 合并门店：名称、地址、坐标、机台、营业时间、更新时间取 nearcade（更新）；拼音、交通、代币价格与行政区划代码取 BEMANICN。
- 其余门店各自保留，因此两源中个别同一实体仍可能各出现一次。
- 输出阶段统一编号：沿用 BEMANICN ID；仅 nearcade 门店使用 `10000000 + nearcade_id`，不会与 BEMANICN 编号冲突。请始终用顶层 `id` 识别门店。
- `source` 只表示主记录来源；合并行可能包含两源字段，逐行不再保留第二来源或上游链接。

## 重新生成

```bash
python scripts/etl/merge_arcade_sources.py \
  --bemanicn <BEMANICN shops JSONL> \
  --nearcade-shops <nearcade data/seed/shops.json> \
  --nearcade-regions <nearcade data/seed/regions.json> \
  --seed-commit fcbfd555c7b81c3d10a1ccc2460836ea55a9a90a \
  --dataset-dir datasets/arcades \
  --runtime-output <私有目录>/arcade_shops.jsonl
```

`--runtime-output` 产出供后端 JSONL 模式加载的完整字段版本（含门店级说明），只放在私有目录，不要提交。
