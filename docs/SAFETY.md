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

## Active capacity tests

The optional list-count test temporarily creates empty Gateway lists. The entry-capacity test creates one temporary DOMAIN list and adds synthetic names under the reserved `.invalid` domain. Both are manual operations.

Always inspect the generated report and make sure cleanup was confirmed. If cleanup failed, locate the resource by the unique temporary name in the report and remove that specific resource after confirming it is not referenced by a policy.

## Before using cleanup

The cleanup workflow is an uninstall tool. It can delete the managed HaGeZi Pro++ policy and eligible project-owned lists. Do not schedule it. Run it only when you intentionally want to remove this project's resources.

## Fail-closed behavior

The shared authenticated API client accepts only HTTPS requests to `api.cloudflare.com` under `/client/v4/`; arbitrary absolute URLs are rejected before a request is sent. The updater validates its downloaded source, checks unexpected source reductions, checks projected list usage, verifies policy references, and stops on API or validation failures. Do not increase limits or disable source checks merely to bypass an error.
