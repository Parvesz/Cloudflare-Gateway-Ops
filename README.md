# Cloudflare Gateway Ops

[![Tests](https://github.com/Parvesz/Cloudflare-Gateway-Ops/actions/workflows/tests.yml/badge.svg)](https://github.com/Parvesz/Cloudflare-Gateway-Ops/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Use this template](https://img.shields.io/badge/Use%20this%20template-GitHub-2ea44f?logo=github)](https://github.com/Parvesz/Cloudflare-Gateway-Ops/generate)

**One toolkit for maintaining Cloudflare Zero Trust Gateway.**

Create an independent copy in your own GitHub account with **[Use this template](https://github.com/Parvesz/Cloudflare-Gateway-Ops/generate)**. Each installation uses its own GitHub Actions secrets and its own Cloudflare account credentials; this repository does not share or transfer secrets.

Cloudflare Gateway Ops keeps the HaGeZi Pro++ domain blocklist synchronized with your Cloudflare Gateway DNS filtering setup. It also includes policy checks, list inventory, capacity checks, and a carefully scoped cleanup tool.

> **You do not need to know Python, install Python, or run commands on your computer.** Set up the repository once and add two Cloudflare details to GitHub. GitHub Actions handles the maintenance; in template-created repositories, scheduled write operations start only after you explicitly enable them.

## What it does

- **Blocklist synchronization** — downloads the HaGeZi Pro++ only-domains list, validates it, normalizes domains, removes duplicates, and synchronizes the required entries to Cloudflare.
- **Managed DNS policy** — maintains the project's `Hagezi Pro++` DNS policy and the lists it owns.
- **Dry-run preview** — calculates the proposed list, entry, quota, and policy changes without sending any Cloudflare write requests; saves a JSON report as a GitHub Actions artifact.
- **Safe updates** — checks source size, guards against unexpectedly large list reductions, checks projected list usage, verifies policy references, and applies changes only when needed.
- **Gateway audit** — checks the managed policy, its list references, and selected logging/privacy settings without changing them.
- **List inventory and quota check** — reports how many Gateway lists exist. Read-only mode is the default; a temporary list-count test is an optional manual action.
- **Entry-capacity test** — checks how many entries a temporary, unreferenced DOMAIN list can hold. It uses synthetic `.invalid` names and attempts to remove the temporary list afterward.
- **Scoped cleanup** — removes only resources identified as belonging to this project, and protects lists still referenced by another Gateway policy.
- **Automated tests** — GitHub Actions checks the project on supported Python versions whenever code is changed.

## What it does not do

Cloudflare Gateway Ops does not install a DNS server, VPN, browser extension, or application on your computer or router. It does not run a separate filtering service.

The filtering happens in **your Cloudflare Zero Trust Gateway account**. This repository only maintains the Gateway DNS policy and custom lists through Cloudflare's API.

The automatic updater currently manages **HaGeZi Pro++ only**. It does not automatically merge unrelated blocklists or manage policies and lists that you created yourself.

## Set it up (no coding required)

You only need a GitHub account, a Cloudflare account with Gateway access, and a Cloudflare API token.

### First: create your own repository

1. Click **[Use this template](https://github.com/Parvesz/Cloudflare-Gateway-Ops/generate)**.
2. Choose your GitHub account as the owner and enter a repository name.
3. Select **Create repository from template**.
4. Open the new repository and continue with the setup below. The new repository is independent: it does not receive this project's Cloudflare secrets, variables, or access to the maintainer's Cloudflare account.

If GitHub asks you to enable Actions, enable them before running the workflows.

### 1. Create a Cloudflare API token

1. Open the [Cloudflare API Tokens page](https://dash.cloudflare.com/profile/api-tokens).
2. Choose **Create Token**, then create a custom token.
3. Give it access only to the Cloudflare account you want this project to manage.
4. Grant the minimum account-level Zero Trust permissions needed by the tasks you plan to use:
   - **Zero Trust Read** — required for audits and inventory.
   - **Zero Trust Write** — required for synchronization, temporary capacity tests, and cleanup.
5. Create the token and copy it. Cloudflare normally shows the token only once.

Do not use your Global API Key. Do not share the token or paste it into a file in this repository.

### 2. Add the two GitHub secrets

1. Open this repository on GitHub.
2. Select **Settings → Secrets and variables → Actions**.
3. Open the **Secrets** tab and select **New repository secret**.
4. Add these secrets one at a time:

| Secret name | Value |
|---|---|
| `CLOUDFLARE_API_TOKEN` | The API token you just created |
| `CLOUDFLARE_ACCOUNT_ID` | The Cloudflare account ID for the account you want to manage |

You can find your account ID in the Cloudflare dashboard on your account's Overview page. Copy the ID for the correct account.

**Keep both values in GitHub Secrets.** Never add them to the README, source files, screenshots, or issue reports.

### 3. Set your list-growth limit

The updater uses a cautious default: it will not assume that every Cloudflare account has the same custom-list allowance.

1. Stay in **Settings → Secrets and variables → Actions**.
2. Open the **Variables** tab and select **New repository variable**.
3. Add:
   - Name: `MAX_GATEWAY_LISTS`
   - Value: the maximum number of Gateway lists you have verified your account can safely support.

Use the read-only inventory first to understand your current usage. Only set a higher ceiling after you have confirmed your account's allowance. A value of `0` keeps the safe default: the updater will not plan list growth beyond the current number of lists.

Cloudflare limits can vary by account or plan. Do not copy another person's quota value without testing your own account.

**Important:** leaving this value at `0` prevents the updater from creating additional lists. That is the safest default, but a fresh installation or a source that needs more chunks may not complete its first synchronization until you set a verified account-specific ceiling.

### 4. Run the first update

For a repository created from this template, start with read-only checks. Do not enable the scheduled updater until you have reviewed the dry-run report and completed the first manual update.

1. Open the repository's **Actions** tab.
2. If GitHub asks you to enable Actions, choose **I understand my workflows, go ahead and enable them**.
3. Select **Cloudflare Gateway Maintenance** from the workflow list.
4. Select **Run workflow**, choose `audit`, and run it. This checks the managed policy without changing Gateway.
5. Run the workflow again with `dry_run`.
6. Open that run and download the `gateway-dry-run-plan` artifact. Review the proposed changes and capacity report.
7. Only after reviewing the plan, run the workflow again with the `update` task to apply changes.

The dry run reads your current Gateway configuration and the upstream blocklist, but it blocks all Cloudflare write requests. It does not create, edit, or delete lists or policies. The real `update` task can make those changes.

After the manual update succeeds, enable automatic synchronization by adding the `ENABLE_SCHEDULED_UPDATES=true` repository variable as described in [Automatic schedule](#automatic-schedule). You do not need to keep your computer on; GitHub Actions runs enabled scheduled tasks for you.

## Moving from the previous repository

This repository recognizes the ownership descriptions used by the earlier `Cloudflare-Gateway-Adblock-Updater` project, so it can continue maintaining the existing HaGeZi Pro++ policy and lists.

Before enabling scheduled runs here:

1. Open the old repository: [Cloudflare-Gateway-Adblock-Updater](https://github.com/Parvesz/Cloudflare-Gateway-Adblock-Updater).
2. Disable its scheduled `Cloudflare Gateway Maintenance` workflow, or disable Actions for that old repository.
3. Add the Cloudflare secrets to this repository and configure its list-growth ceiling.
4. Run the new repository's manual `audit` task first, then run `update` after checking the audit output.
5. Confirm that the new workflow succeeds before relying on its schedule.

Do not let both repositories run their scheduled updater at the same time. Both are designed to manage the same Gateway policy and list names.

## Automatic schedule

Times below are shown in UTC and Bangladesh Standard Time (UTC+6).

**Safety for template copies:** the write-capable three-hour updater schedule is disabled in repositories created from this template until you explicitly opt in. First add your secrets, run the read-only audit, inspect a manual `dry_run`, and complete a manual `update`. Only after you have reviewed the result, create this repository variable under **Settings → Secrets and variables → Actions → Variables**:

| Variable | Value | Purpose |
|---|---|---|
| `ENABLE_SCHEDULED_UPDATES` | `true` | Enables automatic HaGeZi Pro++ synchronization every three hours. |

If this variable is missing or has any value other than `true`, scheduled synchronization stays off. Manual `dry_run` and `update` runs remain available. The weekly audit and inventory schedule remains read-only.

| Task | Schedule (UTC) | Bangladesh time |
|---|---|---|
| HaGeZi Pro++ synchronization | Every 3 hours | 06:00, 09:00, 12:00, 15:00, 18:00, 21:00, 00:00, 03:00 |
| Read-only audit and inventory | Every Monday at 08:30 | Every Monday at 14:30 |

After each push to the `main` branch, GitHub Actions also runs the read-only audit and list inventory jobs. This validates the repository's Cloudflare secrets and read permissions without running the updater or changing Gateway resources.

The schedules are managed by GitHub Actions. Scheduled runs can be delayed during busy periods by GitHub.

## Run a task manually

Open **Actions** and select the workflow you need.

### Cloudflare Gateway Maintenance

Choose one task:

| Task | What it does | Changes Cloudflare? |
|---|---|---|
| `dry_run` | Previews list additions/removals, list creation/deletion, quota usage, and policy changes; uploads a JSON plan | **No — writes are blocked in the updater** |
| `update` | Synchronizes HaGeZi Pro++ and checks its managed policy | **Yes** |
| `audit` | Checks policy health, references, and logging/privacy settings | No |
| `inventory` | Lists current Gateway list usage and creates a report | No, with the default `probe_count=0` |

For an ordinary inventory check, leave `probe_count` at **0**. A non-zero value is an active test: it temporarily creates up to 50 empty Gateway lists and then tries to delete only those it created. Do not run an active probe unless you understand that it briefly changes your Cloudflare account.

### Cloudflare Gateway List Entry Capacity Probe

This is an advanced, manual-only test. It creates one temporary DOMAIN list, fills it with synthetic names under the reserved `.invalid` domain, verifies the item count, and attempts to delete the list when finished.

It does not attach the test list to a Gateway policy or change your production blocklist. Still, it creates and updates a real Cloudflare resource while it runs. Only run it when you need to investigate list-entry capacity, and check the workflow report for the cleanup result.

### Cloudflare Gateway Cleanup

**This is a destructive uninstall tool, not a maintenance task.**

Run it only when you intentionally want to remove this project's managed HaGeZi Pro++ policy and its recognized lists. It checks ownership and avoids deleting a list referenced by another Gateway policy. Manual dispatch now requires you to type `DELETE CLOUDFLARE GATEWAY OPS RESOURCES`; the cleanup script checks this confirmation again before making API calls. Review the workflow logs and Cloudflare dashboard afterward.

## Where to see results

1. Open **Actions**.
2. Select the workflow run you want to inspect.
3. Open the job to read its logs.
4. For inventory and capacity reports, scroll to **Artifacts** at the bottom of the run and download the report.

A failed workflow is not proof that Cloudflare is broken. Open the log and check the reported API error before changing permissions, quotas, or settings.

## Safety and privacy

- Only the project's managed HaGeZi Pro++ policy and recognized project lists are maintained.
- Other Gateway policies and manually created lists are not reordered or managed.
- The updater refuses to patch a managed list if another Gateway policy also references it.
- If policy advancement fails, it attempts to restore the previous policy before compensating list changes; if restoration cannot be confirmed, it preserves list data for manual recovery.
- Authenticated API requests are restricted to HTTPS Cloudflare API URLs under `/client/v4/`.
- The updater checks downloaded source data before applying changes and stops when validation or quota checks fail.
- API requests use bounded retries and pagination safeguards. Ambiguous write requests are not blindly retried by default.
- The audit is read-only. It reports selected logging/privacy settings; it does not silently change them.
- The active capacity checks create temporary resources. Their workflows are manual, and their reports include cleanup status.
- Secrets are read from GitHub Actions Secrets and are not stored in the repository.

Read [SECURITY.md](SECURITY.md) and [docs/SAFETY.md](docs/SAFETY.md) before enabling write operations or using the cleanup workflow.

## Troubleshooting

**The workflow says a secret is missing.**  
Check that both secret names are spelled exactly as shown above and that they were saved under this repository's **Actions secrets**.

**Cloudflare returns an authentication or permission error.**  
Make sure the token belongs to the correct account and has the required Zero Trust permissions. Create a replacement token if the old one was exposed.

**The updater stops because of list capacity.**  
Run the read-only inventory task first. Check the account's actual allowance before changing `MAX_GATEWAY_LISTS`. Do not raise the value just to make a failed run pass.

**The workflow says the source list is too small or has shrunk unexpectedly.**  
This is a safety check. Check the upstream source and the workflow log before using any override. Do not disable validation simply to force an update.

**A temporary capacity test reports that cleanup failed.**  
Open the report, note the temporary list name and ID, and remove that specific temporary list from the Cloudflare dashboard after confirming it is not used by a policy. Do not delete unrelated lists.

For help, open a [GitHub issue](https://github.com/Parvesz/Cloudflare-Gateway-Ops/issues) and include the relevant error message. Remove account IDs, tokens, personal information, and other secrets first.

## Project files

| File or folder | Purpose |
|---|---|
| `update_gateway.py` | Main HaGeZi Pro++ synchronization |
| `cloudflare_api.py` | Shared Cloudflare API connection and safety handling |
| `gateway_audit.py` | Read-only Gateway audit |
| `check_gateway_quota.py` | List inventory and optional list-count probe |
| `probe_gateway_list_entries.py` | Manual entry-capacity test |
| `cleanup_gateway.py` | Manual uninstall of project-owned resources |
| `.github/workflows/` | Schedules and one-click actions |
| `tests/` | Automated checks for the project |

## Credits and license

The HaGeZi Pro++ blocklist is maintained by [HaGeZi](https://github.com/hagezi/dns-blocklists). This project is an independent tool for synchronizing that source with Cloudflare Gateway.

This project is licensed under the MIT License. See [LICENSE](LICENSE). Cloudflare and HaGeZi are trademarks or project names belonging to their respective owners; this repository is not an official Cloudflare or HaGeZi project.
