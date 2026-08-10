"""과금 단위(USD/크레딧) 인지 헬퍼.

kn-estimator는 원래 USD 전용이었다. Kiro plan_credit 실측
(`research/kiro-credit-2026-08-10/FINDINGS.md`)에서 크레딧이 기존 3항 비용식에
그대로 사상됨이 확인돼, 비용 모델을 바꾸지 않고 **가격표와 표기만** 일반화한다.

usd 경로는 현행과 완전히 동일해야 한다 — 동봉 번들과 petclinic 골든이 바이트
불변이어야 하기 때문이다. 그래서 조건부 키(`money_key`)는 **직렬화 경계에서만**
쓰고, 내부 dict 키(`cost_usd` 등)는 손대지 않는다.
"""
import json
from pathlib import Path

USD = "usd"
CREDIT = "credit"
UNKNOWN = "unknown"

HERE = Path(__file__).resolve().parent
_ROUND = {USD: 2}
_DEFAULT_ROUND = 4      # 크레딧은 0.03~0.40 규모라 2자리면 최대 16.7% 오차
_SUFFIX = {CREDIT: "cr"}


def unit_of(cal):
    """캘리브레이션의 과금 단위 — 없으면 usd(레거시 파일 호환)."""
    return ((cal or {}).get("pricing") or {}).get("unit", USD)


def round_money(value, unit):
    return round(value, _ROUND.get(unit, _DEFAULT_ROUND))


def fmt_money(value, unit, usd_spec=",.2f"):
    """사람용 금액 문자열. usd만 통화기호를 쓴다.

    `usd_spec`은 USD 경로의 포맷을 호출부가 기존 그대로 유지하기 위한 것이다 —
    리포트 골든이 바이트 불변이어야 하므로 일괄 2자리로 바꾸면 안 된다
    (예: 예측구간은 원래 `,.0f`, 매트릭스는 원시 float 표기였다).
    """
    if unit == UNKNOWN:
        return "—"          # 단위 미상 — 금액을 렌더하면 오독된다
    if unit == USD:
        return f"${value}" if usd_spec is None else f"${value:{usd_spec}}"
    return f"{value:,.4f} {_SUFFIX.get(unit, unit)}"


def money_key(base, unit):
    """직렬화 경계 전용 키 이름 — usd면 레거시 `_usd` 접미를 유지한다.

    내부 dict 접근에는 쓰지 않는다. 저장소에 `cost_usd`/`total_cost_usd`를
    대괄호로 직접 읽는 지점이 여럿이라, 내부 키를 바꾸면 크레딧 경로에서
    KeyError가 난다.
    """
    return f"{base}_usd" if unit == USD else base


def unit_noun(unit):
    """리포트 산문에서 쓰는 단위 명사."""
    return {USD: "USD", CREDIT: "크레딧"}.get(unit, unit)


def _validate_model_entry(key, entry):
    """모델 항목 하나의 단가·창 검증."""
    for field in ("input", "output"):
        v = entry.get(field)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
            raise SystemExit(f"가격표 모델 '{key}'의 {field}가 양수가 아니다: {v!r}")
    w = entry.get("context_window")
    if w is not None and (isinstance(w, bool) or not isinstance(w, int) or w <= 0):
        raise SystemExit(f"가격표 모델 '{key}'의 context_window가 양의 정수가 아니다: {w!r}")


def validate_pricing(pricing):
    """가격표 스키마 검증 — 대괄호 직접 읽기 전에 원인을 밝힌다."""
    if not isinstance(pricing, dict):
        raise SystemExit("가격표가 객체가 아니다.")
    unit = pricing.get("unit", USD)
    if not isinstance(unit, str):
        raise SystemExit(f"가격표 unit이 문자열이 아니다: {unit!r}")
    for key, entry in pricing.items():
        # 전역 배수·unit·source 등 스칼라와 메타 dict(confidence)는 모델이 아니다.
        if isinstance(entry, dict) and key != "confidence":
            _validate_model_entry(key, entry)
    return pricing


def load_pricing(spec):
    """파일 경로 또는 동봉 이름(`kiro-credit`)을 해석해 검증된 가격표를 돌려준다.

    kn-calibrate와 kn-estimate가 공유한다 — 각자 구현하면 이름 해석이 갈린다.
    """
    p = Path(spec)
    if not p.is_file() and "/" not in str(spec):
        bundled = HERE / f"data/pricing-{spec}.json"
        if bundled.is_file():
            p = bundled
        else:
            names = sorted(x.stem.replace("pricing-", "")
                           for x in (HERE / "data").glob("pricing-*.json"))
            raise SystemExit(f"'{spec}'는 파일도 동봉 가격표 이름도 아니다 — "
                             f"동봉: {', '.join(names) or '없음'}")
    if not p.is_file():
        raise SystemExit(f"--pricing 경로가 파일이 아니거나 없다: {p}")
    try:
        pricing = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        raise SystemExit(f"가격표 파싱 실패: {p}\n{e}")
    return validate_pricing(pricing)
