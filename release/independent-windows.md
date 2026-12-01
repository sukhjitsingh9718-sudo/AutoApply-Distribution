# Independent Windows MSI build

This process produces an unsigned runner-tested MSI candidate. It does not make a public release or certify behavior under recipient Smart App Control.

## Authorize and run

1. Create an empty private GitHub repository under an account authorized to build AutoApply. Enable Actions and confirm available included minutes for a standard Windows runner. Use a repository with no prior personal project history. Do not use a self-hosted runner on the personal computer.
2. Extract the sanitized AutoApply source ZIP. Initialize a fresh Git repository in the extracted AutoApply folder, commit that snapshot, and push it to the private repository's default branch. Preserve dotfiles and hidden .github directories. Do not add existing project history or a profile. The workflow is manual and needs no signing credentials or deployment authorization.
3. Run **Actions → Windows MSI candidate → Run workflow**. Download the private artifact after all checks succeed. The workflow has read-only repository permissions, and the artifact expires after seven days. There is no Release or Pages publishing job in this export.

The minimum remote authorization is permission to place only the sanitized snapshot in that private repository and run the standard Windows job. Do not upload the original checkout or prior Git objects.

## What the runner checks

The job builds from the allowlisted source export. It verifies the official WiX 6.0.2 SHA-256 and NuGet signatures, verifies Python distribution hashes against exact-version PyPI metadata, audits pinned dependencies, freezes the Python runtime, and downloads the matched Playwright browser assets through the official Playwright installer. The browser download and runtime hashes are recorded separately from dependency advisory results. A synthetic form exercises the extracted browser. A payload scan and exact SHA-256 manifest gate MSI assembly.

The lifecycle fixture uses two MSI product versions with the same application payload. It tests installation, repair of a missing program file, native transaction abort with the prior product restored, upgrade, and uninstall while retaining a synthetic database. Two isolated profiles must reject each other's credentials and produce PDF and DOCX in deterministic mode with Ollama absent. The transaction abort is a controlled Windows Installer rollback check. It does not simulate a power loss or test a historical database migration. Synthetic profiles, run directories, browser cache, prior-version MSI and private data are excluded from the artifact.

## Recipient acceptance and signing

Verify the exact browser-downloaded artifact on an authorized clean Windows guest with Smart App Control and normal security prompts enabled. Exercise interactive setup, launch from the shortcut, onboarding, model provisioning, repair, two distinct application versions, data retention, rollback after a genuine failed upgrade, reboot behavior and uninstall. Hosted runner success does not establish Windows reputation, signing acceptance, interactive behavior or clean-machine operation. A failed trust check is a release blocker.

Microsoft Store signing applies to MSIX packages accepted into the Store. It does not sign standalone MSI/EXE downloads. SignPath Foundation offers no-cost signing for approved open-source projects, subject to its project control, publication and repository requirements. Eligibility for this project has not been established. Do not install a self-signed root or change Windows policy for certification.

Microsoft signing options: https://learn.microsoft.com/windows/apps/package-and-deploy/code-signing-options
SignPath eligibility: https://signpath.org/terms
GitHub manual dispatch: https://docs.github.com/actions/using-workflows/manually-running-a-workflow

The exported website contains only static preview assets. Keep its download disabled. After separate recipient acceptance and publication approval, link the exact certified file and display its version and SHA-256 together.
