# Tenant admin runbook

This runbook is for the Microsoft 365 / Entra / Exchange admin who is setting up the email assistant for unattended, least-privilege use.

This document is intentionally written so that:
- **tenant-specific values stay out of git**
- operators can copy values into `.env`
- the runtime uses **certificate-based app-only auth**
- the setup uses **Exchange Online RBAC for Applications**

> Use this together with `docs/app-only-setup.md`.

---

## Before you start

You should know:
- the target user mailbox UPN for triage/drafts
- the target shared mailbox UPN for send/read/write
- who will hold the private keys on the automation host
- who is responsible for certificate rotation

For this project, the likely targets are:
- triage mailbox: the user's mailbox
- shared mailbox: `shared@example.com`

---

## Security decisions to keep

Recommended:
- **two app registrations**
- **certificate-based auth**
- **Graph application permissions only**
- **App RBAC mailbox scoping**
- **private keys only on the automation host**
- **no tenant-wide mailbox access**
- **no committed credentials/certs/secrets**
- **custom mailbox attributes + management scopes** for mailbox scoping

Avoid if possible:
- long-lived client secrets
- broad mailbox access without scope restriction
- storing secrets in repo files
- relying on legacy Application Access Policies for new setups

---

## Step 0 — Set variables first

Use variables so the rest of the commands can be copy/pasted more safely.

```powershell
# App display names
$TriageAppDisplayName = "ai-assist-mail-triage"
$SharedAppDisplayName = "ai-assist-shared-mailbox"

# App IDs and service principal object IDs from Entra app registrations
$TriageAppId = "<TRIAGE_APP_ID>"
$TriageSpObjectId = "<TRIAGE_SERVICE_PRINCIPAL_OBJECT_ID>"
$SharedAppId = "<SHARED_APP_ID>"
$SharedSpObjectId = "<SHARED_SERVICE_PRINCIPAL_OBJECT_ID>"

# Mailbox targets
$TriageMailbox = "user@yourdomain.com"
$SharedMailbox = "shared@example.com"
$SharedFromAddress = "shared@example.com"

# Custom-attribute values used for management scopes
$TriageScopeTag = "AIAssistTriage"
$SharedScopeTag = "AIAssistShared"

# Management scope names
$TriageScopeName = "AI-Assist-Triage-Scope"
$SharedScopeName = "AI-Assist-Shared-Scope"

# RBAC role names
$TriageRole = "Application Mail.ReadWrite"
$SharedReadWriteRole = "Application Mail.ReadWrite"
$SharedSendRole = "Application Mail.Send"
```

Use those same values later in `.env` on the automation host.

---

## Step 1 — Create app registrations

Create two app registrations:

- `ai-assist-mail-triage`
- `ai-assist-shared-mailbox`

Record for each app:
- Tenant ID
- Application (client) ID
- Service principal object ID

Suggested mapping to `.env`:

```env
TRIAGE_AZURE_TENANT_ID=<tenant-guid>
TRIAGE_AZURE_CLIENT_ID=<app-guid>
TRIAGE_SERVICE_PRINCIPAL_OBJECT_ID=<service-principal-object-guid>
TRIAGE_MAILBOX_USER_ID=<user-mailbox-upn>

SHARED_AZURE_TENANT_ID=<tenant-guid>
SHARED_AZURE_CLIENT_ID=<app-guid>
SHARED_SERVICE_PRINCIPAL_OBJECT_ID=<service-principal-object-guid>
SHARED_MAILBOX_USER_ID=shared@example.com
SHARED_FROM_ADDRESS=shared@example.com
```

---

## Step 2 — Generate and upload certificates

Generate one certificate pair per app on a secure machine.

Example:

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

Upload the public cert to the matching Entra app registration.

Store the private key securely on the automation host and set owner-only permissions.

Example host-side permissions:

```bash
chmod 600 /path/to/*.key.pem
chmod 644 /path/to/*.cert.pem
```

Populate `.env` with final paths and thumbprints.

---

## Step 3 — Add Graph application permissions

### App: `ai-assist-mail-triage`
Add Graph **Application** permission:
- `Mail.ReadWrite`

Do **not** add `Mail.Send`.

### App: `ai-assist-shared-mailbox`
Add Graph **Application** permissions:
- `Mail.ReadWrite`
- `Mail.Send`

Then grant **admin consent**.

This is mandatory.

---

## Step 4 — Connect to Exchange Online PowerShell

```powershell
Connect-ExchangeOnline
```

---

## Step 5 — Create Exchange service principals

Create Exchange representations for both apps:

```powershell
New-ServicePrincipal -AppId $TriageAppId -ObjectId $TriageSpObjectId -DisplayName $TriageAppDisplayName
New-ServicePrincipal -AppId $SharedAppId -ObjectId $SharedSpObjectId -DisplayName $SharedAppDisplayName
```

Verify:

```powershell
Get-ServicePrincipal | Where-Object { $_.AppId -in @($TriageAppId, $SharedAppId) } |
    Format-Table DisplayName,AppId,ObjectId
```

---

## Step 6 — Stamp mailbox attributes for scope targeting

Assign mailbox tags:

```powershell
Set-Mailbox $TriageMailbox -CustomAttribute10 $TriageScopeTag
Set-Mailbox $SharedMailbox -CustomAttribute10 $SharedScopeTag
```

Verify:

```powershell
Get-Mailbox $TriageMailbox | Format-List DisplayName,PrimarySmtpAddress,CustomAttribute10
Get-Mailbox $SharedMailbox | Format-List DisplayName,PrimarySmtpAddress,CustomAttribute10
```

---

## Step 7 — Create management scopes

Create management scopes using those custom attributes:

```powershell
New-ManagementScope -Name $TriageScopeName -RecipientRestrictionFilter "CustomAttribute10 -eq '$TriageScopeTag'"
New-ManagementScope -Name $SharedScopeName -RecipientRestrictionFilter "CustomAttribute10 -eq '$SharedScopeTag'"
```

Verify scopes:

```powershell
Get-ManagementScope $TriageScopeName | Format-List Name,RecipientRestrictionFilter
Get-ManagementScope $SharedScopeName | Format-List Name,RecipientRestrictionFilter
```

Verify scope matches:

```powershell
Get-EXOMailbox -ResultSize Unlimited -Filter "CustomAttribute10 -eq '$TriageScopeTag'" |
    Select-Object DisplayName,PrimarySmtpAddress,RecipientTypeDetails

Get-EXOMailbox -ResultSize Unlimited -Filter "CustomAttribute10 -eq '$SharedScopeTag'" |
    Select-Object DisplayName,PrimarySmtpAddress,RecipientTypeDetails
```

Expected result:
- triage scope returns only the allowed user mailbox(es)
- shared scope returns only the shared mailbox(es)

---

## Step 8 — Assign RBAC app roles

Verify the roles exist:

```powershell
Get-ManagementRole | Where-Object {
    $_.Name -in @(
        $TriageRole,
        $SharedReadWriteRole,
        $SharedSendRole
    )
} | Format-Table Name,RoleType
```

If needed, inspect available application mail roles:

```powershell
Get-ManagementRole | Where-Object { $_.Name -like "Application Mail*" } |
    Sort-Object Name |
    Format-Table Name,RoleType
```

Create role assignments:

```powershell
New-ManagementRoleAssignment `
  -Name "AI-Assist-Triage-MailReadWrite" `
  -App $TriageAppId `
  -Role $TriageRole `
  -CustomResourceScope $TriageScopeName

New-ManagementRoleAssignment `
  -Name "AI-Assist-Shared-MailReadWrite" `
  -App $SharedAppId `
  -Role $SharedReadWriteRole `
  -CustomResourceScope $SharedScopeName

New-ManagementRoleAssignment `
  -Name "AI-Assist-Shared-MailSend" `
  -App $SharedAppId `
  -Role $SharedSendRole `
  -CustomResourceScope $SharedScopeName
```

Verify assignments:

```powershell
Get-ManagementRoleAssignment | Where-Object {
    $_.Name -in @(
        "AI-Assist-Triage-MailReadWrite",
        "AI-Assist-Shared-MailReadWrite",
        "AI-Assist-Shared-MailSend"
    )
} | Format-Table Name,Role,RoleAssigneeName,CustomResourceScope,RoleAssigneeType
```

---

## Step 9 — Authorization tests

Run authorization tests before app-code testing:

```powershell
Test-ServicePrincipalAuthorization -Identity $TriageAppId -Resource $TriageMailbox
Test-ServicePrincipalAuthorization -Identity $SharedAppId -Resource $SharedMailbox
Test-ServicePrincipalAuthorization -Identity $TriageAppId -Resource $SharedMailbox
Test-ServicePrincipalAuthorization -Identity $SharedAppId -Resource $TriageMailbox
```

Expected result:
- triage app authorized for triage mailbox
- shared app authorized for shared mailbox
- cross-scope tests denied

---

## Step 10 — Operator handoff

Once Entra + Exchange setup is complete, hand these values to the automation operator for `.env` only:

- tenant IDs
- app/client IDs
- service principal object IDs
- cert thumbprints
- mailbox UPNs
- custom scope tag values
- management scope names
- private key and cert file paths on the host

Suggested `.env` entries:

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
SHARED_MAILBOX_USER_ID=shared@example.com
SHARED_FROM_ADDRESS=shared@example.com
SHARED_SCOPE_NAME=AI-Assist-Shared-Scope
SHARED_SCOPE_TAG=AIAssistShared
```

Do not hand over unnecessary admin secrets.

---

## Validated outcomes for this project

Validated during setup:
- triage app read ✅
- triage app draft ✅
- triage app send ❌ blocked with 403 (expected)
- shared app read ✅
- shared app draft ✅
- shared app send ✅

---

## Rollback / break-glass notes

If anything behaves too broadly:
- remove or disable the app role assignment first
- then remove Graph admin consent if needed
- then remove Exchange service principal mapping if decommissioning
- rotate/revoke the certificate if compromise is suspected
