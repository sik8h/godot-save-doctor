# godot-save-doctor

[English](https://github.com/sik8h/godot-save-doctor/blob/main/README.md) · [한국어](https://github.com/sik8h/godot-save-doctor/blob/main/README.ko.md) · [日本語](https://github.com/sik8h/godot-save-doctor/blob/main/README.ja.md) · [简体中文](https://github.com/sik8h/godot-save-doctor/blob/main/README.zh-CN.md) · [Español](https://github.com/sik8h/godot-save-doctor/blob/main/README.es.md)

Godot のセーブファイルをオフラインで検査する CLI です。スキーマに
対するチェック、ルールベースのマイグレーションのプレビュー、複数の
セーブ／バックアップファイルがある場合の復旧候補の順位付け、
スロットごとの概要 `report`、2 つのセーブファイルのキーパス比較を
行います。CI、カスタマーサポート、ゲームを実行せずにプレイヤーのセーブ
ファイルを調べる用途を想定しています。

本ツールは非公式であり、Godot プロジェクトとの提携や承認はありません。

## 行わないこと

- **自動復旧・自動修復はしません。** `triage` は候補の順位とその
  根拠を示すだけです。どのファイルを復元するかは人間の判断です。
- **元のファイルを変更しません。** `check`、`triage`、`report`、`diff` は
  読み取り専用です。`migrate` はデフォルトでプレビューのみを表示し、
  `--output` で指定した新しいファイルにだけ書き込みます。元のパスへの
  書き込みは `--force` を付けても拒否されます。
- **セーブの値を表示しません。** レポートにはファイルパス、チェック
  コード、行番号、キーパスのみが含まれます。プレイヤーデータを漏らさず
  レポートを共有できます。（マイグレーションのプレビューでは、自分の
  ルールファイルにある値は表示される場合がありますが、セーブファイル
  の値は表示されません。唯一の例外は、設定ファイルでは有効化
  できない `diff --show-values` です。）プレーンテキスト出力では
  パス、キー名、メッセージ中の制御文字をエスケープするので、細工された
  キーがターミナルを塗り替えたりレポート行を偽造したりできません。
- **バイナリ形式はほぼ未対応です。** テキスト形式の JSON、ConfigFile
  （`.cfg`）、テキストリソース（`.tres`）を読みます。唯一の例外は
  Godot 4 の `FileAccess.store_var` フレームで、明示的に指定した
  ファイルに対して `check --input-format store-var` でのみ構造を
  読みます（自動判定・ディレクトリスキャンなし）。`.res` のような
  他のバイナリファイルはクラッシュせず未対応として報告されます。
  明示的に指定した `.res` ファイル（バックアップ接尾辞を含む）は
  制限付きのヘッダー診断のみを受けます。コンテナ
  （`RSRC`/`RSCC`）、エンジンとバイナリ形式のバージョン、
  ルート型、または `RSCC` 圧縮ラッパーのサイズ計算を確認しますが、
  本体は解析も展開もされず、ファイルは未対応（`GSD006`）のままで、
  ディレクトリスキャンは `.res` を飛ばし、`--input-format res`
  はありません。ヘッダーが壊れていれば `GSD040`（エラー）、
  既知の範囲を超えていれば `GSD041`（警告）が追加されます。
  ヘッダーの UID とパスは表示されません。
  `.tres` は `format=2`（Godot 3.x、整数リソース id）と
  `format=3`（Godot 4.x、文字列 id）の両方に対応し、id 形式が
  混在すると `GSD039`（警告）として報告されます。

## 要件

- Python 3.9 以上
- サードパーティ依存なし（Python 標準ライブラリのみ）

## インストールと実行

リポジトリをクローンして直接実行します。

```bash
python3 godot_save_doctor.py check save.json
```

またはインストールしてコンソールコマンドを使います。

```bash
pip install .
godot-save-doctor check save.json
```

## 使い方

```text
godot-save-doctor check <path...> [options]
godot-save-doctor migrate <file> [--rules FILE] [--to-version N] [--schema FILE] [--output FILE] [--force] [--input-format auto|json|config|tres] [--format text|json] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE]
godot-save-doctor migrate-batch <path...> [--rules FILE] [--to-version N] [--schema FILE] [--expect-versions N,N,...] [--determinism-check] [--input-format auto|json|config|tres] [--format text|json] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N]
godot-save-doctor triage <path...> [--schema FILE] [--input-format auto|json|config|tres] [--format text|json|html] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N] [--top N]
godot-save-doctor report <path...> [--schema FILE] [--input-format auto|json|config|tres] [--format text|json|html] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N]
godot-save-doctor cloud-check <local> <cloud> [--schema FILE] [--input-format auto|json|config|tres] [--format text|json|html] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N]
godot-save-doctor diff <old> <new> [--format text|json] [--show-values] [--ignore PATH] [--max-changes N] [--stat] [--exit-zero] [--input-format auto|json|config|tres] [--input-format-old auto|json|config|tres] [--input-format-new auto|json|config|tres] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--strict-number-types] [--array-mode index|sequence] [--config FILE]
godot-save-doctor init-schema [path] [--from FILE ...] [--input-format auto|json|config|tres] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--version-field PATH | --no-version] [--infer-enums] [--unknown-keys warn|error|ignore]
godot-save-doctor init-rules [path] [--from-diff OLD NEW ...] [--input-format auto|json|config|tres] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--version-field PATH | --no-version] [--copy-values]
godot-save-doctor init-config [path]
godot-save-doctor completion bash|zsh|fish
godot-save-doctor --version
godot-save-doctor --help
```

### `check`

1 つ以上のセーブファイルの破損を検査し、`--schema` 指定時はスキーマ
違反も検査します。

| オプション | 意味 |
| --- | --- |
| `--schema FILE` | スキーマ JSON ファイルに対して検証（後述） |
| `--input-format auto\|json\|config\|tres\|store-var` | 入力形式。デフォルトの `auto` はバックアップ接尾辞（`.bak`、`.old`、`.tmp`、`.corrupt.bak`）を取り除いた内側の拡張子で判定するため、`save.json.bak` は JSON として読まれる. `store-var`（`check` 専用）は明示的に指定したファイルの Godot 4 `FileAccess.store_var` フレームを読み、自動判定もディレクトリ検索もしません |
| `--format text\|json\|github\|sarif\|html` | 出力形式（デフォルト `text`）。`github` は CI 向けに GitHub Actions の注釈（`::error file=...,line=...,title=GSD...::...`）を finding ごとに 1 行出力。`sarif` はコードスキャン用に純粋な SARIF 2.1.0 JSON レポート（ruleId = GSD コード、要約は `runs[0].properties.summary`）を出力。`html` は単一ファイルの HTML レポート（下記参照）を出力。セーブ値は含まれない |
| `--fail-on error\|warning\|never` | 終了コード 1 になる最低の重大度（デフォルト `error`） |
| `--max-file-mb N` | `N` MB より大きいファイルを報告（デフォルト `16`。上限超過は警告してパースを続け、64MB 超過はエラーでパースしない） |
| `--project-root DIR` | `.tres` の `ext_resource` に書かれた `res://` パスが `DIR` 配下に存在するか確認 |
| `--checksum auto\|off` | チェックサムサイドカー（`<file>.sha256` / `<file>.md5`）があれば検証（デフォルト `auto`）。`migrate`・`triage`・`report`・`diff`・`init-schema`・`init-rules` にもあります |
| `--config FILE` | 設定 JSON ファイルから設定を読む（下記参照。`migrate`・`triage`・`report`・`diff` でも可） |
| `--baseline FILE` | ベースライン `FILE` に記録された既知の指摘を抑制（`check` 専用、下記参照） |
| `--write-baseline FILE` | 現在の指摘をベースライン `FILE` に記録（有効＋抑制済み、終了コードは有効な指摘基準のまま、ベースラインではない既存ファイルは `--force` なしでは拒否） |
| `--force` | `--write-baseline` がこのツールのベースラインではない既存ファイルを上書きすることを許可（入力ファイルは常に拒否） |
| `--exclude GLOB` | ディレクトリスキャン時に `GLOB` に一致する発見パスを除外（繰り返し可、`triage`・`report` にもあります。下記ディレクトリスキャン参照） |
| `--include-hidden` | ディレクトリスキャン時に隠しファイル／ディレクトリを含める（`triage`・`report` にもあります） |
| `--max-files N` | 処理するセーブファイルの最大数（デフォルト `check` 10000、`triage` 1000, `report` 100。超過は使用法エラー） |
| `--max-total-mb N` | ディレクトリで発見したファイル合計の最大サイズ MB（デフォルト `512`） |
| `--watch` | 継続チェック: 入力（ファイル／ディレクトリ、スキーマ／ベースラインファイルを含む）をポーリングし、変更のたびに再実行します。変更がポーリング間隔1回分安定してから再チェックするので、書きかけのセーブは報告されず、入力が削除されても報告して監視を続けます。Ctrl-Cで終了コード0。コマンドライン専用（設定ファイル不可）、`--write-baseline` や `--format sarif`/`html` とは併用できません |
| `--watch-interval SECONDS` | `--watch` のポーリング間隔（秒、デフォルト `1`） |
| `--watch-max-runs N` | 初回を含め `N` 回実行したら `--watch` を終了（デフォルト `0`: Ctrl-Cまで、終了コードは最後の実行のもの） |

### `migrate`

ルールベースのマイグレーションをプレビューします。`--output` が
なければ何も書き込まず、変更一覧（操作とキーパス）だけを表示します。
`--output FILE` を指定すると結果をその新しいファイルに書き込みます。
出力パスは元ファイルと異なる必要があり（同じ場合は `--force` でも
拒否）、既存の出力ファイルは `--force` なしでは拒否されます。セーブの
バージョンがルールの `from_version` と異なる場合は警告し、何も
書き込まずに終了コード 1 で終了します。

シリアライズ方式：JSON と ConfigFile は全体を書き直し、`.tres` は
`[resource]` セクションのプロパティ行だけを置き換えて、他の行は原文の
まま保持します。

マイグレーションチェーン：ルールファイルには代わりに
`{"version_path": "version", "steps": [{"from": 1, "to": 2,
"operations": [...]}, {"from": 2, "to": 3, "operations": [...]}]}`
形式を使えます。セーブのバージョンが開始ステップを決め、ステップは
メモリ上で順に適用され、最終結果だけが `--output` に書かれます。
`--to-version N` はバージョン `N` で止まります（デフォルト：到達可能な
最新バージョン。すでに目標バージョンに達していれば何もせず成功）。ギャップ、分岐（同じ
バージョンから始まるステップが2つ）、ダウングレードステップ、セーブ
バージョンより低い `--to-version` は使用法エラー（終了コード 2）で、
バージョンフィールドがないか数値でない場合は終了コード 1 で中止します。
プレビューはステップごとの要約（適用/スキップ件数）を表示し、セーブの
値は表示しません。JSON には `chain` オブジェクトが追加されます。
`--schema FILE` は書き込み前にマイグレーション結果を検証し、スキーマ
エラーがあれば書き込みません。既存の単一ステップのルールファイルは
そのまま動作します。

### `migrate-batch`

同じマイグレーションを多数のセーブファイルに対して一度に
プレビューします。ファイル一覧とディレクトリ（再帰スキャン、
`--max-files` の既定値は 1000）を混在でき、`--output` オプションが
ないため何も書き込みません。ファイルごとに形式、移行前後の
バージョン、適用/スキップした操作数、検出項目を報告します。
パース失敗、ルールが扱わないバージョン、操作失敗、スキーマ
エラーはそのファイルだけを失敗とし、残りは続行します。
`--rules`、`--to-version`、`--schema` は `migrate` と同じで、
`--config`（共通キー、`rules`、`schema`、`to_version`、
ディレクトリスキャンキー）とチェックサムサイドカー（表示のみ、
ブロックなし）も同じです。全ファイルが正常な場合のみ終了コード
0、1つでも失敗すれば 1、プレビュー前の用法エラーは 2 です。
新しいマイグレーションチェーンを配布前にプレイヤーのセーブ
フォルダ全体で確認するために使ってください。

CI のリリースフィクスチャゲートとして使う場合は
`--expect-versions 1,2,3`（列挙した各バージョンのフィクスチャが
最低1つなければ終了コード1で失敗し、存在・不足・想定外の
バージョンとバージョン別件数を報告）、`--determinism-check`
（全ファイルを読み直して2回プレビューし、結果が異なれば失敗。
比較用フィンガープリントは内部用で出力しない）、`--schema`
（ファイルごとの `schema_status` と合格・不合格・未検査の件数）を
追加します。JSON レポートでは同じ内容が `summary.gate` に入り、
テキスト出力は `gate: PASS` または `gate: FAIL` で終わります。
設定キーは `expect_versions`（数値のリスト）と
`determinism_check`（true/false）です。

### `triage`

複数の候補ファイル（例：`save.json`、`save.json.bak`、オートセーブ）を
復旧候補として順位付けします。各候補にスコア、判定（`viable`、
`questionable`、`unusable`）、その根拠が表示されます。何も変更・復元
せず、順位は人間やサポート用スクリプトへの助言です。`viable` な候補が
なければ終了コードは 1 です。

スコアは決定的に計算されます。

| シグナル | 点数 |
| --- | --- |
| パース成功 | 40 |
| スキーマ合格（`--schema` 使用時）。スキーマがない場合は構造の完全性で代替し、その旨をレポートに明記 | 25 |
| 空でなく、サイズが妥当 | 15 |
| 新しさ（候補同士の相対順位。新しいファイルほど高い） | 10 |
| 一時ファイル（`.tmp`）の名前でない。`.bak` のようなバックアップ名は減点なし | 10 |

同点の場合は新しいファイルが優先されます。判定：`viable` はパース
成功・エラー 0 件・70 点以上、`questionable` はパース成功・40 点
以上、それ以外は `unusable` です。

### `report`

フォルダ（または指定ファイル）の全セーブスロットを一覧表示します。
スロットごとの状態（パース可否、エラー／警告数、セーブバージョン、
サイズ、更新時刻、チェックサム状態、`--schema` 使用時のスキーマ
合否、triage スコアと判定）、推奨スロット（`triage` の順位を
再利用）、スロット同士の変更キーパス総数の行列（`diff` 比較を
再利用、件数のみ — ペアごとの追加／削除／変更／型変更の件数は
JSON の `pairs` にあり、パースできないスロットは `-`／`null`）を
出力します。セーブ値は表示せず、バージョン番号はメタデータとして
表示します。何も変更・復元しません。終了コードは `triage` と同じで、
`viable` なスロットがなければ 1 です。全ペアを比較するため、
`report` の `--max-files` のデフォルトは `100` です。オプションは
`triage` と同じです: `--schema`、`--format text|json|html`、
ディレクトリスキャンのオプション、`--config`（キー: 共通キー、
`schema`、ディレクトリスキャンキー）。

### `cloud-check`

Steam Cloud のようにどちらのコピーを残すか問われるローカル対クラウドの
セーブ競合を、何も同期せずに診断します。

```bash
godot-save-doctor cloud-check saves-local/ saves-cloud-download/ --schema schema.json
```

両引数はどちらもフォルダか、どちらも単一ファイルです。混在・同一・
入れ子のフォルダは使用法エラー（終了コード 2）です。フォルダ内容は
相対パスで対にし、バイナリセーブ・スクリーンショット・チェックサム
サイドカーを含む**すべての**ファイルを一覧化します（隠し項目と
ルート下の `.godot`/`.git`/`.hg`/`.svn` はディレクトリスキャンと
同様にスキップし、`--exclude`、`--include-hidden`、
`--max-files`（既定 1000 組）、`--max-total-mb` が適用され、
フォルダ内のスキーマ/設定ファイルは除外されます）。シンボリック
リンクは記録のみで辿りません。

組ごとに存在状態（`identical`、`differs`、`local_only`、
`cloud_only`）、サイズ、更新時刻、内容ハッシュの一致（ダイジェストは
内部比較のみで表示しません）、パース状態、`--schema` 時のスキーマ
合否、セーブバージョン、チェックサム状態、エラー/警告数を示します。
未対応ファイルはハッシュ比較のみでパースしません。両側がパース
できる場合は変更キーパス数（ローカル -> クラウド）を含み、各側を
残すと何が上書きされるか警告します。片側のみ・パース不可なら
ファイル全体の喪失、それ以外は反対側にのみあるキーパス数と異なる
キーパス数です。セーブ値は表示しません。

組ごとに理由付きで `safer_side` 判定（`local`、`cloud`、`either`、
`unclear`）を出し、すべての競合が同じ側に傾けば全体判定も出します。
これは判定ではなく根拠です。エラーなくパースできる側（スキーマ/
チェックサム含む）が新しい破損コピーに勝ちますが、高いバージョンと
新しい更新時刻が食い違う場合や、片側にのみあるファイル（意図的に
削除された可能性）は `unclear` と報告します。更新時刻は機器間の
時計差でずれることがあります。大文字小文字のみ異なるパスは、
区別しないファイルシステムで衝突するため表示します。同期・
アップロード・ダウンロード・削除・変更はしません。すべての組が
同一で両側にエラーがない場合のみ終了コード 0（同一の破損コピーも
1）、差異・片側ファイル・エラーがあれば 1 です。オプションは
`--format text|json|html` と `--config` を含め `report` と同じです。

### `diff`

2 つのセーブファイルをキーパスで比較します。たとえばバックアップと
現在のセーブを比較できます。

```bash
godot-save-doctor diff save.json.bak save.json
```

比較は意味単位です。空白、コメント、キーの順序、数値の表記は差分に
なりません。変更は `added`、`removed`、`changed`、`type_changed`
の 4 種類で、キーパス（`player.hp`、`inventory[2]`）に報告されます。
追加・削除されたサブツリーはルート 1 件に折りたたまれ、コンテナの
サイズも表示されます。配列はデフォルトのインデックス方式
（`--array-mode index`）で比較するため、途中への挿入では後続の
項目がずれます。`--array-mode sequence` では等しい要素がその場で
整列し、挿入・削除は `added`/`removed` 1 件として報告されます。
置換ブロックは要素を順にペアにして再帰比較するため、変更された
オブジェクトは変わった葉がそのまま報告されます。パスは追加・変更
では新しいインデックス、削除では古いインデックスを使います。
非常に大きい配列（どちらかが 100,000 要素超、旧×新のサイズ積が
1,000,000 超、または sequence 演算予算の合計 4,000,000 超）は
その配列だけインデックス比較にフォールバックし、注記で知らせ
ます（テキストの `note:` 行、JSON の `notes` と
`summary.sequence_fallbacks`）。黙って切り替えません。整列に使う
要素 fingerprint は内部専用で表示しません。`true` と `1` は
型変更で、`1` と
`1.0` は `--strict-number-types` を付けない限り差分ではありません。
ConfigFile のセクションは JSON オブジェクトと対応し
（`[player] hp=80` は `player.hp`）、`.tres` のプロパティは
`resource.` 接頭辞を保ち、`Vector2(12, 34)` のような Variant 値は
引数ごとに比較されます（`player.position[1]`）。`.tres` の
`[ext_resource]` と `[sub_resource]` セクションも
`ext_resource.<id>.<属性>`、`sub_resource.<id>.<属性>` として
比較されます（`type` や `path` などのヘッダー属性と、セクションの
プロパティ行を含みます。`id` 自体がパス区間になり、`id` のない
セクション（`GSD032` 警告）は `"#0"` のような位置キーで比較
されます）。これは diff 専用のビューで、check のスキーマ、
スキーマ推論、migrate は `resource.` のみのモデルを保ちます。
Godot が再保存時にリソース id を振り直すことがあるため、内容が
同じでもセクションの `removed` 1 件と `added` 1 件（および
`resource.script[0]` のような参照引数の変更）が表示される場合が
あります。そのノイズが不要な場合は `--ignore ext_resource
--ignore sub_resource` で除外し（参照プロパティも
`--ignore resource.script` のように併せて）、属性ごとに絞る場合は
`--ignore 'ext_resource.*.path'` のように指定します。

**デフォルトでは値を表示しません。** パス、変更の種類、型（と
コンテナサイズ）だけを表示するので、他のレポートと同様に共有
できます。`--show-values` を明示した場合のみ旧値／新値が含まれ
（テキストでは値ごとに 200 文字で切り詰め、JSON では全体を含み、
Variant と非有限数は `{"$variant": ...}` / `{"$number": ...}` に
エンコード）、設定ファイルでは有効化できません。キー名自体は他の
レポートと同様に表示されます。

オプション: `--format text|json`（デフォルト `text`）、
`--ignore PATH`（繰り返し可能。そのパスとサブツリーを除外、`*` は
1 区間に一致 — タイムスタンプやプレイ時間用。除外数は常に報告）、
`--max-changes N`（表示上限、デフォルト `1000`、`0` で全表示。
要約は常に全体の件数）、`--stat`（要約行のみ）、`--exit-zero`
（差分があっても終了コード 0）、両方共通の `--input-format` または
片側ごとの `--input-format-old` / `--input-format-new`、
`--array-mode index|sequence`（デフォルト `index`）、そして共通の
`--max-file-mb`、`--project-root`、`--checksum`、`--config`。
ディレクトリは受け付けません（終了コード 2）。どちらかがパースに
失敗すると、両方の指摘を `comparable: false` で報告し終了コードは
1 です（`--exit-zero` でも同様）。警告とチェックサム不一致は表示
のみで比較を止めません。名前変更の推論は行わないため、名前が
変わったキーは削除 1 件と追加 1 件として現れます。

### ディレクトリスキャン

`check`、`triage`、`report` は位置引数にディレクトリを指定すると再帰的に
スキャンします。ファイルとディレクトリを混在でき、`--recursive`
フラグはありません。`migrate` は単一ファイル専用のままです。
発見対象は `.json`、`.cfg`、`.tres` とバックアップ接尾辞形式
（`save.json.bak`、`save.json.corrupt.bak`）で、大文字小文字は
区別しません。スキャンで見つかったチェックサムサイドカーと未対応
ファイルは静かに除外されます（明示した未対応ファイルは従来どおり
`GSD006` を報告）。`--input-format` を強制すると発見候補もその
形式に絞られます。スキャン対象ディレクトリ内のスキーマ・設定・
ベースラインファイルは自動除外されます。隠し項目、ルート配下の
`.godot`/`.git`/`.hg`/`.svn`、ルート配下のシンボリックリンク、
通常ファイルでない項目はデフォルトで除外され、`--include-hidden`
で隠し項目を含め、隠し／`.godot` ルートを明示すればそのまま
スキャンします。`--exclude GLOB`（繰り返し可）は発見パスを
剪定します。スラッシュのないパターンは全階層のベース名と、
スラッシュのあるパターンはスキャン対象ディレクトリからの相対
パスと比較します（例: `cache/**`）。否定パターンは未対応です。
発見順序は決定的で、重なる入力の重複は除去され、上限超過時は
切り捨てずパース前に中止します: `--max-files`（デフォルト
`check` 10000、`triage` 1000, `report` 100）、`--max-total-mb`（デフォルト
`512`、発見ファイルのみ合算）。候補のないディレクトリ、読めない
サブディレクトリ、64 階層を超えるネスト、ディレクトリ循環は
部分報告なしの使用法エラー（終了コード 2）です。JSON 要約には
`directories_scanned`、`discovered_files`、`skipped_symlinks`
が追加されます。

`triage` の `--top N` は表示候補数だけを制限します（ディレクトリ
スキャン時のデフォルト `50`、明示ファイルのみなら無制限、
`--top 0` で全表示）。推奨と終了コードは常に全候補で判定し、
JSON 要約に `candidates_total`、`candidates_shown`、
`candidates_omitted` を報告します。種類の異なるセーブが同じ
フォルダにあると一緒に順位付けされるため、`--schema` と
`--exclude` で候補を絞ってください。新しさも全候補基準で
計算されます。

### チェックサムサイドカー

セーブの横にチェックサムサイドカー（ファイル名全体に `.sha256` か
`.md5` を付けたもの。例: `save.json.sha256`）があれば、`check`・
`migrate`・`triage`・`report`・`diff` が自動で検証します
（`--checksum off` で無効化）。`init-schema` と `init-rules` も
サンプルのサイドカーを検証し、チェックサム不一致のサンプルは
`--checksum off` がなければ拒否します。
coreutils 形式（`<hex>  save.json`）と hex のみの形式の両方を受け付け、
ハッシュはディスク上のバイト列そのままで計算します。サイドカーが
なくても指摘にはならず、拡張子を置き換えた `save.sha256` のような
名前は無視され、バックアップは専用サイドカー
（`save.json.bak.sha256`）でのみ検証されます。不一致はエラー
（`GSD035`）です。セーブが壊れている場合も、クラウド同期などで
サイドカーだけが古い場合もあります。チェックサムは完全性の確認で
あって真正性の証明ではありません。セーブを書き換える側は
サイドカーも書き換えられます。ダイジェスト値は表示しません。
`triage` のスコア表は変わりませんが、不一致だと `viable` 判定が
止まり、同点では一致 > サイドカーなし > 形式エラー > 不一致の順に
優先されます。`migrate` はチェックサムの指摘を表示するだけで、
出力ファイルのサイドカーを作成・更新しません。

### ベースライン抑制

CI フィクスチャとレガシーセーブ向けに、`check` は既知の指摘を
ベースラインファイルに記録し、以降はそれだけを抑制して新規の指摘
だけを失敗にできます。

```bash
godot-save-doctor check save.json --schema schema.json --write-baseline baseline.json || true
godot-save-doctor check save.json --schema schema.json --baseline baseline.json
```

抑制キーは（正規化パス、コード、key）のマルチセットです。セーブ
内容は頻繁に変わるため行番号とメッセージは除き、項目1つが指摘1つ
だけを抑制します。作業フォルダ配下のパスは相対パスで保存されます。
指摘の深刻度が記録より上がると（例：スキーマ方針が警告からエラーへ
強化）抑制されず再登場します。何にも一致しない項目は `GSD038`
（info）1件で報告され、`--baseline baseline.json
--write-baseline baseline.json` で再生成すると除去されます。抑制数は
常に表示されます。text/github の要約、JSON の `summary.suppressed`
とファイル別 `suppressed` 配列、HTML の折りたたみセクション
（印刷時は展開）、SARIF の `suppressions`（`external`/`accepted`）に
現れます。`--write-baseline` は原子的書き込みで、入力セーブや
スキーマファイルの上書きを拒否し、終了コードは有効な指摘基準の
ままです（CI 生成時に `|| true` を付ける理由）。ベースラインには
パス・コード・key・深刻度だけが入り、セーブ値・メッセージ・digest は
入りません。

警告：ベースラインは記録した指摘を隠します。CI フィクスチャと既知の
レガシー問題にだけ使ってください。実際のプレイヤーセーブに適用すると
本物の破損、特にサイドカーが古いだけとは限らないチェックサム不一致
（`GSD035`）まで隠す恐れがあります。`triage` と `migrate` に
ベースラインはないため、triage の判定は影響を受けません。

### HTML レポート

`check --format html`、`triage --format html`、
`report --format html` は、自己完結した
HTML レポートを 1 つ標準出力へ出力します。保存する場合は
リダイレクトしてください。

```bash
godot-save-doctor check save.json save.json.bak --format html > report.html
godot-save-doctor triage save.json save.json.bak --format html > report.html
godot-save-doctor report saves/ --format html > report.html
```

レポートには JavaScript も外部リソースもありません（インライン
CSS のみ、`default-src 'none'` の Content-Security-Policy 付き）。
システムのライト/ダーク設定に従い、狭い画面でも横スクロール
なしで収まり、印刷にも適しています。セーブ値とチェックサムの
ダイジェストは決して含まれません。ファイルパスはコマンドラインで
指定したとおりに表示されるため、共有する前に確認してください。
`migrate` は `html` 形式を拒否し（終了コード 2）、`diff` には
`html` の選択肢自体がないため（`text` と `json` のみ）、指定すると
使用法エラーになります（終了コード 2）。

### 設定ファイル

`check`、`migrate`、`triage`、`report`、`diff` は `--config FILE` で設定 JSON
オブジェクトを読みます。コマンドラインオプションが設定値より優先
されます。設定内の相対パスは作業フォルダではなく設定ファイルの
フォルダ基準で解決します。未知のキー、コマンドに合わないキー、
型エラーは使用法エラー（終了コード 2）です。書き込み動作
（`--output`、`--force`、`--write-baseline`）、`diff` の
`--show-values`、`check --watch` オプションはコマンドライン専用で、設定ファイルでは指定
できません。

キー: 共通 `input_format`、`format`、`checksum`、`max_file_mb`、
`project_root`。`check` は `schema`、`fail_on`、`baseline` を追加、
`triage` と `report` は `schema` を追加、`migrate` は `rules`・`schema`・`to_version` を追加（設定に
あれば `--rules` は省略可）、`diff` は `input_format_old`、
`input_format_new`、`ignore`（パスのリスト）、`max_changes`、
`stat`、`exit_zero`、`strict_number_types`、`array_mode` を追加します。値は
対応オプションと同じ選択肢です。
`init-config` は共通キーのテンプレートを出力するか、既存ファイル
を上書きせずにパスへ書きます。

ディレクトリスキャンキー（`check`・`triage`・`report`）: `exclude`
（グロブ文字列のリスト。CLI の `--exclude` が設定リストを置換）、
`include_hidden`（真偽値）、`max_files`（正の整数）、
`max_total_mb`（正の数）。`triage` には `top`（0 以上の整数）が
追加されます。

### `init-schema` と `init-rules`, `init-config`

スキーマまたはマイグレーションルールのテンプレートを標準出力に表示
するか、指定したパスに書き込みます。既存ファイルは上書きしません。

`--from FILE` を繰り返し指定すると、`init-schema` は 1 形式の正常な
サンプルセーブからスキーマの草案を推論します（最大 100 件、合計
64 MB、ディレクトリ不可）。推論は構造のみです：ルートとフィールドの
型、すべてのサンプルにあるフィールドの `required`、トップレベルの
`known_keys`、`unknown_keys`（既定 `warn`）、そして既知の候補
（`version`、`save_version`、`meta.version`、`resource.version`
など）がすべてのサンプルにちょうど 1 つある場合のバージョンフィールド
です。`--version-field` で明示するか `--no-version` で無効化できます。
範囲・長さ・パターンは推論せず、enum は明示的な opt-in である
`--infer-enums` を指定したときだけ推論するため、既定では観測した
セーブ値はコピーされません（バージョン値自体を除く）。
`--infer-enums` はサンプルが 3 件以上のときだけ働き、異なる短い
識別子らしい文字列値（英字で始まり英数字・`_`・`-`、最大 32 文字）
が 2〜8 個の文字列フィールドにだけ `enum` を作ります。パスの最後の
要素が本人・秘密系（`name`、`id`、`token`、`secret`、`password`、
`email`、`path`、`url`、`locale`、`language`、`player`、`user`、
`account` および `player_name`、`userId` のような形）なら常に
除外され、数値・boolean の enum は作りません。enum を推論した
場合は、観測値をスキーマにコピーしたフィールド数を標準エラーに
警告します（値自体は出しません）。共有前に見直してください。配列要素は、観測された全要素の構造が一貫している場合にのみ推論された `items` スペックを持ちます（要素の型が混在する場合はなし）。オブジェクト要素は相対パスの `fields` を推論し、`required` は全要素に存在することを意味します。動的キーオブジェクト
（子が 64 個超、または識別子らしいキーが大半）は親フィールドに
畳まれ、キーはコピーされませんが、観測された全マップ値の構造が
一貫していれば推論された `values` スペックを持ちます（値の型が
混在する場合はなし）。ドットを含むキーはドットパスで表せないため
スキップされます。
Variant 値は `variant` 型と推論され、すべてのサンプルで同じ
コンストラクタなら名前まで固定し（例: `"variant": "Vector2"`）、
コンストラクタが異なれば名前なしにします。一部のサンプルだけ
Variant で他は通常の値のフィールドは `any` に広がります。
エラーや警告のあるサンプル
（チェックサム不一致を含む、`--checksum off` を除く）と形式の混在は
終了コード 2 で拒否され、推論スキーマは書き込み前にすべての
サンプルで自己検証されます。出力先は既存ファイルやサンプルの
いずれでもあってはなりません。結果は草案として扱い、`required` を
見直してゲームルールに基づく範囲を追加してください
（サンプルが 1 件だとすべて required になります）。

`--from-diff OLD NEW`（同じバージョン段階のペアを繰り返し指定可能）
を使うと、`init-rules` は正常な旧／新セーブのペアから
マイグレーションルールの草案を推論します。構造の変更だけが操作に
なります。`rename` は厳しい基準（同じ親と型カテゴリ、値が等しく
一意な対応の単一ペア、またはすべてのペアで同じ削除／追加の対応）
を満たす場合だけ作られ、追加された葉は確認時に埋める null の
プレースホルダーを持つ `set_default` になり（観測値は明示的な
`--copy-values` を指定したときだけコピーされ、件数が警告されます）、
削除されたパスは `remove`、型の変更は旧値を変換した結果が新値と
一致する場合だけ `coerce` になります。同じ型の変更はプレイデータ
として無視し、`set` と `clamp` は推論しません。配列インデックス
配下の変更、ドットを含むキー、`.tres` の ext/sub リソース
セクションの変更は除外して標準エラーに件数を知らせ、採用しなかった
rename/coerce 候補も知らせます。バージョン段階はスキーマ推論と
同じ方法で検出し（`--version-field` / `--no-version` で調整）、
逆転したバージョン・段階の混在・汚れたサンプル・形式の混在は
終了コード 2 で拒否します。結果はすべての旧セーブで自己検証され、
`"draft": true` と表示されます。`migrate` は草案ルールを終了
コード 2 で拒否するため（回避フラグはありません）、すべての操作を
確認し、プレースホルダーを埋めてから draft フィールドを削除して
ください。自動マイグレーションではなく確認用の草案です。

### `completion`

`bash`、`zsh`、`fish` 向けのシェル補完スクリプトを表示します。例:
`godot-save-doctor completion bash`。bash では bash-completion が読み込む
場所に保存するか、直接読み込んでください。zsh では `compinit` の実行前に
`fpath` 上のディレクトリに `_godot-save-doctor` として保存するか、
`compinit` の後に直接読み込んでください。fish では
`~/.config/fish/completions/godot-save-doctor.fish` として保存してください。
bash と zsh では選択肢オプションの等号形式（例: `--format=json`）も補完
され、数値・パターンオプションの値の位置ではファイル名を提案しません。

### 終了コード

| コード | 意味 |
| --- | --- |
| 0 | `--fail-on` の重大度以上の指摘なし（`triage`・`report` では `viable` な候補／スロットが 1 つ以上、`diff` では差分なし、または `--exit-zero` 指定時の差分あり、`check --watch` では Ctrl-C で停止） |
| 1 | `--fail-on` の重大度以上の指摘あり。`triage`・`report` では `viable` な候補／スロットなし、`migrate` ではバージョン不一致、マイグレーション操作の失敗（`GSD027`）、または書き込み前のスキーマ検証による中止、`diff` では差分あり、またはパース失敗 |
| 2 | 使用法または入出力エラー（入力ファイルが存在しない場合を含む） |

## チェック内容

Godot 4.4+ の `JSON.from_native()` で書かれた JSON セーブは、ドキュメントのルートが `{"type": ..., "args": [...]}` ラッパーのときに認識されます。Dictionary/Array ラッパーはオブジェクト/配列になり、Variant ラッパー（例: `Vector2`）は引数の数と型を検証され、スキーマの `variant` チェックと `diff` に Variant 値として参加します。`s:` 接頭辞の文字列は接頭辞が外れ、文字列でない辞書キーはコンストラクタ表記で現れます。不正なラッパーは `GSD042` エラーで、オブジェクトは決してインスタンス化されません。`type`/`args` フィールドがあるだけの通常の JSON は書き換えられず、`migrate --output` はラッパー形式に再エンコードします。

Godot 4 の `FileAccess.store_var` セーブは
`check --input-format store-var` で構造をチェックします。長さ
プレフィックス付きの各フレームの Variant パケットをデコードし
（Dictionary/Array はオブジェクト/配列、数学・packed 値はスキーマ
チェック用の Variant 値、複数フレームはリスト）、宣言された
長さと個数が実際のバイトと合うか確認し、ネストは 100 段までに
制限し、セーブ値は表示しません（文字列でない辞書キーは型のみの
プレースホルダー）。壊れたフレームやパケットは `GSD043` エラーです。
Object/Callable/Signal/RID の内容は `GSD044`（警告）として報告
します。オブジェクトはインスタンス化せず、識別子・クラス名・
スクリプトパスは読まずに破棄します。Godot 3 のパケット、
`store_var` の長さプレフィックスがない `var_to_bytes` パケット、
暗号化・圧縮ラッパーは読みません。他のコマンドはまだ
`store-var` を受け付けません。

指摘にはチェックコード（`GSD001`〜`GSD044`、下表。0.5.1 のため表は
変わる場合がある）と重大度（`error`、`warning`、`info`）が付きます。
カテゴリは次のとおりです。

- 空ファイル、バイナリ内容／NUL バイト、不正な UTF-8、UTF-8 BOM、
  `--max-file-mb` の上限超過、未対応の拡張子。
- JSON：行・列付きの構文エラー（切り捨てられたファイルらしい場合の
  推定を含む）、重複キー、`NaN` / `Infinity` リテラル、過度な
  ネストの深さ。
- ConfigFile（`.cfg`）：構文エラー、セクション／キーの重複、不正な
  Variant リテラル。
- テキストリソース（`.tres`）：`gd_resource` ヘッダーの欠落、想定と
  異なる `format` 値、`ext_resource` の id 重複、プロパティの重複、
  そして `--project-root` 使用時に存在しない `res://` パス。
- スキーマ違反：必須フィールドの欠落、型の不一致、`min`/`max` の
  範囲外、`min_length` より短い文字列、`enum` にない値、`min_items`
  より少ない配列、未知のトップレベルキー、スキーマと異なるセーブ
  バージョン。

キーとセクションの重複は警告で、後の値が優先されます（JSON のキー
重複、ConfigFile のセクション／キー重複、`.tres` プロパティ重複）。

| コード | 重大度 | 意味 |
| --- | --- | --- |
| `GSD001` | error | 空ファイル |
| `GSD002` | error | バイナリ内容／NUL バイト |
| `GSD003` | error | 不正な UTF-8 |
| `GSD004` | warning | UTF-8 BOM あり |
| `GSD005` | warning / error | ファイルサイズ上限超過（64MB 超過時はエラー・パース拒否） |
| `GSD006` | error | 未対応形式 |
| `GSD007` | error | JSON 構文エラー |
| `GSD008` | warning | JSON のキー重複 |
| `GSD009` | error | NaN／Infinity リテラル |
| `GSD010` | error | ネストが深すぎる |
| `GSD011` | error / warning | ConfigFile 構文エラー |
| `GSD012` | warning | セクション重複 |
| `GSD013` | warning | キー重複 |
| `GSD014` | error | 不正な Variant リテラル |
| `GSD015` | error / warning | `.tres` ヘッダー欠落・重複 |
| `GSD016` | warning | 想定と異なる `.tres` format 値 |
| `GSD017` | error | リソース id 重複 |
| `GSD018` | warning / error | `res://` パス欠落・プロジェクトルート外 |
| `GSD019` | warning | `.tres` プロパティ重複 |
| `GSD020` | error | スキーマ：必須フィールド欠落 |
| `GSD021` | error | スキーマ：型不一致 |
| `GSD022` | error | スキーマ：範囲・長さ違反 |
| `GSD023` | error | スキーマ：enum 違反 |
| `GSD024` | warning / error | スキーマ：未知のキー |
| `GSD025` | error | スキーマ：バージョン不一致 |
| `GSD026` | error | スキーマ：ルート型不一致 |
| `GSD027` | error | マイグレーション操作失敗 |
| `GSD028` | warning | 未知の `.tres` セクション |
| `GSD029` | warning | load_steps 不一致 |
| `GSD030` | warning | 不正な uid |
| `GSD031` | error / warning | `[resource]` セクションなし・重複 |
| `GSD032` | warning | ext/sub リソースの id 欠落 |
| `GSD033` | error | セクション外のプロパティ、または `[gd_resource]`/`[ext_resource]` ヘッダー下のプロパティ（そのヘッダーにプロパティ本体はない） |
| `GSD034` | warning | 未知の ExtResource/SubResource 参照 |
| `GSD035` | error | チェックサムサイドカー不一致（セーブ破損かサイドカーが古い可能性） |
| `GSD036` | warning | チェックサムサイドカー形式エラー、検証不可 |
| `GSD037` | warning | チェックサムサイドカー読取不可・過大、検証不可 |
| `GSD038` | info | 一致する指摘がない古いベースライン項目、再生成が必要 |
| `GSD039` | warning | `.tres` の format と id 形式の不一致（例：`format=2` に文字列 id・`uid`、`format=3` に整数 id） |
| `GSD040` | error | `.res` ヘッダーの破損（マジック不一致、切断、不正な文字列長、`RSCC` サイズ計算の不一致） |
| `GSD041` | warning | `.res` ヘッダーが既知の範囲外（より新しいエンジン／バイナリ形式、または不明なヘッダーフラグ） |
| `GSD042` | error | 不正な `JSON.from_native` ラッパー（不明な型、引数の数・型の誤り、Dictionary 引数が奇数） |
| `GSD043` | error | 不正な `store_var` フレーム / Variant パケット（切断、不明な型・フラグ、フレームを超える個数、Dictionary キーの重複） |
| `GSD044` | warning | `store_var` の識別子/オブジェクト内容あり。インスタンス化も検査もせず、識別子も表示しない |

`--format json` の場合、レポートは 1 つの JSON オブジェクトです：
`{tool, version, command, files: [{path, format, ok,
checksum: {status, sidecars: [{file, algorithm, status}]},
findings: [{code, severity, message, line?, key?}], suppressed: [...],
binary_resource?: {container, header_ok, ...},
store_var?: {frames, root_types, values, packed_elements,
identity_values}}],
summary: {files, errors, warnings, infos, suppressed}}`。

## スキーマ形式

スキーマは、期待するセーブ構造を記述した JSON ファイルです。

```json
{
  "root_type": "object",
  "version": {"path": "version", "expected": 2},
  "fields": {
    "player.name": {"type": "string", "required": true, "min_length": 1},
    "player.hp": {"type": "number", "min": 0, "max": 9999},
    "player.position": {"type": "variant", "variant": "Vector2"},
    "mode": {"type": "string", "enum": ["story", "hard"]},
    "inventory": {"type": "array", "min_items": 0,
                  "items": {"type": "object",
                            "fields": {
                              "id": {"type": "string"},
                              "count": {"type": "integer", "min": 1,
                                        "required": false}},
                            "unknown_keys": "warn",
                            "known_keys": ["id", "count"]}},
    "slots": {"type": "object",
              "values": {"type": "object",
                         "fields": {
                           "count": {"type": "integer", "min": 0}}}}
  },
  "unknown_keys": "warn",
  "known_keys": ["version", "player", "mode", "inventory", "slots"]
}
```

- `root_type` はセーブのトップレベル値に期待する型です（通常は
  `object`）。下記の型名と同じ名前を使います。
- フィールドパスはドット表記です。ConfigFile セーブでは
  `section.key`、`.tres` セーブでは `resource.<プロパティ>` です。
- 型は `string`、`number`、`integer`、`boolean`、`array`、`object`、
  `null`、`any`、`variant` です。boolean は number として扱われません。
  `variant` は ConfigFile・`.tres` セーブの `Vector2(12, 34)` のような
  Godot Variant コンストラクタ値と `ExtResource(...)`・
  `SubResource(...)` 参照に一致します。`"variant": "Vector2"` を
  付けるとそのコンストラクタだけを許可し、名前を省くとすべての
  Variant 値を許可します。互換性のため `object` も `variant` 型が
  できる前と同様に Variant 値を引き続き許可します。
- `version` はセーブ形式バージョンを保持するフィールドを指定します。
  正確な値は `expected`、許容範囲は `min`/`max` で指定し、外れた値は
  報告されます。
- `fields` の各項目はデフォルトで必須です（`required` のデフォルトは
  `true`）。任意項目には `"required": false` を指定します。
- フィールド制約：数値は `min`/`max`、文字列は
  `min_length`/`max_length` と `pattern`（値が一致すべき正規表現）、
  配列は `min_items`/`max_items` を使え、どのフィールドにも `enum` を
  使えます。`pattern` は最大 512 文字、繰り返し上限は 10000 までで、
  破滅的バックトラッキングを起こしやすい形（`(a+)+` のような入れ子
  量指定子、`(a|aa)+` のような曖昧な量指定選択肢）は実行せず、
  スキーマの使用法エラー（終了コード 2）として拒否します。
  10000 文字を超える文字列は、マッチング時間を抑えるため
  `pattern` と照合せず、代わりにパターンを検査しなかった旨の
  `GSD022` エラーとして報告されるので、長すぎる値が制約を
  黙って回避することはありません。
- `unknown_keys` は `"warn"`（警告）、`"error"`、`"ignore"`（省略時の
  デフォルト）のいずれかです。`known_keys` と併用すると、リストにない
  トップレベルキーが報告されます。
- `array` フィールドは全要素を検査する `items` サブスペックを持て
  ます。フィールドと同じ型・制約を使います。オブジェクト要素は
  相対パスの `fields`（それぞれ `required`、既定 `true`）と、
  トップレベルと同じ意味の `unknown_keys` / `known_keys` を持ち、
  ネストした配列は `items` を再度ネストします。`root_type` が
  `array` のスキーマはルート要素用のトップレベル `items` を持て
  ます。違反パスは `inventory[2].id` のように表記されます。
  `items` には型 `array`、`fields` には型 `object` が必要で、
  それ以外の組み合わせと32段より深いネストはスキーマ使用法
  エラー（終了コード2）です。
- `object` フィールドは動的キーマップの全値を検査する `values`
  サブスペックを持てます。フィールドと同じ型・制約を使い、
  スカラー制約、オブジェクトの `fields`、ネストした
  `items`/`values` がすべて再帰します。`root_type` が `object`
  のスキーマはルートマップ用のトップレベル `values` を持てます。
  違反パスは `slots.alpha.count` のように表記され（ドットパスで
  表せないキーは `slots["a.b"].count` と引用）、1つのマップの
  指摘は省略注記付きで1000件までで、値自体は出力されません。
  マップ内のバージョン項目は `values` 検査から除外されます。
  `values` には型 `object` が必要で、それ以外の組み合わせと
  32段より深いネストはスキーマ使用法エラー（終了コード2）です。

開始用テンプレートは `godot-save-doctor init-schema` で取得できます。
`items`/`values` の使用例がリポジトリにあります：
`example/schema_items_values.json` が `example/save_slots.json`
（インベントリ配列の要素と動的キーのスロットマップ）を検査します。

## マイグレーションルール形式

ルールファイルはバージョン 1 段階分を記述します。

```json
{
  "from_version": 1,
  "to_version": 2,
  "version_path": "version",
  "operations": [
    {"op": "rename", "from": "gold", "to": "coins"},
    {"op": "set_default", "path": "settings.volume", "value": 0.8},
    {"op": "set", "path": "mode", "value": "story"},
    {"op": "remove", "path": "legacy_flag"},
    {"op": "clamp", "path": "player.hp", "min": 0, "max": 9999},
    {"op": "coerce", "path": "level", "to": "integer"}
  ]
}
```

操作：`rename`（値を新しいキーパスへ移動）、`set_default`（不在時のみ
設定）、`set`（無条件に設定）、`remove`（削除）、`clamp`（数値を
`min`/`max` に制限）、`coerce`（値の型変換。`to` は `integer`、
`number`、`string`、`boolean` のいずれか）。パスはスキーマと同じ
ドット表記です。開始用テンプレートは
`godot-save-doctor init-rules` で取得できます。
`"draft": true` と表示されたルール（推論した草案）は、確認して
フィールドを削除するまで `migrate` が拒否します。
`example/rules_draft.json` はそのような推論草案の例で、
`example/save_v1.json` と `example/save_v2.json` から生成しました。

例 — まずプレビューし、次に新しいファイルへ書き込みます。

```bash
godot-save-doctor migrate save.json --rules rules-v1-to-v2.json
godot-save-doctor migrate save.json --rules rules-v1-to-v2.json --output save-v2.json
godot-save-doctor check save-v2.json --schema schema-v2.json
```

## CI の例（GitHub Actions）

```yaml
- name: Check fixture saves
  run: |
    python3 godot_save_doctor.py check example/save_v2.json \
      --schema example/schema.json --format json
```

指摘が `--fail-on` の重大度に達すると終了コードでジョブが失敗するため、
`check` をセーブフィクスチャとマイグレーションルールの回帰ゲートとして
使えます。

### GitHub Action (`action.yml`)

リポジトリのルートには、`check --format github` を代わりに実行する
複合（composite）GitHub Action も含まれています。

```yaml
- uses: sik8h/godot-save-doctor@main
  with:
    paths: saves/ example/save_v2.json
    schema: example/schema.json
```

| 入力 | 意味 |
| --- | --- |
| `paths` | 必須。チェックするセーブファイル／ディレクトリのパスを空白区切りで列挙。ディレクトリは再帰的にスキャンされます。グロブは展開されず、空白を含むパスはここではサポートされません |
| `schema` | 任意。スキーマ JSON ファイルのパス |
| `fail-on` | 任意。`error`・`warning`・`never`。空にすると設定ファイルの値、なければツールのデフォルト `error` を使います |
| `baseline` | 任意。ベースライン JSON ファイルのパス。記録された指摘は抑制され、要約に件数が表示されます |
| `config` | 任意。設定 JSON ファイルのパス。上記の入力が設定ファイルの値より優先されます |

入力はシェルスクリプトに埋め込まず環境変数で渡し、`paths`
の各項目は `--` 区切りの後ろでツールに渡されるため、`--fail-on`
のようにオプションに見えるパスもファイルパスとして扱われ、
チェックを弱めたりファイルを書いたりできません。それでも、
PR タイトルのような信頼できないテキストをこれらの入力に
渡さないでください。

### pre-commit

pre-commit フックも提供しています。

```yaml
- repo: https://github.com/sik8h/godot-save-doctor
  rev: main
  hooks:
    - id: godot-save-doctor
      args: [--schema, schema.json, --fail-on, warning]
      files: ^saves/
```

追加の `check` オプションは `args` に入れます。既定ではすべての `.json`・`.cfg`・`.tres` ファイル（バックアップ接尾辞含む、大文字小文字を区別しない）に一致するので、`files:` でセーブフィクスチャに絞ってください。コメント付き tsconfig のような無関係な JSON は、絞らなければ破損として報告されます。トレードオフに注意: `args` を使えるようにするため、pre-commit が後ろに付けるファイル名の前に `--` 区切りを置けず、`--config=evil.json` のようなオプション形式の名前でコミットされたファイルはオプションとして解釈されます。信頼できないファイル名にはこのフックを使わず、プルリクエストの内容には `--` を使う上記の GitHub Action を使ってください。

## 制限事項

- テキスト形式（JSON、ConfigFile `.cfg`、`.tres`）と、`check` 専用の
  Godot 4 `store_var` フレームに対応します。他のバイナリ
  セーブ（`.res`、Godot 3 のバイナリ Variant パケット、暗号化・圧縮
  セーブ）は未対応として報告され、パースも変換もされません。
  明示的に指定した `.res` では上記の制限付きヘッダー診断のみが
  行われ、ヘッダーが正常でも本体が無事とは限りません。
- `triage` は候補の順位付けのみで、破損ファイルの修復や複数ファイルの
  データ統合はしません。
- スキーマとルールファイルはゲームのセーブ構造を表します。
  `init-schema --from` は正常なサンプルセーブからスキーマの草案を
  推論できますが（使用前に確認が必要）、`init-rules --from-diff` は旧／新ペアからマイグレーション
  ルールの草案を推論できます（`"draft": true` と表示され、
  確認するまで `migrate` が拒否します）。
- すべてのチェックに合格しても、ゲームの意味上は誤ったファイルの
  場合があります（例：到達不能なゲーム状態にある正常範囲の数値）。
  スキーマはこのリスクを減らしますが、なくすことはできません。
- Windows では、Python で長いパスが有効化されていない場合、
  従来の 260 文字制限を超えるパスを開けないことがあります。
  深いセーブフォルダーで使用法エラーが出たら、パスを短くするか
  長いパスを有効化してください。マイグレーション出力は、元の
  `.tres`（または JSON/ConfigFile）が CRLF でも常に LF 改行で
  書き直されます。
- 実機の Windows ではまだ検証されていません。

## ライセンス

MIT。[LICENSE](https://github.com/sik8h/godot-save-doctor/blob/main/LICENSE) を参照してください。
