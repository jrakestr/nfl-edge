"""The week's phases as one registry: Ingest → Salaries → Sim → Lines → Props → DFS → Grade.

Each phase is a list of existing `nfl-edge` commands. `run_phase` runs them in order and writes
one ops.workflow_runs row (running, then success or failed). The /workflow page and the GitHub
Actions jobs both go through here; ops/week-rebuild.sh did the same by hand.

Rules carried over from week-rebuild.sh: no salary file means stop with the file name expected;
a sim that fails or comes back short never stays the newest run (drop_incomplete); a soft step
(odds pull, FantasyPros) logs and the phase continues. Not carried over: the Sunday 08:50 cutoff.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from . import rebuild
from .config import DATA_DIR
from .ingest import dk_salaries as dk

PHASES = ("ingest", "salaries", "sim", "lines", "props", "dfs", "grade")


class PhaseFailed(RuntimeError):
    """A phase stopped. The message is the plain-language reason shown on /workflow."""


class StepFailed(RuntimeError):
    def __init__(self, args: list[str], output: str):
        self.args_ = list(args)
        self.output = output
        super().__init__(output)


@dataclass(frozen=True)
class Context:
    season: int
    week: int
    slate: str | None = None
    draws: int | None = None
    field_size: int | None = None
    iterations: int | None = None
    full_field: bool = False
    odds_refreshed: bool = False

    def sw(self) -> list[str]:
        return ["--season", str(self.season), "--week", str(self.week)]

    def settings(self) -> dict:
        return {"draws": self.draws, "field_size": self.field_size,
                "iterations": self.iterations, "full_field": self.full_field}


Runner = Callable[[list[str]], str]


@dataclass(frozen=True)
class Step:
    args: tuple[str, ...] = ()
    soft: bool = False
    fn: Callable[[Context, Runner], str | None] | None = field(default=None, compare=False)


def _step(*args: str, soft: bool = False) -> Step:
    return Step(args=tuple(args), soft=soft)


# --- plans --------------------------------------------------------------------------------


def week_slates(season: int, week: int) -> list[str]:
    return [slate for slate, _, _ in dk.week_dk_csvs(season, week)]


def status_authority(season: int, week: int) -> str | None:
    """`full` when present, else the salary file with the most rows (the widest slate)."""
    files = dk.week_dk_csvs(season, week)
    if not files:
        return None
    names = [s for s, _, _ in files]
    if "full" in names:
        return "full"

    def rows(path) -> int:
        with open(path, encoding="utf-8-sig") as f:
            return sum(1 for _ in f)

    return max(files, key=lambda f: (rows(f[1]), f[0]))[0]


def _salaries(ctx: Context) -> list[Step]:
    slates = week_slates(ctx.season, ctx.week)
    if not slates:
        raise PhaseFailed(
            f"no DK salary files for {ctx.season} week {ctx.week}; "
            f"`nfl-edge dk-fetch --week {ctx.week}` found none in the DK lobby"
        )
    steps = [_step("dk-salaries", *ctx.sw(), "--slate", s, "--salaries-only") for s in slates]
    steps.append(_step("dk-salaries", *ctx.sw(), "--merge-status",
                       "--status-from", status_authority(ctx.season, ctx.week) or slates[0]))
    overrides = DATA_DIR / "overrides" / f"{ctx.season}_wk{ctx.week:02d}.csv"
    if overrides.exists():
        steps.append(_step("overrides", *ctx.sw(), "--file", str(overrides)))
    steps.append(_step("ingest", "fantasypros-status", *ctx.sw(), soft=True))
    return steps


def _sim_step(ctx: Context, run: Runner, note: str = "workflow") -> str:
    """Sim, then require every game with player draws; otherwise drop what this run left."""
    started = datetime.now(UTC)
    args = ["sim", *ctx.sw()]
    draws = ctx.draws if ctx.draws is not None else (20_000 if note != "workflow" else None)
    if draws:
        args += ["--draws", str(draws)]
    args += ["--note", note]
    try:
        run(args)
        newest = rebuild.newest_run(ctx.season, ctx.week)
        expected = rebuild.slate_games(ctx.season, ctx.week)
        if newest is None:
            raise PhaseFailed(f"sim wrote no run for {ctx.season} week {ctx.week}")
        run_id, n_games, n_players = newest
        if n_games != expected or n_players != expected:
            raise PhaseFailed(
                f"sim covered {min(n_games, n_players)} of {expected} games "
                f"(games {n_games}, games with player draws {n_players}); the run was removed"
            )
    except StepFailed as e:
        if "already running" in e.output:
            raise PhaseFailed(f"another sim for week {ctx.week} is running; try again after it")
        rebuild.drop_incomplete(ctx.season, ctx.week, started)
        raise
    except PhaseFailed:
        rebuild.drop_incomplete(ctx.season, ctx.week, started)
        raise
    return run_id


def _props(ctx: Context) -> list[Step]:
    args = ["props", *ctx.sw()]
    f = DATA_DIR / "props" / f"props_{ctx.season}_wk{ctx.week:02d}.csv"
    if f.exists():
        args += ["--file", str(f)]
    return [_step(*args)]


def _freshness_gate(ctx: Context, run: Runner) -> None:
    """Block lines and DFS when a gated input is stale.

    The real CLI runner is the only one that reads the database. Tests and the
    orchestrator pass another callable; the orchestrator applies the same gate
    itself before it asks for these phases.
    """
    if run is not run_cli:
        return
    from .agents.freshness import enforce

    blocked = [f for f in enforce(ctx.season, ctx.week) if f.action == "blocked"]
    if not blocked:
        return
    parts = []
    for flag in blocked:
        if flag.age_min is None:
            parts.append(f"{flag.kind} missing (limit {flag.threshold_min:.0f}m)")
        else:
            parts.append(f"{flag.kind} {flag.age_min:.0f}m > {flag.threshold_min:.0f}m")
    raise PhaseFailed("stale inputs: " + ", ".join(parts))


def _dfs(ctx: Context) -> list[Step]:
    if not ctx.slate:
        raise PhaseFailed("DFS runs one salary file; pick its slate")
    args = ["dfs", *ctx.sw(), "--site", "dk", "--slate", ctx.slate]
    if ctx.iterations:
        args += ["--iterations", str(ctx.iterations)]
    if ctx.field_size:
        args += ["--field-size", str(ctx.field_size)]
    if ctx.full_field:
        args.append("--full-field")
    # Load this slate's salary rows first (idempotent), so a file uploaded on /workflow can go
    # straight to DFS without a Salaries run in between.
    load = _step("dk-salaries", *ctx.sw(), "--slate", ctx.slate, "--salaries-only")
    return [load, _step(*args)]


def plan(phase: str, ctx: Context) -> list[Step]:
    if phase == "ingest":
        return [_step("ingest", *ctx.sw())]
    if phase == "salaries":
        return _salaries(ctx)
    if phase == "sim":
        return [Step(fn=_sim_step)]
    if phase == "lines":
        if ctx.odds_refreshed:
            return [Step(fn=_freshness_gate), _step("lines", *ctx.sw())]
        return [_step("ingest", "odds-api", "--markets", "h2h,spreads,totals", "--regions", "us",
                      soft=True),
                Step(fn=_freshness_gate),
                _step("lines", *ctx.sw())]
    if phase == "props":
        return _props(ctx)
    if phase == "dfs":
        return [Step(fn=_freshness_gate), *_dfs(ctx)]
    if phase == "refresh":
        return _refresh(ctx)
    if phase == "week-sync":
        return [Step(fn=_week_sync)]
    if phase == "grade":
        return [_step("ingest", *ctx.sw()),
                _step("benchmark", "nflgamesim", *ctx.sw(), "--refresh-actuals", soft=True),
                _step("missing-finals", *ctx.sw()),
                _step("grade", *ctx.sw())]
    raise PhaseFailed(
        f"unknown phase {phase!r}; choose from {', '.join(PHASES)}, refresh, week-sync")


def board_week(season: int) -> int | None:
    """The week being played, else the lowest REG week with a game still to play."""
    from .db import read_sql

    week = rebuild.current_week(season)
    if week is not None:
        return week
    df = read_sql(
        "select min(week)::int as w from raw.schedules "
        "where season = %s and game_type = 'REG' and result is null",
        (season,),
    )
    return None if df.is_empty() or df[0, "w"] is None else int(df[0, "w"])


def _each_week(cmd: str, then: Callable[[int], list[list[str]]]) -> Callable:
    """A soft step over the weeks printed by `nfl-edge <cmd> --season S` (one per line)."""

    def fn(ctx: Context, run: Runner) -> None:
        try:
            weeks = [int(w) for w in run([cmd, "--season", str(ctx.season)]).split()
                     if w.strip().isdigit()]
        except StepFailed as e:
            print(f"(soft) {cmd}: {_last_line(e.output)}", flush=True)
            return
        for week in weeks:
            for args in then(week):
                try:
                    run(args)
                except StepFailed as e:
                    print(f"(soft) {' '.join(args)}: {_last_line(e.output)}", flush=True)
                    break
        return

    return fn


def _fetch_and_load_salaries(ctx: Context, run: Runner) -> None:
    """dk-fetch, then load every file it left so the web sees the week's slates."""
    run(["dk-fetch", *ctx.sw()])
    slates = week_slates(ctx.season, ctx.week)
    for s in slates:
        run(["dk-salaries", *ctx.sw(), "--slate", s, "--salaries-only"])
    if slates:
        run(["dk-salaries", *ctx.sw(), "--merge-status",
             "--status-from", status_authority(ctx.season, ctx.week) or slates[0]])


def _refresh(ctx: Context) -> list[Step]:
    """Lines and scores, injuries, DK salary files, full LOC pull, grade, then the change check.

    The LOC step is the full `ingest espn-league` (standings, scores, rosters, transactions),
    which also appends a status snapshot. `--snapshot-only` does not move standings.
    """
    sw = ctx.sw()
    season = ["--season", str(ctx.season)]
    return [
        _step("ingest", "odds-api", "--markets", "h2h,spreads,totals", "--regions", "us",
              soft=True),
        _step("ingest", *season, "--lines-only", soft=True),
        _step("ingest", "depth-charts", *season, soft=True),
        Step(fn=_each_week("stale-weeks", lambda w: [["lines", *season, "--week", str(w)]])),
        Step(fn=_fetch_and_load_salaries, soft=True),
        _step("ingest", "fantasypros-status", *sw, soft=True),
        _step("ingest", "espn-league", *season, soft=True),
        _step("ingest", "live", *sw, soft=True),
        _step("actuals", *sw, soft=True),
        Step(fn=_each_week("ungraded-completed", lambda w: [
            ["missing-finals", *season, "--week", str(w)],
            ["grade", *season, "--week", str(w)],
        ])),
        _step("change-check", *sw),
    ]


def _soft(run: Runner, args: list[str]) -> bool:
    try:
        run(args)
        return True
    except StepFailed as e:
        print(f"(soft) {' '.join(args)}: {_last_line(e.output)}", flush=True)
        return False


def _limit_exceeded(text: str) -> bool:
    low = (text or "").lower()
    return "429" in low and "limit exceeded" in low


def _sync_salaries(ctx: Context, run: Runner) -> None:
    """Lobby files, else the Storage copy. Stop when neither leaves a salary file."""
    fetched = _soft(run, ["dk-fetch", *ctx.sw()])
    pulled = fetched or _soft(run, ["storage", "pull-salaries", *ctx.sw()])
    if not pulled:
        raise PhaseFailed(
            f"no DK salary files for {ctx.season} week {ctx.week}; "
            "dk-fetch and storage pull-salaries both failed"
        )
    slates = week_slates(ctx.season, ctx.week)
    if not slates:
        raise PhaseFailed(
            f"no DK salary files for {ctx.season} week {ctx.week}; "
            f"`nfl-edge dk-fetch --week {ctx.week}` found none in the DK lobby"
        )
    for slate in slates:
        run(["dk-salaries", *ctx.sw(), "--slate", slate, "--salaries-only"])
    run(["dk-salaries", *ctx.sw(), "--merge-status",
         "--status-from", status_authority(ctx.season, ctx.week) or slates[0]])
    overrides = DATA_DIR / "overrides" / f"{ctx.season}_wk{ctx.week:02d}.csv"
    if overrides.exists():
        run(["overrides", *ctx.sw(), "--file", str(overrides)])


def _grade_finished(ctx: Context, run: Runner) -> None:
    """Grade each finished week that still has a pre-kickoff sim. Never sims those weeks."""
    try:
        text = run(["ungraded-completed", "--season", str(ctx.season)])
    except StepFailed as e:
        print(f"(soft) ungraded-completed: {_last_line(e.output)}", flush=True)
        return
    weeks = [int(w) for w in text.split() if w.strip().isdigit()]
    graded = False
    for week in weeks:
        sw = ["--season", str(ctx.season), "--week", str(week)]
        _soft(run, ["storage", "pull-draws", *sw])
        _soft(run, ["props", *sw])
        _soft(run, ["benchmark", "nflgamesim", *sw, "--refresh-actuals"])
        if _soft(run, ["grade", *sw]):
            graded = True
    if graded:
        _soft(run, ["player-bias", "--season", str(ctx.season)])


def _sync_dfs(ctx: Context, run: Runner) -> None:
    failed: list[str] = []
    for slate in week_slates(ctx.season, ctx.week):
        if not _soft(run, ["dfs", *ctx.sw(), "--site", "dk", "--slate", slate, "--lineups", "150"]):
            failed.append(slate)
    if failed:
        raise PhaseFailed("lineups failed for " + ", ".join(failed))


def _week_sync(ctx: Context, run: Runner) -> str | None:
    """Catch the previous week up, refresh this week's inputs, then sim only when it should.

    A Saturday final sets WEEK_SYNC_FORCE_SIM=1. Every other slot sims only when the change
    check says so. A BettingPros failure, or a missing injury or projection pull for this
    week, skips the sim and still prices the board on the sim already stored. News, last
    week's scoring, and a failed change check do not.
    """
    season = ["--season", str(ctx.season)]
    sw = ctx.sw()
    prev = ctx.week - 1
    ready = True
    _soft(run, ["ingest", *season, "--lines-only"])
    if prev >= 1:
        _soft(run, ["ingest", *season, "--week", str(prev)])
        _soft(run, ["actuals", *season, "--week", str(prev)])
        _soft(run, ["score-actuals", *season])
        _soft(run, ["ingest", "fantasypros-points", *season, "--start", "1", "--end", str(prev)])
        _soft(run, ["research", "build", *season, "--week", str(prev)])
        _soft(run, ["ingest", "live", *season, "--week", str(prev)])
    _grade_finished(ctx, run)
    _soft(run, ["research", "build", *sw])
    _soft(run, ["ingest", "live", *sw])
    if not _soft(run, ["ingest", *sw]):
        raise PhaseFailed(f"week {ctx.week} stats did not load; sim skipped")
    _sync_salaries(ctx, run)
    for args in (
        ["ingest", "fantasypros-status", *sw],
        ["ingest", "fantasypros-injury-reports", *sw],
        ["benchmark", "fantasypros", *sw],
        ["ingest", "fantasypros-rankings", *sw],
    ):
        ready = _soft(run, args) and ready
    _soft(run, ["ingest", "fantasypros-news", "--limit", "100"])
    _soft(run, ["ingest", "odds-api", "--markets", "h2h,spreads,totals", "--regions", "us"])
    _soft(run, ["ingest", "espn-league", *season])
    bp_ok = True
    try:
        run(["bettingpros", "--api", *sw])
    except StepFailed as e:
        bp_ok = False
        ready = False
        why = "daily prop-line limit" if _limit_exceeded(e.output) else _last_line(e.output)
        print(f"week-sync: prop lines not loaded ({why}); sim skipped", flush=True)
    checked = ""
    try:
        checked = run(["change-check", *sw])
    except StepFailed as e:
        print(f"(soft) change-check: {_last_line(e.output)}", flush=True)
    force = os.environ.get("WEEK_SYNC_FORCE_SIM") == "1"
    resim = "re-sim suggested" in checked
    if ready and (force or resim):
        run_id = _sim_step(ctx, run, note="sat-final" if force else "week-sync")
        push_err: StepFailed | None = None
        try:
            run(["storage", "push-draws", *sw])
        except StepFailed as e:
            push_err = e
            print(f"(soft) storage push-draws: {_last_line(e.output)}", flush=True)
        if not _stale_board(ctx, run):
            run(["lines", *sw])
            run(["props", *sw])
            _sync_dfs(ctx, run)
        if push_err is not None:
            raise PhaseFailed(f"draws were not uploaded: {_last_line(push_err.output)}")
        return run_id
    stale = _stale_board(ctx, run)
    if not ready:
        priced = "inputs are stale, so lines stay withheld" if stale else "board still priced on the current sim"
        print(f"week-sync: sim skipped; {priced}", flush=True)
    elif not stale:
        print("week-sync: no re-sim needed", flush=True)
    if not stale:
        run(["lines", *sw])
        if bp_ok:
            _soft(run, ["props", *sw])
    return None


def _stale_board(ctx: Context, run: Runner) -> bool:
    """True when the real CLI must not price lines or write lineups.

    Revalidates stale inputs once (the sim step can exceed game-day limits), then
    re-checks and withholds if any kind stays stale. Tests pass another runner, so
    they still record the lines call.
    """
    if run is not run_cli:
        return False
    from .agents.freshness import enforce

    blocked = [f for f in enforce(ctx.season, ctx.week) if f.action == "blocked"]
    if not blocked:
        return False
    pulls = {
        "depth_chart": ["ingest", "depth-charts", "--season", str(ctx.season)],
        "injuries": ["ingest", "fantasypros-status", *ctx.sw()],
        "odds": ["ingest", "odds-api", "--markets", "h2h,spreads,totals", "--regions", "us",
                 "--force"],
    }
    for flag in blocked:
        if flag.kind in pulls:
            _soft(run, pulls[flag.kind])
    blocked = [f for f in enforce(ctx.season, ctx.week) if f.action == "blocked"]
    if not blocked:
        return False
    parts = []
    for flag in blocked:
        if flag.age_min is None:
            parts.append(f"{flag.kind} missing (limit {flag.threshold_min:.0f}m)")
        else:
            parts.append(f"{flag.kind} {flag.age_min:.0f}m > {flag.threshold_min:.0f}m")
    print("week-sync: stale inputs; lines and lineups withheld: " + ", ".join(parts), flush=True)
    return True


def chain(start: str, slates: list[str]) -> list[tuple[str, str | None]]:
    """Phases from `start` through DFS (one per salary file). Grade only runs on its own."""
    if start not in PHASES:
        raise PhaseFailed(f"unknown phase {start!r}; choose from {', '.join(PHASES)}")
    if start == "grade":
        return [("grade", None)]
    out: list[tuple[str, str | None]] = []
    for phase in PHASES[PHASES.index(start):]:
        if phase == "grade":
            break
        if phase == "dfs":
            out += [("dfs", s) for s in slates]
        else:
            out.append((phase, None))
    return out


# --- running ------------------------------------------------------------------------------


def run_cli(args: list[str]) -> str:
    """One `nfl-edge` command in a child process; output echoed and returned."""
    print(f"$ nfl-edge {' '.join(args)}", flush=True)
    proc = subprocess.run([sys.executable, "-m", "nfl_edge", *args], capture_output=True, check=False,
                          text=True)
    out = (proc.stdout or "") + (proc.stderr or "")
    print(out, end="" if out.endswith("\n") or not out else "\n", flush=True)
    if proc.returncode != 0:
        raise StepFailed(args, out.strip() or f"nfl-edge {args[0]} exited {proc.returncode}")
    return out


def _last_line(text: str | None) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1][:500] if lines else ""


class Recorder(Protocol):
    def start(self, phase: str, ctx: Context) -> int: ...

    def finish(self, row_id: int, status: str, message: str, run_id: str | None = None) -> None:
        ...


class SqlRecorder:
    """ops.workflow_runs. GitHub run id / URL come from the Actions environment when present."""

    def start(self, phase: str, ctx: Context) -> int:
        from .db import read_sql

        gh_id = os.environ.get("GITHUB_RUN_ID")
        url = None
        if gh_id and os.environ.get("GITHUB_REPOSITORY"):
            server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
            url = f"{server}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{gh_id}"
        df = read_sql(
            "insert into ops.workflow_runs "
            "(phase, season, week, slate, settings, gh_run_id, gh_run_url, host) "
            "values (%s, %s, %s, %s, %s::jsonb, %s, %s, %s) returning id",
            (phase, ctx.season, ctx.week, ctx.slate, json.dumps(ctx.settings()),
             int(gh_id) if gh_id else None, url, "github" if gh_id else socket.gethostname()),
        )
        return int(df[0, "id"])

    def finish(self, row_id: int, status: str, message: str, run_id: str | None = None) -> None:
        from .db import execute

        execute(
            "update ops.workflow_runs set status = %s, finished_at = now(), message = %s, "
            "run_id = coalesce(%s::uuid, run_id) where id = %s",
            (status, message[:2000], run_id, row_id),
        )


def run_phase(phase: str, ctx: Context, runner: Runner | None = None,
              recorder: Recorder | None = None) -> str:
    """Run one phase, recording it. Returns the last output line; raises PhaseFailed."""
    run = runner or run_cli
    rec = recorder or SqlRecorder()
    row = rec.start(phase, ctx)
    message, run_id = "", None
    try:
        for step in plan(phase, ctx):
            try:
                if step.fn is not None:
                    run_id = step.fn(ctx, run) or run_id
                    message = f"run {run_id}" if run_id else message
                else:
                    message = _last_line(run(list(step.args))) or message
            except StepFailed as e:
                if step.soft:
                    print(f"(soft) {' '.join(step.args)}: {_last_line(e.output)}", flush=True)
                    continue
                raise PhaseFailed(_last_line(e.output) or str(e)) from e
    except Exception as e:
        reason = str(e) if isinstance(e, PhaseFailed) else f"{type(e).__name__}: {e}"
        rec.finish(row, "failed", reason, run_id)
        if isinstance(e, PhaseFailed):
            raise
        raise PhaseFailed(reason) from e
    rec.finish(row, "success", message or "done", run_id)
    return message
