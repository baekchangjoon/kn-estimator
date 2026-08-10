# SonarQube 트리아지 — PR #20 (2026-08-10)

품질 게이트 실패 조건 3개 중 **New Issues 21건**을 전건 트리아지한 기록이다.
나머지 두 조건(Coverage on New Code 0%, Security Hotspots Reviewed 0%)은 §3 참고.

## 1. 규칙별 판정 요약

| 규칙 | 건수 | 판정 | 처리 |
|---|---|---|---|
| `python:S5754` 예외 재발생 | 1 | **true positive** | 수정 — `SystemExit` 포획 제거 |
| `python:S5806` builtin 가림 | 2 | true positive | 수정 — `credits` → `turn_credits` |
| `python:S1192` 리터럴 중복 | 2 | true positive | 수정 — 상수 추출 |
| `python:S1244` 부동소수 동등 비교 | 5 | 3 true / 2 false | 3건 `pytest.approx`, 2건 오탐 억제 |
| `python:S3776` 인지 복잡도 | 11 | 3 true / 8 기각 | 3건 리팩터, 8건 사유와 함께 기각 |

## 2. 건별 판정

### 수정한 것

- **S5754 `cli.py:166` (CRITICAL)** — `build_matrix`가 `except SystemExit`으로
  하류 예외를 삼키고 있었다. 부분 가격표에서 다른 행이 값을 못 매기는 것만
  걸러내려던 의도였지만, 그 포획은 **하류의 진짜 치명 오류까지 표 문자열로
  바꿔버린다**(이 저장소가 경계하는 조용한 실패 그 자체). 사전 점검
  `_is_priced_model()`로 대체해 예외 포획을 없앴다. Sonar 지적이 정확했다.
- **S5806 ×2 (`acp.py`, `kirocrew.py`)** — 지역 변수 `credits`가 파이썬 빌트인을
  가렸다. `turn_credits`로 개명.
- **S1192 ×2 (`acp.py`)** — `"_kiro.dev/metadata"`·`"transcript.jsonl"`이 각각
  3회 반복. `METADATA_METHOD`·`TRANSCRIPT_NAME` 상수로 추출.
- **S1244 ×3 (`test_kiro_credit.py:132,154`)** — JSON 왕복 값이라 실제로는 정확히
  일치하지만, 규칙의 취지가 옳고 비용이 낮아 `pytest.approx`로 교체.
- **S3776 ×3 (신규 코드)** — `units.validate_pricing`(17), `kirocrew.load_slot`(28),
  `calibrate.check_pricing`(22)을 헬퍼 분리로 낮췄다.

### 오탐으로 억제한 것

- **S1244 ×2 (`test_kiro_credit.py:645,646`)** — 이미 `== pytest.approx(...)`
  관용구다. Sonar가 이 패턴을 부동소수 동등 비교로 오인한다. `# NOSONAR` +
  사유 주석으로 억제(수정이 아니다).

### 기각한 것 (사유 명시)

- **S3776 ×4 — 기존 함수** `cli.main`(133), `calibrate.calibrate`(65),
  `plan.build_plan`(24), `kiro.main`(26). 이번 PR이 손댔다는 이유로 "신규"로
  집계됐을 뿐 복잡도는 이 변경 이전부터 있었다. 특히 `cli.main`은 리포트 전
  구간을 조립하는 함수라 분해하면 **이번 PR에서 방금 검증한 골든 바이트 불변**
  (petclinic 리포트·plan.json)이 깨질 위험이 크다. 별도 리팩터 PR의 주제다.
- **S3776 ×2 — `research/kiro-credit-2026-08-10/{probe,multiturn}.py`** — 실험
  재현 스크립트다. 실측 당시 실행한 코드 그대로 보존하는 것이 이 파일들의 목적
  이므로(FINDINGS.md의 재현 절차가 이 파일을 가리킨다) 리팩터하지 않는다.
- **S3776 ×1 — `tests/fixtures/kiro_acp/stub.py`(22)** — 테스트 스텁이다. 분기가
  많은 이유는 시나리오 모드(`normal`/`no_metering`/`late_metering`/…)를 한곳에
  모아두기 위해서이고, 그 배치가 스텁의 가독성에 오히려 유리하다.
- **S3776 ×1 — `acp.py:84 pump`(34)** — 신규 코드이지만 JSON-RPC 드레인·데드라인·
  요청 폭주 방어가 한 루프에 묶인 동시성 함수다. 이번 PR에서 타임아웃 처리와
  조기 반환을 방금 수리했고(코드리뷰 #4), 분해하면 그 수리의 검증을 다시 해야
  한다. 후속 과제로 남긴다.

## 3. 게이트의 나머지 두 조건 — 구조적 미배선

- **Coverage on New Code 0% (< 80%)** — `sonar.yml`은 커버리지를 **전송하지
  않는다**(`sonar-project.properties` 없음, coverage 산출·업로드 스텝 없음).
  따라서 이 조건은 어떤 PR에서도 통과할 수 없다. 수정하려면 `coverage.xml`
  생성과 `sonar.python.coverage.reportPaths` 배선이 필요하다 — 이번 변경 범위
  밖이며 별도 PR 주제다.
- **Security Hotspots Reviewed 0% (< 100%)** — Sonar UI에서 사람이 검토 표시를
  해야 채워진다. API 조회는 이 토큰 권한으로 403이었다.

이 두 조건 때문에 **21건을 모두 고쳐도 게이트는 빨간색으로 남는다.** 이번 PR의
코드 결함이 아니라 Sonar 배선 미완성이다.
