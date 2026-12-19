# godot-save-doctor

[English](README.md) · [한국어](README.ko.md) · [日本語](README.ja.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md)

Godot のセーブファイルをオフラインで検査する CLI です。スキーマに
対するチェック、ルールベースのマイグレーションのプレビュー、複数の
セーブ／バックアップファイルがある場合の復旧候補の順位付けを行い
ます。CI、カスタマーサポート、ゲームを実行せずにプレイヤーのセーブ
ファイルを調べる用途を想定しています。

本ツールは非公式であり、Godot プロジェクトとの提携や承認はありません。

## 行わないこと

- **自動復旧・自動修復はしません。** `triage` は候補の順位とその
  根拠を示すだけです。どのファイルを復元するかは人間の判断です。
- **元のファイルを変更しません。** `check` と `triage` は読み取り
  専用です。`migrate` はデフォルトでプレビューのみを表示し、
  `--output` で指定した新しいファイルにだけ書き込みます。元のパスへの
  書き込みは `--force` を付けても拒否されます。
- **セーブの値を表示しません。** レポートにはファイルパス、チェック
  コード、行番号、キーパスのみが含まれます。プレイヤーデータを漏らさず
  レポートを共有できます。（マイグレーションのプレビューでは、自分の
  ルールファイルにある値は表示される場合がありますが、セーブファイル
  の値は表示されません。）
- **バイナリ形式は未対応です。** テキスト形式の JSON、ConfigFile
  （`.cfg`）、テキストリソース（`.tres`）のみを読みます。`.res` の
  ようなバイナリファイルはクラッシュせず未対応として報告されます。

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
godot-save-doctor migrate <file> --rules FILE [--output FILE] [--force] [--format text|json]
godot-save-doctor triage <path...> [--schema FILE] [--format text|json]
godot-save-doctor init-schema [path]
godot-save-doctor init-rules [path]
godot-save-doctor --version
godot-save-doctor --help
```

### `check`

1 つ以上のセーブファイルの破損を検査し、`--schema` 指定時はスキーマ
違反も検査します。

| オプション | 意味 |
| --- | --- |
| `--schema FILE` | スキーマ JSON ファイルに対して検証（後述） |
| `--input-format auto\|json\|config\|tres` | 入力形式。デフォルトの `auto` はバックアップ接尾辞（`.bak`、`.old`、`.tmp`、`.corrupt.bak`）を取り除いた内側の拡張子で判定するため、`save.json.bak` は JSON として読まれる |
| `--format text\|json` | 出力形式（デフォルト `text`） |
| `--fail-on error\|warning\|never` | 終了コード 1 になる最低の重大度（デフォルト `error`） |
| `--max-file-mb N` | `N` MB より大きいファイルを報告（デフォルト `16`。上限超過は警告してパースを続け、64MB 超過はエラーでパースしない） |
| `--project-root DIR` | `.tres` の `ext_resource` に書かれた `res://` パスが `DIR` 配下に存在するか確認 |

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

### `init-schema` と `init-rules`

スキーマまたはマイグレーションルールのテンプレートを標準出力に表示
するか、指定したパスに書き込みます。既存ファイルは上書きしません。

### 終了コード

| コード | 意味 |
| --- | --- |
| 0 | `--fail-on` の重大度以上の指摘なし（`triage` では `viable` な候補が 1 つ以上） |
| 1 | `--fail-on` の重大度以上の指摘あり。`triage` では `viable` な候補なし、`migrate` ではバージョン不一致 |
| 2 | 使用法または入出力エラー（入力ファイルが存在しない場合を含む） |

## チェック内容

指摘にはチェックコード（`GSD001`〜`GSD034`、下表。0.1.0 のため表は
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
| `GSD033` | error | セクション外のプロパティ |
| `GSD034` | warning | 未知の ExtResource/SubResource 参照 |

`--format json` の場合、レポートは 1 つの JSON オブジェクトです：
`{tool, version, command, files: [{path, format, ok, findings: [{code,
severity, message, line?, key?}]}], summary: {files, errors, warnings,
infos}}`。

## スキーマ形式

スキーマは、期待するセーブ構造を記述した JSON ファイルです。

```json
{
  "root_type": "object",
  "version": {"path": "version", "expected": 2},
  "fields": {
    "player.name": {"type": "string", "required": true, "min_length": 1},
    "player.hp": {"type": "number", "min": 0, "max": 9999},
    "mode": {"type": "string", "enum": ["story", "hard"]},
    "inventory": {"type": "array", "min_items": 0}
  },
  "unknown_keys": "warn",
  "known_keys": ["version", "player", "mode", "inventory"]
}
```

- `root_type` はセーブのトップレベル値に期待する型です（通常は
  `object`）。下記の型名と同じ名前を使います。
- フィールドパスはドット表記です。ConfigFile セーブでは
  `section.key`、`.tres` セーブでは `resource.<プロパティ>` です。
- 型は `string`、`number`、`integer`、`boolean`、`array`、`object`、
  `null`、`any` です。boolean は number として扱われません。
- `version` はセーブ形式バージョンを保持するフィールドと期待値を
  指定します。不一致は報告されます。
- `fields` の各項目はデフォルトで必須です（`required` のデフォルトは
  `true`）。任意項目には `"required": false` を指定します。
- `unknown_keys` は `"warn"`（警告）、`"error"`、`"ignore"`（省略時の
  デフォルト）のいずれかです。`known_keys` と併用すると、リストにない
  トップレベルキーが報告されます。

開始用テンプレートは `godot-save-doctor init-schema` で取得できます。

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

## 制限事項

- テキスト形式のみ対応（JSON、ConfigFile `.cfg`、`.tres`）。バイナリ
  セーブ（`.res`、Godot のバイナリ Variant シリアライズ、暗号化
  セーブ）は未対応として報告され、パースも変換もされません。
- `triage` は候補の順位付けのみで、破損ファイルの修復や複数ファイルの
  データ統合はしません。
- スキーマとルールファイルはゲームのセーブ構造を自分で記述する必要が
  あります。ツールがセーブファイルから推論することはありません。
- すべてのチェックに合格しても、ゲームの意味上は誤ったファイルの
  場合があります（例：到達不能なゲーム状態にある正常範囲の数値）。
  スキーマはこのリスクを減らしますが、なくしはしません。
- 実機の Windows ではまだ検証されていません。

## ライセンス

MIT。[LICENSE](LICENSE) を参照してください。
