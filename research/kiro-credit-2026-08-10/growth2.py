import json, sys
sys.path.insert(0, "/tmp/kn-acp")
from multiturn import Acp, PV, CAPS

def filler(turn, lines):
    return "\n".join(f"seg {turn:02d}-{i:04d}: quantum ledger harbor mineral tangent voyage bracket "
                     f"lantern prairie summit" for i in range(lines))

def main(n_turns, lines):
    a = Acp(timeout=1500.0)
    i = a.send("initialize", {"protocolVersion": PV, "clientCapabilities": CAPS}); a.pump(i)
    i = a.send("session/new", {"cwd": a.cwd, "mcpServers": []})
    fr = a.pump(i); sid = [m for m in fr if m.get("id") == i][-1]["result"]["sessionId"]
    print(f"session={sid} filler_lines={lines}\nturn\tcredits\tctx_tok\td_credits\twall_ms")
    rows, prev = [], None
    for t in range(1, n_turns + 1):
        prompt = f"{filler(t, lines)}\n\nTurn {t}: ignore the lines above. Reply with exactly: OK{t}"
        i = a.send("session/prompt", {"sessionId": sid,
                                      "prompt": [{"type": "text", "text": prompt}]})
        fr = a.pump(i) + a.pump(None, grace=3.0)
        meta = [m.get("params", {}) for m in fr if m.get("method") == "_kiro.dev/metadata"]
        cr = next((mu["value"] for m in reversed(meta)
                   for mu in (m.get("meteringUsage") or []) if mu.get("unit") == "credit"), None)
        dur = next((m.get("turnDurationMs") for m in reversed(meta)
                    if m.get("turnDurationMs") is not None), None)
        pct = next((m.get("contextUsagePercentage") for m in reversed(meta)
                    if m.get("contextUsagePercentage") is not None), None)
        tok = round(pct / 100 * 200_000) if pct is not None else None
        d = None if (cr is None or prev is None) else round(cr - prev, 5)
        prev = cr
        rows.append({"turn": t, "credits": cr, "ctx_pct": pct, "ctx_tokens": tok, "wall_ms": dur})
        print(f"{t}\t{cr}\t{tok}\t{d}\t{dur}")
        if cr is None: print("  ⚠ metering 미수신"); break
    json.dump(rows, open(f"/tmp/kn-acp/growth2_{lines}.json", "w"), indent=1)
    a.p.kill()
    print(f"\n총 {sum(r['credits'] or 0 for r in rows):.4f} cr / {len(rows)}턴")

if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
