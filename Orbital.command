#!/bin/zsh
set -eu
cd "$(dirname "$0")"
export PATH="$PATH:/opt/homebrew/bin:/opt/homebrew/opt/python@3.13/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/3.13/bin"

if [[ ! -x .venv/bin/python ]]; then
    if ! command -v python3.13 >/dev/null; then
        echo 'Python 3.13 is required. With Homebrew, run brew install python@3.13 tesseract.' >&2
        exit 1
    fi
    python3.13 -m venv .venv
fi
if ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info[:2] != (3, 13))'; then
    echo 'This .venv needs Python 3.13. See README.md.' >&2
    exit 1
fi
if ! cmp -s requirements.txt .venv/installed-requirements.txt; then
    echo 'Preparing the local Python environment…'
    .venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
    .venv/bin/python -m pip check
    cp requirements.txt .venv/installed-requirements.txt
fi
exec .venv/bin/python main.py "$@"
