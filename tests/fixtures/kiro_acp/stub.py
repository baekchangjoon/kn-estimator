#!/usr/bin/env python3
"""테스트용 `kiro-cli acp` 스텁 — 실측 프레임(frames.json)을 재생한다.

`KIRO_CLI_BIN`으로 주입되며 `KN_STUB_MODE`가 시나리오를 고른다. 실크레딧을 쓰지
않고 ACP 러너를 검증하기 위한 장치다 — 다만 이 스텁은 설계자가 관측한 프로토콜을
재생할 뿐이므로 kiro-cli 버전업으로 인한 드리프트는 잡지 못한다(design spec §10).
"""
import json
import os
import sys
import time
from pathlib import Path

MODE = os.environ.get("KN_STUB_MODE", "normal")
FRAMES = json.loads((Path(__file__).parent / "frames.json").read_text())


def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _metadata(params):
    emit({"jsonrpc": "2.0", "method": "_kiro.dev/metadata", "params": params})


def _turn_frames(turn, msg_id):
    """한 턴의 프레임 시퀀스 — 모드별로 마지막 프레임 도착 시점이 다르다."""
    text = FRAMES["session_update"]["update"]["content"]["text"] * 4
    emit({"jsonrpc": "2.0", "method": "session/update",
          "params": {"update": {"content": {"text": text}}}})
    partial = dict(FRAMES["metadata_partial"], sessionId="stub-session")
    final = dict(FRAMES["metadata_final"], sessionId="stub-session")
    final["contextUsagePercentage"] = 1.0 * turn
    final["meteringUsage"] = [{"value": round(0.05 * turn, 4), "unit": "credit"}]
    final["turnDurationMs"] = 1000 * turn

    if MODE == "no_metering":
        emit({"jsonrpc": "2.0", "id": msg_id, "result": {"stopReason": "end_turn"}})
        return
    if MODE == "multi_frame":
        # 마지막 프레임 채택을 실제로 검증하려면 앞 프레임에 **다른 크레딧 값**이
        # 실려야 한다 — 같은 값이면 "첫 프레임 채택" 구현도 통과한다(리뷰 C-I6).
        _metadata(partial)
        decoy = dict(final, meteringUsage=[{"value": 9.99, "unit": "credit"}],
                     turnDurationMs=1)
        _metadata(decoy)
    emit({"jsonrpc": "2.0", "id": msg_id, "result": {"stopReason": "end_turn"}})
    if MODE == "late_metering":
        # 최초 grace(테스트는 0.3초로 준다)를 넘겨 연장 창에서 도착
        time.sleep(float(os.environ.get("KN_STUB_LATE_S", "0.5")))
    _metadata(final)


def main():
    if sys.argv[1:2] != ["acp"]:
        sys.stderr.write("stub: expected 'acp' subcommand\n")
        return 2
    pidfile = os.environ.get("KN_STUB_PIDFILE")
    if pidfile:
        Path(pidfile).write_text(str(os.getpid()))
    if MODE == "crash":
        sys.stderr.write("stub: fatal init failure (simulated)\n")
        return 9
    turn = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method, msg_id = msg.get("method"), msg.get("id")
        if method == "initialize":
            emit({"jsonrpc": "2.0", "id": msg_id,
                  "result": FRAMES["initialize_result"]})
        elif method == "session/new":
            emit({"jsonrpc": "2.0", "id": msg_id,
                  "result": {"sessionId": "stub-session"}})
        elif method == "session/prompt":
            if MODE == "hang":
                time.sleep(60)
                continue
            turn += 1
            if MODE == "request_flood":
                for i in range(1200):
                    emit({"jsonrpc": "2.0", "id": 10_000 + i,
                          "method": "session/request_permission", "params": {}})
            _turn_frames(turn, msg_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
