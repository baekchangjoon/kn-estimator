"""kirocrew 사용량 원장 리더 — 이미 kirocrew로 돌린 ACP 실행의 턴별 크레딧.

kirocrew는 `kiro-cli acp`를 감싸며 턴마다 `_kiro.dev/metadata`의 credits를
`<KIROCREW_HOME>/usage/tokens/YYYY-MM-DD.jsonl`에 영속한다. ACP 세션은
`conversations_v2`에 남지 않으므로 이 원장이 유일한 사용량 소스다.

주의: provider `acp` 레코드의 토큰 필드(input/output/cache_*)는 항상 0이다 —
Kiro가 토큰을 보고하지 않기 때문이다. 출력 토큰을 얻을 수 없어 이 경로로 만든
계수는 출력 항이 빠져 **과소추정**된다(kn-estimate가 그 사실을 고지한다).
"""
import json
import os
from pathlib import Path

PROVIDER = "acp"
PHASE = "per_turn"


_SKIP = object()        # 이 슬롯 레코드이지만 수치가 깨져 쓸 수 없음


def _turn_of(rec, slot, date):
    """이 슬롯의 per_turn 레코드면 턴 dict, 다른 슬롯이면 None, 수치 결손이면 _SKIP.

    결측·비수치를 0으로 바꾸면 크레딧이 조용히 줄고 컨텍스트 0인 턴이 생겨 계수가
    붕괴한다 — 그래서 0 대체 대신 스킵하고 호출부가 건수를 보고한다.
    """
    if rec.get("slot") != slot or rec.get("provider") != PROVIDER:
        return None
    if rec.get("phase") != PHASE:
        return None
    try:
        return {"credits": float(rec["credits"]),
                "context_used": int(rec["context_used"]),
                "duration_ms": int(rec.get("duration_ms") or 0),
                "ts": str(rec.get("ts") or ""), "date": date}
    except (KeyError, TypeError, ValueError):
        return _SKIP


def default_dir():
    home = os.environ.get("KIROCREW_HOME")
    return Path(home) if home else Path.home() / ".kiro/crew"


def _scan_shard(shard, slot, all_slots):
    """샤드 1개 → (턴 리스트, 스킵 건수). 파싱 불가 줄과 수치 결손을 함께 센다."""
    turns, skipped = [], 0
    for line in shard.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            skipped += 1
            continue
        if not isinstance(rec, dict) or rec.get("_type") != "tokens":
            continue
        all_slots.add(rec.get("slot"))
        turn = _turn_of(rec, slot, shard.stem)
        if turn is _SKIP:
            skipped += 1
        elif turn is not None:
            turns.append(turn)
    return turns, skipped


def load_slot(base_dir, slot):
    """(턴 리스트, 스킵된 줄 수, 걸친 날짜 수).

    턴은 ts 오름차순이며 `{credits, context_used, duration_ms, ts, date}` 형태다.
    """
    tokens_dir = Path(base_dir) / "usage/tokens"
    if not tokens_dir.is_dir():
        raise SystemExit(f"kirocrew 사용량 디렉터리가 없다: {tokens_dir} "
                         "(--kirocrew-dir 또는 KIROCREW_HOME으로 지정 가능)")
    turns, skipped, all_slots = [], 0, set()
    for shard in sorted(tokens_dir.glob("*.jsonl")):
        found, n_skip = _scan_shard(shard, slot, all_slots)
        turns += found
        skipped += n_skip
    if not turns:
        known = ", ".join(sorted(s for s in all_slots if s)) or "없음"
        raise SystemExit(f"kirocrew 원장에 슬롯 '{slot}'의 per_turn 레코드가 없다 — "
                         f"가용 슬롯: {known}")
    turns.sort(key=lambda t: t["ts"])
    return turns, skipped, len({t["date"] for t in turns})
