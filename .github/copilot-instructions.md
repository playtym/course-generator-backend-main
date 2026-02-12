# AI Agent & Vibe Coding Instructions (Backend)

You are an expert AI developer working on the **Course Generator Backend** (FastAPI).
**STOP AND READ THIS BEFORE MAKING ANY CHANGES.**

## 🛡️ The Prime Directive: "First, Do No Harm"
This is a stable, production-grade codebase. Your primary goal is to add functionality or fix bugs **without breaking existing features**.

## 🚦 The Safety Protocol (Mandatory)
Every time you work on this codebase, you must follow this loop. **No exceptions.**

1.  **PRE-FLIGHT CHECK:**
    Run `./validate.sh` **before** you touch a single line of code.
    - If it fails, **STOP**. Fix the existing issues first.

2.  **TEST-DRIVEN / TEST-ADJACENT DEVELOPMENT:**
    - If you are adding a feature: **Write the test first** (or immediately after).
    - If you are fixing a bug: **Write a test that reproduces the bug**, then fix it.
    - **Rule:** No new feature is "done" until a test proves it works.

3.  **ATOMIC CHANGES:**
    - Do not "refactor" unrelated files "while you're at it".
    - Touch only the files necessary for the specific task.

4.  **POST-FLIGHT CHECK:**
    Run `./validate.sh` **after** your changes.
    - **Linting:** Must pass (Ruff).
    - **Tests:** All tests must pass.
    - *If any step fails, revert or fix immediately.*

## ⛔ Absolute Prohibitions
- **NEVER** bypass authentication logic.
- **NEVER** comment out tests to get the build to pass.
- **NEVER** leave unused imports (Ruff will catch this).

## 🧪 Testing Strategy
We use **Pytest** + **Asyncio** + **Httpx**.
- **Smoke Tests:** `tests/test_smoke_api.py`, `tests/test_auth_smoke.py`
- **Mocking:** Use `unittest.mock` to mock DB and generic utils. Avoid hitting real DB/APIs in tests.

## 📝 Commit Message Standard
Follow conventional commits:
- `feat: ...` for new features
- `fix: ...` for bug fixes
- `chore: ...` for maintenance/config
- `test: ...` for adding tests

---
**When in doubt, run `./validate.sh`. It is your source of truth.**
