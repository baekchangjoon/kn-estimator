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
# 컨텍스트가 창에 닿으면 압축(compaction)이 끼어들어 선형성 검증이 무의미해진다.
# 그 전에 멈춘다.
CTX_PCT_ABORT = 92.0
TOKENS_PER_LINE = 10  # 실험 2·3에서 관측된 환산비 (300줄 ≈ 3,000토큰)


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

    print(f"session={sid} lines/turn={lines} (~{lines * TOKENS_PER_LINE:,} tok)")
    print("turn\tctx_tok\tctx_pct\tcredits\td_credits\td_ctx\tslope\twall_ms")
    rows, prev_cr, prev_tok = [], None, None
    try:
        for t in range(1, n_turns + 1):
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
            prev_cr, prev_tok = cr, tok

            rows.append({"turn": t, "credits": cr, "ctx_pct": pct, "ctx_tokens": tok,
                         "d_credits": d_cr, "d_ctx_tokens": d_tok, "segment_slope": slope,
                         "wall_ms": dur})
            print(f"{t}\t{tok}\t{pct}\t{cr}\t{d_cr}\t{d_tok}\t{slope}\t{dur}")

            if cr is None:
                print("  ⚠ metering 미수신 — 중단")
                break
            if pct is not None and pct >= CTX_PCT_ABORT:
                print(f"  ⚠ 컨텍스트 {pct:.1f}% — 압축 개입 전에 중단")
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
