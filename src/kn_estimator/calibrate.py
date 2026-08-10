"""캘리브레이션: run_ledger.jsonl + 트랜스크립트 → calibration.json.

셀(라벨×모델)별 관측 가능량만 추출:
  S0(첫 턴 컨텍스트), tau/delta/out의 env(1회 고정분)·ep(한계분) 분해,
  latency(초/턴), 실측 run 비용 목록(분산 폭).

셀은 원장 row의 label/model 필드로 정의된다 — label은 작업 유형의 자유 이름표다
(동봉 실측은 template·flat 두 생성 전략을 라벨로 쓴다). env/ep 분해는 크기가
다른 N 2점의 1차 fit이므로, 단일 N 셀은 산출되지 않는다.
"""
import argparse, json, statistics, sys
from pathlib import Path

from . import units

PRICING = {"opus": {"input": 5.0, "output": 25.0},
           "sonnet": {"input": 3.0, "output": 15.0},
           "haiku": {"input": 1.0, "output": 5.0},
           "cache_write_mult": 2.0, "cache_read_mult": 0.10}


def _turn_stats(tr_path):
    seen, ctxs = set(), []
    for l in Path(tr_path).read_text().splitlines():
        r = json.loads(l)
        if r.get("type") != "assistant":
            continue
        m = r.get("message") or {}
        if m.get("id") in seen:
            continue
        seen.add(m.get("id"))
        u = m.get("usage") or {}
        ctxs.append(u.get("cache_read_input_tokens", 0) + u.get("input_tokens", 0)
                    + u.get("cache_creation_input_tokens", 0))
    return len(ctxs), (ctxs[0] if ctxs else 0), (max(ctxs) if ctxs else 0)


def _load_ledger(ledger_path):
    """원장 로드 — 부재·깨진 줄을 raw traceback 대신 원인·위치와 함께 알린다."""
    p = Path(ledger_path)
    if not p.exists():
        raise SystemExit(f"원장을 찾을 수 없다: {p}")
    rows = []
    for lineno, line in enumerate(p.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as e:
            raise SystemExit(f"원장 파싱 실패: {p}:{lineno}: {e}")
    return rows



def _req_field(row, field):
    """원장 필수 필드 — 부재를 raw KeyError가 아니라 원인·run_id로 알린다."""
    if field not in row:
        raise SystemExit(f"원장 run {row.get('run_id', '?')}: 필수 필드 '{field}'가 없다.")
    return row[field]


def _cost_of(row):
    """(비용, 단위). 신규 `cost`+`cost_unit`과 레거시 `cost_usd`를 모두 읽는다.

    비용은 예측구간 밴드에만 쓰이므로 부재해도 계수는 산출된다 — 다만 0으로
    기록하는 것은 "공짜"라는 거짓 측정이라 허용하지 않는다(부재로 남긴다).
    """
    has_new, has_legacy = "cost" in row, "cost_usd" in row
    if has_new and has_legacy:
        raise SystemExit(
            f"원장 run {row.get('run_id', '?')}: cost와 cost_usd가 함께 있다 — "
            "둘 중 하나만 두라 (cost_usd는 레거시 별칭이다).")
    if has_legacy:
        return row["cost_usd"], units.USD
    if has_new:
        return row["cost"], row.get("cost_unit")
    return None, row.get("cost_unit")


def _cell_key(row):
    """원장 행 → 셀 키. label/model 결손과 구분자 충돌을 여기서 걸러낸다."""
    if not (row.get("label") and row.get("model")):
        raise SystemExit(
            f"원장 run {row.get('run_id', '?')}: label/model 필드가 없다 — "
            "셀은 <label>/<model>로 정의된다 (docs/CALIBRATION.md §4).")
    if "/" in row["label"]:
        raise SystemExit(
            f"원장 run {row['run_id']}: 라벨에 '/'를 쓸 수 없다 ('{row['label']}') — "
            "셀 키 구분자와 충돌한다.")
    return f"{row['label']}/{row['model']}"


def _collect_runs(rows, runs_dir, include, adjudicated):
    """(run_id → 계수 재료, 셀별 제외 사유 집계).

    셀의 run이 전부 걸러지면 그 셀은 groups에 아예 없어, 집계 없이는 무플래그로
    사라진다(캠페인 실측: haiku 게이트 0/6).
    """
    per_run, dropped = {}, {}
    for r in rows:
        if (r.get("rep") == 99 or r["role"] != "run_total"
                or (include is not None and not include(r))):
            continue
        key = _cell_key(r)
        cnt = dropped.setdefault(key, {"gate_fail": 0, "missing_transcript": 0,
                                       "usable": 0})
        if not (r.get("gate") == "pass" or r["run_id"] in adjudicated):
            cnt["gate_fail"] += 1
            continue
        tr = Path(runs_dir) / r["run_id"] / "transcript.jsonl"
        if not tr.exists():
            cnt["missing_transcript"] += 1
            continue
        cnt["usable"] += 1
        turns, s0, cmax = _turn_stats(tr)
        cost, cost_unit = _cost_of(r)
        per_run[r["run_id"]] = {"cell": key, "n": r["n"],
                                "turns": turns, "s0": s0, "cmax": cmax,
                                "out": _req_field(r, "output_tokens"), "cost": cost,
                                "cost_unit": cost_unit,
                                "out_missing": bool(r.get("out_missing")),
                                "wall": _req_field(r, "wall_s"),
                                # 하네스 메타(계획 D2): 결측은 claude-code의 암묵 별칭
                                # (이 저장소의 기존 원장은 전부 Claude Code 실측이다)
                                "harness": r.get("harness") or "claude-code",
                                "out_approx": r.get("out_approx")}
    return per_run, dropped



def _check_cell_units(key, runs, per_run, file_unit):
    """셀의 과금 단위를 확정하고 섞임을 차단한다. 반환: 셀 단위(없으면 None)."""
    seen_units = {r["cost_unit"] for r in runs if r["cost_unit"] is not None}
    if len(seen_units) > 1:
        ids = ", ".join(sorted(r_id for r_id, v in per_run.items()
                               if v["cell"] == key))
        raise SystemExit(
            f"셀 {key}에 서로 다른 cost_unit이 섞였다: {', '.join(sorted(seen_units))} "
            f"(run: {ids}) — 크레딧과 달러의 합은 무의미하다. 단위별로 원장을 분리하라.")
    cell_unit = next(iter(seen_units), None)
    if cell_unit is not None and cell_unit != units.UNKNOWN and cell_unit != file_unit:
        raise SystemExit(
            f"셀 {key}의 cost_unit '{cell_unit}'이 가격표 단위 '{file_unit}'과 다르다 — "
            "--pricing으로 같은 단위의 가격표를 지정하라.")
    if cell_unit == units.CREDIT:
        hs = sorted({r["harness"] for r in runs})
        if len(hs) > 1:
            raise SystemExit(
                f"셀 {key}에 서로 다른 harness가 섞였다: {', '.join(hs)} — "
                "크레딧 하네스는 오버헤드 차이가 커(kirocrew는 kiro-cli 직접 대비 "
                "2.2~2.5배) 혼합 계수가 조용히 틀린다. 하네스별로 분리하라.")
    return cell_unit


def _cell_from(runs, two_point_fit, med, file_unit):
    """2점 적합 결과 + run 메타 → 셀 dict.

    out_approx·out_missing은 조건부 키다 — 필드가 전무한 기존 원장에서 키를 만들지
    않아야 동봉 번들이 바이트 불변으로 유지된다.
    """
    d_env, d_ep, t_env, t_ep, o_env, o_ep = two_point_fit
    # run 분산 밴드용 실측 비용은 셀의 최대 N(전체 규모 지점)에서 취한다. 구 구현은
    # n == 8 리터럴이었다 — 초기 SUT(최대 N=8) 전제가 새어나와 최대 N이 다른
    # 프로젝트에서 빈 배열이 되고 밴드가 기본값으로 조용히 퇴화했다.
    max_n = max(r["n"] for r in runs)
    cell = {
        "S0": med([r["s0"] for r in runs]),
        "delta_env": d_env, "delta_ep": d_ep,
        "tau_env": t_env, "tau_ep": t_ep, "out_env": o_env, "out_ep": o_ep,
        "latency_s_per_turn": med([r["wall"] / max(r["turns"], 1) for r in runs]),
        "measured_costs": sorted(units.round_money(r["cost"], file_unit)
                                 for r in runs
                                 if r["n"] == max_n and r["cost"] is not None),
        # env_split_approx: 과거 단일-N 근사 경로의 흔적 — 현재는 항상 2점 fit이라
        # False 고정 (동봉 파일 스키마 안정성 위해 필드 유지).
        "n_runs": len(runs), "env_split_approx": False,
    }
    oa = [x["out_approx"] for x in runs if x.get("out_approx") is not None]
    if oa:
        cell["out_approx"] = any(oa)
    if any(x["out_missing"] for x in runs):
        cell["out_missing"] = True
    return cell



def _med(vals):
    return statistics.median(vals) if vals else None


def _two_point(runs):
    """크기가 다른 N 2점으로 env/ep를 분해한다. 단일 N이면 None."""
    by_n = {}
    for r in runs:
        by_n.setdefault(r["n"], []).append(r)
    if len(by_n) < 2:
        return None
    (n1, g1), (n2, g2) = sorted(by_n.items())[:2]

    def fit(field, s0_adjust=False):
        v1 = _med([g[field] - (g["s0"] if s0_adjust else 0) for g in g1])
        v2 = _med([g[field] - (g["s0"] if s0_adjust else 0) for g in g2])
        ep = (v2 - v1) / (n2 - n1)
        env = v1 - ep * n1
        return max(env, 0), max(ep, 1)

    d_env, d_ep = fit("cmax", s0_adjust=True)
    t_env, t_ep = fit("turns")
    o_env, o_ep = fit("out")
    return d_env, d_ep, t_env, t_ep, o_env, o_ep


def _cell_or_reason(runs, dropped_counts, min_runs, file_unit):
    """(셀 dict, None) 또는 (None, 제외 사유)."""
    if len(runs) < min_runs:
        m = dropped_counts.get("missing_transcript", 0)
        extra = f", missing_transcript={m}" if m else ""
        return None, f"insufficient_runs({len(runs)}<{min_runs}{extra})"
    tp = _two_point(runs)
    if tp is None:
        # env/ep 분해는 크기가 다른 N 2점이 필요하다 — 단일 N 셀은 산출 불가
        return None, "single_n(크기가 다른 N 2점 필요)"
    return _cell_from(runs, tp, _med, file_unit), None



def _build_cells(groups, per_run, dropped, min_runs, file_unit):
    """(셀 dict, 제외 사유 dict). 산출에서 빠지는 셀은 반드시 사유와 함께 남긴다 —
    무플래그 drop은 하류에서 원인 불명의 insufficient_calibration으로만 보인다
    (2026-07-26 감사 #5)."""
    cells, skipped = {}, {}
    for key, runs in groups.items():
        cell_unit = _check_cell_units(key, runs, per_run, file_unit)
        cell, why = _cell_or_reason(runs, dropped.get(key, {}), min_runs, file_unit)
        if cell is None:
            skipped[key] = why
            continue
        if cell_unit == units.UNKNOWN:
            # 과금 모드를 판정하지 못한 run이다 — 하류가 금액을 렌더하지 않도록
            # 표시한다(키 부재는 레거시 USD를 뜻하므로 명시값으로 남긴다).
            cell["cost_unit"] = units.UNKNOWN
        cells[key] = cell
    return cells, skipped


def _harness_mixed(groups):
    """하네스 혼합 검출(계획 D2) — 계수는 하네스의 함수라 섞이면 오염된다
    (S0·τ·out_env가 하네스에 지배됨)."""
    mixed = {}
    for key, runs in groups.items():
        hs = sorted({x["harness"] for x in runs})
        if len(hs) > 1:
            mixed[key] = hs
    return mixed


def _record_empty_cells(dropped, cells, skipped):
    """사용 가능 run이 0인 셀(게이트 전멸·트랜스크립트 전멸)은 groups에 없다 — 여기서
    기록한다. 원장에 등장하지 않는 셀은 기록하지 않는다(의도된 미실험인지 알 수 없다)."""
    for key, cnt in dropped.items():
        if key in cells or key in skipped or cnt["usable"] > 0:
            continue
        parts = [f"{k}={v}" for k, v in cnt.items() if k != "usable" and v]
        skipped[key] = f"no_usable_runs({', '.join(parts)})"


def calibrate(ledger_path, runs_dir, include=None, min_runs=2, pricing=None):
    rows = _load_ledger(ledger_path)
    # 게이트 통과 run만 — 실패 run은 조기 종료로 비용이 과소해 계수를 오염시킨다.
    # 사후 재판정(측정 인프라 위양성)된 run은 gate-adjudications.json으로 구제.
    # 걸러진 사유는 셀별로 집계한다 — 셀의 run이 전부 걸러지면(캠페인 실측: haiku
    # 게이트 0/6) 그 셀은 groups에 아예 없어, 집계 없이는 무플래그로 사라진다.
    adj_path = Path(ledger_path).parent / "gate-adjudications.json"
    adjudicated = set(json.loads(adj_path.read_text())["adjudicated_pass"]) if adj_path.exists() else set()
    per_run, dropped = _collect_runs(rows, runs_dir, include, adjudicated)
    groups = {}
    for v in per_run.values():
        groups.setdefault(v["cell"], []).append(v)

    # 산출에서 빠지는 셀은 사유와 함께 기록한다 — 무플래그 drop은 하류에서 원인 불명의
    # insufficient_calibration으로만 보인다 (2026-07-26 감사 #5).
    pricing = pricing or PRICING
    file_unit = pricing.get("unit", units.USD)
    cells, skipped = _build_cells(groups, per_run, dropped, min_runs, file_unit)
    harness_mixed = _harness_mixed(groups)
    _record_empty_cells(dropped, cells, skipped)
    out = {"version": "kn-cal-1", "source": str(ledger_path), "pricing": pricing,
           "alpha_default": 0.5, "cells": cells, "skipped_cells": skipped}
    if harness_mixed:   # 비어 있으면 키를 만들지 않는다 — 동봉 번들 바이트 불변 유지
        out["harness_mixed"] = harness_mixed
    return out



def _ols(xs, ys):
    """수동 최소자승 — statistics.linear_regression은 3.10+라 쓰지 않는다.

    반환 (기울기, 절편, R²). 설명변수 분산이 0이면 None.
    """
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    sst = sum((y - my) ** 2 for y in ys)
    ssr = sum((y - (a + b * x)) ** 2 for x, y in zip(xs, ys))
    return b, a, (1 - ssr / sst) if sst else 1.0


def _corr(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    den = (sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys)) ** 0.5
    return (sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den) if den else 0.0



def _report_q_out(turns, intercept, q_in, ref_out, min_samples):
    """q_in 적합의 잔차를 out_tokens에 회귀해 출력 단가를 진단한다.

    ctx와 out이 함께 자라면 단변량 분해가 out 효과를 q_in에 흡수하므로 상관계수를
    함께 알린다 — 정밀 추정이 아니라 이탈 탐지가 목적이다.
    """
    r = _corr([t["ctx_tokens"] for t in turns], [t.get("out_tokens", 0) for t in turns])
    resid = [(t.get("out_tokens", 0), t["credits"] - (intercept + q_in * t["ctx_tokens"]))
             for t in turns]
    fit_out = (_ols([x for x, _ in resid], [y for _, y in resid])
               if len(resid) >= min_samples else None)
    if fit_out is None:
        print("q_out: 산출 생략 — 표본 부족 또는 out_tokens 분산이 0")
        return
    q_out = fit_out[0]
    dev_out = (q_out - ref_out) / ref_out if ref_out else 0.0
    print(f"q_out = {q_out:.3e} cr/token — 동봉 {ref_out:.3e} 대비 {dev_out:+.1%} "
          f"(corr(ctx,out)={r:+.2f})")
    if abs(r) > 0.8:
        print("경고: ctx와 out이 함께 자라 분해 신뢰도가 낮다 — q_out 편향 가능.")


def check_pricing(runs_dir, pricing_spec=None, min_samples=4, tol=0.25):
    """turns.json들로 단가를 회귀해 가격표와 대조한다 (진단 전용).

    정밀 추정이 목적이 아니라 **동봉 계수 대비 이탈 탐지**가 목적이다 — 컨텍스트와
    출력이 함께 자라면 단변량 분해가 q_out 효과를 q_in에 흡수하므로, 상관계수를
    함께 출력하고 높으면 신뢰도 경고를 낸다.
    """
    runs_path = Path(runs_dir)
    if not runs_path.is_dir():
        raise SystemExit(f"--check-pricing 경로가 디렉터리가 아니거나 없다: {runs_path}")
    turns, skipped = [], 0
    for d in sorted(runs_path.iterdir()):
        f = d / "turns.json"
        if not f.is_file():
            skipped += 1
            continue
        try:
            turns += json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            skipped += 1
    print(f"진단: turns.json {len(turns)}턴 수집, run 디렉터리 {skipped}건 건너뜀 "
          "(정밀 추정이 아니라 동봉 가격표 대비 이탈 탐지가 목적이다)")
    if not turns:
        print("경고: 회귀할 턴이 없다 — kn-kiro-acp로 파일럿을 실행하라.")
        return
    spec = pricing_spec or "kiro-credit"
    pricing = units.load_pricing(spec)
    models = [(k, v) for k, v in pricing.items()
              if isinstance(v, dict) and isinstance(v.get("input"), (int, float))
              and not isinstance(v.get("input"), bool)]
    if not models:
        raise SystemExit("가격표에 수치 단가를 가진 모델 항목이 없다.")
    if len(models) > 1:
        raise SystemExit(
            f"가격표 '{spec}'에 모델이 여럿이라 기준을 정할 수 없다 "
            f"({', '.join(k for k, _ in models)}) — 단일 모델 가격표를 지정하라.")
    model_key, model_entry = models[0]
    # 어떤 표의 어떤 모델과 비교했는지 밝힌다 — 안 밝히면 진단값을 해석할 수 없다.
    print(f"기준 가격표: {spec} / 모델 {model_key} (단위 {pricing.get('unit', 'usd')})")
    ref_in = model_entry["input"] * model_entry.get(
        "cache_read_mult", pricing.get("cache_read_mult", 1.0)) / 1e6
    ref_out = model_entry["output"] / 1e6

    outs = sorted(t.get("out_tokens", 0) for t in turns)
    med_out = outs[len(outs) // 2]
    lean = [t for t in turns if t.get("out_tokens", 0) <= med_out]
    if len(lean) < min_samples:
        print(f"q_in: 산출 생략 — 표본 {len(lean)}건 < {min_samples}건")
        return
    fit = _ols([t["ctx_tokens"] for t in lean], [t["credits"] for t in lean])
    if fit is None:
        print("q_in: 산출 생략 — ctx_tokens 분산이 0")
        return
    q_in, intercept, r2 = fit
    dev = (q_in - ref_in) / ref_in if ref_in else 0.0
    print(f"q_in = {q_in:.3e} cr/token (절편 {intercept:+.4f}, R² {r2:.5f}, "
          f"n={len(lean)}) — 동봉 {ref_in:.3e} 대비 {dev:+.1%}")
    if abs(dev) > tol:
        print(f"경고: 동봉 가격표와 {abs(dev):.0%} 차이 — 자기 워크로드의 값으로 "
              "--pricing을 만들어 쓰라 (계수는 작업 조건의 함수다).")

    _report_q_out(turns, intercept, q_in, ref_out, min_samples)


def main(argv=None):
    """원장에서 calibration.json을 재생성한다 — 경로는 인자로 받는다.

    저장소 구조를 추정(구 `parents[2]`)하지 않는다. 그 추정은 디렉토리가 바뀌면 조용히
    깨졌고, 패키지 설치본에서는 애초에 성립하지 않는다.
    """
    ap = argparse.ArgumentParser(description="실측 원장에서 kn-estimator 캘리브레이션 산출")
    ap.add_argument("--ledger", type=Path, help="run_ledger.jsonl 경로 (--check-pricing이면 불필요)")
    ap.add_argument("--runs", type=Path, help="runs/ 디렉토리 (run_id/transcript.jsonl)")
    ap.add_argument("--out", type=Path, help="출력 경로 (생략 시 stdout)")
    ap.add_argument("--pricing", help="가격표 파일 경로 또는 동봉 이름(kiro-credit). "
                                      "생략 시 Anthropic 리스트가(USD)")
    ap.add_argument("--check-pricing", metavar="RUNS_DIR",
                    help="turns.json들로 단가를 회귀해 동봉 가격표와 대조 (진단 전용, "
                         "파일 미변경)")
    args = ap.parse_args(argv)
    if args.check_pricing:
        return check_pricing(args.check_pricing, args.pricing)
    if not args.ledger or not args.runs:
        raise SystemExit("--ledger와 --runs가 필요하다 (진단만 하려면 --check-pricing).")
    pricing = units.load_pricing(args.pricing) if args.pricing else None
    cal = calibrate(args.ledger, args.runs, pricing=pricing)
    if not cal["cells"]:
        # 조용한 실패 금지 — cells가 비면 파이프라인이 성공으로 오인하고, 그 파일을
        # 물린 kn-estimate만 뒤늦게 죽는다.
        raise SystemExit(
            "사용 가능한 run이 0건 — 셀이 산출되지 않았다 "
            f"(제외 사유: {cal['skipped_cells'] or '기록 없음 — 원장에 매칭 run 자체가 없음'}). "
            "원장의 label/model/gate/n 필드와 --runs 트랜스크립트 경로를 확인하라 (docs/GUIDE.md §4.4).")
    for cell, why in cal["skipped_cells"].items():
        print(f"경고: 셀 {cell} 제외 — {why}", file=sys.stderr)
    for cell, hs in cal.get("harness_mixed", {}).items():
        print(f"경고: 셀 {cell}에 서로 다른 harness가 섞였다: {', '.join(hs)} — "
              "계수는 하네스의 함수라 혼합은 계수를 오염시킨다. 하네스별로 원장을 "
              "분리해 캘리브레이션하라.", file=sys.stderr)
    text = json.dumps(cal, indent=1, ensure_ascii=False)
    if args.out:
        args.out.write_text(text)
        print(f"wrote {args.out} ({len(cal['cells'])} cells)")
    else:
        print(text)


if __name__ == "__main__":
    main()
