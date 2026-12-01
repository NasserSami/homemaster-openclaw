#!/bin/bash
# Two-way sync of ~/brain with a private notes repo over an SSH deploy key
cd /home/user/brain || exit 1
git add -A
git diff --cached --quiet || git commit -qm "Auto-sync $(date '+%Y-%m-%d %H:%M')"
git pull -q --rebase --autostash origin main || { git rebase --abort 2>/dev/null; echo "brain_sync: pull conflict $(date)" >&2; exit 1; }
git push -q origin main
