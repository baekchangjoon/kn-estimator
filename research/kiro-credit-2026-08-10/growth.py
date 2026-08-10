"""컨텍스트 성장 실험 — 턴마다 filler를 주입해 누적 컨텍스트 대비 credits 반응 측정."""
import json, sys, os
sys.path.insert(0, "/tmp/kn-acp")
from multiturn import Acp, PV, CAPS

FILLER_LINES = 300   # 줄당 ~10토큰 → 턴당 ~3000토큰

def filler(turn):
    return "\n".join(f"line {turn:02d}-{i:03d}: alpha bravo charlie delta echo foxtrot golf hotel"
                     for i in range(FILLER_LINES))

def main(n_turns=10):
    a = Acp(timeout=900.0)
    i = a.send("initialize", {"protocolVersion": PV, "clientCapabilities": CAPS}); a.pump(i)
    i = a.send("session/new", {"cwd": a.cwd, "mcpServers": []})
    fr = a.pump(i); sid = [m for m in fr if m.get("id") == i][-1]["result"]["sessionId"]
    print(f"session={sid}\nturn\tcredits\tctx_pct\tctx_tok(200K)\twall_ms")
    rows = []
    for t in range(1, n_turns + 1):
        prompt = (f"{filler(t)}\n\nTurn {t}: ignore the lines above. Reply with exactly: OK{t}")
        i = a.send("session/prompt", {"sessionId": sid,
                                      "prompt": [{"type": "text", "text": prompt}]})
        fr = a.pump(i) + a.pump(None, grace=2.5)
        meta = [m.get("params", {}) for m in fr if m.get("method") == "_kiro.dev/metadata"]
        cr = next((mu["value"] for m in reversed(meta)
                   for mu in (m.get("meteringUsage") or []) if mu.get("unit") == "credit"), None)
        dur = next((m.get("turnDurationMs") for m in reversed(meta)
                    if m.get("turnDurationMs") is not None), None)
        pct = next((m.get("contextUsagePercentage") for m in reversed(meta)
                    if m.get("contextUsagePercentage") is not None), None)
        tok = round(pct / 100 * 200_000) if pct is not None else None
        rows.append({"turn": t, "credits": cr, "ctx_pct": pct, "ctx_tokens": tok, "wall_ms": dur})
        print(f"{t}\t{cr}\t{pct}\t{tok}\t{dur}")
        if cr is None: print("  ⚠ metering 미수신"); break
    json.dump(rows, open("/tmp/kn-acp/growth.json", "w"), indent=1)
    a.p.kill()
    print(f"\n총 {sum(r['credits'] or 0 for r in rows):.4f} cr / {len(rows)}턴")
    return 0

if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 10))
