# Kiro 크레딧 캘리브레이션 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans 또는
> subagent-driven-development로 태스크 단위 실행. 스텝은 체크박스로 추적한다.

**Goal:** Kiro 크레딧 과금을 kn-estimator에 정직하게 통합한다 — 단위를 원장→계수→
리포트·JSON 전 구간에서 일관되게 다루고, 크레딧을 실측으로 취득한다.

**Architecture:** 새 비용 모델을 만들지 않는다. `pricing` 블록에 `unit`·모델별 배수
오버라이드·`context_window`를 추가해 **가격표만 일반화**하고, 렌더링 층에 단위 인지
헬퍼를 넣는다. 크레딧 실측은 신규 `kn-kiro-acp`(ACP JSON-RPC 라이브 러너)와
`kn-kiro --kirocrew-slot`(kirocrew 원장 리더)이 담당한다.

**Tech Stack:** Python 표준 라이브러리만(argparse, json, subprocess, threading,
queue, signal, sqlite3, statistics). 테스트는 pytest — 기존 관용(monkeypatch
`sys.argv` + `main()` + capsys/tmp_path) + `KIRO_CLI_BIN`으로 주입하는 ACP 스텁.

**요구사항명세:** docs/superpowers/requirements/2026-08-10-kiro-credit-requirements.md (REQ-001~017)
**design spec:** docs/superpowers/specs/2026-08-10-kiro-credit-calibration-design.md (§13 포함)
**실증:** research/kiro-credit-2026-08-10/FINDINGS.md

## Global Constraints

- **동봉 USD 번들과 petclinic 골든은 바이트 불변**이어야 한다. 모든 신규 동작은
  `unit == "usd"`에서 현행과 동일 경로를 타야 한다(조건부 키 방출·조건부 정밀도).
- **내부 dict 키는 절대 바꾸지 않는다(리뷰 반영 — 초안의 치명 결함).** `simulate_chunk`·
  `build_plan`이 돌려주는 `cost_usd`/`total_cost_usd`/`est_cost_usd`는 **내부 계약으로
  그대로 유지**한다. 저장소에 이 키를 대괄호로 직접 읽는 지점이 16곳(model.py 39·69,
  plan.py 91·94·102·103·173, cli.py 104·108·153·336·360·422·439·446, calibrate.py 88)
  있어 키를 바꾸면 크레딧 경로에서 KeyError가 난다. **단위 조건부 키 이름은
  `kn-plan.json`을 쓰는 직렬화 경계 한 곳에서만** 적용한다(cli.py의 plan_json 조립).
- 에러는 전부 한국어 SystemExit — raw traceback·KeyError 금지.
- **측정 실패를 0으로 기록하지 않는다**(비용 미지정 = 필드 부재, metering 미수신 = 실패).
- 실크레딧을 쓰는 테스트를 만들지 않는다. ACP는 `KIRO_CLI_BIN` 스텁으로만 검증한다.
- 커밋 트레일러: `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>` +
  `Claude-Session: https://claude.ai/code/session_01MrZjh1KjhRjk6uR77aN5Dv`

---

### Task 1: 수용 E2E 전체 작성 (외부 루프 RED)

**REQ-IDs:** REQ-001~017

**Files:**
- Create: `tests/test_kiro_credit.py`
- Create: `tests/fixtures/kiro_acp/stub.py` (ACP 스텁 서버), `tests/fixtures/kiro_acp/frames.json`
- Modify: `tests/test_kiro2kn.py` (실측 스키마 반영 — `model_info`에 `rate_unit` 추가)

**Interfaces:**
- Produces: 매트릭스의 테스트 함수 전부. 이후 태스크가 이를 green으로 만든다.
- ACP 스텁 계약: `KIRO_CLI_BIN`으로 주입되는 실행 파일. `sys.argv[1] == "acp"`일 때
  stdin에서 JSON-RPC를 읽고 `KN_STUB_MODE` 환경변수로 시나리오를 고른다
  (`normal`|`no_metering`|`late_metering`|`multi_frame`|`hang`|`crash`|`request_flood`).

- [ ] **Step 1: ACP 스텁 서버 작성**

```python
#!/usr/bin/env python3
"""테스트용 kiro-cli acp 스텁 — 실측 프레임(frames.json)을 재생한다."""
import json, os, sys, time

MODE = os.environ.get("KN_STUB_MODE", "normal")
FRAMES = json.load(open(os.path.join(os.path.dirname(__file__), "frames.json")))

def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()

def main():
    if sys.argv[1:2] != ["acp"]:
        sys.exit(2)
    if MODE == "crash":
        sys.stderr.write("stub: fatal init failure\n"); sys.exit(9)
    turn = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        m, mid = msg.get("method"), msg.get("id")
        if m == "initialize":
            emit({"jsonrpc": "2.0", "id": mid, "result": FRAMES["initialize_result"]})
        elif m == "session/new":
            emit({"jsonrpc": "2.0", "id": mid,
                  "result": {"sessionId": "stub-session"}})
        elif m == "session/prompt":
            if MODE == "hang":
                time.sleep(60); continue
            turn += 1
            if MODE == "request_flood":
                for i in range(1200):
                    emit({"jsonrpc": "2.0", "id": 10_000 + i,
                          "method": "session/request_permission", "params": {}})
            emit({"jsonrpc": "2.0", "method": "session/update",
                  "params": {"update": {"content": {"text": "STUB OUTPUT " * 10}}}})
            if MODE != "no_metering":
                if MODE in ("multi_frame", "normal", "late_metering"):
                    emit({"jsonrpc": "2.0", "method": "_kiro.dev/metadata",
                          "params": {"sessionId": "stub-session",
                                     "contextUsagePercentage": 1.0 * turn}})
                emit({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
                if MODE == "late_metering":
                    time.sleep(4.0)
                emit({"jsonrpc": "2.0", "method": "_kiro.dev/metadata",
                      "params": {"sessionId": "stub-session",
                                 "contextUsagePercentage": 1.0 * turn,
                                 "meteringUsage": [{"value": 0.05 * turn, "unit": "credit"}],
                                 "turnDurationMs": 1000 * turn}})
            else:
                emit({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
        elif mid is not None:
            emit({"jsonrpc": "2.0", "id": mid, "result": {}})

if __name__ == "__main__":
    main()
```

`frames.json`은 **initialize 응답뿐 아니라 session/update·metadata 프레임의 실측
형태까지** 담는다(리뷰 GPT-I9) — 스텁이 임의 합성한 모양이 아니라 실기기에서 관측된
모양을 재생해야 프로토콜 근거가 고정된다. `normal`은 metadata 1프레임,
`multi_frame`은 credits 없는 선행 프레임 2개 + 마지막 프레임으로 구분한다.

- [ ] **Step 2: 수용 테스트 작성** — 요구사항명세 추적 매트릭스의 함수명 그대로,
각 REQ의 Given-When-Then을 옮긴다. 공통 헬퍼:

```python
import json, os, stat, sys
from pathlib import Path
import pytest
from kn_estimator import calibrate, cli, kiro

REPO = Path(__file__).resolve().parent.parent
STUB = REPO / "tests/fixtures/kiro_acp/stub.py"


def _stub_bin(tmp_path, mode="normal"):
    """KIRO_CLI_BIN으로 주입할 실행 래퍼를 만든다."""
    p = tmp_path / "kiro-cli-stub"
    p.write_text(f"#!/bin/sh\nexec {sys.executable} {STUB} \"$@\"\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p), {"KIRO_CLI_BIN": str(p), "KN_STUB_MODE": mode}


def _conv(rate_unit="Credit", model_id="auto", window=200000, turns=3):
    """실측 스키마 기반 conversations_v2 value JSON."""
    return {"model_info": {"model_id": model_id, "model_name": model_id,
                           "rate_unit": rate_unit, "rate_multiplier": 1.0,
                           "context_window_tokens": window},
            "history": [{"user": {"content": {"Prompt": {"prompt": f"p{i}"}}},
                         "assistant": {"Response": {"message_id": f"m{i}",
                                                    "content": "ok"}},
                         "request_metadata": {"context_usage_percentage": 1.0 + i,
                                              "message_id": f"m{i}"}}
                        for i in range(turns)]}
```

전 REQ의 테스트를 이 파일에 작성한다(매트릭스 함수명 준수).

- [ ] **Step 3: 기존 픽스처를 실측 스키마로 갱신** — `tests/test_kiro2kn.py`의
`_conversation` 헬퍼가 만드는 `model_info`에 실DB에서 확인된 키
(`rate_unit: "Credit"`, `rate_multiplier: 1.0`, `model_id`, `model_name`)를 추가한다.
기존 단언은 바뀌지 않아야 한다(추가만 하므로).

- [ ] **Step 4: RED 확인**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_kiro_credit.py -q`
Expected: 대부분 FAIL/ERROR. **약화·주석 처리 금지.**
Run: `PYTHONPATH=src .venv/bin/python -m pytest -q --ignore=tests/test_kiro_credit.py`
— **기존 스위트만** green 유지(신규 RED 파일 제외; 리뷰 GPT-I1). 이후 태스크의 회귀
명령도 모두 이 형태이며, Task 9에서만 전체를 무조건 green으로 요구한다.

- [ ] **Step 5: Commit** — `test: acceptance E2E for Kiro credit calibration (RED, REQ-001~017)`

---

### Task 2: 가격표 일반화 + 단위 헬퍼 (D의 코어)

**REQ-IDs:** REQ-013, REQ-014, REQ-017

**Files:**
- Create: `src/kn_estimator/units.py`
- Create: `src/kn_estimator/data/pricing-kiro-credit.json`
- Modify: `src/kn_estimator/model.py`, `src/kn_estimator/plan.py`

**Interfaces (이후 태스크가 사용):**
- `units.unit_of(cal) -> str` — `cal["pricing"].get("unit", "usd")`
- `units.fmt_money(value, unit) -> str` — `"$12.34"` | `"12.3456 cr"`
- `units.round_money(value, unit) -> float` — usd 2자리, 그 외 4자리
- `units.money_key(base, unit) -> str` — `unit=="usd"`면 `f"{base}_usd"`, 아니면 `base`.
  **직렬화 경계 전용** — 내부 dict 접근에는 쓰지 않는다.
- `units.load_pricing(spec) -> dict` — 파일 경로 또는 동봉 이름(`kiro-credit`)을
  해석해 검증까지 마친 pricing dict를 돌려준다. `kn-calibrate`·`kn-estimate`가 공유해
  중복 구현을 막는다(리뷰 G-I5).
- `units.validate_pricing(p) -> None` — 모델 항목의 `input`/`output`이 존재하고 수치·
  양수인지, `context_window`가 있으면 양의 정수인지, `unit`이 문자열인지 검사하고
  위반은 한국어 SystemExit(리뷰 GPT-I8 — 현재는 대괄호 직접 읽기라 raw KeyError).
- `plan.model_w_hard(mdl, cal=None)` — `pricing[mdl].context_window` 우선.
  **호출부 전수 갱신**: `plan.build_plan`(70행), `cli.py`(240행 유효 벽 계산),
  `plan.build_plan`의 infeasible 분기(112행). 전부 `cal`을 넘긴다(리뷰 G-I2/GPT-I3).

- [ ] **Step 1: units.py 구현**

```python
"""과금 단위(USD/크레딧) 인지 헬퍼.

kn-estimator는 원래 USD 전용이었다. Kiro plan_credit 실측(research/
kiro-credit-2026-08-10)에서 크레딧이 같은 3항 구조에 사상됨이 확인돼, 모델을
바꾸지 않고 가격표와 표기만 일반화한다. usd 경로는 현행과 완전히 동일해야 한다
(동봉 번들·골든 바이트 불변).
"""
USD = "usd"
_ROUND = {USD: 2}
_DEFAULT_ROUND = 4          # 크레딧은 0.03~0.40 규모라 2자리면 최대 16.7% 오차


def unit_of(cal):
    return ((cal or {}).get("pricing") or {}).get("unit", USD)


def round_money(value, unit):
    return round(value, _ROUND.get(unit, _DEFAULT_ROUND))


def fmt_money(value, unit):
    if unit == USD:
        return f"${value:,.2f}"
    return f"{value:,.4f} {'cr' if unit == 'credit' else unit}"


def money_key(base, unit):
    """usd면 레거시 키(_usd 접미)를 유지한다 — 골든 바이트 불변."""
    return f"{base}_usd" if unit == USD else base
```

- [ ] **Step 2: model.py·plan.py의 배수·창 조회 일반화**

`simulate_chunk`·`cost_coefficients`의 `p_cr`/`p_cw` 계산을
`p.get("cache_read_mult", cal["pricing"]["cache_read_mult"])` 형태로 바꾼다.
**반환 키는 그대로 둔다**(Global Constraints 참고). `model_w_hard(mdl, cal=None)`은
`pricing[mdl].get("context_window")` → `MODEL_CONTEXT_WINDOW` 순으로 찾고 둘 다
없으면 SystemExit이며, 위에 나열한 호출부 3곳을 전부 갱신한다. `plan.build_plan`의
반올림(`round(..., 2)` 2곳)은 `units.round_money(..., unit)`으로 바꾼다.

- [ ] **Step 3: 동봉 크레딧 가격표** (전역 배수도 Kiro 논리 1.0/0.0로 둔다 — USD의
  0.1/2.0을 복사하면 비-kiro-default 모델명에서 캐시 할증이 조용히 주입된다, 리뷰 C-I8)

```json
{"unit": "credit",
 "source": "research/kiro-credit-2026-08-10/FINDINGS.md — kiro-cli 2.16.2, plan_credit, 컨텍스트 3.6K~25K, 필러 주입 조건",
 "confidence": {"input": "high — 독립 2회 R²>=0.9999, 기울기 1.5% 이내 일치",
                "output": "low — 단일 대비·무반복, ±수십% 가능"},
 "cache_read_mult": 1.0, "cache_write_mult": 0.0,
 "kiro-default": {"input": 15.5, "output": 90.0,
                  "cache_read_mult": 1.0, "cache_write_mult": 0.0,
                  "context_window": 200000}}
```

- [ ] **Step 4: green 확인**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_kiro_credit.py -k "req013 or req014 or req017" -q` → PASS
Run: `PYTHONPATH=src .venv/bin/python -m pytest -q` → 기존 무회귀

- [ ] **Step 5: Commit** — `feat(units): unit-aware pricing, rounding, and context windows`

---

### Task 3: 원장 스키마·혼합 금지 (A의 캘리브레이션 측)

**REQ-IDs:** REQ-002, REQ-003, REQ-004, REQ-005, REQ-012, REQ-017

**Files:** Modify `src/kn_estimator/calibrate.py`

- [ ] **Step 1: 리더 변경** — `cost`/`cost_usd` 양립 처리(§4.2 코드), 필수 필드
  부재 시 run_id·필드명 SystemExit, `cost_unit`·`out_missing` 수집.
  **unknown은 키 부재가 아니라 명시값 `"unknown"`으로 기록한다**(리뷰 GPT-I2) —
  키 부재는 레거시 USD를 뜻하므로 둘을 구별할 수 없게 된다.
- [ ] **Step 2: 검증 규칙** — 셀 단위 혼합 SystemExit, `pricing.unit` 불일치
  SystemExit, 크레딧 셀 하네스 혼합 SystemExit(USD는 경고 유지), `out_missing`
  any 집계, `measured_costs`를 `units.round_money`로.
- [ ] **Step 3: `--pricing`** 추가(기본 = 현행 USD 상수). 산출 파일의 `pricing`을
  그 내용으로 쓴다.
- [ ] **Step 4: green** — `-k "req003 or req004 or req005 or req017 or req002_calibrate"` PASS (kn-kiro/cli 의존 서브테스트 `req002_no_cost_field`·`req012`는 Task 5·4 이후 — 리뷰 C-I2),
  동봉 번들 재생성 diff 없음 확인:
  `PYTHONPATH=src .venv/bin/python -m kn_estimator.calibrate --ledger results/campaign/auth-user/run_ledger.jsonl --runs results/campaign/auth-user/runs --out /tmp/regen.json && diff /tmp/regen.json src/kn_estimator/data/calibration.json`
- [ ] **Step 5: Commit** — `feat(calibrate): cost unit schema, mixing guards, pricing input`

---

### Task 4: 리포트·JSON 단위 인지 (A의 소비 측)

**REQ-IDs:** REQ-006, REQ-007, REQ-012, REQ-014(cli.py `--model` choices 제거·미지 모델 SystemExit)

**Files:** Modify `src/kn_estimator/cli.py`

- [ ] **Step 1: `--pricing` 옵션**과 로더(파일 경로 또는 동봉 이름). `--calibration`의
  `pricing`을 덮어쓰고 리포트 머리말에 표기.
- [ ] **Step 2: 금액 표기 일원화** — `$` 리터럴 7곳(336·338·360·422·441·446·448)과
  disclaimer 2곳(312·325), 곡선 줄의 `USD`를 `units.fmt_money`/단위 명사로 교체.
  `--model`이 `pricing`에 없으면 가용 키 나열 SystemExit.
- [ ] **Step 3: 캐비앗** — 크레딧 셀이면 환산 불가·가격표 신뢰도 두 줄,
  `out_missing` 셀이면 과소추정 경고. `cost_unit` 없는(unknown) 셀은 금액 열 생략.
- [ ] **Step 4: plan.json 조건부 키** — `units.money_key` 적용, 크레딧이면 최상위
  `cost_unit` 방출.
- [ ] **Step 5: green** — `-k "req006 or req007 or req012"` PASS + petclinic 골든 재확인
  (SUT 보유 시): `PYTHONPATH=src .venv/bin/python -m kn_estimator.cli petclinic --label template --model sonnet` → `N=18 chunks=3 k_avg=6.0 est=$21.18`, plan.json sha256 `9bb69fd2…`
- [ ] **Step 6: Commit** — `feat(cli): unit-aware reporting, pricing override, credit caveats`

---

### Task 5: kn-kiro 확장 (A의 취득 측 + C)

**REQ-IDs:** REQ-001, REQ-002(원장 write 측), REQ-011, REQ-014(kiro.py `--model` choices 제거)

**Files:** Modify `src/kn_estimator/kiro.py`; Create `src/kn_estimator/kirocrew.py`

- [ ] **Step 1: 과금 판별** — `detect_billing(value)` 추가(rate_unit → model_id 패턴
  → unknown), `--cost`를 단위 중립으로 재정의(도움말·경고 문구에서 "USD 환산" 제거),
  미지정 시 `cost` 필드 미기록. **argparse에 `--cost-unit {credit,usd}` 추가**(리뷰
  G-I4) — `--sessions-jsonl` + `--cost` 조합에서 필수, sqlite 경로에서는 자동 판별을
  덮어쓰는 선택 옵션. unknown 판별 시 `cost_unit: "unknown"` 기록.
- [ ] **Step 2: kirocrew 리더** — `kirocrew.load_slot(dir, slot)` → 턴 리스트
  `[{credits, context_used, duration_ms, ts}]`. 날짜 샤드 전부 스캔, `_type=="tokens"
  and provider=="acp" and phase=="per_turn"` 필터, ts 정렬, 파싱 불가 줄 카운트,
  다중 날짜 경고, 슬롯 부재 시 가용 목록 SystemExit.
- [ ] **Step 3: `--kirocrew-slot`** 배선 — transcript(usage.cache_read_input_tokens =
  context_used, 고유 message.id) + 원장 행(`cost`, `cost_unit: credit`,
  `output_tokens: 0`, `out_approx: true`, `out_missing: true`, `harness: "kirocrew"`).
- [ ] **Step 4: green** — `-k "req001 or req011"` PASS
- [ ] **Step 5: Commit** — `feat(kiro): billing detection and kirocrew ledger ingestion`

---

### Task 6: kn-kiro-acp 라이브 러너 (B)

**REQ-IDs:** REQ-008, REQ-009, REQ-010

**Files:** Create `src/kn_estimator/acp.py`; Modify `pyproject.toml`(콘솔 스크립트)

- [ ] **Step 1: JSON-RPC 클라이언트** — `research/kiro-credit-2026-08-10/multiturn.py`의
  검증된 구조를 정리해 옮긴다(스폰·리더 스레드·큐·send/pump). 바이너리는
  `os.environ.get("KIRO_CLI_BIN", "kiro-cli")`. SIGINT/SIGTERM 핸들러로 하위
  프로세스 종료하고, **턴 루프 전체를 try/finally로 감싸** 예외·SystemExit 경로에서도
  종료를 보장한다(리뷰 G-I6). **stderr에도 리더 스레드를 붙여 지속 드레인**한다 —
  PIPE를 열고 비우지 않으면 긴 실행에서 버퍼가 차 하위 프로세스가 멈춘다(리뷰 GPT-I7).
  타임아웃은 `time.monotonic()` 기준(시계 변경 무관). 클라이언트발 요청 `-32601`
  자동 응답 + 상한 1000. **stdout 읽기(리더 스레드)와 응답 쓰기는 반드시 분리**한다 —
  합치면 요청 폭주 시 파이프 교착이 난다(리뷰 C-I10).
- [ ] **Step 2: 턴 루프** — **연구 코드의 `pump()`에는 조기 반환이 없어 매 턴 grace
  전체를 대기한다(리뷰 C-I7)** — `turnDurationMs`를 관측하고 큐가 비면 즉시 반환하는
  로직을 새로 넣는다. 프롬프트 줄마다 `session/prompt` → 응답 후 grace 드레인 →
  `turnDurationMs` 확인 → 미수신이면 grace 2배로 1회 재드레인 → 그래도 없으면
  SystemExit("metering"). 마지막 프레임의 credits/ctx%/duration 채택.
- [ ] **Step 3: 산출** — transcript.jsonl / turns.json / 원장 1행. 기존 산출물이
  있으면 `--force` 없이는 SystemExit. 비대화형 + `--yes` 미지정이면 SystemExit.
  **원자성(리뷰 GPT-I6)**: run 디렉터리는 `os.mkdir`로 만들어 존재 시 `FileExistsError`를
  잡아 SystemExit으로 바꾼다(존재 확인 후 생성의 TOCTOU 회피). transcript·turns.json은
  임시 파일에 쓰고 `os.replace`로 교체해 반쪽 산출물을 남기지 않는다. 원장 append는
  줄 하나를 단일 `write`로 낸다(O_APPEND 원자성 범위 내).
- [ ] **Step 4: green** — `-k "req008 or req009 or req010"` PASS
- [ ] **Step 5: Commit** — `feat(acp): kn-kiro-acp live runner with per-turn credit metering`

---

### Task 7: --check-pricing 진단 (D의 검증 절차)

**REQ-IDs:** REQ-015

**Files:** Modify `src/kn_estimator/calibrate.py`

- [ ] **Step 1: 회귀 구현** — `turns.json` 수집(없는 run은 건너뛰고 건수 보고),
  q_in은 `out_tokens <= median` 턴만으로 credits~ctx_tokens 단변량 OLS,
  q_out은 그 잔차를 out_tokens에 회귀. 표본 <4 또는 분산 0이면 사유 출력 후 생략.
  **Python 3.9 호환(리뷰 C-I5)**: `statistics.linear_regression`은 3.10+이므로 쓰지
  않고 `Σ(x-x̄)(y-ȳ)/Σ(x-x̄)²` 수동 OLS로 구현한다.
  동봉 대비 편차 ±25% 초과 시 경고. 파일 미변경.
  **공선성 고지(리뷰 GPT-I10)**: 두 설명변수가 함께 자라면 단변량 분해가 q_out 효과를
  q_in에 흡수한다. `corr(ctx_tokens, out_tokens)`를 함께 출력하고 |r| > 0.8이면
  "분해 신뢰도 낮음 — q_out 편향 가능" 경고를 낸다. 이 진단은 정밀 추정이 아니라
  **동봉 계수 대비 이탈 탐지**가 목적임을 출력 머리말에 명시한다.
- [ ] **Step 2: green** — `-k req015` PASS
- [ ] **Step 3: Commit** — `feat(calibrate): --check-pricing regression diagnostic`

---

### Task 8: 문서 동기화

**REQ-IDs:** REQ-016

**Files:** Modify `docs/CALIBRATION.md`, `docs/CONCEPTS.md`, `README.md`,
`README.en.md`, `HANDOFF.md`

- [ ] **Step 1: CALIBRATION.md** — Kiro 절 개편: 경로별 신뢰도(ACP 라이브 > kirocrew >
  sqlite), `kn-kiro-acp` 사용법, 하네스 분리 계약, kiro-cli 버전업 시 수동 스모크
  절차(`research/.../probe.py` 1턴 ~0.03 cr).
- [ ] **Step 2: CONCEPTS.md** — §4에 "과금 단위" 문단(크레딧 vs USD, 왜 환산하지
  않는지, 단위 혼합 금지).
- [ ] **Step 3: README 한/영** — `--pricing` 옵션 행, 근거 문헌 절에 FINDINGS.md 링크.
- [ ] **Step 4: HANDOFF.md** — 기능 한 줄 + 기준선(테스트 수) 갱신.
- [ ] **Step 5: green** — `-k req016` PASS
- [ ] **Step 6: Commit** — `docs: Kiro credit calibration guide and unit concepts`

---

### Task 9: 전체 회귀 + 매트릭스 마감

**REQ-IDs:** 전체

- [ ] **Step 1**: `PYTHONPATH=src .venv/bin/python -m pytest -q` 전부 PASS
- [ ] **Step 2**: SUT 보유 시 petclinic 골든 재확인, 동봉 번들 재생성 diff 없음
- [ ] **Step 3**: 매트릭스 🔴→🟢, Coverage 17/17
- [ ] **Step 4: Commit** — `docs(requirements): matrix all green (17/17)`

이후는 plan 밖 PR 게이트: spec-compliance 리뷰 → code-quality 리뷰 → PR → CI →
rebase merge.

## Self-Review 기록

1. **Spec coverage**: design §4(Task 3·4·5)·§5(Task 6)·§6(Task 5)·§7(Task 2·7)·
   §8(Task 4·8)·§10 E1~E21(Task 1)·§13 전 항목(Task 2 창·Task 3 가격표/정밀도·
   Task 6 시그널/원자성·Task 5 판별패턴/sessions-jsonl·Task 7 회귀명세) 매핑 확인.
2. **Placeholder**: 코드 블록 없는 구현 스텝 없음 — Task 3~6의 스텝은 대상 파일과
   변경 지점을 라인 수준으로 지정했다.
3. **Type consistency**: `units.*` 4개 함수명, `kirocrew.load_slot` 반환 형태,
   스텁의 `KN_STUB_MODE` 값 집합이 태스크 간 일치.
