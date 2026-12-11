# Contributing

Thanks for helping improve Cloudflare Gateway Ops.

## Before opening an issue

- Check existing issues for duplicates.
- Include the workflow name, run link, and the relevant error message.
- Remove Cloudflare API tokens, account IDs, private domains, personal data, and other secrets from logs and screenshots.
- Explain whether the problem affects the updater, audit, inventory, entry-capacity probe, or cleanup workflow.

## Changes

1. Open an issue for significant changes so the approach can be discussed first.
2. Create a branch for your change.
3. Keep changes focused and explain any behavior or configuration changes.
4. Add or update offline tests for changed behavior.
5. Run the checks described below.
6. Open a pull request with a clear summary and testing notes.

## Tests

The project uses GitHub Actions to run offline unit tests on supported Python versions. To run the same checks locally, Python is required:

```bash
python -m pip install -r requirements.txt
python -m compileall -q cloudflare_api.py update_gateway.py cleanup_gateway.py gateway_audit.py check_gateway_quota.py probe_gateway_list_entries.py tests
python -m unittest discover -s tests -v
```

These unit tests should not call Cloudflare or change account resources.

## Safety expectations

- Never include credentials in source code, commits, test fixtures, issue reports, or logs.
- Do not broaden cleanup scope or remove ownership checks.
- Do not treat permission errors, validation errors, or rate limits as quota boundaries.
- Do not automatically retry an ambiguous write unless the operation is demonstrably safe to retry.
- Keep active capacity tests manual and clearly disclose that they create temporary Cloudflare resources.
- Keep the normal inventory and audit tasks read-only.
- Update the README and safety documentation when user-facing behavior changes.
