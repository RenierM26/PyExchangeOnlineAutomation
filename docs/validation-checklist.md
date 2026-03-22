# Validation checklist

Use this checklist after the tenant admin setup is complete.

Goal:
- validate **only** the intended mailbox access
- catch over-permissioning early
- keep testing easy and low-risk

---

## Environment readiness

- [ ] `.env` populated locally with tenant/app/cert/mailbox values
- [ ] cert and key files exist on host
- [ ] private key permissions restricted
- [ ] app registrations created
- [ ] Graph application permissions granted
- [ ] admin consent granted
- [ ] Exchange service principals created
- [ ] Exchange App RBAC scopes created
- [ ] role assignments scoped to intended mailbox set only

---

## Triage app validation

Target outcome:
- can read and draft in allowed user mailbox
- cannot send
- cannot access unauthorized mailbox

Pre-check:
- [ ] `Test-ServicePrincipalAuthorization -Identity $TriageAppId -Resource $TriageMailbox` succeeds
- [ ] `Test-ServicePrincipalAuthorization -Identity $TriageAppId -Resource $SharedMailbox` is denied

### Positive tests
- [ ] acquire Graph app-only token successfully
- [ ] list messages in allowed user mailbox
- [ ] create draft in allowed user mailbox
- [ ] update draft in allowed user mailbox
- [ ] list calendar events in allowed user mailbox
- [ ] create calendar event in allowed user mailbox (if `Calendars.ReadWrite` is enabled)
- [ ] update calendar event in allowed user mailbox (if `Calendars.ReadWrite` is enabled)
- [ ] delete calendar event in allowed user mailbox (if `Calendars.ReadWrite` is enabled)
- [ ] list contacts in allowed user mailbox
- [ ] create contact in allowed user mailbox (if `Contacts.ReadWrite` is enabled)
- [ ] update contact in allowed user mailbox (if `Contacts.ReadWrite` is enabled)
- [ ] delete contact in allowed user mailbox (if `Contacts.ReadWrite` is enabled)
- [ ] list contacts in allowed user mailbox
- [ ] create contact in allowed user mailbox (if `Contacts.ReadWrite` is enabled)
- [ ] update contact in allowed user mailbox (if `Contacts.ReadWrite` is enabled)
- [ ] delete contact in allowed user mailbox (if `Contacts.ReadWrite` is enabled)

### Negative tests
- [ ] send attempt fails with 403 for triage app
- [ ] access to shared mailbox via triage app is denied
- [ ] access to an unrelated mailbox is denied

---

## Shared mailbox app validation

Target outcome:
- can read/write/send in shared mailbox only
- cannot access unrelated user mailboxes

Pre-check:
- [ ] `Test-ServicePrincipalAuthorization -Identity $SharedAppId -Resource $SharedMailbox` succeeds
- [ ] `Test-ServicePrincipalAuthorization -Identity $SharedAppId -Resource $TriageMailbox` is denied

### Positive tests
- [ ] acquire Graph app-only token successfully
- [ ] list messages in shared mailbox
- [ ] create draft in shared mailbox
- [ ] send dry-run looks correct
- [ ] send test email from shared mailbox
- [ ] sent item behavior confirmed

### Negative tests
- [ ] access to unrelated user mailbox is denied
- [ ] access to triage mailbox is denied unless intentionally granted

---

## Safety checks

- [ ] no secret material committed to git
- [ ] `.env` remains ignored
- [ ] private key not world-readable
- [ ] no unnecessary Graph permissions present
- [ ] no tenant-wide mailbox access granted without documented reason

---

## Recommended test order

1. authorization tests in Exchange
2. token acquisition
3. mailbox read
4. draft create
5. negative send test for triage app
6. shared send dry-run
7. live send test last

---

## Record outcomes

As you validate, record:
- date tested
- tenant admin/operator
- exact mailbox tested
- exact error message when a negative test is expected
- exact error message for any unexpected failure

Suggested private notes format:

```text
Date:
Tester:
Tenant:
App:
Mailbox:
Action:
Expected:
Actual:
Notes:
```

---

## Validated current status in this repo

Validated during setup:
- triage app mail read ✅
- triage app mail draft ✅
- triage app mail send ❌ blocked with `403 Forbidden` (expected)
- triage app calendar read ✅
- triage app calendar create ✅
- triage app calendar update ✅
- triage app calendar delete ✅
- triage app contacts read ✅
- triage app contacts create ✅
- triage app contacts update ✅
- triage app contacts delete ✅
- triage app tasks list/read ✅
- triage app tasks add ✅
- triage app tasks update ✅
- triage app tasks complete ✅
- triage app tasks delete ✅
- triage app task-get helper ✅
- triage app task-get-raw helper ✅
- shared app read ✅
- shared app draft ✅
- shared app send ✅

Observed task-read behavior note:
- We saw intermittent inconsistency during development where direct Graph task-id reads appeared to disagree with list results immediately after create/delete.
- A timed follow-up probe did **not** reliably reproduce the issue: direct `GET /todo/lists/{list_id}/tasks/{task_id}` returned `200` immediately and after short delays, and list results matched.
- Because the inconsistency was intermittent, the CLI keeps the safer `task-get` / `task-get-raw` list-scan fallback for now.
- If this reappears, capture both the direct GET result and the list response in the same run before assuming the task state is wrong.

Important lesson captured during setup:
- Exchange App RBAC scoping alone is **not enough**
- Graph **application permissions + admin consent** are still required
