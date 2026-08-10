# Kiro 크레딧 캘리브레이션 설계 — 과금 단위 정직성 + 크레딧 실측 (2026-08-10)

> 상태: 3-벤더 리뷰 반영 완료 (Claude sonnet ×2 + Gemini 3.6 Flash; GPT 슬롯은 CLI
> 중단으로 Sonnet 폴백 — 벤더 다양성 미달성). 18건 전 건 수용, §12.
> 실증 근거: `research/kiro-credit-2026-08-10/FINDINGS.md` (실기기 실측, 4.27 cr 소비)
> 선행 조사: token-stats 저장소(`docs/kiro-calibration-methodology.md`, `tokenstats/core/acp_runner.py`)

## 1. 배경 — 지금 무엇이 틀렸나

kn-estimator는 비용을 항상 **USD**로 계산한다. 셀 계수(S0/τ/δ/out)에 캘리브레이션
파일의 `pricing`(Anthropic 리스트가)을 곱하는 구조다(`model.simulate_chunk`,
`plan.cost_coefficients`). `kn-kiro`로 Kiro 세션을 원장에 넣으면 그 계수도 같은
경로를 타므로, **Kiro 구독 크레딧(plan_credit) 사용자에게 "Anthropic API였다면
얼마"라는 무의미한 금액이 절대값으로 제시된다.** 상대 비교는 여전히 유효하지만
절대 금액은 범주 오류다.

동시에 `kn-kiro`는 비용을 **사용자 수기 입력(`--cost`)** 에 의존하고, 미지정 시
`cost_usd=0`으로 기록한다. 그리고 **ACP(kirocrew 경유) 세션은 `conversations_v2`에
저장되지 않으므로 `kn-kiro`가 아예 보지 못한다.**

## 2. 실증 결과가 바꾼 것 (요약 — 상세는 FINDINGS.md)

턴별 크레딧이 누적 컨텍스트에 거의 정비례한다:

```
credits_turn ≈ q_in × 누적_컨텍스트_토큰 + q_out × 출력_토큰
q_in ≈ 1.55e-05 cr/token   (독립 2회 실행, R² ≥ 0.9999, 기울기 1.5% 이내 일치)
q_out ≈ 0.9e-04 cr/token   (입력의 약 5~6배 — 단일 대비·무반복, 신뢰도 낮음)
턴당 고정분 ≤ 0.005 cr
```

> **2026-08-10 후속 실측으로 범위 확장.** 아래의 "3.6K~25K" 한계는 이후 실험 5
> (FINDINGS.md §3)에서 **5K~171K**(창 200K의 2.5%~85%)로 넓혀졌다 — 독립 4회 실행,
> 기울기 편차 1.1%, R² ≥ 0.9999. 아래 문단의 **측정 조건**(신규 텍스트 주입) 관련
> 유보는 그대로 유효하고, 구간에 관한 유보만 해소됐다.

**측정 조건과 외삽 한계(리뷰 F-I1 반영).** 위 값은 컨텍스트 3.6K~25K 구간에서,
턴마다 **압축되지 않는 신규 텍스트를 프롬프트로 주입**해 얻었다. kn-estimator의
실제 워크로드(엔드포인트별 테스트 생성)는 도구 호출·파일 읽기로 컨텍스트가
불규칙하게 자라고 같은 파일을 다시 참조하기도 한다 — 그 조건에서 q_in이 더 낮을
수 있음을 FINDINGS.md §5가 명시한다. 따라서 아래 두 결론의 지위를 구분한다:

1. **구조적 결론(높은 신뢰)**: 턴별 크레딧이 누적 컨텍스트에 **단조 증가**하며
   1차에 가깝다 → 컨텍스트가 턴 수에 비례해 자라는 한 총액은 K에 2차다.
   kn-estimator의 전제를 Kiro에서 반증하는 증거는 없다.
2. **수치적 결론(조건부)**: q_in = 1.55e-05은 **위 측정 조건의 값**이다. 임의
   워크로드에 그대로 쓰면 안 되며, 사용자는 자기 파일럿으로 재확인해야 한다
   (§7.3의 `--check-pricing`이 그 절차다).

**설계상 함의.** 크레딧 구조는 기존 3항 비용식에 사상된다. 기존 식
`cost = P_cache_read·Σ(τ_i·C) + P_cache_write·(S0+Σδ) + P_out·Σout`에서
`Σ(τ_i·C)`가 곧 "누적 컨텍스트 토큰 총합"이므로, **가격표만 크레딧 단가로 바꾸면**
시뮬레이션·K*·비용곡선·그룹 편성이 무수정으로 동작한다. Kiro에는 별도 캐시 쓰기
단가가 없으므로 `cache_write_mult = 0`이다. 즉 이 작업의 본질은 **새 비용 모델이
아니라 "단위와 가격표의 일반화"** 다.

`cache_write_mult = 0`이 하류를 퇴화시키지 않음은 코드로 확인했다:
`plan.k_stars`의 `c = P_cr·tau_ep·delta_ep/2`는 write 항과 무관하고,
`build_plan`의 `budget_soft`는 토큰 기반이라 가격과 독립이다.

## 3. 범위

| 항목 | 내용 | 우선순위 |
|---|---|---|
| **A** 과금 단위 정직성 | 과금 모드 자동 인지 + 크레딧/USD 단위를 원장→캘리브레이션→리포트·JSON 전 구간에서 일관 표기, 혼합 금지 | Must |
| **B** 크레딧 자동 취득 | ACP 라이브 러너로 파일럿을 직접 구동해 턴별 크레딧·컨텍스트·출력 실측 | Must |
| **C** ACP 세션 커버리지 | kirocrew 원장(턴별 credits 영속)에서 크레딧을 읽어 기존 ACP 실행을 원장화 | Should |
| **D** 크레딧 네이티브 계수 | 크레딧 단가표 + 크레딧 셀의 계수·리포트 렌더 + 사용자 재확인 절차 | Must |

비범위: 크레딧→USD 환산(플랜 티어 의존, §9 D1), 서브에이전트 하위 귀속, kirocrew
패키지 의존, Bedrock 리전 서차지.

## 4. A — 과금 단위 정직성

### 4.1 판별과 `--cost` 의미 재정의

`conversations_v2`의 `model_info.rate_unit == "Credit"` → `plan_credit`.
그 외 `model_id`가 구체 Anthropic/Bedrock 모델처럼 보이면 `bedrock_token`
(이때 Anthropic 리스트가가 실제 달러에 근사하므로 **기존 USD 경로가 정당하다**),
판정 불가면 `unknown`. 판별은 `kn-kiro`가 이미 읽는 `model_info`만으로 가능하다.

**sqlite 경로는 크레딧을 실측할 수 없다(리뷰 C-I5).** `conversations_v2`에는
크레딧이 없고 `kiro-cli`가 종료 시 stderr footer에 총액 1줄을 낼 뿐이다. 따라서:

- `kn-kiro`(sqlite)의 `--cost`는 **단위 중립 스칼라**로 재정의한다 — 도움말·경고
  문구에서 "USD 환산"을 제거하고, 판별된 과금 모드에 따라 그 값을 credit 또는 usd로
  기록한다. 사용자가 footer에서 읽은 크레딧을 그대로 넣는 경로다.
- 미지정 시에는 **`cost` 필드를 아예 기록하지 않는다**(0 기록 금지 — 0은 "공짜"라는
  거짓 측정이다). kn-calibrate는 `cost` 없는 run을 `measured_costs`에서 제외하고
  계수는 정상 산출한다(비용은 밴드에만 쓰이므로).
- 크레딧 **실측**은 §5(ACP 라이브)와 §6(kirocrew 원장) 경로에서만 가능하다.

### 4.2 원장 스키마 확장과 리더 변경

원장 행에 `cost` + `cost_unit`을 도입한다. 기존 `cost_usd`는 **레거시 별칭**으로
계속 읽되(= `cost_unit: "usd"`), 신규 기록은 하지 않는다.

```jsonc
{"run_id": "...", "label": "analyze", "model": "kiro-default",
 "role": "run_total", "n": 8, "rep": 1, "gate": "pass",
 "cost": 1.3175, "cost_unit": "credit",      // ← 신규 (없을 수도 있음: §4.1)
 "output_tokens": 412, "wall_s": 27,
 "harness": "kiro-acp", "out_approx": true}
```

**`calibrate.py` 변경 지점(리뷰 C-I2 — 현재 `r["cost_usd"]` 대괄호 직접 접근이라
신규 스키마에서 raw KeyError로 죽는다):**

```python
has_new, has_legacy = "cost" in r, "cost_usd" in r
if has_new and has_legacy:
    raise SystemExit(f"원장 run {r.get('run_id','?')}: cost와 cost_usd가 함께 있다 …")
cost = r.get("cost", r.get("cost_usd"))          # 둘 다 없으면 None (밴드에서 제외)
unit = r.get("cost_unit", "usd" if has_legacy else None)
```

`output_tokens`·`wall_s` 등 다른 필수 필드도 같은 방식으로 부재 시 원인·run_id를
담은 SystemExit으로 통일한다.

### 4.3 혼합 금지

- **단위 혼합(에러)**: 한 셀의 run들이 서로 다른 `cost_unit`이면 SystemExit.
  크레딧과 달러의 합은 무의미하다.
- **파일 수준(에러)**: `pricing.unit`(기본 `"usd"`)과 원장 `cost_unit`이 다르면
  SystemExit.
- **하네스 혼합(리뷰 F-I3 — 기존 서술 정정)**: 현행 `calibrate.py`의
  mixed-harness는 **stderr 경고일 뿐 계산을 멈추지 않으며 오염된 계수가 그대로
  산출된다.** kirocrew는 kiro-cli 직접 대비 2.2~2.5배 편향(token-stats 실측)이라
  "그럴듯하게 틀린" 계수를 조용히 만든다. 따라서 **`cost_unit == "credit"`인 셀에
  한해 하네스 혼합을 SystemExit으로 승격**한다. USD 셀은 현행 경고를 유지한다
  (동봉 번들 재생성 바이트 불변 보장).

### 4.4 표기 — 사람용과 기계용 모두

- **사람용**: `cli.py`의 통화 리터럴 `$`는 최소 7곳(336·338·360·422·441·446·448행)에
  하드코딩돼 있다. 이를 헬퍼 하나로 통합한다:
  `fmt_money(value, unit) -> "$12.34" | "12.34 cr"`. 비용 곡선 줄의 고정 문자열
  `"…(셀 합성, 단일 청크·평균 w 기준, USD)"`의 `USD`도 단위 인지형으로 바꾼다.
- **기계용(리뷰 G-I1)**: `kn-plan.json`과 `build_plan`/`simulate_chunk`의 반환
  키가 `total_cost_usd`·`est_cost_usd`·`cost_usd`다. 크레딧 값을 이 키에 담으면
  소비자가 달러로 오독한다. **단위 조건부 키 방출**로 해결한다 — `unit == "usd"`면
  현행 키를 그대로 써(동봉 번들·골든 바이트 불변), 그 외 단위면 `total_cost`·
  `est_cost` + 최상위 `cost_unit`을 방출한다. 이는 저장소가 이미 `out_approx`에
  쓴 조건부 키 방출 관례와 같다.
- 단위 미상(`unknown`)은 금액 열 자체를 생략하고 사유를 남긴다.

## 5. B — ACP 라이브 러너 (`kn-kiro-acp`)

새 콘솔 스크립트. `kiro-cli acp`를 JSON-RPC(stdlib)로 구동해 파일럿을 **직접
실행하면서** 계측한다. 사후 복원이 아니라 실측이라 충실도가 가장 높다.

```bash
kn-kiro-acp --prompts prompts.txt --label analyze --n 8 --rep 1 --yes \
            [--gate pass] [--runs-dir runs/] [--ledger run_ledger.jsonl] \
            [--model kiro-default] [--timeout 600] [--grace 3] \
            [--context-window 200000]
```

- `--prompts <파일>`: 한 줄에 프롬프트 하나(빈 줄·`#` 무시). 각 줄이 한 턴.
  **실제 크레딧을 소비하므로** 턴 수를 출력하고 `--yes` 없으면 확인을 받는다.
  비대화형(stdin이 tty 아님)에서 `--yes` 없이 실행하면 진행하지 않고 SystemExit —
  CI에서 프롬프트에 걸려 멈추는 일을 만들지 않는다.
- 실행 바이너리는 **`KIRO_CLI_BIN` 환경변수로 오버라이드 가능**하게 한다(기본
  `kiro-cli`) — 테스트가 스텁을 주입하는 경로다(리뷰 C-I8).
- 프로토콜: `initialize`(`protocolVersion: "2025-08-22"` 문자열, 파일·터미널 미광고)
  → `session/new` → 턴마다 `session/prompt`.
- 턴 종료 시 `_kiro.dev/metadata`에서 `meteringUsage[unit=="credit"].value`,
  `turnDurationMs`, `contextUsagePercentage`를 취한다. **프레임이 여러 개 오고
  마지막에만 credits/turnDuration이 실린다** — 응답 수신 후 `--grace`(기본 3초)
  동안 후행 프레임을 드레인하고, `turnDurationMs`를 본 뒤 큐가 비면 조기 반환한다.
  `credits > 0`을 종료 신호로 쓰지 않는다(0도 정상값).
- **유예 만료 대응(리뷰 G-I5)**: grace 안에 metering이 안 오면 즉시 실패로 단정하지
  않고 grace를 1회 2배로 연장해 재드레인한다. 그래도 없으면 SystemExit.
- **metadata 미수신은 실패다.** `credits=0`으로 조용히 기록하지 않는다.
- 에이전트가 보내는 id 있는 요청에는 즉시 `-32601`로 응답하고, 자동 응답 횟수에
  상한(1000)을 둔다. 하위 프로세스가 조기 종료하면 stderr 앞부분을 포함해 SystemExit.

산출:
- `runs/<run_id>/transcript.jsonl` — 턴당 1행,
  `usage.cache_read_input_tokens = round(ctx_pct/100 × context_window)`.
- 원장 1행 — `cost` = 턴별 credits 합, `cost_unit: "credit"`,
  `output_tokens` = 응답 텍스트 bytes/4 합(`out_approx: true`),
  `wall_s` = `turnDurationMs` 합/1000, `harness: "kiro-acp"`.
- `runs/<run_id>/turns.json` — 턴별 `{credits, ctx_tokens, out_tokens, wall_ms}`.
  **턴별 `out_tokens`를 포함한다**(리뷰 F-I2) — `--check-pricing`이 q_out도
  회귀할 수 있어야 하기 때문이다. kn-calibrate는 이 파일을 읽지 않는다.

## 6. C — kirocrew 원장에서 크레딧 취득

이미 kirocrew로 돌린 실행을 원장화하는 경로. kirocrew는 턴별 credits를
`$KIROCREW_HOME`(기본 `~/.kiro/crew`)의 `usage/tokens/YYYY-MM-DD.jsonl`에
영속한다(`{_type:"tokens", ts, slot, provider, credits, context_used,
context_window, duration_ms, phase, ...}`; provider `acp`는 토큰 필드가 항상 0).

```bash
kn-kiro --kirocrew-slot grb3cal2 [--kirocrew-dir <경로>] --label analyze --n 8 ...
```

- 지정 슬롯의 `provider == "acp" and phase == "per_turn"` 레코드를 시간순으로 모아
  턴 스트림을 만든다. credits 합 → `cost`(`cost_unit: "credit"`),
  `context_used` → 트랜스크립트 컨텍스트, `duration_ms` 합 → `wall_s`,
  `harness: "kirocrew"`.
- 슬롯이 없으면 가용 슬롯 목록과 함께 SystemExit.
- **출력 토큰을 얻을 수 없다 → 체계적 과소추정(리뷰 G-I2).** 실험 4에서 출력은 한
  턴 크레딧의 상당 부분(짧은 출력 0.036 → 300단어 0.077, 약 2배)을 차지했다.
  `output_tokens = 0`이면 `out_env/out_ep`가 0으로 적합되고 `P_out·Σout` 항이
  사라져 **크레딧을 체계적으로 과소추정한다.** 따라서:
  - 원장 행에 `out_missing: true`를 기록하고, `kn-calibrate`가 이를 셀로 전파한다.
  - `kn-estimate`는 그런 셀을 쓸 때 리포트·stdout에 **"출력 미측정 — 실제보다
    과소추정"** 캐비앗을 내고 §5의 ACP 라이브 러너를 권고한다.
  - 이 경로는 **진단용**이며 정밀 캘리브레이션 경로가 아님을 문서에 명시한다.
- **하네스 분리**: kirocrew는 턴마다 고정 컨텍스트(약 55K chars)를 주입해 kiro-cli
  직접 대비 2.2~2.5배 크레딧을 쓴다. `kiro-acp`와 `kirocrew`는 다른 harness이며,
  §4.3에 따라 크레딧 셀에서 이 혼합은 **에러**다.

## 7. D — 크레딧 네이티브 계수

### 7.1 가격표 일반화

`pricing`에 두 가지를 더한다(둘 다 선택, 기본값이 현행 동작):

```jsonc
"pricing": {
  "unit": "credit",                                 // 기본 "usd"
  "kiro-default": {"input": 15.5, "output": 90.0,   // 단위/1M 토큰
                   "cache_read_mult": 1.0,          // 모델별 오버라이드(선택)
                   "cache_write_mult": 0.0},
  "cache_write_mult": 2.0, "cache_read_mult": 0.1   // 전역 기본(현행)
}
```

`model.simulate_chunk`·`plan.cost_coefficients`는 배수를 읽을 때
`p.get("cache_read_mult", cal["pricing"]["cache_read_mult"])` 형태로 바꾼다 —
**동봉 USD 번들은 오버라이드가 없으므로 소비 측 동작이 바이트 불변이다.**

**환산 검산(리뷰 C-I1 — 초안의 10배 오류 정정):**

| 실측 | 가격표 표현 | 검산 |
|---|---|---|
| q_in = 1.55e-05 cr/token | `input: 15.5`, `cache_read_mult: 1.0` | 15.5 × 1.0 / 1e6 = **1.55e-05** ✓ |
| q_out = 0.9e-04 cr/token | `output: 90.0` | 90.0 / 1e6 = **9.0e-05** ✓ |
| 캐시 쓰기 단가 없음 | `cache_write_mult: 0.0` | 0 ✓ |

### 7.2 동봉 크레딧 가격표

`src/kn_estimator/data/pricing-kiro-credit.json`을 동봉한다. **가격표만** 담으며
셀은 사용자가 자기 파일럿으로 채운다 — 계수(S0/τ/δ/out)는 작업·하네스의 함수라
이전 불가하고, 가격표는 과금 구조라 이전 가능하다(§9 D6).

필드 단위 신뢰도를 파일에 명시한다(리뷰 F-I2):

```jsonc
{"unit": "credit",
 "source": "research/kiro-credit-2026-08-10/FINDINGS.md — kiro-cli 2.16.2, plan_credit,
            컨텍스트 3.6K~25K, 필러 주입 조건",
 "confidence": {"input": "high — 독립 2회 R²≥0.9999, 기울기 1.5% 이내 일치",
                "output": "low — 단일 대비·무반복, ±수십% 가능"},
 "kiro-default": {"input": 15.5, "output": 90.0,
                  "cache_read_mult": 1.0, "cache_write_mult": 0.0}}
```

`--pricing <파일|이름>`은 **`kn-estimate`에만** 둔다(리뷰 G-I3). `--calibration`이
가진 `pricing` 블록을 이 값으로 **덮어쓴다**. 둘 다 지정되면 `--pricing`이 우선하며
그 사실을 리포트 머리말에 명시한다. `kn-calibrate`에는 두지 않는다 — 계수 산출은
가격과 무관하기 때문이다(가격은 소비 시점에만 곱해진다).

**모델명 제약 해제(리뷰 C-I3)**: 현재 `kn-kiro`·`kn-estimate`의 `--model`은
`choices=["sonnet","opus","haiku"]`로 고정돼 `kiro-default`를 거부한다. 이를
자유 문자열로 열되, `kn-estimate`는 선택 모델이 `pricing`에 없으면 가용 키를
나열한 SystemExit을 낸다(조용한 KeyError 금지).

### 7.3 사용자 재확인 절차 — `--check-pricing`

`kn-calibrate --check-pricing <runs-dir>`는 `turns.json`들의 턴별
`(credits, ctx_tokens, out_tokens)`로 q_in·q_out을 회귀해 기울기·R²·**동봉 가격표
대비 편차**를 출력한다. 계수를 자동으로 덮어쓰지 않는다(진단 전용). 편차가 임계
(기본 ±25%)를 넘으면 경고하고 `--pricing`으로 자기 값을 쓰라고 안내한다 —
§2의 "수치적 결론은 조건부"를 사용자가 자기 워크로드에서 닫는 절차다.

## 8. 리포트·문서 영향

- 금액 표기는 `fmt_money`로 단일화(§4.4). 크레딧 셀 리포트에 캐비앗: "크레딧은
  플랜 티어에 따라 달러 가치가 다르므로 환산하지 않는다", 그리고 가격표 신뢰도
  (특히 output 저신뢰) 한 줄.
- `out_missing` 셀에는 과소추정 경고(§6).
- `docs/CALIBRATION.md`: Kiro 절을 ACP 라이브 러너 중심으로 개편, 하네스 분리 계약과
  경로별 신뢰도(라이브 > kirocrew > sqlite) 명시.
- `docs/CONCEPTS.md` §4에 "과금 단위" 문단, README(한/영) 옵션 표.
- 근거 문헌 절에 FINDINGS.md 링크.

## 9. 결정 기록

| ID | 결정 | 근거 |
|---|---|---|
| D1 | 크레딧→USD 자동 환산 금지 | 크레딧 단가는 플랜 티어 의존. 필요하면 `--usd-per-credit` 명시 옵션으로만, 리포트에 그 값 노출 |
| D2 | 단위 혼합은 에러 | 크레딧+달러 합산은 무의미 |
| D3 | 새 비용 모델 없이 가격표만 일반화 | 실측상 크레딧이 기존 3항 구조에 사상(§2). 단, 수치는 조건부임을 §2·§7.3이 명시 |
| D4 | ACP 라이브 러너를 주 취득 경로로 | 사후 복원과 달리 실측이며 턴별 (credits, ctx, out)을 남긴다 |
| D5 | metering 미수신은 실패 | 측정 실패를 0으로 기록하면 계수가 조용히 붕괴 |
| D6 | 동봉은 가격표뿐, 셀은 미동봉 | 계수는 작업·하네스의 함수라 이전 불가 |
| D7 | `cost_usd`는 레거시 별칭 유지 + 단위 조건부 키 방출 | 동봉 번들·골든 바이트 불변 보장 |
| D8 | 크레딧 셀에 한해 하네스 혼합을 에러로 승격 | 2.2~2.5배 편향은 조용히 "그럴듯하게 틀린" 계수를 만든다 (F-I3) |
| D9 | 미지정 비용은 0이 아니라 필드 부재 | 0은 "공짜"라는 거짓 측정 |

## 10. E2E / 수용 테스트 명세

검증 레벨: CLI 블랙박스(`main()` + tmp_path/capsys) + **합성 ACP 스텁 서버**
(`KIRO_CLI_BIN`으로 주입). 실크레딧 테스트는 만들지 않는다.

**스텁의 근거 고정(리뷰 F-I4).** 스텁이 내보내는 프레임은 임의 조작이 아니라
`research/kiro-credit-2026-08-10/`의 실측에서 관측된 실제 프레임 형태를
`tests/fixtures/kiro_acp/frames.json`으로 고정해 쓴다. 그리고 **프로토콜 드리프트는
스텁으로 잡히지 않는다**는 사실을 문서에 명시하고, `kiro-cli` 버전업 시 실행할
opt-in 수동 스모크 절차(`research/.../probe.py` 1턴, 약 0.03 cr)를 CALIBRATION.md에
기록한다.

| # | 시나리오 | 기대 |
|---|---|---|
| E1 | `rate_unit == "Credit"` 대화 + `--cost 1.5` → `kn-kiro` | 원장 행 `cost: 1.5, cost_unit: "credit"` |
| E2 | Bedrock 추정 대화 + `--cost 0.42` | `cost_unit: "usd"` |
| E3 | 한 셀에 credit/usd run 혼합 → `kn-calibrate` | SystemExit, 두 단위·run_id 명시 |
| E4 | `pricing.unit`과 원장 `cost_unit` 불일치 | SystemExit |
| E5 | 크레딧 가격표 + 크레딧 셀 → `kn-estimate` | 리포트·`--groups`·매트릭스가 `cr`로 렌더, `$` 미출현, 곡선 줄의 `USD` 미출현 |
| E6 | 동봉 USD 번들 회귀 | petclinic 기준선·kn-plan.json 골든 해시 불변, plan.json에 `cost_unit` 키 미방출 |
| E7 | ACP 스텁 3턴 → `kn-kiro-acp --yes` | transcript 3행, 원장 `cost`=프레임 credits 합, `turns.json`에 턴별 out_tokens 포함 |
| E8 | 스텁이 metadata 미방출 | SystemExit("metering"), 원장 행 미생성 |
| E9 | 스텁이 다중 프레임(마지막에만 credits) | 마지막 프레임 값 채택 |
| E10 | kirocrew 원장 픽스처 슬롯 → `kn-kiro --kirocrew-slot` | credits 합·ctx·wall 반영, `harness: "kirocrew"`, `out_missing: true` |
| E11 | 없는 슬롯 | SystemExit + 가용 슬롯 목록 |
| E12 | `kn-calibrate --check-pricing` | q_in·q_out 기울기·R²·동봉 대비 편차 출력, 계수 미변경 |
| E13 | `cost`와 `cost_usd` 동시 기재 | SystemExit |
| E14 | 비대화형에서 `--yes` 없이 `kn-kiro-acp` | SystemExit (프롬프트 대기 금지) |
| E15 | 스텁이 응답하지 않음 → `--timeout` 만료 | SystemExit, 하위 프로세스 종료 |
| E16 | 스텁이 조기 종료(크래시) | SystemExit + stderr 앞부분 포함 |
| E17 | 스텁이 id 있는 요청을 반복 전송 | `-32601` 자동 응답, 상한 초과 시 SystemExit |
| E18 | `kiro-acp` run과 `kirocrew` run을 같은 크레딧 셀에 혼합 | SystemExit, 두 하네스 이름 명시 (D8) |
| E19 | `out_missing` 셀로 `kn-estimate` | 리포트·stdout에 과소추정 캐비앗 출현 |
| E20 | `--pricing`과 `--calibration` 동시 지정 | `--pricing`이 우선하고 리포트 머리말에 그 사실 표기 |
| E21 | `pricing`에 없는 `--model` | SystemExit + 가용 모델 키 나열 |

완료 정의: 위 전부 green + 기존 전 스위트 green + petclinic 골든 불변.

## 11. 단계 구분

- **1단계(이 PR)**: A·B·D 전부 + C의 원장 읽기. 검증 실험 문서는 이미 완료.
- **2단계(후속)**: ACP 세션 파일↔kirocrew 원장의 시간 기반 조인(현재는 슬롯 지정만),
  서브에이전트 하위 귀속, `--usd-per-credit`.

## 12. 리뷰 반영 기록 (3-벤더, 2026-08-10)

18건 전 건 수용 (거부 0):
- **critical 1**: 가격표 환산 10배 오류 → `input: 155.0` → `15.5` (§7.1 검산표 추가)
- **critical 1**: `calibrate.py`의 `r["cost_usd"]` 직접 접근이 신규 스키마에서 raw
  KeyError → §4.2에 변경 지점·폴백 명시
- **important 11**: 기계용 JSON 키 단위 오독(§4.4), kirocrew out=0 과소추정(§6),
  `--pricing` 소속·우선순위(§7.2), `--model` choices 고정 해제(§7.2), `$` 리터럴
  7곳 헬퍼 통합(§4.4), `--cost` 의미 재정의(§4.1), 실 워크로드 외삽 한계(§2),
  q_out 저신뢰 표기·turns.json out_tokens(§5·§7.2), 하네스 혼합 "경고가 잡는다"
  서술 정정·크레딧 셀 에러 승격(§4.3 D8), 스텁의 실측 근거 고정·드리프트 공백
  명시(§10), C 항목 수용기준 보강(E18·E19)
- **recommended 5**: 곡선 줄 `USD` 리터럴, grace 만료 오판 방지(§5), `pricing.unit`
  방출 여부와 골든(§4.4 D7), 바이너리 오버라이드 `KIRO_CLI_BIN`(§5), 실패 경로
  E2E 추가(E14~E17)

## 13. 2차 리뷰 반영 — 요구사항 단계에서 올라온 설계 변경 (2026-08-10)

요구사항명세 3-벤더 리뷰(28건)에서 설계 자체를 바꿔야 하는 항목이 나왔다. 실DB
실측으로 판정한 것과 함께 여기 확정한다.

### 13.1 실측으로 판정된 스키마 (리뷰 GPT-I3)

`~/Library/Application Support/kiro-cli/data.sqlite3`의 실제 `conversations_v2`를
읽어 확인했다:

- `model_info` 키 = `{context_window_tokens, description, model_id, model_name,
  rate_multiplier, rate_unit}` — **`rate_unit: "Credit"`이 실재한다.** §4.1의 판별
  근거는 유효하다. 다만 저장소의 기존 픽스처(`tests/test_kiro2kn.py`)에는 이 키가
  없으므로 **픽스처를 실측 스키마로 갱신**한다.
- `request_metadata` 키에 `total_tokens`가 **없고** `output_tokens`도 `None`이며
  `context_usage_percentage`만 채워져 있다(관측 대화 기준) — 즉 plan_credit 대화의
  현실적 경로는 `kn-kiro`의 ctx% 폴백이다.

### 13.2 모델별 컨텍스트 창 선언 (리뷰 GPT-I2 — critical)

실측 결과 **모드마다 창이 다르다**: chat 대화 `model_info.context_window_tokens`
= 1,000,000, ACP/kirocrew 경로 = 200,000(kirocrew 원장 `context_window` 실기록).
현행 `plan.MODEL_CONTEXT_WINDOW`는 미지 모델을 1,000,000으로 간주하므로,
`--model`만 자유화하면 200K 모델에 900K 벽을 허용해 **실행 불가능한 플랜을 5배
크게** 산출한다. 따라서:

- `pricing`의 모델 항목에 `context_window`(선택)를 둔다. `plan.model_w_hard`는
  이 값을 우선 사용한다.
- 자유 문자열 모델이면서 `pricing`에도 `MODEL_CONTEXT_WINDOW`에도 창 정보가 없으면
  **SystemExit**(조용한 1M 가정 금지).
- 동봉 `pricing-kiro-credit.json`의 `kiro-default`는 `"context_window": 200000`
  (ACP 실측). chat 경로용 프로파일이 필요하면 사용자가 1,000,000으로 별도 선언한다.

### 13.3 `kn-calibrate`의 단위·가격표 (리뷰 GPT-I1 — critical)

현행 `kn-calibrate`는 USD 가격표를 상수로 삽입하며 단위를 받을 방법이 없다. 크레딧
원장을 처리하려면 산출 파일의 `pricing`도 크레딧이어야 하므로 **`kn-calibrate`에도
`--pricing <파일|이름>`을 둔다**(기본 = 현행 USD 상수). §7.2의 "`kn-estimate`에만"은
철회한다. 검증 규칙: 원장 `cost_unit`(비어 있지 않은 값들)과 `--pricing`의 `unit`이
다르면 SystemExit.

### 13.4 반올림 정밀도 (리뷰 GPT-I7)

`measured_costs`와 청크 비용은 현재 소수 2자리로 반올림한다. 실측 크레딧은
0.03~0.40 규모라 2자리 양자화는 최대 16.7% 오차이고 작은 값은 0.00으로 붕괴한다.
**반올림 자릿수를 단위별로 둔다** — `usd`는 2(현행 유지, 골든 불변), 그 외 단위는 4.

### 13.5 프로세스 정리와 원자성 (리뷰 G-I4, GPT-I11)

- `kn-kiro-acp`는 SIGINT/SIGTERM을 받으면 하위 `kiro-cli acp`를 종료하고 비정상
  종료 코드로 나간다 — 고아 프로세스가 크레딧을 계속 쓰는 일을 막는다.
- 같은 `run_id`의 산출물이 이미 있으면 덮어쓰지 않고 SystemExit(`--force`로만 허용).

### 13.6 기타 확정

- **bedrock 판별 패턴**: `model_id.lower()`에 `anthropic`·`claude`·`bedrock`·`us.`·
  `eu.` 중 하나라도 포함되면 bedrock 추정(token-stats 선례와 동일). 그 외 unknown.
- **`unknown` 단위**: 원장에 `cost_unit: "unknown"`을 명시값으로 기록한다(키 부재는
  레거시 USD를 뜻해 구별이 불가능하다). 그런 셀은 리포트에서 금액을 `—`로 두고
  사유를 남긴다.
- **`--sessions-jsonl` 폴백 경로**: `model_info`가 없으므로 단위를 자동 판별할 수
  없다 — `--cost` 지정 시 `--cost-unit {credit,usd}`를 함께 요구한다.
- **`out_missing` 집계**: 셀의 run 중 하나라도 `out_missing`이면 셀도 `out_missing`.
- **kirocrew 슬롯 경계**: 여러 날짜 샤드에 같은 슬롯이 걸치면 경고하고 전 구간을
  하나의 run으로 본다. 파싱 불가 줄은 건너뛰되 건수를 보고한다(외부 writer 경합 방어).
- **`--check-pricing` 회귀 명세**: q_in은 `out_tokens`가 전체 중앙값 이하인 턴만으로
  단변량 회귀, q_out은 그 적합의 잔차를 `out_tokens`에 회귀. 각 회귀는 표본 4개
  미만이거나 설명변수 분산이 0이면 산출을 생략하고 사유를 출력한다.
- **USD 문구 전수(리뷰 C-I1)**: `cli.py`의 `$` 리터럴 7곳 외에 상시 disclaimer
  312·325행의 `절대 USD는 비보증`도 단위 인지형으로 바꾼다.
- **청크 키(리뷰 C-I3)**: 최상위뿐 아니라 `chunks[].est_cost_usd`도 단위 조건부로
  `est_cost`로 방출한다.
