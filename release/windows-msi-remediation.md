# Windows packaging remediation

The existing 2.4.2 NSIS candidate is held. Do not rerun an uninstaller refused by Windows. The per-user MSI definition and builder are prototypes for an authorized Windows build runner where policy permits the verified WiX compiler. Windows Installer owns the transaction and uninstall. The MSI has no application-defined executable custom actions and does not install anything in the profile data directory. It refuses to overlay a registered legacy NSIS installation. The earlier NSIS package did not provide the MSI transaction rollback behavior.

On an approved build runner, verify the official WiX NuGet package signature before installing the build tool. Generate a reviewed SHA-256 manifest from the scanned Windows payload. The build command is:

```text
python release/build_windows_msi.py <verified-wix.exe> <payload> <reviewed-SHA256SUMS> <new-output.msi>
```

The MSI authoring uses stable per-user components with HKCU key paths. Major upgrades remove the previous product inside the Windows Installer transaction. On the authorized runner, compile and run MSI validation, then use separately versioned packages to test install, repair, upgrade, failure after file staging, rollback and uninstall. Confirm profile data and credentials survive. Do not distribute the current Chromium 145 bundle. Refresh Playwright and its supported browser against current vendor security updates, then review the native dependencies and regenerate the payload manifest before building a recipient candidate.

Smart App Control evaluated the WiX compiler DLL independently from the NuGet package signature. A signed tool archive alone does not establish that a contained executable or DLL may run. Keep policy in enforcement and use a permitted build runner. Test the browser-downloaded MSI, its installed binaries and native uninstall on a separate clean Windows guest with policy representative of recipients.
