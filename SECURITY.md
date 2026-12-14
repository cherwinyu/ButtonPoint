# Security policy

## Supported scope

This project maintains only the current default branch and the latest public candidate. Issues in older candidates are not backported separately if the current code already fixes them. Issues still reproducible in the current code are handled according to their actual impact.

## Reporting vulnerabilities privately

Use the repository's GitHub private vulnerability reporting feature first. Do not disclose exploitable details in public issues, discussions, logs, or screenshots. If private reporting is temporarily unavailable, create a public issue titled `[Security] Request private contact` with no reproduction steps, device identifiers, or sensitive logs.

A report should include:

- The affected release tag, commit, or installer filename.
- The actual impact and actionable reproduction steps.
- Whether privilege escalation, key injection, drivers, configuration, or user data is involved.
- Minimal logs with Bluetooth addresses, HID paths, usernames, and local absolute paths removed.
- Known temporary mitigations.

Maintainers first confirm reproducibility and project scope, then decide on a fix, release notes, and disclosure timing. This is community-maintained software with no commercial service-level response commitment.

## Privacy boundaries

Do not upload real Bluetooth addresses, device IDs, HID paths, user configurations, full logs, personal file paths, secrets, or signing material. When logs are needed, retain only the smallest directly relevant excerpts and redact them first.
