#!/usr/bin/env bash
# Run the app on your own computer, to see your changes before anyone else does.
#
#   ./run_local.sh            the public (lean) app, as on the live URL
#   ./run_local.sh --full     the full app (PUBLIC_LEAN=0: own key, check-ins, Make it automatic)
#   ./run_local.sh --test     the offline tests and the free evals (what must pass before a merge)
#
# The first run makes a .venv and installs the packages (about a minute). It also makes
# .streamlit/secrets.toml (git-ignored) with a random REMEMBER_SECRET, so "Remember me" works
# locally too. For AI plans on new data: connect a Canvas, then your own Parley key in the sidebar;
# or set SHARED_LLM_API_KEY and ALLOW_SHARED_AI = "1" there (the key alone is not used since Dec 4).
# Without a key, the recorded AI run and the Quick plan still work.
# The app opens at http://localhost:8501 and reloads when you save a file. Ctrl+C stops it.
set -euo pipefail
cd "$(dirname "$0")"

pick_python() {
  for py in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$py" >/dev/null 2>&1 &&
       "$py" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      echo "$py"; return 0
    fi
  done
  echo "Python 3.10 or newer is needed. On a Mac: brew install python@3.12 (or python.org)." >&2
  exit 1
}

if [ ! -x .venv/bin/python ]; then
  PY="$(pick_python)"
  echo "Making .venv with $PY ($("$PY" --version))..."
  "$PY" -m venv .venv
fi

# Install (again) only when requirements.txt changed.
STAMP=.venv/.requirements.sha
WANT="$(.venv/bin/python -c 'import hashlib,sys; print(hashlib.sha256(open("requirements.txt","rb").read()).hexdigest())')"
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$WANT" ]; then
  echo "Installing packages..."
  .venv/bin/python -m pip install --quiet --upgrade pip
  .venv/bin/python -m pip install --quiet -r requirements.txt
  echo "$WANT" > "$STAMP"
fi

if [ ! -f .streamlit/secrets.toml ]; then
  SECRET="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"
  umask 077
  cat > .streamlit/secrets.toml <<EOF
# Local settings for ./run_local.sh. Git-ignored: never commit this file.
REMEMBER_SECRET = "$SECRET"
# SHARED_LLM_API_KEY = "..."   # your own Parley key, for AI plans on new data
# ALLOW_SHARED_AI = "1"         # needed for SHARED_LLM_API_KEY to serve this local app
EOF
  echo "Made .streamlit/secrets.toml (git-ignored)."
fi

case "${1:-}" in
  --test)
    .venv/bin/python -m pytest -q
    .venv/bin/python -m evals.run_evals
    git restore evals/results/latest.json 2>/dev/null || true   # run_evals rewrites it (new timestamp)
    ;;
  --full)
    PUBLIC_LEAN=0 exec .venv/bin/python -m streamlit run app.py
    ;;
  "")
    exec .venv/bin/python -m streamlit run app.py
    ;;
  *)
    echo "Usage: ./run_local.sh [--full | --test]" >&2
    exit 2
    ;;
esac
