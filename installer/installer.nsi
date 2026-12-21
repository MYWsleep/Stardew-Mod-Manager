Unicode true
!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"

!define APP_NAME "星露谷物语 Mod 管理器"
!define APP_VER "2.0.10"
!define APP_VER4 "2.0.10.0"
!define APP_EXE "StardewModManager.exe"
!define PUBLISHER "MYW"
!define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\StardewModManager"
; 路径都相对本脚本：默认取仓库里的 dist\StardewModManager 与 site\download，可用 /DSRC_DIR=... /DOUT_FILE=... 覆盖
!ifndef SRC_DIR
  !define SRC_DIR "${__FILEDIR__}\..\dist\StardewModManager"
!endif
!ifndef OUT_FILE
  !define OUT_FILE "${__FILEDIR__}\..\site\download\StardewModManager-${APP_VER}-setup.exe"
!endif
!ifndef ICON_FILE
  !define ICON_FILE "${__FILEDIR__}\..\icon.ico"
!endif
!define CFG_DIR "$APPDATA\StardewModManager"

Name "${APP_NAME} ${APP_VER}"
OutFile "${OUT_FILE}"
InstallDir "D:\Programs\StardewModManager"
InstallDirRegKey HKCU "Software\StardewModManager" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompress force
BrandingText "${APP_NAME} ${APP_VER} · ${PUBLISHER}"

VIProductVersion "${APP_VER4}"
VIAddVersionKey "ProductName" "${APP_NAME}"
VIAddVersionKey "CompanyName" "${PUBLISHER}"
VIAddVersionKey "FileDescription" "${APP_NAME} 安装程序"
VIAddVersionKey "FileVersion" "${APP_VER}"
VIAddVersionKey "ProductVersion" "${APP_VER}"
VIAddVersionKey "LegalCopyright" "个人作品，免费提供"

!define MUI_ICON "${ICON_FILE}"
!define MUI_UNICON "${ICON_FILE}"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "${APP_NAME} ${APP_VER}"
!define MUI_WELCOMEPAGE_TEXT "这个向导会帮你把 ${APP_NAME} 装到电脑上。$\r$\n$\r$\n软件是个人独立开发、免费提供的工具，用来浏览 Nexus 与 CurseForge 上的星露谷物语模组、下载安装，并管理已装的 SMAPI 模组。$\r$\n$\r$\n点「下一步」继续。"
!define MUI_DIRECTORYPAGE_TEXT_TOP "请选择安装位置。默认装到 D 盘，如果本机没有 D 盘，换成别的目录即可。"
!define MUI_FINISHPAGE_TITLE "安装完成"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${__FILEDIR__}\welcome.bmp"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "${__FILEDIR__}\welcome.bmp"
!define MUI_HEADERIMAGE
!define MUI_HEADERIMAGE_BITMAP "${__FILEDIR__}\header.bmp"
!define MUI_HEADERIMAGE_BITMAP_NOSTRETCH
!define MUI_HEADERIMAGE_RIGHT

Var LangZh
Var LangEn
Var LangSel
Var SkipLang
Var RunApp
Var DeskIcon
Var hRun
Var hDesk
Var DelData
Var hDel

Page custom LangPageShow LangPageLeave
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
Page custom FinishPageShow FinishPageLeave

!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  StrCpy $LangSel "zh-CN"
  StrCpy $RunApp 1
  StrCpy $DeskIcon 1
  StrCpy $SkipLang 0
  ${If} ${FileExists} "${CFG_DIR}\config.json"
    StrCpy $SkipLang 1
  ${EndIf}
FunctionEnd

Function LangPageShow
  ${If} $SkipLang == 1
    Abort
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "界面语言" "选择软件启动后使用的界面语言，之后可以在软件内随时切换。"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}

  ${NSD_CreateLabel} 0 0u 100% 24u "软件支持中文和英文两种界面。选好后点「下一步」。"
  Pop $0

  ${NSD_CreateRadioButton} 0 34u 100% 12u "简体中文（默认）"
  Pop $LangZh
  ${NSD_CreateRadioButton} 0 56u 100% 12u "English"
  Pop $LangEn

  ${If} $LangSel == "en"
    ${NSD_Check} $LangEn
  ${Else}
    ${NSD_Check} $LangZh
  ${EndIf}

  nsDialogs::Show
FunctionEnd

Function LangPageLeave
  ${NSD_GetState} $LangEn $0
  ${If} $0 == ${BST_CHECKED}
    StrCpy $LangSel "en"
  ${Else}
    StrCpy $LangSel "zh-CN"
  ${EndIf}
FunctionEnd

Function FinishPageShow
  !insertmacro MUI_HEADER_TEXT "安装完成" "${APP_NAME} ${APP_VER} 已经装好。"
  GetDlgItem $0 $HWNDPARENT 2
  ShowWindow $0 ${SW_HIDE}
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}

  ${NSD_CreateLabel} 0 0u 100% 22u "第一次启动会请你确认免责声明；游戏路径和 Nexus 账号可以在设置页里填。"
  Pop $0

  ${NSD_CreateCheckbox} 0 32u 100% 12u "立即运行 ${APP_NAME}"
  Pop $hRun
  ${NSD_Check} $hRun

  ${NSD_CreateCheckbox} 0 54u 100% 12u "创建桌面快捷方式"
  Pop $hDesk
  ${NSD_Check} $hDesk

  nsDialogs::Show
FunctionEnd

Function FinishPageLeave
  ${NSD_GetState} $hRun $RunApp
  ${NSD_GetState} $hDesk $DeskIcon

  ${If} $DeskIcon == ${BST_CHECKED}
    CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
  ${EndIf}

  ${If} $RunApp == ${BST_CHECKED}
    Exec '"$INSTDIR\${APP_EXE}"'
  ${EndIf}
FunctionEnd

Section "主程序" SEC_MAIN
  SectionIn RO
  SetOutPath "$INSTDIR"
  File /r "${SRC_DIR}\*.*"

  ${If} $SkipLang == 0
    ${IfNot} ${FileExists} "${CFG_DIR}\config.json"
      CreateDirectory "${CFG_DIR}"
      ClearErrors
      FileOpen $0 "${CFG_DIR}\config.json" w
      ${IfNot} ${Errors}
        ${If} $LangSel == "en"
          FileWrite $0 '{"lang":"en"}'
        ${Else}
          FileWrite $0 '{"lang":"zh-CN"}'
        ${EndIf}
        FileClose $0
      ${EndIf}
    ${EndIf}
  ${EndIf}

  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\卸载 ${APP_NAME}.lnk" "$INSTDIR\Uninstall.exe"

  WriteUninstaller "$INSTDIR\Uninstall.exe"

  WriteRegStr HKCU "Software\StardewModManager" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${REGKEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKCU "${REGKEY}" "DisplayVersion" "${APP_VER}"
  WriteRegStr HKCU "${REGKEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKCU "${REGKEY}" "DisplayIcon" "$INSTDIR\${APP_EXE}"
  WriteRegStr HKCU "${REGKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${REGKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${REGKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${REGKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${REGKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "${REGKEY}" "EstimatedSize" "$0"

  ; 自更新走静默安装时没有完成页，装完直接重新打开管理器
  ${If} ${Silent}
    Exec '"$INSTDIR\${APP_EXE}"'
  ${EndIf}
SectionEnd

UninstPage uninstConfirm
UninstPage custom un.DelPageShow un.DelPageLeave
UninstPage instfiles

Function un.onInit
  StrCpy $DelData 0
FunctionEnd

Function un.DelPageShow
  !insertmacro MUI_HEADER_TEXT "卸载 ${APP_NAME}" "确认要卸载吗？"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 0u 100% 34u "卸载只会删除软件本身，你的设置和已下载的模组压缩包会保留。$\r$\n如果想一并清掉，勾选下面的选项。"
  Pop $0
  ${NSD_CreateCheckbox} 0 44u 100% 24u "同时删除配置与已下载的 Mod（${CFG_DIR}，不可恢复）"
  Pop $hDel
  nsDialogs::Show
FunctionEnd

Function un.DelPageLeave
  ${NSD_GetState} $hDel $DelData
FunctionEnd

Section "Uninstall"
  Delete "$DESKTOP\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\卸载 ${APP_NAME}.lnk"
  RMDir "$SMPROGRAMS\${APP_NAME}"

  DeleteRegKey HKCU "${REGKEY}"
  DeleteRegValue HKCU "Software\StardewModManager" "InstallDir"
  DeleteRegKey /ifempty HKCU "Software\StardewModManager"

  ${If} $DelData == ${BST_CHECKED}
    RMDir /r "${CFG_DIR}"
  ${EndIf}

  RMDir /r "$INSTDIR"
SectionEnd
