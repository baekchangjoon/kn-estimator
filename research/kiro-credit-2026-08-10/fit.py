"""실험 원자료(JSON)에서 credits ~ context_tokens 회귀와 구간별 기울기를 낸다.

stdlib만 쓴다(numpy 없음). 여러 파일을 주면 각각 따로 적합해 기울기를 비교한다 —
저컨텍스트 실행과 고컨텍스트 실행의 q_in이 같은지 보는 것이 목적이다.
"""
import json
import sys


def ols(xs, ys):
    """(기울기, 절편, R²). 점이 2개 미만이거나 x가 상수면 None."""
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    sst = sum((y - my) ** 2 for y in ys)
    sse = sum((y - (a + b * x)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 if sst == 0 else 1 - sse / sst
    return b, a, r2


def load(path):
    with open(path) as fh:
        rows = json.load(fh)
    return [r for r in rows
            if r.get("credits") is not None and r.get("ctx_tokens")]


def report(path):
    rows = load(path)
    if not rows:
        print(f"{path}: 사용 가능한 점 없음")
        return None
    xs = [r["ctx_tokens"] for r in rows]
    ys = [r["credits"] for r in rows]
    fit = ols(xs, ys)
    print(f"\n=== {path} ===")
    print(f"점 {len(rows)}개, 컨텍스트 {min(xs):,} ~ {max(xs):,} 토큰")
    if fit:
        b, a, r2 = fit
        print(f"credits = {a:.6f} + {b:.6e} × ctx_tokens   (R² = {r2:.6f})")
    print("구간별 기울기 Δcredits/Δctx:")
    for prev, cur in zip(rows, rows[1:]):
        d_cr = cur["credits"] - prev["credits"]
        d_tok = cur["ctx_tokens"] - prev["ctx_tokens"]
        if d_tok:
            print(f"  {prev['ctx_tokens']:>7,} → {cur['ctx_tokens']:>7,} : "
                  f"{d_cr / d_tok:.6e}  (Δcr={d_cr:+.5f})")
    return fit


if __name__ == "__main__":
    paths = sys.argv[1:] or ["data/growth3.json"]
    fits = [(p, report(p)) for p in paths]
    ok = [(p, f[0]) for p, f in fits if f]
    if len(ok) > 1:
        print("\n=== 실행 간 기울기 비교 ===")
        base = ok[0][1]
        for p, b in ok:
            print(f"  {b:.6e}  ({b / base:+.3f}×)  {p}")
