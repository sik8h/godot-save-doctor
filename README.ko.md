# godot-save-doctor

[English](https://github.com/sik8h/godot-save-doctor/blob/main/README.md) · [한국어](https://github.com/sik8h/godot-save-doctor/blob/main/README.ko.md) · [日本語](https://github.com/sik8h/godot-save-doctor/blob/main/README.ja.md) · [简体中文](https://github.com/sik8h/godot-save-doctor/blob/main/README.zh-CN.md) · [Español](https://github.com/sik8h/godot-save-doctor/blob/main/README.es.md)

Godot 저장 파일을 오프라인으로 검사하는 CLI입니다. 스키마 기준으로
저장 파일을 검사하고, 규칙 기반 마이그레이션을 미리 보여 주고, 저장
파일이나 백업이 여러 개 있을 때 복구 후보 순위를 매기고, 슬롯별
개요를 `report`로 보여 주고, 저장 파일 두 개를 키 경로로 비교합니다. CI, 고객
지원, 게임을 실행하지 않고 플레이어 저장 파일을 디버깅하는 용도를
상정합니다.

이 도구는 비공식 도구이며 Godot 프로젝트와 제휴하거나 보증받지
않았습니다.

## 하지 않는 것

- **자동 복구·자동 수리를 하지 않습니다.** `triage`는 후보 순위와 그
  근거만 제시합니다. 어떤 파일을 골라 되돌릴지는 여전히 사람의
  결정입니다.
- **원본 파일을 수정하지 않습니다.** `check`, `triage`, `report`, `diff`는
  읽기 전용입니다. `migrate`는 기본으로 미리보기만 출력하고, `--output`으로
  지정한 새 파일에만 씁니다. 원본 경로에 쓰는 것은 `--force`를 줘도
  거부됩니다.
- **저장 값을 출력하지 않습니다.** 보고서에는 파일 경로, 검사 코드,
  줄 번호, 키 경로만 들어갑니다. 플레이어 데이터가 새지 않게 보고서를
  공유할 수 있습니다. (마이그레이션 미리보기에서는 본인의 규칙 파일에
  있는 값은 표시될 수 있으나, 저장 파일의 값은 표시되지 않습니다.
  유일한 예외는 설정 파일로 켤 수 없는 `diff --show-values`입니다.)
  일반 텍스트 출력에서는 경로·키 이름·메시지의 제어문자를 이스케이프하므로,
  조작된 키가 터미널을 다시 칠하거나 보고서 줄을 위조할 수 없습니다.
- **바이너리 형식은 대부분 지원하지 않습니다.** 텍스트 형식인 JSON,
  ConfigFile(`.cfg`), 텍스트 리소스(`.tres`)를 읽습니다. 유일한
  예외는 Godot 4 `FileAccess.store_var` 프레임으로, 명시적으로
  지정한 파일에 `check --input-format store-var`로만 구조를
  읽습니다(자동 판정·디렉터리 스캔 없음). `.res` 같은 다른
  바이너리 파일은 크래시 없이 미지원으로 보고됩니다. 명시적으로
  지정한 `.res` 파일(백업 접미사 포함)은 제한된 헤더 진단만
  받습니다. 컨테이너(`RSRC`/`RSCC`), 엔진·바이너리 포맷 버전,
  루트 타입, 또는 `RSCC` 압축 래퍼 산술을 확인하지만 본문은
  파싱·압축 해제하지 않으며 파일은 미지원(`GSD006`)으로 남고,
  디렉터리 스캔은 `.res`를 건너뛰며 `--input-format res`는
  없습니다. 헤더가 손상됐으면 `GSD040`(오류), 알려진 범위를
  넘으면 `GSD041`(경고)이 추가됩니다. 헤더의 UID와 경로는
  출력하지 않습니다.
  `.tres`는 `format=2`(Godot 3.x, 정수 리소스 id)와
  `format=3`(Godot 4.x, 문자열 id) 모두 지원하며, id 양식이
  섞이면 `GSD039`(경고)로 보고됩니다.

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

저장 파일 한 개 이상을 손상 여부로 검사하고, `--schema`를 주면 스키마
위반도 검사합니다.

| 옵션 | 의미 |
| --- | --- |
| `--schema FILE` | 스키마 JSON 파일 기준으로 검사 (아래 참조) |
| `--input-format auto\|json\|config\|tres\|store-var` | 입력 형식. 기본값 `auto`는 백업 접미사(`.bak`, `.old`, `.tmp`, `.corrupt.bak`)를 벗긴 안쪽 확장자로 판정하므로 `save.json.bak`는 JSON으로 읽힘. `store-var`(`check` 전용)는 명시적으로 지정한 파일의 Godot 4 `FileAccess.store_var` 프레임을 읽으며, 자동 판정하거나 디렉터리에서 찾지 않습니다 |
| `--format text\|json\|github\|sarif\|html` | 출력 형식 (기본값 `text`). `github`는 CI용 GitHub Actions 주석(`::error file=...,line=...,title=GSD...::...`)을 finding마다 한 줄씩 출력. `sarif`는 코드 스캐닝 업로드용 순수 SARIF 2.1.0 JSON 보고서(ruleId = GSD 코드, 요약은 `runs[0].properties.summary`)를 출력. `html`은 단일 파일 HTML 보고서(아래 참조)를 출력. 저장 값은 포함되지 않음 |
| `--fail-on error\|warning\|never` | 종료코드 1이 되는 최소 심각도 (기본값 `error`) |
| `--max-file-mb N` | `N` MB보다 큰 파일을 표시 (기본값 `16`. 한도 초과는 경고 후 파싱을 계속하고, 64MB 초과는 오류이며 파싱하지 않음) |
| `--project-root DIR` | `.tres`의 `ext_resource`에 적힌 `res://` 경로가 `DIR` 아래에 실제로 있는지 확인 |
| `--checksum auto\|off` | 체크섬 사이드카(`<파일>.sha256` / `<파일>.md5`)가 있으면 검증 (기본값 `auto`). `migrate`·`triage`·`report`·`diff`·`init-schema`·`init-rules`에도 있음 |
| `--config FILE` | 설정 JSON 파일에서 설정 읽기 (아래 참조, `migrate`·`triage`·`report`·`diff`도 가능) |
| `--baseline FILE` | 기준선 `FILE`에 기록된 알려진 finding 억제 (`check` 전용, 아래 참조) |
| `--write-baseline FILE` | 현재 finding을 기준선 `FILE`에 기록 (활성+억제, 종료코드는 활성 finding 기준 유지; 기준선이 아닌 기존 파일은 `--force` 없이는 거부) |
| `--force` | `--write-baseline`이 이 도구의 기준선이 아닌 기존 파일을 덮어쓰도록 허용 (입력 파일은 항상 거부) |
| `--exclude GLOB` | 디렉터리 스캔 시 `GLOB`에 맞는 발견 경로 제외 (반복 지정 가능, `triage`·`report`에도 있음, 아래 디렉터리 스캔 참조) |
| `--include-hidden` | 디렉터리 스캔 시 숨김 파일·디렉터리 포함 (`triage`·`report`에도 있음) |
| `--max-files N` | 처리할 저장 파일 최대 개수 (기본값 `check` 10000, `triage` 1000, `report` 100, 초과 시 사용법 오류) |
| `--max-total-mb N` | 디렉터리에서 발견한 파일 합계 최대 크기 MB (기본값 `512`) |
| `--watch` | 계속 검사: 입력(파일·디렉터리, 스키마·기준선 파일 포함)을 폴링해 변경될 때마다 다시 실행합니다. 변경이 폴링 간격 1회 동안 안정돼야 재검사하므로 쓰다 만 저장 파일은 보고되지 않고, 입력이 삭제되면 보고한 뒤 계속 감시합니다. Ctrl-C로 종료코드 0 종료. 명령줄 전용(설정 파일 불가), `--write-baseline`·`--format sarif`/`html`과 함께 쓸 수 없습니다 |
| `--watch-interval SECONDS` | `--watch` 폴링 간격 초 (기본값 `1`) |
| `--watch-max-runs N` | 첫 실행 포함 `N`회 실행 후 `--watch` 종료 (기본값 `0`: Ctrl-C까지, 종료코드는 마지막 실행 기준) |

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

마이그레이션 체인: 규칙 파일에 대신
`{"version_path": "version", "steps": [{"from": 1, "to": 2,
"operations": [...]}, {"from": 2, "to": 3, "operations": [...]}]}`
형식을 쓸 수 있습니다. 저장 버전이 시작 단계를 정하고, 단계는 메모리에서
순서대로 적용되며, 최종 결과만 `--output`에 씁니다. `--to-version N`은
버전 `N`에서 멈춥니다(기본값: 도달 가능한 최신 버전. 이미 목표 버전에 도달했으면
아무것도 하지 않고 성공). 간격, 분기(같은 버전에서 시작하는 단계 2개),
다운그레이드 단계, 저장 버전보다 낮은 `--to-version`은 사용법 오류
(종료코드 2)이고, 버전 필드가 없거나 숫자가 아니면 종료코드 1로
중단합니다. 미리보기는 단계별 요약(적용/건너뜀 개수)을 출력하고 저장
값은 출력하지 않으며, JSON에는 `chain` 객체가 추가됩니다.
`--schema FILE`은 쓰기 전에 마이그레이션 결과를 검증하고, 스키마
오류가 있으면 쓰지 않습니다. 기존 단일 단계 규칙 파일은 그대로
동작합니다.

### `migrate-batch`

같은 마이그레이션을 여러 저장 파일에 한 번에 미리 봅니다. 파일 목록과
디렉터리(재귀 스캔, `--max-files` 기본 1000)를 함께 받을 수 있으며,
`--output` 옵션이 없어 아무것도 쓰지 않습니다. 파일마다 형식, 전후
버전, 적용/건너뜀 연산 수, 발견 항목을 따로 보고합니다. 파싱 실패,
규칙이 다루지 않는 버전, 연산 실패, 스키마 오류는 그 파일만 실패로
표시하고 나머지는 계속 진행합니다. `--rules`, `--to-version`,
`--schema`는 `migrate`와 같고, `--config`(공통 키, `rules`,
`schema`, `to_version`, 디렉터리 스캔 키)와 체크섬 사이드카(표시만,
차단 없음)도 같습니다. 모든 파일이 깨끗할 때만 종료 코드 0, 하나라도
실패하면 1, 미리보기 전 사용법 오류는 2입니다. 새 마이그레이션
체인을 배포 전에 플레이어 저장 폴더 전체로 점검할 때 쓰십시오.

CI 릴리스 픽스처 게이트로 쓰려면 `--expect-versions 1,2,3`(나열한
버전마다 픽스처 저장 파일이 최소 1개 없으면 종료 코드 1로 실패하며,
존재·누락·예상 밖 버전과 버전별 개수를 보고), `--determinism-check`
(모든 파일을 새로 읽어 두 번 미리보기하고 결과가 다르면 실패하며,
비교 지문은 내부용이라 출력하지 않음), `--schema`(파일별
`schema_status`와 통과·실패·미검사 개수)를 추가합니다. JSON 보고서는
같은 내용을 `summary.gate`에 담고, 텍스트 출력은 `gate: PASS` 또는
`gate: FAIL`로 끝납니다. 설정 키는 `expect_versions`(숫자 목록)와
`determinism_check`(true/false)입니다.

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

### `report`

폴더(또는 지정한 파일들)의 모든 저장 슬롯을 한눈에 보여줍니다.
슬롯별 상태(파싱 여부, 오류·경고 수, 저장 버전, 크기, 수정 시각,
체크섬 상태, `--schema` 사용 시 스키마 통과 여부, triage 점수와
판정), 추천 슬롯(`triage` 순위 재사용), 슬롯 쌍별 변경 키 경로
총수 매트릭스(`diff` 비교 재사용, 개수만 표시 — 쌍별
추가·삭제·변경·타입 변경 수는 JSON `pairs` 목록에 있고, 파싱되지
않는 슬롯은 `-`/`null`로 표시)를 출력합니다. 저장 값은 출력하지
않으며 버전 숫자는 메타데이터라 표시합니다. 아무것도 수정하거나
복원하지 않습니다. 종료코드는 `triage`와 같아 `viable` 슬롯이
없으면 1입니다. 모든 쌍을 비교하므로 `report`의 `--max-files`
기본값은 `100`입니다. 옵션은 `triage`와 같습니다: `--schema`,
`--format text|json|html`, 디렉터리 스캔 옵션, `--config`(키:
공통 키, `schema`, 디렉터리 스캔 키).

### `cloud-check`

Steam Cloud처럼 어느 복사본을 남길지 묻는 로컬-클라우드 세이브 충돌을,
아무것도 동기화하지 않고 진단합니다.

```bash
godot-save-doctor cloud-check saves-local/ saves-cloud-download/ --schema schema.json
```

두 인자는 모두 폴더이거나 모두 단일 파일이어야 하며, 섞인 경우·같은
폴더·한쪽이 다른 쪽 안에 있는 경우는 사용법 오류(종료 코드 2)입니다.
폴더 내용은 상대 경로로 쌍을 이루고 바이너리 세이브·스크린샷·체크섬
사이드카를 포함해 **모든** 파일을 목록화합니다(숨김 항목과 루트 아래
`.godot`/`.git`/`.hg`/`.svn`은 디렉터리 스캔과 같이 건너뛰고,
`--exclude`, `--include-hidden`, `--max-files`(기본 1000쌍),
`--max-total-mb`가 적용되며, 폴더 안의 스키마/설정 파일은 제외됩니다).
심볼릭 링크는 기록만 하고 따라가지 않습니다.

쌍마다 존재 여부(`identical`, `differs`, `local_only`, `cloud_only`),
크기, 수정 시각, 내용 해시 일치 여부(다이제스트는 내부 비교만 하고
출력하지 않음), 파싱 상태, `--schema` 시 스키마 통과 여부, 세이브
버전, 체크섬 상태, 오류/경고 수를 보여줍니다. 미지원 파일은 해시만
비교하고 파싱하지 않습니다. 양쪽이 파싱되면 변경된 키 경로 수
(로컬 -> 클라우드)를 포함하고, 각 쪽을 남기면 무엇이 덮이는지
경고합니다. 한쪽에만 있거나 파싱 불가면 파일 전체 소실, 그 외에는
반대쪽에만 있는 키 경로 수와 달라진 키 경로 수입니다. 세이브 값은
출력하지 않습니다.

쌍마다 근거와 함께 `safer_side` 판정(`local`, `cloud`, `either`,
`unclear`)을 내고, 모든 충돌이 같은 쪽으로 기울면 전체 판정도 냅니다.
이는 판정이 아니라 근거입니다. 오류 없이 파싱되는 쪽(스키마/체크섬
포함)이 더 최신인 손상본보다 우선하지만, 높은 버전과 최신 수정 시각이
엇갈리거나 한쪽에만 있는 파일(일부러 지웠을 수 있음)은 `unclear`로
보고합니다. 수정 시각은 기기 간 시계 차이로 어긋날 수 있습니다.
대소문자만 다른 경로는 대소문자를 구분하지 않는 파일시스템에서
충돌하므로 표시합니다. 동기화·업로드·다운로드·삭제·수정은 하지
않습니다. 모든 쌍이 동일하고 양쪽에 오류가 없을 때만 종료 코드 0이며
(동일한 손상본도 1), 차이·한쪽 파일·오류가 있으면 1입니다. 옵션은
`--format text|json|html`과 `--config`를 포함해 `report`와 같습니다.

### `diff`

저장 파일 두 개를 키 경로 기준으로 비교합니다. 예를 들어 백업과
현재 저장을 비교할 수 있습니다.

```bash
godot-save-doctor diff save.json.bak save.json
```

비교는 의미 단위입니다. 공백·주석·키 순서·숫자 표기 차이는 차이가
아닙니다. 변경은 `added`, `removed`, `changed`, `type_changed`
네 종류로 키 경로(`player.hp`, `inventory[2]`)에 보고되며, 추가·삭제된
하위 트리는 루트 1건으로 접어서 컨테이너 크기와 함께 표시합니다.
배열은 기본값인 인덱스 방식(`--array-mode index`)으로 비교하므로
중간 삽입 시 뒤 항목이 밀립니다. `--array-mode sequence`를 주면
같은 원소가 제자리에서 정렬되어 삽입·삭제가 `added`/`removed`
1건으로 보고되고, 교체 구간은 원소를 순서대로 쌍으로 재귀
비교하므로 수정된 객체는 바뀐 잎이 그대로 보고됩니다. 경로는
추가·변경 시 새 인덱스, 삭제 시 옛 인덱스를 씁니다. 아주 큰
배열(한쪽 100,000개 초과, 옛×새 크기 곱 1,000,000 초과, 전체
sequence 연산 예산 4,000,000 초과)은 해당 배열만 인덱스 비교로
폴백하고 주석으로 알립니다(텍스트 `note:` 줄, JSON `notes`와
`summary.sequence_fallbacks`). 조용히 바꾸지 않습니다. 정렬에
쓰는 원소 fingerprint는 내부 전용이며 출력하지 않습니다.
`true`와 `1`은 타입 변경이고, `1`과 `1.0`은
`--strict-number-types`를 주지 않으면 차이가 아닙니다. ConfigFile
섹션은 JSON 객체와 정렬되고(`[player] hp=80`은 `player.hp`),
`.tres` 속성은 `resource.` 접두사를 유지하며, `Vector2(12, 34)` 같은
Variant 값은 인자별로 비교합니다(`player.position[1]`). `.tres`의
`[ext_resource]`·`[sub_resource]` 섹션도
`ext_resource.<id>.<속성>`, `sub_resource.<id>.<속성>` 경로로
비교합니다(헤더 속성 `type`·`path` 등과 섹션의 속성 줄 포함. `id`
자체는 경로 구간이 되고, `id`가 없는 섹션(`GSD032` 경고)은
`"#0"` 같은 위치 키로 비교합니다). 이는 diff 전용 뷰이며, check
스키마·스키마 추론·migrate는 `resource.`만 보는 모델을 유지합니다.
Godot이 다시 저장할 때 리소스 id를 바꿀 수 있어, 내용이 같아도
섹션 `removed` 1건과 `added` 1건(그리고
`resource.script[0]` 같은 참조 인자 변경)이 보일 수 있습니다. 이
잡음이 필요 없으면 `--ignore ext_resource --ignore sub_resource`로
제외하고(참조 속성도 `--ignore resource.script`처럼 함께), 속성별로
좁히려면 `--ignore 'ext_resource.*.path'`처럼 지정합니다.

**기본적으로 값을 출력하지 않습니다.** 경로·변경 종류·타입(과
컨테이너 크기)만 표시하므로 다른 보고서처럼 공유할 수 있습니다.
`--show-values`를 명시할 때만 이전/새 값이 포함되며(텍스트는 값당
200자에서 자르고, JSON은 전체 포함. Variant와 비유한 숫자는
`{"$variant": ...}` / `{"$number": ...}`로 인코딩), 설정 파일로는
켤 수 없습니다. 키 이름 자체는 다른 보고서와 마찬가지로 출력됩니다.

옵션: `--format text|json`(기본값 `text`), `--ignore PATH`(반복
가능, 해당 경로와 하위 트리 제외, `*`는 한 구간과 일치 — 타임스탬프·
플레이 시간용, 제외 개수는 항상 보고), `--max-changes N`(표시 상한,
기본값 `1000`, `0`은 전체 표시, 요약은 항상 전체 개수),
`--stat`(요약 줄만), `--exit-zero`(차이가 있어도 종료 0),
양쪽 공통 `--input-format` 또는 한쪽씩 `--input-format-old` /
`--input-format-new`, `--array-mode index|sequence`(기본값
`index`), 그리고 공통 `--max-file-mb`, `--project-root`,
`--checksum`, `--config`. 디렉터리는 받지 않습니다(종료코드 2).
한쪽이라도 파싱에 실패하면 양쪽 발견 항목을 `comparable: false`로
보고하고 종료코드 1입니다(`--exit-zero`여도 마찬가지). 경고와 체크섬
불일치는 표시만 하고 비교를 막지 않습니다. 이름 변경 추론은 하지
않으므로 이름이 바뀐 키는 삭제 1건과 추가 1건으로 나타납니다.

### 디렉터리 스캔

`check`, `triage`, `report`는 위치 인자로 디렉터리를 주면 재귀 스캔합니다.
파일과 디렉터리를 섞을 수 있고 `--recursive` 플래그는 없습니다.
`migrate`는 단일 파일 전용입니다. 발견 대상은 `.json`, `.cfg`,
`.tres`와 백업 접미사 형태(`save.json.bak`,
`save.json.corrupt.bak`)이며 대소문자를 구분하지 않습니다. 스캔에서
발견한 체크섬 사이드카와 미지원 파일은 조용히 제외합니다(명시한
미지원 파일은 기존처럼 `GSD006` 보고). `--input-format`을 강제하면
발견 후보도 해당 형식으로 좁혀집니다. 스캔 디렉터리 안의 스키마·
설정·기준선 파일은 자동 제외됩니다. 숨김 항목, 루트 아래
`.godot`/`.git`/`.hg`/`.svn`, 루트 아래 심볼릭 링크, 일반 파일이
아닌 항목은 기본 제외하고, `--include-hidden`이면 숨김 항목을
포함하며, 숨김·`.godot` 루트를 명시하면 그대로 스캔합니다.
`--exclude GLOB`(반복 가능)는 발견 경로를 가지치기합니다. 슬래시가
없는 패턴은 모든 깊이의 파일명과, 슬래시가 있는 패턴은 스캔
디렉터리 기준 상대 경로와 비교합니다(예: `cache/**`). 부정 패턴은
지원하지 않습니다. 발견 순서는 결정적이고, 겹치는 입력의 중복은
제거되며, 상한 초과 시 잘라내지 않고 파싱 전에 중단합니다:
`--max-files`(기본값 `check` 10000, `triage` 1000, `report` 100),
`--max-total-mb`(기본값 `512`, 발견 파일만 합산). 후보 없는
디렉터리, 읽을 수 없는 하위 디렉터리, 64단계 초과 중첩, 디렉터리
순환은 부분 보고 없이 사용법 오류(종료코드 2)입니다. JSON 요약에는
`directories_scanned`, `discovered_files`, `skipped_symlinks`가
추가됩니다.

`triage`의 `--top N`은 표시 후보 수만 제한합니다(디렉터리 스캔 시
기본값 `50`, 명시 파일만이면 무제한, `--top 0`은 전체 표시). 추천과
종료코드는 항상 전체 후보로 판정하고, JSON 요약에
`candidates_total`, `candidates_shown`, `candidates_omitted`를
보고합니다. 종류가 다른 저장이 한 폴더에 섞이면 함께 순위를
매기므로 `--schema`와 `--exclude`로 후보를 좁히세요. 최신성도 전체
후보 기준으로 계산됩니다.

### 체크섬 사이드카

저장 파일 옆에 체크섬 사이드카(파일명 전체에 `.sha256` 또는 `.md5`를
붙인 형태, 예: `save.json.sha256`)가 있으면 `check`·`migrate`·
`triage`·`report`·`diff`가 자동으로 검증합니다(`--checksum off`로
끌 수 있음). `init-schema`와 `init-rules`도 샘플 사이드카를
검증하며, 체크섬이 불일치하는 샘플은 `--checksum off`가 없으면
거부합니다.
coreutils 형식(`<hex>  save.json`)과 hex만 있는 형식을 모두 받고,
해시는 디스크의 원본 바이트 그대로 계산합니다. 사이드카가 없어도
문제 삼지 않으며, 확장자를 바꾼 `save.sha256` 같은 이름은 무시하고,
백업 파일은 전용 사이드카(`save.json.bak.sha256`)로만 검증합니다.
불일치는 오류(`GSD035`)입니다. 저장이 손상됐을 수도 있고, 클라우드
동기화 등으로 사이드카만 낡았을 수도 있습니다. 체크섬은 무결성
확인일 뿐 진위 증명이 아닙니다. 저장을 고치는 쪽이 사이드카도 같이
고칠 수 있습니다. 해시값 자체는 출력하지 않습니다. `triage`
점수표는 그대로지만 불일치하면 `viable` 판정이 막히고, 동점에서는
일치 > 사이드카 없음 > 형식 오류 > 불일치 순으로 앞섭니다.
`migrate`는 체크섬 발견을 표시만 하고 출력 파일의 사이드카를 만들거나
갱신하지 않습니다.

### 기준선 억제

CI 픽스처와 레거시 세이브용으로, `check`는 알려진 finding을 기준선
파일에 기록하고 이후 정확히 그것만 억제해 신규 finding만 실패하게
할 수 있습니다.

```bash
godot-save-doctor check save.json --schema schema.json --write-baseline baseline.json || true
godot-save-doctor check save.json --schema schema.json --baseline baseline.json
```

억제 키는 (정규화 경로, 코드, key) 멀티셋입니다. 세이브 내용은 자주
바뀌므로 줄 번호와 메시지는 제외하고, 항목 1개가 finding 1개만
억제합니다. 작업 폴더 아래 경로는 상대 경로로 저장됩니다. finding의
심각도가 기록보다 올라가면(예: 스키마 정책이 경고에서 오류로 강화)
억제되지 않고 재등장합니다. 아무것도 매칭하지 못한 항목은 `GSD038`
(info) 1건으로 보고되며, `--baseline baseline.json
--write-baseline baseline.json`으로 재생성하면 제거됩니다. 억제 개수는
항상 표시됩니다. text/github 요약, JSON의 `summary.suppressed`와
파일별 `suppressed` 배열, HTML의 접힌 섹션(인쇄 시 펼침), SARIF
`suppressions`(`external`/`accepted`)에 나타납니다.
`--write-baseline`은 원자적으로 쓰고 입력 세이브·스키마 파일 덮어쓰기를
거부하며, 종료코드는 활성 finding 기준 그대로입니다(CI 생성 시
`|| true`를 붙이는 이유). 기준선 파일에는 경로·코드·key·심각도만
들어가고 저장 값·메시지·digest는 들어가지 않습니다.

경고: 기준선은 기록된 finding을 숨깁니다. CI 픽스처와 알려진 레거시
문제에만 쓰세요. 실제 플레이어 세이브에 기준선을 적용하면 진짜 손상,
특히 사이드카가 낡은 것만은 아닐 수 있는 체크섬 불일치(`GSD035`)까지
숨길 수 있습니다. `triage`와 `migrate`에는 기준선이 없어 triage
판정은 영향을 받지 않습니다.

### HTML 보고서

`check --format html`, `triage --format html`,
`report --format html`은 자체 완결형 HTML
보고서 하나를 표준 출력으로 내보냅니다. 파일로 저장하려면
리다이렉트하세요.

```bash
godot-save-doctor check save.json save.json.bak --format html > report.html
godot-save-doctor triage save.json save.json.bak --format html > report.html
godot-save-doctor report saves/ --format html > report.html
```

보고서에는 JavaScript와 외부 자원이 없습니다(인라인 CSS만 사용,
`default-src 'none'` Content-Security-Policy 포함). 시스템
라이트/다크 설정을 따르고, 좁은 화면에서도 가로 스크롤 없이
맞으며, 인쇄에도 적합합니다. 저장 값과 체크섬 다이제스트는 절대
포함되지 않습니다. 파일 경로는 명령줄에 입력한 그대로 표시되므로
보고서를 공유하기 전에 경로를 확인하세요. `migrate`는 `html`
형식을 거부하고(종료코드 2), `diff`에는 `html` 선택지 자체가
없어(`text`·`json`만 있음) 지정하면 사용법 오류입니다(종료코드 2).

### 설정 파일

`check`, `migrate`, `triage`, `report`, `diff`는 `--config FILE`로 설정 JSON 객체를
읽습니다. 명령줄 옵션이 설정값보다 우선합니다. 설정 안의 상대 경로는
작업 폴더가 아니라 설정 파일 폴더 기준으로 해석합니다. 알 수 없는 키,
명령에 맞지 않는 키, 타입 오류는 사용법 오류(종료코드 2)입니다. 쓰기
동작(`--output`, `--force`, `--write-baseline`), `diff`의
`--show-values`, `check --watch` 옵션은 명령줄 전용이라 설정 파일로 지정할 수 없습니다.

키: 공통 `input_format`, `format`, `checksum`, `max_file_mb`,
`project_root`. `check`는 `schema`, `fail_on`, `baseline` 추가,
`triage`·`report`는 `schema` 추가, `migrate`는 `rules`·`schema`·`to_version` 추가(설정에 있으면
`--rules` 생략 가능), `diff`는 `input_format_old`,
`input_format_new`, `ignore`(경로 목록), `max_changes`, `stat`,
`exit_zero`, `strict_number_types`, `array_mode` 추가. 값은 대응
옵션과 같은 선택지를 씁니다.
`init-config`는 공통 키 템플릿을 출력하거나, 기존 파일을 덮어쓰지
않고 경로에 씁니다.

디렉터리 스캔 키(`check`·`triage`·`report`): `exclude`(글로브 문자열 목록,
CLI `--exclude`가 설정 목록을 대체), `include_hidden`(불리언),
`max_files`(양의 정수), `max_total_mb`(양수). `triage`는 `top`
(0 이상 정수)이 추가됩니다.

### `init-schema`와 `init-rules`, `init-config`

스키마 또는 마이그레이션 규칙 템플릿을 표준 출력으로 내보내거나 지정한
경로에 씁니다. 이미 있는 파일은 덮어쓰지 않습니다.

`--from FILE`을 반복 지정하면 `init-schema`가 한 가지 형식의 정상
샘플 저장 파일에서 스키마 초안을 추론합니다(최대 100개, 합계 64MB,
디렉터리 불가). 추론은 구조만 다룹니다: 루트·필드 타입, 모든 샘플에
있는 필드의 `required`, 최상위 `known_keys`, `unknown_keys`(기본
`warn`), 그리고 알려진 후보(`version`, `save_version`,
`meta.version`, `resource.version` 등)가 모든 샘플에 정확히 하나만
있을 때의 버전 필드입니다. `--version-field`로 직접 지정하거나
`--no-version`으로 끌 수 있습니다. 범위·길이·패턴은 추론하지 않고
enum은 명시적 opt-in인 `--infer-enums`를 줄 때만 추론하므로,
기본값에서는 관찰된 저장 값이 복사되지 않습니다(버전 값 자체는
제외). `--infer-enums`는 샘플이 3개 이상일 때만 동작하며, 서로 다른
짧은 식별자형 문자열 값(영문자로 시작해 영숫자·`_`·`-`, 최대 32자)이
2~8개인 문자열 필드에만 `enum`을 만듭니다. 경로 마지막 요소가
신원·비밀 계열(`name`, `id`, `token`, `secret`, `password`,
`email`, `path`, `url`, `locale`, `language`, `player`, `user`,
`account` 및 `player_name`, `userId` 같은 형태)이면 항상 제외되고,
숫자·boolean enum은 만들지 않습니다. enum이 추론되면 관찰값이
스키마에 복사된 필드 수를 표준 오류로 경고합니다(값 자체는 출력하지
않음). 공유 전에 검토하세요.
배열 원소는 관찰된 모든 원소의 구조가 일관될 때만 추론된 `items` 스펙을 받으며(원소 타입이 섞이면 없음), 객체 원소는 상대 경로 `fields`를 추론하고 `required`는 모든 원소에 있다는 뜻입니다. 동적 키 객체(자식 64개 초과 또는 식별자형 키가 대부분)는 부모
필드로 축소되며 키는 복사되지 않지만, 관찰된 모든 맵 값의 구조가
일관되면 추론된 `values` 스펙을 받습니다(값 타입이 섞이면 없음).
점이 든 키는 점 경로로 표현할 수 없어 건너뜁니다.
Variant 값은 `variant` 타입으로 추론되며, 모든 샘플에서 같은
생성자면 이름까지 고정하고(예: `"variant": "Vector2"`) 생성자가
다르면 이름 없이 둡니다. 일부 샘플에서만 Variant이고 나머지는
일반 값인 필드는 `any`로 넓어집니다. 오류·경고가 있는 샘플(체크섬
불일치 포함, `--checksum off` 제외)과 형식 혼합은 종료 코드 2로
거부되며, 추론된 스키마는 쓰기 전에 모든 샘플로 자기 검증을
거칩니다. 출력 경로는 기존 파일이나 샘플 중 하나일 수 없습니다.
결과는 초안으로 보고 `required`를 검토한 뒤 게임 규칙에 맞는
범위를 직접 추가하세요(샘플이 하나면 전부 required입니다).

`--from-diff OLD NEW`(같은 버전 단계의 쌍을 반복 지정 가능)를 쓰면
`init-rules`가 정상인 같은 형식의 구/신 저장 파일 쌍에서 마이그레이션 규칙
초안을 추론합니다. 구조 변경만 연산이 됩니다. `rename`은 엄격한
기준(같은 부모·타입 범주, 값 동등과 유일한 대응인 단일 쌍, 또는
모든 쌍에서 같은 삭제/추가 대응)을満た할 때만 만들고, 추가된
잎은 검토 때 채울 null 자리표시자를 가진 `set_default`가 되며
(관찰값은 명시적 `--copy-values`를 지정할 때만 복사되고 복사
건수를 경고합니다), 삭제된 경로는 `remove`, 타입 변경은 구 값을
변환한 결과가 신 값과 일치할 때만 `coerce`가 됩니다. 같은
타입의 변경은 플레이 데이터로 보고 무시하며 `set`과 `clamp`는
추론하지 않습니다. 배열 인덱스 아래 변경, 점 포함 키, `.tres`
ext/sub 리소스 섹션 변경은 제외하고 표준 오류에 건수를 알리며,
채택하지 않은 rename/coerce 후보도 알립니다. 버전 단계는 스키마
추론과 같은 방식으로 탐지하고(`--version-field`/`--no-version`으로
조정), 역전된 버전·단계 혼합·오염된 샘플·형식 혼합은 종료
코드 2로 거부합니다. 결과는 모든 구 저장 파일로 자기 검증을
거치고 `"draft": true`로 표시됩니다. `migrate`는 초안 규칙을
종료 코드 2로 거부하므로(우회 플래그 없음) 모든 연산을 검토하고
자리표시자를 채운 뒤 draft 필드를 지워야 합니다. 자동
마이그레이션이 아니라 검토용 초안입니다.

### `completion`

`bash`, `zsh`, `fish`용 셸 자동완성 스크립트를 출력합니다. 예:
`godot-save-doctor completion bash`. bash는 bash-completion이 불러오는
위치에 저장하거나 직접 불러오세요. zsh는 `compinit` 실행 전에 `fpath`
디렉터리에 `_godot-save-doctor`로 저장하거나, `compinit` 뒤에 직접
불러오세요. fish는 `~/.config/fish/completions/godot-save-doctor.fish`로
저장하세요. bash와 zsh에서는 선택값 옵션의 등호 형태(예:
`--format=json`)도 완성되고, 숫자·패턴 옵션 값 자리에는 파일명을
제안하지 않습니다.

### 종료코드

| 코드 | 의미 |
| --- | --- |
| 0 | `--fail-on` 심각도 이상의 발견 없음 (`triage`·`report`는 `viable` 후보/슬롯이 하나 이상, `diff`는 차이 없음 또는 `--exit-zero` 지정 시 차이 있음, `check --watch`는 Ctrl-C로 중단) |
| 1 | `--fail-on` 심각도 이상의 발견 있음. `triage`·`report`는 `viable` 후보/슬롯 없음, `migrate`는 버전 불일치, 마이그레이션 연산 실패(`GSD027`) 또는 쓰기 전 스키마 검증 중단, `diff`는 차이 있음 또는 파싱 실패 |
| 2 | 사용법·입출력 오류 (없는 입력 파일 포함) |

## 검사 항목

Godot 4.4+ `JSON.from_native()`로 쓴 JSON 저장은 문서 루트가 `{"type": ..., "args": [...]}` 래퍼일 때 인식합니다. Dictionary/Array 래퍼는 객체/배열이 되고, Variant 래퍼(예: `Vector2`)는 인자 수·타입을 검증받아 스키마 `variant` 검사와 `diff`에 Variant 값으로 참여하며, `s:` 접두 문자열은 접두사가 제거되고, 문자열이 아닌 딕셔너리 키는 생성자 표기로 나타납니다. 잘못된 래퍼는 `GSD042` 오류이고 객체는 절대 인스턴스화하지 않습니다. `type`/`args` 필드가 있는 일반 JSON은 다시 쓰지 않으며, `migrate --output`은 래퍼 형태로 다시 인코딩합니다.

Godot 4 `FileAccess.store_var` 저장은 `check --input-format store-var`로
구조를 검사합니다. 길이 접두사가 있는 각 프레임의 Variant 패킷을
디코딩하고(Dictionary/Array는 객체/배열, 수학·packed 값은 스키마
검사용 Variant 값, 여러 프레임은 목록), 선언된 길이·개수가 실제
바이트와 맞는지 확인하며, 중첩은 100단계로 제한하고, 저장 값은
출력하지 않습니다(문자열이 아닌 딕셔너리 키는 타입만 있는 자리표시자).
손상된 프레임·패킷은 `GSD043` 오류입니다. Object/Callable/Signal/RID
내용은 `GSD044`(경고)로 보고합니다. 객체는 인스턴스화하지 않고
식별자·클래스명·스크립트 경로는 읽지 않고 버립니다. Godot 3 패킷,
`store_var` 길이 접두사가 없는 `var_to_bytes` 패킷, 암호화·압축
래퍼는 읽지 않습니다. 다른 명령은 아직 `store-var`를 받지 않습니다.

발견 항목에는 검사 코드(`GSD001`~`GSD044`, 아래 표. 0.5.1이라 표는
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
| `GSD033` | error | 섹션 밖 속성, 또는 `[gd_resource]`/`[ext_resource]` 헤더 아래 속성(해당 헤더에는 속성 본문이 없음) |
| `GSD034` | warning | 알 수 없는 ExtResource/SubResource 참조 |
| `GSD035` | error | 체크섬 사이드카 불일치 (저장 손상 또는 사이드카 낡음 가능) |
| `GSD036` | warning | 체크섬 사이드카 형식 오류, 검증 불가 |
| `GSD037` | warning | 체크섬 사이드카 읽기 불가·과대, 검증 불가 |
| `GSD038` | info | 매칭된 finding이 없는 낡은 기준선 항목, 기준선 재생성 필요 |
| `GSD039` | warning | `.tres` 형식·id 양식 불일치(예: `format=2`에 문자열 id·`uid`, `format=3`에 정수 id) |
| `GSD040` | error | `.res` 헤더 손상(매직 불일치, 절단, 비정상 문자열 길이, `RSCC` 크기 산술 불일치) |
| `GSD041` | warning | `.res` 헤더가 알려진 범위 초과(더 새 엔진·바이너리 포맷 또는 알 수 없는 헤더 플래그) |
| `GSD042` | error | 잘못된 `JSON.from_native` 래퍼(알 수 없는 타입, 인자 수·타입 오류, Dictionary 인자 홀수) |
| `GSD043` | error | 손상된 `store_var` 프레임 / Variant 패킷(절단, 알 수 없는 타입·플래그, 프레임을 넘는 개수, Dictionary 키 중복) |
| `GSD044` | warning | `store_var` 식별자/객체 내용 있음. 인스턴스화·검사하지 않고 식별자도 출력하지 않음 |

`--format json`이면 보고서는 JSON 객체 하나로 나옵니다:
`{tool, version, command, files: [{path, format, ok,
checksum: {status, sidecars: [{file, algorithm, status}]},
findings: [{code, severity, message, line?, key?}], suppressed: [...],
binary_resource?: {container, header_ok, ...},
store_var?: {frames, root_types, values, packed_elements,
identity_values}}],
summary: {files, errors, warnings, infos, suppressed}}`.

## 스키마 형식

스키마는 기대하는 저장 구조를 적은 JSON 파일입니다.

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

- `root_type`은 저장 파일 최상위 값의 기대 타입입니다(보통
  `object`). 아래 타입 목록과 같은 이름을 씁니다.
- 필드 경로는 점 표기를 씁니다. ConfigFile 저장은 `section.key`,
  `.tres` 저장은 `resource.<속성>`입니다.
- 타입은 `string`, `number`, `integer`, `boolean`, `array`, `object`,
  `null`, `any`, `variant`입니다. boolean은 number로 인정되지 않습니다.
  `variant`는 ConfigFile·`.tres` 저장의 `Vector2(12, 34)` 같은 Godot
  Variant 생성자 값과 `ExtResource(...)`·`SubResource(...)` 참조에
  맞습니다. `"variant": "Vector2"`를 넣으면 해당 생성자만 허용하고,
  이름을 빼면 모든 Variant 값을 허용합니다. 호환성을 위해 `object`도
  `variant` 타입이 생기기 전처럼 Variant 값을 계속 허용합니다.
- `version`은 저장 형식 버전을 담은 필드를 지정합니다. 정확한 값
  하나는 `expected`, 허용 범위는 `min`/`max`로 지정하며, 벗어나면
  보고됩니다.
- `fields`의 각 항목은 기본적으로 필수입니다(`required` 기본값
  `true`). 선택 항목은 `"required": false`로 지정합니다.
- 필드 제약: 숫자는 `min`/`max`, 문자열은 `min_length`/`max_length`와
  `pattern`(값이 일치해야 하는 정규식), 배열은 `min_items`/`max_items`를
  쓸 수 있고, 모든 필드에 `enum`을 쓸 수 있습니다. `pattern`은 최대
  512자, 반복 상한은 10000까지이며, 파국적 백트래킹을 일으키기 쉬운
  형태(`(a+)+` 같은 중첩 수량자, `(a|aa)+` 같은 모호한 수량 선택지)는
  실행하지 않고 스키마 사용법 오류(종료코드 2)로 거부합니다.
  10000자를 넘는 문자열은 매칭 시간 상한을 위해 `pattern`과
  대조하지 않으며, 대신 패턴을 검사하지 않았음을 알리는
  `GSD022` 오류로 보고되므로 긴 값이 제약을 조용히 우회할 수
  없습니다.
- `unknown_keys`는 `"warn"`(경고), `"error"`, `"ignore"`(생략 시
  기본값) 중 하나입니다. `known_keys`와 함께 쓰면 목록에 없는 최상위
  키가 보고됩니다.
- `array` 필드는 모든 원소를 검사하는 `items` 하위 스펙을 가질 수
  있으며, 필드와 같은 타입·제약을 씁니다. 객체 원소는 상대 경로
  `fields`(각각 `required`, 기본값 `true`)와 최상위와 같은 의미의
  `unknown_keys`/`known_keys`를 가지며, 중첩 배열은 `items`를 다시
  중첩합니다. `root_type`이 `array`인 스키마는 루트 원소용 최상위
  `items`를 가질 수 있습니다. 위반 경로는 `inventory[2].id`처럼
  표기됩니다. `items`는 타입 `array`, `fields`는 타입 `object`가
  필요하며, 그 외의 조합과 32단계보다 깊은 중첩은 스키마 사용법
  오류(종료 코드 2)입니다.
- `object` 필드는 동적 키 맵의 모든 값을 검사하는 `values` 하위
  스펙을 가질 수 있으며, 필드와 같은 타입·제약을 씁니다. 스칼라
  제약, 객체 `fields`, 중첩 `items`/`values`가 모두 재귀합니다.
  `root_type`이 `object`인 스키마는 루트 맵용 최상위 `values`를
  가질 수 있습니다. 위반 경로는 `slots.alpha.count`처럼 표기되고
  (점 경로로 표현할 수 없는 키는 `slots["a.b"].count`처럼 인용),
  한 맵의 발견 항목은 1000건에서 생략 안내와 함께 상한이 걸리며,
  값 자체는 출력되지 않습니다. 맵 안의 버전 항목은 `values`
  검사에서 제외됩니다. `values`는 타입 `object`가 필요하며, 그 외의
  조합과 32단계보다 깊은 중첩은 스키마 사용법 오류(종료 코드
  2)입니다.

시작 템플릿은 `godot-save-doctor init-schema`로 받을 수 있습니다.
`items`/`values` 사용 예제가 저장소에 있습니다:
`example/schema_items_values.json`이 `example/save_slots.json`
(인벤토리 배열 원소와 동적 키 슬롯 맵)을 검사합니다.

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
`"draft": true`로 표시된 규칙(추론 초안)은 검토 후 필드를
지울 때까지 `migrate`가 거부합니다.
`example/rules_draft.json`이 그런 추론 초안 예제로,
`example/save_v1.json`과 `example/save_v2.json`에서 생성했습니다.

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

### GitHub Action (`action.yml`)

저장소 루트에는 `check --format github`를 대신 실행하는 복합
(composite) GitHub Action도 들어 있습니다.

```yaml
- uses: sik8h/godot-save-doctor@main
  with:
    paths: saves/ example/save_v2.json
    schema: example/schema.json
```

| 입력 | 의미 |
| --- | --- |
| `paths` | 필수. 검사할 저장 파일·디렉터리 경로를 공백으로 구분해 나열하며, 디렉터리는 재귀 스캔합니다. 글로브는 확장되지 않고, 공백이 든 경로는 여기서 지원하지 않습니다 |
| `schema` | 선택. 스키마 JSON 파일 경로 |
| `fail-on` | 선택. `error`·`warning`·`never`. 비워 두면 설정 파일 값을, 없으면 도구 기본값 `error`를 씁니다 |
| `baseline` | 선택. 기준선 JSON 파일 경로. 기록된 발견은 억제되고 요약에 개수가 표시됩니다 |
| `config` | 선택. 설정 JSON 파일 경로. 위 입력이 설정 파일 값보다 우선합니다 |

입력은 셸 스크립트에 직접 끼워 넣지 않고 환경 변수로 전달하며,
`paths` 항목은 `--` 구분자 뒤에 도구로 넘기므로 `--fail-on`처럼
옵션으로 보이는 경로도 파일 경로로 처리돼 검사를 약화하거나
파일을 쓸 수 없습니다. 그래도 PR 제목 같은 비신뢰 텍스트를
이 입력에 넣지 마세요.

### pre-commit

pre-commit 훅도 제공합니다.

```yaml
- repo: https://github.com/sik8h/godot-save-doctor
  rev: main
  hooks:
    - id: godot-save-doctor
      args: [--schema, schema.json, --fail-on, warning]
      files: ^saves/
```

추가 `check` 옵션은 `args`에 넣습니다. 기본값은 모든 `.json`·`.cfg`·`.tres` 파일(백업 접미사 포함, 대소문자 무관)에 매칭되므로 `files:`로 저장 픽스처 폴더로 좁히세요. 주석 있는 tsconfig 같은 무관한 JSON이 손상으로 보고될 수 있습니다. 트레이드오프 주의: `args`를 쓸 수 있어야 해서 pre-commit이 뒤에 붙이는 파일명 앞에 `--` 구분자를 넣을 수 없으므로, `--config=evil.json`처럼 옵션 형태인 파일명은 옵션으로 해석됩니다. 신뢰할 수 없는 파일명에는 이 훅을 쓰지 말고, 풀 리퀘스트 내용에는 `--`를 쓰는 위 GitHub Action을 쓰세요.

## 한계

- 텍스트 형식(JSON, ConfigFile `.cfg`, `.tres`)과 `check` 전용
  Godot 4 `store_var` 프레임을 지원합니다. 다른 바이너리
  저장(`.res`, Godot 3 바이너리 Variant 패킷, 암호화·압축 저장)은 미지원으로
  보고되며 파싱·변환하지 않습니다. 명시적으로 지정한 `.res`는
  위의 제한된 헤더 진단만 실행되며, 헤더가 정상이어도 본문이
  온전하다는 뜻은 아닙니다.
- `triage`는 후보 순위를 매길 뿐, 손상된 파일을 수리하거나 여러 파일의
  데이터를 합치지 않습니다.
- 스키마와 규칙 파일은 게임의 저장 구조를 나타냅니다.
  `init-schema --from`은 정상 샘플 저장 파일에서 스키마 초안을
  추론할 수 있지만(사용 전 검토 필요), `init-rules --from-diff`는 구/신 쌍에서 마이그레이션 규칙
  초안을 추론할 수 있습니다(`"draft": true`로 표시되며 검토
  전까지 `migrate`가 거부합니다).
- 모든 검사를 통과해도 게임 의미상 틀린 파일일 수 있습니다(예: 불가능한
  게임 상태에 있는 정상 범위 숫자). 스키마가 이 위험을 줄이지만
  없애지는 못합니다.
- Windows에서는 긴 경로 지원이 Python에 활성화되지 않은 경우
  고전적인 260자 제한을 넘는 경로를 열지 못할 수 있습니다.
  깊은 저장 폴더에서 사용법 오류가 나면 경로를 줄이거나 긴 경로를
  활성화하세요. 마이그레이션 출력은 원본 `.tres`(또는
  JSON/ConfigFile)가 CRLF였어도 항상 LF 줄바꿈으로 다시 씁니다.
- 실제 Windows 기기에서는 아직 검증되지 않았습니다.

## 라이선스

MIT. [LICENSE](https://github.com/sik8h/godot-save-doctor/blob/main/LICENSE)를 참조하세요.
