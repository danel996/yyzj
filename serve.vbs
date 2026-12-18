' 双击启动 serve 托盘宿主：不经过 cmd，完全不弹控制台。
' 参数透传给 serve_tray.py，例如 serve.vbs --port 8001
Option Explicit

Function Q(s)
    Dim q
    q = Chr(34)
    Q = q & Replace(s, q, q & q) & q
End Function

Dim shell, fso, root, pyw, entry, cmd, arg

Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

root = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\") - 1)
pyw = root & "\.pixi\envs\default\pythonw.exe"
entry = root & "\scripts\serve_tray.py"

If Not fso.FileExists(pyw) Then
    MsgBox "找不到 " & pyw & vbCrLf & "请先在项目根执行 pixi install", 16, "yyzj serve"
    WScript.Quit 1
End If

shell.CurrentDirectory = root
shell.Environment("PROCESS")("PYTHONPATH") = root & ";" & shell.Environment("PROCESS")("PYTHONPATH")
shell.Environment("PROCESS")("PATH") = root & "\.pixi\envs\default;" & _
    root & "\.pixi\envs\default\Library\bin;" & shell.Environment("PROCESS")("PATH")

cmd = Q(pyw) & " " & Q(entry)
For Each arg In WScript.Arguments
    cmd = cmd & " " & Q(CStr(arg))
Next
shell.Run cmd, 0, False
