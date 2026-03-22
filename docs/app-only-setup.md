# App-only setup (validated default)

This guide describes the **validated Microsoft 365 setup** for running the email assistant as an unattended service.

Goals:
- keep **tenant-specific values and credentials out of git**
- keep the setup **repeatable**
- follow Microsoft's current direction:
  - **app-only auth**
  - **certificate-based auth**
  - **Exchange Online RBAC for Applications**
  - **least privilege**

---

## Validated architecture

Use **two app registrations**.

### App A — mailbox triage app
Purpose:
- read mail in a user's mailbox
- create/update drafts in that user's mailbox
- **must not send mail**

Required Graph application permission:
- `Mail.ReadWrite`

Required Exchange App RBAC role:
- `Application Mail.ReadWrite`

### App B — shared mailbox app
Purpose:
- fully operate on a shared mailbox
- read/write/send from the shared mailbox only

Required Graph application permissions:
- `Mail.ReadWrite`
- `Mail.Send`

Required Exchange App RBAC roles:
- `Application Mail.ReadWrite`
- `Application Mail.Send`

Why split apps?
- lower blast radius
- easier audit and troubleshooting
- cleaner least-privilege boundaries

---

## Important security rule

You need **both** of these layers:

1. **Graph application permissions with admin consent**
2. **Exchange App RBAC scope + role assignment**

Exchange scoping does **not** replace Graph admin consent.

Think of it like:
- Graph app permission + admin consent = the app may request this class of access
- Exchange App RBAC = but only for these mailbox resources

---

## Mailbox scoping model

Do **not** rely on tenant-wide mailbox access.

Scope access with **Exchange Online RBAC for Applications**.

Recommended mailbox layout for this project:
- App A scoped to the user's mailbox(es) only
- App B scoped to the shared mailbox only

Recommended scoping method for this repo:
- use **custom mailbox attributes**
- create **management scopes** from those attributes

Example:
- triage mailbox(es): `CustomAttribute10 = AIAssistTriage`
- shared mailbox(es): `CustomAttribute10 = AIAssistShared`

Prefer **App RBAC** for new setups.

---

## Prerequisites

- Microsoft 365 tenant admin access
- Exchange Online admin access
- Entra admin consent capability for Graph application permissions
- Exchange Online PowerShell available to the admin performing setup

---

## Variables-first setup approach

For easiest copy/paste, define variables first in PowerShell and reuse them throughout the setup.

See:
- `docs/admin-runbook.md`

That runbook provides:
- variables-first command blocks
- service principal creation examples
- mailbox attribute stamping
- management scope creation and validation
- role assignment examples
- authorization test examples

---

## Step 1 — Create the app registrations

Create two app registrations in Entra ID:

1. `ai-assist-mail-triage`
2. `ai-assist-shared-mailbox`

Record for each app:
- Tenant ID
- Application (client) ID
- Object ID / service principal object ID

Store these in `.env` on the automation host. Do **not** commit them.

Example env variables:

```env
TRIAGE_AZURE_TENANT_ID=
TRIAGE_AZURE_CLIENT_ID=
TRIAGE_SERVICE_PRINCIPAL_OBJECT_ID=

SHARED_AZURE_TENANT_ID=
SHARED_AZURE_CLIENT_ID=
SHARED_SERVICE_PRINCIPAL_OBJECT_ID=
```

---

## Step 2 — Generate certificates

Create one certificate pair per app.

Example with OpenSSL:

```bash
mkdir -p secrets/certs
cd secrets/certs

openssl req -x509 -newkey rsa:4096 \
  -keyout ai-assist-mail-triage.key.pem \
  -out ai-assist-mail-triage.cert.pem \
  -sha256 -days 365 -nodes \
  -subj "/CN=ai-assist-mail-triage"

openssl req -x509 -newkey rsa:4096 \
  -keyout ai-assist-shared-mailbox.key.pem \
  -out ai-assist-shared-mailbox.cert.pem \
  -sha256 -days 365 -nodes \
  -subj "/CN=ai-assist-shared-mailbox"
```

Upload the **public certificate** to the matching app registration.

Keep the **private key** only on the automation host.

Suggested env variables:

```env
TRIAGE_CERT_PATH=/absolute/path/to/ai-assist-mail-triage.cert.pem
TRIAGE_KEY_PATH=/absolute/path/to/ai-assist-mail-triage.key.pem
TRIAGE_CERT_THUMBPRINT=

SHARED_CERT_PATH=/absolute/path/to/ai-assist-shared-mailbox.cert.pem
SHARED_KEY_PATH=/absolute/path/to/ai-assist-shared-mailbox.key.pem
SHARED_CERT_THUMBPRINT=
```

---

## Step 3 — Add Graph application permissions

### App A — `ai-assist-mail-triage`
Add:
- `Mail.ReadWrite` (**Application**)

Do **not** add:
- `Mail.Send`

### App B — `ai-assist-shared-mailbox`
Add:
- `Mail.ReadWrite` (**Application**)
- `Mail.Send` (**Application**)

Then grant **admin consent**.

This is mandatory.

---

## Step 4 — Build management scopes from mailbox attributes

Use mailbox attributes + management scopes.

Example approach:

```powershell
$TriageMailbox = "user@yourdomain.com"
$SharedMailbox = "shared@example.com"
$TriageScopeTag = "AIAssistTriage"
$SharedScopeTag = "AIAssistShared"
$TriageScopeName = "AI-Assist-Triage-Scope"
$SharedScopeName = "AI-Assist-Shared-Scope"

Set-Mailbox $TriageMailbox -CustomAttribute10 $TriageScopeTag
Set-Mailbox $SharedMailbox -CustomAttribute10 $SharedScopeTag

New-ManagementScope -Name $TriageScopeName -RecipientRestrictionFilter "CustomAttribute10 -eq '$TriageScopeTag'"
New-ManagementScope -Name $SharedScopeName -RecipientRestrictionFilter "CustomAttribute10 -eq '$SharedScopeTag'"
```

Validate matches before role assignment.

---

## Step 5 — Register the apps in Exchange Online

Create Exchange service principal representations for the apps.

See exact variables-first examples in:
- `docs/admin-runbook.md`

---

## Step 6 — Assign RBAC application roles

### Triage app
Assign:
- `Application Mail.ReadWrite`
Scoped to:
- triage scope only

### Shared mailbox app
Assign:
- `Application Mail.ReadWrite`
- `Application Mail.Send`
Scoped to:
- shared scope only

See exact variables-first examples in:
- `docs/admin-runbook.md`

---

## Step 7 — Host-side `.env` layout

Keep all environment-specific values in `.env`.

Example skeleton:

```env
TRIAGE_AZURE_TENANT_ID=
TRIAGE_AZURE_CLIENT_ID=
TRIAGE_SERVICE_PRINCIPAL_OBJECT_ID=
TRIAGE_CERT_PATH=
TRIAGE_KEY_PATH=
TRIAGE_CERT_THUMBPRINT=
TRIAGE_MAILBOX_USER_ID=
TRIAGE_SCOPE_NAME=AI-Assist-Triage-Scope
TRIAGE_SCOPE_TAG=AIAssistTriage

SHARED_AZURE_TENANT_ID=
SHARED_AZURE_CLIENT_ID=
SHARED_SERVICE_PRINCIPAL_OBJECT_ID=
SHARED_CERT_PATH=
SHARED_KEY_PATH=
SHARED_CERT_THUMBPRINT=
SHARED_MAILBOX_USER_ID=
SHARED_FROM_ADDRESS=
SHARED_SCOPE_NAME=AI-Assist-Shared-Scope
SHARED_SCOPE_TAG=AIAssistShared

ALLOW_SEND=false
POLL_LOOKBACK_MINUTES=60
TOP_N=15
DATA_DIR=/path/to/email-assistant/data
```

---

## Step 8 — Validation order

Validate in this order:

1. triage app can list messages in the intended user mailbox
2. shared app can list messages in the shared mailbox
3. triage app can create a draft in that user mailbox
4. shared app can create a draft in the shared mailbox
5. triage app send attempt fails (expected)
6. shared app send dry-run looks correct
7. shared app live send succeeds

Use:
- `docs/validation-checklist.md`

---

## Validated results for this repo

Validated during setup:
- triage app mail read ✅
- triage app mail draft ✅
- triage app mail send ❌ blocked with 403 (expected)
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
- triage app tasks find ✅
- triage app tasks update ✅
- triage app tasks complete ✅
- triage app tasks delete ✅
- triage app task-get helper ✅
- triage app task-get-raw helper ✅
- Note: direct Graph task-by-id reads looked intermittently inconsistent during development, but a timed probe did not reproduce the issue reliably; CLI task-get helpers currently use a safer list-scan lookup.
- shared app read ✅
- shared app draft ✅
- shared app send ✅

---

## Troubleshooting

### 403 on mailbox read
Usually one of these:
- missing Graph `Mail.ReadWrite` application permission
- Graph admin consent not granted
- missing Exchange `Application Mail.ReadWrite` role assignment
- mailbox does not match the intended management scope

Checks:
- confirm app registration has `Mail.ReadWrite` (**Application**)
- confirm **Grant admin consent** was completed
- confirm `Test-ServicePrincipalAuthorization` shows the expected mailbox in scope
- confirm `Get-ManagementRoleAssignment` includes `Application Mail.ReadWrite`

### 403 on send
Usually one of these:
- missing Graph `Mail.Send` application permission
- Graph admin consent not granted
- missing Exchange `Application Mail.Send` role assignment
- attempting to send with the triage app instead of the shared-mailbox app

Checks:
- confirm app registration has `Mail.Send` (**Application**)
- confirm **Grant admin consent** was completed
- confirm `Get-ManagementRoleAssignment` includes `Application Mail.Send`
- confirm the shared mailbox app is being used for the send path

### App-only auth failed
Usually one of these:
- wrong certificate thumbprint
- wrong certificate uploaded to Entra
- wrong key path or cert path
- PEM contents not matching the uploaded public certificate

Checks:
- verify `.env` paths are correct
- verify the uploaded public cert matches the local private key
- verify the thumbprint matches the uploaded cert in Entra
- verify key file permissions and readability on the host

### Authorization test passes but Graph still fails
Usually one of these:
- Graph admin consent was not granted
- Graph permissions changed recently and propagation has not completed yet
- the app has Exchange scope but not the corresponding Graph application permission

Checks:
- re-check app permissions in Entra
- re-check admin consent status
- wait a short while after permission changes and retry

### Read works, send fails
This usually means:
- `Mail.ReadWrite` is present
- but `Mail.Send` is missing either in Graph permissions or Exchange App RBAC assignment

### Shared mailbox read returns 0 messages
This is not necessarily an error.
It may simply mean the shared mailbox inbox is empty.

## Operational recommendations

- Prefer **certificate auth** over client secrets for unattended use
- Rotate certificates before expiry
- Keep private keys in a restricted directory (owner-only)
- Use separate apps for triage and shared-mailbox send to reduce blast radius
- Keep `.env`, private keys, and token/cache files out of git
- Document mailbox scope decisions clearly for future admins
