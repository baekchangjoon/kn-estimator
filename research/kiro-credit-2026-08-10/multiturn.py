"""kiro-cli acp 다턴 파일럿 — 턴별 (credits, ctx%, wall) 수집. stdlib only."""
import json, subprocess, sys, threading, queue, time, tempfile

PV = "2025-08-22"
CAPS = {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}

class Acp:
    def __init__(self, timeout=600.0):
        self.cwd = tempfile.mkdtemp(prefix="acp-mt-")
        self.p = subprocess.Popen(["kiro-cli", "acp"], cwd=self.cwd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, bufsize=1)
        self.q = queue.Queue(); self.deadline = time.time() + timeout; self._id = 0
        threading.Thread(target=self._reader, daemon=True).start()
    def _reader(self):
        for line in self.p.stdout: self.q.put(line)
        self.q.put(None)
    def send(self, method, params):
        self._id += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self._id,
                                       "method": method, "params": params}) + "\n")
        self.p.stdin.flush(); return self._id
    def pump(self, want_id=None, grace=0.0):
        """want_id 응답까지(또는 grace 동안) 프레임 수집."""
        out, end = [], (time.time() + grace) if want_id is None else self.deadline
        while time.time() < end:
            try: line = self.q.get(timeout=0.5)
            except queue.Empty:
                if want_id is None: continue
                continue
            if line is None: break
            line = line.strip()
            if not line: continue
            try: m = json.loads(line)
            except Exception: continue
            out.append(m)
            if m.get("method") and "id" in m:
                self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": m["id"],
                    "error": {"code": -32601, "message": "method not found"}}) + "\n")
                self.p.stdin.flush(); continue
            if want_id is not None and m.get("id") == want_id: break
        return out

def main(n_turns=8):
    a = Acp()
    i = a.send("initialize", {"protocolVersion": PV, "clientCapabilities": CAPS})
    if "result" not in (a.pump(i)[-1] or {}): print("INIT FAIL"); return 2
    i = a.send("session/new", {"cwd": a.cwd, "mcpServers": []})
    fr = a.pump(i); ses = [m for m in fr if m.get("id") == i][-1]
    sid = ses["result"]["sessionId"]
    print(f"session={sid}\nturn\tcredits\tctx_pct\twall_ms")
    rows = []
    for t in range(1, n_turns + 1):
        prompt = (f"Turn {t}: list exactly 25 random English nouns, comma-separated, "
                  "one line, no commentary.")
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
        rows.append({"turn": t, "credits": cr, "ctx_pct": pct, "wall_ms": dur})
        print(f"{t}\t{cr}\t{pct}\t{dur}")
        if cr is None: print("  ⚠ metering 미수신"); break
    json.dump(rows, open("/tmp/kn-acp/multiturn.json", "w"), indent=1)
    a.p.kill()
    tot = sum(r["credits"] or 0 for r in rows)
    print(f"\n총 크레딧 {tot:.4f} / {len(rows)}턴")
    return 0

if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 8))
