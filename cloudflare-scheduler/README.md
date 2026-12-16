# Cloudflare Gateway Ops scheduler

This Worker is the external scheduler for the maintained repository
[`Parvesz/Cloudflare-Gateway-Ops`](https://github.com/Parvesz/Cloudflare-Gateway-Ops).

It does not call Cloudflare Gateway APIs or perform blocklist updates itself.
It securely dispatches the repository's existing GitHub Actions workflow using
GitHub's `workflow_dispatch` API. The updater and its Cloudflare credentials
remain inside GitHub Actions.

## Schedule (UTC)

| Cron | Task |
|---|---|
| `17 */3 * * *` | `update` |
| `30 8 * * MON` | `audit`, then `inventory` |

Bangladesh time is UTC+6: updates at 06:17, 09:17, 12:17, 15:17, 18:17,
21:17, 00:17, and 03:17; weekly checks Monday at 14:30.

## Required secret

Create a GitHub fine-grained personal access token with:
- Repository access limited to `Parvesz/Cloudflare-Gateway-Ops`.
- Repository permission **Actions: Read and write**.
- Metadata read access (GitHub adds this automatically).

In Cloudflare Dashboard, open **Workers & Pages** → **gateway-ops-scheduler**
→ **Settings** → **Variables and Secrets** → **Add** → **Secret**. Set the
binding name to `GITHUB_TOKEN` and paste the token into the secret-value field.
Do not put it in this repository, a workflow file, a URL, or a chat message.

The Worker does not need the Cloudflare Gateway API token. It only has authority
to dispatch this repository's workflow. Gateway credentials remain in the
repository's existing GitHub Actions secrets.

## Health check

Open the Worker's `/health` URL. It returns the configured schedules and a
boolean indicating whether `GITHUB_TOKEN` exists. It never returns the token.

A successful health response confirms only that the Worker is deployed and the
secret binding exists. Confirm actual scheduling by checking the GitHub Actions
run history for a `workflow_dispatch` run with the expected task.

## Deployment

The maintained Worker is deployed as `gateway-ops-scheduler`. Its source is
`worker.js`; the Cron Triggers are configured on the deployed Worker in
Cloudflare. After replacing the source, keep the two Cron expressions above.
