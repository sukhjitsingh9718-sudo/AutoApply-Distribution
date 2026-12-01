# Hybrid Windows release procedure

Build in a disposable 64-bit Windows environment from reviewed source. The packaged runtime opens the system browser and binds the backend to loopback. Each install path gets a separate data directory under LocalAppData/AutoApply/Installations. Moving a portable copy to a different directory gives it a new profile. Uninstall removes the program and shortcuts and keeps this data directory.

Use the Windows Python 3.12 dependency lock. Build the PyInstaller payload and run Playwright's Chromium installer from that same environment with PLAYWRIGHT_BROWSERS_PATH set to the payload's playwright-browsers directory. This includes the Playwright driver and its Node runtime, so a recipient should not need a separate Node installation. A successful compile alone is insufficient evidence of runtime completeness.

Use an official NSIS distribution that passes its independently obtained integrity check. Pass a trusted SHA-256 of the extracted makensis.exe to build_windows_installer.py. Keep the compiler and payload in a build directory free of candidate data. A checksum mismatch stops the build. Test the resulting installer and uninstaller under the recipient's Windows policy and have any required signing or policy authorization handled by the administrator.

Before shipping, verify on disposable Windows without Python, Node, Ollama, Playwright or AutoApply. Use two independent installs and test actual dashboard launch, document preparation, browser adapters, independent scheduling, restart, upgrade, repair, uninstall, retained data and recovery from interruptions. Record release hashes and include only verified artifacts. Use synthetic CVs and mock application destinations throughout.

The static website can be previewed by opening index.html. Website deployment and release publishing require explicit approval.

The setup builder now matches browser, headless shell, FFmpeg and Windows dependency tool revisions to the Playwright registry bundled with the application. It stages the finished installer before moving it into the chosen output directory. A previous installer is retained if the output name already exists. Build completion does not constitute Microsoft Smart App Control approval.
