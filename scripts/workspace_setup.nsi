Unicode true
!ifdef SETUP_AMD64
Target amd64-unicode
!endif
!include "MUI2.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"

Name "Work Space ${VERSION}"
OutFile "${SETUP_FILE}"
InstallDir "$LOCALAPPDATA\Programs\WorkSpace"
InstallDirRegKey HKCU "Software\WorkSpace" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 16
ShowInstDetails show

Var AutoRestart
Var InstallMutex
Var WaitHandle
Var PrepareOnly
!ifdef PATCH_DIR
Var Bundle
!endif

!define MUI_ICON "..\assets\workspace.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\WorkSpace.exe"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipUpdatePage
!insertmacro MUI_PAGE_DIRECTORY
!define MUI_PAGE_CUSTOMFUNCTION_SHOW ShowUpdateProgress
!insertmacro MUI_PAGE_INSTFILES
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipUpdatePage
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Korean"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "Windows 64비트에서 설치할 수 있습니다."
    Abort
  ${EndIf}
  SetRegView 64
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\WorkSpaceInstalling") p.r1 ?e'
  Pop $2
  StrCmp $1 0 blocked
  StrCmp $2 183 blocked

  StrCpy $InstallMutex $1
  ${GetParameters} $0
  ${GetOptions} $0 "/AUTORESTART=" $AutoRestart
  ; Older clients hand off the verified download after shutting down.
  StrCmp $AutoRestart "1" legacy_update
  IfSilent 0 normal_install
  ClearErrors
  ${GetOptions} $0 "/PREPARE=" $PrepareOnly
  IfErrors normal_install
  ; The app passes a fresh, empty staging directory via /D. Only unpack
  ; there, never change the live launcher, shortcuts or version selection.
  StrCmp $PrepareOnly "1" 0 normal_install
  IfFileExists "$INSTDIR\.workspace-stage" 0 blocked
  IfFileExists "$INSTDIR\current.json" blocked done
  legacy_update:
  SetAutoClose true
  normal_install:
  ClearErrors
  ${GetOptions} $0 "/WAITPID=" $0
  IfErrors check_running
  System::Call 'kernel32::OpenProcess(i 0x100000, i 0, i r0) p.r1 ?e'
  Pop $2
  StrCmp $1 0 0 remember_process
  StrCmp $2 87 check_running blocked
  remember_process:
  StrCpy $WaitHandle $1
  Goto done

  check_running:
  System::Call 'kernel32::OpenMutexW(i 0x100000, i 0, w "Local\WorkSpaceRunning") p.r0'
  StrCmp $0 0 done
  System::Call 'kernel32::CloseHandle(p r0)'
  blocked:
  SetErrorLevel 1
  IfSilent +2
  MessageBox MB_ICONSTOP "Work Space를 종료한 뒤 설치해 주세요."
  Abort
  done:
FunctionEnd

Function SkipUpdatePage
  StrCmp $AutoRestart "1" 0 done
  Abort
  done:
FunctionEnd

Function ShowUpdateProgress
  StrCmp $AutoRestart "1" 0 done
  SendMessage $HWNDPARENT ${WM_SETTEXT} 0 "STR:Work Space 업데이트"
  !insertmacro MUI_HEADER_TEXT "Work Space 업데이트" "완료되면 자동으로 다시 시작됩니다."
  SetDetailsView hide
  SetDetailsPrint none
  done:
FunctionEnd

Function .onInstSuccess
  StrCmp $AutoRestart "1" 0 done
  System::Call 'kernel32::CloseHandle(p $InstallMutex)'
  ClearErrors
  ; Keep the previous version active until the new menu reports ready.
  Exec '"$INSTDIR\WorkSpace.exe" --activate "${VERSION}" 0'
  IfErrors 0 done
  SetErrorLevel 1
  MessageBox MB_ICONEXCLAMATION "설치는 완료됐습니다. 바탕화면에서 Work Space를 다시 실행해 주세요."
  done:
FunctionEnd

Section "Work Space"
  StrCmp $PrepareOnly "1" install_files
  ; The process handle refers to the exact
  ; original instance even if Windows subsequently reuses its PID.
  StrCmp $WaitHandle "" check_instance
  DetailPrint "기존 Work Space 종료를 기다리고 있습니다…"
  wait_for_exit:
  System::Call 'kernel32::WaitForSingleObject(p $WaitHandle, i 60000) i.r2'
  StrCmp $2 0 release_handle
  IfSilent stop_install
  MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Work Space가 아직 종료되지 않았습니다. 열려 있는 작업을 저장하고 Work Space를 닫은 뒤 다시 시도해 주세요." IDRETRY wait_for_exit
  Goto stop_install
  release_handle:
  System::Call 'kernel32::CloseHandle(p $WaitHandle)'
  StrCpy $WaitHandle ""
  check_instance:
  System::Call 'kernel32::OpenMutexW(i 0x100000, i 0, w "Local\WorkSpaceRunning") p.r0'
  StrCmp $0 0 install_files
  System::Call 'kernel32::CloseHandle(p r0)'
  IfSilent stop_install
  MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "실행 중인 Work Space를 닫은 뒤 다시 시도해 주세요." IDRETRY check_instance
  stop_install:
  SetErrorLevel 1
  Abort
  install_files:
  SetRegView 64
  SetShellVarContext current
!ifdef PATCH_DIR
  InitPluginsDir
  StrCpy $Bundle "$PLUGINSDIR"
  StrCmp $PrepareOnly "1" 0 +2
  StrCpy $Bundle "$INSTDIR"
  SetOutPath "$Bundle"
  File "${PATCH_DIR}\patch.json"
  File "${PAYLOAD}\WorkSpace.exe"
  SetOutPath "$Bundle\changed"
  File /r "${PATCH_DIR}\changed\*"
  StrCmp $PrepareOnly "1" prepared
  DetailPrint "기존 파일을 확인하고 변경 사항을 적용하고 있습니다…"
  SetOutPath "$INSTDIR"
  ExecWait '"$PLUGINSDIR\WorkSpace.exe" --prepare-patch "$INSTDIR" "$PLUGINSDIR" "${VERSION}"' $0
  IfErrors patch_failed
  StrCmp $0 0 0 patch_failed
  System::Call 'kernel32::CopyFileW(w "$PLUGINSDIR\WorkSpace.exe", w "$INSTDIR\.workspace-launcher.tmp", i 0) i.r0'
  StrCmp $0 0 patch_failed
  System::Call 'kernel32::MoveFileExW(w "$INSTDIR\.workspace-launcher.tmp", w "$INSTDIR\WorkSpace.exe", i 9) i.r0'
  StrCmp $0 0 patch_failed
  StrCmp $AutoRestart "1" patch_ready
  File /oname=.workspace-current.tmp "${PAYLOAD}\current.json"
  System::Call 'kernel32::MoveFileExW(w "$INSTDIR\.workspace-current.tmp", w "$INSTDIR\current.json", i 9) i.r0'
  StrCmp $0 0 patch_failed patch_ready
  patch_failed:
  Delete "$INSTDIR\.workspace-current.tmp"
  Delete "$INSTDIR\.workspace-launcher.tmp"
  IfSilent +2
  MessageBox MB_ICONSTOP "패치를 적용할 수 없습니다. Work Space를 다시 열고 전체 업데이트를 사용하세요."
  SetErrorLevel 1
  Abort
  patch_ready:
!else
  SetOutPath "$INSTDIR\versions\${VERSION}"
  File /r "${PAYLOAD}\versions\${VERSION}\*"
  StrCmp $PrepareOnly "1" prepared
  SetOutPath "$INSTDIR"
  File "${PAYLOAD}\WorkSpace.exe"
  StrCmp $AutoRestart "1" 0 write_current
  IfFileExists "$INSTDIR\current.json" keep_current
  write_current:
  File "${PAYLOAD}\current.json"
  keep_current:
!endif
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\Work Space"
  CreateShortCut "$SMPROGRAMS\Work Space\Work Space.lnk" "$INSTDIR\WorkSpace.exe"
  CreateShortCut "$DESKTOP\Work Space.lnk" "$INSTDIR\WorkSpace.exe"
  WriteRegStr HKCU "Software\WorkSpace" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\WorkSpace" "DisplayName" "Work Space"
  StrCmp $AutoRestart "1" +2
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\WorkSpace" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\WorkSpace" "DisplayIcon" "$INSTDIR\WorkSpace.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\WorkSpace" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  prepared:
SectionEnd

Section "Uninstall"
  SetRegView 64
  SetShellVarContext current
  Delete "$DESKTOP\Work Space.lnk"
  Delete "$SMPROGRAMS\Work Space\Work Space.lnk"
  RMDir "$SMPROGRAMS\Work Space"
  Delete "$INSTDIR\WorkSpace.exe"
  Delete "$INSTDIR\current.json"
  Delete "$INSTDIR\Uninstall.exe"
  Delete "$INSTDIR\downloads\WorkSpace-Setup-*-x64.exe"
  Delete "$INSTDIR\downloads\WorkSpace-Patch-*-x64.exe"
  Delete "$INSTDIR\downloads\WorkSpace-Setup-*-x64.part"
  RMDir "$INSTDIR\downloads"
  RMDir /r "$INSTDIR\versions\${VERSION}"
  RMDir "$INSTDIR\versions"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\WorkSpace"
  DeleteRegValue HKCU "Software\WorkSpace" "InstallDir"
SectionEnd
