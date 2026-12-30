' Launches Virtual Mic Desktop App without a console window on Windows.
Set WshShell = CreateObject("WScript.Shell")
Set FSO = CreateObject("Scripting.FileSystemObject")
ScriptDir = FSO.GetParentFolderName(WScript.ScriptFullName)
AppDir = FSO.GetParentFolderName(ScriptDir)
PythonW = AppDir & "\.venv\Scripts\pythonw.exe"
Args = ""
For Each arg In WScript.Arguments
    Args = Args & " " & Chr(34) & arg & Chr(34)
Next
WshShell.CurrentDirectory = AppDir
WshShell.Run Chr(34) & PythonW & Chr(34) & " " & Chr(34) & AppDir & "\main.py" & Chr(34) & Args, 0, False
