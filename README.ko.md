# godot-save-doctor

[English](README.md) · [한국어](README.ko.md) · [日本語](README.ja.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md)

Godot 저장 파일을 오프라인으로 검사하는 CLI입니다. 스키마 기준으로
저장 파일을 검사하고, 규칙 기반 마이그레이션을 미리 보여 주고, 저장
파일이나 백업이 여러 개 있을 때 복구 후보 순위를 매깁니다. CI, 고객
지원, 게임을 실행하지 않고 플레이어 저장 파일을 디버깅하는 용도를
상정합니다.

이 도구는 비공식 도구이며 Godot 프로젝트와 제휴하거나 보증받지
않았습니다.

## 하지 않는 것

- **자동 복구·자동 수리를 하지 않습니다.** `triage`는 후보 순위와 그
  근거만 제시합니다. 어떤 파일을 골라 되돌릴지는 여전히 사람의
  결정입니다.
- **원본 파일을 수정하지 않습니다.** `check`와 `triage`는 읽기
  전용입니다. `migrate`는 기본으로 미리보기만 출력하고, `--output`으로
  지정한 새 파일에만 씁니다. 원본 경로에 쓰는 것은 `--force`를 줘도
  거부됩니다.
- **저장 값을 출력하지 않습니다.** 보고서에는 파일 경로, 검사 코드,
  줄 번호, 키 경로만 들어갑니다. 플레이어 데이터가 새지 않게 보고서를
  공유할 수 있습니다. (마이그레이션 미리보기에서는 본인의 규칙 파일에
  있는 값은 표시될 수 있으나, 저장 파일의 값은 표시되지 않습니다.)
- **바이너리 형식은 지원하지 않습니다.** 텍스트 형식인 JSON,
  ConfigFile(`.cfg`), 텍스트 리소스(`.tres`)만 읽습니다. `.res` 같은
  바이너리 파일은 크래시 없이 미지원으로 보고됩니다.

## 요구 사항

- Python 3.9 이상
- 서드파티 의존성 없음 (Python 표준 라이브러리만 사용)

## 설치와 실행

저장소를 클론해 바로 실행합니다.

```bash
python3 godot_save_doctor.py check save.json
```

또는 설치 후 콘솔 명령을 씁니다.

```bash
pip install .
godot-save-doctor check save.json
```

## 사용법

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

저장 파일 한 개 이상을 손상 여부로 검사하고, `--schema`를 주면 스키마
위반도 검사합니다.

| 옵션 | 의미 |
| --- | --- |
| `--schema FILE` | 스키마 JSON 파일 기준으로 검사 (아래 참조) |
| `--input-format auto\|json\|config\|tres` | 입력 형식. 기본값 `auto`는 백업 접미사(`.bak`, `.old`, `.tmp`, `.corrupt.bak`)를 벗긴 안쪽 확장자로 판정하므로 `save.json.bak`는 JSON으로 읽힘 |
| `--format text\|json` | 출력 형식 (기본값 `text`) |
| `--fail-on error\|warning\|never` | 종료코드 1이 되는 최소 심각도 (기본값 `error`) |
| `--max-file-mb N` | `N` MB보다 큰 파일을 표시 (기본값 `16`. 한도 초과는 경고 후 파싱을 계속하고, 64MB 초과는 오류이며 파싱하지 않음) |
| `--project-root DIR` | `.tres`의 `ext_resource`에 적힌 `res://` 경로가 `DIR` 아래에 실제로 있는지 확인 |

### `migrate`

규칙 기반 마이그레이션을 미리 보여 줍니다. `--output`이 없으면 아무것도
쓰지 않고 변경 목록(연산과 키 경로)만 출력합니다. `--output FILE`을
주면 마이그레이션 결과를 그 새 파일에 씁니다. 출력 경로는 원본과
달라야 하며(같으면 `--force`여도 거부), 이미 있는 출력 파일은
`--force` 없이는 거부됩니다. 저장 버전이 규칙의 `from_version`과
다르면 경고하고, 아무것도 쓰지 않은 채 종료코드 1로 끝납니다.

직렬화 방식: JSON과 ConfigFile은 전체를 다시 쓰고, `.tres`는
`[resource]` 섹션의 속성 줄만 교체하며 나머지 줄은 원문 그대로
보존합니다.

### `triage`

후보 파일 여러 개(예: `save.json`, `save.json.bak`, 자동 저장)를 복구
후보로 순위 매깁니다. 후보마다 점수, 판정(`viable`, `questionable`,
`unusable`), 그 근거가 나옵니다. 아무것도 수정하거나 복원하지 않으며,
순위는 사람이나 지원 스크립트를 위한 조언입니다. `viable` 후보가
없으면 종료코드는 1입니다.

점수는 결정적으로 계산됩니다.

| 신호 | 점수 |
| --- | --- |
| 파싱 성공 | 40 |
| 스키마 통과 (`--schema` 사용 시). 스키마가 없으면 구조 완전성으로 대체하고 보고서에 그 사실을 명시 | 25 |
| 비어 있지 않고 크기가 정상 범위 | 15 |
| 최신성 (후보들 사이의 상대 순위, 새 파일일수록 높음) | 10 |
| 임시 파일(`.tmp`) 이름이 아님. `.bak` 같은 백업 이름은 감점 없음 | 10 |

동점이면 더 새로운 파일이 앞섭니다. 판정: `viable`은 파싱 성공·오류
0건·70점 이상, `questionable`은 파싱 성공·40점 이상, 그 외는
`unusable`입니다.

### `init-schema`와 `init-rules`

스키마 또는 마이그레이션 규칙 템플릿을 표준 출력으로 내보내거나 지정한
경로에 씁니다. 이미 있는 파일은 덮어쓰지 않습니다.

### 종료코드

| 코드 | 의미 |
| --- | --- |
| 0 | `--fail-on` 심각도 이상의 발견 없음 (`triage`는 `viable` 후보가 하나 이상) |
| 1 | `--fail-on` 심각도 이상의 발견 있음. `triage`는 `viable` 후보 없음, `migrate`는 버전 불일치 |
| 2 | 사용법·입출력 오류 (없는 입력 파일 포함) |

## 검사 항목

발견 항목에는 검사 코드(`GSD001`~`GSD034`, 아래 표. 0.1.0이라 표는
바뀔 수 있음)와 심각도(`error`, `warning`, `info`)가 붙습니다. 범주는
다음과 같습니다.

- 빈 파일, 바이너리 내용/NUL 바이트, 무효한 UTF-8, UTF-8 BOM,
  `--max-file-mb` 한도 초과, 미지원 확장자.
- JSON: 줄·열을 포함한 구문 오류(잘린 파일로 보이면 그 추정 포함),
  중복 키, `NaN`/`Infinity` 리터럴, 과도한 중첩 깊이.
- ConfigFile(`.cfg`): 구문 오류, 중복 섹션·키, 잘못된 Variant 리터럴.
- 텍스트 리소스(`.tres`): `gd_resource` 헤더 누락, 예상과 다른
  `format` 값, `ext_resource` id 중복, 속성 중복, 그리고
  `--project-root` 사용 시 존재하지 않는 `res://` 경로.
- 스키마 위반: 필수 필드 누락, 타입 불일치, `min`/`max` 범위 이탈,
  `min_length`보다 짧은 문자열, `enum`에 없는 값, `min_items`보다 적은
  배열, 알 수 없는 최상위 키, 스키마와 다른 저장 버전.

중복 키와 섹션은 경고이며 뒤의 값이 우선합니다(JSON 중복 키,
ConfigFile 중복 섹션·키, `.tres` 속성 중복).

| 코드 | 심각도 | 의미 |
| --- | --- | --- |
| `GSD001` | error | 빈 파일 |
| `GSD002` | error | 바이너리 내용/NUL 바이트 |
| `GSD003` | error | 무효한 UTF-8 |
| `GSD004` | warning | UTF-8 BOM 있음 |
| `GSD005` | warning / error | 파일 크기 한도 초과 (64MB 초과 시 오류·파싱 거부) |
| `GSD006` | error | 미지원 형식 |
| `GSD007` | error | JSON 구문 오류 |
| `GSD008` | warning | JSON 중복 키 |
| `GSD009` | error | NaN/Infinity 리터럴 |
| `GSD010` | error | 중첩 깊이 초과 |
| `GSD011` | error / warning | ConfigFile 구문 오류 |
| `GSD012` | warning | 중복 섹션 |
| `GSD013` | warning | 중복 키 |
| `GSD014` | error | 잘못된 Variant 리터럴 |
| `GSD015` | error / warning | `.tres` 헤더 누락·중복 |
| `GSD016` | warning | 예상과 다른 `.tres` format 값 |
| `GSD017` | error | 리소스 id 중복 |
| `GSD018` | warning / error | `res://` 경로 없음·프로젝트 루트 이탈 |
| `GSD019` | warning | `.tres` 속성 중복 |
| `GSD020` | error | 스키마: 필수 필드 누락 |
| `GSD021` | error | 스키마: 타입 불일치 |
| `GSD022` | error | 스키마: 범위·길이 위반 |
| `GSD023` | error | 스키마: enum 위반 |
| `GSD024` | warning / error | 스키마: 알 수 없는 키 |
| `GSD025` | error | 스키마: 버전 불일치 |
| `GSD026` | error | 스키마: 루트 타입 불일치 |
| `GSD027` | error | 마이그레이션 연산 실패 |
| `GSD028` | warning | 알 수 없는 `.tres` 섹션 |
| `GSD029` | warning | load_steps 불일치 |
| `GSD030` | warning | 잘못된 uid |
| `GSD031` | error / warning | `[resource]` 섹션 없음·중복 |
| `GSD032` | warning | ext/sub 리소스 id 누락 |
| `GSD033` | error | 섹션 밖 속성 |
| `GSD034` | warning | 알 수 없는 ExtResource/SubResource 참조 |

`--format json`이면 보고서는 JSON 객체 하나로 나옵니다:
`{tool, version, command, files: [{path, format, ok, findings: [{code,
severity, message, line?, key?}]}], summary: {files, errors, warnings,
infos}}`.

## 스키마 형식

스키마는 기대하는 저장 구조를 적은 JSON 파일입니다.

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

- `root_type`은 저장 파일 최상위 값의 기대 타입입니다(보통
  `object`). 아래 타입 목록과 같은 이름을 씁니다.
- 필드 경로는 점 표기를 씁니다. ConfigFile 저장은 `section.key`,
  `.tres` 저장은 `resource.<속성>`입니다.
- 타입은 `string`, `number`, `integer`, `boolean`, `array`, `object`,
  `null`, `any`입니다. boolean은 number로 인정되지 않습니다.
- `version`은 저장 형식 버전을 담은 필드와 기대값을 지정합니다.
  다르면 보고됩니다.
- `fields`의 각 항목은 기본적으로 필수입니다(`required` 기본값
  `true`). 선택 항목은 `"required": false`로 지정합니다.
- `unknown_keys`는 `"warn"`(경고), `"error"`, `"ignore"`(생략 시
  기본값) 중 하나입니다. `known_keys`와 함께 쓰면 목록에 없는 최상위
  키가 보고됩니다.

시작 템플릿은 `godot-save-doctor init-schema`로 받을 수 있습니다.

## 마이그레이션 규칙 형식

규칙 파일은 버전 한 단계를 기술합니다.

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

연산: `rename`(값을 새 키 경로로 이동), `set_default`(없을 때만 설정),
`set`(무조건 설정), `remove`(삭제), `clamp`(숫자를 `min`/`max`로 제한),
`coerce`(값 타입 변환. `to`는 `integer`, `number`, `string`,
`boolean` 중 하나). 경로는 스키마와 같은 점 표기를 씁니다. 시작
템플릿은 `godot-save-doctor init-rules`로 받을 수 있습니다.

예 — 먼저 미리 보고, 그다음 새 파일에 씁니다.

```bash
godot-save-doctor migrate save.json --rules rules-v1-to-v2.json
godot-save-doctor migrate save.json --rules rules-v1-to-v2.json --output save-v2.json
godot-save-doctor check save-v2.json --schema schema-v2.json
```

## CI 예시 (GitHub Actions)

```yaml
- name: Check fixture saves
  run: |
    python3 godot_save_doctor.py check example/save_v2.json \
      --schema example/schema.json --format json
```

발견이 `--fail-on` 심각도에 닿으면 종료코드가 작업을 실패시키므로,
`check`를 저장 픽스처와 마이그레이션 규칙의 회귀 게이트로 쓸 수
있습니다.

## 한계

- 텍스트 형식만 지원합니다(JSON, ConfigFile `.cfg`, `.tres`). 바이너리
  저장(`.res`, Godot 바이너리 Variant 직렬화, 암호화 저장)은 미지원으로
  보고되며 파싱·변환하지 않습니다.
- `triage`는 후보 순위를 매길 뿐, 손상된 파일을 수리하거나 여러 파일의
  데이터를 합치지 않습니다.
- 스키마와 규칙 파일은 게임의 저장 구조를 직접 적어야 합니다. 도구가
  저장 파일에서 추론하지 않습니다.
- 모든 검사를 통과해도 게임 의미상 틀린 파일일 수 있습니다(예: 불가능한
  게임 상태에 있는 정상 범위 숫자). 스키마가 이 위험을 줄이지만
  없애지는 못합니다.
- 실제 Windows 기기에서는 아직 검증되지 않았습니다.

## 라이선스

MIT. [LICENSE](LICENSE)를 참조하세요.
