"""The exam: a dupe against recordings of a store its writer never saw."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from dupe.build.feedback import render
from dupe.build.judge import judge, load_tests
from dupe.conform.bodies import score_files
from dupe.conform.evaluate import load_replica_class


@dataclass
class Result:
    answers_equal: int
    answers: int
    stopped_early: int  # sequences that could not be compared to their end
    tests_passed: int
    tests: int
    bad_cuts: int
    mistakes: str  # the most important ones as text, "" if there are none

    def __str__(self) -> str:
        early = f" ({self.stopped_early} sequences stopped early)" if self.stopped_early else ""
        aside = f" ({self.bad_cuts} more set aside: right in the full recording, wrong only in the shortened test)" if self.bad_cuts else ""
        return (f"full answers equal to the real app: {self.answers_equal} of {self.answers}{early}\n"
                f"strict tests passed (status, error, database rows and answer): {self.tests_passed} of {self.tests}{aside}")


def examine(dupe: Path, recordings: Path) -> Result:
    make = load_replica_class(dupe)
    v, bodies = judge(make, load_tests([recordings])), score_files(make(), [recordings])
    return Result(sum(bodies.matching.values()), sum(bodies.responses.values()), bodies.diverged, len(v.passed), v.total, v.bad_cuts,
                  render(v, 5) if v.mistakes else "")
