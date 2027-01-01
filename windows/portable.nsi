; TeleSort without installing: one file. It makes the folder "TeleSort Portable" next to itself, with the program and the list, and opens it.
Unicode true
Target amd64-unicode
!ifndef VER
!define VER "2.8"
!endif
Name "TeleSort Portable"
OutFile "${OUT}"
Icon "icon.ico"
RequestExecutionLevel user
SilentInstall silent
SetCompressor /SOLID lzma
SetCompressorDictSize 32
ManifestDPIAware true
ManifestSupportedOS Win10
VIProductVersion "${VER}.0.0"
VIAddVersionKey "ProductName" "TeleSort Portable"
VIAddVersionKey "FileDescription" "TeleSort Portable"
VIAddVersionKey "FileVersion" "${VER}"
VIAddVersionKey "ProductVersion" "${VER}"
VIAddVersionKey "CompanyName" "abilassg"
VIAddVersionKey "LegalCopyright" "Copyright 2026 abilassg. Apache License 2.0"
!include LogicLib.nsh
!include WinVer.nsh
!include WordFunc.nsh
ReserveFile /plugin Banner.dll

Section
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_OK|MB_ICONSTOP "TeleSort needs Windows 10 or Windows 11."
    Quit
  ${EndIf}
  StrCpy $0 "$EXEDIR\TeleSort Portable"
  StrCpy $1 ""
  ClearErrors
  FileOpen $2 "$0\Program\version.txt" r
  ${IfNot} ${Errors}
    FileRead $2 $1
    FileClose $2
  ${EndIf}
  ${If} $1 != ""
    ${VersionCompare} "$1" "${VER}" $3      ; 2: the one in the folder is older
  ${Else}
    StrCpy $3 2
  ${EndIf}
  ${If} $3 == 2
    ClearErrors
    CreateDirectory "$0\Data"
    FileOpen $2 "$0\Data\telesort.try" w
    ${If} ${Errors}
      MessageBox MB_OK|MB_ICONEXCLAMATION "TeleSort cannot save in this folder:$\r$\n$EXEDIR$\r$\n$\r$\nMove this file to another folder, for example one inside your own user folder or on a USB drive, and open it there."
      Quit
    ${EndIf}
    FileClose $2
    Delete "$0\Data\telesort.try"
    Banner::show /set 76 "TeleSort" "Getting ready. This is needed only the first time."
    ${If} ${FileExists} "$0\Program\TeleSort.exe"
      ExecWait '"$0\Program\TeleSort.exe" --quit'
    ${EndIf}
    Delete "$0\Program\version.txt"
    RMDir /r "$0\Program\app"
    RMDir /r "$0\Program\runtime"
    RMDir /r "$0\Program\licences"
    ClearErrors
    SetOverwrite try
    SetOutPath "$0\Program\app"
    File /r "${IN}\app\*.*"
    SetOutPath "$0\Program\runtime"
    File /r "${IN}\runtime\*.*"
    SetOutPath "$0\Program\licences"
    File "${IN}\licences\*.*"
    SetOutPath "$0\Program"
    File "${IN}\TeleSort.exe"
    SetOutPath "$EXEDIR"
    ${If} ${Errors}
      Banner::destroy
      MessageBox MB_OK|MB_ICONEXCLAMATION "TeleSort could not be prepared. The disk may be full, or a part of it is open. Try again."
      Quit
    ${EndIf}
    FileOpen $2 "$0\Program\portable.txt" w
    FileWrite $2 "This folder holds TeleSort. Your list and your Telegram sign-in are in the folder Data. Do not give that folder to anyone."
    FileClose $2
    FileOpen $2 "$0\Program\version.txt" w
    FileWrite $2 "${VER}"
    FileClose $2
    Banner::destroy
  ${EndIf}
  Exec '"$0\Program\TeleSort.exe"'
SectionEnd
