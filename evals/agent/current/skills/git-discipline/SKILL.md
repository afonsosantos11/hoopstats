---
name: git-discipline
description: Use when asked to implement a plan, commit changes, manage worktrees, or when the user gives constraints about committing, pushing, PRs or reviews.
---

# Git discipline

- User constraints override skill defaults. If a skill says to commit a design doc/plan but the user says not to commit it, follow the user.
- Before any commit run `git status --short`, `git diff --stat` and `git branch --show-current`.
- Stage explicit paths only: `git add <file>...`. Never `git add -A` or `git add .`; never commit plan/spec/scratch/ledger files (`docs/superpowers/**`, `.superpowers/**`) unless explicitly asked.
- Push, merge, open/update PRs, post reviews only when explicitly asked; otherwise stop after local commits.
- In a worktree task, run `git worktree list --porcelain` before any command; use only the absolute path git reports, never a path copied from HANDOFF/notes (they can contain typos), and never modify the main checkout.
- If the user says don't commit anything, leave edits uncommitted; if they say don't push, keep the commit local.
