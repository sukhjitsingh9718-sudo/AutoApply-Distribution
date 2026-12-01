# AutoApply local installation and user guide

## Windows quick start

Extract the entire portable ZIP to a new folder you own. Keep the files beside AutoApply.exe together. Double-click AutoApply.exe. Windows may warn that the executable is unsigned. Verify its ZIP hash against SHA256SUMS and use only a copy from the sender you trust. Microsoft Edge WebView2 is used for the desktop window. Browser-only launch is available by starting AutoApply.exe with --no-browser and opening the local address (port 5000 by default, or the selected free port).

For the source ZIP, install Python 3.11 or 3.12, extract the archive, and run Start-AutoApply.cmd. The first launch creates a virtual environment and downloads the app dependencies and Playwright Chromium. Chrome or a compatible Playwright browser is needed for employer form inspection. Configure a local Ollama server and installed models only if desired. Deterministic CV processing is available without Ollama. The distribution contains no profiles or browser sessions. New records are created for the current OS user in their AutoApply data directory. Use AUTOAPPLY_DATA_DIR to select a different writable directory before launch.

## First session and daily use

1. Open the local dashboard and complete profile setup with your target titles, location and compensation preferences. The setup starts in review-only dry-run mode.
2. Upload an original CV in the CV Workspace and verify extracted professional facts. Retain access to the original wherever it is stored. Use Settings to choose a template, local model and processing limits.
3. In Job Discovery run a first search and check eligibility, evidence, and feasibility. Activate only the role profiles you want. A score estimates fit or form friction. Confirm employer terms separately.
4. Prepare a CV for a suitable vacancy. The Preparation queue in CV Studio shows pending work and recoverable failures. You can prioritize or cancel a queued request and retry explicitly when offered. Check the generated PDF and DOCX, inspect requirement evidence, and approve the CV only when it accurately represents your materials.
5. Confirm shared factual answers through the Review Queue. Handle applicant-authored, sensitive, and employer-specific material separately. Answer CAPTCHA and sign-in on the original employer site.
6. Review each application individually. Final submission consent applies to one unchanged packet and is separate from CV or application approval. If an outcome is uncertain, reconcile in History and on the employer site before trying again.
7. Set the daily window and ceiling in Settings. The distributed scheduler uses India Standard Time in this release. The existing personal installation uses 09:00–22:00 IST, 30-minute batches and a ceiling of 50 CVs. Daily ceilings do not guarantee throughput or submissions.

## Scheduling and recovery

With the dashboard server running, its background supervisor can process the configured schedule. On Windows the source build includes scripts/daily_operations.py for an independent scheduled task, and you can also keep the server running in an explicitly configured OS task. Keep one instance per profile. Configure native tasks under your own account and enable them only after checking their commands and testing a dry-run. The portable EXE is a desktop package and does not automatically register a task. A reboot or sleep pauses local processing until the app or native scheduled task resumes. Do not duplicate an application on an uncertain outcome.

## Linux, macOS and containers

The Python source can be installed into a fresh virtual environment with python -m pip install . followed by python -m playwright install chromium. Start python run.py --no-browser. Linux may require system browser dependencies. These platforms require host-specific verification.

The Docker archive contains a Compose recipe intended for a single-user Linux host running Docker Engine with working host networking. From the extracted AutoApply directory, use docker compose --project-directory . -f release/compose.yaml up --build -d. Open http://127.0.0.1:5000. Compose uses host networking so the server and its local origin protections continue to work on loopback, and it can use a host Ollama server on 127.0.0.1:11434. It does not expose a public HTTP service. Set AUTOAPPLY_PORT before start to avoid a conflict. The named volume retains the database between container recreations. Keep the volume when stopping or upgrading. Stop with docker compose --project-directory . -f release/compose.yaml down. Adjust the documented CPU and memory environment variables in release/compose.yaml for the host. CPU-only is the baseline. GPU use is managed by your separate local Ollama installation. Container startup and persistence are not certified by the Windows build. Podman and Docker Desktop are unverified. Manual browser handoff opens on the host.

## Backups, upgrades and removal

Stop local processing before a full snapshot. The source installation includes scripts/manage_backup.py create and restore commands. Windows protected archives are bound to the current Windows user and can only be restored into a new empty directory. They contain profile documents, configuration and a SQLite snapshot. They exclude browser sessions and the API token. Store backups securely. For Linux or containers, stop the application and back up its profile directory or volume to private encrypted storage. Verify a restore in a second profile before upgrading.

Keep a backup, then extract upgrades side by side and point the new copy at the intended profile. To remove the portable app, close it and remove the extracted application folder. Retain the separately stored profile unless you explicitly intend to erase it. Unregister any native scheduled task you created. Never send a profile backup or your data directory to another user.

## Troubleshooting and privacy

If start-up fails, check that the profile directory is writable and there is free disk space. Open a free port or stop the other application on that port. Logs are in the profile directory and may contain private information despite filtering. Review a copy before sharing. If the browser is unavailable, enable a supported local browser or use the employer link. For Ollama failures, check the service and installed models, or select deterministic processing.

AutoApply is a single-user local application. Keep it on loopback, protect the OS account, and avoid publishing the dashboard through a remote proxy. Job feeds fetch public employer information. Candidate materials stay local until you individually use a permitted employer application pathway. Review employer policies and your organization’s confidentiality rules before creating reusable professional facts.

## Development and architecture

Flask routes and the workspace JavaScript present profile, discovery, CV and review operations. The profile database is separate from the runtime. Discovery and preparation rely on database state and worker locks. CV generation uses verified facts with optional loopback Ollama and deterministic fallback. Browser adapters handle supported forms, with separate authorization and final click checkpoints. Release packaging reads allowlisted files from a committed tree and emits archives without Git history. Build the Windows binary from that same sanitized tree with python -m PyInstaller autoapply.spec. Consult the included project and third-party license notices before redistributing.

To build the separate Windows installer, use a verified NSIS compiler and run python release/build_windows_installer.py <makensis.exe> <built-AutoApply-folder> <output-folder> --compiler-sha256 <trusted-compiler-digest>. The definition targets a per-user application directory, creates Start Menu and desktop shortcuts in interactive setup, and leaves the profile data directory in place on removal. The installer must pass install, upgrade and uninstall testing before distribution.

## Career intelligence

In Discover Jobs, edit public board watchlists and scoring weights in Search preferences. The opportunity detail separates fit, technical evidence, experience, geography, remote terms, compensation, freshness and feasibility. Unknown inputs remain visible. A score never grants permission to apply. Review explicit payment or sensitive-document signals and the actual employer destination before proceeding.

In Overview, open the first action that needs your input. Open a recorded application to access interview practice, local message drafts and offer details. Practice questions are predictions based on the vacancy. Drafts remain local. Review and edit them before using a separate communication tool. Recorded offers preserve the original currency and pay period. Optional gross contract totals use only the hours and duration you enter.

Use Analytics for observed skill and employer posting counts. The observations are limited to recent locally stored runs. Personal Profile reports duplicate facts and possible timeline conflicts for manual review. It never rewrites verified history.
