# フロントエンドのチャット情報フローと UI アーキテクチャ

[简体中文](../../dev-details/前端聊天信息流与UI架构.md) · [English](../../en/dev-details/前端聊天信息流与UI架构.md) · 日本語

本文では、Web 側チャットビューのデータ構造（単一の情報フロー配列 + ツール状態テーブル）、SSE イベントを情報フローへ折り畳む方法、リアルタイム run と履歴の引き継ぎ、および UI 層（Tailwind CSS v4 + shadcn/ui）の約束事を説明します。

## 目標

- チャットはユーザーの送信から始まり、到達順に表示します：ユーザーメッセージ → 中間返信 → ツール呼び出し → 最終返信 → 地図 → エラー。
- すべての項目を 1 つの配列に置き、SSE イベントが届いたら折り畳み（追加またはその場更新）ます。履歴、リアルタイム手順、進捗、ストリーミングテキストを複数の配列に分けて保存し、後からマージする方式は使いません。
- ツールの完了/失敗は非同期に届くため、独立した状態テーブルで追跡し、項目自体は識別情報だけを保持します。
- 最終返信が届いても中間返信は折り畳まず、すべて可視のまま残します。

## 状態の分担

| Store | 内容 |
| --- | --- |
| `stores/chatFeedStore.ts` | 現在のセッションの `items: FeedItem[]` と `toolStatus: Record<key, ToolStatus>` |
| `stores/runStore.ts` | 追従中の run の転送状態：接続、現在のフェーズ、`awaitingAssistant`（入力欄のロック）、run id、再接続の通知 |
| `stores/sessionStore.ts` | セッション一覧、現在のセッション id/状態、読み込み中と送信中のフラグ |
| `stores/appStore.ts` | ビューモード、サイドバー、入力欄の内容 |

## サイドバー：セッション検索

- 「履歴セッション」の右側が検索の入口です。クリックすると入口が右へ展開して入力欄になり、アイコンは左境界に沿って左へ移動し、右側にキャンセルボタンが現れます。キャンセルまたは Escape でキーワードをクリアし、履歴一覧へ戻ります。
- 検索状態は `AppSidebar` 内（`searchOpen`、`inputValue`、`keyword`、`searchResults`）だけに存在します。`inputValue` は入力欄に合わせてリアルタイムに変化し、`keyword` は確定済みの検索語です。キーワードが変化すると `useEffect` が発火し、`lib/session/search.ts` で現在のセッション一覧を絞り込みます。送信・削除・バックグラウンド更新で一覧が変化したときも、同じ effect が再計算します。
- キーボードのピンイン/中国語入力の変換中は `inputValue` だけを更新し、`keyword` は確定しません。`compositionend`（モバイル向けのフォールバックとして blur）の後に確定することで、`xingji` のような未変換のピンイン文字列が早まって絞り込みを発火するのを防ぎます。英語モードで直接入力したピンインは即時に検索されます。
- ヒット対象はタイトル、プレビュー、`ChatSessionSummary.artifact_shops` です。店舗名は通常テキストとして照合します。ピンインを持つ店舗は別分岐で `-` や空白などの区切り文字を除去してから `name_pinyin` を比較するため、`yin-he`、`yinhe` のどちらでも「銀河電玩城」にヒットします。
- 検索結果は通常のセッション行のスタイルをそのまま使い、反転色などで別扱いしません。選択後、その行は通常のアクティブスタイルになります。入力欄にキーワードがあるかどうかにかかわらず、セッションを選択すると検索モードを終了して入力欄を折り畳みます。ヒットがない場合は「一致するセッションはありません」と表示します。

## 情報フローの項目

`lib/session/feed.ts` で定義します：

```ts
type FeedItem =
  | { kind: "user"; content }
  | { kind: "assistant"; content; outputId; streaming; final }
  | { kind: "tool"; callId; name; agent }
  | { kind: "map"; artifacts }
  | { kind: "error"; message };
// 各項目は key、round（所属するユーザーメッセージの番号）、at を持つ
```

- `assistant.final=false` は中間返信、`final=true` はそのターンの最終返信です。`streaming=true` はテキストがまだ到達中であることを示します。
- ツール項目は状態を保存しません。`toolStatus[item.key]` の値は `running | completed | failed | cancelled` で、`ToolCallRow` は自分自身の項目だけを購読します。

### 安定した key

key はターンと、そのターン内での項目の位置から決まり、リアルタイム経路と履歴経路が同じ key を生成します：

| 項目 | key |
| --- | --- |
| ユーザーメッセージ | `r{n}:user` |
| 返信（中間または最終） | `r{n}:a{j}`（j はそのターンの何番目の返信か） |
| ツール | `r{n}:t:{call_id}` |
| 地図 | `r{n}:map` |
| エラー | `r{n}:e{j}` |

引き継ぎ時に履歴でリアルタイム情報フローを置き換えると、React は key に基づいて既存ノードを再利用するため、ユーザー吹き出しや表示済みの返信が再マウントされたりちらついたりしません。

## SSE の折り畳み規則

転送層 `lib/session/sse/runStream.ts` はエンベロープの検証、カーソルによる重複排除、有限回の再接続を担当し、`output_id` ごとに `assistant.token` を組み立てます。`hooks/useRunStream.ts` はコールバックを情報フローへの純粋関数更新に変換します：

| 入力 | 処理 |
| --- | --- |
| `onText(outputId, text)` | `applyOutputText`：`output_id` で現在のターンの返信を探し、**完全なテキスト**を書き込む。なければ `streaming` 返信を追加する。差分ではなく完全なテキストを渡すため、再生や再読み込み後も結果が一致する |
| `onOutputSealed(outputId)` | `sealOutput`：新しい `output_id` が現れ、前の区間が終了する |
| `tool.started` | ツール項目を追加し、状態を `running` にする。同時にまだ streaming 中のテキストを終了する（ツール呼び出し前の文字はすでに完全） |
| `tool.completed` / `tool.failed` | `toolStatus` だけを更新する。`running` またはまだ存在しないツールだけが変化し、再生された started や遅れて届いた completed が終態を上書きしない |
| `assistant.completed` | `reply` で対応する `output_id`（または最後の streaming 返信）のテキストを上書きし、`final` を付ける。一致しなければ追加する |
| `session.failed` | 同様にフォールバックの `reply` を処理してから、エラー項目を追加する |
| 地図関連イベント | `mapArtifactsForEvent` で計算した後、現在のターンで唯一の `map` 項目を upsert する |
| 終態 `run.state` | `finishRun`：すべての streaming を停止する。まだ実行中のツールは `failed`（キャンセル時は `cancelled`）にする |

`useSmoothText` は表示層の平滑化だけを行います。streaming 中はフレームごとに残りテキストの一部を補い、終了後は即座に全文を表示します。情報フローに保存されるのは常に実際のテキストです。

## 表示グループ

情報フロー配列自体はフラットなまま保ち、グループ化は描画層（`components/chat/ChatFeedList.tsx` の `toSegments`）だけで行います：

- **ツールグループ**：同じターンで 2 つの返信区間の間に連続するツール呼び出しを 1 グループ（`ToolGroup`）にまとめ、key は `g:` にグループ内最初のツール項目の key を付けたものにします。グループが長くなっても、引き継ぎ後も変わりません。
- **既定の展開状態**：SSE ストリームがまだ開いている（`runStore.runOpen`：`startStream` で true、終態・再接続断念・ローカルコミットで false）ターンのツールグループだけが既定で展開されます。ストリーム終了後は「n 個のツールを呼び出した」に折り畳み、失敗があれば「n 個失敗」を添えます。履歴とそれ以降の新しいターンも同様に既定で折り畳みます。
- **手動開閉を優先**：ユーザーが手動で展開/折り畳みした状態はグループ key ごとに `ChatFeedList` に記録し、セッション切り替え時にクリアします。key が安定しているため、引き継ぎや後続の新しいターンでユーザーの選択状態が変わりません。
- **地図の位置**：ターンの地図項目は常にそのターンのすべての項目の後に表示し、リアルタイム run の途中で挿入された地図がツールグループを分断しないようにします。

地図カードに描画可能な内容（`domain.arcade.results_ready` による候補店舗、または `navigation.route_ready` によるルート）が入った時点で、run の終了を待たずにカード上部へ操作不可の高徳サムネイルを表示します。ルート計画中はコンパクトな 1 行だけを表示します。サムネイルは `AgentMapCard` の `preview` バリアント（ドラッグ・ズーム無効、コントロールなし、ルートまたはマーカー付き）で、クリックすると大きな地図パネルを開きます。サムネイルはカードがビューポートに近づいたときにだけマウントする（`useInView`）ため、長いセッションでも地図インスタンスを一度に多数作成しません。

## 引き継ぎと復元

- **送信**：楽観的にユーザー項目を追加し、`awaitingAssistant=true` で入力欄をロックします。dispatch が失敗したら、送信前の情報フローのスナップショットを復元し、テキストを入力欄へ戻し、エラー項目を追加します。
- **終態**：session detail を再取得し、`feedFromDetail` で情報フローを置き換えてから入力欄を解放します。detail の読み込みに失敗した場合は、`commitRunLocally` が現在の情報フローをそのまま履歴として扱います。
- **リロード時に run がまだ実行中**：カーソルなしの購読は run 全体を先頭から再生するため、まず `withoutOpenRound` で履歴内の未完了ターンの手順を除き、その後再生で再構築して中間返信の重複を避けます。
- **`stream.reset`**：サーバーが再生できず（cursor が破棄済み、または再送件数が上限を超過）、`data.outputs` がリセット番号までに出現した各 `output_id` の完全なテキストを返します。クライアントはまず `applyOutputSnapshot` で情報フローに反映し（同じ `output_id` はその場で更新、ギャップ中に初めて出現した出力は順番に挿入）、最後の出力を `streaming` にします。続いて `runStream` の組み立てバッファをスナップショットの最後のテキストに設定し、以降の delta がその上に続きます。detail は再接続せず読み込み、ストリームはリセット番号から続行します。`mergeOpenRound` は detail にまだない出力中項目とツール状態を保持します。スナップショットがない場合（旧サーバー）は、detail を読み込んでローカルのテキストを保持する従来の動作に戻ります。
- **エラー**：実行失敗、読み込み失敗、送信失敗、再接続の枯渇はすべて `error` 項目として情報フローに入り、個別のエラーバナーは使いません。

## ツールホワイトリスト

`lib/session/sse/chatStream.ts` の `TOOL_LABEL` がホワイトリストです。ホワイトリストのツールは中国語の別名を表示し、名前の前に対応する lucide アイコン（`FeedItems.tsx` の `TOOL_ICON`）を表示します。実行中はアイコンがハイライトされパルスアニメーションが付き、終了後は静的になります。ホワイトリスト外のツール（MCP ツールなど）はそのまま一覧表示し、元の名前を出してアイコンは付けません。行末の状態アイコンには `role="img"` と中国語の `aria-label`（実行中/完了/失敗/キャンセル済み）が付きます。

新しい組み込みツールを追加するときは、`TOOL_LABEL` と `TOOL_ICON` の両方に登録します。

## UI 層の約束

- **スタイル**：Tailwind CSS v4（`@tailwindcss/vite`）+ shadcn/ui（`components.json`、コンポーネントは `src/components/ui/`）、アニメーションクラスは `tw-animate-css` から取得します。従来のモジュール分割 CSS は削除済みで、グローバルスタイルは `src/styles.css` だけに残しています。
- **テーマ**：従来のブランドカラーを踏襲し、oklch で shadcn token として記述します（`--primary` ブランドグリーン、`--accent` 薄緑の選択面、`--highlight` アンバーの強調色、`--destructive` エラー色）。背景は従来のグラデーションを保ちます。
- **フォント**：サイト全体で `--font-sans` のシステムフォントスタック（PingFang SC / Noto Sans SC / Microsoft YaHei など）を統一使用し、コードは `--font-mono` を使います。リモートフォントは読み込みません。
- **React 18 互換**：shadcn が生成するコンポーネントは React 19 向けに書かれています（`ref` を通常の prop として扱う）。React 18 では、ref を渡す必要があるコンポーネントを `forwardRef` に変える必要があり、現在は `Textarea` と `SheetOverlay` が該当します。`SheetOverlay` は Radix Portal の直接の子ノードで、`Presence` が退出トランジションの終了を判断するためにその DOM ノードを取得する必要があります。取得できないと Sheet を閉じた後もアンマウントされず、コンソールに "Function components cannot be given refs" 警告が出ることがあります。新しい shadcn コンポーネントを追加したら、この警告に注意してください。
- **レイアウト**：広い画面（≥1024px）ではサイドバーを左に固定します。狭い画面では左側の Sheet ドロワーに切り替え、トップバーの「サイドバーを開く」ボタンで開きます。チャット内容は中央寄せで最大幅 3xl、入力欄は下部に固定します（Enter 送信、Shift+Enter 改行、IME 変換中は送信しない）。入力欄の上段左側には「思考模式」（思考モード）と「联网搜索与抓取」（Web ツール）の小型ピルスイッチを左寄せで並べます（高さ 32px、アイコン + 12px ラベル、オン時 `bg-accent`、オフ時 `bg-card/90` + `text-muted-foreground`、疑似要素でタッチ領域を 48px に拡張）。入力欄内には入力エリア（または「按住说话」）、音声切り替え、送信ボタンのみを残します。地図の大表示は[Agent の地図結果を描画する](./智能体地图结果渲染.md)を参照してください。
- **テストセレクタ**：E2E は `data-testid` と `data-kind` / `data-final` / `data-streaming` / `data-status` 属性を使い、スタイルのクラス名に依存しません。補助関数は `apps/web/tests/e2e/test-support.ts` にあります。

## 本プロジェクトでの shadcn/ui の使い方

公式入口：[shadcn/ui](https://ui.shadcn.com/)、[コンポーネント一覧](https://ui.shadcn.com/docs/components)、[Vite インストールガイド](https://ui.shadcn.com/docs/installation/vite)。

本プロジェクトは shadcn/ui のローカルコンポーネントソース方式を採用しており、基本コンポーネントは `apps/web/src/components/ui/` にあり、業務コンポーネントは `@/components/ui/...` から import します。`@/` は `apps/web/src/` にマッピングされ、npm パッケージ名ではありません。`apps/web/components.json` は `new-york` スタイル、TypeScript、Lucide アイコン、CSS 変数テーマ、`rsc: false` に設定されています。現在のコンポーネントは Radix UI 体系を使っており、公式サイトを参照するときは Radix UI 版を選ぶ必要があります。以下のリンクはすべてその版を明示的に指しています。

> 一言で言うと：リポジトリに `shadcn` npm パッケージはなく、コンポーネントはコピーされたソースです。新しい依存は Tailwind（スタイル）、Radix（挙動）、Lucide（アイコン）、クラス名ユーティリティ `cn` の 4 層に分かれ、どの層を削っても対応する能力を書き直す必要があります。完全な一覧とレビュー記録は以下にあります。

### 導入済みコンポーネントと使用箇所

下表のコンポーネントファイルは `apps/web/src/components/ui/` からの相対パス、使用箇所は `apps/web/src/components/` からの相対パスです。

| コンポーネントファイル | 本プロジェクトでの使用箇所と用途 | 実装 | 公式ドキュメント |
| --- | --- | --- | --- |
| `button.tsx` | `AppSidebar`、`AppTopbar`、`chat/ChatComposer`、`arcade/ArcadeSearchPanel`、`map/MapActionBar`：新規作成、検索、送信、ページング、地図操作などのボタン | ネイティブ button、ローカル variant 表、`asChild` は Radix Slot | [Button](https://ui.shadcn.com/docs/components/radix/button) |
| `input.tsx` | `arcade/ArcadeSearchPanel`：店舗名、ページ番号などの入力 | ネイティブ input | [Input](https://ui.shadcn.com/docs/components/radix/input) |
| `textarea.tsx` | `chat/ChatComposer`：複数行チャット入力。高さ、送信、IME 挙動は業務コンポーネントが処理 | ネイティブ textarea。ローカルで `forwardRef` を使い React 18 に適合 | [Textarea](https://ui.shadcn.com/docs/components/radix/textarea) |
| `native-select.tsx` | `arcade/ArcadeSearchPanel`：省市区、ゲーム、並び順などの選択 | ネイティブ select、option、optgroup と Lucide のドロップダウンアイコン | [Native Select](https://ui.shadcn.com/docs/components/radix/native-select) |
| `checkbox.tsx` | `arcade/ArcadeSearchPanel`：店舗の絞り込み条件 | Radix Checkbox | [Checkbox](https://ui.shadcn.com/docs/components/radix/checkbox) |
| `label.tsx` | `arcade/ArcadeSearchPanel`：`htmlFor` でフォームフィールドを関連付け | Radix Label | [Label](https://ui.shadcn.com/docs/components/radix/label) |
| `card.tsx` | `arcade/ArcadeSearchPanel`、`arcade/ArcadeDetailPage`：検索と詳細のコンテナ | ネイティブ div の構造とスタイルのラッパー | [Card](https://ui.shadcn.com/docs/components/radix/card) |
| `badge.tsx` | `arcade/ArcadeSearchPanel`、`chat/FeedItems`、`map/AgentMapCard`：結果、フェーズ、地図状態のラベル | ネイティブ span、ローカル variant 表、Radix Slot 対応 | [Badge](https://ui.shadcn.com/docs/components/radix/badge) |
| `alert.tsx` | `chat/FeedItems` の `ErrorMessage`：情報フロー内のエラー表示 | alert セマンティクスを持つコンテナ、ローカル variant 表 | [Alert](https://ui.shadcn.com/docs/components/radix/alert) |
| `sheet.tsx` | `AppSidebar`：狭い画面の左ナビゲーション。`chat/MapPanel`：広い画面の右地図、狭い画面の下部地図パネル | Radix Dialog。オーバーレイ、Portal、タイトル、説明、閉じるボタンをラップ | [Sheet](https://ui.shadcn.com/docs/components/radix/sheet) |

コンポーネント名が似ていても、同名の公式コンポーネントを使っているとは限りません。`AppSidebar` はプロジェクト独自に組み合わせたサイドバーで、公式 Sidebar は導入していません。`ArcadeSearchPanel` 内の `Field` はローカルのラベルラッパーで、公式 Field は導入していません。地図の下部パネルは `Sheet side="bottom"` を使い、Drawer は導入していません。`ChatComposer`、`ChatFeedList`、`FeedItems`、`ToolGroup` とチャット情報フローのモデルはすべてプロジェクト自身の実装で、AI Elements のチャットや Prompt Input コンポーネントは導入していません。

### 依存はどこから来るか：shadcn は npm 依存ではない

shadcn/ui は「コンポーネントのソースをリポジトリへコピーする」方式で、`package.json` に `shadcn` ランタイムパッケージはありません。実際にインストールされるのは、これらのソースを支える基盤です。改造前に比べ、`package.json` には 6 個のランタイム依存と 1 個の開発依存が増えており、いずれも公式サイトの現行ドキュメントに出典があります：

| 依存 | 層 | 本プロジェクトでの役割 | 削除した場合の影響 |
| --- | --- | --- | --- |
| `tailwindcss`、`@tailwindcss/vite` | スタイルエンジン（ビルド時） | ユーティリティクラスの CSS を生成し、`vite.config.ts` のプラグインで Vite に接続 | すべての `className` が無効になる |
| `tw-animate-css` | アニメーションユーティリティ（ビルド時） | Sheet の `animate-in`、`slide-in-from-*` などの出入りアニメーションクラスを提供（Tailwind v4 では標準搭載されなくなった） | Sheet の出入りアニメーションがなくなる |
| `radix-ui` | 挙動プリミティブ（ランタイム） | Sheet（Dialog）、Checkbox、Label、および Button/Badge の `asChild`（Slot） | ネイティブ要素に切り替え、フォーカストラップ、ESC 閉じる、スクロールロックを自前実装する必要がある |
| `lucide-react` | アイコン（ランタイム） | 業務画面、ツール状態、shadcn テンプレートのアイコン。`components.json` の `iconLibrary` も Lucide | インライン SVG に戻す必要があり、コンポーネントテンプレートとも不一致になる |
| `cn` | クラス名ユーティリティ（ランタイム） | `src/lib/utils.ts` の `cn()`：条件結合 + Tailwind 衝突クラスの解消（ゼロ依存で、公式が `clsx` + `tailwind-merge` の代替として使う） | 業務コンポーネントの `className` 上書きが互いに衝突する |
| `@types/node` | 型（開発時） | `vite.config.ts` の `node:path`、`node:url` の型 | エディタの補完にだけ影響し、ビルドには影響しない |

公式の根拠：[Vite インストールガイド](https://ui.shadcn.com/docs/installation/vite)（Tailwind の 2 パッケージ、`@types/node`、`@/*` エイリアス）、[手動インストール](https://ui.shadcn.com/docs/installation/manual)（`cn`、`lucide-react`、`tw-animate-css` など。本プロジェクトはこの中の `class-variance-authority` を採用していない。後述）、コンポーネント registry（Button、Sheet などの項目が `radix-ui` を宣言）。

公式のコンポーネントソースは `cva` を使いますが、Demo/Usage の断片には出てきません。デモは `<Alert>` の呼び出し方だけを示し、Manual タブに切り替えて初めて `alert.tsx` が見えます。3 つのテンプレート（radix / base / aria）はいずれも `import { cva } from "class-variance-authority"` で始まります。例えば [aria-nova/alert.json](https://ui.shadcn.com/r/styles/aria-nova/alert.json)。本プロジェクトは依存を減らすため `cva` を残しておらず、Button/Badge/Alert はローカル variant 表に変更しています。そのためこの 3 コンポーネントは公式テンプレートと差異があり、トレードオフはレビュー記録にあります。

公式の「手動インストール」ページには `shadcn` と `cn` の 2 つのパッケージ名も出てきます。本プロジェクトは `pnpm dlx shadcn@latest` で一時的に CLI を呼び出し、`shadcn` を依存に書きません。`cn` はすでにプロジェクト依存で、トレードオフは下の依存レビュー記録にあります。

実行環境：フロントエンドは Node >= 22 が必要です（`cn` の engines 要件）。CI の `.github/workflows/ci.yml` と `apps/web/Dockerfile` はどちらも Node 22 に固定しています。ローカルの Node 20 ではインストール時にエンジン警告が出ます。

業務コンポーネントは `variant`、`size`、`className` で基本コンポーネントを設定します。共通の外観は `components/ui/` で管理し、業務状態とインタラクションは業務コンポーネント、hooks、stores に残します。色は `bg-card`、`text-primary`、`text-muted-foreground` などのテーマ token を優先し、テーマ変数は `src/styles.css` で一元管理します。

### なぜ `node_modules` が大きく見えるのか

依存項目は 7 個しか増えていないのに、インストールツリーは明らかに大きくなっています。主に次の 2 点によります：

- `radix-ui` は Radix の集約パッケージで、1 項目が 55 個の `@radix-ui/*` 推移パッケージを連れてきます。個別に `@radix-ui/react-*` をインストールすると `package.json` は 1 項目から 4 項目になり、推移パッケージ数はわずかに減るだけです。今後 `shadcn add` を実行すると再び集約パッケージが入るため、そのままにしています。
- Tailwind v4 のビルドチェーンは `lightningcss`、`jiti` などのビルド時パッケージを連れてきます。`lucide-react` のインストールサイズは約 48 MB ですが、Vite は実際に import されたアイコンだけをバンドルします。

本番成果物（`pnpm run build`）は約 392 KB の JS（gzip 130 KB）と 49 KB の CSS（gzip 9.6 KB）で、主なサイズは React、高徳 loader、チャットロジックによるもので、shadcn コンポーネントではありません。

### 依存レビュー記録

- 2026-11：未使用の `src/components/ui/separator.tsx` を削除。参照する業務コンポーネントはなく、`radix-ui` の Separator プリミティブは集約パッケージ内に残るため、`package.json` の変更は不要です。
- 2026-11：Node 20 → 22（`.github/workflows/ci.yml`、`apps/web/Dockerfile`）に変更し、公式推奨の `cn` に切り替えて `clsx` + `tailwind-merge` を置き換えました。直接依存は 2 個から 1 個に減りました。成果物の gzip は約 +2.8 KB 増えますが、直接依存が 1 つ減り、クラス名マージが速くなります。
- 2026-11：`class-variance-authority` を削除。Button/Badge/Alert はローカル variant 表に変更し、`clsx` も依存ツリーから消えました（以前は cva だけが依存していた）。成果物の gzip はさらに約 0.4 KB 減ります。代償はこの 3 コンポーネントが公式テンプレートと分岐することです。今後 `shadcn add` で cva を使うコンポーネントが入る場合は、cva を再インストールするか、同じ方式で書き換える必要があります。
- `radix-ui` は削除していません。Sheet/Checkbox/Label/Slot をネイティブ実装に置き換えると、フォーカストラップ、ESC 閉じる、スクロールロックなどの挙動を失い、メリットが割に合いません。
- `lucide-react` は削除していません。インストールサイズは大きいですが、本番バンドルは必要な分だけ tree-shake されます。インライン SVG に戻すと業務コンポーネントの保守が難しくなります。

### `"use client"` と React 18 互換

現在、`label.tsx` の先頭に `"use client"` が残っており、shadcn の [Label 上流テンプレート](https://github.com/shadcn-ui/ui/blob/main/apps/v4/registry/new-york-v4/ui/label.tsx) と一致しています。

これは [React Server Components のクライアント境界ディレクティブ](https://react.dev/reference/rsc/use-client)で、Next.js App Router など RSC をサポートする環境が認識します。本プロジェクトは React 18、Vite、`ReactDOM.createRoot` を使い、RSC ビルドチェーンを設定していないため、この行に実質的な効果はなく、削除できます。Radix や shadcn の糖衣構文ではなく、Next.js への依存を意味するものでもありません。

テンプレートを導入・更新するときは React バージョンの互換性も確認する必要があります。現在 `ChatComposer` は textarea の DOM にアクセスするため、`Textarea` は `forwardRef` で ref を転送しています。React 19 の「ref を通常の prop として扱う」書き方をそのまま適用しないでください。[React forwardRef ドキュメント](https://react.dev/reference/react/forwardRef)を参照してください。

## shadcn CLI の注意点

- 本リポジトリの `tsconfig.json` は `@/*` パスエイリアスを設定し、Vite にも対応する alias があります。
- コンポーネント registry は `cn` を宣言し、本プロジェクトにもインストール済みです。プロジェクト内のコンポーネントは `@/lib/utils` から `cn` を統一して import します（このファイルが `cn` パッケージを再エクスポート）。`shadcn add` が生成するコンポーネントが `import { cn } from "cn"` を直接使う場合はそのまま動きますが、統一のため `@/lib/utils` に変更してもかまいません。
- `shadcn add` が生成する新しいコンポーネントが `cva` を import する場合、本プロジェクトには現在インストールされていません。そのコンポーネントの variant を Button/Badge/Alert と同じローカルマッピングに変更するか、`cva` を再追加して本文を更新してください。
- コンポーネント追加後、`package.json` に無関係な依存が混入していないことを確認してください。
