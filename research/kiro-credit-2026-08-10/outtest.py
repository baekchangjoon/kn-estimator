import json, sys
sys.path.insert(0, "/tmp/kn-acp")
from multiturn import Acp, PV, CAPS
TOPICS = ["harbors","minerals","voyages","lanterns","prairies","summits","bridges","orchards"]
def main(n=6):
    a = Acp(timeout=900.0)
    i = a.send("initialize", {"protocolVersion": PV, "clientCapabilities": CAPS}); a.pump(i)
    i = a.send("session/new", {"cwd": a.cwd, "mcpServers": []})
    fr = a.pump(i); sid = [m for m in fr if m.get("id") == i][-1]["result"]["sessionId"]
    print("turn\tcredits\tctx_tok\tout_words\twall_ms")
    rows = []
    for t in range(1, n + 1):
        prompt = f"Write exactly 300 words about {TOPICS[(t-1) % len(TOPICS)]}. Prose only."
        i = a.send("session/prompt", {"sessionId": sid,
                                      "prompt": [{"type": "text", "text": prompt}]})
        fr = a.pump(i) + a.pump(None, grace=3.0)
        meta = [m.get("params", {}) for m in fr if m.get("method") == "_kiro.dev/metadata"]
        text = "".join(c.get("text", "") for m in fr if m.get("method") == "session/update"
                       for c in [(m.get("params", {}).get("update", {}) or {}).get("content", {}) or {}])
        cr = next((mu["value"] for m in reversed(meta)
                   for mu in (m.get("meteringUsage") or []) if mu.get("unit") == "credit"), None)
        dur = next((m.get("turnDurationMs") for m in reversed(meta)
                    if m.get("turnDurationMs") is not None), None)
        pct = next((m.get("contextUsagePercentage") for m in reversed(meta)
                    if m.get("contextUsagePercentage") is not None), None)
        tok = round(pct / 100 * 200_000) if pct is not None else None
        rows.append({"turn": t, "credits": cr, "ctx_tokens": tok,
                     "out_words": len(text.split()), "wall_ms": dur})
        print(f"{t}\t{cr}\t{tok}\t{len(text.split())}\t{dur}")
        if cr is None: break
    json.dump(rows, open("/tmp/kn-acp/outtest.json", "w"), indent=1)
    a.p.kill()
    print(f"\n총 {sum(r['credits'] or 0 for r in rows):.4f} cr")
if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 6)
