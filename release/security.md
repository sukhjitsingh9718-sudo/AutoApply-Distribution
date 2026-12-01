# Security and privacy

AutoApply is a single-user local application. Keep its dashboard on loopback and use separate OS accounts or data directories for separate people. The release contains no private profile or browser session.

| Trust boundary | Risk | Control and remaining test |
| --- | --- | --- |
| Documents entering the profile | Malformed files, unexpectedly large content, or external content interpreted as evidence | Existing size and format checks apply. Extracted text remains unverified until reviewed. A comprehensive malicious-document corpus remains outside this release. |
| Public employer listings and browser forms | Misleading content, prompt injection, and redirects | Treat listing text as data. Known URL, public address, employer policy, submission and attachment guards remain active. Listing warnings are possible warning signs rather than fraud determinations. |
| Local dashboard and profile | Token exposure, cross-origin requests and wrong-profile access | Loopback-only and origin checks, private per-profile credentials, atomic credential creation, and local data paths. A process running as the same OS user is within the local trust boundary. |
| Communications | Accidental claim or transmission | Drafts require a local user action. Employer-authored restrictions block drafting. Cover letters require recorded permission. No email or message sender is exposed by the career workspace. |
| Final approval and browser execution | Replay, changed attachments or changed forms | Existing individually bound approval blocks and checkpoints apply. Ambiguous and uncertain submission states require manual reconciliation. |
| Backups and upgrades | Corruption or unintended cross-profile restore | Use a verified, separate recovery target and preserve the prior code checkpoint. Backup manifests and SQLite integrity checks do not replace secure storage. |
| Distribution | Unsigned or tampered installer, dependency drift | Compare artifact hashes. Keep unverified binaries separate. The SBOM and Windows dependency lock describe the verified source environment. A lock freezes versions and does not itself certify downloads. |

If a local log or backup needs to be shared, review a copy for personal information first. Use the release ZIP for sharing software.

The Windows bootstrap pins pip 26.3 before resolving the application dependencies. The source bundle includes the installed-version lock and its SBOM.
