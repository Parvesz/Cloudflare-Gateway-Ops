# Configuration

The normal installation is configured through GitHub repository settings. You do not need to edit source files.

## Required GitHub Actions secrets

Open **Settings → Secrets and variables → Actions → Secrets**.

| Name | Required | Purpose |
|---|---:|---|
| `CLOUDFLARE_API_TOKEN` | Yes | Cloudflare API token |
| `CLOUDFLARE_ACCOUNT_ID` | Yes | Account whose Gateway resources are managed |

Keep both values in GitHub Secrets. Never commit them.

## Optional repository variables

Open **Settings → Secrets and variables → Actions → Variables**.

| Variable | Default | Purpose |
|---|---:|---|
| `MAX_GATEWAY_LISTS` | `100` | Conservative first-run temporary peak list ceiling. Set to `0` to prevent growth beyond current usage, or set a higher value only after verifying your account's limit. |
| `MAX_LISTS_WARNING` | `270` | Warning threshold for list usage. |
| `MIN_DOMAIN_COUNT` | Tier-specific | Defaults: Pro++ `200000`, Pro `170000`, Normal `130000`, Light `50000`. An explicit variable overrides the selected tier's minimum. |
| `MAX_DOMAIN_SHRINK_PERCENT` | `50` | Maximum accepted reduction against the previous managed domain count. |
| `ALLOW_LARGE_SHRINK` | `false` | One-run override for an intentionally reviewed large source reduction. Do not enable as a routine setting. |
| `MAX_CONCURRENT_REQUESTS` | `5` | Maximum concurrent API operations. |
| `MAX_PAGINATION_PAGES` | `100` | Hard pagination safety limit. |
| `REQUEST_TIMEOUT` | `30` | HTTP request timeout in seconds. |
| `CHECK_VERSIONS` | `true` | Enables source-version checks after policy health is checked. |
| `FRESH_START` | `false` | Forces source retrieval while keeping diff-based synchronization. |

The maintenance workflow passes the list ceiling and warning threshold to the updater. Other optional variables can be added to the workflow's environment when an operator has a specific, reviewed reason to override them.

## Choosing MAX_GATEWAY_LISTS

Cloudflare account allowances can vary. Do not assume that a number confirmed in another account applies to yours.

1. Run **Actions → Cloudflare Gateway Maintenance → inventory** with `probe_count=0`.
2. Review the inventory report and the Cloudflare plan/account limits that apply to your account.
3. If list growth is needed, set `MAX_GATEWAY_LISTS` to a ceiling you have verified for that account.
4. Leave headroom for temporary peaks during synchronization.
5. Recheck after plan changes or changes to other Gateway lists.

The code default is a conservative ceiling of `100`; it is not an account entitlement. Set the variable to `0` to prevent growth beyond current usage, or set it higher only after verifying your account's applicable allowance.

## Manual workflow inputs

- **Maintenance / task:** `update` changes managed resources; `audit` is read-only; `inventory` is read-only when its probe count is zero.
- **Inventory / probe_count:** default `0` is read-only. Values from 1 to 50 temporarily create lists and then attempt cleanup.
- **Entry capacity / max_entries:** creates one temporary DOMAIN list and attempts to append synthetic test values. It is not part of the schedule.
- **Cleanup:** uninstalls managed resources. It is never part of the schedule.
