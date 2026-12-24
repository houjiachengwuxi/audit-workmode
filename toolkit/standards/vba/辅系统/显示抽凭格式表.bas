Attribute VB_Name = "显示抽凭格式表"
Sub 显示抽凭格式表()
    ' 显示被深度隐藏的抽凭格式表，直接选中方便修改
    On Error Resume Next ' 防止表不存在报错
    Sheets("抽凭格式").Visible = xlSheetVisible
    If Err.Number = 0 Then
        Sheets("抽凭格式").Select
        MsgBox "? 已成功显示【抽凭格式】表！" & Chr(10) & "修改完后记得运行【隐藏抽凭格式表】哦～", , "【操作提示】"
    Else
        MsgBox "? 未找到【抽凭格式】表！请检查文件名是否正确。", 48, "【错误提示】"
    End If
    On Error GoTo 0
End Sub

Sub 隐藏抽凭格式表()
    ' 重新深度隐藏，防止误操作改坏工具
    On Error Resume Next
    Sheets("抽凭格式").Visible = xlSheetVeryHidden
    If Err.Number = 0 Then
        MsgBox "? 已成功隐藏【抽凭格式】表！", , "【操作提示】"
    Else
        MsgBox "? 未找到【抽凭格式】表！", 48, "【错误提示】"
    End If
    On Error GoTo 0
End Sub
