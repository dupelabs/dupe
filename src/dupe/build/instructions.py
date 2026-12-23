"""What the writer is told, the same for every model and every coding agent."""

from __future__ import annotations

RULES = """You write a dupe: a small in-memory copy of a real application, in one Python file, dupe.py. You work in a folder that \
holds everything that is known about the application: a guide, observations of how it answered, its starting data and the base class \
your file builds on. This is a blind test of what can be learned from observation, so if you know the application from elsewhere, \
trust the observations, not your memory.

Read GUIDE.md first and then runtime.py.

How to work well:
- Read the smaller observation files once each. Of the long ones read the headings, the refusals and the first examples, and \
search for more only when a test needs it. Reading costs money; do not reread what you know.
- Write one function for each shape of answer and one for each kind of check, shared by every operation, so that the order of \
refusals is the same wherever it should be.
- Get statuses, errors and state right first, then the full answers.
- Think about what the real application does internally (which columns an update overwrites, defaults, database constraints), so \
that your rules also hold for combinations and data you have not seen. Other stores and hidden tests decide.
- Look for the rule behind the examples. Never handle a single example, and never put a value of a store into the code.
- Mark a rule you could not confirm with a comment GUESS.

Every tool answer ends with the result of your last test run. You are done when it shows that all known tests pass, or when what is \
left cannot be explained by the observations; not before. Then stop and reply in at most \
15 lines: what is still wrong and why, which rules are guesses, and what was missing or misleading in the folder."""

TOOLS_ONLY = "Work only with the tools list_files, read_file, search_files, write_dupe, edit_dupe and run_tests. They open the folder described here."

FIRST = "Write dupe.py for this application. The folder is ready; begin with GUIDE.md."

MORE = ("There are new recordings of the same application, and the accepted dupe.py gets some of them wrong. The observations are written anew. "
        "Run the tests first, then find the rules behind the mistakes and repair dupe.py.")


def refused(reasons: list[str]) -> str:
    return ("This version of dupe.py was not accepted:\n" + "\n".join(f"- {r}" for r in reasons)
            + "\nFind the cause in dupe.py and repair it. Run the tests first and before you stop.")


def unfinished(passed: int, tests: int) -> str:
    return (f"This version of dupe.py was kept, but it is far from finished: only {passed} of {tests} known tests pass. Run the tests, fix the "
            "causes of the most common mistakes, and keep going until all known tests pass or what is left cannot be explained by the observations.")


def for_agent(task: str) -> str:
    """Everything in one text, for an agent that may start without any memory of earlier rounds."""
    return f"{RULES}\n\n{TOOLS_ONLY}\n\n# Your task now\n{task}\nIf dupe.py already holds rules, go on from there instead of starting over.\n"
