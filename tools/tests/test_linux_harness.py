#!/usr/bin/env python3
"""Regression tests for the Linux harness guards, menu gate, and save/map readiness.

`tools/tests/linux/run.py` must refuse to launch over the owner's game
(real HOME, unreadable HOME) while permitting parallel test games in
either this worktree's `.amp/in` or the main checkout's `.amp/in` (derived
from the git common dir). These tests prove that through the public
`foreign_games()` result only, with every external input stubbed:

* fake main/worktree checkouts in a temp tree; `REPO` patched to the fake
  worktree and `_run_text` stubbed for `git rev-parse`, `pgrep`, and
  `ps -E`, so nothing reads the real checkout, the real host processes,
  or machine-specific paths, and the suite passes on any machine and
  whether or not the owner is playing;
* git-derivation shapes: absolute common dir (linked worktree), relative
  `.git` (main checkout, absolutized against REPO), and lookup failure
  (fails closed to the worktree root only);
* classification boundaries: strict descendants of either root permit;
  the roots themselves, the owner's HOME, missing/unreadable HOME,
  near-prefix siblings, `..` escapes, and symlinks resolving outside a
  root refuse; a symlink resolving inside a root permits;
* slot accounting: permitted test games still count in `total`;
* menu readiness: `missing_menu_panels()` over real `vgui_dump_panels
  visible` shapes (CRLF, dot indents) rejects the GameUI root alone and
  any missing, hidden, or merely similarly named control;
* save readiness: `save_probe_script()` guards every method call behind
  Squirrel's raw `in` existence test (so a not-yet-rebuilt restored
  entity prints false instead of raising "the index ... does not
  exist"), and `save_restore_ready()` requires the restored parent
  relation AND the asymmetric position in one probe, so stale pre-load
  state can never pass a linked load;
* map settle: `parse_game_times()` reads `Time()` echoes, and the settle
  threshold is game seconds (not wall seconds), so llvmpipe's slow clock
  cannot leave the intro fade in the screenshot; `settle_game_clock()`
  honours its one wall deadline across the first sample and every query
  (a transient `ConsoleTimeout` retries while the game is alive, a
  persistent timeout or stalled clock fails by that deadline, process
  death fails at once, and no other error is swallowed), proven with a
  fake clock/console driving the observable contract;
* arch selection: `parse_args()` (the parser `main()` uses) resolves
  `--arch` (default arm64) through `game_dir_for`/`game_exec_for`, and the
  generated container exec tail is executed against fake qemu/game
  executables in a temp tree, so an assignment-led `exec` line (rc 127)
  fails here instead of in the container. Each arch seeds its own tree
  with distinguishable contents, and the runtime Dockerfile carries only
  the emulation layer the base image does not already guarantee.

No VM, build, game launch, or live host probe is involved. (The live
two-root probe against a live host is kept outside this suite.)

    python3 tools/tests/test_linux_harness.py
"""
import importlib.util
import os
import shutil
import tempfile
import unittest
from unittest import mock

REPO_OF_SUITE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load_linux_run():
    path = os.path.join(REPO_OF_SUITE, "tools", "tests", "linux", "run.py")
    spec = importlib.util.spec_from_file_location("linux_run", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


linux_run = _load_linux_run()


class GuardFixture(unittest.TestCase):
    """Temp fake checkouts: <tmp>/main and <tmp>/main/.work/wt.

    `common_dir` values handed to the stubbed git call:
    * ``str(main/.git)``      absolute, linked-worktree shape;
    * ``".git"``              relative, main-checkout shape (REPO is then
                             the fake main root itself);
    * ``""``                  lookup failure.
    """

    # pid -> HOME string that `ps -E` should report (None = no HOME= at all)
    HOMES = {}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="linux-harness-guard-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.main = os.path.realpath(os.path.join(self.tmp, "main"))
        self.wt = os.path.join(self.main, ".work", "wt")
        self.main_test = os.path.join(self.main, ".amp", "in")
        self.wt_test = os.path.join(self.wt, ".amp", "in")
        self.owner_home = os.path.join(self.tmp, "owner-home")
        for path in (self.main_test, self.wt_test, self.owner_home):
            os.makedirs(path)
        self.common_dir = os.path.join(self.main, ".git")
        self.repo = self.wt

    def _fake_run_text(self, args, timeout=15):
        if args[:1] == ["git"]:
            return (self.common_dir + "\n") if self.common_dir else ""
        if args[:1] == ["pgrep"]:
            return "".join(f"{pid}\n" for pid in self.HOMES)
        if args[:1] == ["ps"]:
            pid = args[-1]
            home = self.HOMES.get(pid)
            env = f"HOME={home} " if home else ""
            return f"{env}portal2_osx -game portal2\n"
        raise AssertionError(f"unexpected stubbed command: {args!r}")

    def foreign(self, homes, *, common_dir=None, repo=None):
        """Run foreign_games() fully stubbed; return (foreign, total)."""
        if common_dir is not None:
            self.common_dir = common_dir
        self.HOMES = dict(homes)
        with mock.patch.object(linux_run, "REPO", repo or self.repo), \
                mock.patch.object(linux_run, "_run_text", self._fake_run_text):
            return linux_run.foreign_games()

    def assert_classifies(self, home, want_foreign, **kw):
        foreign, total = self.foreign({"4242": home}, **kw)
        self.assertEqual(total, ["4242"])
        self.assertEqual(foreign, ["4242"] if want_foreign else [],
                         f"HOME={home!r} kw={kw}")


class RootsDerivationTest(GuardFixture):
    def test_absolute_common_dir_permits_both_roots(self):
        self.assert_classifies(self.main_test + "/runs/a/home", False)
        self.assert_classifies(self.wt_test + "/runs/a/home", False)

    def test_relative_common_dir_absolutized_against_repo(self):
        # Main-checkout shape: REPO is the main root, git says ".git".
        self.assert_classifies(self.main_test + "/runs/a/home", False,
                               common_dir=".git", repo=self.main)
        # Relative value must not leak: a HOME under the fake main root
        # only permits because ".git" resolved against REPO.
        self.assert_classifies(self.owner_home, True,
                               common_dir=".git", repo=self.main)

    def test_lookup_failure_fails_closed_to_worktree_only(self):
        kw = {"common_dir": ""}
        self.assert_classifies(self.wt_test + "/runs/a/home", False, **kw)
        self.assert_classifies(self.main_test + "/runs/a/home", True, **kw)

    def test_dedupes_when_worktree_is_main_root(self):
        # Same root from both derivations still classifies normally.
        self.assert_classifies(self.main_test + "/runs/a/home", False,
                               repo=self.main)


class ClassificationTest(GuardFixture):
    def test_strict_descendants_permit_either_root(self):
        self.assert_classifies(self.main_test + "/x", False)
        self.assert_classifies(self.main_test + "/milestone/campaign/runs/r/home", False)
        self.assert_classifies(self.wt_test + "/x", False)

    def test_roots_themselves_refuse(self):
        self.assert_classifies(self.main_test, True)
        self.assert_classifies(self.main_test + "/", True)
        self.assert_classifies(self.wt_test, True)

    def test_owner_and_unrelated_homes_refuse(self):
        self.assert_classifies(self.owner_home, True)
        self.assert_classifies(self.owner_home + "/sub", True)
        self.assert_classifies(self.tmp, True)

    def test_missing_home_refuses(self):
        self.assert_classifies("", True)
        self.assert_classifies(None, True)

    def test_near_prefix_siblings_refuse(self):
        self.assert_classifies(self.main_test + "-evil/home", True)
        self.assert_classifies(self.main_test + "2/home", True)
        self.assert_classifies(self.wt_test + "-evil/home", True)
        self.assert_classifies(os.path.join(self.main, ".amp", "inx", "home"), True)

    def test_dotdot_escapes_refuse_inside_stays(self):
        self.assert_classifies(self.main_test + "/../..", True)
        self.assert_classifies(
            self.wt_test + "/runs/../../" + "owner-home", True)
        self.assert_classifies(
            self.main_test + "/milestone/../milestone/home", False)

    def test_symlink_escape_refuses_symlink_inside_permits(self):
        escape = os.path.join(self.wt_test, "linked-out")
        inside = os.path.join(self.wt_test, "linked-in")
        os.symlink(self.owner_home, escape)
        os.symlink(os.path.join(self.wt_test, "real"), inside)
        os.makedirs(os.path.join(self.wt_test, "real"))
        self.assert_classifies(escape, True)
        self.assert_classifies(escape + "/sub", True)
        self.assert_classifies(inside + "/runs/x/home", False)


class SlotAccountingTest(GuardFixture):
    def test_permitted_tests_count_toward_total_only(self):
        homes = {
            "1111": self.main_test + "/runs/a/home",
            "2222": self.wt_test + "/runs/b/home",
            "3333": self.owner_home,
            "4444": None,
        }
        foreign, total = self.foreign(homes)
        self.assertEqual(sorted(total), ["1111", "2222", "3333", "4444"])
        self.assertEqual(sorted(foreign), ["3333", "4444"])

    def test_no_games(self):
        foreign, total = self.foreign({})
        self.assertEqual((foreign, total), ([], []))


class MenuReadinessTest(unittest.TestCase):
    """The menu gate must require the real menu, not the GameUI root.

    Fixture shape is the engine's own `vgui_dump_panels visible` output
    (CRLF, dot indents; see probe-20261214-1321). A loading screen already
    shows "GameUI Panel" with an empty CBaseModPanel, so the root alone
    must fail; each required name must be present, visible, and matched
    whole (not as a substring of another panel's name).
    """

    COMPLETE = "\r\n".join([
        "MatSystemTopPanel (Visible)",
        ".staticPanel (Visible)",
        "..GameUI Panel (Visible)",
        "...CBaseModPanel (Visible)",
        "....MainMenu (Visible)",
        ".....BtnCoOp (Visible)",
        ".....BtnCommunity (Not Visible)",
        ".....BtnOptions (Visible)",
        ".....BtnExtras (Visible)",
        ".....BtnQuit (Visible)",
        ".....BtnPlaySolo (Visible)",
        ".....BtnEconUI (Not Visible)",
        "..Engine Debug System (Not Visible)",
    ]) + "\r\n"

    def test_complete_menu_passes(self):
        self.assertEqual(linux_run.missing_menu_panels(self.COMPLETE), [])

    def test_gameui_root_alone_fails(self):
        dump = ("..GameUI Panel (Visible)\r\n"
                "...CBaseModPanel (Visible)\r\n")
        self.assertEqual(
            linux_run.missing_menu_panels(dump),
            ["MainMenu", "BtnPlaySolo", "BtnCoOp", "BtnOptions",
             "BtnExtras", "BtnQuit"])

    def test_missing_control_fails(self):
        dump = self.COMPLETE.replace(".....BtnExtras (Visible)\r\n", "")
        self.assertEqual(linux_run.missing_menu_panels(dump), ["BtnExtras"])

    def test_hidden_control_fails(self):
        dump = self.COMPLETE.replace(".....BtnQuit (Visible)",
                                     ".....BtnQuit (Not Visible)")
        self.assertEqual(linux_run.missing_menu_panels(dump), ["BtnQuit"])

    def test_substring_control_fails(self):
        dump = self.COMPLETE.replace(".....BtnOptions (Visible)",
                                     ".....BtnOptionsX (Visible)")
        self.assertEqual(linux_run.missing_menu_panels(dump), ["BtnOptions"])


class SaveReadinessTest(unittest.TestCase):
    """Post-load probes must not call methods on unready entities.

    Evidence shapes are the real settled1 transcript lines: the first
    probe after `load` printed AN ERROR HAS OCCURED for GetMoveParent
    and GetOrigin, the retry printed both values. The guarded probe
    replaces a bare method call with a raw `in` existence test, which
    in Squirrel is SQVM::Get(..., raw=true): false for a missing
    member, no raise. The ternary short-circuits the call, so an
    unready (or missing) restored entity prints false/false and the
    harness retries without ever emitting a script error. A genuine
    script error elsewhere still trips the unchanged warning gate.
    """

    def test_probe_guards_every_method_call(self):
        probe = linux_run.save_probe_script(160, 456, 789)
        # Both checks ride on one console send (two script lines).
        self.assertEqual(probe.count("script printl("), 2)
        for method in ("GetMoveParent", "GetOrigin"):
            # Existence test present, and the only call site sits behind it.
            self.assertIn(f'"{method}" in Entities.FindByName(null,"linux_child")',
                          probe)
            self.assertEqual(probe.count(f".{method}()"), 1)
            self.assertLess(probe.index(f'"{method}" in'),
                            probe.index(f".{method}()"))
        # The asymmetric expected position is baked into the probe.
        self.assertIn("Vector(160,456,789)", probe)
        self.assertIn("linux_parent", probe)
        # Null guards survive with no method call on null.
        self.assertIn('Entities.FindByName(null,"linux_child") != null', probe)
        self.assertIn('Entities.FindByName(null,"linux_parent") != null', probe)

    def test_probe_position_is_parameterized(self):
        self.assertIn("Vector(-31,77,211)",
                      linux_run.save_probe_script(-31, 77, 211))

    def test_unready_output_never_passes_and_has_no_error_text(self):
        # What the guarded probe prints while entities are unready.
        unready = "SAVE_LINKED=false\r\nSAVE_CHILD_POSITION=false\r\n"
        self.assertFalse(linux_run.save_restore_ready(unready, "true"))
        self.assertFalse(linux_run.save_restore_ready(unready, "false"))
        self.assertNotIn("AN ERROR HAS OCCURED", unready)

    def test_both_relation_and_position_required(self):
        linked_ok = "SAVE_LINKED=true\r\nSAVE_CHILD_POSITION=true\r\n"
        unlinked_ok = "SAVE_LINKED=false\r\nSAVE_CHILD_POSITION=true\r\n"
        self.assertTrue(linux_run.save_restore_ready(linked_ok, "true"))
        self.assertTrue(linux_run.save_restore_ready(unlinked_ok, "false"))
        # Relation alone (stale pre-load answer, wrong position) fails.
        self.assertFalse(linux_run.save_restore_ready(
            "SAVE_LINKED=true\r\nSAVE_CHILD_POSITION=false\r\n", "true"))
        # Position alone with the wrong relation fails both ways.
        self.assertFalse(linux_run.save_restore_ready(
            "SAVE_LINKED=false\r\nSAVE_CHILD_POSITION=true\r\n", "true"))
        self.assertFalse(linux_run.save_restore_ready(
            "SAVE_LINKED=true\r\nSAVE_CHILD_POSITION=true\r\n", "false"))
        # Error text is never a pass.
        self.assertFalse(linux_run.save_restore_ready(
            "AN ERROR HAS OCCURED [the index 'GetOrigin' does not exist]\r\n",
            "true"))

    def test_settled_transcript_shapes_pass(self):
        # The successful retry lines from the settled1 evidence.
        self.assertTrue(linux_run.save_restore_ready(
            "SAVE_LINKED=true\r\nSAVE_CHILD_POSITION=true\r\n", "true"))
        self.assertTrue(linux_run.save_restore_ready(
            "SAVE_LINKED=false\r\nSAVE_CHILD_POSITION=true\r\n", "false"))


class MapSettleTest(unittest.TestCase):
    """The intro-fade settle is measured in game seconds, not wall seconds."""

    def test_parse_game_times_reads_echoes(self):
        out = (">>> script printl(\"LINUX_TIME=\" + Time())\r\n"
               "LINUX_TIME=4.93\r\nLINUX_END_x \r\n"
               "noise LINUX_TIME=12\r\nLINUX_TIME=12.05\r\n")
        self.assertEqual(linux_run.parse_game_times(out), [4.93, 12.0, 12.05])
        self.assertEqual(linux_run.parse_game_times("no time here"), [])

    def test_settle_threshold_is_game_seconds_past_the_fade(self):
        # Cryo hold 3s + fade 4s must clear with margin, and the gate is
        # a duration on the game clock (collector: Time() 4.93 at wall
        # T0+12s), so a wall sleep of the same number would under-wait.
        self.assertGreaterEqual(linux_run.MAP_SETTLE_GAME_SECONDS, 12.0)
        self.assertGreater(linux_run.MAP_SETTLE_TIMEOUT, 0)


class _FakeClock:
    """Monotonic clock advanced only by the settle loop's own sleeps.

    A query that times out advances the clock by the timeout it was
    handed, exactly as a real Console.query that waits out its
    budget would; a successful query is instant. Nothing sleeps.
    """

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class _FakeGameTime:
    """Scripted game_time: each entry is a Time() value, None, or an
    exception instance to raise. A ConsoleTimeout entry advances the
    fake clock by the handed timeout, like a real timed-out query.
    The last entry repeats once the script runs out."""

    def __init__(self, clock, script):
        self.clock = clock
        self.script = list(script)
        self.timeouts = []

    def __call__(self, timeout):
        self.timeouts.append(timeout)
        if len(self.script) > 1:
            item = self.script.pop(0)
        else:
            item = self.script[0]
        if isinstance(item, BaseException):
            if isinstance(item, linux_run.ConsoleTimeout):
                self.clock.now += timeout
            raise item
        return item


class SettleGameClockTest(unittest.TestCase):
    """settle_game_clock honours one wall deadline across all queries.

    The real failure (map20261214-173353-46e525): the player was up,
    Time() had reached 1.66667, then one 15s game_time query timed out
    and its AssertionError aborted the settle long before the 300s
    MAP_SETTLE_TIMEOUT. These tests drive the observable contract
    with a fake clock/console: a transient timeout retries and a
    progressing clock still settles, a persistent timeout or a
    stalled clock fails by the deadline (never succeeding without
    +required game seconds), process death fails at once, and no
    unrelated error is swallowed. Deterministic: no real sleeps.
    """

    TIMEOUT = 20      # fake wall budget for the settle
    REQUIRED = 12.0   # the real MAP_SETTLE_GAME_SECONDS gate

    def _settle(self, script, alive=lambda: True):
        clock = _FakeClock()
        game_time = _FakeGameTime(clock, script)
        advanced = linux_run.settle_game_clock(
            game_time, alive, timeout=self.TIMEOUT, required=self.REQUIRED,
            query_timeout=15, monotonic=clock.monotonic, sleep=clock.sleep)
        return advanced, clock, game_time

    def _assert_capped(self, clock, game_time):
        # No query may be handed more than the remaining budget, and
        # its own 15s per-query timeout normally caps it lower.
        for handed in game_time.timeouts:
            self.assertGreater(handed, 0)
            self.assertLessEqual(handed, 15)
            self.assertLessEqual(handed, self.TIMEOUT)
        self.assertLessEqual(clock.now, self.TIMEOUT)
        self.assertTrue(all(s <= 1 for s in clock.sleeps))

    def test_transient_timeout_then_progressing_clock_settles(self):
        # The incident shape: one sample, one timed-out query, then
        # the clock advances past +12 game seconds. Must succeed.
        timeout = linux_run.ConsoleTimeout("console timeout ['x']")
        advanced, clock, game_time = self._settle(
            [1.66667, timeout, 5.0, 13.5, 14.0])
        self.assertGreaterEqual(advanced, self.REQUIRED)
        self.assertLessEqual(clock.now, self.TIMEOUT)
        self._assert_capped(clock, game_time)

    def test_first_sample_timeout_then_progressing_clock_settles(self):
        # The deadline starts before the first sample: timing out on
        # it must retry under the same budget, not abort the settle.
        timeout = linux_run.ConsoleTimeout("console timeout ['x']")
        advanced, clock, game_time = self._settle(
            [timeout, 2.0, 8.0, 15.0])
        self.assertGreaterEqual(advanced, self.REQUIRED)
        self._assert_capped(clock, game_time)

    def test_persistent_timeout_fails_by_deadline(self):
        clock = _FakeClock()
        game_time = _FakeGameTime(
            clock, [linux_run.ConsoleTimeout("console timeout ['x']")])
        with self.assertRaises(AssertionError) as caught:
            linux_run.settle_game_clock(
                game_time, lambda: True, timeout=self.TIMEOUT,
                required=self.REQUIRED, query_timeout=15,
                monotonic=clock.monotonic, sleep=clock.sleep)
        self.assertIn("no game Time() sample", str(caught.exception))
        self.assertIn(f"{self.TIMEOUT}s wall", str(caught.exception))
        # First query gets the full 15s (capped by query_timeout);
        # the last is capped by the remaining budget, and the fake
        # wall clock never runs past the deadline.
        self.assertEqual(game_time.timeouts[0], 15)
        self.assertLess(game_time.timeouts[-1], 15)
        self.assertEqual(clock.now, self.TIMEOUT)
        self._assert_capped(clock, game_time)

    def test_stalled_clock_fails_by_deadline_without_false_success(self):
        advanced_clock = _FakeClock()
        game_time = _FakeGameTime(advanced_clock, [4.0])
        with self.assertRaises(AssertionError) as caught:
            linux_run.settle_game_clock(
                game_time, lambda: True, timeout=self.TIMEOUT,
                required=self.REQUIRED, query_timeout=15,
                monotonic=advanced_clock.monotonic, sleep=advanced_clock.sleep)
        self.assertIn("advanced only 0.00s", str(caught.exception))
        self.assertEqual(advanced_clock.now, self.TIMEOUT)

    def test_unparseable_samples_never_count_as_progress(self):
        clock = _FakeClock()
        game_time = _FakeGameTime(clock, [None])
        with self.assertRaises(AssertionError) as caught:
            linux_run.settle_game_clock(
                game_time, lambda: True, timeout=self.TIMEOUT,
                required=self.REQUIRED, query_timeout=15,
                monotonic=clock.monotonic, sleep=clock.sleep)
        self.assertIn("no game Time() sample", str(caught.exception))
        self.assertEqual(clock.now, self.TIMEOUT)

    def test_process_death_fails_immediately(self):
        clock = _FakeClock()
        game_time = _FakeGameTime(clock, [1.0, 3.0])
        checks = {"n": 0}

        def alive():
            checks["n"] += 1
            return checks["n"] <= 2  # dies on the third poll

        with self.assertRaises(AssertionError) as caught:
            linux_run.settle_game_clock(
                game_time, alive, timeout=self.TIMEOUT,
                required=self.REQUIRED, query_timeout=15,
                monotonic=clock.monotonic, sleep=clock.sleep)
        self.assertIn("game exited during map settle", str(caught.exception))
        self.assertLess(clock.now, self.TIMEOUT)
        self.assertLess(len(game_time.timeouts), 10)

    def test_death_during_timed_out_query_fails_not_retries_forever(self):
        # A timeout must not mask process death: once the game is
        # gone the next poll fails instead of burning the budget.
        clock = _FakeClock()
        game_time = _FakeGameTime(clock, [1.0,
                                          linux_run.ConsoleTimeout("slow")])
        state = {"alive": True}

        # First call returns 1.0 (sample), second raises the timeout
        # but the wrapper marks death; the loop must fail fast.
        original = game_time.__call__

        def wrapped(timeout):
            try:
                return original(timeout)
            except linux_run.ConsoleTimeout:
                state["alive"] = False
                raise

        with self.assertRaises(AssertionError) as caught:
            linux_run.settle_game_clock(
                wrapped, lambda: state["alive"], timeout=self.TIMEOUT,
                required=self.REQUIRED, query_timeout=15,
                monotonic=clock.monotonic, sleep=clock.sleep)
        self.assertIn("game exited during map settle", str(caught.exception))
        # The scripted timeout was actually consumed (second query),
        # not bypassed by dying after the first successful sample.
        self.assertEqual(len(game_time.timeouts), 2)
        self.assertLess(clock.now, self.TIMEOUT)

    def test_unrelated_error_propagates_unswallowed(self):
        # Only ConsoleTimeout retries. A bogus harness bug (or a
        # closed console) must surface, not be retried to the deadline.
        for error in (RuntimeError("harness bug"),
                      AssertionError("game closed console")):
            clock = _FakeClock()
            game_time = _FakeGameTime(clock, [error])
            with self.assertRaises(type(error)):
                linux_run.settle_game_clock(
                    game_time, lambda: True, timeout=self.TIMEOUT,
                    required=self.REQUIRED, query_timeout=15,
                    monotonic=clock.monotonic, sleep=clock.sleep)
            self.assertEqual(len(game_time.timeouts), 1)

    def test_console_timeout_is_not_an_assertion_error(self):
        # The source-of-truth type change: query timeouts can no
        # longer abort a caller that only handles AssertionError
        # failures (and vice versa, settle polls catch only this).
        self.assertTrue(issubclass(linux_run.ConsoleTimeout, TimeoutError))
        self.assertFalse(issubclass(linux_run.ConsoleTimeout, AssertionError))


class ArchSelectionTest(unittest.TestCase):
    """--arch drives the real parser, the seeded tree, and the exec tail.

    `parse_args()` is the parser main() runs. The generated exec tail is
    executed for real against fake `qemu-x86_64-static`/`portal2_linux`
    executables in a temp tree, so an assignment-led `exec` line fails
    with rc 127 here instead of passing substring checks. Seeding uses
    distinguishable fake trees per arch, so a cross-wired tree fails.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="linux-harness-arch-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.game_root = os.path.join(self.tmp, "run-game")
        self.fakebin = os.path.join(self.tmp, "fakebin")
        os.makedirs(self.game_root)
        os.makedirs(self.fakebin)
        self._write_exe(os.path.join(self.game_root, "portal2_linux"),
                        "FAKE-GAME argv:$*")
        self._write_exe(os.path.join(self.fakebin, "qemu-x86_64-static"),
                        "FAKE-QEMU argv:$*")

    def _write_exe(self, path, echo):
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n"
                     f"echo {echo}\n"
                     "echo \"QEMU_LD_PREFIX=${QEMU_LD_PREFIX-<unset>}\"\n"
                     "echo \"CPU_MHZ=${CPU_MHZ-<unset>}\"\n")
        os.chmod(path, 0o755)

    def _exec_tail(self, argv):
        args = linux_run.parse_args(argv)
        tail = linux_run.game_exec_for(args.arch, args.check, args.map)
        # The container runs `cd /run/game && <tail>`; run the same tail
        # from the fake game root with the fake qemu first on PATH.
        return tail.replace("cd /run/game", f"cd {self.game_root}", 1), args

    def _run_tail(self, tail):
        import subprocess
        env = dict(os.environ)
        env["PATH"] = self.fakebin + os.pathsep + env.get("PATH", "")
        env.pop("QEMU_LD_PREFIX", None)
        env.pop("CPU_MHZ", None)
        return subprocess.run(["/bin/bash", "-c", tail], cwd=self.game_root,
                              env=env, capture_output=True, text=True, timeout=30)

    def _seed_tree(self, arch, marker):
        tree = os.path.join(self.tmp, f"tree-{arch}", "game")
        os.makedirs(os.path.join(tree, "bin"))
        os.makedirs(os.path.join(tree, "portal2", "bin"))
        with open(os.path.join(tree, "bin", "engine.so"), "w") as fh:
            fh.write(marker + "\n")
        with open(os.path.join(tree, "portal2", "bin", "client.so"), "w") as fh:
            fh.write(marker + "\n")
        with open(os.path.join(tree, "portal2_linux"), "w") as fh:
            fh.write(marker + "\n")
        return tree

    def test_default_selects_arm64_tree_and_native_exec(self):
        args = linux_run.parse_args(["--check", "menu"])
        self.assertEqual(args.arch, "arm64")
        tree = linux_run.game_dir_for(args.arch)
        self.assertEqual(tree, linux_run.GAME_DIR)
        self.assertTrue(tree.endswith(os.path.join("build_linux", "game")))
        tail, _ = self._exec_tail(["--check", "menu"])
        result = self._run_tail(tail)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("FAKE-GAME", result.stdout)
        self.assertNotIn("FAKE-QEMU", result.stdout)
        self.assertIn("-game portal2", result.stdout)
        self.assertNotIn("+map", result.stdout)
        # ARM stays on the old native line exactly: no guest clock setting.
        self.assertIn("CPU_MHZ=<unset>", result.stdout)

    def test_explicit_arm64_matches_default(self):
        self.assertEqual(
            linux_run.game_dir_for(
                linux_run.parse_args(["--check", "menu", "--arch", "arm64"]).arch),
            linux_run.game_dir_for(
                linux_run.parse_args(["--check", "menu"]).arch))
        tail, _ = self._exec_tail(["--check", "map", "--arch", "arm64",
                                   "--map", "sp_a1_intro1"])
        result = self._run_tail(tail)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("FAKE-GAME", result.stdout)
        self.assertIn("+map sp_a1_intro1", result.stdout)

    def test_x86_64_exec_tail_runs_through_qemu(self):
        args = linux_run.parse_args(["--check", "menu", "--arch", "x86_64"])
        tree = linux_run.game_dir_for(args.arch)
        self.assertTrue(tree.endswith(
            os.path.join("build_linux_x86_64", "game")))
        self.assertNotEqual(tree, linux_run.game_dir_for("arm64"))
        tail, _ = self._exec_tail(["--check", "menu", "--arch", "x86_64"])
        result = self._run_tail(tail)
        # An assignment after `exec` is the command name: rc 127, no qemu.
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("FAKE-QEMU", result.stdout)
        self.assertIn("-E LD_LIBRARY_PATH=/usr/lib/x86_64-linux-gnu:"
                      "/lib/x86_64-linux-gnu", result.stdout)
        self.assertIn("./portal2_linux -game portal2", result.stdout)
        self.assertIn("QEMU_LD_PREFIX=<unset>", result.stdout)
        # The emulated guest tick runs 1000 ticks per microsecond (host
        # nanoseconds), so the harness passes that factual rate through
        # the engine's own CPU_MHZ setting. See game_exec_for().
        self.assertIn("-E CPU_MHZ=1000", result.stdout)
        self.assertIn("CPU_MHZ=<unset>", result.stdout)

    def test_seed_run_clones_the_selected_tree(self):
        for arch, marker in (("arm64", "ARM64-MARKER"),
                             ("x86_64", "X64-MARKER")):
            tree = self._seed_tree(arch, marker)
            run_dir = os.path.join(self.tmp, f"run-{arch}")
            retail = os.path.join(self.tmp, "retail-missing")
            with mock.patch.object(linux_run, "RETAIL", retail):
                game_dir = linux_run.seed_run(run_dir, tree)
            with open(os.path.join(game_dir, "portal2_linux")) as fh:
                self.assertEqual(fh.read().strip(), marker)
            with open(os.path.join(game_dir, "bin", "engine.so")) as fh:
                self.assertEqual(fh.read().strip(), marker)
            with open(os.path.join(game_dir, "portal2", "bin",
                                   "client.so")) as fh:
                self.assertEqual(fh.read().strip(), marker)

    def test_settle_budget_distinguishes_default_arm64_from_x86_64(self):
        # The settle timeout is selected inline at the settle call in
        # main() (settle_for_screenshot is nested there, so it cannot
        # be driven directly). Evaluate that production expression
        # itself — located in the parsed source — for the arch each
        # real parse_args() yields, with the module's own constants in
        # scope. The test carries no copy of the selection logic: if
        # main() stops distinguishing, or the constants move, this
        # fails. No production wrapper exists solely for this check.
        import ast
        import types
        path = os.path.join(REPO_OF_SUITE, "tools", "tests", "linux",
                            "run.py")
        with open(path) as fh:
            tree = ast.parse(fh.read())
        expr = None
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and \
                    node.name == "settle_for_screenshot":
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Call) and \
                            getattr(sub.func, "id", None) == \
                            "settle_game_clock":
                        for kw in sub.keywords:
                            if kw.arg == "timeout":
                                expr = kw.value
        self.assertIsNotNone(
            expr, "settle call site passes no explicit timeout")
        budgets = {}
        for argv in (["--check", "map", "--map", "sp_a1_intro1"],
                     ["--check", "map", "--map", "sp_a1_intro1",
                      "--arch", "x86_64"]):
            arch = linux_run.parse_args(argv).arch
            ns = {"__builtins__": {},
                  "args": types.SimpleNamespace(arch=arch),
                  "MAP_SETTLE_TIMEOUT": linux_run.MAP_SETTLE_TIMEOUT,
                  "MAP_SETTLE_TIMEOUT_X86_64":
                      linux_run.MAP_SETTLE_TIMEOUT_X86_64}
            budgets[arch] = eval(
                compile(ast.Expression(expr), "<settle-timeout>", "eval"),
                ns)
        self.assertEqual(budgets["arm64"], 300)
        self.assertEqual(budgets["x86_64"], 330)
        self.assertEqual(linux_run.MAP_SETTLE_GAME_SECONDS, 12.0)

    def test_unknown_arch_fails_loudly(self):
        with self.assertRaises(ValueError):
            linux_run.game_dir_for("riscv64")
        with self.assertRaises(ValueError):
            linux_run.game_exec_for("riscv64", "menu", "sp_a1_intro1")
        with self.assertRaises(SystemExit):
            linux_run.parse_args(["--check", "menu", "--arch", "riscv64"])

    def test_runtime_dockerfile_adds_only_what_base_lacks(self):
        path = os.path.join(REPO_OF_SUITE, "tools", "tests", "linux",
                            "Dockerfile.runtime")
        with open(path) as fh:
            text = fh.read()
        code_lines = [line for line in text.splitlines()
                      if not line.lstrip().startswith("#")]
        code = "\n".join(code_lines)
        installed = " ".join(code_lines).replace("\\", " ")
        # Base (tools/linux/Dockerfile) registers amd64 and installs the
        # :amd64 -dev set, whose runtime closure this layer inherits.
        # Keep only what that closure lacks, with correct trixie names,
        # and keep Xvfb native (no emulated container).
        self.assertIn("FROM portal2-linux-build", code)
        self.assertIn("qemu-user-static", installed)
        self.assertIn("libgl1-mesa-dri:amd64", installed)
        self.assertIn("xvfb", installed)
        for duplicate in ("libsdl2-2.0-0:amd64", "libfreetype6:amd64",
                          "libfontconfig1:amd64", "libjpeg62-turbo:amd64",
                          "libavcodec61:amd64", "libcurl4", "uuid-runtime",
                          "libc6:amd64", "libstdc++6", "libgcc-s1"):
            self.assertNotIn(duplicate, code)
        self.assertNotIn("--platform", code)


if __name__ == "__main__":
    unittest.main(verbosity=2)
