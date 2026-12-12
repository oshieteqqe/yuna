' Yuna - hidden launch (no console window).
' Put a shortcut to this file into Startup (Win+R -> shell:startup),
' or just run: python -m yuna2 --autostart on
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh  = CreateObject("WScript.Shell")
scriptDir  = fso.GetParentFolderName(WScript.ScriptFullName)
projectDir = fso.GetParentFolderName(scriptDir)
sh.CurrentDirectory = projectDir
sh.Run "pythonw -m yuna2 --bg", 0, False
