# Kiro 크레딧 캘리브레이션 요구사항명세
> 출처(design spec): docs/superpowers/specs/2026-08-10-kiro-credit-calibration-design.md
> 실증 근거: research/kiro-credit-2026-08-10/FINDINGS.md
> 완료 정의(DoD): 커버리지 대상 요구사항이 모두 ≥1개의 통과 수용 테스트를 가짐

## 요구사항 목록

### REQ-001 — 과금 모드 판별과 단위 기록
- 유형: Functional / 우선순위: Must
- 설명: `kn-kiro`는 `model_info.rate_unit == "Credit"`이면 `plan_credit`, `model_id.lower()`에 `anthropic|claude|bedrock|us.|eu.` 중 하나가 포함되면 `bedrock_token`, 그 외 `unknown`으로 판별하고, `--cost` 값을 판별된 단위(`credit`/`usd`)로 원장에 기록한다. `unknown`이면 `cost_unit: "unknown"`을 **명시값으로** 기록한다 — 키 부재는 레거시 USD를 뜻하므로 둘을 구별할 수 없게 되기 때문이다(계획 리뷰 GPT-I2 반영). `--cost` 도움말·경고 문구에 "USD 환산" 표현을 쓰지 않는다. `--sessions-jsonl` 폴백 경로는 `model_info`가 없으므로 `--cost` 지정 시 `--cost-unit {credit,usd}`를 함께 요구한다.
- 수용기준:
  - Given `rate_unit: "Credit"` 대화와 `--cost 1.5`, When `kn-kiro` 실행, Then 원장 행에 `cost: 1.5`와 `cost_unit: "credit"`이 있고 `cost_usd` 키는 없다.
  - Given Bedrock 계열 `model_id`(rate_unit 비Credit) 대화와 `--cost 0.42`, When 실행, Then `cost_unit: "usd"`.
  - Given rate_unit도 Credit이 아니고 model_id도 위 패턴에 없는 대화와 `--cost 1.0`, When 실행, Then `cost: 1.0`과 `cost_unit: "unknown"`이 기록된다.
  - Given `--sessions-jsonl`과 `--cost` 지정, `--cost-unit` 미지정, When 실행, Then SystemExit.
  - Given `kn-kiro --help`, When 확인, Then `--cost` 설명에 "USD 환산" 문자열이 없다.
- 검증 레벨: E2E black-box

### REQ-002 — 미지정 비용은 필드 부재
- 유형: Functional / 우선순위: Must
- 설명: `--cost` 미지정 시 `cost`/`cost_usd`를 기록하지 않는다(0 기록 금지). `kn-calibrate`는 그런 run을 `measured_costs`에서 제외하되 계수는 정상 산출한다.
- 수용기준:
  - Given `--cost` 없는 실행, When `kn-kiro` 실행, Then 원장 행에 `cost`·`cost_usd` 키가 모두 없고 경고가 stderr에 출력된다.
  - Given 그 원장으로 `kn-calibrate`, When 실행, Then 셀이 산출되고 `measured_costs`가 빈 배열이다.
- 검증 레벨: E2E black-box

### REQ-003 — 원장 리더의 신규·레거시 스키마 처리
- 유형: Functional / 우선순위: Must
- 설명: `kn-calibrate`는 `cost`(+`cost_unit`)와 레거시 `cost_usd`를 모두 읽는다. 둘이 동시에 있으면 run_id를 담은 한국어 SystemExit. 필수 필드 부재는 raw traceback이 아닌 원인·run_id를 담은 SystemExit이다.
- 수용기준:
  - Given `cost`와 `cost_usd`가 함께 있는 행, When 실행, Then run_id를 담은 SystemExit.
  - Given `cost`만 있는 행(신규 스키마), When 실행, Then KeyError 없이 정상 산출.
  - Given `output_tokens`가 없는 행, When 실행, Then run_id·필드명을 담은 SystemExit.
  - Given `wall_s`가 없는 행, When 실행, Then run_id·필드명을 담은 SystemExit (필수 필드 전반의 대표 사례).
- 검증 레벨: E2E black-box

### REQ-004 — 단위 혼합 금지
- 유형: Functional / 우선순위: Must
- 설명: 한 셀에 서로 다른 `cost_unit`이 섞이면 SystemExit. `pricing.unit`과 원장 `cost_unit`이 다르면 SystemExit.
- 수용기준:
  - Given 같은 셀에 credit run과 usd run, When `kn-calibrate`, Then 두 단위와 run_id를 명시한 SystemExit.
  - Given `pricing.unit: "usd"` 캘리브레이션과 `cost_unit: "credit"` 원장, When 실행, Then SystemExit.
- 검증 레벨: E2E black-box

### REQ-005 — 크레딧 셀의 하네스 혼합은 에러
- 유형: Functional / 우선순위: Must
- 설명: `cost_unit == "credit"`인 셀에서 서로 다른 `harness`가 섞이면 SystemExit(2.2~2.5배 편향이 조용히 계수를 오염시키므로). USD 셀은 현행 경고를 유지한다.
- 수용기준:
  - Given 같은 크레딧 셀에 `harness: "kiro-acp"` run과 `"kirocrew"` run, When `kn-calibrate`, Then 두 하네스 이름을 명시한 SystemExit.
  - Given 같은 USD 셀에 서로 다른 하네스, When 실행, Then 경고만 출력되고 셀이 산출된다(현행 동작 보존).
- 검증 레벨: E2E black-box

### REQ-006 — 사람용 금액 표기의 단위 인지
- 유형: Functional / 우선순위: Must
- 설명: `kn-estimate`의 모든 금액 표기(리포트·`--groups`·매트릭스·예측구간·비용곡선)가 `pricing.unit`에 따라 `$X` 또는 `X cr`로 렌더된다. 비용곡선 줄의 고정 문자열 `USD`도 단위에 따른다.
  상시 disclaimer("절대 USD는 비보증", cli.py 312·325행)도 단위 인지형으로 바꾼다. 크레딧 리포트에는 "플랜 티어에 따라 달러 가치가 다르므로 환산하지 않는다" 캐비앗과 가격표 신뢰도(특히 output 저신뢰) 한 줄이 실린다.
- 수용기준:
  - Given 크레딧 가격표와 크레딧 셀, When `kn-estimate --groups`, Then stdout·리포트에 `cr` 표기가 있고 `$`·`USD` 문자열이 전혀 없다.
  - Given 같은 실행, When 리포트 확인, Then 환산 불가 캐비앗과 output 저신뢰 문구가 있다.
  - Given `cost_unit`이 없는(unknown) 셀, When 실행, Then 금액이 `—`로 표시되고 판정 실패 사유가 출력된다.
- 검증 레벨: E2E black-box

### REQ-007 — 기계용 JSON의 단위 정직성과 골든 불변
- 유형: Functional / 우선순위: Must
- 설명: `unit == "usd"`면 `kn-plan.json`이 현행 키(`total_cost_usd`·`est_cost_usd`)를 그대로 쓰고 `cost_unit` 키를 방출하지 않는다(골든 바이트 불변). 그 외 단위면 `total_cost`·`est_cost` + 최상위 `cost_unit`을 방출한다.
- 수용기준:
  - Given 크레딧 셀, When 실행, Then plan.json에 `total_cost`와 `cost_unit: "credit"`이 있고 `total_cost_usd`가 없으며, `chunks[]`에 `est_cost`가 있고 `est_cost_usd`가 없다.
  - Given 동봉 USD 번들과 petclinic SUT, When 문서화된 기준 명령 실행, Then stdout이 `N=18 chunks=3 k_avg=6.0 est=$21.18`이고 kn-plan.json sha256이 기존 골든과 일치한다.
- 검증 레벨: E2E black-box (SUT 부재 시 skip)

### REQ-008 — ACP 라이브 러너의 계측
- 유형: Functional / 우선순위: Must
- 설명: `kn-kiro-acp`는 `KIRO_CLI_BIN`(기본 `kiro-cli`) `acp`를 JSON-RPC로 구동해 프롬프트 파일의 각 줄을 한 턴으로 실행하고, 턴별 credits·contextUsagePercentage·turnDurationMs·응답 텍스트를 수집해 transcript·원장 행·`turns.json`을 만든다. 마지막 metadata 프레임의 값을 채택한다.
- 수용기준:
  - Given 3줄 프롬프트와 3턴 프레임을 내보내는 ACP 스텁, When `kn-kiro-acp --yes`, Then transcript 3행, 원장 `cost`=프레임 credits 합·`cost_unit: "credit"`·`harness: "kiro-acp"`, `turns.json`에 턴별 `{credits, ctx_tokens, out_tokens, wall_ms}`.
  - Given 한 턴에 metadata 프레임이 여러 개이고 마지막에만 credits가 실린 스텁, When 실행, Then 마지막 프레임 값이 채택된다.
- 검증 레벨: E2E black-box (스텁 주입)

### REQ-009 — metering 미수신은 실패
- 유형: Functional / 우선순위: Must
- 설명: 텍스트는 받았으나 metadata를 한 번도 받지 못하면 grace를 1회 2배 연장해 재드레인하고, 그래도 없으면 "metering"을 포함한 SystemExit. `cost=0` 원장 행을 만들지 않는다.
- 수용기준:
  - Given metadata를 내보내지 않는 스텁, When 실행, Then "metering"을 담은 SystemExit이고 원장 파일에 행이 추가되지 않는다.
  - Given 최초 grace 창을 넘겨 연장된 창 안에서 metadata를 내보내는 스텁, When 실행, Then SystemExit 없이 정상 완료된다.
- 검증 레벨: E2E black-box

### REQ-010 — 실행 안전장치
- 유형: Functional / 우선순위: Must
- 설명: 실크레딧 소비 전 턴 수를 출력하고 확인을 받는다. 비대화형에서 `--yes` 없으면 진행하지 않고 SystemExit. `--timeout`(전체 실행 기준, 기본 600초) 만료·하위 프로세스 조기 종료·클라이언트발 요청 폭주(상한 1000 초과)는 각각 사유를 담은 SystemExit이며 하위 프로세스를 종료한다.
- 수용기준:
  - Given 비대화형 stdin과 `--yes` 없음, When 실행, Then SystemExit이고 프롬프트 대기가 없다.
  - Given 응답하지 않는 스텁과 짧은 `--timeout`, When 실행, Then SystemExit이고 하위 프로세스가 남지 않는다.
  - Given 즉시 종료하는 스텁, When 실행, Then stderr 앞부분을 포함한 SystemExit.
  - Given id 있는 요청을 상한(1000)을 넘겨 보내는 스텁, When 실행, Then `-32601` 자동 응답 후 SystemExit.
  - Given 같은 `run_id` 산출물이 이미 있는 상태, When `--force` 없이 실행, Then SystemExit이고 기존 파일이 변경되지 않는다.
  - Given 실행 중 SIGTERM 수신, When 처리, Then 하위 프로세스가 종료되고 비정상 종료 코드로 나간다.
- 검증 레벨: E2E black-box (스텁 주입)

### REQ-011 — kirocrew 원장에서 크레딧 취득
- 유형: Functional / 우선순위: Should
- 설명: `kn-kiro --kirocrew-slot <슬롯>`은 `$KIROCREW_HOME`(또는 `--kirocrew-dir`)의 일별 샤드에서 그 슬롯의 `provider == "acp" and phase == "per_turn"` 레코드를 시간순으로 모아 credits 합·context_used·duration_ms로 원장 행과 transcript를 만든다. `harness: "kirocrew"`, `out_missing: true`.
- 수용기준:
  - Given 3턴 레코드를 가진 슬롯 픽스처, When 실행, Then 원장 `cost`=credits 합, `harness: "kirocrew"`, `out_missing: true`, transcript 3행.
  - Given 존재하지 않는 슬롯, When 실행, Then 가용 슬롯 목록을 담은 SystemExit.
  - Given 같은 슬롯이 두 날짜 샤드에 걸친 픽스처, When 실행, Then 경고를 내고 전 구간을 하나의 run으로 집계한다.
  - Given 파싱 불가 줄이 섞인 샤드, When 실행, Then 그 줄을 건너뛰고 건수를 보고한다.
  - Given 생성된 transcript, When `kn-calibrate` 입력으로 사용, Then 행마다 `type: "assistant"`·고유 `message.id`·usage 3필드를 갖춰 정상 처리되고 `output_tokens: 0`이 기록된다.
- 검증 레벨: E2E black-box

### REQ-012 — 출력 미측정 셀의 과소추정 고지
- 유형: Functional / 우선순위: Must
- 설명: `out_missing`은 셀의 run 중 하나라도 참이면 셀도 참으로 집계되며(any), 원장→셀→리포트로 전파되고, `kn-estimate`가 그 셀을 쓰면 "출력 미측정 — 실제보다 과소추정"과 ACP 라이브 러너 권고를 stdout·리포트에 낸다.
- 수용기준:
  - Given `out_missing: true` 셀을 가진 캘리브레이션, When `kn-estimate`, Then stdout과 리포트에 과소추정 캐비앗이 있다.
- 검증 레벨: E2E black-box

### REQ-013 — 크레딧 가격표와 `--pricing`
- 유형: Functional / 우선순위: Must
- 설명: `pricing`은 모델별 `cache_read_mult`/`cache_write_mult` 오버라이드와 최상위 `unit`을 지원한다(둘 다 선택, 기본이 현행). `--pricing <파일|이름>`은 `kn-estimate`와 `kn-calibrate` 양쪽에 둔다. `kn-estimate`에서는 캘리브레이션의 `pricing`을 덮어쓰며, 동시 지정 시 리포트 머리말에 그 사실을 표기한다. 동봉 `pricing-kiro-credit.json`은 `input: 15.5`, `output: 90.0`, `cache_read_mult: 1.0`, `cache_write_mult: 0.0`과 필드별 신뢰도(`confidence`)를 담는다.
- 수용기준:
  - Given 동봉 크레딧 가격표, When 로드, Then `input × cache_read_mult / 1e6 == 1.55e-05`이고 `output / 1e6 == 9.0e-05`이다.
  - Given `--calibration`과 `--pricing` 동시 지정, When 실행, Then `--pricing` 값이 쓰이고 리포트 머리말에 표기된다.
  - Given 모델별 `cache_read_mult`가 없는 가격표, When 계수 산출, Then 전역 기본값이 쓰이고, 있으면 오버라이드가 쓰인다.
  - Given `kn-calibrate --pricing <크레딧표>`와 credit 원장, When 실행, Then 산출 파일의 `pricing.unit`이 `credit`이다.
  - Given `kn-calibrate --pricing <USD표>`와 credit 원장, When 실행, Then 단위 불일치 SystemExit.
- 검증 레벨: E2E black-box + 단위 테스트

### REQ-014 — 모델명 제약 해제
- 유형: Functional / 우선순위: Must
- 설명: `kn-kiro`·`kn-estimate`의 `--model`은 자유 문자열이다. `kn-estimate`는 선택 모델이 `pricing`에 없으면 가용 키를 나열한 SystemExit을 낸다. **컨텍스트 창**은 `pricing[model].context_window`를 우선 사용하고, 그것도 `MODEL_CONTEXT_WINDOW`도 없으면 SystemExit이다(미지 모델을 조용히 1M으로 가정하지 않는다 — 실측상 ACP 창은 200K, chat 창은 1M로 다르다).
- 수용기준:
  - Given `--model kiro-default`와 `context_window: 200000`을 가진 가격표, When 실행, Then 정상 동작하고 유효 W_hard가 180,000이다.
  - Given `pricing`에 없는 모델명, When 실행, Then 가용 키를 나열한 SystemExit.
  - Given 가격표에는 있으나 `context_window`가 없고 `MODEL_CONTEXT_WINDOW`에도 없는 모델, When 실행, Then SystemExit.
- 검증 레벨: E2E black-box

### REQ-015 — `--check-pricing` 진단
- 유형: Functional / 우선순위: Should
- 설명: `kn-calibrate --check-pricing <runs-dir>`는 `turns.json`들에서 q_in·q_out을 회귀해 기울기·R²·동봉 대비 편차를 출력하고, 편차가 ±25%를 넘으면 경고한다. q_in은 `out_tokens`가 전체 중앙값 이하인 턴만으로 credits를 `ctx_tokens`에 단변량 회귀하고, q_out은 그 적합의 잔차를 `out_tokens`에 회귀한다. 각 회귀는 표본 4개 미만이거나 설명변수 분산이 0이면 산출을 생략하고 사유를 출력한다. `turns.json`이 없는 run 디렉터리는 건너뛰고 건수를 보고한다. 계수·캘리브레이션 파일은 변경하지 않는다.
- 수용기준:
  - Given 알려진 기울기로 합성한 `turns.json`, When 실행, Then 그 기울기와 R²가 출력되고 출력 파일이 생성·변경되지 않는다.
  - Given 동봉 대비 30% 벗어난 합성 데이터, When 실행, Then 경고가 출력된다.
  - Given 표본 3개뿐인 `turns.json`, When 실행, Then 산출을 생략하고 사유를 출력한다.
  - Given `turns.json`이 없는 run 디렉터리가 섞인 경우, When 실행, Then 건너뛴 건수가 보고된다.
- 검증 레벨: E2E black-box

### REQ-016 — 문서 동기화
- 유형: Functional (문서) / 우선순위: Must
- 설명: CALIBRATION.md(Kiro 절 개편 — 경로별 신뢰도, 하네스 분리 계약, 버전업 시 수동 스모크 절차), CONCEPTS.md(과금 단위 문단), README 한/영(옵션·근거 문헌에 FINDINGS 링크), HANDOFF(기능·기준선)를 갱신한다.
- 수용기준:
  - Given 저장소, When 문서 검사 테스트, Then CALIBRATION.md에 `kn-kiro-acp`·하네스 분리 문구·버전업 시 수동 스모크 절차가 있고, README 한/영이 FINDINGS.md를 링크하고 `--pricing` 옵션 행을 가지며, CONCEPTS.md에 과금 단위 문단이 있고, HANDOFF.md에 이번 기능 줄이 있다.
- 검증 레벨: integration

### REQ-017 — 단위별 반올림 정밀도
- 유형: Non-functional / 우선순위: Must
- 설명: 금액 반올림 자릿수를 단위별로 둔다 — `usd`는 2자리(현행 유지, 골든 불변), 그 외 단위는 4자리. 크레딧은 0.03~0.40 규모라 2자리 양자화가 최대 16.7% 오차이고 작은 값이 0.00으로 붕괴한다.
- 수용기준:
  - Given 0.0294 크레딧 run이 포함된 크레딧 원장, When `kn-calibrate`, Then `measured_costs`에 `0.0294`가 4자리로 보존된다.
  - Given 동봉 USD 번들, When 재생성, Then `measured_costs`가 2자리로 유지되어 파일이 바이트 불변이다.
- 검증 레벨: E2E black-box

## 추적 매트릭스

| REQ-ID | 요구사항 | 수용 테스트 (tests/test_kiro_credit.py, 별도 표기 제외) | Level | Status |
|--------|----------|------|-------|--------|
| REQ-001 | 과금 모드 판별·단위 기록 | test_req001_credit_unit, test_req001_usd_unit, test_req001_unknown_unit, test_req001_sessions_jsonl_requires_unit, test_req001_help_has_no_usd_wording | E2E | 🟢 green |
| REQ-002 | 미지정 비용 필드 부재 | test_req002_no_cost_field, test_req002_calibrate_empty_measured | E2E | 🟢 green |
| REQ-003 | 원장 리더 스키마 | test_req003_both_cost_keys, test_req003_new_schema_only, test_req003_missing_field, test_req003_missing_wall_s | E2E | 🟢 green |
| REQ-004 | 단위 혼합 금지 | test_req004_mixed_units_cell, test_req004_pricing_unit_mismatch | E2E | 🟢 green |
| REQ-005 | 크레딧 셀 하네스 혼합 에러 | test_req005_credit_harness_mixed_errors, test_req005_usd_harness_mixed_warns | E2E | 🟢 green |
| REQ-006 | 사람용 단위 표기 | test_req006_report_renders_credits, test_req006_credit_caveats, test_req006_unknown_unit_omits_money | E2E | 🟢 green |
| REQ-007 | JSON 단위·골든 | test_req007_plan_json_credit_keys, test_req007_usd_golden_unchanged (SUT 부재 시 skip) | E2E | 🟢 green |
| REQ-008 | ACP 러너 계측 | test_req008_acp_three_turns, test_req008_last_frame_wins | E2E | 🟢 green |
| REQ-009 | metering 미수신 실패 | test_req009_no_metering_exits, test_req009_late_metering_recovers | E2E | 🟢 green |
| REQ-010 | 실행 안전장치 | test_req010_noninteractive_requires_yes, test_req010_timeout, test_req010_early_exit, test_req010_request_cap, test_req010_existing_run_preserved, test_req010_sigterm_cleanup | E2E | 🟢 green |
| REQ-011 | kirocrew 원장 | test_req011_kirocrew_slot, test_req011_unknown_slot, test_req011_multi_date_warns, test_req011_broken_lines_reported, test_req011_transcript_calibrates | E2E | 🟢 green |
| REQ-012 | 과소추정 고지 | test_req012_out_missing_caveat | E2E | 🟢 green |
| REQ-013 | 가격표·--pricing | test_req013_bundled_pricing_arithmetic, test_req013_pricing_overrides_calibration, test_req013_mult_fallback_and_override, test_req013_calibrate_pricing_unit, test_req013_calibrate_unit_mismatch | E2E+unit | 🟢 green |
| REQ-014 | 모델명 자유화 | test_req014_free_model_name, test_req014_unknown_model_lists_keys, test_req014_missing_context_window_exits | E2E | 🟢 green |
| REQ-015 | --check-pricing | test_req015_check_pricing_reports, test_req015_check_pricing_warns_on_deviation, test_req015_small_sample_skipped, test_req015_missing_turns_reported | E2E | 🟢 green |
| REQ-016 | 문서 동기화 | test_req016_docs_synced | integration | 🟢 green |
| REQ-017 | 반올림 정밀도 | test_req017_credit_precision, test_req017_usd_precision_unchanged | E2E | 🟢 green |

Coverage: 17/17 green (100%) — target 100% (대상: Must 15건 + Should 2건(REQ-011·015, 미연기). REQ-007의 골든 항목은 SUT 보유 환경 기준이며 CI에서는 skip 허용)

> 리뷰 반영: 3-벤더 28건 전 건 수용. 설계로 역전파된 항목은 design spec §13에 있다(모델별 컨텍스트 창, kn-calibrate 가격표, 반올림 정밀도, 시그널 정리, bedrock 판별 패턴, 실DB 스키마 확인).
