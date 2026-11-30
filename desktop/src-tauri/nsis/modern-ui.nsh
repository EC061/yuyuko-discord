; Modern dark UI for the WoWS Stats Police NSIS installer.
;
; Included by `installer.nsi` (our fork of Tauri's NSIS template). It replaces the classic
; Welcome / Directory / Finish wizard pages with two full-window custom pages, gives every page
; (installer and uninstaller) a dark palette that matches the app's "Porcelain Police · Dark"
; theme, dark title bar + dark buttons on Windows 10/11, Segoe UI / Microsoft YaHei UI fonts and a
; slim accent progress bar.
;
; Everything here is cosmetic: install logic still lives in `installer.nsi` and Tauri's includes.
; Assets (`art-*.bmp`, `logo.ico`) are produced by `generate_art.py` in this directory.

!define MODERN_ASSETS "${TAURIDIR}\nsis"

; ----------------------------------------------------------------------------------------------
; Palette (RRGGBB for SetCtlColors / MUI, 0x00BBGGRR COLORREF for raw Win32 messages)
; ----------------------------------------------------------------------------------------------
!define MODERN_BG          "0F1727"
!define MODERN_SURFACE     "141E31"
!define MODERN_TEXT        "EEF2F8"
!define MODERN_TEXT_2      "C1CBDB"
!define MODERN_MUTED       "8696AD"
!define MODERN_ACCENT_TEXT "7CB0FF"
!define MODERN_WARNING     "FBBF24"
!define MODERN_BG_REF      0x0027170F
!define MODERN_SURFACE_REF 0x00311E14
!define MODERN_BORDER_REF  0x004A3224
!define MODERN_TEXT_REF    0x00F8F2EE
!define MODERN_TEXT_2_REF  0x00DBCBC1
!define MODERN_ACCENT_REF  0x00F6823B

; Static control styles (values combined by hand: `NSD_AddStyle` takes a single number)
!define MODERN_SS_NOPREFIX       0x0080
!define MODERN_SS_NOPREFIX_PATH  0x8080 ; SS_NOPREFIX | SS_PATHELLIPSIS
!define MODERN_SS_NOPREFIX_VCENT 0x0280 ; SS_NOPREFIX | SS_CENTERIMAGE (vertically centred single line)

; ----------------------------------------------------------------------------------------------
; Modern UI 2 integration, must come before the first MUI page macro
; ----------------------------------------------------------------------------------------------
; Uninstaller icon matching the installer's (Tauri leaves NSIS' stock icon otherwise)
!ifndef MUI_UNICON
  !define MUI_UNICON "${MODERN_ASSETS}\logo.ico"
!endif
!define MUI_BGCOLOR "${MODERN_BG}"
!define MUI_TEXTCOLOR "${MODERN_TEXT}"
!define MUI_CUSTOMFUNCTION_GUIINIT Modern.GUIInit
!define MUI_CUSTOMFUNCTION_UNGUIINIT un.Modern.GUIInit
!define MUI_INSTFILESPAGE_COLORS "${MODERN_TEXT_2} ${MODERN_BG}"
!define MUI_INSTFILESPAGE_PROGRESSBAR "smooth"

; The progress page only shows a status line and the progress bar, and moves on by itself
ShowInstDetails nevershow
ShowUninstDetails nevershow
AutoCloseWindow true

; ----------------------------------------------------------------------------------------------
; State
; ----------------------------------------------------------------------------------------------
Var Modern.Dialog
Var Modern.W          ; client size of the full-window page, px
Var Modern.H
Var Modern.ArtW       ; side panel width, px
Var Modern.X0         ; left edge of the content column, px
Var Modern.CW         ; width of the content column, px
Var Modern.Art
Var Modern.ArtBitmap
Var Modern.ArtFile
Var Modern.Logo
Var Modern.LogoIcon
Var Modern.TitleFont
Var Modern.LeadFont
Var Modern.BodyFont
Var Modern.CaptionFont
Var Modern.PathLabel
Var Modern.ShortcutCheckbox
Var Modern.DesktopShortcut ; 1 when the user wants a desktop shortcut
Var Modern.LaunchCheckbox
Var Modern.ChromeArt       ; full-window chrome of the progress page (children of $HWNDPARENT)
Var Modern.ChromeArtBitmap
Var Modern.ChromeLogo
Var Modern.ChromeLogoIcon
Var Modern.ChromeTitle
Var Modern.ChromeSub
Var Modern.ChromeText
Var Modern.ExistingState   ; "", "older", "same" or "newer"
Var Modern.UninstallFirst  ; 1 when the previous install must be removed first (WiX / blocked downgrade)

; Converts per-mille of the page height into pixels
!macro MODERN_PX OUT PERMILLE
  IntOp ${OUT} $Modern.H * ${PERMILLE}
  IntOp ${OUT} ${OUT} / 1000
!macroend

; Creates a themed, non-prefix static label
!macro MODERN_LABEL OUT X Y W H TEXT FONT COLOR STYLE
  ${NSD_CreateLabel} ${X} ${Y} ${W} ${H} "${TEXT}"
  Pop ${OUT}
  ${NSD_AddStyle} ${OUT} ${STYLE}
  SetCtlColors ${OUT} "${COLOR}" "${MODERN_BG}"
  SendMessage ${OUT} ${WM_SETFONT} ${FONT} 1
!macroend

; ----------------------------------------------------------------------------------------------
; Window chrome shared by the installer and the uninstaller
; ----------------------------------------------------------------------------------------------
!macro MODERN_THEME_OUTER_WINDOW
  Push $0
  Push $1

  ; Dark outer dialog, no etched separators or branding text
  SetCtlColors $HWNDPARENT "${MODERN_TEXT}" "${MODERN_BG}"
  GetDlgItem $0 $HWNDPARENT 1028
  ShowWindow $0 ${SW_HIDE}
  GetDlgItem $0 $HWNDPARENT 1256
  ShowWindow $0 ${SW_HIDE}
  GetDlgItem $0 $HWNDPARENT 1035
  ShowWindow $0 ${SW_HIDE}
  GetDlgItem $0 $HWNDPARENT 1036
  ShowWindow $0 ${SW_HIDE}
  GetDlgItem $0 $HWNDPARENT 1045
  ShowWindow $0 ${SW_HIDE}

  ; Page header: larger title, muted subtitle (MUI already paints both on MUI_BGCOLOR)
  GetDlgItem $0 $HWNDPARENT 1037
  CreateFont $1 "$(modernFontStrong)" 12 $(modernFontStrongWeight)
  SendMessage $0 ${WM_SETFONT} $1 0
  GetDlgItem $0 $HWNDPARENT 1038
  SetCtlColors $0 "${MODERN_MUTED}" "${MODERN_BG}"

  ; Dark push buttons (Windows 10 1809+; older systems silently keep the default theme)
  GetDlgItem $0 $HWNDPARENT 1
  System::Call 'uxtheme::SetWindowTheme(p r0, w "DarkMode_Explorer", p 0)'
  GetDlgItem $0 $HWNDPARENT 2
  System::Call 'uxtheme::SetWindowTheme(p r0, w "DarkMode_Explorer", p 0)'
  GetDlgItem $0 $HWNDPARENT 3
  System::Call 'uxtheme::SetWindowTheme(p r0, w "DarkMode_Explorer", p 0)'

  ; Dark title bar; on Windows 11 also paint caption + border in the page colours
  System::Call 'dwmapi::DwmSetWindowAttribute(p $HWNDPARENT, i 20, *i 1, i 4) i .r0'
  ${If} $0 != 0
    System::Call 'dwmapi::DwmSetWindowAttribute(p $HWNDPARENT, i 19, *i 1, i 4)'
  ${EndIf}
  System::Call 'dwmapi::DwmSetWindowAttribute(p $HWNDPARENT, i 35, *i ${MODERN_BG_REF}, i 4)'
  System::Call 'dwmapi::DwmSetWindowAttribute(p $HWNDPARENT, i 36, *i ${MODERN_TEXT_REF}, i 4)'
  System::Call 'dwmapi::DwmSetWindowAttribute(p $HWNDPARENT, i 34, *i ${MODERN_BORDER_REF}, i 4)'

  Pop $1
  Pop $0
!macroend

; Functions needed by both the installer and the uninstaller (`un.` prefixed copies)
!macro MODERN_SHARED_FUNCTIONS UN

  ; Classic (unthemed) smooth progress bar so the accent colour applies, slimmer and borderless.
  ; Stack in: progress bar HWND
  Function ${UN}Modern.ThemeProgressBar
    Exch $1
    Push $2
    Push $3
    Push $4
    Push $5
    Push $6
    Push $7
    Push $8

    System::Call 'uxtheme::SetWindowTheme(p r1, w "", w "")'
    System::Call 'user32::GetWindowLongW(p r1, i -16) i .r2'
    IntOp $2 $2 & 0xFF7FFFFF ; ~WS_BORDER
    System::Call 'user32::SetWindowLongW(p r1, i -16, i r2)'
    System::Call 'user32::GetWindowLongW(p r1, i -20) i .r2'
    IntOp $2 $2 & 0xFFFDFDFF ; ~(WS_EX_CLIENTEDGE | WS_EX_STATICEDGE)
    System::Call 'user32::SetWindowLongW(p r1, i -20, i r2)'
    SendMessage $1 0x0409 0 ${MODERN_ACCENT_REF}  ; PBM_SETBARCOLOR
    SendMessage $1 0x2001 0 ${MODERN_SURFACE_REF} ; PBM_SETBKCOLOR

    ; Shrink to 40% of its height, centred on the original box
    System::Call 'user32::GetParent(p r1) p .r3'
    System::Call '*(i, i, i, i) p .r4'
    System::Call 'user32::GetWindowRect(p r1, p r4)'
    System::Call 'user32::MapWindowPoints(p 0, p r3, p r4, i 2)'
    System::Call '*$4(i .r5, i .r6, i .r7, i .r8)'
    System::Free $4
    IntOp $7 $7 - $5 ; width
    IntOp $8 $8 - $6 ; height
    IntOp $2 $8 * 2
    IntOp $2 $2 / 5
    ${If} $2 < 4
      StrCpy $2 4
    ${EndIf}
    IntOp $3 $8 - $2
    IntOp $3 $3 / 2
    IntOp $6 $6 + $3
    ; SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
    System::Call 'user32::SetWindowPos(p r1, p 0, i r5, i r6, i r7, i r2, i 0x34)'

    Pop $8
    Pop $7
    Pop $6
    Pop $5
    Pop $4
    Pop $3
    Pop $2
    Pop $1
  FunctionEnd

  ; Applies the palette to an inner page dialog and every control on it.
  ; Stack in: dialog HWND
  Function ${UN}Modern.ThemeInnerDialog
    Exch $0
    Push $1
    Push $2
    Push $3

    SetCtlColors $0 "${MODERN_TEXT}" "${MODERN_BG}"
    FindWindow $1 "" "" $0
    ${DoWhile} $1 <> 0
      System::Call 'user32::GetClassNameW(p r1, w .r2, i 64)'
      ${If} $2 == "Static"
        SetCtlColors $1 "${MODERN_TEXT_2}" "${MODERN_BG}"
      ${ElseIf} $2 == "Button"
        System::Call 'user32::GetWindowLongW(p r1, i -16) i .r3'
        IntOp $3 $3 & 0xF
        ${If} $3 <= 1 ; BS_PUSHBUTTON / BS_DEFPUSHBUTTON
          System::Call 'uxtheme::SetWindowTheme(p r1, w "DarkMode_Explorer", p 0)'
        ${ElseIf} $3 <> 11 ; anything but BS_OWNERDRAW (nsDialogs links draw themselves)
          ; Themed check boxes / radios ignore the text colour, classic ones honour it
          System::Call 'uxtheme::SetWindowTheme(p r1, w "", w "")'
          SetCtlColors $1 "${MODERN_TEXT_2}" "${MODERN_BG}"
        ${EndIf}
      ${ElseIf} $2 == "Edit"
        SetCtlColors $1 "${MODERN_TEXT}" "${MODERN_SURFACE}"
        System::Call 'uxtheme::SetWindowTheme(p r1, w "DarkMode_Explorer", p 0)'
      ${ElseIf} $2 == "msctls_progress32"
        Push $1
        Call ${UN}Modern.ThemeProgressBar
      ${ElseIf} $2 == "SysListView32"
        SendMessage $1 0x1001 0 ${MODERN_BG_REF}     ; LVM_SETBKCOLOR
        SendMessage $1 0x1026 0 ${MODERN_BG_REF}     ; LVM_SETTEXTBKCOLOR
        SendMessage $1 0x1024 0 ${MODERN_TEXT_2_REF} ; LVM_SETTEXTCOLOR
        System::Call 'uxtheme::SetWindowTheme(p r1, w "DarkMode_Explorer", p 0)'
      ${EndIf}
      FindWindow $1 "" "" $0 $1
    ${Loop}

    Pop $3
    Pop $2
    Pop $1
    Pop $0
  FunctionEnd

  Function ${UN}Modern.ThemeCurrentPage
    Push $0
    FindWindow $0 "#32770" "" $HWNDPARENT
    Push $0
    Call ${UN}Modern.ThemeInnerDialog
    Pop $0
  FunctionEnd

!macroend

!insertmacro MODERN_SHARED_FUNCTIONS ""
!insertmacro MODERN_SHARED_FUNCTIONS "un."

Function Modern.GUIInit
  !insertmacro MODERN_THEME_OUTER_WINDOW
  InitPluginsDir
  File "/oname=$PLUGINSDIR\modern-logo.ico" "${MODERN_ASSETS}\logo.ico"
FunctionEnd

Function un.Modern.GUIInit
  !insertmacro MODERN_THEME_OUTER_WINDOW
FunctionEnd

Function un.Modern.InstFilesShow
  Call un.Modern.ThemeCurrentPage
FunctionEnd

; ----------------------------------------------------------------------------------------------
; Uninstaller: themed confirm page that keeps Tauri's `Delete app data` checkbox
; ----------------------------------------------------------------------------------------------

; Moves a control right below the lowest visible sibling (Tauri positions the checkbox in fixed
; pixels, which can overlap the folder box now that the dialog font is larger).
; Stack in: dialog HWND, control HWND (pushed in that order)
Function un.Modern.PlaceBelowSiblings
  Exch $0 ; control
  Exch
  Exch $1 ; dialog
  Push $2
  Push $3
  Push $4
  Push $5
  Push $6
  Push $7

  StrCpy $3 0 ; lowest bottom edge so far
  System::Call '*(i, i, i, i) p .r4'
  FindWindow $2 "" "" $1
  ${DoWhile} $2 <> 0
    ${If} $2 <> $0
      System::Call 'user32::IsWindowVisible(p r2) i .r5'
      ${If} $5 <> 0
        System::Call 'user32::GetWindowRect(p r2, p r4)'
        System::Call 'user32::MapWindowPoints(p 0, p r1, p r4, i 2)'
        System::Call '*$4(i, i, i, i .r5)'
        ${If} $5 > $3
          StrCpy $3 $5
        ${EndIf}
      ${EndIf}
    ${EndIf}
    FindWindow $2 "" "" $1 $2
  ${Loop}

  System::Call 'user32::GetWindowRect(p r0, p r4)'
  System::Call 'user32::MapWindowPoints(p 0, p r1, p r4, i 2)'
  System::Call '*$4(i .r5, i .r6, i, i)'
  System::Free $4
  ; Gap of ~10px at 96 DPI
  System::Call 'user32::GetDpiForWindow(p r1) i .r7'
  ${If} $7 == "error"
  ${OrIf} $7 = 0
    StrCpy $7 96
  ${EndIf}
  IntOp $7 $7 * 10
  IntOp $7 $7 / 96
  IntOp $3 $3 + $7
  ${If} $3 > $6
    ; SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
    System::Call 'user32::SetWindowPos(p r0, p 0, i r5, i r3, i 0, i 0, i 0x15)'
  ${EndIf}

  Pop $7
  Pop $6
  Pop $5
  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

Function un.Modern.ConfirmShow
  Call un.ConfirmShow
  Push $0
  FindWindow $0 "#32770" "" $HWNDPARENT
  Push $0
  Call un.Modern.ThemeInnerDialog
  Push $0
  Push $DeleteAppDataCheckbox
  Call un.Modern.PlaceBelowSiblings
  Pop $0
FunctionEnd

; ----------------------------------------------------------------------------------------------
; Installer: full-window welcome / finish pages
; ----------------------------------------------------------------------------------------------

; Hides (or restores) the header texts the full-window pages cover, like MUI's welcome page does
!macro MODERN_HEADER_VISIBLE SHOW
  Push $0
  GetDlgItem $0 $HWNDPARENT 1037
  ShowWindow $0 ${SHOW}
  GetDlgItem $0 $HWNDPARENT 1038
  ShowWindow $0 ${SHOW}
  GetDlgItem $0 $HWNDPARENT 1039
  ShowWindow $0 ${SHOW}
  Pop $0
!macroend

; Derives the panel / content column geometry from $Modern.W x $Modern.H
Function Modern.ComputeLayout
  Push $0
  IntOp $Modern.ArtW $Modern.H * 48 ; same aspect as generate_art.py
  IntOp $Modern.ArtW $Modern.ArtW / 100
  !insertmacro MODERN_PX $0 62
  IntOp $Modern.X0 $Modern.ArtW + $0
  !insertmacro MODERN_PX $0 52
  IntOp $Modern.CW $Modern.W - $Modern.X0
  IntOp $Modern.CW $Modern.CW - $0
  Pop $0
FunctionEnd

; Extracts the side artwork rendered closest above the panel height (GDI scaling is crude)
Function Modern.ExtractArt
  ${If} $Modern.ArtFile == ""
    StrCpy $Modern.ArtFile "$PLUGINSDIR\modern-art.bmp"
    ${If} $Modern.H <= 360
      File "/oname=$Modern.ArtFile" "${MODERN_ASSETS}\art-360.bmp"
    ${ElseIf} $Modern.H <= 480
      File "/oname=$Modern.ArtFile" "${MODERN_ASSETS}\art-480.bmp"
    ${ElseIf} $Modern.H <= 640
      File "/oname=$Modern.ArtFile" "${MODERN_ASSETS}\art-640.bmp"
    ${ElseIf} $Modern.H <= 860
      File "/oname=$Modern.ArtFile" "${MODERN_ASSETS}\art-860.bmp"
    ${Else}
      File "/oname=$Modern.ArtFile" "${MODERN_ASSETS}\art-1150.bmp"
    ${EndIf}
  ${EndIf}
FunctionEnd

Function Modern.CreateFonts
  ${If} $Modern.BodyFont == ""
    CreateFont $Modern.TitleFont "$(modernFontStrong)" 16 $(modernFontStrongWeight)
    CreateFont $Modern.LeadFont "$(modernFont)" 11 400
    CreateFont $Modern.BodyFont "$(modernFont)" 9 400
    CreateFont $Modern.CaptionFont "$(modernFontStrong)" 8 $(modernFontStrongWeight)
  ${EndIf}
FunctionEnd

; Creates the full-window nsDialogs page, the side artwork and the logo + title block
; Stack in: title text
Function Modern.CreatePageShell
  Exch $0 ; title
  Push $1
  Push $2
  Push $3
  Push $4

  Call Modern.CreateFonts
  Call Modern.DestroyInstFilesChrome
  nsDialogs::Create 1044
  Pop $Modern.Dialog
  ${If} $Modern.Dialog == "error"
    Abort
  ${EndIf}
  SetCtlColors $Modern.Dialog "${MODERN_TEXT}" "${MODERN_BG}"

  ; Measure the page so the layout follows DPI and dialog font
  System::Call '*(i, i, i, i) p .r1'
  System::Call 'user32::GetClientRect(p $Modern.Dialog, p r1)'
  System::Call '*$1(i, i, i .r2, i .r3)'
  System::Free $1
  StrCpy $Modern.W $2
  StrCpy $Modern.H $3
  Call Modern.ComputeLayout

  ${NSD_CreateBitmap} 0 0 $Modern.ArtW $Modern.H ""
  Pop $Modern.Art
  Call Modern.ExtractArt
  LoadAndSetImage /STRINGID /RESIZETOFIT $Modern.Art ${IMAGE_BITMAP} ${LR_LOADFROMFILE} "$Modern.ArtFile" $Modern.ArtBitmap

  ; Logo
  !insertmacro MODERN_PX $1 42  ; top
  !insertmacro MODERN_PX $2 118 ; size
  ${NSD_CreateIcon} $Modern.X0 $1 $2 $2 ""
  Pop $Modern.Logo
  SetCtlColors $Modern.Logo "" "${MODERN_BG}"
  LoadAndSetImage /STRINGID /RESIZETOFIT $Modern.Logo ${IMAGE_ICON} ${LR_LOADFROMFILE} "$PLUGINSDIR\modern-logo.ico" $Modern.LogoIcon

  ; Title + subtitle to the right of the logo
  !insertmacro MODERN_PX $1 36
  IntOp $2 $2 + $1
  IntOp $3 $Modern.X0 + $2 ; x
  IntOp $4 $Modern.CW - $2 ; width
  !insertmacro MODERN_PX $1 36
  !insertmacro MODERN_PX $2 82
  !insertmacro MODERN_LABEL $2 $3 $1 $4 $2 "$0" $Modern.TitleFont ${MODERN_TEXT} ${MODERN_SS_NOPREFIX_VCENT}
  !insertmacro MODERN_PX $1 116
  !insertmacro MODERN_PX $2 50
  !insertmacro MODERN_LABEL $2 $3 $1 $4 $2 "$(modernBrand)  ·  v${VERSION}" $Modern.BodyFont ${MODERN_ACCENT_TEXT} ${MODERN_SS_NOPREFIX_VCENT}

  !insertmacro MODERN_HEADER_VISIBLE ${SW_HIDE}

  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

Function Modern.DestroyPageShell
  !insertmacro MODERN_HEADER_VISIBLE ${SW_SHOW}
  ${NSD_FreeImage} $Modern.ArtBitmap
  ${NSD_FreeIcon} $Modern.LogoIcon
FunctionEnd

; Check box drawn by the theme (no text) + a separate label, because themed check boxes ignore
; the text colour and would render dark text on the dark page.
; Stack in: label text, y (px), initial state (1/0). Stack out: check box HWND
Function Modern.CreateCheckRow
  Exch $0 ; state
  Exch
  Exch $1 ; y
  Exch 2
  Exch $2 ; text
  Push $3
  Push $4
  Push $5

  !insertmacro MODERN_PX $3 58 ; row height
  ${NSD_CreateCheckbox} $Modern.X0 $1 $3 $3 ""
  Pop $4
  SetCtlColors $4 "${MODERN_TEXT_2}" "${MODERN_BG}"
  System::Call 'uxtheme::SetWindowTheme(p r4, w "DarkMode_Explorer", p 0)'
  ${If} $0 = 1
    ${NSD_Check} $4
  ${EndIf}

  IntOp $5 $Modern.X0 + $3
  IntOp $0 $Modern.CW - $3
  !insertmacro MODERN_LABEL $3 $5 $1 $0 $3 "$2" $Modern.BodyFont ${MODERN_TEXT_2} ${MODERN_SS_NOPREFIX_VCENT}
  ; Clicking the label toggles the box; nsDialogs keeps the box handle in the label's user data
  nsDialogs::SetUserData $3 $4
  ${NSD_OnClick} $3 Modern.OnCheckLabelClick

  StrCpy $0 $4 ; result
  Pop $5
  Pop $4
  Pop $3
  Pop $2
  Exch
  Pop $1
  Exch $0
FunctionEnd

Function Modern.OnCheckLabelClick
  Exch $0 ; label
  Push $1
  nsDialogs::GetUserData $0
  Pop $0
  ${NSD_GetState} $0 $1
  ${If} $1 = ${BST_CHECKED}
    ${NSD_Uncheck} $0
  ${Else}
    ${NSD_Check} $0
  ${EndIf}
  Pop $1
  Pop $0
FunctionEnd

; Looks for a previous installation the same way Tauri's reinstall page does, without its UI
Function Modern.DetectExisting
  StrCpy $Modern.ExistingState ""
  StrCpy $Modern.UninstallFirst 0

  Call FindWixInstall
  ${If} $WixSearchResult != ""
    StrCpy $WixUninstallKey "$WixSearchResult"
    StrCpy $Modern.UninstallFirst 1
    ReadRegStr $ExistingVersion HKLM "$WixUninstallKey" "DisplayVersion"
  ${Else}
    ReadRegStr $ExistingUninstallKeyValue SHCTX "${UNINSTKEY}" ""
    ReadRegStr $ExistingUninstallString SHCTX "${UNINSTKEY}" "UninstallString"
    ${If} "$ExistingUninstallKeyValue$ExistingUninstallString" == ""
      Return
    ${EndIf}
    ReadRegStr $ExistingVersion SHCTX "${UNINSTKEY}" "DisplayVersion"
  ${EndIf}

  nsis_tauri_utils::SemverCompare "${VERSION}" $ExistingVersion
  Pop $VersionCompareResult
  ${If} $VersionCompareResult = 0
    StrCpy $Modern.ExistingState "same"
  ${ElseIf} $VersionCompareResult = -1
    StrCpy $Modern.ExistingState "newer"
    !if "${ALLOWDOWNGRADES}" == "false"
      StrCpy $Modern.UninstallFirst 1
    !endif
  ${Else}
    StrCpy $Modern.ExistingState "older"
    StrCpy $VersionCompareResult 1
  ${EndIf}
FunctionEnd

Function Modern.WelcomePage
  Call Modern.DetectExisting

  ${If} $PassiveMode = 1
    ; Same as Tauri's reinstall page in passive mode: only a WiX install needs removing first
    ${If} $WixUninstallKey != ""
      Call PageLeaveReinstall
    ${EndIf}
    Abort
  ${EndIf}

  Push "${PRODUCTNAME}"
  Call Modern.CreatePageShell

  ; Hidden radio button read by Tauri's `PageLeaveReinstall` (checked = "uninstall first")
  ${NSD_CreateRadioButton} 0 0 0 0 ""
  Pop $ReinstallFirstOption
  ShowWindow $ReinstallFirstOption ${SW_HIDE}
  ${If} $Modern.UninstallFirst = 1
    ${NSD_Check} $ReinstallFirstOption
  ${EndIf}

  !insertmacro MODERN_PX $1 205
  !insertmacro MODERN_PX $2 70
  !insertmacro MODERN_LABEL $0 $Modern.X0 $1 $Modern.CW $2 "$(modernTagline)" $Modern.LeadFont ${MODERN_TEXT} ${MODERN_SS_NOPREFIX}
  !insertmacro MODERN_PX $1 282
  !insertmacro MODERN_PX $2 140
  !insertmacro MODERN_LABEL $0 $Modern.X0 $1 $Modern.CW $2 "$(modernIntro)" $Modern.BodyFont ${MODERN_MUTED} ${MODERN_SS_NOPREFIX}

  ; Existing installation note + button label
  StrCpy $3 "$(modernInstallButton)"
  StrCpy $4 ""
  ${If} $Modern.ExistingState == "older"
    StrCpy $3 "$(modernUpdateButton)"
    ${If} $ExistingVersion == ""
      StrCpy $4 "$(modernExistingUnknown)"
    ${Else}
      StrCpy $4 "$(modernExistingOlder)"
    ${EndIf}
  ${ElseIf} $Modern.ExistingState == "same"
    StrCpy $3 "$(modernReinstallButton)"
    StrCpy $4 "$(modernExistingSame)"
  ${ElseIf} $Modern.ExistingState == "newer"
    StrCpy $4 "$(modernExistingNewer)"
  ${EndIf}
  ; (SetCtlColors only parses bare RRGGBB at compile time, hence one call per colour)
  !insertmacro MODERN_PX $1 440
  !insertmacro MODERN_PX $2 110
  ${If} $Modern.ExistingState == "newer"
    !insertmacro MODERN_LABEL $0 $Modern.X0 $1 $Modern.CW $2 "$4" $Modern.BodyFont ${MODERN_WARNING} ${MODERN_SS_NOPREFIX}
  ${ElseIf} $4 != ""
    !insertmacro MODERN_LABEL $0 $Modern.X0 $1 $Modern.CW $2 "$4" $Modern.BodyFont ${MODERN_ACCENT_TEXT} ${MODERN_SS_NOPREFIX}
  ${EndIf}

  ; Install location (fixed when updating an existing install, like the auto-updater)
  !insertmacro MODERN_PX $1 598
  !insertmacro MODERN_PX $2 48
  !insertmacro MODERN_LABEL $0 $Modern.X0 $1 $Modern.CW $2 "$(modernInstallLocation)" $Modern.CaptionFont ${MODERN_MUTED} ${MODERN_SS_NOPREFIX_VCENT}
  !insertmacro MODERN_PX $1 650
  !insertmacro MODERN_PX $2 56
  !insertmacro MODERN_LABEL $Modern.PathLabel $Modern.X0 $1 $Modern.CW $2 "$INSTDIR" $Modern.BodyFont ${MODERN_TEXT} ${MODERN_SS_NOPREFIX_PATH}
  ${If} $Modern.ExistingState == ""
  ${OrIf} $Modern.UninstallFirst = 1
    !insertmacro MODERN_PX $1 712
    !insertmacro MODERN_PX $2 56
    IntOp $6 $Modern.CW / 2
    ${NSD_CreateLink} $Modern.X0 $1 $6 $2 "$(modernChange)"
    Pop $0
    SetCtlColors $0 "${MODERN_ACCENT_TEXT}" "${MODERN_BG}"
    SendMessage $0 ${WM_SETFONT} $Modern.BodyFont 1
    ${NSD_OnClick} $0 Modern.OnChangeDirectory
  ${EndIf}

  ; Desktop shortcut: on by default, or mirror the existing shortcut when reinstalling
  ${If} $Modern.DesktopShortcut == ""
    StrCpy $Modern.DesktopShortcut 1
    ${If} $Modern.ExistingState != ""
    ${AndIfNot} ${FileExists} "$DESKTOP\${PRODUCTNAME}.lnk"
      StrCpy $Modern.DesktopShortcut 0
    ${EndIf}
  ${EndIf}
  !insertmacro MODERN_PX $1 852
  Push "$(modernDesktopShortcut)"
  Push $1
  Push $Modern.DesktopShortcut
  Call Modern.CreateCheckRow
  Pop $Modern.ShortcutCheckbox

  GetDlgItem $0 $HWNDPARENT 1
  SendMessage $0 ${WM_SETTEXT} 0 "STR:$3"
  GetDlgItem $0 $HWNDPARENT 3
  ShowWindow $0 ${SW_HIDE}

  nsDialogs::Show
  Call Modern.DestroyPageShell
FunctionEnd

Function Modern.WelcomeLeave
  ${NSD_GetState} $Modern.ShortcutCheckbox $0
  ${If} $0 = ${BST_CHECKED}
    StrCpy $Modern.DesktopShortcut 1
  ${Else}
    StrCpy $Modern.DesktopShortcut 0
  ${EndIf}

  ; WiX migration or a blocked downgrade: let Tauri remove the previous install first
  ${If} $Modern.UninstallFirst = 1
    Call PageLeaveReinstall
  ${EndIf}
FunctionEnd

Function Modern.OnChangeDirectory
  Pop $0 ; link
  nsDialogs::SelectFolderDialog "$(modernSelectFolder)" "$INSTDIR"
  Pop $0
  ${If} $0 == "error"
  ${OrIf} $0 == ""
    Return
  ${EndIf}
  ; Always install into a "<product>" sub folder, like the classic directory page did
  ${GetFileName} "$0" $1
  ${If} $1 != "${PRODUCTNAME}"
    StrCpy $1 $0 1 -1
    ${If} $1 == "\"
      StrCpy $0 "$0${PRODUCTNAME}"
    ${Else}
      StrCpy $0 "$0\${PRODUCTNAME}"
    ${EndIf}
  ${EndIf}
  StrCpy $INSTDIR $0
  ${NSD_SetText} $Modern.PathLabel "$INSTDIR"
FunctionEnd

;
; Progress page: same layout as the welcome / finish pages. The built-in page cannot host nsDialogs
; controls, so the artwork, logo and title are created as children of the outer window and the
; page's own status line + progress bar are moved into the content column.
;
!macro MODERN_CHROME_STATIC OUT STYLE X Y W H
  System::Call 'user32::CreateWindowExW(i 0, w "STATIC", p 0, i ${STYLE}, i ${X}, i ${Y}, i ${W}, i ${H}, p $HWNDPARENT, p 0, p 0, p 0) p .s'
  Pop ${OUT}
  ; Above the (hidden) header controls in the z-order. SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
  System::Call 'user32::SetWindowPos(p ${OUT}, p 0, i 0, i 0, i 0, i 0, i 0x13)'
  SetCtlColors ${OUT} "${MODERN_TEXT}" "${MODERN_BG}"
!macroend

!macro MODERN_CHROME_TEXT OUT STYLE X Y W H TEXT FONT COLOR
  !insertmacro MODERN_CHROME_STATIC ${OUT} ${STYLE} ${X} ${Y} ${W} ${H}
  SetCtlColors ${OUT} "${COLOR}" "${MODERN_BG}"
  SendMessage ${OUT} ${WM_SETFONT} ${FONT} 0
  SendMessage ${OUT} ${WM_SETTEXT} 0 "STR:${TEXT}"
!macroend

; WS_CHILD | WS_VISIBLE combined with static styles
!define MODERN_WS_STATIC_BITMAP 0x5000000E ; SS_BITMAP
!define MODERN_WS_STATIC_ICON   0x50000003 ; SS_ICON
!define MODERN_WS_STATIC_TEXT   0x50000080 ; SS_NOPREFIX
!define MODERN_WS_STATIC_VCENT  0x50000280 ; SS_NOPREFIX | SS_CENTERIMAGE

Function Modern.InstFilesShow
  ${If} $PassiveMode = 1
    ; Updating from an older client that still runs the installer in passive mode:
    ; keep the compact (but themed) progress page
    Call Modern.ThemeCurrentPage
    Return
  ${EndIf}

  Call Modern.CreateFonts
  LockWindow on

  ; Geometry of the full-window area (the hidden 1044 placeholder)
  GetDlgItem $0 $HWNDPARENT 1044
  System::Call '*(i, i, i, i) p .r1'
  System::Call 'user32::GetClientRect(p r0, p r1)'
  System::Call '*$1(i, i, i .r2, i .r3)'
  System::Free $1
  StrCpy $Modern.W $2
  StrCpy $Modern.H $3
  Call Modern.ComputeLayout

  ; Header (and its background) would paint over the artwork
  !insertmacro MODERN_HEADER_VISIBLE ${SW_HIDE}
  GetDlgItem $0 $HWNDPARENT 1034
  ShowWindow $0 ${SW_HIDE}

  ; Artwork
  !insertmacro MODERN_CHROME_STATIC $Modern.ChromeArt ${MODERN_WS_STATIC_BITMAP} 0 0 $Modern.ArtW $Modern.H
  Call Modern.ExtractArt
  LoadAndSetImage /STRINGID /RESIZETOFIT $Modern.ChromeArt ${IMAGE_BITMAP} ${LR_LOADFROMFILE} "$Modern.ArtFile" $Modern.ChromeArtBitmap

  ; Logo
  !insertmacro MODERN_PX $1 42
  !insertmacro MODERN_PX $2 118
  !insertmacro MODERN_CHROME_STATIC $Modern.ChromeLogo ${MODERN_WS_STATIC_ICON} $Modern.X0 $1 $2 $2
  LoadAndSetImage /STRINGID /RESIZETOFIT $Modern.ChromeLogo ${IMAGE_ICON} ${LR_LOADFROMFILE} "$PLUGINSDIR\modern-logo.ico" $Modern.ChromeLogoIcon

  ; Title + subtitle
  !insertmacro MODERN_PX $1 36
  IntOp $2 $2 + $1
  IntOp $3 $Modern.X0 + $2
  IntOp $4 $Modern.CW - $2
  !insertmacro MODERN_PX $1 36
  !insertmacro MODERN_PX $2 82
  !insertmacro MODERN_CHROME_TEXT $Modern.ChromeTitle ${MODERN_WS_STATIC_VCENT} $3 $1 $4 $2 "$(MUI_TEXT_INSTALLING_TITLE)" $Modern.TitleFont ${MODERN_TEXT}
  !insertmacro MODERN_PX $1 116
  !insertmacro MODERN_PX $2 50
  !insertmacro MODERN_CHROME_TEXT $Modern.ChromeSub ${MODERN_WS_STATIC_VCENT} $3 $1 $4 $2 "$(modernBrand)  ·  v${VERSION}" $Modern.BodyFont ${MODERN_ACCENT_TEXT}

  ; "Please wait while ... is being installed."
  !insertmacro MODERN_PX $1 205
  !insertmacro MODERN_PX $2 110
  !insertmacro MODERN_CHROME_TEXT $Modern.ChromeText ${MODERN_WS_STATIC_TEXT} $Modern.X0 $1 $Modern.CW $2 "$(MUI_TEXT_INSTALLING_SUBTITLE)" $Modern.LeadFont ${MODERN_TEXT}

  ; Move the page (status line + progress bar) into the content column
  FindWindow $0 "#32770" "" $HWNDPARENT
  Push $0
  Call Modern.ThemeInnerDialog
  !insertmacro MODERN_PX $1 350
  IntOp $2 $Modern.H - $1
  ; SWP_NOZORDER | SWP_NOACTIVATE
  System::Call 'user32::SetWindowPos(p r0, p 0, i $Modern.X0, i r1, i $Modern.CW, i r2, i 0x14)'
  GetDlgItem $1 $0 1006
  SendMessage $1 ${WM_SETFONT} $Modern.BodyFont 0
  SetCtlColors $1 "${MODERN_MUTED}" "${MODERN_BG}"
  Push $1
  Call Modern.FitWidth
  GetDlgItem $1 $0 1004
  Push $1
  Call Modern.FitWidth

  LockWindow off
FunctionEnd

; Sets a control's width to the content column width, keeping its position and height
; Stack in: HWND
Function Modern.FitWidth
  Exch $0
  Push $1
  Push $2
  Push $3
  System::Call '*(i, i, i, i) p .r1'
  System::Call 'user32::GetWindowRect(p r0, p r1)'
  System::Call '*$1(i, i .r2, i, i .r3)'
  System::Free $1
  IntOp $3 $3 - $2
  ; SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE
  System::Call 'user32::SetWindowPos(p r0, p 0, i 0, i 0, i $Modern.CW, i r3, i 0x16)'
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

; Runs right after the installation finished (successfully or not)
Function Modern.InstFilesLeave
  ${If} $Modern.ChromeTitle == ""
    Return
  ${EndIf}
  ${If} ${Abort}
    SendMessage $Modern.ChromeTitle ${WM_SETTEXT} 0 "STR:$(MUI_TEXT_ABORT_TITLE)"
    SendMessage $Modern.ChromeText ${WM_SETTEXT} 0 "STR:$(MUI_TEXT_ABORT_SUBTITLE)"
  ${Else}
    SendMessage $Modern.ChromeTitle ${WM_SETTEXT} 0 "STR:$(MUI_TEXT_FINISH_TITLE)"
  ${EndIf}
FunctionEnd

Function Modern.DestroyInstFilesChrome
  ${If} $Modern.ChromeArt != ""
    System::Call 'user32::DestroyWindow(p $Modern.ChromeArt)'
    System::Call 'user32::DestroyWindow(p $Modern.ChromeLogo)'
    System::Call 'user32::DestroyWindow(p $Modern.ChromeTitle)'
    System::Call 'user32::DestroyWindow(p $Modern.ChromeSub)'
    System::Call 'user32::DestroyWindow(p $Modern.ChromeText)'
    ${NSD_FreeImage} $Modern.ChromeArtBitmap
    ${NSD_FreeIcon} $Modern.ChromeLogoIcon
    StrCpy $Modern.ChromeArt ""
    StrCpy $Modern.ChromeTitle ""
    Push $0
    GetDlgItem $0 $HWNDPARENT 1034
    ShowWindow $0 ${SW_SHOW}
    Pop $0
  ${EndIf}
FunctionEnd

Function Modern.FinishPage
  ${If} $PassiveMode = 1
    Abort
  ${EndIf}

  Push "$(modernFinishTitle)"
  Call Modern.CreatePageShell

  !insertmacro MODERN_PX $1 205
  !insertmacro MODERN_PX $2 150
  !insertmacro MODERN_LABEL $0 $Modern.X0 $1 $Modern.CW $2 "$(modernFinishText)" $Modern.LeadFont ${MODERN_TEXT} ${MODERN_SS_NOPREFIX}

  !insertmacro MODERN_PX $1 852
  Push "$(modernLaunch)"
  Push $1
  Push 1
  Call Modern.CreateCheckRow
  Pop $Modern.LaunchCheckbox

  ; Single "Finish" button, moved into the (hidden) Cancel button's slot at the right edge
  GetDlgItem $0 $HWNDPARENT 1
  SendMessage $0 ${WM_SETTEXT} 0 "STR:$(modernFinishButton)"
  GetDlgItem $1 $HWNDPARENT 2
  System::Call '*(i, i, i, i) p .r2'
  System::Call 'user32::GetWindowRect(p r1, p r2)'
  System::Call 'user32::MapWindowPoints(p 0, p $HWNDPARENT, p r2, i 2)'
  System::Call '*$2(i .r3, i .r4, i, i)'
  System::Free $2
  ; SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
  System::Call 'user32::SetWindowPos(p r0, p 0, i r3, i r4, i 0, i 0, i 0x15)'
  ShowWindow $1 ${SW_HIDE}
  GetDlgItem $0 $HWNDPARENT 3
  ShowWindow $0 ${SW_HIDE}

  nsDialogs::Show
  Call Modern.DestroyPageShell
FunctionEnd

Function Modern.FinishLeave
  ${NSD_GetState} $Modern.LaunchCheckbox $0
  ${If} $0 = ${BST_CHECKED}
    Call RunMainBinary
  ${EndIf}
FunctionEnd

; ----------------------------------------------------------------------------------------------
; Language strings and fonts, inserted after the MUI language macros in `installer.nsi`
; ----------------------------------------------------------------------------------------------
!macro MODERN_LANGUAGE LANGID FONT FONTSTRONG FONTSTRONGWEIGHT
  SetFont /LANG=${LANGID} "${FONT}" 9
  LangString modernFont ${LANGID} "${FONT}"
  LangString modernFontStrong ${LANGID} "${FONTSTRONG}"
  LangString modernFontStrongWeight ${LANGID} "${FONTSTRONGWEIGHT}"
  LangString modernBrand ${LANGID} "水表警察"
!macroend

!macro MODERN_LANGSTRINGS
  !ifdef LANG_ENGLISH
    !insertmacro MODERN_LANGUAGE ${LANG_ENGLISH} "Segoe UI" "Segoe UI Semibold" 400
    LangString modernTagline ${LANG_ENGLISH} "Live match radar & stats for World of Warships"
    LangString modernIntro ${LANG_ENGLISH} "See every player's stats the moment a battle loads, and get a full breakdown when it ends."
    LangString modernExistingOlder ${LANG_ENGLISH} "v$ExistingVersion is installed and will be updated in place. Your settings and sign-in are kept."
    LangString modernExistingUnknown ${LANG_ENGLISH} "An existing installation was found and will be updated in place. Your settings and sign-in are kept."
    LangString modernExistingSame ${LANG_ENGLISH} "This version is already installed. Reinstalling repairs the app and keeps your settings."
    LangString modernExistingNewer ${LANG_ENGLISH} "A newer version (v$ExistingVersion) is installed. Continuing replaces it with v${VERSION}."
    LangString modernInstallLocation ${LANG_ENGLISH} "INSTALL LOCATION"
    LangString modernChange ${LANG_ENGLISH} "Change location…"
    LangString modernSelectFolder ${LANG_ENGLISH} "Choose where to install ${PRODUCTNAME}"
    LangString modernDesktopShortcut ${LANG_ENGLISH} "Create a desktop shortcut"
    LangString modernInstallButton ${LANG_ENGLISH} "Install"
    LangString modernUpdateButton ${LANG_ENGLISH} "Update"
    LangString modernReinstallButton ${LANG_ENGLISH} "Reinstall"
    LangString modernFinishTitle ${LANG_ENGLISH} "You're all set"
    LangString modernFinishText ${LANG_ENGLISH} "${PRODUCTNAME} is installed and ready to go. You can always find it in the Start menu."
    LangString modernLaunch ${LANG_ENGLISH} "Launch ${PRODUCTNAME} now"
    LangString modernFinishButton ${LANG_ENGLISH} "Finish"
  !endif
  !ifdef LANG_SIMPCHINESE
    !insertmacro MODERN_LANGUAGE ${LANG_SIMPCHINESE} "Microsoft YaHei UI" "Microsoft YaHei UI" 700
    LangString modernTagline ${LANG_SIMPCHINESE} "《战舰世界》实时对局雷达与战绩查询"
    LangString modernIntro ${LANG_SIMPCHINESE} "进入战斗即可查看双方玩家战绩，战斗结束后自动生成完整的对局总结。"
    LangString modernExistingOlder ${LANG_SIMPCHINESE} "已安装 v$ExistingVersion，将原位更新到新版本，设置与登录状态会保留。"
    LangString modernExistingUnknown ${LANG_SIMPCHINESE} "检测到已安装的版本，将原位更新，设置与登录状态会保留。"
    LangString modernExistingSame ${LANG_SIMPCHINESE} "已安装相同版本。重新安装可修复程序，设置会保留。"
    LangString modernExistingNewer ${LANG_SIMPCHINESE} "已安装更新的版本 v$ExistingVersion，继续将替换为 v${VERSION}。"
    LangString modernInstallLocation ${LANG_SIMPCHINESE} "安装位置"
    LangString modernChange ${LANG_SIMPCHINESE} "更改位置…"
    LangString modernSelectFolder ${LANG_SIMPCHINESE} "选择 ${PRODUCTNAME} 的安装位置"
    LangString modernDesktopShortcut ${LANG_SIMPCHINESE} "创建桌面快捷方式"
    LangString modernInstallButton ${LANG_SIMPCHINESE} "安装"
    LangString modernUpdateButton ${LANG_SIMPCHINESE} "更新"
    LangString modernReinstallButton ${LANG_SIMPCHINESE} "重新安装"
    LangString modernFinishTitle ${LANG_SIMPCHINESE} "安装完成"
    LangString modernFinishText ${LANG_SIMPCHINESE} "${PRODUCTNAME} 已安装完毕，随时可以开始使用，之后也可以从开始菜单打开。"
    LangString modernLaunch ${LANG_SIMPCHINESE} "立即启动 ${PRODUCTNAME}"
    LangString modernFinishButton ${LANG_SIMPCHINESE} "完成"
  !endif
!macroend
