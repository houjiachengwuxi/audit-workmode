Attribute VB_Name = "Z7纳税调整汇总"
Sub GetAdjustInfo()
    
    Dim rng As Range
    Dim Regex As Object
    Dim StrTemp As String
    Dim Tx As Long
    Dim Ty As Long
    
    MsgBox "仅针对G500有数值部分填充信息，并不完善，暂仅作协助备查汇总纳税调整信息用。" & Chr(10) & "请手工填写必要的调整内容用于以后备查！刷新会清除原信息，需注意！", , "【提示】"
    
    Sheets("Z7").Range("A8:D26").ClearContents
    Set Regex = CreateObject("VBScript.RegExp")
    Regex.Pattern = "（.*?）"
    Tx = 8
    
    For Each rng In Sheets("G500").Range("B9:B60")
        
        If Mid(rng.Value, 1, 1) = "（" Then
            For Ty = 1 To 6
                If IsNumeric(rng.Offset(0, Ty).Value) And rng.Offset(0, Ty).Value <> "" And rng.Offset(0, Ty).Value <> 0 Then
                    StrTemp = Regex.Replace(rng.Value, "")
                    If InStr(StrTemp, "（") > 0 Then
                        StrTemp = Regex.Replace(StrTemp, "")
                    End If
                    Select Case rng.Row
                        Case Is = 19
                            StrTemp = StrTemp & "收入类"
                        Case Is = 38
                            StrTemp = StrTemp & "扣除类"
                        Case Is = 43
                            StrTemp = StrTemp & "资产类"
                        Case Is = 58
                            StrTemp = StrTemp & "特殊类"
                    End Select
                    Sheets("Z7").Cells(Tx, 1).Value = StrTemp
                    If rng.Offset(0, 1).Value <> "*" Then
                        Sheets("Z7").Cells(Tx, 3).Value = rng.Offset(0, 1).Value
                    End If
                    If rng.Offset(0, 2).Value <> "*" Then
                        Sheets("Z7").Cells(Tx, 4).Value = rng.Offset(0, 2).Value
                    End If
                    Tx = Tx + 1
                    Exit For
                End If
            Next Ty
            
        End If
        
    Next
    
End Sub
