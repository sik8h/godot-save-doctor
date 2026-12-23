# godot-save-doctor

[English](https://github.com/sik8h/godot-save-doctor/blob/main/README.md) · [한국어](https://github.com/sik8h/godot-save-doctor/blob/main/README.ko.md) · [日本語](https://github.com/sik8h/godot-save-doctor/blob/main/README.ja.md) · [简体中文](https://github.com/sik8h/godot-save-doctor/blob/main/README.zh-CN.md) · [Español](https://github.com/sik8h/godot-save-doctor/blob/main/README.es.md)

一个离线检查 Godot 存档文件的 CLI：按架构（schema）检查存档、
预览基于规则的迁移，在存在多个存档或备份文件时对恢复候选排序、
用 `report` 汇总各槽位概览，并按 key 路径比较两个存档。
适用于 CI、客户支持，以及不运行游戏就排查玩家存档。

本工具为非官方工具，与 Godot 项目无隶属关系，也未获其背书。

## 它不做的事

- **不自动恢复、不自动修复。** `triage` 只给出候选排名及其依据；
  选哪个文件、是否还原，仍由人决定。
- **从不修改原文件。** `check`、`triage`、`report`、`diff` 为只读。`migrate` 默认只
  打印预览，只写入 `--output` 指定的新文件；即使加 `--force`，
  写入原文件路径也会被拒绝。
- **从不打印存档的值。** 报告只包含文件路径、检查代码、行号和键
  路径，可以在不泄露玩家数据的前提下分享报告。（迁移预览中可能
  显示你自己的规则文件里的值，但不会显示存档文件里的值。唯一
  例外是配置文件无法启用的 `diff --show-values`。）纯文本输出还会
  转义路径、键名和消息中的控制字符，因此伪造的键无法重绘终端或
  伪造报告行。
- **基本不支持二进制格式。** 读取文本格式：JSON、ConfigFile
  （`.cfg`）和文本资源（`.tres`）。唯一例外是 Godot 4
  `FileAccess.store_var` 帧，仅对显式指定的文件用
  `check --input-format store-var` 做结构读取（永不自动检测，
  也不扫描目录）。`.res` 等其他二进制文件会被报告为
  不支持，而不是导致崩溃。显式指定的 `.res` 文件（包括备份
  后缀）只会接受有界的头部诊断：容器（`RSRC`/`RSCC`）、引擎与
  二进制格式版本、根类型，或 `RSCC` 压缩包装的大小运算；但
  正文从不被解析或解压，文件仍为不支持（`GSD006`），目录扫描
  会跳过 `.res`，也没有 `--input-format res`。头部损坏会附加
  `GSD040`（错误），超出已知范围会附加 `GSD041`（警告）。
  头部中的 UID 和路径从不打印。`.tres` 的两种布局均受支持：
  `format=2`（Godot 3.x，整数资源 id）和 `format=3`
  （Godot 4.x，字符串 id）；id 风格混用会以 `GSD039`
  （警告）报告。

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

检查一个或多个存档文件是否损坏；给出 `--schema` 时同时检查架构
违规。

| 选项 | 含义 |
| --- | --- |
| `--schema FILE` | 按架构 JSON 文件校验（见下文） |
| `--input-format auto\|json\|config\|tres\|store-var` | 输入格式；默认 `auto` 先去掉备份后缀（`.bak`、`.old`、`.tmp`、`.corrupt.bak`），再按内层扩展名判断，因此 `save.json.bak` 按 JSON 读取. `store-var`（仅 `check`）读取显式指定文件中的 Godot 4 `FileAccess.store_var` 帧，永不自动检测，也不在目录中扫描 |
| `--format text\|json\|github\|sarif\|html` | 输出格式（默认 `text`）；`github` 为 CI 输出 GitHub Actions 注释（`::error file=...,line=...,title=GSD...::...`），每条 finding 一行；`sarif` 输出纯 SARIF 2.1.0 JSON 报告（ruleId = GSD 代码，摘要在 `runs[0].properties.summary`），供代码扫描上传；`html` 输出单文件 HTML 报告（见下文）。永不包含存档值 |
| `--fail-on error\|warning\|never` | 使退出码为 1 的最低严重程度（默认 `error`） |
| `--max-file-mb N` | 标记大于 `N` MB 的文件（默认 `16`；超过上限时警告并继续解析，超过 64MB 时为错误且不解析） |
| `--project-root DIR` | 对 `.tres` 文件，验证 `ext_resource` 中的 `res://` 路径在 `DIR` 下是否存在 |
| `--checksum auto\|off` | 存在校验和附属文件（`<file>.sha256` / `<file>.md5`）时进行验证（默认 `auto`）；`migrate`、`triage`、`report`、`diff`、`init-schema` 与 `init-rules` 也有此选项 |
| `--config FILE` | 从配置 JSON 文件读取设置（见下；`migrate`、`triage`、`report`、`diff` 也可用） |
| `--baseline FILE` | 抑制基线 `FILE` 中记录的已知 finding（仅 `check`，见下） |
| `--write-baseline FILE` | 将当前 finding 记录到基线 `FILE`（活跃+已抑制；退出码仍按活跃 finding；已有文件若不是基线，不加 `--force` 会被拒绝） |
| `--force` | 允许 `--write-baseline` 覆盖并非本工具基线的已有文件（输入文件始终拒绝） |
| `--exclude GLOB` | 扫描目录时排除与 `GLOB` 匹配的发现路径（可重复，`triage` 与 `report` 也有；见下文目录扫描） |
| `--include-hidden` | 扫描目录时包含隐藏文件/目录（`triage` 与 `report` 也有） |
| `--max-files N` | 处理的存档文件最大数量（默认 `check` 10000、`triage` 1000, `report` 100；超过为用法错误） |
| `--max-total-mb N` | 目录中发现文件合计的最大大小 MB（默认 `512`） |
| `--watch` | 持续检查：轮询输入（文件和/或目录，包括 schema/baseline 文件），变化时重新运行。变化须先稳定一个轮询间隔才复检，因此不会报告写到一半的存档；输入被删除时会报告并继续监视。Ctrl-C 以退出码 0 停止。只能在命令行指定（不能写进配置文件）；不能与 `--write-baseline` 或 `--format sarif`/`html` 同用 |
| `--watch-interval SECONDS` | `--watch` 的轮询间隔秒数（默认 `1`） |
| `--watch-max-runs N` | 含首次在内运行 `N` 次后停止 `--watch`（默认 `0`：直到 Ctrl-C；退出码取最后一次运行） |

### `migrate`

预览一次基于规则的迁移。不带 `--output` 时不写入任何文件，只列出
每项变更（操作和键路径）。带 `--output FILE` 时把迁移结果写入该
新文件。输出路径必须与原文件不同（相同则即使加 `--force` 也拒绝），
已存在的输出文件在没有 `--force` 时会被拒绝。如果存档版本与规则的
`from_version` 不符，命令会发出警告、不写入任何文件，并以退出码 1
结束。

序列化方式：JSON 和 ConfigFile 整体重写；`.tres` 只替换
`[resource]` 段中的属性行，其余行原样保留。

迁移链：规则文件也可以使用
`{"version_path": "version", "steps": [{"from": 1, "to": 2,
"operations": [...]}, {"from": 2, "to": 3, "operations": [...]}]}`
形式。存档版本决定起始步骤，各步骤在内存中依次应用，只有最终结果
写入 `--output`。`--to-version N` 在版本 `N` 处停止（默认：可达的
最新版本；已达到目标版本则不做任何事并成功）。缺口、分支（两个步骤从同一
版本出发）、降级步骤，以及低于存档版本的 `--to-version` 都是用法
错误（退出码 2）；版本字段缺失或不是数字时以退出码 1 中止。预览
打印每步摘要（已应用/已跳过计数），从不打印存档值；JSON 另有
`chain` 对象。`--schema FILE` 在写入前校验迁移结果，模式错误时
不写入。现有的单步规则文件保持不变、照常工作。

### `migrate-batch`

对多个存档一次性预览同一迁移：可混合指定文件与目录（递归扫描，
`--max-files` 默认为 1000），且没有 `--output` 选项，永远不写入
任何文件。每个文件单独报告格式、迁移前后的版本、已应用/已跳过的
操作数和发现项；解析失败、规则未覆盖的版本、操作失败或模式错误
只会把该文件标记为失败，其余文件继续。`--rules`、`--to-version`、
`--schema` 与 `migrate` 相同，`--config`（通用键、`rules`、
`schema`、`to_version` 和目录扫描键）与校验和附属文件（仅显示、
不阻止）也相同。全部文件预览干净时退出码为 0，任一文件失败为 1，
预览前的用法错误为 2。适合在发布前用整个玩家存档文件夹检验新的
迁移链。

用作 CI 发布夹具门禁时，可加 `--expect-versions 1,2,3`（列出的每个
版本至少要有一份夹具存档，否则以退出码 1 失败，并报告存在、缺失、
意外版本及各版本数量）、`--determinism-check`（重新读取每个文件预览
两次，结果不同则失败；比较指纹仅供内部使用，绝不输出）和
`--schema`（每份文件的 `schema_status` 及通过、失败、未检查数量）。
JSON 报告在 `summary.gate` 中包含相同内容，文本输出以
`gate: PASS` 或 `gate: FAIL` 结尾。配置键为 `expect_versions`
（数字列表）和 `determinism_check`（true/false）。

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

### `report`

一览文件夹（或指定文件）中的所有存档槽位：每个槽位的状态
（能否解析、错误/警告数、存档版本、大小、修改时间、校验和状态、
使用 `--schema` 时的架构通过与否、triage 分数与判定）、推荐槽位
（复用 `triage` 排名），以及槽位之间变更键路径总数的矩阵
（复用 `diff` 比较，只显示数量——每对的新增/删除/变更/类型变更
数量在 JSON 的 `pairs` 列表中，无法解析的槽位显示 `-`/`null`）。
不打印存档值；版本号属于元数据，会显示。不修改也不恢复任何
文件。退出码与 `triage` 相同：没有 `viable` 槽位时为 1。由于要
比较每一对，`report` 的 `--max-files` 默认值为 `100`。选项与
`triage` 相同：`--schema`、`--format text|json|html`、目录扫描
选项和 `--config`（键：通用键、`schema` 和目录扫描键）。

### `cloud-check`

诊断本地与云端存档冲突——例如 Steam Cloud 询问保留哪一份——
而不进行任何同步。

```bash
godot-save-doctor cloud-check saves-local/ saves-cloud-download/ --schema schema.json
```

两个参数须同为文件夹或同为单个文件；混合、相同或嵌套文件夹为
用法错误（退出码 2）。文件夹内容按相对路径配对，并清点**所有**
文件，包括二进制存档、截图和校验和附属文件（隐藏项以及根目录下
的 `.godot`/`.git`/`.hg`/`.svn` 与目录扫描一样跳过；
`--exclude`、`--include-hidden`、`--max-files`（默认 1000 对）、
`--max-total-mb` 适用，文件夹内的模式/配置文件会被排除）。
符号链接只记录、不跟随。

每对显示存在状态（`identical`、`differs`、`local_only`、
`cloud_only`）、大小、修改时间、内容哈希是否一致（摘要仅内部
比较、从不打印）、解析状态、使用 `--schema` 时的模式通过与否、
存档版本、校验和状态以及错误/警告数。不支持的文件只做哈希
比较、不解析。两侧都能解析时，包含变更键路径计数（本地 ->
云端），并警告保留每一侧会覆盖什么：单侧存在或无法解析时为
整个文件丢失，否则为仅存在于另一侧的键路径数加不同的键路径数。
从不打印存档值。

每对还给出附理由的 `safer_side` 判断（`local`、`cloud`、
`either`、`unclear`），当所有冲突都倾向同一侧时还给出整体判断。
这是证据而非裁决：无错误解析的一侧（含模式/校验和）胜过更新的
损坏副本，但版本更高与修改时间更新相冲突，或文件仅存在于一侧
（可能被有意删除）时报告 `unclear`。修改时间可能因机器间时钟
差异而偏移。仅大小写不同的路径会被标记，因为它们在不区分
大小写的文件系统上冲突。不进行同步、上传、下载、删除或修改。
仅当每对都相同且两侧均无错误时退出码为 0（相同的损坏副本仍为
1）；任何差异、单侧文件或错误均为 1。选项与 `report` 相同，
包括 `--format text|json|html` 和 `--config`。

### `diff`

按key路径比较两个存档文件，例如将备份与当前存档比较：

```bash
godot-save-doctor diff save.json.bak save.json
```

比较是语义层面的：空白、注释、key顺序和数字写法不算差异。每处
变化为 `added`、`removed`、`changed` 或 `type_changed`，按key路径
（`player.hp`、`inventory[2]`）报告；新增或删除的子树折叠为根部
一条，并显示容器大小。数组默认按索引比较（`--array-mode
index`），因此在中间插入会使后续条目移位。使用
`--array-mode sequence` 时，相等元素就地对齐：插入或删除只报告
一条 `added`/`removed`，替换块按顺序配对并递归比较（因此被修改
的对象仍报告其变化的叶子），路径对新增/变化使用新索引、对删除
使用旧索引。非常大的数组——任一侧超过 100,000 个元素、旧×新
大小乘积超过 1,000,000，或 sequence 总运算预算 4,000,000 被
超过——该数组回退为索引比较并给出注释（文本 `note:` 行；JSON
`notes` 与 `summary.sequence_fallbacks`），绝不静默切换。用于
对齐的元素 fingerprint 仅供内部使用，永不打印。`true` 与 `1`
是类型变化；`1` 与 `1.0` 除非加
`--strict-number-types` 否则不算差异。ConfigFile 的段与 JSON 对象
对齐（`[player] hp=80` 即 `player.hp`），`.tres` 属性保留
`resource.` 前缀，`Vector2(12, 34)` 等 Variant 值逐参数比较
（`player.position[1]`）。`.tres` 的 `[ext_resource]` 和
`[sub_resource]` 段也会比较，路径为
`ext_resource.<id>.<属性>`、`sub_resource.<id>.<属性>`（包括
`type`、`path` 等头部属性和段内的属性行；`id` 本身是路径段，
没有 `id` 的段（`GSD032` 警告）以 `"#0"` 之类的位置键比较）。
这是 diff 专用的视图：check 模式、模式推断和 migrate 仍只看
`resource.`。注意 Godot 重新保存时可能重新编号资源 id，因此内容
未变也可能出现一段 `removed` 加一段 `added`（以及
`resource.script[0]` 之类引用参数的变化）；若这类噪声不需要，
可用 `--ignore ext_resource --ignore sub_resource` 忽略（引用
属性也要一并，如 `--ignore resource.script`），或按属性缩小，
如 `--ignore 'ext_resource.*.path'`。

**默认不打印值**——只显示路径、变化种类和类型（及容器大小），
因此 diff 报告可以像其他报告一样分享。只有显式加 `--show-values`
时才包含旧值/新值（文本输出每个值截断为 200 字符；JSON 包含完整
值，Variant 和非有限数编码为 `{"$variant": ...}` /
`{"$number": ...}`），且配置文件无法启用它。key名本身会像其他
报告一样打印。

选项：`--format text|json`（默认 `text`）、`--ignore PATH`（可
重复；忽略该路径及其子树，`*` 匹配一段——用于时间戳和游戏时长；
忽略数量始终报告）、`--max-changes N`（显示上限，默认 `1000`，
`0` 显示全部；摘要始终统计全部变化）、`--stat`（只打印摘要行）、
`--exit-zero`（有差异也以 0 退出）、两边共用的 `--input-format`
或单侧的 `--input-format-old` / `--input-format-new`、
`--array-mode index|sequence`（默认 `index`），以及通用的
`--max-file-mb`、`--project-root`、`--checksum`、`--config`。
不接受目录（退出码 2）。任一文件解析失败时，报告两边发现并带
`comparable: false`，退出码为 1（加 `--exit-zero` 也一样）；警告
和校验和不匹配只显示，不阻止比较。不做重命名推断：改名的key
表现为一条删除加一条新增。

### 目录扫描

`check`、`triage` 与 `report` 的位置参数给出目录时递归扫描；文件与目录
可以混用，无需 `--recursive` 标志。`migrate` 仍只处理单个文件。
发现对象是 `.json`、`.cfg`、`.tres` 及其备份后缀形式
（`save.json.bak`、`save.json.corrupt.bak`），不区分大小写。
扫描中发现的校验和附属文件与不支持的文件会静默跳过（显式指定
的不支持文件仍报告 `GSD006`）。强制 `--input-format` 时发现
候选也缩小为该格式。扫描目录内的架构、配置、基线文件会自动
排除。隐藏项、根目录下的 `.godot`/`.git`/`.hg`/`.svn`、根目录
下的符号链接、非普通文件默认跳过；`--include-hidden` 包含
隐藏项；显式给出隐藏或 `.godot` 根目录时按原样扫描。
`--exclude GLOB`（可重复）剪除匹配的发现路径：无斜杠的模式
匹配任意深度的文件名，有斜杠的模式匹配相对于扫描目录的路径
（例如 `cache/**`）；不支持否定模式。发现顺序确定，重叠输入
的重复项会被去除，超过上限时在解析前中止而不是截断：
`--max-files`（默认 `check` 10000、`triage` 1000, `report` 100）、
`--max-total-mb`（默认 `512`，仅合计发现文件）。无候选的目录、
不可读的子目录、超过 64 层嵌套、目录循环均为用法错误
（退出码 2），不产生部分报告。JSON 摘要会增加
`directories_scanned`、`discovered_files`、`skipped_symlinks`。

`triage` 的 `--top N` 只限制显示的候选数量（扫描目录时默认
`50`，仅显式文件时无限制，`--top 0` 显示全部）。推荐与退出码
始终按全部候选判定，JSON 摘要报告 `candidates_total`、
`candidates_shown`、`candidates_omitted`。不同种类的存档混在
同一文件夹时会一起排名，请用 `--schema` 与 `--exclude` 缩小
候选范围。新近程度也按全部候选计算。

### 校验和附属文件

如果存档旁有校验和附属文件（完整文件名加 `.sha256` 或 `.md5`，
例如 `save.json.sha256`），`check`、`migrate`、`triage`、`report`
与 `diff` 会自动验证（可用 `--checksum off` 关闭）。`init-schema`
与 `init-rules` 也会验证样本的附属文件，校验和不匹配的样本在
未指定 `--checksum off` 时会被拒绝。coreutils 格式
（`<hex>  save.json`）和纯 hex 格式都可接受，哈希按磁盘上的原始
字节计算。没有附属文件不会报告问题；替换扩展名的 `save.sha256`
会被忽略；备份文件只用自己的附属文件（`save.json.bak.sha256`）
验证。不匹配是错误（`GSD035`）：存档可能已损坏，也可能只是附属
文件过期（例如云同步之后）。校验和只能证明完整性，不能证明
真实性——改存档的人也能改附属文件。摘要值永不输出。`triage`
的评分表不变，但不匹配会阻止 `viable` 判定，并在同分时按
匹配 > 无附属文件 > 格式错误 > 不匹配排序。`migrate` 只显示
校验和发现，不为输出文件创建或更新附属文件。

### 基线抑制

面向 CI 夹具和旧存档，`check` 可以把已知 finding 记录到基线文件，
之后只抑制这些 finding，让只有新的 finding 导致失败：

```bash
godot-save-doctor check save.json --schema schema.json --write-baseline baseline.json || true
godot-save-doctor check save.json --schema schema.json --baseline baseline.json
```

抑制键是（规范化路径、代码、key）的多重集。存档内容经常变化，因此
不含行号和消息，每条记录只抑制一条 finding。工作目录下的路径以
相对路径保存。若 finding 的严重程度高于记录值（例如模式策略从
警告加强为错误），则不会被抑制，会重新出现。没有匹配到任何
finding 的记录以一条 `GSD038`（info）报告；用 `--baseline
baseline.json --write-baseline baseline.json` 重新生成即可移除。
抑制数量始终显示：text/github 摘要、JSON 的 `summary.suppressed`
与每文件 `suppressed` 数组、HTML 的折叠部分（打印时展开）、SARIF
的 `suppressions`（`external`/`accepted`）。`--write-baseline`
原子写入，拒绝覆盖输入存档或模式文件，退出码仍按活跃 finding
（这就是 CI 生成时加 `|| true` 的原因）。基线文件只含路径、代码、
key 和严重程度，永不包含存档值、消息或 digest。

警告：基线会隐藏它记录的 finding。只用于 CI 夹具和已知的旧问题；
对真实玩家存档使用基线可能隐藏真正的损坏，包括附属文件未必只是
过期的校验和不一致（`GSD035`）。`triage` 和 `migrate` 没有基线，
因此 triage 判定不受影响。

### HTML 报告

`check --format html`、`triage --format html` 和
`report --format html` 会把一份自包含的
HTML 报告输出到标准输出；重定向到文件即可保存或分享：

```bash
godot-save-doctor check save.json save.json.bak --format html > report.html
godot-save-doctor triage save.json save.json.bak --format html > report.html
godot-save-doctor report saves/ --format html > report.html
```

报告不含 JavaScript，也不含外部资源（仅内联 CSS，并带有
`default-src 'none'` 的 Content-Security-Policy），会跟随系统的
浅色/深色偏好，在窄屏幕上无需横向滚动即可显示，也适合打印。
存档值和校验和摘要永不包含在内。文件路径按命令行给定的样子
显示，分享报告前请先检查。`migrate` 会拒绝 `html` 格式
（退出码 2）；`diff` 根本没有 `html` 选项（只有 `text` 和
`json`），指定它属于用法错误（退出码 2）。

### 配置文件

`check`、`migrate`、`triage`、`report`、`diff` 可用 `--config FILE` 读取配置 JSON
对象。命令行选项优先于配置值。配置中的相对路径以配置文件所在
文件夹为基准，而不是工作目录。未知键、不属于该命令的键、类型错误
都是用法错误（退出码 2）。写入动作（`--output`、`--force`、
`--write-baseline`）、`diff` 的 `--show-values` 和 `check --watch` 选项只能在命令行
指定，不能写进配置文件。

键：通用 `input_format`、`format`、`checksum`、`max_file_mb`、
`project_root`；`check` 另有 `schema`、`fail_on`、`baseline`；
`triage` 与 `report` 另有 `schema`；`migrate` 另有 `rules`、`schema`、`to_version`（配置中提供时可
省略 `--rules`）；`diff` 另有 `input_format_old`、
`input_format_new`、`ignore`（路径列表）、`max_changes`、`stat`、
`exit_zero`、`strict_number_types`、`array_mode`。值与对应选项的
选项相同。`init-config` 打印
通用键模板，或写入路径且不覆盖已有文件。

目录扫描键（`check`、`triage`、`report`）：`exclude`（glob 字符串列表；
CLI 的 `--exclude` 替换配置列表）、`include_hidden`（布尔值）、
`max_files`（正整数）、`max_total_mb`（正数）；`triage` 另有
`top`（0 或更大的整数）。

### `init-schema` 与 `init-rules`, `init-config`

把架构或迁移规则模板打印到标准输出，或写入指定路径。拒绝覆盖
已存在的文件。

重复指定 `--from FILE` 时，`init-schema` 会从同一格式的正常样本
存档推断架构草案（最多 100 个、合计 64 MB，不接受目录）。推断只
涉及结构：根与字段类型、每个样本都存在的字段的 `required`、顶层
`known_keys`、`unknown_keys`（默认 `warn`），以及当已知候选
（`version`、`save_version`、`meta.version`、`resource.version`
等）在每个样本中恰好出现一个时的版本字段。可用 `--version-field`
显式指定，或用 `--no-version` 禁用。不会推断范围、长度或模式，
enum 只在显式 opt-in `--infer-enums` 时推断，因此默认不会复制
观察到的存档值（版本值本身除外）。`--infer-enums` 需要至少 3 个
样本，只为具有 2-8 个不同短标识符式字符串值（以字母开头，后接
字母、数字、`_` 或 `-`，最多 32 个字符）的字符串字段生成 `enum`。
路径最后一段属于身份/秘密类（`name`、`id`、`token`、`secret`、
`password`、`email`、`path`、`url`、`locale`、`language`、
`player`、`user`、`account`，包括 `player_name`、`userId` 等
形式）时始终排除；不会推断数字或 boolean enum。推断出 enum 时，
会在标准错误警告有多少字段把观察值复制进了架构（不输出值本身）；
分享前请复查。数组元素仅当所有观察到的元素结构一致时才得到推断的 `items` 规格（元素类型混合时没有）；对象元素推断相对路径 `fields`，`required` 表示每个元素中都存在。动态键对象
（子键超过 64 个，或大多为标识符式键）会折叠到父字段，其键不会被
复制；但当所有观察到的映射值结构一致时，会得到推断的 `values`
规格（值类型混合时没有）。含点号的键无法用点路径表示，会被跳过。Variant 值推断为 `variant` 类型：
每个样本都使用同一构造器时固定其名称（例如
`"variant": "Vector2"`），构造器不同时不写名称；某些样本中是
Variant、其他样本中是普通值的字段会放宽为 `any`。带错误或警告
的样本（包括校验和不匹配，`--checksum off` 除外）和混合格式会以
退出码 2 拒绝；推断出的架构在写入前会用每个样本自检。输出路径
不能是已存在的文件，也不能是任一样本。结果应视为草案：请复查
`required`（单个样本会把一切标为 required），并按游戏规则添加
范围。

使用 `--from-diff OLD NEW`（可重复指定同一步骤的存档对）时，
`init-rules` 会从正常的新旧同格式存档对推断迁移规则草案。只有结构
变化会成为操作：`rename` 仅在严格条件下生成（同一父路径和类型
类别、单对中值相等且对应唯一，或每一对中都有相同的删除/新增
对应）；新增的叶节点成为带 null 占位符的 `set_default`，供检查
时填写（只有显式指定 `--copy-values` 时才复制观察值，并会警告
复制数量）；删除的路径成为 `remove`；类型变化仅当转换旧值能
得到新值时才成为 `coerce`。同类型变化视为游戏数据并忽略；
从不推断 `set` 和 `clamp`。数组下标下的变化、含点的键以及
`.tres` ext/sub 资源段的变化会被排除并在标准错误中报告数量，
未采用的 rename/coerce 候选也会报告。版本步骤的检测方式与架构
推断相同（可用 `--version-field` / `--no-version` 调整）；版本
倒退、步骤混合、样本不干净和格式混合都会以退出码 2 拒绝。结果
会用每个旧存档自检，并标有 `"draft": true`：`migrate` 会以退出
码 2 拒绝草案规则（没有绕过选项），因此必须检查每个操作、填写
占位符并删除 draft 字段后才能使用。这是供检查的草案，不是自动
迁移。

### `completion`

打印 `bash`、`zsh` 或 `fish` 的 shell 补全脚本，例如
`godot-save-doctor completion bash`。bash 请保存到 bash-completion 加载的
位置，或直接加载。zsh 请在运行 `compinit` 之前保存为 `fpath` 目录中的
`_godot-save-doctor`，或在 `compinit` 之后直接加载。fish 请保存为
`~/.config/fish/completions/godot-save-doctor.fish`。在 bash 和 zsh 中，
选项值也支持等号形式补全（例如 `--format=json`），数值或模式选项的
值位置不会建议文件名。

### 退出码

| 代码 | 含义 |
| --- | --- |
| 0 | 没有达到 `--fail-on` 严重程度的发现（`triage`/`report` 时：至少一个 `viable` 候选/槽位；`diff` 时：无差异，或指定 `--exit-zero` 时有差异；`check --watch` 时：用 Ctrl-C 停止） |
| 1 | 有达到 `--fail-on` 严重程度的发现；`triage`/`report` 时无 `viable` 候选/槽位；`migrate` 时版本不符、迁移操作失败（`GSD027`），或写入前因模式验证中止；`diff` 时有差异或文件解析失败 |
| 2 | 用法或 I/O 错误（包括输入文件不存在） |

## 检查内容

使用 Godot 4.4+ `JSON.from_native()` 写入的 JSON 存档，在文档根为 `{"type": ..., "args": [...]}` 包装器时会被识别：Dictionary/Array 包装器变为对象/数组，Variant 包装器（例如 `Vector2`）会校验参数数量与类型，并作为 Variant 值参与模式 `variant` 检查和 `diff`，`s:` 前缀字符串会去掉前缀，非字符串字典键以构造器文本形式出现。格式错误的包装器是 `GSD042` 错误，且永不实例化对象。仅带有 `type`/`args` 字段的普通 JSON 不会被改写，`migrate --output` 会重新编码为包装器形式。

Godot 4 `FileAccess.store_var` 存档使用
`check --input-format store-var` 做结构检查：解码每个带长度前缀的
帧中的 Variant 包（Dictionary/Array 变为对象/数组，数学与 packed
值变为供模式检查的 Variant 值，多个帧解码为列表），核对声明的
长度与数量是否与实际字节相符，嵌套上限为 100 层，且永不打印存档
值（非字符串字典键显示为仅含类型的占位符）。格式错误的帧或包是
`GSD043` 错误。Object/Callable/Signal/RID 内容以 `GSD044`（警告）
报告：永不实例化对象，标识、类名与脚本路径会被丢弃且不读取。
Godot 3 包、没有 `store_var` 长度前缀的 `var_to_bytes` 包以及
加密/压缩包装器不会被读取。其他命令尚不接受 `store-var`。

每条发现都带有检查代码（`GSD001`–`GSD044`，见下表；0.5.1 阶段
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
| `GSD033` | error | 段外属性，或 `[gd_resource]`/`[ext_resource]` 头下的属性（这些头没有属性正文） |
| `GSD034` | warning | 未知的 ExtResource/SubResource 引用 |
| `GSD035` | error | 校验和附属文件不匹配（存档可能损坏，或附属文件已过期） |
| `GSD036` | warning | 校验和附属文件格式错误，无法验证 |
| `GSD037` | warning | 校验和附属文件不可读或过大，无法验证 |
| `GSD038` | info | 未匹配任何 finding 的过期基线记录；请重新生成基线 |
| `GSD039` | warning | `.tres` format 与 id 风格不一致（如 `format=2` 中使用字符串 id 或 `uid`，`format=3` 中使用整数 id） |
| `GSD040` | error | `.res` 头部损坏（魔数不符、截断、字符串长度异常，或 `RSCC` 大小运算不符） |
| `GSD041` | warning | `.res` 头部超出已知范围（更新的引擎/二进制格式，或未知的头部标志） |
| `GSD042` | error | `JSON.from_native` 包装器格式错误（未知类型、参数数量/类型错误、Dictionary 参数为奇数） |
| `GSD043` | error | `store_var` 帧 / Variant 包格式错误（截断、未知类型/标志、数量超出帧、Dictionary 键重复） |
| `GSD044` | warning | 存在 `store_var` 标识/对象内容；不实例化、不检查，也不报告标识 |

使用 `--format json` 时，报告是一个 JSON 对象：
`{tool, version, command, files: [{path, format, ok,
checksum: {status, sidecars: [{file, algorithm, status}]},
findings: [{code, severity, message, line?, key?}], suppressed: [...],
binary_resource?: {container, header_ok, ...},
store_var?: {frames, root_types, values, packed_elements,
identity_values}}],
summary: {files, errors, warnings, infos, suppressed}}`。

## 架构格式

架构是描述预期存档结构的 JSON 文件：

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

- `root_type` 是存档顶层值的期望类型（通常为 `object`），取值与
  下面的类型列表相同。
- 字段路径使用点号表示。ConfigFile 存档为 `section.key`，`.tres`
  存档为 `resource.<属性>`。
- 类型有 `string`、`number`、`integer`、`boolean`、`array`、
  `object`、`null`、`any` 和 `variant`。boolean 不被当作 number。
  `variant` 匹配 ConfigFile 和 `.tres` 存档中 `Vector2(12, 34)` 等
  Godot Variant 构造器值，包括 `ExtResource(...)` 和
  `SubResource(...)` 引用；加上 `"variant": "Vector2"` 可只允许该
  构造器，省略名称则接受任意 Variant 值。为保持兼容，`object`
  仍像 `variant` 类型出现之前那样接受 Variant 值。
- `version` 指定保存存档格式版本的字段。`expected` 指定一个确切值，
  `min`/`max` 指定可接受的版本范围；超出范围会被报告。
- `fields` 中的每一项默认必填（`required` 默认为 `true`）；可选字段
  设置 `"required": false`。
- 字段约束：数字可用 `min`/`max`；字符串可用
  `min_length`/`max_length` 和 `pattern`（值必须匹配的正则表达式）；
  数组可用 `min_items`/`max_items`；任何字段都可用 `enum`。
  `pattern` 最长 512 个字符，重复上限为 10000；容易引发灾难性回溯
  的形式（例如 `(a+)+` 这样的嵌套量词、`(a|aa)+` 这样的歧义量词
  分支）不会被执行，而是作为模式用法错误拒绝（退出码 2）。
  超过 10000 个字符的字符串不会与 `pattern` 匹配（为限制匹配
  时间），而是报告为说明未检查模式的 `GSD022` 错误，因此过长
  的值无法悄悄绕过该约束。
- `unknown_keys` 可取 `"warn"`（警告）、`"error"` 或 `"ignore"`
  （省略时的默认值）。与 `known_keys` 一起使用时，报告不在已知列表
  中的顶层键。
- `array` 字段可带 `items` 子规格，对每个元素进行检查；它使用与
  字段相同的类型和约束。对象元素带相对路径 `fields`（各自有
  `required`，默认 `true`）以及与顶层含义相同的 `unknown_keys` /
  `known_keys`，嵌套数组可再次嵌套 `items`。`root_type` 为
  `array` 的模式可带顶层 `items` 检查根元素。违规路径写作
  `inventory[2].id`。`items` 要求类型为 `array`，`fields` 要求
  类型为 `object`；其他组合以及超过32层的嵌套都是模式用法错误
  （退出码2）。
- `object` 字段可带 `values` 子规格，对动态键映射的每个值进行
  检查；它使用与字段相同的类型和约束，标量约束、对象 `fields`
  以及嵌套的 `items`/`values` 都会递归。`root_type` 为 `object`
  的模式可带顶层 `values` 检查根映射。违规路径写作
  `slots.alpha.count`（点路径无法表示的键写作
  `slots["a.b"].count`），单个映射的发现上限为1000条并附省略
  说明，值本身不会被打印。映射内的版本条目免于 `values` 检查。
  `values` 要求类型为 `object`；其他组合以及超过32层的嵌套都是
  模式用法错误（退出码2）。

运行 `godot-save-doctor init-schema` 可获得起始模板。
仓库中附有 `items`/`values` 使用示例：
`example/schema_items_values.json` 检查 `example/save_slots.json`
（物品栏数组元素与动态键槽位映射）。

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
起始模板。标有 `"draft": true` 的规则（推断草案）在检查并删除
该字段之前会被 `migrate` 拒绝。
`example/rules_draft.json` 就是这样的推断草案示例，
由 `example/save_v1.json` 与 `example/save_v2.json` 生成。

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

### GitHub Action (`action.yml`)

仓库根目录还附带一个复合（composite）GitHub Action，可代为运行
`check --format github`：

```yaml
- uses: sik8h/godot-save-doctor@main
  with:
    paths: saves/ example/save_v2.json
    schema: example/schema.json
```

| 输入 | 含义 |
| --- | --- |
| `paths` | 必填。要检查的存档文件和/或目录路径，以空白分隔；目录会递归扫描。不展开 glob 模式，此处不支持含空格的路径 |
| `schema` | 可选。架构 JSON 文件路径 |
| `fail-on` | 可选：`error`、`warning` 或 `never`。留空则使用配置文件中的值；若配置文件未设置，则使用工具默认值 `error` |
| `baseline` | 可选。基线 JSON 文件路径；记录的发现会被抑制并在摘要中计数 |
| `config` | 可选。配置 JSON 文件路径；上述输入优先于其中的值 |

输入通过环境变量传递，绝不拼进 shell 脚本；`paths` 的每一项
都放在 `--` 分隔符之后传给工具，因此形如 `--fail-on` 的路径也会
被当作文件路径，无法削弱检查或写入文件。即便如此，也不要把
PR 标题等不可信文本喂给这些输入。

### pre-commit

还提供 pre-commit 钩子：

```yaml
- repo: https://github.com/sik8h/godot-save-doctor
  rev: main
  hooks:
    - id: godot-save-doctor
      args: [--schema, schema.json, --fail-on, warning]
      files: ^saves/
```

额外的 `check` 选项放在 `args` 中。默认匹配所有 `.json`、`.cfg`、`.tres` 文件（包括备份后缀，不区分大小写），请用 `files:` 缩小到存档夹具；带注释的 tsconfig 等无关 JSON 否则会被报告为损坏。注意取舍：为了让 `args` 可用，无法在 pre-commit 追加的文件名之前放 `--` 分隔符，因此已提交的、形如 `--config=evil.json` 的文件名会被解析为选项。不要对不可信文件名使用此钩子；拉取请求内容请使用上面带 `--` 的 GitHub Action。

## 限制

- 支持文本格式（JSON、ConfigFile `.cfg`、`.tres`），以及仅限
  `check` 的 Godot 4 `store_var` 帧。其他二进制存档
  （`.res`、Godot 3 二进制 Variant 包、加密/压缩存档）会被报告为
  不支持，不会被解析或转换。显式指定的 `.res` 只运行上述有界
  头部诊断；头部完好并不意味着正文完好。
- `triage` 只对候选排序；不修复损坏文件，也不合并多个文件的
  数据。
- 架构和规则文件描述的是你游戏的存档结构。
  `init-schema --from` 可以从正常的样本存档推断架构草案
  （使用前需检查），`init-rules --from-diff` 可以从旧/新存档对推断迁移规则草案
  （标有 `"draft": true`，在人工检查并移除该标记之前，`migrate` 会拒绝）。
- 通过全部检查的文件在游戏语义上仍可能是错的（例如一个数值正常
  但游戏状态不可能）。架构能降低这种风险，但不能消除。
- 在 Windows 上，如果未为 Python 启用长路径支持，超过经典
  260 字符限制的路径可能无法打开。若深层存档文件夹报告用法
  错误，请缩短路径或启用长路径。迁移输出始终使用 LF 换行，
  即使原始 `.tres`（或 JSON/ConfigFile）使用的是 CRLF。
- 尚未在真实 Windows 机器上验证。

## 许可证

MIT。见 [LICENSE](https://github.com/sik8h/godot-save-doctor/blob/main/LICENSE)。
