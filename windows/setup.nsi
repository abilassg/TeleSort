; TeleSort for Windows: one file that installs everything. For the signed-in user only, so no administrator password.
Unicode true
Target amd64-unicode
!define NAME "TeleSort"
!ifndef VER
!define VER "2.8"
!endif
!define UN "Software\Microsoft\Windows\CurrentVersion\Uninstall\TeleSort"
!define RUN "Software\Microsoft\Windows\CurrentVersion\Run"
!define DATA "$LOCALAPPDATA\TeleSort"
Name "${NAME}"
OutFile "${OUT}"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\TeleSort"
InstallDirRegKey HKCU "Software\TeleSort" "Place"
SetCompressor /SOLID lzma
SetCompressorDictSize 32
ManifestDPIAware true
ManifestSupportedOS Win10
BrandingText "Designed by abilassg"
VIProductVersion "${VER}.0.0"
VIAddVersionKey "ProductName" "${NAME}"
VIAddVersionKey "FileDescription" "${NAME} Setup"
VIAddVersionKey "FileVersion" "${VER}"
VIAddVersionKey "ProductVersion" "${VER}"
VIAddVersionKey "CompanyName" "abilassg"
VIAddVersionKey "LegalCopyright" "Copyright 2026 abilassg. Apache License 2.0"

!include MUI2.nsh
!include LogicLib.nsh
!include WinVer.nsh
!include FileFunc.nsh
!include Sections.nsh
!define MUI_ICON "icon.ico"
!define MUI_UNICON "icon.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "side.bmp"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "TeleSort ${VER}"
!define MUI_WELCOMEPAGE_TEXT "This installs TeleSort on this computer, for your Windows account. It is an unofficial app that uses the Telegram API.$\r$\n$\r$\nIf it is already installed, it is updated. Your list, sign-in and files stay.$\r$\n$\r$\nClick Next to continue."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "disclaimer.txt"
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE PlaceLeave
!define MUI_DIRECTORYPAGE_TEXT_TOP "The program goes into this folder. You can keep it, or choose another one."
!insertmacro MUI_PAGE_DIRECTORY
!define MUI_COMPONENTSPAGE_NODESC
!define MUI_COMPONENTSPAGE_TEXT_TOP "Tick what you want."
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "TeleSort is ready"
!define MUI_FINISHPAGE_TEXT "It works in the background. Its icon is near the clock, sometimes behind the small arrow.$\r$\n$\r$\nClosing the window does not stop it. To stop it, right-click the icon and choose Exit."
!define MUI_FINISHPAGE_RUN "$INSTDIR\TeleSort.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open TeleSort"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Var Old
Var Older      ; where version 2.7 or earlier is, which had another name
!define WAS "Telegram Drive"
!define WASDATA "$LOCALAPPDATA\${WAS}"
Function .onInit
  SetShellVarContext current
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_OK|MB_ICONSTOP "TeleSort needs Windows 10 or Windows 11." /SD IDOK
    Abort
  ${EndIf}
  ReadRegStr $Old HKCU "Software\TeleSort" "Place"
  ReadRegStr $Older HKCU "Software\${WAS}" "Place"
  ${If} $Old == ""
  ${AndIf} $Older != ""
  ${AndIf} ${FileExists} "$Older\${WAS}.exe"
    ${GetParent} "$Older" $0
    StrCpy $INSTDIR "$0\TeleSort"
  ${EndIf}
  Call Remember
FunctionEnd

; the folder he chose: a disk or a folder with other things gets its own subfolder, so an uninstall never meets other files
Function Tidy
  StrCpy $0 $INSTDIR 1 -1
  ${If} $0 == "\"
    StrCpy $INSTDIR $INSTDIR -1
  ${EndIf}
  ${IfNot} ${FileExists} "$INSTDIR\TeleSort.exe"
    ${GetFileName} "$INSTDIR" $0
    StrCpy $1 0
    ${If} $INSTDIR == "${DATA}"
      StrCpy $1 1
    ${EndIf}
    ${If} $0 != "TeleSort"
      StrCpy $1 1
    ${EndIf}
    ${If} $1 == 1
      StrCpy $INSTDIR "$INSTDIR\TeleSort"
    ${Else}
      ${DirState} "$INSTDIR" $1
      ${If} $1 == 1
        StrCpy $INSTDIR "$INSTDIR\Program"
      ${EndIf}
    ${EndIf}
  ${EndIf}
FunctionEnd

Function PlaceLeave
  Call Tidy
  ClearErrors
  StrCpy $2 0
  ${IfNot} ${FileExists} "$INSTDIR\*.*"
    StrCpy $2 1
  ${EndIf}
  CreateDirectory "$INSTDIR"
  FileOpen $0 "$INSTDIR\telesort.try" w
  ${If} ${Errors}
    MessageBox MB_OK|MB_ICONEXCLAMATION "Windows does not allow saving in this folder:$\r$\n$INSTDIR$\r$\n$\r$\nChoose another folder, for example one inside your own user folder." /SD IDOK
    ${If} $2 == 1
      RMDir "$INSTDIR"
    ${EndIf}
    Abort
  ${EndIf}
  FileClose $0
  Delete "$INSTDIR\telesort.try"
  ${If} $2 == 1
    RMDir "$INSTDIR"
  ${EndIf}
FunctionEnd

Section "TeleSort" Main
  SectionIn RO
  ${If} ${Silent}
    Call Tidy
  ${EndIf}
  ; stop the running one first
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "${IN}\TeleSort.exe"
  DetailPrint "Closing TeleSort if it is open"
  ExecWait '"$PLUGINSDIR\TeleSort.exe" --quit'
  Call Earlier
  SetOutPath "$INSTDIR"
  ${If} ${FileExists} "$INSTDIR\TeleSort.exe"
    RMDir /r "$INSTDIR\app"
    RMDir /r "$INSTDIR\runtime"
    RMDir /r "$INSTDIR\licences"
  ${EndIf}
  File "${IN}\TeleSort.exe"
  SetOutPath "$INSTDIR\app"
  File /r "${IN}\app\*.*"
  SetOutPath "$INSTDIR\runtime"
  File /r "${IN}\runtime\*.*"
  SetOutPath "$INSTDIR\licences"
  File "${IN}\licences\*.*"
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  ; it was installed in another folder before: that old program goes
  ${If} $Old != ""
  ${AndIf} $Old != $INSTDIR
  ${AndIf} ${FileExists} "$Old\TeleSort.exe"
  ${AndIf} ${FileExists} "$Old\app\main.py"
    RMDir /r "$Old\app"
    RMDir /r "$Old\runtime"
    RMDir /r "$Old\licences"
    Delete "$Old\TeleSort.exe"
    Delete "$Old\Uninstall.exe"
    RMDir "$Old"
  ${EndIf}
  WriteRegStr HKCU "Software\TeleSort" "Place" "$INSTDIR"
  CreateShortCut "$SMPROGRAMS\TeleSort.lnk" "$INSTDIR\TeleSort.exe"
  WriteRegStr HKCU "${UN}" "DisplayName" "${NAME}"
  WriteRegStr HKCU "${UN}" "DisplayVersion" "${VER}"
  WriteRegStr HKCU "${UN}" "Publisher" "abilassg"
  WriteRegStr HKCU "${UN}" "DisplayIcon" "$INSTDIR\TeleSort.exe"
  WriteRegStr HKCU "${UN}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UN}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UN}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UN}" "NoModify" 1
  WriteRegDWORD HKCU "${UN}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD HKCU "${UN}" "EstimatedSize" $0
SectionEnd

Section "Icon on the desktop" Desk
  CreateShortCut "$DESKTOP\TeleSort.lnk" "$INSTDIR\TeleSort.exe"
SectionEnd

Section "Start together with Windows" Auto
  WriteRegStr HKCU "${RUN}" "${NAME}" '"$INSTDIR\TeleSort.exe" --background'
SectionEnd

Section "-rest"
  ${IfNot} ${SectionIsSelected} ${Desk}
    Delete "$DESKTOP\TeleSort.lnk"
  ${EndIf}
  ${IfNot} ${SectionIsSelected} ${Auto}
    DeleteRegValue HKCU "${RUN}" "${NAME}"
  ${EndIf}
SectionEnd

; version 2.7 or earlier: its list and sign-in move over, then that program goes
Function Earlier
  ${If} $Older == ""
  ${OrIfNot} ${FileExists} "$Older\${WAS}.exe"
  ${OrIfNot} ${FileExists} "$Older\app\main.py"
    Return
  ${EndIf}
  DetailPrint "Moving your list from the earlier version"
  ExecWait '"$Older\${WAS}.exe" --quit'
  ${If} ${FileExists} "${WASDATA}\list.db"
  ${AndIfNot} ${FileExists} "${DATA}\list.db"
    RMDir "${DATA}"
    ClearErrors
    Rename "${WASDATA}" "${DATA}"
    ${If} ${Errors}
      ClearErrors
      CreateDirectory "${DATA}"
      CopyFiles /SILENT "${WASDATA}\*.*" "${DATA}"
      ${IfNot} ${FileExists} "${DATA}\list.db"
        MessageBox MB_OK|MB_ICONSTOP "Your list could not be moved from the earlier version. Nothing was changed. Close other programs and run this again." /SD IDOK
        Quit
      ${EndIf}
    ${EndIf}
  ${EndIf}
  RMDir /r "$Older\app"
  RMDir /r "$Older\runtime"
  RMDir /r "$Older\licences"
  Delete "$Older\${WAS}.exe"
  Delete "$Older\Uninstall.exe"
  RMDir "$Older"
  Delete "$SMPROGRAMS\${WAS}.lnk"
  Delete "$DESKTOP\${WAS}.lnk"
  DeleteRegValue HKCU "${RUN}" "${WAS}"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${WAS}"
  DeleteRegKey HKCU "Software\${WAS}"
FunctionEnd

; an update starts with the choices he made before
Function Remember
  ${If} $Old == ""
  ${AndIf} $Older != ""
  ${AndIf} ${FileExists} "$Older\${WAS}.exe"
    ${IfNot} ${FileExists} "$DESKTOP\${WAS}.lnk"
      !insertmacro UnselectSection ${Desk}
    ${EndIf}
    ReadRegStr $0 HKCU "${RUN}" "${WAS}"
    ${If} $0 == ""
      !insertmacro UnselectSection ${Auto}
    ${EndIf}
  ${EndIf}
  ${If} $Old != ""
  ${AndIf} ${FileExists} "$Old\TeleSort.exe"
    ${IfNot} ${FileExists} "$DESKTOP\TeleSort.lnk"
      !insertmacro UnselectSection ${Desk}
    ${EndIf}
    ReadRegStr $0 HKCU "${RUN}" "${NAME}"
    ${If} $0 == ""
      !insertmacro UnselectSection ${Auto}
    ${EndIf}
  ${EndIf}
FunctionEnd

Function un.onInit
  SetShellVarContext current
FunctionEnd

Section "Uninstall"
  ${IfNot} ${FileExists} "$INSTDIR\app\main.py"
    MessageBox MB_OK|MB_ICONEXCLAMATION "TeleSort was not found in this folder. Nothing was removed." /SD IDOK
    Abort
  ${EndIf}
  ExecWait '"$INSTDIR\TeleSort.exe" --quit'
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\licences"
  Delete "$INSTDIR\TeleSort.exe"
  Delete "$INSTDIR\Uninstall.exe"
  SetOutPath "$TEMP"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\TeleSort.lnk"
  Delete "$DESKTOP\TeleSort.lnk"
  DeleteRegValue HKCU "${RUN}" "${NAME}"
  DeleteRegKey HKCU "${UN}"
  DeleteRegKey HKCU "Software\TeleSort"
  ${If} ${FileExists} "${DATA}\list.db"
    MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Also remove the list and the Telegram sign-in from this computer?$\r$\n$\r$\nChoose No if you may install it again. Files in Telegram and your downloads are never touched." /SD IDNO IDNO keep
    RMDir /r "${DATA}"
    keep:
  ${EndIf}
SectionEnd
