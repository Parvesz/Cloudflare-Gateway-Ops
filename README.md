# Cloudflare Gateway Ops

[![Tests](https://github.com/Parvesz/Cloudflare-Gateway-Ops/actions/workflows/tests.yml/badge.svg)](https://github.com/Parvesz/Cloudflare-Gateway-Ops/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Use this template](https://img.shields.io/badge/Use%20this%20template-GitHub-2ea44f?logo=github)](https://github.com/Parvesz/Cloudflare-Gateway-Ops/generate)

**One toolkit for maintaining Cloudflare Zero Trust Gateway.**

Create an independent copy in your own GitHub account with **[Use this template](https://github.com/Parvesz/Cloudflare-Gateway-Ops/generate)**. Each installation uses its own GitHub Actions secrets and its own Cloudflare account credentials; this repository does not share or transfer secrets.

Cloudflare Gateway Ops keeps a selected HaGeZi domain blocklist synchronized with your Cloudflare Gateway DNS filtering setup. It also includes policy checks, list inventory, capacity checks, and a carefully scoped cleanup tool.

> **You do not need to know Python, install Python, or run commands on your computer.** Create your copy, save two Cloudflare details as GitHub Secrets, then use the **Start Cloudflare Protection** button. The guided workflow handles the checks, initial setup, verification, and scheduled maintenance.

## What it does

- **Blocklist synchronization** — downloads the selected HaGeZi only-domains list, validates it, normalizes domains, removes duplicates, and synchronizes the required entries to Cloudflare.
- **Managed DNS policy** — maintains the selected HaGeZi DNS policy and the lists it owns.
- **Dry-run preview** — calculates the proposed list, entry, quota, and policy changes without sending any Cloudflare write requests; saves a JSON report as a GitHub Actions artifact.
- **Safe updates** — checks source size, guards against unexpectedly large list reductions, checks projected list usage, verifies policy references, and applies changes only when needed.
- **Rate-aware writes** — serializes asynchronous Gateway mutations, spaces write requests, and retries explicit HTTP 429 rate-limit rejections without blindly retrying ambiguous timeouts or server errors.
- **Gateway audit** — checks the managed policy, its list references, and selected logging/privacy settings without changing them.
- **List inventory and quota check** — reports how many Gateway lists exist. Read-only mode is the default; a temporary list-count test is an optional manual action.
- **Entry-capacity test** — checks how many entries a temporary, unreferenced DOMAIN list can hold. It uses synthetic `.invalid` names and attempts to remove the temporary list afterward.
- **Scoped cleanup** — removes only resources identified as belonging to this project, and protects lists still referenced by another Gateway policy.
- **Automated tests** — GitHub Actions checks the project on supported Python versions whenever code is changed.

## What it does not do

Cloudflare Gateway Ops does not install a DNS server, VPN, browser extension, or application on your computer or router. It does not run a separate filtering service.

The filtering happens in **your Cloudflare Zero Trust Gateway account**. This repository only maintains the Gateway DNS policy and custom lists through Cloudflare's API.

The guided setup tries HaGeZi Pro++ first, then automatically falls back to Pro, Normal, or Light if a higher tier's public source is unavailable or fails source validation. It chooses the strongest tier that passes validation. It does not switch tiers because Cloudflare credentials, permissions, API access, or account quota failed. It does not automatically merge unrelated blocklists or manage policies and lists that you created yourself.

## Set it up — four simple steps

You do not need to install Python, use a terminal, or understand the individual maintenance tasks. You need a GitHub account, a Cloudflare account with Gateway access, and a Cloudflare API token.

### Step 1 — Create your own copy

[![Use this template](https://img.shields.io/badge/1_Create_your_copy-Use_this_template-2ea44f?logo=github)](https://github.com/Parvesz/Cloudflare-Gateway-Ops/generate)

1. Open **Use this template**.
2. Choose your GitHub account and a repository name.
3. Select **Create repository from template**.
4. Open your new repository.

Your copy is separate from this project. It does not receive the maintainer's Cloudflare credentials or secrets.

### Step 2 — Create a Cloudflare access token

1. Open the [Cloudflare API Tokens page](https://dash.cloudflare.com/profile/api-tokens).
2. Select **Create Token**, then create a custom token.
3. Give it access to the Cloudflare account you want this project to manage.
4. Grant the account-level **Zero Trust Read** and **Zero Trust Write** permissions.
5. Create the token and copy it. Cloudflare normally shows the token only once.

Do not use your Global API Key. Never put the token in a README, source file, screenshot, or issue.

### Step 3 — Add your two Cloudflare details to GitHub

In your new repository, open **Settings → Secrets and variables → Actions → Secrets**, then add these two secrets:

| Secret name | What to paste |
|---|---|
| `CLOUDFLARE_API_TOKEN` | The Cloudflare API token from Step 2 |
| `CLOUDFLARE_ACCOUNT_ID` | The account ID shown on your Cloudflare dashboard's Overview page |

Save both secrets. You do not need to create any other setting for normal first-time setup.

### Step 4 — Start protection with one click

[![Start Cloudflare Protection](https://img.shields.io/badge/4_Start_protection-Run_setup-1f6feb?logo=githubactions&logoColor=white)](https://github.com/Parvesz/Cloudflare-Gateway-Ops/actions/workflows/start-protection.yml)

1. Open the **Actions** tab in your new repository.
2. Select **Start Cloudflare Protection**.
3. Click **Run workflow**. You do not need to select any technical options.

**That one run does the setup for you.** It checks your credentials and current Gateway list usage, builds a safety-checked preview, applies the the best available HaGeZi list and managed DNS policy, verifies the result, and enables scheduled maintenance after successful verification.

> **Important:** clicking **Run workflow** authorizes this project to create or update only its managed HaGeZi Pro++ Gateway lists and DNS policy. It does not run the cleanup/uninstall tool or manage your other policies and lists. If a safety check fails, the workflow stops and does not enable the schedule.

When the workflow finishes successfully, setup is complete. You do not need to keep your computer on. Future updates run automatically.

If GitHub asks you to enable Actions after creating your copy, enable Actions before Step 4.

## Moving from the previous repository

This repository recognizes the ownership descriptions used by the earlier `Cloudflare-Gateway-Adblock-Updater` project, so it can continue maintaining the existing HaGeZi Pro++ policy and lists.

Before enabling scheduled runs here:

1. Open the old repository: [Cloudflare-Gateway-Adblock-Updater](https://github.com/Parvesz/Cloudflare-Gateway-Adblock-Updater).
2. Disable its scheduled `Cloudflare Gateway Maintenance` workflow, or disable Actions for that old repository.
3. Add the Cloudflare secrets to this repository.
4. Run **Start Cloudflare Protection** once and wait for its verification to succeed.

Do not let both repositories run their scheduled updater at the same time. Both are designed to manage the same Gateway policy and list names.

## Automatic schedule

Times below are shown in UTC and Bangladesh Standard Time (UTC+6).

**For repositories created from this template:** the guided setup workflow enables scheduled maintenance automatically, but only after the initial update and final read-only verification succeed. It saves a small, non-secret setup-status file in the repository so future scheduled runs know setup is complete. Your Cloudflare token and account ID remain in GitHub Secrets and are never written to that file.

The initial safety default is **100 total Gateway lists** and **1,000 entries per list**. During first-time setup, the workflow creates temporary, uniquely named resources to test the account's actual limits and deletes them afterward. It saves the resulting `MAX_GATEWAY_LISTS` and `MAX_ENTRIES_PER_GATEWAY_LIST` values in `.github/gateway-ops-setup.json`. The list API does not expose an account's entitlement: when the probe reaches an explicit quota rejection, the maximum is confirmed; when it reaches its bounded test size without a rejection, the value is only a verified minimum, not a claimed maximum. The entry probe tests up to 10,000 entries and similarly distinguishes an exact rejection boundary from a proven minimum. If either cleanup cannot be verified, setup stops and does not enable scheduled maintenance.

The setup marker file is named `.github/gateway-ops-setup.json`. It stores only a completion flag, selected HaGeZi tier, and the detected list/entry ceilings, not your Cloudflare credentials. To pause scheduled automation later, remove that file from the repository; the manual workflows remain available.

| Task | Schedule (UTC) | Bangladesh time |
|---|---|---|
| Selected HaGeZi synchronization | Every 3 hours | 06:17, 09:17, 12:17, 15:17, 18:17, 21:17, 00:17, 03:17 |
| Read-only audit and inventory | Every Monday at 08:30 | Every Monday at 14:30 |

After each push to the `main` branch, GitHub Actions also runs the read-only audit and list inventory jobs. This validates the repository's Cloudflare secrets and read permissions without running the updater or changing Gateway resources.

For repositories created from this template, GitHub Actions continues to use the native schedule shown above. **This maintained source repository is different:** its recurring jobs are dispatched by the Cloudflare Worker in `cloudflare-scheduler/worker.js`, not by GitHub's built-in scheduler. The source workflow ignores GitHub schedule events only in `Parvesz/Cloudflare-Gateway-Ops` to prevent duplicate work if GitHub later delivers them. The Worker dispatches `update` every three hours and runs the read-only `audit` and `inventory` tasks each Monday at 08:30 UTC.

The maintainer Worker needs one secret named `GITHUB_TOKEN`. Create a **fine-grained personal access token** limited to this repository, grant **Actions: Read and write**, and save it in Cloudflare Dashboard → **Workers & Pages** → `gateway-ops-scheduler` → **Settings** → **Variables and Secrets** → **Add** → **Secret**. Name it `GITHUB_TOKEN`. Never commit the value or paste it into chat. The Worker's read-only `/health` endpoint shows whether the secret is configured, not its value.

## Advanced: run an individual task manually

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

**The setup stops because of list capacity.**  
Open the failed run's capacity report. The setup saves only a capacity confirmed by Cloudflare or a lower bound that was successfully tested. Do not increase `MAX_GATEWAY_LISTS` or `MAX_ENTRIES_PER_GATEWAY_LIST` without verifying the account's actual entitlement.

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

The HaGeZi blocklists are maintained by [HaGeZi](https://github.com/hagezi/dns-blocklists). This project is an independent tool for synchronizing that source with Cloudflare Gateway.

This project is licensed under the MIT License. See [LICENSE](LICENSE). Cloudflare and HaGeZi are trademarks or project names belonging to their respective owners; this repository is not an official Cloudflare or HaGeZi project.
