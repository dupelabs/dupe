"""The dupe builder: an AI writes the rules of an app, recordings of the real app decide whether they are right.

The whole way
    loop.py          `dupe build`: record, write, judge, repair, exam; goes on where it stopped

What the writer gets
    workspace.py     its folder: guide, stores, observations of the real app, never the hidden tests
    guide.py         GUIDE.md in that folder
    brief.py         long answers, shortened to what differs from a known one
    instructions.py  how to work and what the task is now
    tools.py         list, search and read the folder, change dupe.py, run the known tests

Who writes
    writer.py        a model called through its API, with a cost limit
    models.py        Claude and Gemini behind one interface
    mcp.py           the same tools for a coding agent such as Codex

How it is judged
    lint.py          what a dupe may contain (no files, no network, nothing memorised from a store)
    judge.py         replay recordings as short tests: status, error, state changes and full answers
    feedback.py      the most useful mistakes, each as its shortest example
    run.py           the known tests for the writer, and the decision whether a version is accepted
    exam.py          the score on a store that no writer saw
    sandbox.py       all of this in a container without network or keys
    dupebench.py     the same recordings and private exams for many models
"""
