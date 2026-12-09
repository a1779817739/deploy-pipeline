' ============================================================
'  Deploy panel - STOP, silently (no console window at all)
'
'  Double-click this file. It runs stop-panel.ps1 in a hidden
'  PowerShell, which stops the panel and shows a small
'  auto-closing popup with the result.
'
'  For a console with full output use stop-panel.bat instead.
' ============================================================
Option Explicit

Dim fso, shell, here, ps1, cmd

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)
ps1 = here & "\stop-panel.ps1"

If Not fso.FileExists(ps1) Then
    MsgBox "stop-panel.ps1 not found next to this script:" & vbCrLf & ps1, 16, "Deploy panel"
    WScript.Quit 1
End If

cmd = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & ps1 & """ -Popup"
shell.Run cmd, 0, False

WScript.Quit 0
