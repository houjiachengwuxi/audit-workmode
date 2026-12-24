Attribute VB_Name = "CertificateSampling"
Option Explicit

Sub Initialization() '该程序系对数据区域进行初始化

Sheets("凭证抽查").Range("A3:G1048576").ClearContents
Sheets("科目对照").Range("A3:G1048576").ClearContents
'======================================================清除数据区域
If Sheets("抽凭格式").Visible = True Then
Sheets("抽凭格式").Visible = 2
End If
'======================================================隐藏影响体验的内容
Call DeleteNumSheets

MsgBox "初始化完成！", , "【系统提示】"
End Sub

Sub DeleteNumSheets() '该程序为子程序，用于删除执行后生成的检查表
Dim Sha As Worksheet
Application.ScreenUpdating = False
Application.DisplayAlerts = False
For Each Sha In Worksheets
If Val(Sha.Name) <> 0 Then
Sha.Delete
End If
Next
Sheets("抽查汇总").Range("A3:H1048576").ClearContents
Application.ScreenUpdating = True
Application.DisplayAlerts = True
End Sub




Sub Sampling() '执行抽凭程序
Dim KmRng As Range '用于科目对照表的循环
Dim SamTimes As Long  '确定抽凭的次数
Dim MaxVal As Double '确定最大值
Dim MaxRng As Range '确定最大值单元格所在位置
Dim MarkTimeUP As Long '用以标记所某一分录所在位置的范围
Dim MarkTimeDown As Long '用以标记所某一分录所在位置的范围
Dim CountDate As Long '统计一个科目录入的数据行数，以便在新建检查表时插入足够的行数
Dim UnionRng As Range  '用于合并放置入检查表的范围
Dim DateRng As Range  '用于汇总表
Dim Sha As Worksheet '用于捕捉新建表格

Dim UPrange As Range
Dim DOWNrange As Range
Dim ErrorTimes As Integer
Dim RowName As Long

If CountRows("科目对照", "A") > 2 Then '补刷新科目对照表，避免丢失始存数信息而丢失少量的抽凭样本；
    Call NewAccount
End If

Sheets("科目对照").Range("E3:E" & CountRows("科目对照", "A")) = Sheets("科目对照").Range("E3:E" & CountRows("科目对照", "A")).Value '使始存数成为值
Call DeleteNumSheets '使用前调用消除已有表格
If CountRows("凭证抽查", "A") < 4 Then
MsgBox "未检测到“凭证”数据！", 48, "【错误提示】"
Sheets("凭证抽查").Range("A3:G30").Select
Exit Sub
End If
'=====================================================检查是否存在可抽取的凭证内容，若不存在则直接停止程序！
If CountRows("科目对照", "A") < 4 Then
MsgBox "未检测到“科目”数据！" & Chr(10) & "若您希望跳过科目余额表加工请在科目对照表中点击更新按钮，并补充个别中文称谓修正乱码！", 48, "【错误提示】"
Sheets("科目对照").Select
Sheets("科目对照").Range("A3:B30").Select
Exit Sub
Else
    For Each KmRng In Sheets("科目对照").Range("C3:C" & CountRows("科目对照", "A"))
    If IsError(KmRng) Then
    Sheets("科目对照").Select
    KmRng.Activate
    MsgBox "科目对照表中存在乱码，请修正！", 48, "【错误提示】"
    Exit Sub
    End If
    Next
End If
'=====================================================检查是否存在可抽取的科目内容，若不存在则直接停止程序！


Application.ScreenUpdating = False
Application.DisplayAlerts = False
Sheets("凭证抽查").Columns("D:D").TextToColumns Destination:=Range("D1"), DataType:=xlDelimited, FieldInfo:=Array(1, 2) '将科目编码列强制转换为文本型数据
Sheets("科目对照").Columns("A:A").TextToColumns Destination:=Range("A1"), DataType:=xlDelimited, FieldInfo:=Array(1, 2) '将科目编码列强制转换为文本型数据
If CountRows("科目对照", "C") = 2 Then '如果一级科目采用粘贴值，而又不点选其它单元格，将无法更新科目对照表的公式，这里在运行前，强制更新
Call NewAccount

End If
    ActiveWorkbook.Worksheets("凭证抽查").Sort.SortFields.Clear
    ActiveWorkbook.Worksheets("凭证抽查").Sort.SortFields.Add Key:=Range("A3:A" & CountRows("凭证抽查", "A")), _
        SortOn:=xlSortOnValues, Order:=xlAscending, DataOption:=xlSortNormal
    ActiveWorkbook.Worksheets("凭证抽查").Sort.SortFields.Add Key:=Range("B3:B" & CountRows("凭证抽查", "A")), _
        SortOn:=xlSortOnValues, Order:=xlAscending, DataOption:=xlSortNormal
    With ActiveWorkbook.Worksheets("凭证抽查").Sort
        .SetRange Range("A2:G" & CountRows("凭证抽查", "A"))
        .Header = xlYes
        .MatchCase = False
        .Orientation = xlTopToBottom
        .SortMethod = xlPinYin
        .Apply
    End With
    

Sheets("凭证抽查").Range("M3:M" & CountRows("凭证抽查", "D")) = Sheets("凭证抽查").Range("D3:D" & CountRows("凭证抽查", "D")).Value '关联科目对照表的D列
Sheets("凭证抽查").Columns("M:M").TextToColumns Destination:=Range("M1"), DataType:=xlDelimited, FieldInfo:=Array(1, 2) '将科目编码列强制转换为文本型数据

    
    
'=====================================================预处理,包括调整格式，对凭证的内容重新排序，防止有错位的凭证号！



'————————————————————————————————————————

Sheets("凭证抽查").Select '填充语句需要在当页

    For Each KmRng In Sheets("科目对照").Range("A3:A" & CountRows("科目对照", "A"))
        If KmRng.Offset(0, 4) > 0 Then '判断是否存在相关分录，若为0，则不进行该科目的抽凭
            
            If KmRng.Offset(0, 6) = "仅取借方" Then '具体科目控制取数方向,据此确定能够选取的数值
                Sheets("凭证抽查").Range("N3") = "=IFERROR(IF(FIND(" & Chr(34) & KmRng & Chr(34) & ",LEFT(M3,LEN(" & Chr(34) & KmRng & Chr(34) & "))),iferror(ABS(F3),0)),0)"
            ElseIf KmRng.Offset(0, 6) = "仅取贷方" Then
                Sheets("凭证抽查").Range("N3") = "=IFERROR(IF(FIND(" & Chr(34) & KmRng & Chr(34) & ",LEFT(M3,LEN(" & Chr(34) & KmRng & Chr(34) & "))),iferror(ABS(G3),0)),0)"
            ElseIf KmRng.Offset(0, 6) = "禁止抽取" Then
                Sheets("凭证抽查").Range("N3") = ""
            Else
                Sheets("凭证抽查").Range("N3") = "=IFERROR(IF(FIND(" & Chr(34) & KmRng & Chr(34) & ",LEFT(M3,LEN(" & Chr(34) & KmRng & Chr(34) & "))),iferror(ABS(F3),0)+iferror(ABS(G3),0)),0）"
            End If
            Sheets("凭证抽查").Select '用于下面的填充语句能够生效
            Sheets("凭证抽查").Range("N3").AutoFill Destination:=Range("N3:N" & CountRows("凭证抽查", "A")), Type:=xlFillDefault
            
        
        
        For SamTimes = 1 To Sheets("凭证抽查").Range("K4") '根据已确定的循环次数进行抽凭
            If KmRng.Offset(0, 3) > 0 Then '判断现存的分录中还有复核条件的分录可以被抽取
            
            

            
            Sheets("凭证抽查").Range("N3:N" & CountRows("凭证抽查", "N")) = Sheets("凭证抽查").Range("N3:N" & CountRows("凭证抽查", "N")).Value  '将N列转化为值，使FIND语句能找到对应值
Select Case Sheets("凭证抽查").Range("K3") '判断使用的抽样方式
Case Is = "大额抽样" '选择为大额抽样时
            MaxVal = Application.WorksheetFunction.Max(Sheets("凭证抽查").Range("N:N")) '得出最大值
Case Is = "随机抽样" '选择为随机抽样时
Randomize '随机种子
            MaxVal = Application.WorksheetFunction.Large(Sheets("凭证抽查").Range("N:N"), Int(Application.WorksheetFunction.CountIfs(Sheets("凭证抽查").Range("N:N"), "<>0", Sheets("凭证抽查").Range("N:N"), "<>") * Rnd) + 1) '得出随机值
End Select
            Set MaxRng = Sheets("凭证抽查").Range("N3:N" & CountRows("凭证抽查", "N")).Find(MaxVal, LookAt:=xlWhole) '查找目标值所在的位置
            
            If MaxRng Is Nothing Then '20240416科目对照中选择禁止抽取时避免查找异常
                Exit For
            ElseIf MaxRng.Value = 0 Then '20240224用户设定为仅选借方或者仅选贷方时，实存更少，导致无法抽出目标数
                Exit For
            End If
            
            Set UPrange = Sheets("凭证抽查").Range("A2:A" & CountRows("凭证抽查", "A")).Find(Cells(MaxRng.Row, 1), , , xlWhole, , xlNext)
            If Not UPrange Is Nothing Then
            MarkTimeUP = UPrange.Row
            End If
            
            Set DOWNrange = Sheets("凭证抽查").Range("A2:A" & CountRows("凭证抽查", "A")).Find(Cells(MaxRng.Row, 1), , , xlWhole, , xlPrevious)
            If Not DOWNrange Is Nothing Then
            MarkTimeDown = DOWNrange.Row
            End If
            
            Set UPrange = Sheets("凭证抽查").Range("B" & MarkTimeUP - 1 & ":B" & MarkTimeDown).Find(Cells(MaxRng.Row, 2), , , xlWhole, , xlNext)
            If Not UPrange Is Nothing Then
            MarkTimeUP = UPrange.Row '此处减一是为了满足XLnext从第二格开始查找的特征
            End If
            
            Set DOWNrange = Sheets("凭证抽查").Range("B" & MarkTimeUP + 1 & ":B" & MarkTimeDown).Find(Cells(MaxRng.Row, 2), , , xlWhole, , xlPrevious)
            If Not DOWNrange Is Nothing Then
            MarkTimeDown = DOWNrange.Row '此处加一原理同上
            End If
            
            If UPrange Is Nothing Or DOWNrange Is Nothing Then
                ErrorTimes = ErrorTimes + 1
                MsgBox "在查找" & Cells(MaxRng.Row, 1).Value & "的" & Cells(MaxRng.Row, 2).Value & "时遭遇异常，单独跳过该笔；请检查该凭证是否是完整的分录，建议视情况重新执行抽凭！" & Chr(10) & _
                "如果是属于损益结转类，可能是在序时账加工时因该分录的摘要不一致导致漏删，可以考虑序时账加工时保留结转损益凭证，再重新抽凭！", , "【提示】"
                
                If ErrorTimes > 10 Then
                    MsgBox "统计发现，您提供的抽样基础数据累计报错超过10次，这通常意味着数据异常情况较为严重，终止本次运行，请先检查数据本身！", , "【提示】"
                    Application.ScreenUpdating = True
                    Application.DisplayAlerts = True
                    Sheets("凭证抽查").Select
                    Exit Sub
                End If
                
                Exit For
            End If
            
'=======================================================================至此已获取到目标目录的地址范围
            If Sheets("凭证抽查").Range("K6") = "显示科目明细" Then
            CountDate = CountDate + 1
            Else
            CountDate = CountDate + MarkTimeDown - MarkTimeUP + 1 '统计需要新增检查表的行数
            End If
            
            Sheets("抽查汇总").Range("B" & CountRows("抽查汇总", "B") + 1) = Sheets("凭证抽查").Cells(MaxRng.Row, 1).Value  '该三行用于同时生成汇总记录
            Sheets("抽查汇总").Range("C" & CountRows("抽查汇总", "C") + 1) = Sheets("凭证抽查").Cells(MaxRng.Row, 2).Value
            Sheets("抽查汇总").Range("D" & CountRows("抽查汇总", "D") + 1) = Application.WorksheetFunction.VLookup(KmRng.Value, Sheets("科目对照").Range("A:B"), 2, 0) & "-" & Sheets("凭证抽查").Cells(MaxRng.Row, 5).Value
            ActiveSheet.Hyperlinks.Add Anchor:=Sheets("抽查汇总").Range("E" & CountRows("抽查汇总", "E") + 1), Address:="", SubAddress:= _
        Chr(39) & KmRng.Value & "'!A1", TextToDisplay:=KmRng.Value
            Sheets("抽查汇总").Range("F" & CountRows("抽查汇总", "F") + 1) = Application.WorksheetFunction.VLookup(KmRng.Value, Sheets("科目对照").Range("A:C"), 3, 0)
            
            
            'RowName = CountRows("抽查汇总", "H")
            'Sheets("抽查汇总").Range("H" & RowName + 1).Value = Sheets("抽查汇总").Range("H" & RowName + 1).Offset(0, -2).Value & "-" & Month(Sheets("抽查汇总").Range("H" & RowName + 1).Offset(0, -6).Value) & "月" & Sheets("抽查汇总").Range("H" & RowName + 1).Offset(0, -5).Value & "·" & Sheets("抽查汇总").Range("H" & RowName + 1).Offset(0, -4).Value
            
                If Sheets("凭证抽查").Range("K5") = "禁止重复" Then '判断是删除整个分录的科目标记还是删除单条分录的科目标记！
                Sheets("凭证抽查").Range("M" & MarkTimeUP & ":N" & MarkTimeDown).ClearContents
                Else
                Sheets("凭证抽查").Range("M" & MaxRng.Row & ":N" & MaxRng.Row).ClearContents
                End If
            
            If Sheets("凭证抽查").Range("K6") = "显示科目明细" Then
            MarkTimeUP = MaxRng.Row
            MarkTimeDown = MaxRng.Row
            End If
            
            If UnionRng Is Nothing Then
            Set UnionRng = Sheets("凭证抽查").Range("A" & MarkTimeUP)
            Set DateRng = Sheets("凭证抽查").Range("A" & MarkTimeUP)
            End If
            Set UnionRng = Union(Sheets("凭证抽查").Range("A" & MarkTimeUP & ":C" & MarkTimeDown), UnionRng)
            Set UnionRng = Union(Sheets("凭证抽查").Range("E" & MarkTimeUP & ":G" & MarkTimeDown), UnionRng)
            Set DateRng = Union(Sheets("凭证抽查").Range("A" & MarkTimeUP & ":C" & MarkTimeDown), DateRng)
            
            
            
            End If
        Next SamTimes
        
            If Not UnionRng Is Nothing Then
        
                If Sheets("抽凭格式").Visible = 2 Then  '创建一张检查表到工作簿末端
                Sheets("抽凭格式").Visible = True
                End If
            Sheets("抽凭格式").Copy after:=Sheets(Worksheets.Count)
            Sheets("抽凭格式 (2)").Name = KmRng.Value
            Sheets(KmRng.Value).Range("A6").Value = KmRng.Offset(0, 1).Value & "科目检查表"
            Sheets(KmRng.Value).Range("K5").Value = KmRng.Offset(0, 2).Value
            
            
            '判断新建检查表是否有足够的行数，是否需要插入
            If CountDate > 13 Then
            Sheets(KmRng.Value).Rows("12:" & CountDate - 1).Insert Shift:=xlDown, CopyOrigin:=xlFormatFromLeftOrAbove
            UnionRng.Copy
            Sheets(KmRng.Value).Range("A11").PasteSpecial Paste:=xlPasteValues
            Sheets(KmRng.Value).Range("H11:O11").AutoFill Destination:=Range("H11:O" & CountDate + 10), Type:=xlFillDefault '填充钩号
            ElseIf CountDate < 14 And CountDate > 11 Then
            UnionRng.Copy
            Sheets(KmRng.Value).Range("A11").PasteSpecial Paste:=xlPasteValues
            Sheets(KmRng.Value).Range("H11:O11").AutoFill Destination:=Range("H11:O" & CountDate + 10), Type:=xlFillDefault '填充钩号
            ElseIf CountDate > 0 Then
            UnionRng.Copy
            Sheets(KmRng.Value).Range("A11").PasteSpecial Paste:=xlPasteValues
                If CountDate > 1 Then
                Sheets(KmRng.Value).Range("H11:O11").AutoFill Destination:=Range("H11:O" & CountDate + 10), Type:=xlFillDefault '填充钩号
                End If
            End If
            
            

            Sheets(KmRng.Value).UsedRange = Sheets(KmRng.Value).UsedRange.Value
            
            Set UnionRng = Nothing '清除数据
            Set DateRng = Nothing '清除数据
            CountDate = 0 '清除数据
            Sheets(KmRng.Value).Range("A6").Select '改善视觉效果
            
            End If
            
            
            End If '这个是大前提的结束
            
    Next

            If Sheets("抽凭格式").Visible = True Then  '隐藏格式表
            Sheets("抽凭格式").Visible = 2
            End If


'————————————————————————————————————————

'————————————————————————————————————————
Sheets("科目对照").Range("D3:D" & CountRows("科目对照", "D")) = Sheets("科目对照").Range("D3:D" & CountRows("科目对照", "D")).Value
Sheets("凭证抽查").Range("M:N").ClearContents

Call RenewSampleName '补抽凭命名


Application.ScreenUpdating = True
Application.DisplayAlerts = True
Sheets("凭证抽查").Select
MsgBox "已按要求完成凭证抽样，您可以在抽查汇总表中查看情况！", , "【系统提示】"


End Sub


Sub ReadingSource()
Dim Tc As Integer  '用于统计运行反馈提示
Tc = 0
Call Initialization

If Sheets("月转年表").AutoFilterMode Then
    Sheets("月转年表").ShowAllData
End If

If Sheets("序时账定表").AutoFilterMode Then
    Sheets("序时账定表").ShowAllData
End If

If CountRows("月转年表", "K") > 1 Then '需两者都经过加工才可以读取
Sheets("科目对照").Range("A3:B" & CountRows("月转年表", "K") + 1) = Sheets("月转年表").Range("K2:L" & CountRows("月转年表", "K")).Value
Tc = Tc + 1
End If

If CountRows("序时账定表", "A") > 1 Then '需两者都经过加工才可以读取
Sheets("凭证抽查").Range("A3:G" & CountRows("序时账定表", "A") + 1) = Sheets("序时账定表").Range("A2:G" & CountRows("序时账定表", "A")).Value
Sheets("凭证抽查").Columns("D:D").TextToColumns Destination:=Range("D1"), DataType:=xlDelimited, FieldInfo:=Array(1, 2)
Tc = Tc + 2
End If

Select Case Tc

Case 0
MsgBox "未发现序时账及科目余额表模块有可读取数据！", 48, "【错误提示】"
Case 1
MsgBox "仅读取到科目余额表信息，请知悉！", 48, "【系统提示】"
Case 2
MsgBox "仅读取到序时账信息，请知悉！", 48, "【系统提示】"
Case 3
MsgBox "数据读取成功！", 48, "【系统提示】"

End Select

End Sub

Sub CertificationPrint()
Dim Sha As Worksheet
Dim PrintArray()
Dim ShCount As Long
ShCount = 1
ReDim Preserve PrintArray(1 To ShCount)
PrintArray(1) = "抽查汇总"


For Each Sha In Worksheets
If Val(Sha.Name) <> 0 Then
ShCount = ShCount + 1
ReDim Preserve PrintArray(1 To ShCount)
PrintArray(ShCount) = Sha.Name
End If
Sheets(PrintArray()).Select
Next
MsgBox "请选择合适的打印机进行打印！", , "【系统提示】"
If Application.Dialogs(xlDialogPrint).Show = False Then
Sheets("凭证抽查").Activate
End If
End Sub

Sub EmbedSystem()
Dim rng As Range
Dim ABC As Long  '用于判断工作薄数量
Dim BBC As Long  '用于记录正在打开的底稿数量
Dim Mark As Long '用于记录目标的税审系统
Application.ScreenUpdating = False
For ABC = 1 To Workbooks.Count
If Workbooks(ABC).Name Like "*东林操作系统*" And Workbooks(ABC).Name <> ThisWorkbook.Name Then
BBC = BBC + 1
Mark = ABC
End If
Next ABC

If CountRows("科目对照", "C") > 2 Then
        For Each rng In Range("C2:C" & CountRows("科目对照", "C"))
            If IsError(rng) Then
            MsgBox "发现索引中存在乱码，请根据建议进行手动修正！", 48, "【系统提示】"
            Application.ScreenUpdating = True
            Exit Sub
            End If
        Next
Else
MsgBox "未发现索引，请检查！", 48, "【系统提示】"
Application.ScreenUpdating = True
Exit Sub
End If


On Error Resume Next

If MsgBox("是否需要将检查表嵌入至鉴证系统？", vbQuestion + vbYesNo, "【系统询问】") = vbYes Then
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
        For Each rng In ThisWorkbook.Sheets("科目对照").Range("C3:C" & CountRows("科目对照", "C"))
            If Workbooks(Mark).Sheets(Left(rng.Value, (InStr(1, rng.Value, "-") - 1))) Is Nothing Or ThisWorkbook.Sheets(rng.Offset(0, -2).Value) Is Nothing Then
            '这种情况是鉴证系统或辅助系统没有该表，那么该检查表不再处理。
            Else
                If Workbooks(Mark).Sheets(Left(rng.Value, (InStr(1, rng.Value, "-") - 1))).Visible = 2 Then '如果表格存在，但被隐藏
                Workbooks(Mark).Sheets(Left(rng.Value, (InStr(1, rng.Value, "-") - 1))).Visible = True '显示出来
                End If
            Workbooks(Mark).Unprotect
            ThisWorkbook.Sheets(rng.Offset(0, -2).Value).Copy after:=Workbooks(Mark).Sheets(Left(rng.Value, (InStr(1, rng.Value, "-") - 1)))
            End If
        Next
    Else
    MsgBox "数据嵌入失败！" & Chr(10) & "可能的错误原因：" & Chr(10) & "1.未打开“企业所得税汇算清缴鉴证操作系统·主系统”文件（请文件名确认有双引号中的名称）；" & Chr(10) & "2.您的EXCEL文件之间是以单独进程运行的（请使用打印功能，直接装订纸质底稿！）", 48, "【系统提示】"
    Application.ScreenUpdating = True
    Exit Sub
    End If
MsgBox "嵌入完成！", 48, "【系统提示】"
End If
Application.ScreenUpdating = True
End Sub


Sub GetSampling()
Dim Rx As Integer
Dim Rarr()
Dim Sha As Worksheet
Dim ADstring As String
Dim CDstring As String
Dim BDstring As String
Dim SP As Shape
Dim SheetName As String

Dim BJrng As Range
Dim BJadd As String
Dim BJNUM As Integer

Application.ScreenUpdating = False
    ADstring = Application.ThisWorkbook.path
    
    If Dir(ADstring & "\07【系统保存的其他文件】", vbDirectory) = "" Then
        SheetName = "【抽凭】" & Sheets("凭证抽查").Range("K8") & "(" & Replace(Replace(Now, ":", ""), "/", "") & ").xlsx"
        CDstring = "【抽凭】" & Sheets("凭证抽查").Range("K8") & "(" & Replace(Replace(Now, ":", ""), "/", "") & ").xlsx"
    Else
        SheetName = "【抽凭】" & Sheets("凭证抽查").Range("K8") & "(" & Replace(Replace(Now, ":", ""), "/", "") & ").xlsx"
        CDstring = "07【系统保存的其他文件】\【抽凭】" & Sheets("凭证抽查").Range("K8") & "(" & Replace(Replace(Now, ":", ""), "/", "") & ").xlsx"
    End If
    BDstring = ADstring & "\" & CDstring

Rx = 1
ReDim Preserve Rarr(1 To Rx)
Rarr(1) = "抽查汇总"
For Each Sha In Worksheets
If Val(Sha.Name) <> 0 Then
    Rx = Rx + 1
    ReDim Preserve Rarr(1 To Rx)
    Rarr(Rx) = Sha.Name
End If
Next


If Rx > 1 Then '判断是否存在检查表
        If MsgBox("是否需要独立生成一份抽凭文件？" & Chr(10) & "点击确定后,需等待数秒！", vbQuestion + vbYesNo, "【系统】") = vbYes Then
        ThisWorkbook.Sheets(Rarr()).Select
        ThisWorkbook.Unprotect
        ThisWorkbook.Sheets(Rarr()).Copy
            Sheets(Rarr()).Select
            Cells.Copy
            Cells.PasteSpecial Paste:=xlPasteValues, operation:=xlNone, skipblanks:=False, Transpose:=False
            ChDir ADstring
            ActiveWorkbook.SaveAs FileName:=BDstring, FileFormat:=xlOpenXMLWorkbook, CreateBackup:=False
        Workbooks(SheetName).Sheets("抽查汇总").Activate
        Workbooks(SheetName).Sheets("抽查汇总").Select
        For Each SP In Workbooks(SheetName).Sheets("抽查汇总").Shapes
        SP.Delete
        Next
        Workbooks(SheetName).Sheets("抽查汇总").Columns("G:P").Delete
        
        Else
        Application.ScreenUpdating = True
        Exit Sub
        End If

ThisWorkbook.Sheets("凭证抽查").Activate
MsgBox "已将文件生成至辅助系统所在目录下！", , "【系统】"
Workbooks(SheetName).Save
Workbooks(SheetName).Close
Else
MsgBox "未检测到检查表的存在，请先生执行抽凭！", , "【系统】"
End If
End Sub

Sub NewAccount()

If CountRows("科目对照", "G") > 3 Then  '强制去除一个值，以更新下面行次对应G不等A的时候的公式 20200115；异常问题是抽10笔的时候有抽漏，原因未追查，暂如此修补。
Sheets("科目对照").Range("G" & CountRows("科目对照", "G")).ClearContents
End If

Sheets("科目对照").Range("I3:I" & CountRows("KM科目表", "A") + 1) = Sheets("KM科目表").Range("A2:A" & CountRows("KM科目表", "A")).Value
Sheets("科目对照").Range("J3:J" & CountRows("KM科目表", "A") + 1) = Sheets("KM科目表").Range("C2:C" & CountRows("KM科目表", "A")).Value
Sheets("科目对照").Range("K3:K" & CountRows("KM科目表", "A") + 1) = Sheets("KM科目表").Range("D2:D" & CountRows("KM科目表", "A")).Value


If CountRows("科目对照", "A") > 3 Then

Sheets("凭证抽查").Columns("D:D").TextToColumns Destination:=Range("D1"), DataType:=xlDelimited, FieldInfo:=Array(1, 2) '将科目编码列强制转换为文本型数据
Sheets("科目对照").Columns("A:A").TextToColumns Destination:=Range("A1"), DataType:=xlDelimited, FieldInfo:=Array(1, 2) '将科目编码列强制转换为文本型数据

        Sheets("科目对照").Range("A" & CountRows("科目对照", "A") + 1 & ":G1048576").ClearContents
        If CountRows("科目对照", "G") <> CountRows("科目对照", "A") Then
        Sheets("科目对照").Range("C3") = "=VLOOKUP(B3,科目对照!J:K,2,FALSE)" '填充公式
        Sheets("科目对照").Range("E3") = "=COUNTIF(凭证抽查!D:D,科目对照!A3&" & Chr(34) & "*" & Chr(34) & ")" '填充公式
        Sheets("科目对照").Range("D3") = "=COUNTIF(凭证抽查!M:M,科目对照!A3&" & Chr(34) & "*" & Chr(34) & ")" '填充公式
        
            With Sheets("科目对照").Range("G3").Validation
                .Delete
                .Add Type:=xlValidateList, AlertStyle:=xlValidAlertStop, Operator:= _
                xlBetween, Formula1:="不设限制,仅取借方,仅取贷方,禁止抽取"
                .IgnoreBlank = True
                .InCellDropdown = True
                .IMEMode = xlIMEModeNoControl
                .ShowInput = True
                .ShowError = True
            End With
        
        On Error Resume Next
        Sheets("科目对照").Select '填充语句需要在当页
        Sheets("科目对照").Range("G3") = "=iferror(VLOOKUP(B3,科目对照!J:L,3,FALSE)," & Chr(34) & "不设限制" & Chr(34) & ")"
        Sheets("科目对照").Range("C3:G3").AutoFill Destination:=Range("C3:G" & CountRows("科目对照", "A")), Type:=xlFillDefault
        Sheets("科目对照").Range("C3:G" & CountRows("科目对照", "B")).Value = Sheets("科目对照").Range("C3:G" & CountRows("科目对照", "B")).Value
        '修订为值，进行排序，使得少发生的科目优先抽取
        
    With Sheets("科目对照").Sort
        .SortFields.Clear
        .SortFields.Add Key:=Sheets("科目对照").Range("E2"), Order:=xlAscending ' E2单元格作为关键列进行升序排序
        .SetRange Sheets("科目对照").Range("A2:G" & CountRows("科目对照", "A")) ' 指定要排序的范围，包括标题行
        .Header = xlYes ' 表示第一行包含标题
        .MatchCase = False
        .Orientation = xlTopToBottom
        .SortMethod = xlPinYin
        .Apply
    End With
        

        
        Sheets("科目对照").Range("C3") = "=VLOOKUP(B3,科目对照!J:K,2,FALSE)" '填充公式
        Sheets("科目对照").Range("E3") = "=COUNTIF(凭证抽查!D:D,科目对照!A3&" & Chr(34) & "*" & Chr(34) & ")" '填充公式
        Sheets("科目对照").Range("D3") = "=COUNTIF(凭证抽查!M:M,科目对照!A3&" & Chr(34) & "*" & Chr(34) & ")" '填充公式
        Sheets("科目对照").Range("C3:E3").AutoFill Destination:=Range("C3:E" & CountRows("科目对照", "A")), Type:=xlFillDefault
        
        
        End If

ElseIf CountRows("科目对照", "A") = 2 And CountRows("凭证抽查", "A") > 3 Then '此时科目对照表为空；为了应对一些用户不会加工科目余额表的情况导致无法抽凭进行按序时账情况直接生成的方式处理
        
        Sheets("凭证抽查").Range("S3:S" & CountRows("凭证抽查", "A")).FormulaR1C1 = "=MID(RC[-15],1,4)"
        Sheets("凭证抽查").Range("S3:S" & CountRows("凭证抽查", "A")).Value = Sheets("凭证抽查").Range("S3:S" & CountRows("凭证抽查", "A")).Value
        Sheets("凭证抽查").Range("S3:S" & CountRows("凭证抽查", "A")).RemoveDuplicates Columns:=1, Header:=xlNo
        Sheets("凭证抽查").Range("S2").Value = "一级代码"
        If Sheets("凭证抽查").AutoFilterMode = False Then
        Sheets("凭证抽查").Range("S2").AutoFilter
        Else
        Sheets("凭证抽查").AutoFilterMode = False
        Sheets("凭证抽查").Range("S2").AutoFilter
        End If
        Sheets("凭证抽查").AutoFilter.Sort.SortFields.Clear
        Sheets("凭证抽查").AutoFilter.Sort.SortFields.Add Key:=Sheets("凭证抽查").Range("S3:S" & CountRows("凭证抽查", "S")), SortOn:=xlSortOnValues, Order:=xlAscending, DataOption:=xlSortNormal
        '未确认add和add2的应用区别
        With Sheets("凭证抽查").AutoFilter.Sort
            .Header = xlYes
            .MatchCase = False
            .Orientation = xlTopToBottom
            .SortMethod = xlPinYin
            .Apply
        End With
        If Sheets("凭证抽查").AutoFilterMode = True Then '先取消一次筛选状态
        Sheets("凭证抽查").Range("S2").AutoFilter
        End If
        Sheets("凭证抽查").Range("S2").AutoFilter
        Sheets("科目对照").Range("A3:A" & CountRows("凭证抽查", "S")).Value = Sheets("凭证抽查").Range("S3:S" & CountRows("凭证抽查", "S")).Value
        Sheets("科目对照").Columns("A:A").TextToColumns Destination:=Range("A1"), DataType:=xlDelimited, FieldInfo:=Array(1, 2)
        Sheets("凭证抽查").Range("S2:S" & CountRows("凭证抽查", "S")).ClearContents
        
        '下面这段和正常抽凭填充的公式不一样，但重复内容也多，暂不做优化处理，测试用
        If CountRows("科目对照", "G") <> CountRows("科目对照", "A") Then
        Sheets("科目对照").Range("B3") = "=VLOOKUP(value(A3),科目对照!I:J,2,FALSE)" '填充公式
        Sheets("科目对照").Range("C3") = "=VLOOKUP(B3,科目对照!J:K,2,FALSE)" '填充公式
        Sheets("科目对照").Range("E3") = "=COUNTIF(凭证抽查!D:D,科目对照!A3&" & Chr(34) & "*" & Chr(34) & ")" '填充公式
        Sheets("科目对照").Range("D3") = "=COUNTIF(凭证抽查!M:M,科目对照!A3&" & Chr(34) & "*" & Chr(34) & ")" '填充公式
        
            With Sheets("科目对照").Range("G3").Validation
                .Delete
                .Add Type:=xlValidateList, AlertStyle:=xlValidAlertStop, Operator:= _
                xlBetween, Formula1:="不设限制,仅取借方,仅取贷方,禁止抽取"
                .IgnoreBlank = True
                .InCellDropdown = True
                .IMEMode = xlIMEModeNoControl
                .ShowInput = True
                .ShowError = True
            End With
        
        On Error Resume Next
        Sheets("科目对照").Select '填充语句需要在当页
        Sheets("科目对照").Range("G3") = "=iferror(VLOOKUP(value(A3),科目对照!I:L,4,FALSE)," & Chr(34) & "不设限制" & Chr(34) & ")"
        Sheets("科目对照").Range("B3:G3").AutoFill Destination:=Range("B3:G" & CountRows("科目对照", "A")), Type:=xlFillDefault
        Sheets("科目对照").Range("B3:G" & CountRows("科目对照", "B")).Value = Sheets("科目对照").Range("B3:G" & CountRows("科目对照", "B")).Value
        '修订为值，进行排序，使得少发生的科目优先抽取
        
    With Sheets("科目对照").Sort
        .SortFields.Clear
        .SortFields.Add Key:=Sheets("科目对照").Range("E2"), Order:=xlAscending ' E2单元格作为关键列进行升序排序
        .SetRange Sheets("科目对照").Range("A2:G" & CountRows("科目对照", "A")) ' 指定要排序的范围，包括标题行
        .Header = xlYes ' 表示第一行包含标题
        .MatchCase = False
        .Orientation = xlTopToBottom
        .SortMethod = xlPinYin
        .Apply
    End With
        

        
        Sheets("科目对照").Range("C3") = "=VLOOKUP(B3,科目对照!J:K,2,FALSE)" '填充公式
        Sheets("科目对照").Range("E3") = "=COUNTIF(凭证抽查!D:D,科目对照!A3&" & Chr(34) & "*" & Chr(34) & ")" '填充公式
        Sheets("科目对照").Range("D3") = "=COUNTIF(凭证抽查!M:M,科目对照!A3&" & Chr(34) & "*" & Chr(34) & ")" '填充公式
        Sheets("科目对照").Range("C3:E3").AutoFill Destination:=Range("C3:E" & CountRows("科目对照", "A")), Type:=xlFillDefault
        
        
        End If

    
End If


End Sub



Sub TimeSort()
    
    If CountRows("抽查汇总", "B") > 2 Then
    ActiveWorkbook.Worksheets("抽查汇总").Sort.SortFields.Clear
    ActiveWorkbook.Worksheets("抽查汇总").Sort.SortFields.Add Key:=Range("B3:B" & CountRows("抽查汇总", "B")), _
        SortOn:=xlSortOnValues, Order:=xlAscending, DataOption:=xlSortNormal
    ActiveWorkbook.Worksheets("抽查汇总").Sort.SortFields.Add Key:=Range("C3:C" & CountRows("抽查汇总", "B")), _
        SortOn:=xlSortOnValues, Order:=xlAscending, DataOption:=xlSortNormal
    With ActiveWorkbook.Worksheets("抽查汇总").Sort
        .SetRange Range("A2:H" & CountRows("抽查汇总", "B"))
        .Header = xlYes
        .MatchCase = False
        .Orientation = xlTopToBottom
        .SortMethod = xlPinYin
        .Apply
    End With
        Dim Tx As Long
        If CountRows("抽查汇总", "B") > 2 Then
        For Tx = 1 To CountRows("抽查汇总", "B") - 2
        Sheets("抽查汇总").Range("A" & 2 + Tx) = Tx
        Next Tx
        End If
    Else
    MsgBox "无数据！", 48, "【错误提示】"
    End If
End Sub


Sub AccountSort()
    If CountRows("抽查汇总", "B") > 2 Then
    ActiveWorkbook.Worksheets("抽查汇总").Sort.SortFields.Clear
    ActiveWorkbook.Worksheets("抽查汇总").Sort.SortFields.Add Key:=Range("E3:E" & CountRows("抽查汇总", "B")), _
        SortOn:=xlSortOnValues, Order:=xlAscending, DataOption:=xlSortNormal
    With ActiveWorkbook.Worksheets("抽查汇总").Sort
        .SetRange Range("A2:H" & CountRows("抽查汇总", "B"))
        .Header = xlYes
        .MatchCase = False
        .Orientation = xlTopToBottom
        .SortMethod = xlPinYin
        .Apply
    End With
        Dim Tx As Long
        If CountRows("抽查汇总", "B") > 2 Then
        For Tx = 1 To CountRows("抽查汇总", "B") - 2
        Sheets("抽查汇总").Range("A" & 2 + Tx) = Tx
        Next Tx
        End If
    Else
    MsgBox "无数据！", 48, "【错误提示】"
    End If
End Sub


Sub IDsort()

    If CountRows("抽查汇总", "B") > 2 Then
        Sheets("抽查汇总").Range("A3").Value = "=MID(F3,1,1) &IF(LEN(F3)=5,MID(F3,2,2)," & Chr(34) & 0 & Chr(34) & " & MID(F3,2,1))"
        Sheets("抽查汇总").Range("A3").AutoFill Destination:=Range("A3:A" & CountRows("抽查汇总", "B")), Type:=xlFillDefault
        Sheets("抽查汇总").Range("A3:A" & CountRows("抽查汇总", "B")).Value = Sheets("抽查汇总").Range("A3:A" & CountRows("抽查汇总", "B")).Value
    
    ActiveWorkbook.Worksheets("抽查汇总").Sort.SortFields.Clear
    ActiveWorkbook.Worksheets("抽查汇总").Sort.SortFields.Add Key:=Range("A3:A" & CountRows("抽查汇总", "B")), _
        SortOn:=xlSortOnValues, Order:=xlAscending, DataOption:=xlSortNormal
    With ActiveWorkbook.Worksheets("抽查汇总").Sort
        .SetRange Range("A2:H" & CountRows("抽查汇总", "B"))
        .Header = xlYes
        .MatchCase = False
        .Orientation = xlTopToBottom
        .SortMethod = xlPinYin
        .Apply
    End With
        Dim Tx As Long
        If CountRows("抽查汇总", "B") > 2 Then
        For Tx = 1 To CountRows("抽查汇总", "B") - 2
        Sheets("抽查汇总").Range("A" & 2 + Tx) = Tx
        Next Tx
        End If
    Else
    MsgBox "无数据！", 48, "【错误提示】"
    End If

End Sub

Sub ResultTypeSetting()
Dim CountHeight As Double '统计一张正常的高度是多少
Dim CountHeightLast As Double
Dim PageCount As Integer
Dim PageCountLast As Integer
Dim rng As Range
Dim Sha As Worksheet

MsgBox "对检查表进行排版调整使其符合打印需求，该功能会执行较久，请稍作等待！", , "【提示】"
Application.ScreenUpdating = False
Application.Calculation = xlCalculationManual



CountHeight = 0
On Error GoTo Err:

Dim PrintArray()
Dim ShCount As Long
ShCount = 0

For Each Sha In Worksheets
If Val(Sha.Name) <> 0 And Sha.Visible = True Then
ShCount = ShCount + 1
ReDim Preserve PrintArray(1 To ShCount)
PrintArray(ShCount) = Sha.Name
End If
Next

If ShCount <> 0 Then
    Sheets(PrintArray()).Select
    ActiveWindow.View = xlPageBreakPreview
    Sheets("抽查汇总").Select
    For Each Sha In Worksheets

        CountHeightLast = 0
        PageCount = Sha.HPageBreaks.Count + 1
        PageCountLast = Sha.HPageBreaks.Count - 1
        If Val(Sha.Name) <> 0 And Sha.Visible = True Then
            If PageCount >= 2 And CountHeight = 0 Then
                For Each rng In Sha.Range("A1:A" & Sha.HPageBreaks(1).Location.Row - 1)
                    CountHeight = CountHeight + rng.Height
                Next
            ElseIf PageCount >= 2 Then
                For Each rng In Sha.Range("A" & Sha.HPageBreaks(Sha.HPageBreaks.Count).Location.Row & ":A" & Sha.[A65536].End(xlUp).Row)
                    CountHeightLast = CountHeightLast + rng.Height
                Next
            End If
            If CountHeightLast <> 0 And CountHeight <> 0 Then
                If CountHeightLast / CountHeight < 0.35 Then
                Do Until Sha.HPageBreaks.Count = PageCountLast
                    Sha.Columns("C:C").ColumnWidth = Sha.Columns("C:C").ColumnWidth + 0.5
                Loop
                End If
            End If
            
Err:
            If VBA.Err.Number <> 0 Then
                MsgBox "调整过程中遭遇错误，对" & Sha.Name & "表的调整可能是失败的！系统对其进行跳过处理，请您稍后手工对其调整。", , "【系统提示】"
                VBA.Err.Number = 0
            End If
    
        End If
    
    
    Next
Else
    MsgBox "未检测抽凭结果", , "【系统提示】"
    Exit Sub
End If

Application.ScreenUpdating = True
Application.Calculation = xlCalculationAutomatic
MsgBox "完成排版，若中途出现提示，可能需要自行观察手工调整！", , "【系统提示】"

End Sub

'////关于监视特定文件夹并对特定文件进行自动化监视并改名的实现
Sub SampleChangeNameKeepWatch()
    If ThisWorkbook.Sheets("抽查汇总").Range("K17").Value = True Then
    Call samplekeepwatch
    End If
End Sub

Sub samplekeepwatch()
Dim NewTime As Date
NewTime = Now + TimeValue("00:00:02")
'Sheets("抽查汇总").Range("K21").Value = Sheets("抽查汇总").Range("K21").Value + 1
Call AutoChangeName
If ThisWorkbook.Sheets("抽查汇总").Range("K17").Value = True Then
Application.OnTime NewTime, "samplekeepwatch"
End If

End Sub

Sub AutoChangeName()
Dim FolderName
Dim FileName
Dim Fpath
Dim rng As Range

    On Error Resume Next

    FolderName = ThisWorkbook.Sheets("抽查汇总").Range("L14").Value & "\"
    FileName = Dir(FolderName)
    While FileName <> ""
        Fpath = ThisWorkbook.Sheets("抽查汇总").Range("L14").Value & "\" & FileName
        If Mid(FileName, 1, Len(ThisWorkbook.Sheets("抽查汇总").Range("L15").Value)) = ThisWorkbook.Sheets("抽查汇总").Range("L15").Value And FileLen(Fpath) > 0 Then
            
            For Each rng In Sheets("抽查汇总").Range("G3:G" & CountRows("抽查汇总", "B"))
                If rng.Value = "" Then
                    Set rng = rng
                    Exit For
                End If
            Next
            
            If Not rng Is Nothing Then
            
            Name Fpath As ThisWorkbook.Sheets("抽查汇总").Range("L14").Value & "\" & rng.Offset(0, 1).Value & ".pdf"
            
            If Err.Number = 75 Then
                On Error GoTo 0
            ElseIf Err.Number = 0 Then
                rng.Value = "完成!"
            ElseIf Err.Number <> 0 Then
                MsgBox "发生错误：" & Err.Number & Err.Description, , "【异常提示】"
                ThisWorkbook.Sheets("抽查汇总").Range("K17").Value = False
            End If
            Exit Sub
            
            End If
        End If
        FileName = Dir
    Wend
End Sub '================================================================


Sub ImportPath()
    Dim Targetpath As String
    
    ' 打开文件夹选择对话框
    With Application.FileDialog(msoFileDialogFolderPicker)
        .Title = "请选择一个文件夹"
        .Show
        If .SelectedItems.Count > 0 Then
            Targetpath = .SelectedItems(1)
            
            ' 将路径写入指定单元格
            Sheets("抽查汇总").Range("L14").Value = Targetpath
        Else
            MsgBox "没有选择文件夹。", vbExclamation
        End If
    End With
End Sub


Sub RenewSampleName()
    Dim RowName As Long
    Dim rng As Range
    Dim InvalidChars As String
    Dim FileName As String
    Dim i As Integer
    
    RowName = CountRows("抽查汇总", "B")
    
    If RowName = 2 Then
        MsgBox "统计B列未发现有数据！", , "【系统】"
        Exit Sub
    End If
    
    ' 定义无效字符，使用 Chr(34) 表示双引号 "
    InvalidChars = "/\:*?" & Chr(34) & "<>|"
    
    ' 遍历H列
    For Each rng In Sheets("抽查汇总").Range("H3:H" & RowName)
        ' 生成文件名
        FileName = rng.Offset(0, -2).Value & "-" & Month(rng.Offset(0, -6)) & "月-" & rng.Offset(0, -5).Value & "·" & rng.Offset(0, -4).Value
        
        ' 替换无效字符
        For i = 1 To Len(InvalidChars)
            FileName = Replace(FileName, Mid(InvalidChars, i, 1), "")
        Next i
        
        ' 设置H列的值
        rng.Value = FileName
    Next
    
    If CountRows("抽查汇总", "H") > 2 Then
        MsgBox "对H列的命名重置完毕！", , "【系统】"
    End If
End Sub

