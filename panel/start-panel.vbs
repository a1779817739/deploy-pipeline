' ============================================================
'  Deploy panel - START, silently (no console window at all)
'
'  Double-click this file. It runs start-panel.ps1 in a hidden
'  PowerShell, which starts the panel detached and then shows a
'  small auto-closing popup with the panel URL.
'
'  Why a .vbs: double-clicking a .bat always opens a console
'  window. Windows Script Host runs without one.
'
'  For a console with full output use start-panel.bat instead.
' ============================================================
Option Explicit

Dim fso, shell, here, ps1, cmd

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)
ps1 = here & "\start-panel.ps1"

If Not fso.FileExists(ps1) Then
    MsgBox "start-panel.ps1 not found next to this script:" & vbCrLf & ps1, 16, "Deploy panel"
    WScript.Quit 1
End If

cmd = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & ps1 & """ -Popup"
shell.Run cmd, 0, False

WScript.Quit 0
