# Security Policy

## Supported versions

Security fixes are made against the latest code on the default branch. There are no separately supported release branches yet.

## Reporting a vulnerability

**Please do not report credential leaks, exploitable bugs, or other security vulnerabilities in a public GitHub issue.**

Use GitHub's private vulnerability reporting feature:

1. Open the repository's **Security** tab.
2. Select **Report a vulnerability**.
3. Provide a clear description, impact, and safe reproduction steps.

If private vulnerability reporting is not available, use the repository owner's GitHub profile to request a private reporting channel. Do not publish tokens, account IDs, customer data, or full logs.

## Credential exposure

If a Cloudflare API token is exposed:

1. Revoke it in the Cloudflare dashboard immediately.
2. Create a replacement token with the minimum required Zero Trust permissions.
3. Replace the `CLOUDFLARE_API_TOKEN` repository secret.
4. Review Gateway audit logs and recent repository workflow runs.

Deleting a leaked token from a commit does not make it safe again. Revoke it.
