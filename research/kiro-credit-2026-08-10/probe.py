"""kiro-cli acp 1턴 프로브 — metering 수신 확인 (stdlib only)."""
import json, subprocess, sys, threading, queue, time, tempfile

PV = "2025-08-22"
CAPS = {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}

def main(prompt, timeout=180.0, grace=3.0):
    cwd = tempfile.mkdtemp(prefix="acp-probe-")
    p = subprocess.Popen(["kiro-cli", "acp"], cwd=cwd, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    q = queue.Queue()
    def reader():
        for line in p.stdout:
            q.put(line)
        q.put(None)
    threading.Thread(target=reader, daemon=True).start()
    def send(obj):
        p.stdin.write(json.dumps(obj) + "\n"); p.stdin.flush()
    deadline = time.time() + timeout
    frames = []
    def recv_until(pred):
        while time.time() < deadline:
            try: line = q.get(timeout=1.0)
            except queue.Empty: continue
            if line is None: return None
            line = line.strip()
            if not line: continue
            try: msg = json.loads(line)
            except Exception: continue
            frames.append(msg)
            if msg.get("method") and "id" in msg:      # 클라이언트발 요청 → 즉시 오류 응답
                send({"jsonrpc": "2.0", "id": msg["id"],
                      "error": {"code": -32601, "message": "method not found"}})
                continue
            if pred(msg): return msg
        return None
    send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
          "params": {"protocolVersion": PV, "clientCapabilities": CAPS}})
    init = recv_until(lambda m: m.get("id") == 1)
    print("INIT:", json.dumps(init)[:300] if init else "NONE")
    if not init or "result" not in init:
        p.kill(); print("STDERR:", p.stderr.read()[:600]); return 2
    send({"jsonrpc": "2.0", "id": 2, "method": "session/new",
          "params": {"cwd": cwd, "mcpServers": []}})
    ses = recv_until(lambda m: m.get("id") == 2)
    print("SESSION:", json.dumps(ses)[:300] if ses else "NONE")
    if not ses or "result" not in ses:
        p.kill(); print("STDERR:", p.stderr.read()[:600]); return 3
    sid = ses["result"].get("sessionId")
    send({"jsonrpc": "2.0", "id": 3, "method": "session/prompt",
          "params": {"sessionId": sid, "prompt": [{"type": "text", "text": prompt}]}})
    resp = recv_until(lambda m: m.get("id") == 3)
    print("PROMPT_DONE:", json.dumps(resp)[:200] if resp else "NONE")
    end = time.time() + grace
    while time.time() < end:
        try: line = q.get(timeout=0.3)
        except queue.Empty: continue
        if line is None: break
        try: frames.append(json.loads(line.strip()))
        except Exception: pass
    meta = [f for f in frames if f.get("method") == "_kiro.dev/metadata"]
    print(f"\n=== metadata 프레임 {len(meta)}건 ===")
    for m in meta: print(json.dumps(m.get("params"), ensure_ascii=False)[:400])
    p.kill()
    return 0 if meta else 4

if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "Reply with exactly: OK"))
