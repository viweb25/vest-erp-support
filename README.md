# Vest Support

Vest Support runs on a separate Frappe site. Install the version-16 Vest Apps dependencies and this app on the Support Bench. The Support site owns subscriptions, plans and workspace registrations.

## Install or migrate a control site

Use the same tested Frappe, ERPNext, HRMS, CRM and `company_erp` releases as the client deployment.
Install those apps before Support. Set `vest_control_site` on the intended Support site. Build
assets, migrate and restart the Bench processes as part of the release. The dashboard opens at
`/desk/vest-support` for Support System Managers.

```bash
bench --site <support-site> set-config -p vest_control_site 1
bench --site <support-site> install-app vest_support
bench --site <support-site> migrate
bench build --app vest_support
```

For an existing control site, back up its database, site configuration and files. Restore them
on the dedicated Support Bench, then install `vest_support` against that copy. Frappe transfers
ownership of the Support DocTypes and Page to the Vest Support module using their existing names.
Client, plan, payment and override rows retain their table names. Keep the original Bench
available until the migrated records and policies have been verified. Leave `company_erp`
installed on the Support site for shared metadata and Desk branding.

## Connect client sites

Set `vest_workspace_sync_keys` in the Support site's protected site configuration. It maps each
registered site name to the lowercase SHA-256 digest of its unique `secrets.token_urlsafe(32)`
key. In the client site configuration, set `vest_support_url` to the Support HTTPS origin and
`vest_support_sync_key` to that site's plaintext key from your secret store. Set
`vest_support_workspace` when the registered public hostname differs from the Frappe site name.
Run `bench --site <client-site> execute company_erp.support_connector.sync` and check **Last applied**
in the matching Support client form. The client scheduler repeats the sync every five minutes.

Requests use the `X-Vest-Workspace` and `X-Vest-Sync-Key` headers. The connector rejects redirects
and uses TLS certificate validation. Do not include either site configuration or a request's key
header in logs, repositories or support tickets. Support staff use separate Frappe accounts and
sessions from the client sites.

Activity synchronization is optional. Enable `vest_support_share_people` on the client and
include its hostname in the Support site's `vest_workspace_people_sites` array. Supported fields
are email, full name, enabled status, last login and last activity. Install a workspace through
your usual Bench provisioning process and register it in Support. Existing self-service
provisioning also works in same-Bench mode when explicitly enabled with
`vest_support_same_bench` and configured with its own database provisioning and mail settings.

## Verify the connection

Run `bench --site <support-site> run-tests --app vest_support` on an isolated test site.
A successful client pull returns `applied: true` and a policy revision. The Support client form
shows **Last applied** after the client persists and acknowledges the policy. An invalid tenant
credential returns HTTP 401. An acknowledgment for a superseded policy returns HTTP 409. During
an outage the workspace enforces the policy it last stored, including its expiration date.

Use a different hostname for the optional public shared entry page. That hostname serves
workspace lookup and sign-up. Send connector traffic to the staff Support HTTPS origin.
