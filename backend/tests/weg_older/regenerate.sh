#!/bin/sh
# Regenerates every fixture of this directory from the code that froze it (oldest engine first within a row); see generate.py.
# Run from the repository root: sh backend/tests/weg_older/regenerate.sh
set -eu
. ./scripts/test-env.sh
cd backend
gen() { uv run --locked --extra dev --extra ops python tests/weg_older/generate.py "$@"; }
rm -f tests/weg_older/*.json
for row in U1 U2 C5 "C5'" "C5'-draft" L11 K1; do gen 9f55d872 "$row"; done
for row in 6 7a 7b 8 9 10 L01 L02 T1 "T1'"; do gen f5bfba6d "$row"; done
for row in 24 L01 L02 L03 L05 L06 L07 L08 L09 L10 C2 "C2'" "C2'-pin" C3 Q3a Q3b K1 "U2'" T1; do gen c9400a36 "$row"; done
gen efa14c70 "T1'"
gen 9bc98cd3 Q3m
