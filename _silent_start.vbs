' ============================================================
'  Silent launcher for the campus network auto-reconnect daemon
'  (no console window). Called by the desktop shortcut and
'  by the startup folder entry.
' ============================================================
Option Explicit

Dim fso, shell, here, script, cmd, py, candidates, i, found

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)
script = here & "\campus_net.py"

If Not fso.FileExists(script) Then
    MsgBox "campus_net.py not found:" & vbCrLf & script, 16, "Launch failed"
    WScript.Quit 1
End If

' Prefer pythonw.exe so no console window flashes up.
' Try a few common install locations first, then fall back to PATH.
found = ""
candidates = Array( _
    shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"), _
    shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"), _
    shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python311\pythonw.exe"), _
    shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python310\pythonw.exe"), _
    "C:\Python313\pythonw.exe", _
    "C:\Python312\pythonw.exe", _
    "C:\Python311\pythonw.exe", _
    "C:\Python310\pythonw.exe", _
    "D:\conda\pythonw.exe", _
    "C:\ProgramData\Anaconda3\pythonw.exe", _
    "C:\ProgramData\miniconda3\pythonw.exe" )

For i = 0 To UBound(candidates)
    If fso.FileExists(candidates(i)) Then
        found = candidates(i)
        Exit For
    End If
Next

If found = "" Then
    ' Last resort: let the shell resolve pythonw.exe / python.exe from PATH
    If fso.FileExists(shell.ExpandEnvironmentStrings("%SystemRoot%\pythonw.exe")) Then
        found = "pythonw.exe"
    Else
        found = "pythonw.exe"
    End If
End If

cmd = "cmd /c cd /d """ & here & """ && set PYTHONIOENCODING=utf-8 && """ & found & """ """ & script & """"

' 0 = hidden window, False = do not wait for completion
shell.Run cmd, 0, False
