; Build with release/build_windows_installer.py and an independently verified NSIS compiler.
Unicode true
Name "AutoApply"
BrandingText "AutoApply ${APP_VERSION}"
VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey "ProductName" "AutoApply"
VIAddVersionKey "FileDescription" "AutoApply Windows Setup"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
OutFile "${RELEASE_DIR}\AutoApply-Setup-Windows.exe"
InstallDir "$LOCALAPPDATA\Programs\AutoApply"
InstallDirRegKey HKCU "Software\AutoApply\Installer" "Path"
RequestExecutionLevel user
SetCompressor /SOLID zlib
!include "MUI2.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!define MUI_FINISHPAGE_RUN "$INSTDIR\AutoApply.exe"

Function .onInit
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "AutoApply requires Windows 10 or Windows 11."
    Abort
  ${EndIf}
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "This AutoApply installer requires 64-bit Windows."
    Abort
  ${EndIf}
FunctionEnd
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Section "AutoApply"
  SetOutPath "$INSTDIR"
  File /r "${BINARY_DIR}\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\AutoApply"
  CreateShortCut "$SMPROGRAMS\AutoApply\AutoApply.lnk" "$INSTDIR\AutoApply.exe"
  CreateShortCut "$DESKTOP\AutoApply.lnk" "$INSTDIR\AutoApply.exe"
  WriteRegStr HKCU "Software\AutoApply\Installer" "Path" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoApplyLocal" "DisplayName" "AutoApply"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoApplyLocal" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoApplyLocal" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\AutoApply.lnk"
  Delete "$SMPROGRAMS\AutoApply\AutoApply.lnk"
  RMDir "$SMPROGRAMS\AutoApply"
  DeleteRegKey HKCU "Software\AutoApply\Installer"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoApplyLocal"
  !include "${UNINSTALL_MANIFEST}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
