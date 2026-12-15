# The lab page

A copy of the page the trials run in a browser. It is written against
modules of the RetroLab application (its frame pacer, its WebGL pipeline, its
sound service and its runner for the packages served today), whose code is
not public, so it only runs inside that application's development server,
from a folder that application's repository ignores. It is kept here so the
trials can be repeated; it is not part of what this repository builds.

`run_lab.mjs`, one folder up, drives it in a headless browser.

`pick_game.mjs` drives it as a person would: it chooses a core and a game
file, presses play and reads the page's numbers. A person plays on the same
page with a game of their own, a keyboard or a controller.

`check_site.mjs` is not about this page: it opens the application itself as a
visitor with no account, adds a game, starts it, and reports where the core
came from and what the browser kept of it.
