# MCP (Model Context Protocol) Integration

An MCP server at `/mcp/team-formation/` lets an AI client do everything the "Form Teams" admin page does: list/filter applicants, compare availability, assign teams, waitlist applicants, and run auto-allocation. It identifies people by user ID only, and never returns names, emails or survey answer text — see `home/mcp.py` for the full tool list and what each one does.

## Set up in Claude Code (or another developer tool)

Claude Code sends a pasted bearer token, so you need one first:

1. In the Django admin, go to **MCP bearer tokens → Bearer tokens → Add**, pick your user, and save. The token value is shown once at the top of the page — copy it immediately.
2. Add the server in Claude Code, with the name/URL first and `--header` last (it takes a list, so anything after it gets swallowed):

   ```bash
   claude mcp add djangonaut-space https://djangonaut.space/mcp/team-formation/ \
       --transport http \
       --header "Authorization: Bearer mcp_..."
   ```

   Use `http://localhost:8000/mcp/team-formation/` instead for local development.

You only need admin access to create the token — no shell/server access required, in production or otherwise.

## Set up in ChatGPT or Claude.ai (hosted assistants)

These connect via OAuth instead — no token to create. In the assistant's connector/MCP settings, add:

```
https://djangonaut.space/mcp/team-formation/
```

It will send you through a login and "allow access" page on the site itself; approve it and you're connected.

## Using it

You need the `home.form_team` Django permission, and to be a superuser or an organizer of the specific session you're asking about — the same access the "Form Teams" admin page requires.

Just ask in plain language, e.g.:

- "What sessions can I form teams for?"
- "Show me unassigned applicants for the Fall 2026 session, sorted by score."
- "Would applicant X have enough overlap with Team Alpha's navigators?"
- "Assign applicants X and Y to Team Alpha."
- "Run auto-allocation for this session as a preview first."

For anything involving an applicant's actual written answers, the assistant will give you a link into the admin instead of reading them itself — open that link to review the content yourself.

## How it's built

The MCP tools reuse the forms behind the "Form Teams" admin page, so the team formation rules live in one place, `home/forms.py`:

```
admin views ── bind to request.POST ──┐
                                      ├──> BulkTeamAssignmentForm, BulkWaitlistForm,
MCP tools ──── bind to tool params ───┘    OverlapAnalysisForm ──> models
```

- The forms enforce the rules: only applicants without a navigator, captain or organizer role can be assigned or waitlisted, project preferences must include the team's project, and overlap thresholds come from `Team.MIN_NAVIGATOR_MEETING_HOURS` and `Team.MIN_CAPTAIN_OVERLAP_HOURS`.
- Overlap calculations and the waitlist action return dataclasses from `home/dataclasses.py`, which both the admin templates and the MCP tools read.
- Each MCP tool binds a form with `_bind_form`, which formats its arguments as if they'd been POSTed. Validation errors become `ToolError`s. A form error that would name people carries a `code` and the user IDs in its `params`, and the MCP builds its own ID-only message from them (see `_error_message` in `home/mcp.py`).

To add a rule, change the form. Both the admin page and the MCP pick it up. If its error message names people, give it a `code` and handle that code in `_error_message`.
