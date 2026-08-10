"""Kiro 크레딧 캘리브레이션 수용 E2E (REQ-001~017).

요구사항명세: docs/superpowers/requirements/2026-08-10-kiro-credit-requirements.md
design spec:  docs/superpowers/specs/2026-08-10-kiro-credit-calibration-design.md
실증 근거:    research/kiro-credit-2026-08-10/FINDINGS.md

실크레딧을 쓰지 않는다 — ACP 경로는 tests/fixtures/kiro_acp/stub.py를
`KIRO_CLI_BIN`으로 주입해 검증한다.
"""
import hashlib
import json
import os
import sqlite3
import stat
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
STUB = REPO / "tests/fixtures/kiro_acp/stub.py"
SUT = Path(os.environ.get("KN_SUT") or REPO / "petclinic")


# ---- 픽스처 헬퍼 -------------------------------------------------------------

def _conv(rate_unit="Credit", model_id="auto", window=200000, turns=3):
    """실DB에서 확인한 conversations_v2 value 스키마(2026-08-10 실측)."""
    return {"model_info": {"model_id": model_id, "model_name": model_id,
                           "rate_unit": rate_unit, "rate_multiplier": 1.0,
                           "context_window_tokens": window},
            "history": [{"user": {"content": {"Prompt": {"prompt": f"p{i}"}}},
                         "assistant": {"Response": {"message_id": f"m{i}",
                                                    "content": "ok"}},
                         "request_metadata": {"context_usage_percentage": 1.0 + i,
                                              "message_id": f"m{i}"}}
                        for i in range(turns)]}


def _db(tmp_path, value, cid="conv-1", key="/proj"):
    p = tmp_path / "data.sqlite3"
    con = sqlite3.connect(str(p))
    con.execute("CREATE TABLE conversations_v2 (key TEXT, conversation_id TEXT, "
                "value TEXT, created_at INT, updated_at INT)")
    con.execute("INSERT INTO conversations_v2 VALUES (?,?,?,?,?)",
                (key, cid, json.dumps(value), 1000, 31000))
    con.commit()
    con.close()
    return str(p)


def _stub_env(monkeypatch, tmp_path, mode="normal"):
    launcher = tmp_path / "kiro-cli-stub"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{STUB}" "$@"\n')
    launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("KIRO_CLI_BIN", str(launcher))
    monkeypatch.setenv("KN_STUB_MODE", mode)


def _run(monkeypatch, mod, argv):
    monkeypatch.setattr(sys, "argv", [mod.__name__] + argv)
    mod.main()


def _ledger_rows(path):
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]


def _write_ledger(path, rows):
    Path(path).write_text("".join(json.dumps(r) + "\n" for r in rows))


def _transcript(d, run_id, ctx_per_turn, turns=3):
    p = Path(d) / run_id
    p.mkdir(parents=True, exist_ok=True)
    with open(p / "transcript.jsonl", "w") as f:
        for i in range(turns):
            f.write(json.dumps({"type": "assistant", "message": {
                "id": f"{run_id}-{i}",
                "usage": {"cache_read_input_tokens": ctx_per_turn * (i + 1),
                          "input_tokens": 0, "cache_creation_input_tokens": 0}}}) + "\n")


def _credit_run(run_id, n, cost, harness="kiro-acp", unit="credit", **extra):
    row = {"run_id": run_id, "label": "analyze", "model": "kiro-default",
           "role": "run_total", "n": n, "rep": 1, "gate": "pass",
           "output_tokens": 100 * n, "wall_s": 10 * n, "harness": harness,
           "cost": cost, "cost_unit": unit}
    row.update(extra)
    return row


def _credit_cal(tmp_path, out_missing=False):
    """크레딧 셀을 가진 최소 캘리브레이션 파일."""
    from kn_estimator import calibrate
    led, runs = tmp_path / "led.jsonl", tmp_path / "runs"
    rows = []
    for n, cost in ((1, 0.0294), (4, 0.2107)):
        for rep in (1, 2):
            rid = f"r{n}_{rep}"
            rows.append(dict(_credit_run(rid, n, cost),
                             rep=rep, out_missing=out_missing))
            _transcript(runs, rid, 2000 * n, turns=2 + n)
    _write_ledger(led, rows)
    out = tmp_path / "cal.json"
    pricing = REPO / "src/kn_estimator/data/pricing-kiro-credit.json"
    _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs),
                          "--pricing", str(pricing), "--out", str(out)])
    return out


def _run_argv(mod, argv):
    import sys as _s
    old = _s.argv
    _s.argv = [mod.__name__] + argv
    try:
        mod.main()
    finally:
        _s.argv = old


# ---- REQ-001 과금 모드 판별 ---------------------------------------------------

def test_req001_credit_unit(tmp_path, monkeypatch, capsys):
    from kn_estimator import kiro
    db = _db(tmp_path, _conv(rate_unit="Credit"))
    led = tmp_path / "l.jsonl"
    _run(monkeypatch, kiro, ["conv-1", "--label", "analyze", "--model", "kiro-default",
                             "--n", "1", "--gate", "pass", "--cost", "1.5", "--db", db,
                             "--runs-dir", str(tmp_path / "runs"), "--ledger", str(led)])
    row = _ledger_rows(led)[0]
    assert row["cost"] == pytest.approx(1.5) and row["cost_unit"] == "credit"
    assert "cost_usd" not in row


def test_req001_usd_unit(tmp_path, monkeypatch, capsys):
    from kn_estimator import kiro
    db = _db(tmp_path, _conv(rate_unit="Token", model_id="anthropic.claude-sonnet"))
    led = tmp_path / "l.jsonl"
    _run(monkeypatch, kiro, ["conv-1", "--label", "analyze", "--model", "sonnet",
                             "--n", "1", "--gate", "pass", "--cost", "0.42", "--db", db,
                             "--runs-dir", str(tmp_path / "runs"), "--ledger", str(led)])
    assert _ledger_rows(led)[0]["cost_unit"] == "usd"


def test_req001_unknown_unit(tmp_path, monkeypatch, capsys):
    from kn_estimator import kiro
    db = _db(tmp_path, _conv(rate_unit="Token", model_id="mystery-9"))
    led = tmp_path / "l.jsonl"
    _run(monkeypatch, kiro, ["conv-1", "--label", "analyze", "--model", "mystery-9",
                             "--n", "1", "--gate", "pass", "--cost", "1.0", "--db", db,
                             "--runs-dir", str(tmp_path / "runs"), "--ledger", str(led)])
    row = _ledger_rows(led)[0]
    assert row["cost"] == pytest.approx(1.0) and row["cost_unit"] == "unknown"


def test_req001_sessions_jsonl_requires_unit(tmp_path, monkeypatch):
    from kn_estimator import kiro
    ev = tmp_path / "e.jsonl"
    ev.write_text(json.dumps({"type": "assistant", "message": {"id": "a",
                              "usage": {"output_tokens": 5}}}) + "\n")
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, kiro, ["--sessions-jsonl", str(ev), "--label", "analyze",
                                 "--model", "kiro-default", "--n", "1", "--gate", "pass", "--cost", "1.0",
                                 "--ledger", str(tmp_path / "l.jsonl")])
    assert "cost-unit" in str(e.value)


def test_req001_help_has_no_usd_wording():
    from kn_estimator import kiro
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), pytest.raises(SystemExit):
        _run_argv(kiro, ["--help"])
    assert "USD 환산" not in buf.getvalue()


# ---- REQ-002 미지정 비용 ------------------------------------------------------

def test_req002_no_cost_field(tmp_path, monkeypatch, capsys):
    from kn_estimator import kiro
    db = _db(tmp_path, _conv())
    led = tmp_path / "l.jsonl"
    _run(monkeypatch, kiro, ["conv-1", "--label", "analyze", "--model", "kiro-default",
                             "--n", "1", "--gate", "pass", "--db", db, "--runs-dir", str(tmp_path / "runs"),
                             "--ledger", str(led)])
    row = _ledger_rows(led)[0]
    assert "cost" not in row and "cost_usd" not in row
    assert "cost" in capsys.readouterr().err


def test_req002_calibrate_empty_measured(tmp_path):
    from kn_estimator import calibrate
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    rows = []
    for n in (1, 4):
        for rep in (1, 2):
            rid = f"r{n}_{rep}"
            r = _credit_run(rid, n, 0.0)
            r.pop("cost")
            r["rep"] = rep
            rows.append(r)
            _transcript(runs, rid, 2000 * n, turns=2 + n)
    _write_ledger(led, rows)
    out = tmp_path / "c.json"
    _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs),
                          "--pricing", str(REPO / "src/kn_estimator/data/pricing-kiro-credit.json"),
                          "--out", str(out)])
    cal = json.loads(out.read_text())
    assert cal["cells"] and next(iter(cal["cells"].values()))["measured_costs"] == []


# ---- REQ-003 리더 스키마 ------------------------------------------------------

def test_req003_both_cost_keys(tmp_path):
    from kn_estimator import calibrate
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    r = _credit_run("r1", 1, 0.1)
    r["cost_usd"] = 0.5
    _write_ledger(led, [r])
    _transcript(runs, "r1", 2000)
    with pytest.raises(SystemExit) as e:
        _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs)])
    assert "r1" in str(e.value)


def test_req003_new_schema_only(tmp_path):
    out = _credit_cal(tmp_path)
    assert json.loads(out.read_text())["cells"]


def test_req003_missing_field(tmp_path):
    from kn_estimator import calibrate
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    r = _credit_run("r1", 1, 0.1)
    r.pop("output_tokens")
    _write_ledger(led, [r])
    _transcript(runs, "r1", 2000)
    with pytest.raises(SystemExit) as e:
        _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs)])
    assert "r1" in str(e.value) and "output_tokens" in str(e.value)


def test_req003_missing_wall_s(tmp_path):
    from kn_estimator import calibrate
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    r = _credit_run("r1", 1, 0.1)
    r.pop("wall_s")
    _write_ledger(led, [r])
    _transcript(runs, "r1", 2000)
    with pytest.raises(SystemExit) as e:
        _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs)])
    assert "wall_s" in str(e.value)


# ---- REQ-004 단위 혼합 --------------------------------------------------------

def test_req004_mixed_units_cell(tmp_path):
    from kn_estimator import calibrate
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    rows = [_credit_run("rc", 1, 0.1), _credit_run("ru", 4, 0.5, unit="usd")]
    _write_ledger(led, rows)
    for r in rows:
        _transcript(runs, r["run_id"], 2000)
    with pytest.raises(SystemExit) as e:
        _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs)])
    msg = str(e.value)
    assert "credit" in msg and "usd" in msg


def test_req004_pricing_unit_mismatch(tmp_path):
    from kn_estimator import calibrate
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    _write_ledger(led, [_credit_run("r1", 1, 0.1)])
    _transcript(runs, "r1", 2000)
    with pytest.raises(SystemExit) as e:     # 기본 pricing은 usd
        _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs)])
    assert "단위" in str(e.value)


# ---- REQ-005 하네스 혼합 ------------------------------------------------------

def test_req005_credit_harness_mixed_errors(tmp_path):
    from kn_estimator import calibrate
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    rows = [_credit_run("ra", 1, 0.1, harness="kiro-acp"),
            _credit_run("rb", 4, 0.5, harness="kirocrew")]
    _write_ledger(led, rows)
    for r in rows:
        _transcript(runs, r["run_id"], 2000)
    with pytest.raises(SystemExit) as e:
        _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs),
                              "--pricing", str(REPO / "src/kn_estimator/data/pricing-kiro-credit.json")])
    assert "kiro-acp" in str(e.value) and "kirocrew" in str(e.value)


def test_req005_usd_harness_mixed_warns(tmp_path, capsys):
    from kn_estimator import calibrate
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    rows = []
    for n, h in ((1, "claude-code"), (4, "kiro-cli")):
        for rep in (1, 2):
            rid = f"u{n}_{rep}"
            rows.append(dict(_credit_run(rid, n, 0.1 * n, harness=h, unit="usd"), rep=rep))
            _transcript(runs, rid, 2000 * n, turns=2 + n)
    _write_ledger(led, rows)
    out = tmp_path / "c.json"
    _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs), "--out", str(out)])
    assert "harness" in capsys.readouterr().err
    assert json.loads(out.read_text())["cells"]


# ---- REQ-006 / REQ-007 리포트·JSON -------------------------------------------

def _spring(tmp_path):
    d = tmp_path / "proj/src/main/java/com/x"
    d.mkdir(parents=True)
    (d / "AController.java").write_text(
        "package com.x;\n@RestController\npublic class AController {\n"
        '  @GetMapping("/a1")\n  public ResponseEntity<String> a1() { return null; }\n'
        '  @GetMapping("/a2")\n  public ResponseEntity<String> a2() { return null; }\n}\n')
    return str(tmp_path / "proj")


def test_req006_report_renders_credits(tmp_path, monkeypatch, capsys):
    from kn_estimator import cli
    cal = _credit_cal(tmp_path)
    root = _spring(tmp_path)
    _run(monkeypatch, cli, [root, "--label", "analyze", "--model", "kiro-default",
                            "--calibration", str(cal), "--groups"])
    out = capsys.readouterr().out
    report = (Path(root) / ".kn/kn-report.md").read_text()
    assert "cr" in out and "$" not in out
    assert "$" not in report and "USD" not in report


def test_req006_credit_caveats(tmp_path, monkeypatch, capsys):
    from kn_estimator import cli
    cal = _credit_cal(tmp_path)
    root = _spring(tmp_path)
    _run(monkeypatch, cli, [root, "--label", "analyze", "--model", "kiro-default",
                            "--calibration", str(cal)])
    report = (Path(root) / ".kn/kn-report.md").read_text()
    assert "환산하지 않는다" in report and "신뢰도" in report


def test_req006_unknown_unit_omits_money(tmp_path, monkeypatch, capsys):
    from kn_estimator import calibrate, cli
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    rows = []
    for n, cost in ((1, 0.03), (4, 0.21)):
        for rep in (1, 2):
            rid = f"x{n}_{rep}"
            rows.append(dict(_credit_run(rid, n, cost, unit="unknown"), rep=rep))
            _transcript(runs, rid, 2000 * n, turns=2 + n)
    _write_ledger(led, rows)
    cal = tmp_path / "cal.json"
    _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs),
                          "--pricing", str(REPO / "src/kn_estimator/data/pricing-kiro-credit.json"),
                          "--out", str(cal)])
    root = _spring(tmp_path)
    _run(monkeypatch, cli, [root, "--label", "analyze", "--model", "kiro-default",
                            "--calibration", str(cal)])
    report = (Path(root) / ".kn/kn-report.md").read_text()
    assert "과금 단위를 판정하지 못했다" in report
    total_line = next(l for l in report.splitlines() if l.startswith("- 예상 총비용:"))
    assert "—" in total_line and "$" not in total_line and " cr" not in total_line


def test_req007_plan_json_credit_keys(tmp_path, monkeypatch, capsys):
    from kn_estimator import cli
    cal = _credit_cal(tmp_path)
    root = _spring(tmp_path)
    _run(monkeypatch, cli, [root, "--label", "analyze", "--model", "kiro-default",
                            "--calibration", str(cal)])
    plan = json.loads((Path(root) / ".kn/kn-plan.json").read_text())
    assert plan["cost_unit"] == "credit"
    assert "total_cost" in plan and "total_cost_usd" not in plan
    assert all("est_cost" in c and "est_cost_usd" not in c for c in plan["chunks"])


def test_req007_usd_golden_unchanged(monkeypatch, capsys):
    from kn_estimator import cli
    if not SUT.exists():
        pytest.skip(f"SUT 없음 ({SUT}) — KN_SUT로 지정 가능")
    _run(monkeypatch, cli, [str(SUT), "--label", "template", "--model", "sonnet"])
    assert "N=18 chunks=3 k_avg=6.0 est=$21.18" in capsys.readouterr().out
    digest = hashlib.sha256((SUT / ".kn/kn-plan.json").read_bytes()).hexdigest()
    assert digest.startswith("9bb69fd2c8257055"), digest
    plan = json.loads((SUT / ".kn/kn-plan.json").read_text())
    assert "total_cost_usd" in plan and "cost_unit" not in plan


# ---- REQ-008~010 ACP 러너 -----------------------------------------------------

def _prompts(tmp_path, n=3):
    p = tmp_path / "prompts.txt"
    p.write_text("".join(f"turn {i}\n" for i in range(1, n + 1)))
    return str(p)


def _acp_argv(tmp_path, extra=()):
    return ["--prompts", _prompts(tmp_path), "--label", "analyze", "--n", "3",
            "--model", "kiro-default", "--runs-dir", str(tmp_path / "runs"),
            "--ledger", str(tmp_path / "l.jsonl"), "--yes"] + list(extra)


def test_req008_acp_three_turns(tmp_path, monkeypatch, capsys):
    from kn_estimator import acp
    _stub_env(monkeypatch, tmp_path, "normal")
    _run(monkeypatch, acp, _acp_argv(tmp_path))
    row = _ledger_rows(tmp_path / "l.jsonl")[0]
    assert row["cost_unit"] == "credit" and row["harness"] == "kiro-acp"
    assert row["cost"] == pytest.approx(0.05 + 0.10 + 0.15, rel=1e-6)
    run_dir = next((tmp_path / "runs").iterdir())
    assert len((run_dir / "transcript.jsonl").read_text().strip().splitlines()) == 3
    turns = json.loads((run_dir / "turns.json").read_text())
    assert len(turns) == 3 and all(
        {"credits", "ctx_tokens", "out_tokens", "wall_ms"} <= set(t) for t in turns)


def test_req008_last_frame_wins(tmp_path, monkeypatch, capsys):
    from kn_estimator import acp
    _stub_env(monkeypatch, tmp_path, "multi_frame")
    _run(monkeypatch, acp, _acp_argv(tmp_path))
    turns = json.loads(next((tmp_path / "runs").iterdir()).joinpath("turns.json").read_text())
    assert turns[0]["credits"] == pytest.approx(0.05)


def test_req009_no_metering_exits(tmp_path, monkeypatch, capsys):
    from kn_estimator import acp
    _stub_env(monkeypatch, tmp_path, "no_metering")
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, acp, _acp_argv(tmp_path, ["--grace", "0.3"]))
    assert "metering" in str(e.value)
    assert not (tmp_path / "l.jsonl").exists()


def test_req009_late_metering_recovers(tmp_path, monkeypatch, capsys):
    from kn_estimator import acp
    _stub_env(monkeypatch, tmp_path, "late_metering")
    monkeypatch.setenv("KN_STUB_LATE_S", "0.5")
    _run(monkeypatch, acp, _acp_argv(tmp_path, ["--grace", "0.3"]))
    assert _ledger_rows(tmp_path / "l.jsonl")[0]["cost"] > 0


def test_req010_noninteractive_requires_yes(tmp_path, monkeypatch):
    from kn_estimator import acp
    _stub_env(monkeypatch, tmp_path, "normal")
    argv = [a for a in _acp_argv(tmp_path) if a != "--yes"]
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, acp, argv)
    assert "--yes" in str(e.value)


def test_req010_timeout(tmp_path, monkeypatch):
    from kn_estimator import acp
    _stub_env(monkeypatch, tmp_path, "hang")
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, acp, _acp_argv(tmp_path, ["--timeout", "2"]))
    assert "타임아웃" in str(e.value) or "timeout" in str(e.value).lower()


def test_req010_early_exit(tmp_path, monkeypatch):
    from kn_estimator import acp
    _stub_env(monkeypatch, tmp_path, "crash")
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, acp, _acp_argv(tmp_path))
    assert "simulated" in str(e.value) or "종료" in str(e.value)


def test_req010_request_cap(tmp_path, monkeypatch):
    from kn_estimator import acp
    _stub_env(monkeypatch, tmp_path, "request_flood")
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, acp, _acp_argv(tmp_path, ["--timeout", "30"]))
    assert "요청" in str(e.value)


def test_req010_existing_run_preserved(tmp_path, monkeypatch):
    from kn_estimator import acp
    _stub_env(monkeypatch, tmp_path, "normal")
    argv = _acp_argv(tmp_path, ["--run-id", "fixed"])
    d = tmp_path / "runs/fixed"
    d.mkdir(parents=True)
    (d / "transcript.jsonl").write_text("SENTINEL\n")
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, acp, argv)
    assert "--force" in str(e.value)
    assert (d / "transcript.jsonl").read_text() == "SENTINEL\n"


def test_req010_sigterm_cleanup(tmp_path, monkeypatch):
    """SIGTERM을 받으면 하위 kiro-cli acp를 남기지 않고 비정상 종료한다."""
    import signal as _sig
    import subprocess as _sp
    launcher = tmp_path / "kiro-cli-stub"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{STUB}" "$@"\n')
    launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    script = tmp_path / "runner.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(REPO / 'src')!r})\n"
        "from kn_estimator import acp\n"
        f"sys.argv = ['kn-kiro-acp'] + {_acp_argv(tmp_path, ['--timeout', '60'])!r}\n"
        "acp.main()\n")
    pidfile = tmp_path / "stub.pid"
    env = dict(os.environ, KIRO_CLI_BIN=str(launcher), KN_STUB_MODE="hang",
               KN_STUB_PIDFILE=str(pidfile))
    proc = _sp.Popen([sys.executable, str(script)], env=env,
                     stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
    import time as _t
    for _ in range(100):                       # 스텁이 PID를 남길 때까지
        if pidfile.exists():
            break
        _t.sleep(0.1)
    assert pidfile.exists(), "스텁이 기동되지 않았다"
    child = int(pidfile.read_text())
    proc.send_signal(_sig.SIGTERM)
    rc = proc.wait(timeout=20)
    assert rc != 0, rc
    # 그 자식이 실제로 죽었는지를 PID로 확인한다 — pgrep 문자열 비교는 PID만
    # 출력해 항상 참이 되어 무의미했다(2026-08-10 코드 리뷰).
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        _t.sleep(0.1)
    else:
        os.kill(child, _sig.SIGKILL)           # 테스트가 좀비를 남기지 않게 정리
        raise AssertionError(f"하위 kiro-cli 프로세스 {child}가 살아남았다")


def test_req010_force_overwrites(tmp_path, monkeypatch, capsys):
    """--force는 실제로 덮어써야 한다 — 극성이 뒤집히면 --force가 --force를 요구한다."""
    from kn_estimator import acp
    _stub_env(monkeypatch, tmp_path, "normal")
    d = tmp_path / "runs/fixed"
    d.mkdir(parents=True)
    (d / "transcript.jsonl").write_text("STALE\n")
    _run(monkeypatch, acp, _acp_argv(tmp_path, ["--run-id", "fixed", "--force"]))
    assert "STALE" not in (d / "transcript.jsonl").read_text()
    assert _ledger_rows(tmp_path / "l.jsonl")[0]["cost"] > 0


# ---- REQ-011 kirocrew --------------------------------------------------------

def _crew(dirpath, slot, credits, date="2026-08-10", extra_lines=()):
    d = Path(dirpath) / "usage/tokens"
    d.mkdir(parents=True, exist_ok=True)
    lines = []
    for i, c in enumerate(credits):
        lines.append(json.dumps({
            "_type": "tokens", "ts": f"{date}T10:0{i}:00+09:00", "slot": slot,
            "provider": "acp", "credits": c, "context_used": 2000 * (i + 1),
            "context_window": 200000, "duration_ms": 1000, "phase": "per_turn"}))
    lines.extend(extra_lines)
    (d / f"{date}.jsonl").write_text("\n".join(lines) + "\n")
    return str(dirpath)


def test_req011_kirocrew_slot(tmp_path, monkeypatch, capsys):
    from kn_estimator import kiro
    crew = _crew(tmp_path / "crew", "s1", [0.1, 0.2, 0.3])
    led = tmp_path / "l.jsonl"
    _run(monkeypatch, kiro, ["--kirocrew-slot", "s1", "--kirocrew-dir", crew,
                             "--label", "analyze", "--model", "kiro-default", "--n", "3", "--gate", "pass",
                             "--runs-dir", str(tmp_path / "runs"), "--ledger", str(led)])
    row = _ledger_rows(led)[0]
    assert row["cost"] == pytest.approx(0.6) and row["harness"] == "kirocrew"
    assert row["out_missing"] is True and row["output_tokens"] == 0


def test_req011_unknown_slot(tmp_path, monkeypatch):
    from kn_estimator import kiro
    crew = _crew(tmp_path / "crew", "s1", [0.1])
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, kiro, ["--kirocrew-slot", "nope", "--kirocrew-dir", crew,
                                 "--label", "a", "--model", "m", "--n", "1", "--gate", "pass",
                                 "--ledger", str(tmp_path / "l.jsonl")])
    assert "s1" in str(e.value)


def test_req011_multi_date_warns(tmp_path, monkeypatch, capsys):
    from kn_estimator import kiro
    crew = tmp_path / "crew"
    _crew(crew, "s1", [0.1, 0.2], date="2026-08-09")
    _crew(crew, "s1", [0.3], date="2026-08-10")
    _run(monkeypatch, kiro, ["--kirocrew-slot", "s1", "--kirocrew-dir", str(crew),
                             "--label", "a", "--model", "m", "--n", "3", "--gate", "pass",
                             "--runs-dir", str(tmp_path / "runs"),
                             "--ledger", str(tmp_path / "l.jsonl")])
    assert "날짜" in capsys.readouterr().err


def test_req011_broken_lines_reported(tmp_path, monkeypatch, capsys):
    from kn_estimator import kiro
    crew = _crew(tmp_path / "crew", "s1", [0.1, 0.2], extra_lines=["{broken", ""])
    _run(monkeypatch, kiro, ["--kirocrew-slot", "s1", "--kirocrew-dir", crew,
                             "--label", "a", "--model", "m", "--n", "2", "--gate", "pass",
                             "--runs-dir", str(tmp_path / "runs"),
                             "--ledger", str(tmp_path / "l.jsonl")])
    err = capsys.readouterr().err
    assert "1" in err and ("건너" in err or "스킵" in err)


def test_req011_transcript_calibrates(tmp_path, monkeypatch, capsys):
    from kn_estimator import calibrate, kiro
    crew = _crew(tmp_path / "crew", "s1", [0.1, 0.2, 0.3])
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    for n, rep in ((1, 1), (1, 2), (3, 1), (3, 2)):
        _run(monkeypatch, kiro, ["--kirocrew-slot", "s1", "--kirocrew-dir", crew,
                                 "--label", "analyze", "--model", "kiro-default",
                                 "--n", str(n), "--rep", str(rep), "--gate", "pass",
                                 "--run-id", f"k{n}_{rep}",
                                 "--runs-dir", str(runs), "--ledger", str(led)])
    out = tmp_path / "c.json"
    _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs),
                          "--pricing", str(REPO / "src/kn_estimator/data/pricing-kiro-credit.json"),
                          "--out", str(out)])
    cal = json.loads(out.read_text())
    assert cal["cells"] and next(iter(cal["cells"].values()))["out_missing"] is True


# ---- REQ-012 과소추정 고지 ----------------------------------------------------

def test_req012_out_missing_caveat(tmp_path, monkeypatch, capsys):
    from kn_estimator import cli
    cal = _credit_cal(tmp_path, out_missing=True)
    root = _spring(tmp_path)
    _run(monkeypatch, cli, [root, "--label", "analyze", "--model", "kiro-default",
                            "--calibration", str(cal)])
    out = capsys.readouterr().out
    report = (Path(root) / ".kn/kn-report.md").read_text()
    assert "과소추정" in out and "과소추정" in report


# ---- REQ-013 / REQ-014 가격표 -------------------------------------------------

def test_req013_bundled_pricing_arithmetic():
    p = json.loads((REPO / "src/kn_estimator/data/pricing-kiro-credit.json").read_text())
    m = p["kiro-default"]
    # NOSONAR S1244 — pytest.approx 관용구다(부동소수 동등 비교가 아님). Sonar가
    # 이 패턴을 인식하지 못해 오탐으로 올린다.
    assert m["input"] * m["cache_read_mult"] / 1e6 == pytest.approx(1.55e-05)  # NOSONAR
    assert m["output"] / 1e6 == pytest.approx(9.0e-05)  # NOSONAR
    assert p["unit"] == "credit" and m["cache_write_mult"] == pytest.approx(0.0)
    assert "confidence" in p and "source" in p


def test_req013_mult_fallback_and_override():
    from kn_estimator import model
    cal = {"pricing": {"unit": "usd", "cache_read_mult": 0.1, "cache_write_mult": 2.0,
                       "m1": {"input": 10.0, "output": 20.0},
                       "m2": {"input": 10.0, "output": 20.0, "cache_read_mult": 1.0}},
           "cells": {"l/m1": _cell(), "l/m2": _cell()}, "alpha_default": 0.5}
    a = model.simulate_chunk(cal, "l", "m1", [1.0])["cost_usd"]
    b = model.simulate_chunk(cal, "l", "m2", [1.0])["cost_usd"]
    assert b > a


def _cell():
    return {"S0": 1000, "delta_env": 500, "delta_ep": 200, "tau_env": 2, "tau_ep": 1,
            "out_env": 100, "out_ep": 50, "latency_s_per_turn": 5,
            "measured_costs": [], "n_runs": 2}


def test_req013_pricing_overrides_calibration(tmp_path, monkeypatch, capsys):
    from kn_estimator import cli
    cal = _credit_cal(tmp_path)
    root = _spring(tmp_path)
    _run(monkeypatch, cli, [root, "--label", "analyze", "--model", "kiro-default",
                            "--calibration", str(cal), "--pricing", "kiro-credit"])
    assert "pricing" in (Path(root) / ".kn/kn-report.md").read_text()


def test_req013_calibrate_pricing_unit(tmp_path):
    cal = json.loads(_credit_cal(tmp_path).read_text())
    assert cal["pricing"]["unit"] == "credit"


def test_req013_calibrate_unit_mismatch(tmp_path):
    from kn_estimator import calibrate
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    _write_ledger(led, [_credit_run("r1", 1, 0.1)])
    _transcript(runs, "r1", 2000)
    usd = tmp_path / "usd.json"
    usd.write_text(json.dumps({"unit": "usd", "cache_read_mult": 0.1,
                               "cache_write_mult": 2.0,
                               "sonnet": {"input": 3.0, "output": 15.0}}))
    with pytest.raises(SystemExit) as e:
        _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs),
                              "--pricing", str(usd)])
    assert "단위" in str(e.value)


def test_req014_free_model_name(tmp_path, monkeypatch, capsys):
    from kn_estimator import cli, plan
    cal_path = _credit_cal(tmp_path)
    assert plan.model_w_hard("kiro-default", json.loads(cal_path.read_text())) == 180_000
    root = _spring(tmp_path)
    _run(monkeypatch, cli, [root, "--label", "analyze", "--model", "kiro-default",
                            "--calibration", str(cal_path)])
    plan_json = json.loads((Path(root) / ".kn/kn-plan.json").read_text())
    assert plan_json["w_hard"] == 180_000


def test_req014_unknown_model_lists_keys(tmp_path, monkeypatch, capsys):
    from kn_estimator import cli
    cal = _credit_cal(tmp_path)
    root = _spring(tmp_path)
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, cli, [root, "--label", "analyze", "--model", "nope",
                                "--calibration", str(cal)])
    assert "kiro-default" in str(e.value)


def test_req014_missing_context_window_exits():
    from kn_estimator import plan
    cal = {"pricing": {"unit": "credit", "zz": {"input": 1.0, "output": 2.0}}}
    with pytest.raises(SystemExit):
        plan.model_w_hard("zz", cal)


# ---- REQ-015 --check-pricing --------------------------------------------------

def _turns_file(runs, run_id, q_in, n=8):
    d = Path(runs) / run_id
    d.mkdir(parents=True, exist_ok=True)
    rows = [{"turn": i + 1, "credits": q_in * 3000 * (i + 1), "ctx_tokens": 3000 * (i + 1),
             "out_tokens": 10, "wall_ms": 1000} for i in range(n)]
    (d / "turns.json").write_text(json.dumps(rows))


def test_req015_check_pricing_reports(tmp_path, capsys):
    from kn_estimator import calibrate
    runs = tmp_path / "runs"
    _turns_file(runs, "r1", 1.55e-05)
    before = sorted(x.name for x in (runs / "r1").iterdir())
    _run_argv(calibrate, ["--check-pricing", str(runs)])
    out = capsys.readouterr().out
    assert "1.55" in out
    assert "R²" in out
    # 진단 전용 — 산출물을 만들거나 바꾸지 않는다
    assert sorted(x.name for x in (runs / "r1").iterdir()) == before


def test_req015_check_pricing_warns_on_deviation(tmp_path, capsys):
    from kn_estimator import calibrate
    runs = tmp_path / "runs"
    _turns_file(runs, "r1", 1.55e-05 * 1.3)
    _run_argv(calibrate, ["--check-pricing", str(runs)])
    assert "경고" in capsys.readouterr().out


def test_req015_small_sample_skipped(tmp_path, capsys):
    from kn_estimator import calibrate
    runs = tmp_path / "runs"
    _turns_file(runs, "r1", 1.55e-05, n=3)
    _run_argv(calibrate, ["--check-pricing", str(runs)])
    assert "표본" in capsys.readouterr().out


def test_req015_missing_turns_reported(tmp_path, capsys):
    from kn_estimator import calibrate
    runs = tmp_path / "runs"
    _turns_file(runs, "r1", 1.55e-05)
    (runs / "r2").mkdir(parents=True)
    _run_argv(calibrate, ["--check-pricing", str(runs)])
    assert "run 디렉터리 1건 건너뜀" in capsys.readouterr().out


# ---- REQ-016 / REQ-017 --------------------------------------------------------

def test_req016_docs_synced():
    cal_doc = (REPO / "docs/CALIBRATION.md").read_text()
    assert "kn-kiro-acp" in cal_doc and "하네스" in cal_doc and "스모크" in cal_doc
    concepts = (REPO / "docs/CONCEPTS.md").read_text()
    assert "과금 단위" in concepts
    for readme in ("README.md", "README.en.md"):
        text = (REPO / readme).read_text()
        assert "FINDINGS.md" in text and "--pricing" in text
    assert "kn-kiro-acp" in (REPO / "HANDOFF.md").read_text()


def test_req017_credit_precision(tmp_path):
    cal = json.loads(_credit_cal(tmp_path).read_text())
    # measured_costs는 셀의 최대 N 지점 run에서 취한다 — 4자리가 보존돼야
    # usd 반올림(0.21)으로 뭉개지지 않는다.
    costs = next(iter(cal["cells"].values()))["measured_costs"]
    assert all(abs(c - 0.2107) < 1e-9 for c in costs), costs


def test_req017_usd_precision_unchanged(tmp_path, capsys):
    from kn_estimator import calibrate
    led, runs = tmp_path / "l.jsonl", tmp_path / "runs"
    rows = []
    for n in (1, 4):
        for rep in (1, 2):
            rid = f"u{n}_{rep}"
            rows.append(dict(_credit_run(rid, n, 1.239, unit="usd",
                                         harness="claude-code"), rep=rep))
            _transcript(runs, rid, 2000 * n, turns=2 + n)
    _write_ledger(led, rows)
    out = tmp_path / "c.json"
    _run_argv(calibrate, ["--ledger", str(led), "--runs", str(runs), "--out", str(out)])
    costs = next(iter(json.loads(out.read_text())["cells"].values()))["measured_costs"]
    assert all(round(c, 2) == c for c in costs)


def test_sources_parse_under_min_python():
    """선언된 최소 파이썬(3.9) 문법으로 전 소스가 파싱돼야 한다.

    CI는 3.12만 돌려서 PEP 701(f-string 내 같은 따옴표 중첩) 같은 신문법이
    조용히 들어올 수 있다 — 실제로 한 번 들어왔다(2026-08-10 코드 리뷰).
    """
    import ast
    bad = []
    for f in sorted((REPO / "src/kn_estimator").rglob("*.py")):
        try:
            ast.parse(f.read_text(encoding="utf-8"), feature_version=(3, 9))
        except SyntaxError as e:
            bad.append(f"{f.name}:{e.lineno} {e.msg}")
    assert not bad, bad
