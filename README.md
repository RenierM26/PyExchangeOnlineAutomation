# Exchange Online Email Assistant (App-only)

Exchange Online Email Assistant is a Python CLI for automating Microsoft 365 mailbox workflows through Microsoft Graph using **app-only certificate authentication** and **Exchange Online RBAC for Applications**.

It is designed for:
- safe mailbox triage
- draft creation and reply workflows
- mail retrieval and filtering
- message flag / Todo workflows
- calendar, contacts, and Microsoft To Do operations
- automation via stable `--json` output and structured error responses

Key design choices:
- **app-only auth by default**
- **certificate-based credentials**
- **least-privilege mailbox scoping**
- **separate triage vs send-capable app registrations**
- **no automatic sending by default**

This project uses the **validated app-only model by default**:
- certificate-based auth
- separate triage and shared-mailbox app registrations
- Exchange Online App RBAC scopes
- least-privilege separation between read/draft and send

## Safety model

- ✅ Read mailbox
- ✅ Summarize + classify (with confidence)
- ✅ Intent detection (recommend/compare, explain, plan, admin)
- ✅ Generate suggested drafts with tone/detail preferences
- ✅ Lightweight link-based research notes + alternatives
- ✅ Create drafts in the triage mailbox
- ✅ Create drafts in the shared mailbox
- ✅ Explicit send command (`send-mail`) gated by `ALLOW_SEND=true`
- ❌ No automatic sending

`ALLOW_SEND=false` by default and enforced in code.

## 1) Setup

```bash
cd /path/to/email-assistant
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill `.env` with your app-only values.

Required docs:
- `docs/app-only-setup.md`
- `docs/admin-runbook.md`
- `docs/validation-checklist.md`

These guides keep tenant-specific IDs, certificate paths, and mailbox targets in `.env` while following the validated app-only + Exchange App RBAC setup.

Optional behavior settings in `.env`:
- `REPLY_TONE=friendly|professional|brief`
- `REPLY_DETAIL_LEVEL=brief|standard|detailed`
- `PREFERENCE_PROFILE=balanced|budget-first|reliability-first`
- `ENABLE_RESEARCH=true|false`
- `MAX_ALTERNATIVES=3`
- `GITHUB_PRIORITY_REPOS=owner1/repo1,owner2/repo2`
- `GITHUB_DEFERRED_REPOS=owner3/repo3,owner4/repo4`
- `GITHUB_SOURCE_FOLDER=Github Notifications`
- `GITHUB_PRIORITY_FOLDER=Priority`
- `GITHUB_DEFERRED_FOLDER=Deferred`
- `GITHUB_LOW_FOLDER=Low`

## 2) Run a single processing pass

```bash
python main.py run
```

Uses the **triage app-only client**.

Outputs JSON + markdown digest under `data/runs/<timestamp>/`.

## 3) GitHub notification triage + folder move

```bash
python main.py github-run
python main.py github-digest
python main.py github-move
```

Uses the **triage app-only client**.

## 4) Create Graph drafts from suggestions

```bash
python main.py create-drafts
```

Uses the **triage app-only client**.

## 5) Create outbound draft in shared mailbox

```bash
python main.py draft-mail \
  --to "shared@example.com" \
  --subject "Test subject" \
  --body "Your email body here"
```

Uses the **shared mailbox app-only client**.

## 6) Explicit outbound send from shared mailbox

```bash
python main.py send-mail \
  --to "shared@example.com" \
  --subject "Test subject" \
  --body "Your email body here"
```

Dry run:

```bash
python main.py send-mail --to "shared@example.com" --subject "Test" --body "Hello" --dry-run
```

Uses the **shared mailbox app-only client**.

## JSON output contract (automation)

Most read/write/helper commands support `--json`.
Use it for automation instead of parsing human-readable text.

### Success shape

Successful JSON responses follow these conventions where applicable:
- `ok` — boolean success flag (`true` on success)
- `action` — stable command/action name
- `dry_run` — present on mutating/helper actions; `true` for dry-run previews, otherwise `false`
- `mailbox` — mailbox target when the command acts on a mailbox
- `which` — app selection for `app-test-*` commands (`triage` or `shared`)
- `count` — item count for list/find style commands, or primary success count for batch helper commands

Typical payload patterns:
- list/read commands → `count` + collection field such as `events`, `contacts`, `tasks`, `task_lists`, `messages`
- single-object get commands → object field such as `task` or `contact`
- mutating commands → object field when available (`event`, `contact`, `task`) or identifier fields such as `event_id`, `task_id`, `draft_id`
- batch helper commands → `run_dir` plus output-path fields and count fields

### Error shape

When `--json` is supplied and a command fails, the CLI returns JSON instead of a traceback:

```json
{
  "ok": false,
  "error_type": "RuntimeError",
  "error": "human-readable failure message",
  "command": "task-get"
}
```

### Notes

- `task-get-raw` is already debug-oriented JSON output and does not need `--json`.
- Not every command returns exactly the same fields, but the top-level keys above are the stable contract.
- Exit status is still non-zero on failure even when JSON is emitted.

### Examples

```bash
python main.py tasks-lists --top 20 --json
python main.py task-get --list-id "<todo-list-id>" --task-id "<task-id>" --json
python main.py tasks-add --list-id "<todo-list-id>" --title "Buy milk" --dry-run --json
python main.py contacts-test-read --top 20 --json
python main.py calendar-add --subject "Test" --start "2026-03-25T14:00:00+02:00" --end "2026-03-25T15:00:00+02:00" --dry-run --json
python main.py github-digest --json
```

## 7) Validation commands

```bash
python main.py app-test-read --which triage --folder Inbox --top 5
python main.py app-test-read --which shared --folder Inbox --top 5

python main.py app-test-draft --which triage --to "user@example.com" --subject "Triage draft test" --body "Testing"
python main.py app-test-draft --which shared --to "user@example.com" --subject "Shared draft test" --body "Testing"

python main.py app-test-send --which shared --to "user@example.com" --subject "Shared send test" --body "Testing" --dry-run
python main.py calendar-test-read --days 7 --top 10
```

## 8) Mail retrieval commands

Search/find:

```bash
python main.py mail-find --query "gmail" --top 10
python main.py mail-find --query "github" --top 10 --json
python main.py mail-find --query "gmail" --from "sender@example.com" --days 30 --top 10 --json
python main.py mail-find --query "github" --folder "Github Notifications" --top 10 --json
```

Get one message by exact id:

```bash
python main.py mail-get --message-id "<graph-message-id>"
python main.py mail-get --message-id "<graph-message-id>" --json
```

Flag or unflag a message:

```bash
python main.py mail-flag --message-id "<graph-message-id>" --dry-run
python main.py mail-flag --message-id "<graph-message-id>" --json
python main.py mail-unflag --message-id "<graph-message-id>" --dry-run
python main.py mail-unflag --message-id "<graph-message-id>" --json
python main.py mail-complete-flag --message-id "<graph-message-id>" --dry-run
python main.py mail-complete-flag --message-id "<graph-message-id>" --json
```

Notes:
- Flagging a message should make it participate in Outlook flagged/Todo workflows.
- `mail-complete-flag` sets the message flag status to `complete` when Graph/mailbox behavior supports it.
- For live flag/unflag tests against the same message, do them sequentially rather than in parallel to avoid Graph concurrency/precondition errors.

Get a thread/conversation by conversation id:

```bash
python main.py thread-get --conversation-id "<graph-conversation-id>" --top 20
python main.py thread-get --conversation-id "<graph-conversation-id>" --top 20 --json
```

Notes:
- `mail-find` uses Graph `$search` for free-text retrieval, then applies optional client-side filters for `--from`, `--folder`, and `--days`.
- `thread-get` currently uses a bounded recent-message scan and filters client-side because direct Graph filtering on `conversationId` was unreliable in this environment.

Typical workflow:
1. `mail-find --query "something" --top 10`
2. copy the `message.id` or `conversationId`
3. use `mail-get` for the full message or `thread-get` for the conversation

Create a reply draft from a message id:

```bash
python main.py reply-draft --message-id "<graph-message-id>" --body "Thanks — got it." --dry-run
python main.py reply-draft --message-id "<graph-message-id>" --body "Thanks — got it." --json
```

Notes:
- `reply-draft` uses the triage mailbox and creates a Graph reply draft against the source message.
- The reply body you provide is prepended above the quoted original thread.
- With `--conversation-id`, it resolves the newest replyable inbound message in that conversation (not simply the newest message overall).

## 9) Read-only calendar commands

```bash
python main.py calendar-today --top 20
python main.py calendar-list --days 7 --top 20
python main.py calendar-list --days 7 --top 20 --json
```

Uses the **triage app-only client**.

## 10) Calendar write commands

Create:

```bash
python main.py calendar-add \
  --subject "Dentist appointment" \
  --start "2026-03-25T14:00:00+02:00" \
  --end "2026-03-25T15:00:00+02:00" \
  --location "Pretoria" \
  --body "Bring previous x-rays" \
  --dry-run
```

Update:

```bash
python main.py calendar-update \
  --event-id "<graph-event-id>" \
  --subject "Updated title" \
  --location "New location" \
  --dry-run
```

Delete:

```bash
python main.py calendar-delete \
  --event-id "<graph-event-id>" \
  --dry-run
```

Find events by subject text:

```bash
python main.py calendar-find \
  --query "Dentist" \
  --days 30 \
  --top 10
```

Uses the **triage app-only client**.

For live create/update/delete, remove `--dry-run`.
This requires `Calendars.ReadWrite` application permission on the triage app plus admin consent.

Typical workflow:
1. `calendar-find --query "Dentist" --days 30 --top 10`
2. copy the event ID
3. run `calendar-update` or `calendar-delete` with that ID

## 11) Contact commands

Read/search:

```bash
python main.py contacts-test-read --top 20
python main.py contacts-find --query "John" --top 10
python main.py contacts-find --query "someone@example.com" --top 10
python main.py contact-get --contact-id "<graph-contact-id>"
```

Write:

```bash
python main.py contacts-add \
  --name "OpenClaw Test Contact" \
  --email "user@example.com" \
  --mobile "+27 00 000 0000" \
  --company "OpenClaw Test" \
  --dry-run

python main.py contacts-update \
  --contact-id "<graph-contact-id>" \
  --mobile "+27 11 111 1111" \
  --dry-run

python main.py contacts-delete \
  --contact-id "<graph-contact-id>" \
  --dry-run
```

Uses the **triage app-only client**.

For live create/update, remove `--dry-run`.
Typical workflow:
1. `contacts-add` to create the contact
2. `contacts-find --query "OpenClaw Test Contact"` to confirm/find the ID
3. `contacts-update --contact-id ...` to modify it
4. ask before any live delete test

## 12) Task / To Do commands

```bash
python main.py tasks-lists --top 20
python main.py tasks-test-read --top 10
python main.py tasks-list --list-id "<todo-list-id>" --top 20
python main.py tasks-find --list-id "<todo-list-id>" --query "milk" --top 10
python main.py task-get --list-id "<todo-list-id>" --task-id "<task-id>"
python main.py task-get-raw --list-id "<todo-list-id>" --task-id "<task-id>"
python main.py tasks-add --list-id "<todo-list-id>" --title "Buy milk" --due-date "2026-03-23" --dry-run
python main.py tasks-update --list-id "<todo-list-id>" --task-id "<task-id>" --title "Buy oat milk" --dry-run
python main.py tasks-complete --list-id "<todo-list-id>" --task-id "<task-id>" --dry-run
python main.py tasks-delete --list-id "<todo-list-id>" --task-id "<task-id>" --dry-run
```

Uses the **triage app-only client**.
Requires `Tasks.ReadWrite` application permission plus admin consent on the triage app.

Task lookup + deletion notes:
- `task-get` and `task-get-raw` use a list-scan lookup by task ID because direct Graph `.../tasks/{id}` reads have been inconsistent in this environment.
- Microsoft To Do task delete requires fetching the current task ETag and sending `If-Match` on delete.
- The CLI handles this automatically.

## 13) Validated security outcome

Validated during setup:
- triage app mail read ✅
- triage app mail draft ✅
- triage app mail send ❌ blocked with 403 (expected)
- triage app calendar read ✅
- triage app calendar create ✅
- triage app calendar update ✅
- triage app calendar delete ✅
- triage app calendar find ✅
- triage app contacts read ✅
- triage app contacts find ✅
- triage app contact get ✅
- triage app contacts create ✅
- triage app contacts update ✅
- triage app contacts delete ✅
- shared app read ✅
- shared app draft ✅
- shared app send ✅

## Linting / type checks

```bash
pip install -r requirements-dev.txt
ruff check .
mypy .
```

## File layout

- `email_assistant/config.py` – env/config
- `email_assistant/auth.py` – app-only MSAL auth
- `email_assistant/graph_client.py` – Graph API wrapper
- `email_assistant/pipeline.py` – classify/summarize/draft generation
- `main.py` – CLI entrypoint
