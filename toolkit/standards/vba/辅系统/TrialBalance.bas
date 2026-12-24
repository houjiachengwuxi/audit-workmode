Attribute VB_Name = "TrialBalance"
Option Explicit
Option Base 1


Sub AssetLoading()
WinModel = "资产导入" '通过全局变量来记录按钮。
WindowOfLoading.Show
End Sub


Sub ProfitLoading()
WinModel = "利润导入" '通过全局变量来记录按钮。
WindowOfLoading.Show
End Sub


Sub TrialBalanceMaking()
    
    Dim Mark(1 To 9) As Long '该MARK的12345678分别对应  （1.资产项目；2.年初；3.期末）（4.负债及所有者权益项目；5.年初；6.期末）（7.利润项目；8.期末；9.上年同期）
    Dim rng As Range '用于对所有已用单元格的遍历处理
    Dim TargetRng As Range
    Dim Cols As Long '用于遍历已使用的列
    Dim LastString As String
    
    
    Application.ScreenUpdating = False
    Call ResetForm
    Sheets("资产负债表").Cells.ClearFormats
    Sheets("利润表").Cells.ClearFormats
    '================================先对导入的原始数据进行初步加工，去除空白单元格等等
    If Sheets("资产负债表").UsedRange.Columns.Count <> 1 Or Sheets("利润表").UsedRange.Columns.Count <> 1 Then '判断是否有数据作为处理前提
        Sheets("资产负债表").Cells.Replace What:=" ", Replacement:="", LookAt:=xlPart '清除所有半角的空格
        Sheets("资产负债表").Cells.Replace What:="　", Replacement:="", LookAt:=xlPart '清除所有圆角的空格
        Sheets("利润表").Cells.Replace What:=" ", Replacement:="", LookAt:=xlPart '清除所有半角的空格
        Sheets("利润表").Cells.Replace What:="　", Replacement:="", LookAt:=xlPart '清除所有圆角的空格
        
        
        For Cols = 1 To Sheets("资产负债表").UsedRange.Columns.Count
            If Application.WorksheetFunction.CountIf(Sheets("资产负债表").Columns(Cols), "*资产*") > 3 Then '通过判断该列的关键词确定是不是项目列
                Mark(1) = Cols
            End If
            If Application.WorksheetFunction.CountIf(Sheets("资产负债表").Columns(Cols), "*负债*") > 3 Then '通过判断该列的关键词确定是不是项目列
                Mark(4) = Cols
            End If
            If Mark(1) <> 0 And Mark(4) <> 0 Then '当判断的
                Exit For
            End If
        Next Cols
        
        If Mark(1) = 0 Or Mark(4) = 0 Then
            MsgBox "未识别到资产负债表的项目列！资产列至少包含一个“资产”字符，负债列至少包含一个“负债”字符，请确认！", , "【提示】"
            Sheets("资产负债表").Activate
            Application.ScreenUpdating = True
            Exit Sub
        End If
        
        '——————————————————————————判断完两个主要项目列，再对年初、期末进行校对确定，利用初末必定在项目后的原则来确定
        For Cols = 1 To Sheets("资产负债表").UsedRange.Columns.Count
            If Application.WorksheetFunction.CountIf(Sheets("资产负债表").Columns(Cols), "*年初*") > 0 Or Application.WorksheetFunction.CountIf(Sheets("资产负债表").Columns(Cols), "*上年*") > 0 Then '通过判断该列的关键词确定是不是项目列
                If Cols < Mark(4) Then
                    Mark(2) = Cols
                ElseIf Cols > Mark(4) Then
                    Mark(5) = Cols
                End If
            End If
            If Application.WorksheetFunction.CountIf(Sheets("资产负债表").Columns(Cols), "*期末*") > 0 Then '通过判断该列的关键词确定是不是项目列
                If Cols < Mark(4) Then
                    Mark(3) = Cols
                ElseIf Cols > Mark(4) Then
                    Mark(6) = Cols
                End If
            End If
            If Mark(2) <> 0 And Mark(3) <> 0 And Mark(5) <> 0 And Mark(6) <> 0 Then
                Exit For
            End If
            
        Next Cols
        
            If Mark(2) = 0 Or Mark(5) = 0 Then
                MsgBox "未识别到资产负债表中的年初数！该列标题应包含“年初”或“上年”，请确当前表格认并自行修改一下标题内容，再进行生成！", , "【提示】"
                Sheets("资产负债表").Activate
                Application.ScreenUpdating = True
                Exit Sub
            ElseIf Mark(3) = 0 Or Mark(6) = 0 Then
                MsgBox "未识别到资产负债表中的期末数！该列标题应包含“期末”，请确认当前表格并自行修改一下标题内容，再进行生成！", , "【提示】" '不能用“年末”，可能会跟“上年年末”冲突；
                Sheets("资产负债表").Activate
                Application.ScreenUpdating = True
                Exit Sub
            End If
        '——————————————————————————判断利润表的关键信息
        For Cols = 1 To Sheets("利润表").UsedRange.Columns.Count
            If Application.WorksheetFunction.CountIf(Sheets("利润表").Columns(Cols), "*营业*") > 3 Or Application.WorksheetFunction.CountIf(Sheets("利润表").Columns(Cols), "*产品*") > 3 Or Application.WorksheetFunction.CountIf(Sheets("利润表").Columns(Cols), "*商品*") > 3 Then '通过判断该列的关键词确定是不是项目列
                Mark(7) = Cols
            End If
            If Application.WorksheetFunction.CountIf(Sheets("利润表").Range(NumToABC(Cols) & "1:" & NumToABC(Cols) & "10"), "*上年*") = 0 And (Application.WorksheetFunction.CountIf(Sheets("利润表").Range(NumToABC(Cols) & "1:" & NumToABC(Cols) & "10"), "*本年*") > 0 Or Application.WorksheetFunction.CountIf(Sheets("利润表").Range(NumToABC(Cols) & "1:" & NumToABC(Cols) & "10"), "*合计*") > 0 Or Application.WorksheetFunction.CountIf(Sheets("利润表").Range(NumToABC(Cols) & "1:" & NumToABC(Cols) & "10"), "*累计*") > 0) Then '通过判断该列的关键词确定是不是项目列
                Mark(8) = Cols
            End If
            If Application.WorksheetFunction.CountIf(Sheets("利润表").Range(NumToABC(Cols) & "1:" & NumToABC(Cols) & "10"), "*上年*") > 0 Then  '通过判断该列的关键词确定是不是项目列
                Mark(9) = Cols
            End If
            If Mark(7) <> 0 And Mark(8) <> 0 And Cols > Mark(8) + 5 Then
                Exit For
            End If
        Next Cols
        
        
        If Mark(7) = 0 Then
            MsgBox "未识别到利润表中的项目列！", 48, "【系统提示】"
            Sheets("利润表").Activate
            Application.ScreenUpdating = True
            Exit Sub
        End If
        If Mark(8) = 0 Then
            MsgBox "未检测到利润表本年累计数，请确认是否为年度利润表！请确认当前表单的标题内容，是否包含“上年”、“本年”、“累计”等关键词汇，并自行修改一下标题内容，再进行生成！", 48, "【系统提示】"
            Sheets("利润表").Activate
            Application.ScreenUpdating = True
            Exit Sub
        End If

        
        '====================================================至此，所有的关键列都判断完成了
        Sheets("资产负债表").Activate '使FOR NEXT能够运行
        For Each rng In Sheets("资产负债表").Range(Cells(1, Mark(1)), Cells(Sheets("资产负债表").UsedRange.Rows.Count, Mark(1))) '对资产项目列的遍历，对比
            If rng <> "" Then
                rng = DeleteSpecial(rng)
                Set TargetRng = Sheets("试算平衡表").Range("H:Z").Find(What:="?" & rng, LookIn:=xlFormulas, LookAt:=xlWhole)
                If Not TargetRng Is Nothing Then
                    If Left(TargetRng, 1) = "P" Then
                        Sheets("资产负债表").Cells(rng.Row, Mark(2)).Interior.Color = 5296274
                        Sheets("试算平衡表").Range("B" & TargetRng.Row) = Sheets("资产负债表").Cells(rng.Row, Mark(2)).Value + Sheets("试算平衡表").Range("B" & TargetRng.Row)
                        Sheets("资产负债表").Cells(rng.Row, Mark(3)).Interior.Color = 5296274
                        Sheets("试算平衡表").Range("C" & TargetRng.Row) = Sheets("资产负债表").Cells(rng.Row, Mark(3)).Value + Sheets("试算平衡表").Range("C" & TargetRng.Row)
                    ElseIf Left(TargetRng, 1) = "M" Then
                        Sheets("资产负债表").Cells(rng.Row, Mark(2)).Interior.Color = 5296274
                        Sheets("试算平衡表").Range("B" & TargetRng.Row) = -Sheets("资产负债表").Cells(rng.Row, Mark(2)).Value + Sheets("试算平衡表").Range("B" & TargetRng.Row)
                        Sheets("资产负债表").Cells(rng.Row, Mark(3)).Interior.Color = 5296274
                        Sheets("试算平衡表").Range("C" & TargetRng.Row) = -Sheets("资产负债表").Cells(rng.Row, Mark(3)).Value + Sheets("试算平衡表").Range("C" & TargetRng.Row)
                    ElseIf Left(TargetRng, 1) = "Q" Then
                        Sheets("资产负债表").Cells(rng.Row, Mark(2)).Interior.Color = 5296274
                        If Sheets("试算平衡表").Range("B" & TargetRng.Row).Value <> 0 Then
                            Sheets("试算平衡表").Range("B" & TargetRng.Row).Value = Application.Min(Sheets("资产负债表").Cells(rng.Row, Mark(2)).Value, Sheets("试算平衡表").Range("B" & TargetRng.Row).Value)
                        End If
                        Sheets("资产负债表").Cells(rng.Row, Mark(3)).Interior.Color = 5296274
                        If Sheets("试算平衡表").Range("C" & TargetRng.Row).Value <> 0 Then
                            Sheets("试算平衡表").Range("C" & TargetRng.Row).Value = Application.Min(Sheets("资产负债表").Cells(rng.Row, Mark(3)).Value, Sheets("试算平衡表").Range("C" & TargetRng.Row).Value)
                        End If
                    End If
                End If
            End If
        Next
        For Each rng In Sheets("资产负债表").Range(Cells(1, Mark(4)), Cells(Sheets("资产负债表").UsedRange.Rows.Count, Mark(4))) '对负债项目列的遍历，对比
            If rng <> "" Then
                rng = DeleteSpecial(rng)
                Set TargetRng = Sheets("试算平衡表").Range("H:Z").Find(What:="?" & rng, LookIn:=xlFormulas, LookAt:=xlWhole)
                If Not TargetRng Is Nothing Then
                    If Left(TargetRng, 1) = "P" Then
                        Sheets("资产负债表").Cells(rng.Row, Mark(5)).Interior.Color = 5296274
                        Sheets("试算平衡表").Range("B" & TargetRng.Row) = Sheets("资产负债表").Cells(rng.Row, Mark(5)).Value + Sheets("试算平衡表").Range("B" & TargetRng.Row)
                        Sheets("资产负债表").Cells(rng.Row, Mark(6)).Interior.Color = 5296274
                        Sheets("试算平衡表").Range("C" & TargetRng.Row) = Sheets("资产负债表").Cells(rng.Row, Mark(6)).Value + Sheets("试算平衡表").Range("C" & TargetRng.Row)
                    ElseIf Left(TargetRng, 1) = "M" Then
                        Sheets("资产负债表").Cells(rng.Row, Mark(5)).Interior.Color = 5296274
                        Sheets("试算平衡表").Range("B" & TargetRng.Row) = -Sheets("资产负债表").Cells(rng.Row, Mark(5)).Value + Sheets("试算平衡表").Range("B" & TargetRng.Row)
                        Sheets("资产负债表").Cells(rng.Row, Mark(6)).Interior.Color = 5296274
                        Sheets("试算平衡表").Range("C" & TargetRng.Row) = -Sheets("资产负债表").Cells(rng.Row, Mark(6)).Value + Sheets("试算平衡表").Range("C" & TargetRng.Row)
                    End If
                End If
            End If
        Next
        Sheets("利润表").Activate '使FOR NEXT能够运行
        For Each rng In Sheets("利润表").Range(Cells(1, Mark(7)), Cells(Sheets("利润表").UsedRange.Rows.Count, Mark(7))) '对利润项目列的遍历，对比
            If rng <> "" Then
                rng = DeleteSpecial(rng)
                Set TargetRng = Sheets("试算平衡表").Range("H:Z").Find(What:=rng, LookIn:=xlFormulas, LookAt:=xlWhole)
                If Not TargetRng Is Nothing Then
                    Sheets("利润表").Cells(rng.Row, Mark(8)).Interior.Color = 5296274
                    Sheets("试算平衡表").Range("C" & TargetRng.Row) = Sheets("利润表").Cells(rng.Row, Mark(8)).Value + Sheets("试算平衡表").Range("C" & TargetRng.Row)
                If Mark(9) <> 0 Then
                    Sheets("利润表").Cells(rng.Row, Mark(9)).Interior.Color = 5296274
                    Sheets("试算平衡表").Range("B" & TargetRng.Row) = Sheets("利润表").Cells(rng.Row, Mark(9)).Value + Sheets("试算平衡表").Range("B" & TargetRng.Row)
                End If
                End If
            End If
        Next
        '=====================================================清除，项目中的非汉字部分
        Sheets("试算平衡表").Activate '使FOR NEXT能够运行
        If Sheets("试算平衡表").Range("B141") <> "报表平衡" Or Sheets("试算平衡表").Range("B141") <> "报表平衡" Then
            LastString = "报表不平衡！请自行在“资产负债表”,“利润表”页签查看未标绿（词汇未收录而无法识别）的单元格，在判断手工补充或修改数据。" & Chr(13) & "其他缘由1：如资产减值损失等正负号无法自动判定；" & Chr(13) & "其他缘由2：新增对上年同期利润数据的取值异常；"
        End If
        MsgBox "加工完成！" & Chr(13) & LastString, , "【系统提示】"
    Else
        MsgBox "没检测到可处理数据！", 48, "【系统提示】"
    End If
    
    
    'arr = Sheets("试算平衡表").Range("H4:H" & CountRows("试算平衡表", "H"))
    
   
    Application.ScreenUpdating = True
End Sub


Sub ClearTrailBalance()
Application.ScreenUpdating = False
    Sheets("资产负债表").Cells.Delete
    Sheets("利润表").Cells.Delete
    Call ResetForm
    MsgBox "初始化完成！", , "【系统提示】"
    Application.ScreenUpdating = True

End Sub


Sub ResetForm()
    Dim ws As Worksheet
    Dim rng As Range
    Dim cell As Range
    
    ' 设置要操作的工作表
    Set ws = ThisWorkbook.Worksheets("试算平衡表")
    
    ' 设置要操作的范围（从B4到C列的最后一行）
    Set rng = ws.Range("B4:C" & ws.Cells(ws.Rows.Count, "C").End(xlUp).Row - 2)
    
    ' 循环遍历范围中的每个单元格
    For Each cell In rng
        ' 检查单元格的底色是否不是白色
        If cell.Interior.Color <> RGB(255, 255, 255) Then
            ' 清除单元格内容
            cell.ClearContents
        End If
    Next cell
End Sub


Sub TrialBalanceCopy()
    Dim ABC As Long  '用于判断工作薄数量
    Dim BBC As Long  '用于记录正在打开的底稿数量
    Dim Mark As Long '用于记录目标的税审系统
    Dim Arr1, Arr2
    Dim IntArr As Integer
    
    For ABC = 1 To Workbooks.Count
        If Workbooks(ABC).Name Like "*东林操作系统*" And Workbooks(ABC).Name <> ThisWorkbook.Name Then
            BBC = BBC + 1
            Mark = ABC
        End If
    Next ABC
    
    
    Select Case MsgBox("是否需要将数据传递至鉴证系统？" & Chr(10) & "【是】数据将直接写入鉴证系统！" & Chr(10) & "【否】数据将为您进行一次复制，可以进行粘贴操作！", vbQuestion + vbYesNoCancel, "【系统询问】")
        Case Is = vbYes
            If BBC > 1 Then  '该情况由于存在多个税审系统同时打开，需要人工判断
                For ABC = 1 To Workbooks.Count
                    If Workbooks(ABC).Name Like "*东林操作系统*" And Workbooks(ABC).Name <> ThisWorkbook.Name Then
                        If MsgBox("存在多个符合条件的工作簿，请确认是这个吗？" & Chr(10) & "工作簿名称：" & Workbooks(ABC).Name, vbQuestion + vbYesNo, "【系统询问】") = vbYes Then
                            Mark = ABC
                            Exit For
                        End If
                    End If
                Next ABC
            ElseIf BBC = 1 Then
                '1个底稿时不执行动作
            Else
                MsgBox "数据传递失败！" & Chr(10) & "可能的错误原因：" & Chr(10) & "1.未打开“东林操作系统”文件（请文件名确认有双引号中的名称）；" & Chr(10) & "2.您的EXCEL文件之间是以单独进程运行的（请使用文件导入或手工粘贴！）", 48, "【系统提示】"
                MsgBox "自动传递失败" & Chr(10) & "您可以选择手工粘贴数据至主系统！", , "【系统提示】"
                Exit Sub
            End If
            
            If Workbooks(Mark).Sheets("Z9").Visible = True Then
                Arr1 = Array("B9:C13", "B16:C18", "B21:C21", "B24:C28", "B31:C35", "B38:C40", "B45:C45", "B50:C53", "B56:C56", "B61:C66", "B70:C83", "B86:C95", "B99:C108", "B111:C124", "B126:C127", "B129:C129", "B131:C133", "B135:C136", "B138:C144")
                Arr2 = Array("B4:C8", "B11:C13", "B16:C16", "B19:C23", "B26:C30", "B33:C35", "B40:C40", "B45:C48", "B51:C51", "B56:C61", "B65:C78", "B81:C90", "B94:C103", "B106:C119", "B121:C122", "B124:C124", "B126:C128", "B130:C131", "B133:C139")
                
                For IntArr = 1 To UBound(Arr1)
                    Workbooks(Mark).Sheets("Z9").Range(Arr1(IntArr)).Value = ThisWorkbook.Sheets("试算平衡表").Range(Arr2(IntArr)).Value
                Next IntArr
                
                MsgBox "数据传递完成！", , "【系统提示】"
            Else
                MsgBox "传递失败 & chr(10) & 您可能未登陆主系统！", , "【系统提示】"
                Exit Sub
            End If
            
        Case Is = vbNo
            Sheets("试算平衡表").Range("B3:C139").Copy
            MsgBox "数据复制完成，可使用粘贴！", , "【系统提示】"
    End Select
    
    
End Sub

