# SonarQube 트리아지 — PR #20 (2026-08-10)

**최종: 품질 게이트 통과.** 신규 코드 기준 위반 0 · 버그 0 · 취약점 0 · 핫스팟 0 ·
기술부채 0분 · 커버리지 91.3% · 중복 0.0%.

처음 게이트가 실패했을 때의 세 조건과 처리 경과를 남긴다.

## 1. 경과

| 단계 | New Violations | New Coverage |
|---|---|---|
| 최초 분석 | 21 | 0.0% (미배선) |
| 실질 결함 수정 | 10 | 0.0% |
| 커버리지 배선 | 4 | 88.4% |
| 복잡도 1차 분해 | 2 | 90.7% |
| 복잡도 2차 분해 | 4* | 91.0% |
| 복잡도 3차 분해 | **0** | **91.3%** |

\* 1차에서 `cli.main`의 리포트 조립을 통째로 옮긴 `_build_report`가 원래의 조건
분기를 그대로 물려받아 새 이슈로 잡혔다. 2·3차에서 소스별로 갈라 해소했다.

## 2. 커버리지 0%의 정체 — 측정한 적이 없었다

`pyproject.toml`의 test extras는 `pytest`뿐이었고, `tests.yml`은 커버리지 옵션 없이
pytest를 돌렸으며, `sonar-project.properties` 자체가 없었다. 즉 "0.00% Coverage on
New Code"는 **"테스트가 코드를 안 덮는다"가 아니라 "데이터를 받은 적이 없다"** 였다.
실측해 보니 전체 91%였고 신규 모듈도 acp 88% / kirocrew 85% / units 82%로 기준(80%)을
모두 넘었다.

배선에서 놓치기 쉬운 점: **Sonar 잡은 tests 워크플로와 별개라 그 산출물을 볼 수 없다.**
`coverage.xml`을 Sonar 잡 안에서 직접 생성해야 한다.

`sonar.sources=src` / `sonar.tests=tests`도 함께 선언했다. `research/`는 제품 코드도
테스트도 아닌 **실험 재현 기록**(FINDINGS.md의 재현 절차가 가리키는 원문)이라 어느
쪽에도 넣지 않았다.

## 3. Security Hotspots — 0건이라 조건 자체가 사라졌다

`new_security_hotspots = 0`. 신규 핫스팟이 없어 "0% Reviewed" 조건이 게이트에서
빠졌다. 초기에 "UI 수동 검토가 필요하다"고 본 것은 핫스팟이 있다는 가정 하의
판단이었고, 실제로는 처리할 대상이 없었다. (핫스팟 목록 API는 이 토큰 권한으로
403이지만, 측정값 0이 그보다 확실한 근거다.)

## 4. 규칙별 판정

| 규칙 | 건수 | 판정 | 처리 |
|---|---|---|---|
| `python:S5754` 예외 재발생 | 1 | **true positive** | 수정 — `SystemExit` 포획 제거 |
| `python:S5806` builtin 가림 | 2 | true positive | 수정 — `credits` → `turn_credits` |
| `python:S1192` 리터럴 중복 | 2 | true positive | 수정 — 상수 추출 |
| `python:S1244` 부동소수 동등 | 6 | 4 true / 2 false | 4건 `pytest.approx`, 2건 오탐 억제 |
| `python:S1172` 미사용 인자 | 1 | true positive | 수정 — 소스별 분리로 인자 소멸 |
| `python:S3776` 인지 복잡도 | 11+ | 전건 해소 | 함수 분해(§5) |

### 가장 중요했던 것 — S5754

`build_matrix`가 부분 가격표를 견디려고 `except SystemExit`을 쓰고 있었다. 그 포획은
**하류의 진짜 치명 오류까지 표 문자열로 바꿔버린다** — 이 저장소가 계속 경계해 온
조용한 실패 그 자체다. 사전 점검 `_is_priced_model()`로 대체해 예외 포획을 없앴다.
Sonar 지적이 정확했다.

### 오탐으로 억제한 것

`test_kiro_credit.py`의 두 줄은 이미 `== pytest.approx(...)` 관용구인데 Sonar가
부동소수 동등 비교로 오인한다. `# NOSONAR` + 사유 주석으로 억제했다(수정이 아니다).

## 5. 복잡도 분해 — 골든을 지키면서

`cli.main`(132) · `calibrate.calibrate`(65) · `kiro.main`(26) · `plan.build_plan`(24)을
분해했다. 방법은 **문자열을 한 글자도 바꾸지 않고 블록을 통째로 헬퍼로 옮기는 순수
추출**이다 — 리포트가 동일한 리터럴을 동일한 순서로 조립하므로 바이트 불변이 구조적으로
보장된다.

| 원래 함수 | 추출한 헬퍼 |
|---|---|
| `cli.main` | `_build_parser` `_validate_args` `_load_cal` `_load_slices` `_plan_or_exit` `_group_table` `_unit_notes` `_outlier_message` `_report_head`(+`_head_generic` `_pricing_note`) `_report_plan` `_report_sections`(+`_sections_generic` `_sections_scanner`) `_plan_json` `_money_keys` `_print_groups` `_print_pilot_notice` |
| `calibrate.calibrate` | `_cell_key` `_collect_runs` `_check_cell_units` `_cell_from` `_med` `_two_point` `_cell_or_reason` `_build_cells` `_harness_mixed` `_record_empty_cells` |
| `kiro.main` | `_build_parser` `_check_sources` `_from_sessions_jsonl` |
| `plan.build_plan` | `_score_partition` |

**매 추출마다** 전체 테스트 + petclinic 리포트 바이트 비교 + `kn-plan.json` sha256을
확인했고, 전 단계에서 통과했다: 187 passed, 리포트 diff 0,
`9bb69fd2c8257055`.
