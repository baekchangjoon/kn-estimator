"""실험 5 — 고컨텍스트 구간(35K~175K)에서 q_in 선형성 검증.

실험 2·3은 3.6K~25K 구간만 봤다. ACP 창 한계는 200K이므로, 그 사이에서 기울기가
드리프트하면 큰 K에 대한 K* 추정이 틀린다. 증분을 **동일**하게 두어 구간마다
독립적인 기울기 추정치(Δcredits/Δctx)를 얻는 것이 이 설계의 핵심이다.

실제 크레딧을 소비한다. 예상 소비 = q_in × Σ(턴별 컨텍스트) ≈ 8 cr (기본 인자).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from multiturn import Acp, PV, CAPS  # noqa: E402

CONTEXT_WINDOW = 200_000
# 컨텍스트가 창을 넘기려 하면 압축(compaction)이 끼어들어 그 턴은 선형성 검증에
# 쓸 수 없다. 사후 확인으로는 막을 수 없으므로(넘긴 뒤에야 알게 된다) **다음 턴의
# 컨텍스트를 직전 증분으로 예측해** 보내기 전에 멈춘다.
CTX_PCT_ABORT = 95.0
TOKENS_PER_LINE = 4.2  # 실측 환산비 (600줄 ≈ 2,540토큰 / 3,500줄 ≈ 14,725토큰)


def filler(turn, lines):
    return "\n".join(
        f"seg {turn:02d}-{i:05d}: quantum ledger harbor mineral tangent voyage bracket "
        f"lantern prairie summit" for i in range(lines)
    )


def _last(meta, pick):
    """metadata 프레임은 턴마다 여러 개 오고 마지막에만 값이 실린다."""
    return next((v for m in reversed(meta) for v in [pick(m)] if v is not None), None)


def _credit(params):
    for mu in (params.get("meteringUsage") or []):
        if mu.get("unit") == "credit":
            return mu.get("value")
    return None


def run(n_turns, lines, out_path):
    a = Acp(timeout=3600.0)
    i = a.send("initialize", {"protocolVersion": PV, "clientCapabilities": CAPS})
    a.pump(i)
    i = a.send("session/new", {"cwd": a.cwd, "mcpServers": []})
    fr = a.pump(i)
    sid = [m for m in fr if m.get("id") == i][-1]["result"]["sessionId"]

    print(f"session={sid} lines/turn={lines} (~{round(lines * TOKENS_PER_LINE):,} tok)")
    print("turn\tctx_tok\tctx_pct\tcredits\td_credits\td_ctx\tslope\twall_ms")
    rows, prev_cr, prev_tok, last_growth = [], None, None, None
    try:
        for t in range(1, n_turns + 1):
            # 보내기 전에 예측한다 — 압축은 넘긴 뒤에 알게 되므로 사후 검사로는 못 막는다.
            if prev_tok is not None and last_growth:
                projected = prev_tok + last_growth
                if projected >= CONTEXT_WINDOW * CTX_PCT_ABORT / 100:
                    print(f"  ⚠ 다음 턴 예상 컨텍스트 {projected:,} — 압축 전에 중단")
                    break
            prompt = (f"{filler(t, lines)}\n\n"
                      f"Turn {t}: ignore the lines above. Reply with exactly: OK{t}")
            i = a.send("session/prompt",
                       {"sessionId": sid, "prompt": [{"type": "text", "text": prompt}]})
            fr = a.pump(i) + a.pump(None, grace=5.0)
            meta = [m.get("params", {}) for m in fr
                    if m.get("method") == "_kiro.dev/metadata"]

            cr = _last(meta, _credit)
            dur = _last(meta, lambda m: m.get("turnDurationMs"))
            pct = _last(meta, lambda m: m.get("contextUsagePercentage"))
            tok = round(pct / 100 * CONTEXT_WINDOW) if pct is not None else None

            d_cr = None if (cr is None or prev_cr is None) else round(cr - prev_cr, 6)
            d_tok = None if (tok is None or prev_tok is None) else tok - prev_tok
            slope = (round(d_cr / d_tok, 9)
                     if (d_cr is not None and d_tok) else None)
            if d_tok and d_tok > 0:
                last_growth = d_tok
            elif tok is not None and prev_tok is None:
                last_growth = tok  # 첫 턴 = 시스템 프롬프트 + 주입분
            prev_cr, prev_tok = cr, tok

            rows.append({"turn": t, "credits": cr, "ctx_pct": pct, "ctx_tokens": tok,
                         "d_credits": d_cr, "d_ctx_tokens": d_tok, "segment_slope": slope,
                         "wall_ms": dur})
            print(f"{t}\t{tok}\t{pct}\t{cr}\t{d_cr}\t{d_tok}\t{slope}\t{dur}")

            if cr is None:
                print("  ⚠ metering 미수신 — 중단")
                break
            if d_tok is not None and d_tok < 0:
                print(f"  ⚠ 컨텍스트가 줄었다({-d_tok:,}) — 압축 발동, 이후 턴은 "
                      "선형성 검증에 못 쓴다")
                break
    finally:
        # 실패·중단 경로에서도 부분 결과를 남기고 프로세스를 회수한다.
        with open(out_path, "w") as fh:
            json.dump(rows, fh, indent=1)
        a.p.kill()

    spent = sum(r["credits"] or 0 for r in rows)
    print(f"\n{len(rows)}턴 / 총 {spent:.4f} cr → {out_path}")
    return rows


if __name__ == "__main__":
    turns = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    per_turn_lines = int(sys.argv[2]) if len(sys.argv) > 2 else 3500
    dest = sys.argv[3] if len(sys.argv) > 3 else "data/growth3.json"
    run(turns, per_turn_lines, dest)
