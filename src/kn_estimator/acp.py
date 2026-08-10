#!/usr/bin/env python3
"""kn-kiro-acp — `kiro-cli acp`를 직접 구동해 턴별 크레딧을 실측한다.

사후 복원(sqlite·kirocrew 원장)과 달리 **실행하면서** 계측하므로 충실도가 가장
높다. 턴 종료 시 `_kiro.dev/metadata` 알림에서 credits·contextUsagePercentage·
turnDurationMs를 얻는다 (프로토콜 실측: research/kiro-credit-2026-08-10).

  kn-kiro-acp --prompts prompts.txt --label analyze --n 8 --gate pass --yes

**실제 크레딧을 소비한다.** 실행 전 턴 수를 알리고 확인을 받는다.
"""
import argparse
import collections
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import units

PROTOCOL_VERSION = "2025-08-22"          # 실기기 확정값(문자열) — 공개 스펙의 정수와 다르다
CLIENT_CAPABILITIES = {"fs": {"readTextFile": False, "writeTextFile": False},
                       "terminal": False}
MAX_CLIENT_REQUESTS = 1000               # 폭주 피어 방어
HARNESS = "kiro-acp"
METADATA_METHOD = "_kiro.dev/metadata"   # 턴 종료 시 usage를 싣는 알림
TRANSCRIPT_NAME = "transcript.jsonl"
_EOF = object()                          # stdout 스트림 종료 신호


class _Client:
    """최소 JSON-RPC 클라이언트.

    stdout 읽기는 리더 스레드가, 응답 쓰기는 메인 경로가 담당한다 — 합치면 피어가
    요청을 쏟을 때 파이프가 교착한다. stderr에도 리더를 붙여 지속 드레인한다
    (PIPE를 열고 비우지 않으면 버퍼가 차 하위 프로세스가 멈춘다).
    """

    def __init__(self, cwd, timeout):
        self.timeout = timeout
        exe = os.environ.get("KIRO_CLI_BIN", "kiro-cli")
        try:
            self.proc = subprocess.Popen(
                [exe, "acp"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, bufsize=1)
        except OSError as e:
            raise SystemExit(f"'{exe} acp' 실행 실패: {e} (KIRO_CLI_BIN으로 지정 가능)")
        self.deadline = time.monotonic() + timeout
        self.q = queue.Queue()
        self.err = collections.deque(maxlen=200)   # 400자 tail만 쓴다
        self._id = 0
        self.client_requests = 0
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self):
        for line in self.proc.stdout:
            self.q.put(line)
        self.q.put(None)

    def _read_stderr(self):
        for line in self.proc.stderr:
            self.err.append(line)

    def _write(self, obj):
        try:
            self.proc.stdin.write(json.dumps(obj) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError):
            raise SystemExit(self._died("하위 프로세스가 입력을 받지 않는다"))

    def _died(self, why):
        tail = "".join(self.err)[:400]
        return f"{why} — kiro-cli acp 조기 종료. stderr: {tail or '(없음)'}"

    def send(self, method, params):
        self._id += 1
        self._write({"jsonrpc": "2.0", "id": self._id, "method": method,
                     "params": params})
        return self._id

    def _timeout(self):
        return SystemExit(f"타임아웃 — --timeout({self.timeout:.0f}초) 내 응답 없음")

    def _classify(self, msg, want_id):
        """프레임 하나를 처리하고 루프에 줄 신호를 돌려준다.

        `"answer"` = want_id의 응답을 받음, `"final"` = 턴을 마감하는 metadata,
        `None` = 계속. 클라이언트발 요청은 여기서 즉시 -32601로 응답한다.
        """
        if msg.get("method") and "id" in msg:      # 클라이언트발 요청
            self.client_requests += 1
            if self.client_requests > MAX_CLIENT_REQUESTS:
                raise SystemExit(
                    f"에이전트 요청이 상한({MAX_CLIENT_REQUESTS})을 넘었다 — 중단한다.")
            self._write({"jsonrpc": "2.0", "id": msg["id"],
                         "error": {"code": -32601, "message": "method not found"}})
            return None
        if want_id is not None and msg.get("id") == want_id:
            return "answer"
        if (msg.get("method") == METADATA_METHOD
                and (msg.get("params") or {}).get("turnDurationMs") is not None):
            return "final"
        return None

    def _next_msg(self, want_id, saw_final):
        """큐에서 다음 JSON 프레임 하나. `None`이면 계속, `_EOF`면 스트림 종료."""
        try:
            line = self.q.get(timeout=0.1)
        except queue.Empty:
            return _EOF if (want_id is None and saw_final) else None
        if line is None:
            if want_id is not None:
                raise SystemExit(self._died("응답 대기 중"))
            return _EOF
        line = line.strip()
        if not line:
            return None
        try:
            return json.loads(line)
        except ValueError:
            return None                        # 비JSON 잡음 줄은 무시한다

    def pump(self, want_id=None, grace=0.0):
        """want_id 응답까지, 또는 grace 동안 프레임을 모은다.

        grace 모드에서는 `turnDurationMs`를 관측하고 큐가 비면 즉시 반환한다 —
        매 턴 grace 전체를 대기하면 실행이 불필요하게 느려진다.
        """
        frames, saw_final = [], False
        end = time.monotonic() + grace if want_id is None else self.deadline
        while time.monotonic() < end:
            if want_id is not None and time.monotonic() > self.deadline:
                raise self._timeout()
            msg = self._next_msg(want_id, saw_final)
            if msg is _EOF:
                break
            if msg is None:
                continue
            frames.append(msg)
            signal_ = self._classify(msg, want_id)
            if signal_ == "answer":
                return frames
            saw_final = saw_final or signal_ == "final"
        if want_id is not None:
            # 루프를 다 돌고 나왔다 = 데드라인 초과. 조용히 부분 프레임을 돌려주면
            # 상위가 "조기 종료"로 오진한다 — 타임아웃임을 명시한다.
            raise self._timeout()
        return frames

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass


def _last(frames, field):
    for msg in reversed(frames):
        if msg.get("method") != METADATA_METHOD:
            continue
        value = (msg.get("params") or {}).get(field)
        if value is not None:
            return value
    return None


def _credits(frames):
    """마지막 metadata 프레임의 크레딧 — 선행 프레임에 취소된 값이 실릴 수 있다."""
    for msg in reversed(frames):
        if msg.get("method") != METADATA_METHOD:
            continue
        for entry in (msg.get("params") or {}).get("meteringUsage") or []:
            if isinstance(entry, dict) and entry.get("unit") == "credit":
                try:
                    return float(entry["value"])
                except (KeyError, TypeError, ValueError):
                    raise SystemExit(f"ACP metering value가 수치가 아니다: {entry!r}")
    return None


def _text(frames):
    out = []
    for msg in frames:
        if msg.get("method") != "session/update":
            continue
        content = ((msg.get("params") or {}).get("update") or {}).get("content") or {}
        if isinstance(content, dict) and isinstance(content.get("text"), str):
            out.append(content["text"])
    return "".join(out)


def read_prompts(path):
    lines = [x.strip() for x in Path(path).read_text(encoding="utf-8").splitlines()]
    prompts = [x for x in lines if x and not x.startswith("#")]
    if not prompts:
        raise SystemExit(f"프롬프트 파일에 유효 줄이 없다: {path}")
    return prompts


def _flush_partial(runs_dir, run_id, turns):
    """실패 경로에서 이미 **지불된** 턴을 보존한다 — 재실행 비용을 날리지 않는다."""
    if not turns:
        return
    d = Path(runs_dir) / run_id
    d.mkdir(parents=True, exist_ok=True)
    _write_atomic(d / "turns.partial.json",
                  json.dumps(turns, indent=1, ensure_ascii=False))
    print(f"이미 실행된 {len(turns)}턴을 {d/'turns.partial.json'}에 보존했다.",
          file=sys.stderr)


def run_turns(client, session_id, prompts, grace, window, runs_dir=None, run_id=None):
    turns = []
    for i, prompt in enumerate(prompts, 1):
        req = client.send("session/prompt",
                          {"sessionId": session_id,
                           "prompt": [{"type": "text", "text": prompt}]})
        frames = client.pump(req)
        frames += client.pump(None, grace=grace)
        if _credits(frames) is None:
            # 즉시 실패로 단정하지 않는다 — 부하에서 후행 프레임이 늦을 수 있다.
            frames += client.pump(None, grace=grace * 2)
        turn_credits = _credits(frames)
        if turn_credits is None:
            _flush_partial(runs_dir, run_id, turns)
            raise SystemExit(
                f"턴 {i}: ACP metering 미수신(_kiro.dev/metadata를 받지 못했다) — "
                "측정 실패를 0으로 기록하지 않는다. 프로토콜 드리프트일 수 있으니 "
                "research/kiro-credit-2026-08-10/probe.py로 확인하라.")
        pct = _last(frames, "contextUsagePercentage")
        if pct is None:
            _flush_partial(runs_dir, run_id, turns)
            # 0으로 기록하면 트랜스크립트가 전 턴 0 컨텍스트가 되고, 계수가
            # delta_env=0으로 붕괴해 추정이 조용히 무너진다 — credits와 같은 등급으로 죽는다.
            raise SystemExit(
                f"턴 {i}: contextUsagePercentage 미수신 — 컨텍스트를 0으로 기록하면 "
                "계수가 조용히 붕괴한다. 프로토콜 드리프트일 수 있으니 "
                "research/kiro-credit-2026-08-10/probe.py로 확인하라.")
        turns.append({"turn": i,
                      "credits": turn_credits,
                      "ctx_tokens": round(pct / 100 * window),
                      "out_tokens": len(_text(frames).encode()) // 4,
                      "wall_ms": _last(frames, "turnDurationMs") or 0})
        print(f"  턴 {i}/{len(prompts)}: {turn_credits:.4f} cr, "
              f"ctx {turns[-1]['ctx_tokens']:,} tok", file=sys.stderr)
    return turns


def _write_atomic(path, text):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_outputs(runs_dir, run_id, turns, force):
    d = Path(runs_dir) / run_id
    d.mkdir(parents=True, exist_ok=True)
    # 존재 판정은 transcript 유무 하나로 한다 — 디렉터리 존재를 기준으로 삼으면
    # --force가 오히려 실패하는 극성 뒤집힘이 생긴다.
    if not force and (d / TRANSCRIPT_NAME).exists():
        raise SystemExit(f"산출물이 이미 있다: {d} — 덮어쓰려면 --force를 쓰라.")
    _write_atomic(d / TRANSCRIPT_NAME, "".join(
        json.dumps({"type": "assistant", "message": {
            "id": f"{run_id}-{t['turn']}",
            "usage": {"cache_read_input_tokens": t["ctx_tokens"],
                      "input_tokens": 0, "cache_creation_input_tokens": 0}}}) + "\n"
        for t in turns))
    _write_atomic(d / "turns.json", json.dumps(turns, indent=1, ensure_ascii=False))
    return d


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="kiro-cli acp를 직접 구동해 턴별 크레딧을 실측한다 (실크레딧 소비)")
    ap.add_argument("--prompts", required=True, help="한 줄에 프롬프트 하나 (빈 줄·# 무시)")
    ap.add_argument("--label", required=True, help="작업 라벨")
    ap.add_argument("--model", default="kiro-default", help="가격표의 모델 키")
    ap.add_argument("--n", type=int, required=True, help="이 run이 처리한 단위 수")
    ap.add_argument("--rep", type=int, default=1, help="반복 번호")
    ap.add_argument("--gate", default="pass", choices=["pass", "fail"], help="게이트 판정")
    ap.add_argument("--runs-dir", default="runs", help="트랜스크립트 디렉토리")
    ap.add_argument("--ledger", default="run_ledger.jsonl", help="원장 파일")
    ap.add_argument("--run-id", help="원장 run_id")
    ap.add_argument("--timeout", type=float, default=600.0, help="전체 실행 데드라인(초)")
    ap.add_argument("--grace", type=float, default=3.0, help="후행 metadata 유예(초)")
    ap.add_argument("--context-window", type=int, default=200_000,
                    help="컨텍스트 창 토큰 (ACP 실측 기본 200000)")
    ap.add_argument("--yes", action="store_true", help="크레딧 소비 확인을 건너뛴다")
    ap.add_argument("--force", action="store_true", help="기존 산출물을 덮어쓴다")
    args = ap.parse_args(argv)

    prompts = read_prompts(args.prompts)
    print(f"{len(prompts)}턴을 실행한다 — 실제 크레딧을 소비합니다.", file=sys.stderr)
    if not args.yes:
        if not sys.stdin.isatty():
            raise SystemExit("비대화형 실행에는 --yes가 필요하다 (크레딧 소비 확인).")
        if input("진행할까요? [y/N] ").strip().lower() not in ("y", "yes"):
            raise SystemExit("사용자가 취소했다.")

    run_id = args.run_id or f"acp_{args.label}-{args.model}-n{args.n}-r{args.rep}"
    # 크레딧을 쓰기 **전에** 충돌을 잡는다 — 실행 후에 거부하면 실비만 날린다.
    existing = Path(args.runs_dir) / run_id / TRANSCRIPT_NAME
    if existing.exists() and not args.force:
        raise SystemExit(f"산출물이 이미 있다: {existing.parent} — 덮어쓰려면 --force를 쓰라.")
    client = _Client(os.getcwd(), args.timeout)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: (client.close(), sys.exit(130)))
    try:
        req = client.send("initialize", {"protocolVersion": PROTOCOL_VERSION,
                                         "clientCapabilities": CLIENT_CAPABILITIES})
        if not any(m.get("id") == req and "result" in m for m in client.pump(req)):
            raise SystemExit(client._died("initialize 실패"))
        req = client.send("session/new", {"cwd": os.getcwd(), "mcpServers": []})
        session = next((m for m in client.pump(req) if m.get("id") == req), None)
        if not session or "result" not in session:
            raise SystemExit(client._died("session/new 실패"))
        turns = run_turns(client, session["result"]["sessionId"], prompts,
                          args.grace, args.context_window,
                          args.runs_dir, run_id)
    finally:
        client.close()

    d = write_outputs(args.runs_dir, run_id, turns, args.force)
    row = {"run_id": run_id, "label": args.label, "model": args.model,
           "role": "run_total", "n": args.n, "rep": args.rep, "gate": args.gate,
           "cost": round(sum(t["credits"] for t in turns), 6),
           "cost_unit": units.CREDIT,
           "output_tokens": sum(t["out_tokens"] for t in turns),
           "wall_s": round(sum(t["wall_ms"] for t in turns) / 1000),
           "harness": HARNESS, "out_approx": True}
    led = Path(args.ledger)
    led.parent.mkdir(parents=True, exist_ok=True)
    with open(led, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{d} 생성 ({len(turns)}턴)")
    print(f"{args.ledger}에 1줄 추가: run_id={run_id} cost={row['cost']} cr")


if __name__ == "__main__":
    main()
