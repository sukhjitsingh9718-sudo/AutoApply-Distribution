# Upgrade and recovery

1. Close AutoApply and prevent overlapping preparation while taking a full backup. Keep the current code and backup together until the upgrade passes review.
2. Extract the new source ZIP beside the previous installation. Keep the personal profile separate from both copies. Use the existing profile only after verifying the new release with a disposable profile.
3. Use the included Windows Python 3.12 version lock for reproducible dependency review. For a manual fresh virtual environment, install the locked dependencies, then install AutoApply with no additional dependency resolution. Other operating systems can use the main installation guide.
4. Start the upgraded dashboard and verify history, CV attachments and approved packets before enabling or resuming background work.
5. If verification fails, stop the upgraded app and keep its files for diagnosis. Run the previous code and restore the verified pre-upgrade backup into a new empty profile if a database change requires rollback.

The portable build and standalone installer remain gated by Windows security and installer validation. The Docker recipe requires separately tested host networking and volume support. Podman users need an authorized host and should first validate the same loopback and named-volume behavior in a disposable deployment.

## Windows consumer candidates

Use release/check_windows_update.py to compare the installed version with the stable version and SHA-256 in trusted release metadata. It only checks the candidate file. Close AutoApply and make an encrypted profile backup before running the verified installer. Reopen AutoApply, verify the installed version and compare its profile and attachments before enabling scheduled work. Keep the previous installer and the backup together until verification passes. If reverting the binary is insufficient after a database migration, restore the backup into a separate empty profile and verify it before reuse.

The packaged Automation page can optionally install Ollama through Windows Package Manager and pull recommended local models after explicit consent. Leaving the control off keeps deterministic preparation available. Downloads can require several GB. The source and existing personal dashboards do not expose this installation action.
