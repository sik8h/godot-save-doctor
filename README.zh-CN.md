# godot-save-doctor

[English](README.md) · [한국어](README.ko.md) · [日本語](README.ja.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md)

一个离线检查 Godot 存档文件的 CLI：按架构（schema）检查存档、
预览基于规则的迁移，并在存在多个存档或备份文件时对恢复候选排序。
适用于 CI、客户支持，以及不运行游戏就排查玩家存档。

本工具为非官方工具，与 Godot 项目无隶属关系，也未获其背书。

## 它不做的事

- **不自动恢复、不自动修复。** `triage` 只给出候选排名及其依据；
  选哪个文件、是否还原，仍由人决定。
- **从不修改原文件。** `check` 和 `triage` 为只读。`migrate` 默认只
  打印预览，只写入 `--output` 指定的新文件；即使加 `--force`，
  写入原文件路径也会被拒绝。
- **从不打印存档的值。** 报告只包含文件路径、检查代码、行号和键
  路径，可以在不泄露玩家数据的前提下分享报告。（迁移预览中可能
  显示你自己的规则文件里的值，但不会显示存档文件里的值。）
- **不支持二进制格式。** 只读取文本格式：JSON、ConfigFile
  （`.cfg`）和文本资源（`.tres`）。`.res` 等二进制文件会被报告为
  不支持，而不是导致崩溃。

## 要求

- Python 3.9 或更高版本
- 无第三方依赖（仅 Python 标准库）

## 安装与运行

克隆仓库后直接运行：

```bash
python3 godot_save_doctor.py check save.json
```

或安装后使用控制台命令：

```bash
pip install .
godot-save-doctor check save.json
```

## 用法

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

检查一个或多个存档文件是否损坏；给出 `--schema` 时同时检查架构
违规。

| 选项 | 含义 |
| --- | --- |
| `--schema FILE` | 按架构 JSON 文件校验（见下文） |
| `--input-format auto\|json\|config\|tres` | 输入格式；默认 `auto` 先去掉备份后缀（`.bak`、`.old`、`.tmp`、`.corrupt.bak`），再按内层扩展名判断，因此 `save.json.bak` 按 JSON 读取 |
| `--format text\|json` | 输出格式（默认 `text`） |
| `--fail-on error\|warning\|never` | 使退出码为 1 的最低严重程度（默认 `error`） |
| `--max-file-mb N` | 标记大于 `N` MB 的文件（默认 `16`；超过上限时警告并继续解析，超过 64MB 时为错误且不解析） |
| `--project-root DIR` | 对 `.tres` 文件，验证 `ext_resource` 中的 `res://` 路径在 `DIR` 下是否存在 |

### `migrate`

预览一次基于规则的迁移。不带 `--output` 时不写入任何文件，只列出
每项变更（操作和键路径）。带 `--output FILE` 时把迁移结果写入该
新文件。输出路径必须与原文件不同（相同则即使加 `--force` 也拒绝），
已存在的输出文件在没有 `--force` 时会被拒绝。如果存档版本与规则的
`from_version` 不符，命令会发出警告、不写入任何文件，并以退出码 1
结束。

序列化方式：JSON 和 ConfigFile 整体重写；`.tres` 只替换
`[resource]` 段中的属性行，其余行原样保留。

### `triage`

把多个候选文件（例如 `save.json`、`save.json.bak` 和自动存档）按
恢复候选排序。每个候选都有分数、判定（`viable`、`questionable` 或
`unusable`）及其依据。不修改、不还原任何文件；排名只是给人或支持
脚本的建议。没有 `viable` 候选时退出码为 1。

评分是确定性的：

| 信号 | 分数 |
| --- | --- |
| 解析成功 | 40 |
| 通过架构校验（使用 `--schema` 时）；没有架构时改用结构完整性，并在报告中说明 | 25 |
| 非空且大小合理 | 15 |
| 新旧程度（在候选之间相对排名，越新分越高） | 10 |
| 文件名不是临时文件（`.tmp`）；`.bak` 等备份名不扣分 | 10 |

同分时较新的文件优先。判定：`viable` 表示解析成功、无错误且得分
至少 70；`questionable` 表示解析成功且得分至少 40；其余为
`unusable`。

### `init-schema` 与 `init-rules`

把架构或迁移规则模板打印到标准输出，或写入指定路径。拒绝覆盖
已存在的文件。

### 退出码

| 代码 | 含义 |
| --- | --- |
| 0 | 没有达到 `--fail-on` 严重程度的发现（`triage` 时：至少一个 `viable` 候选） |
| 1 | 有达到 `--fail-on` 严重程度的发现；`triage` 时无 `viable` 候选；`migrate` 时版本不符 |
| 2 | 用法或 I/O 错误（包括输入文件不存在） |

## 检查内容

每条发现都带有检查代码（`GSD001`–`GSD034`，见下表；0.1.0 阶段
代码表仍可能变化）和严重程度（`error`、`warning` 或 `info`）。
类别包括：

- 空文件、二进制内容/NUL 字节、无效 UTF-8、UTF-8 BOM、超过
  `--max-file-mb` 上限、不支持的扩展名。
- JSON：带行列号的语法错误（文件看似被截断时给出提示）、重复键、
  `NaN` / `Infinity` 字面量、嵌套过深。
- ConfigFile（`.cfg`）：语法错误、段或键重复、无效的 Variant
  字面量。
- 文本资源（`.tres`）：缺少 `gd_resource` 头、`format` 值异常、
  `ext_resource` 的 id 重复、属性重复，以及使用 `--project-root`
  时不存在的 `res://` 路径。
- 架构违规：缺少必填字段、类型错误、超出 `min`/`max`、字符串短于
  `min_length`、值不在 `enum` 中、数组少于 `min_items`、未知的
  顶层键、存档版本与架构不符。

键和段重复为警告，后面的值优先（JSON 键重复、ConfigFile 段/键
重复、`.tres` 属性重复）。

| 代码 | 严重程度 | 含义 |
| --- | --- | --- |
| `GSD001` | error | 空文件 |
| `GSD002` | error | 二进制内容/NUL 字节 |
| `GSD003` | error | 无效 UTF-8 |
| `GSD004` | warning | 存在 UTF-8 BOM |
| `GSD005` | warning / error | 文件大小超过上限（超过 64MB 时为错误并拒绝解析） |
| `GSD006` | error | 不支持的格式 |
| `GSD007` | error | JSON 语法错误 |
| `GSD008` | warning | JSON 键重复 |
| `GSD009` | error | NaN/Infinity 字面量 |
| `GSD010` | error | 嵌套过深 |
| `GSD011` | error / warning | ConfigFile 语法错误 |
| `GSD012` | warning | 段重复 |
| `GSD013` | warning | 键重复 |
| `GSD014` | error | 无效的 Variant 字面量 |
| `GSD015` | error / warning | `.tres` 头缺失或重复 |
| `GSD016` | warning | `.tres` format 值异常 |
| `GSD017` | error | 资源 id 重复 |
| `GSD018` | warning / error | `res://` 路径不存在或超出项目根目录 |
| `GSD019` | warning | `.tres` 属性重复 |
| `GSD020` | error | 架构：缺少必填字段 |
| `GSD021` | error | 架构：类型不符 |
| `GSD022` | error | 架构：范围/长度违规 |
| `GSD023` | error | 架构：enum 违规 |
| `GSD024` | warning / error | 架构：未知键 |
| `GSD025` | error | 架构：版本不符 |
| `GSD026` | error | 架构：根类型不符 |
| `GSD027` | error | 迁移操作失败 |
| `GSD028` | warning | 未知的 `.tres` 段 |
| `GSD029` | warning | load_steps 不符 |
| `GSD030` | warning | uid 格式错误 |
| `GSD031` | error / warning | 没有 `[resource]` 段（或重复） |
| `GSD032` | warning | ext/sub 资源缺少 id |
| `GSD033` | error | 段外属性 |
| `GSD034` | warning | 未知的 ExtResource/SubResource 引用 |

使用 `--format json` 时，报告是一个 JSON 对象：
`{tool, version, command, files: [{path, format, ok, findings: [{code,
severity, message, line?, key?}]}], summary: {files, errors, warnings,
infos}}`。

## 架构格式

架构是描述预期存档结构的 JSON 文件：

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

- `root_type` 是存档顶层值的期望类型（通常为 `object`），取值与
  下面的类型列表相同。
- 字段路径使用点号表示。ConfigFile 存档为 `section.key`，`.tres`
  存档为 `resource.<属性>`。
- 类型有 `string`、`number`、`integer`、`boolean`、`array`、
  `object`、`null` 和 `any`。boolean 不被当作 number。
- `version` 指定保存存档格式版本的字段及期望值；不符会被报告。
- `fields` 中的每一项默认必填（`required` 默认为 `true`）；可选字段
  设置 `"required": false`。
- `unknown_keys` 可取 `"warn"`（警告）、`"error"` 或 `"ignore"`
  （省略时的默认值）。与 `known_keys` 一起使用时，报告不在已知列表
  中的顶层键。

运行 `godot-save-doctor init-schema` 可获得起始模板。

## 迁移规则格式

规则文件描述一个版本步骤：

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

操作：`rename`（把值移到新键路径）、`set_default`（仅在缺失时
设置）、`set`（无条件设置）、`remove`（删除）、`clamp`（把数字
限制在 `min`/`max` 内）、`coerce`（转换值的类型；`to` 为
`integer`、`number`、`string` 或 `boolean` 之一）。路径与架构
使用相同的点号表示。运行 `godot-save-doctor init-rules` 可获得
起始模板。

示例——先预览，再写入新文件：

```bash
godot-save-doctor migrate save.json --rules rules-v1-to-v2.json
godot-save-doctor migrate save.json --rules rules-v1-to-v2.json --output save-v2.json
godot-save-doctor check save-v2.json --schema schema-v2.json
```

## CI 示例（GitHub Actions）

```yaml
- name: Check fixture saves
  run: |
    python3 godot_save_doctor.py check example/save_v2.json \
      --schema example/schema.json --format json
```

当发现达到 `--fail-on` 严重程度时，退出码会使任务失败，因此
`check` 可用作存档夹具和迁移规则的回归门禁。

## 限制

- 仅支持文本格式（JSON、ConfigFile `.cfg`、`.tres`）。二进制存档
  （`.res`、Godot 二进制 Variant 序列化、加密存档）会被报告为
  不支持，不会被解析或转换。
- `triage` 只对候选排序；不修复损坏文件，也不合并多个文件的
  数据。
- 架构和规则文件描述的是你游戏的存档结构；工具无法从存档文件
  推断它们。
- 通过全部检查的文件在游戏语义上仍可能是错的（例如一个数值正常
  但游戏状态不可能）。架构能降低这种风险，但不能消除。
- 尚未在真实 Windows 机器上验证。

## 许可证

MIT。见 [LICENSE](LICENSE)。
