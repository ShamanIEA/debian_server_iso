#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
export PYTHONDONTWRITEBYTECODE=1
python3 -m unittest discover -s deb-mag/tests -v
for f in build-iso.sh test-kit.sh system/configure.sh system/firstboot.sh system/hide-welcome.sh deb-mag/common.sh deb-mag/scripts/* root/.bashrc root/.profile; do
    bash -n "$f"
done
for f in installer/*.sh; do sh -n "$f"; done
python3 - <<'PY'
import ast
from pathlib import Path
for p in (Path('build-image.py'),Path('patch-initrd.py'),Path('rc8_iso.py'),Path('refresh_repo.py'),Path('patch-progress.py'),Path('deb-mag/mag_core.py')): ast.parse(p.read_text(),filename=str(p))
PY
bash deb-mag/scripts/deb-mag-help --validate
menu=$(bash deb-mag/scripts/deb-mag-help --list)
printf '%s\n' "$menu"
! grep -Eq '\[PENDING\]|\[DISABLED\]' <<< "$menu"
[[ $(grep -Ec '^[[:space:]]*[0-9]+\. ' <<< "$menu") == 32 ]]
if command -v shellcheck >/dev/null; then
    shellcheck --severity=error build-iso.sh test-kit.sh system/configure.sh system/firstboot.sh system/hide-welcome.sh installer/*.sh deb-mag/common.sh deb-mag/scripts/*
    echo 'ShellCheck errors: none'
else
    echo 'ShellCheck unavailable; builder will install and run it.'
fi
echo 'RC.9 SOURCE TESTS: OK'
