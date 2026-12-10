#!/bin/sh
#
# Turns on the versioned git hooks in .githooks/ for this clone. Git never
# enables hooks from a clone by itself, so every clone runs this once.

set -eu

cd "$(git rev-parse --show-toplevel)"
git config core.hooksPath .githooks
echo "Git hooks enabled from .githooks/ (pre-push runs lint and tests)."
