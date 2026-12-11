# Changelog

## Unreleased

- Run read-only Gateway audit and inventory automatically after pushes to `main`; production synchronization remains schedule/manual-update only.
- Avoid retrying ambiguous Cloudflare write requests and reconcile temporary capacity-probe list creation before declaring cleanup complete.


Notable changes to Cloudflare Gateway Ops are documented here.

## Unreleased

- Established Cloudflare Gateway Ops as a standalone repository identity.
- Added a beginner-focused setup guide centered on GitHub Actions.
- Made the updater's list ceiling an account-specific repository variable instead of carrying over a number measured in another account.
- Removed the unsupported 100-list choice from the manual inventory workflow.
- Implemented the entry-capacity probe's create, append, and delete API operations.
- Restricted capacity-boundary detection to explicit list-item-limit errors.
- Kept compatibility with resources created by the predecessor repository.
- Added security, contribution, safety, configuration, and issue-reporting documentation.
