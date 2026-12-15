# Safety and resource ownership

Cloudflare Gateway Ops uses the Cloudflare Zero Trust Gateway API. Its normal scheduled task makes changes to the managed HaGeZi Pro++ policy and the custom lists owned by this project.

## What is managed

The updater manages the DNS policy named `Hagezi Pro++` and lists using the `Hagezi_Pro++_List_` prefix that carry a recognized ownership description.

The project recognizes descriptions created by both Cloudflare Gateway Ops and its predecessor, Cloudflare Gateway Adblock Updater. This compatibility is intentional: it allows an installation migrated from the predecessor to continue updating and cleaning up its own resources.

A matching list name alone is not enough to prove ownership. Lists without a recognized ownership description are left untouched.

## Other policies and lists

- Policies other than the managed policy are not edited or reordered.
- Manually created lists are not maintained by the updater.
- Cleanup checks references from other policies and skips lists still used elsewhere.
- The updater fails closed before mutation if a list it needs to patch is also referenced by another policy. It does not try to rewrite shared list contents.
- If the managed policy cannot be deleted, cleanup does not proceed to delete the list data underneath it.

## Scheduled write operation

The scheduled `update` task can create, update, or remove entries in the project's managed lists and can update its managed DNS policy. It is the only routine scheduled task that changes production Gateway configuration.

## Dry-run preview

Choose `dry_run` in the manual maintenance workflow to calculate the updater's proposed changes before applying them. It reads the current policies and lists, downloads and validates the upstream source, calculates list patches and capacity needs, and records which empty lists would be removed and how the managed policy would change.

Dry-run mode is enforced inside both the synchronous and asynchronous Cloudflare request wrappers. Every method other than GET, HEAD, and OPTIONS is rejected before the Cloudflare request helper is called. The preview writes only a local JSON report, which GitHub Actions uploads as an artifact. No Cloudflare list or policy is created, edited, or deleted.

The manual workflow defaults to `dry_run`. Review its `gateway-dry-run-plan` artifact before choosing the real `update` task. The preview is a snapshot: Gateway state or the upstream source may change between preview and update.

If a policy update fails after list changes, the updater attempts to restore the previous managed policy first. It only compensates list patches and removes newly-created lists after the previous policy state is confirmed. If policy restoration cannot be confirmed, it preserves list data and stops for manual reconciliation.

The weekly audit and inventory tasks are read-only when `probe_count=0`.

## Account capacity detection

The first-run **Start Cloudflare Protection** workflow performs two bounded, temporary account-capacity checks before it selects a HaGeZi tier:

- The list-count probe can create up to 101 uniquely named empty Gateway lists. This is enough to confirm the documented 100-list default when Cloudflare rejects the next create request. If all 101 are accepted, the report records only the capacity proven so far; it does not claim that this is the account's maximum.
- The entry-capacity probe creates one unreferenced temporary DOMAIN list and adds synthetic names under the reserved `.invalid` domain, testing up to 10,000 entries. The probe records an exact maximum only when Cloudflare explicitly rejects the next entry as a capacity limit. Otherwise it records the verified minimum.

Both probes delete only the temporary resources they created and verify cleanup. The setup will not apply the production blocklist or enable scheduled maintenance unless both cleanups are confirmed. The derived values are saved in `.github/gateway-ops-setup.json` only after the managed policy passes its final audit. The file contains no Cloudflare credentials.

Inspect the generated `gateway_quota_report.json` and `gateway_entry_capacity_report.json` artifacts if a probe fails. If cleanup is unverified, locate the resource by the unique temporary name and ID in the report, confirm that it is not referenced by a policy, and remove only that specific temporary resource before retrying.

The optional manual capacity workflows remain available for later investigation. They also create temporary resources and require cleanup verification.

## Before using cleanup

The cleanup workflow is an uninstall tool. It can delete the managed HaGeZi Pro++ policy and eligible project-owned lists. Do not schedule it. Run it only when you intentionally want to remove this project's resources.

## Fail-closed behavior

The shared authenticated API client accepts only HTTPS requests to `api.cloudflare.com` under `/client/v4/`; arbitrary absolute URLs are rejected before a request is sent. The updater validates its downloaded source, checks unexpected source reductions, checks projected list usage, verifies policy references, and stops on API or validation failures. Do not increase limits or disable source checks merely to bypass an error.
