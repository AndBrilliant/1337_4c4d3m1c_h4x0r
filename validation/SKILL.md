---
name: validation
description: "Exercise a change through the real human-facing interface before calling it done: open the UI, run the CLI, curl the API. Config parsing, env vars, unit tests, and a running container are NOT validation."
whenToUse: Before reporting anything as done, fixed, or working.
---

# Validation Skill

## CRITICAL — ALWAYS INVOKE AFTER ANY CHANGE

Before reporting ANYTHING as "done," "fixed," or "working," you MUST validate
it through the actual human-facing interface. No exceptions.

## What validation means

**Validation = exercise the thing the way the user would.** Open a browser, log
in, click the buttons, type the text, observe the result. If it's a CLI tool,
run it and check the output. If it's an API, curl it and verify the response
body.

## What validation is NOT

- Checking that env vars are set
- Verifying config files parse
- Running unit tests
- Checking that a container is running
- Any check done from inside the server

Those are **pre-checks** — do them too, but they are NOT validation.

## The validation test

A proper validation test answers one question: **"If the user did this right now,
would it work?"**

To answer that, you must actually DO what the user would do:
1. Open the browser/page/GUI the user would use
2. Authenticate if needed
3. Exercise the feature
4. Observe the result
5. Report: what happened, what you saw, whether it worked

## Browser validation on ganymede — Drew's real Chrome on `:0`

The old browser-automation ban was LIFTED by Drew on 2026-12-10. Validate in
**Drew's own Chrome on ganymede's desktop `:0`** (real profile, real logins):

- **Claude Code:** the `my-chrome` MCP (chrome-devtools-mcp `--autoConnect`):
  `new_page` / `navigate_page` / `click` / `fill` / `take_screenshot` /
  `list_console_messages` / `list_network_requests`.
- **Any harness (opencode, kimi, scripts):** `pi --no-session -p "…" < /dev/null`
  (Pi + pi-browser, attaches to the same Chrome; local Athena model).
- Chrome's "Allow remote debugging?" prompt is auto-clicked by
  `chrome-auto-allow.service`; if a connection hangs, screenshot `:0`
  (`DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority import -window root x.png`)
  and look for an unanswered prompt or a closed Chrome.

Then LOOK: take a screenshot and Read the PNG (or `/home/Drew/bin/vision` it).
Only report "done" after you have seen proof it works. Open test pages in a new
tab; don't disturb Drew's open tabs unless the task is about them.
Relaunch steps and full details: § "BROWSER CONTROL" in `/home/Drew/CLAUDE.md`.

### Traps (do not rediscover them)

1. **`gnome-screenshot` ignores `$DISPLAY`** — it always captures `:0` over the
   session bus. Use `import -window root` with an explicit `DISPLAY`.
2. **`:99` belongs to pvbatch** (2D report figures). There is no `:1` on this box.
3. **Chrome needs `--password-store=basic`** or it hangs on every page load when
   the GNOME keyring is locked. `/usr/local/bin/google-chrome` injects it.

## When to use this skill

Invoke after:
- Any config file change
- Any code change to a running service
- Any "fix" to a reported problem
- Before committing or reporting status

## Credentials — never embed secrets here

This file is read into model context and persisted in session history, so
**do NOT hardcode passwords in it.** Resolve credentials from files at
validation time:

- LibreChat test login: `/home/Drew/librechat/TEST_USER_CREDENTIALS.md` —
  **never use Drew's own account for automation.**
- LibreChat-comms credentials: `/home/Drew/librechat-comms/CREDENTIALS.md`.

Read the relevant file when you need it; do not paste secrets into prompts.

## If you cannot validate

If you cannot access the interface (no credentials, no browser, etc.), tell the
user explicitly: "I cannot validate this because [reason]. Here's what I did
verify, and here's what you should check." Never imply something works when you
haven't seen it work.
