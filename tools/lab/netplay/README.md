# A match through the application's netplay engine

`hosted-match.lab.test.ts` plays a match of two players through the RetroLab
application's own netplay engine (rollback), each side running a hosted core,
over the engine's fake network with latency, jitter and loss. It is written
against that application's modules, whose code is not public, so it runs from
a folder of the application's repository that the repository ignores
(`cores-lab/netplay/`, with `vitest.lab.config.ts` one folder up), with the
application's test runner:

    RL_MODULE=<module.mjs> RL_GAME=<game file> [RL_FRAMES=3600] \
      [RL_LATENCY=60] [RL_JITTER=8] [RL_LOSS=0.02] [RL_REPORT=<file.jsonl>] \
      npx vitest run --config cores-lab/vitest.lab.config.ts cores-lab/netplay

It passes when the engine saw no difference between the two sides at any
frame it checked, and when, frame by frame, both sides ended with the same
buttons and the same machine. `RL_TRACE=1` prints what each side was asked.

Kept here so the trial can be repeated; it is not part of what this
repository builds.
