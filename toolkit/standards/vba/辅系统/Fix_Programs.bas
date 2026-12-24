Attribute VB_Name = "Fix_Programs"
Sub EventsOn()
    If Application.EnableEvents = False Then
        Application.EnableEvents = True
        MsgBox "检测到工作表事件异常，对应【异常情况Q&A】中的第15项，已进行修复。", , "【提示】"
    Else
        MsgBox "未见关联Q&A的第15项异常！", , "【提示】"
    End If
End Sub



Sub Fix_FontStyle(TargetBook As Workbook)
    Dim Sha As Worksheet
    Dim rng As Range
    Dim userInput As String
    Dim Target() As String
    Dim ShaName As String
    Dim RngName As String
    Dim TargetFormat As String
    
    
    
    Application.ScreenUpdating = False
    
    If MsgBox("修正【异常情况Q&A】中描述的情形2所遇到的问题。(会比较久)，该修复指向底稿工作簿名称为：" & TargetBook.Name, vbYesNo, "【提示】") = vbYes Then
        
        userInput = InputBox("请输入您按照【异常情况Q&A】指引中的说明，提供一个异常单元格样本，目标格式如：X4的A9", "【修复序号变日期的异常】")
        
        Target = Split(userInput, "的")
        ShaName = Target(0)
        RngName = Target(1)
        TargetFormat = TargetBook.Sheets(Target(0)).Range(Target(1)).NumberFormat
        
        
        If TargetBook.Sheets("首页").Unprotect = False Then TargetBook.Sheets("首页").Unprotect
        For Each Sha In TargetBook.Worksheets
            
            If Sha.Visible = xlSheetVisible Then
                If Sha.UsedRange.Count > 50000 Then
                    MsgBox Sha.Name & "表单中发现其单元格超过5万个，可能存在大量无意义单元格增加判断工足量，建议删除一下空白行列再执行或自行调整！修复操作跳过该表。"
                Else
                    For Each rng In Sha.UsedRange
                        If rng.NumberFormat = TargetFormat Then
                            rng.NumberFormat = "General"
                        End If
                    Next
                End If
                
                
            End If
        Next
        
    End If

    Application.ScreenUpdating = True
    MsgBox "已完成指定格式的修复，请查看！", , "【提示】"
End Sub



Sub FixTargetFontStyle()
Dim rng As Range
Dim ABC As Long  '用于判断工作薄数量
Dim BBC As Long  '用于记录正在打开的底稿数量
Dim Mark As Long '用于记录目标的税审系统
Dim TargetBook As Workbook

Application.ScreenUpdating = False
For ABC = 1 To Workbooks.Count
If Workbooks(ABC).Name Like "*东林操作系统*" And Workbooks(ABC).Name <> ThisWorkbook.Name Then
BBC = BBC + 1
Mark = ABC
End If
Next ABC

If MsgBox("是否需要对指定工作底稿修复指定异常格式？", vbQuestion + vbYesNo, "【系统询问】") = vbYes Then
    If BBC > 1 Then  '该情况由于存在多个税审系统同时打开，需要人工判断
        For ABC = 1 To Workbooks.Count
        If Workbooks(ABC).Name Like "*东林操作系统*" And Workbooks(ABC).Name <> ThisWorkbook.Name Then
            If MsgBox("存在多个符合条件的工作簿，请确认是这个吗？" & Chr(10) & "工作簿名称：" & Workbooks(ABC).Name, vbQuestion + vbYesNo, "【系统询问】") = vbYes Then
            Mark = ABC
            Set TargetBook = Workbooks(Mark)
            Exit For
            End If
        End If
        Next ABC
    ElseIf BBC = 1 Then
        Set TargetBook = Workbooks(Mark)
    Else
    MsgBox "底稿目标获取失败！" & Chr(10) & "可能的错误原因：" & Chr(10) & "1.未打开“企业所得税汇算清缴鉴证操作系统·主系统”文件（请文件名确认有双引号中的名称）；" & Chr(10) & "2.您的EXCEL文件之间是以单独进程运行的（此情况额外需阅读异常情况Q&A中对应文本处理！）", 48, "【系统提示】"
    Application.ScreenUpdating = True
    Exit Sub
    End If

Call Fix_FontStyle(TargetBook)

MsgBox "修复工作完成，请检查效果！", 48, "【系统提示】"

End If
Application.ScreenUpdating = True
End Sub


