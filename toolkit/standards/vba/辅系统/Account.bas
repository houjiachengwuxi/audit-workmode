Attribute VB_Name = "Account"
Option Explicit
Option Base 1

Sub AccountLoading()
WinModel = "科目导入" '通过全局变量来记录按钮。
WindowOfLoading.Show
End Sub



Sub AccountHanding()
    Dim MarkRng As Range '用于记录目标单元格
    Dim AcType As String '用于记录科目余额表类型
    Dim Arr1, Arr2, arr3, arr4, Arr5 '替换数组
    Dim ArrTitle '用于判断标题行所在
    Dim ArrAssist '用于判断核算项目列的存在
    Dim NumX As Long '用于循环辅助
    Dim NumS As Long '用于循环辅助
    Dim NumH As Long '用于循环辅助
    Dim NumP As Long
    Dim NumT As Long
    Dim NumHS As Long '辅助核算项目专用
    Dim MarkCols(1 To 9) As Long '关键列
    Dim NoDir(1 To 2) As Long '只有期初期末余额列情况
    Dim Col_NoDir As Integer
    Dim Row_Nodir As Long
    Dim Rng_Nodir As Range
    Dim BdCols(1 To 9) As Long
    Dim ZeroRng
    Dim BdRng '用于补丁
    Dim TitleRow As Integer '解决定位标题行的初始化
    Dim ColumnAssist As Integer
    Dim lastRow As Integer
    Dim rng As Range
    Dim DeleteCols() As Integer '解决带方向且有原币列的情况
    Dim DeleteColsTF As Boolean '解决带方向但无原币列时的判定
    Dim Tx As Integer
    Dim OneLevel As Integer
    Dim Rng_One As Range
    Dim Rng_OneKM As Range
    Dim Column_Name As String
    Dim hasBlankCells As Boolean
        hasBlankCells = False
        
    Application.ScreenUpdating = False
    
    If CountRows("月转年表", "A") <> 1 Then
        Sheets("月转年表").Range("A2:I" & CountRows("月转年表", "A")).Clear
        Sheets("月转年表").Range("J2:J" & CountRows("月转年表", "A")).ClearContents
    End If
    If CountRows("月转年表", "K") <> 1 Then 'KL列独立计算
        Sheets("月转年表").Range("K2:L" & CountRows("月转年表", "K")).Clear
    End If
    If Sheets("KM过渡表").AutoFilterMode = True Then
        Sheets("KM过渡表").AutoFilterMode = False
    End If
    If CountRows("KM过渡表", "A") <> 1 Then
        Sheets("KM过渡表").Range("A2:J" & CountRows("KM过渡表", "A")).Clear
    End If
    Sheets("KM过渡表").Range("F:I").ShrinkToFit = True
    Sheets("KM过渡表").Range("F:I").NumberFormat = "#,##0.00"
    
    Application.ScreenUpdating = True
    
    
    
    
    
    '1判断是年度型还是分期型，分期型是1-12月还是新公司没有1月数据的
    Sheets("科目余额表").Cells.Replace What:=" ", Replacement:="", LookAt:=xlPart '清除所有半角的空格
    Sheets("科目余额表").Cells.Replace What:="　", Replacement:="", LookAt:=xlPart '清除所有圆角的空格
    
    '初判标题所在行次
    ArrTitle = Array("科目*码", "科目*名*", "*期初*", "*借方*", "*贷方*", "*累计*", "*期末*")
    For NumX = 1 To 10 '若10行内未能定位标题行，本身也是异常
        If NumP / UBound(ArrTitle) > 0.5 Then Exit For
        NumS = Sheets("科目余额表").Cells(NumX, Sheets("科目余额表").Columns.Count).End(xlToLeft).Column
        NumP = 0
        For Each MarkRng In Sheets("科目余额表").Range(Sheets("科目余额表").Cells(NumX, 1), Sheets("科目余额表").Cells(NumX, NumS))
            If NumP / UBound(ArrTitle) > 0.5 Then Exit For
            For NumH = 1 To UBound(ArrTitle)
                If MarkRng.Value Like ArrTitle(NumH) Then
                    NumP = NumP + 1
                    If NumP / UBound(ArrTitle) > 0.5 Then
                        TitleRow = MarkRng.Row
                        If TitleRow >= 2 Then Sheets("科目余额表").Rows("1:" & TitleRow - 1).Delete
                        Exit For
                    End If
                    Exit For
                End If
            Next NumH
        Next
    Next NumX
    
    '判断是否有标题分层的状态 符合条件情况，A2单元格为空
    If Sheets("科目余额表").Range("A1").Value Like "科目*码" And (Sheets("科目余额表").Range("A2") = "" Or Sheets("科目余额表").Range("A1").Value = Sheets("科目余额表").Range("A2").Value) Then
        For Each MarkRng In Sheets("科目余额表").Range("A2:" & NumToABC(Sheets("科目余额表").UsedRange.Columns.Count) & "2")
            'For Each MarkRng In Sheets("科目余额表").Range("A2:J2")
            If MarkRng.Offset(-1, 0).Value Like "*科目*" Then
                MarkRng = MarkRng.Offset(-1, 0).Value
            ElseIf MarkRng.Offset(-1, 0) = "" Then
                MarkRng = MarkRng.Offset(-1, -1).Value & MarkRng.Value
            Else
                MarkRng = MarkRng.Offset(-1, 0).Value & MarkRng.Value
            End If
        Next
        Sheets("科目余额表").Rows(1).Delete
    End If
    
    
    '======================================================
    Arr1 = Array("科目编码", "期初借方余额", "期初余额(借方)", "期初余额(贷方)", "期初贷方余额", "本期借方发生额", "本期贷方发生额", "本年借方累计", "本年贷方累计", _
        "期末借方余额", "期末贷方余额", "本期发生借方", "本期发生贷方", "本期发生额(借方)", "本期发生额(贷方)", "本年累计发生额(借方)", "本年累计发生额(贷方)", "期末余额(借方)", _
        "期末余额(贷方)", "期初余额借方", "期初余额贷方", "本年累计借方", "本年累计贷方", "期末余额借方", "期末余额贷方", "累计发生借方", "累计发生贷方", "本年累计发生额借方", _
        "本年累计发生额贷方", "期初余额(借)", "期初余额(贷)", "累计发生额(借)", "累计发生额(贷)", "期末余额(借)", "期末余额(贷)", "年初借方", "年初贷方", "累计借方", "累计贷方", _
        "(期初余额)借方", "(期初余额)贷方", "(本年累计)借方", "(本年累计)贷方", "(期末余额)借方", "(期末余额)贷方", "借方发生额", "贷方发生额", "本期累计借方", "本期累计贷方", "累计借方发生", "累计贷方发生", _
        "年初余额借方", "年初余额贷方")
    
    Arr2 = Array("科目代码", "期初借方", "期初借方", "期初贷方", "期初贷方", "借方发生", "贷方发生", "借方累计", "贷方累计", _
        "期末借方", "期末贷方", "借方发生", "贷方发生", "借方发生", "贷方发生", "借方累计", "贷方累计", "期末借方", _
        "期末贷方", "期初借方", "期初贷方", "借方累计", "贷方累计", "期末借方", "期末贷方", "借方累计", "贷方累计", "借方累计", _
        "贷方累计", "期初借方", "期初贷方", "借方累计", "贷方累计", "期末借方", "期末贷方", "期初借方", "期初贷方", "借方累计", "贷方累计", _
        "期初借方", "期初贷方", "借方累计", "贷方累计", "期末借方", "期末贷方", "借方发生", "贷方发生", "借方累计", "贷方累计", "借方累计", "贷方累计", _
        "期初借方", "期初贷方")
        
    For NumX = 1 To UBound(Arr1)   '替换为标准关键词
        Set MarkRng = Sheets("科目余额表").UsedRange.Find(Arr1(NumX), LookAt:=xlWhole)
        If Not MarkRng Is Nothing Then
            Sheets("科目余额表").Cells(MarkRng.Row, MarkRng.Column) = Arr2(NumX)
        End If
    Next
    
    '=====================================2024-02-28样式补丁，具有且只有两个方向的标题的情况进行替换=============================
    Dim CountPoint As Integer
    For Each MarkRng In Sheets("科目余额表").Range(Sheets("科目余额表").Cells(1, 1), Sheets("科目余额表").Cells(1, Sheets("科目余额表").Columns.Count))
        If MarkRng.Value = "方向" Then
            CountPoint = CountPoint + 1
        End If
        If MarkRng.Value = "原币" Or MarkRng.Offset(1, 0).Value = "原币" Then '2024-04-02补丁，有原币列影响导致对有方向的取值时会取到原币列数据问题
            Tx = Tx + 1
            ReDim Preserve DeleteCols(1 To Tx)
            DeleteCols(UBound(DeleteCols)) = MarkRng.Column
            DeleteColsTF = True
        End If
    Next
    If CountPoint = 2 Then
        Set MarkRng = Sheets("科目余额表").Rows(1).Find("方向", LookAt:=xlWhole)
        MarkRng.Value = "期初方向"
        Set MarkRng = Sheets("科目余额表").Rows(1).Find("方向", LookAt:=xlWhole)
        MarkRng.Value = "期末方向"
        CountPoint = 0
        
        '2024-04-02补丁，有原币列影响导致对有方向的取值时会取到原币列数据问题
        If DeleteColsTF = True Then
            If Tx >= 2 Then
                If UBound(DeleteCols) >= 2 Then
                    For Tx = UBound(DeleteCols) To 1 Step -1
                        Sheets("科目余额表").Columns(DeleteCols(Tx)).Delete
                    Next Tx
                End If
            End If
        End If
    End If
    
    
    '======================================2016-1-26样式补丁1，对于期初及期末有方向及金额但未分列导致无法定位的======
    arr4 = Array("期初方向", "期初*额", "期末方向", "期末*额")
    For NumX = 1 To UBound(arr4)
        Set MarkRng = Sheets("科目余额表").UsedRange.Find(arr4(NumX), LookAt:=xlWhole)
        If Not MarkRng Is Nothing Then
            BdCols(NumX) = MarkRng.Column
        End If
    Next NumX
    
    If BdCols(1) > 0 And BdCols(2) > 0 And BdCols(3) > 0 And BdCols(4) > 0 Then
        Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count + 1) & "1") = "期初借方"
        Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count + 1) & "1") = "期初贷方"
        Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count + 1) & "1") = "期末借方"
        Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count + 1) & "1") = "期末贷方"
        
        For Each BdRng In Sheets("科目余额表").Range(NumToABC(BdCols(1)) & "2:" & NumToABC(BdCols(1)) & CountRows("科目余额表", NumToABC(BdCols(1))))  '期初处理
            Select Case BdRng.Value
                Case Is = "借"
                    Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count - 3) & BdRng.Row) = Sheets("科目余额表").Range(NumToABC(BdCols(2)) & BdRng.Row)
                Case Is = "贷"
                    Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count - 2) & BdRng.Row) = Sheets("科目余额表").Range(NumToABC(BdCols(2)) & BdRng.Row)
            End Select
        Next
        
        For Each BdRng In Sheets("科目余额表").Range(NumToABC(BdCols(3)) & "2:" & NumToABC(BdCols(3)) & CountRows("科目余额表", NumToABC(BdCols(3))))  '期末处理
            Select Case BdRng.Value
                Case Is = "借"
                    Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count - 1) & BdRng.Row) = Sheets("科目余额表").Range(NumToABC(BdCols(4)) & BdRng.Row)
                Case Is = "贷"
                    Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count - 0) & BdRng.Row) = Sheets("科目余额表").Range(NumToABC(BdCols(4)) & BdRng.Row)
            End Select
        Next
        
    End If
    
    '======================================以上======================================================================
    
REMARK:
    arr3 = Array("期间", "科目代码", "科目名称", "期初借方", "期初贷方", "借方累计", "贷方累计", "期末借方", "期末贷方") ' 记录关键列
    For NumX = 1 To UBound(arr3)
        Set MarkRng = Sheets("科目余额表").UsedRange.Find(arr3(NumX), LookAt:=xlWhole)
        If Not MarkRng Is Nothing Then
            MarkCols(NumX) = MarkRng.Column
            
            
            '20240806针对一级科目的代码位数进行判断
            If MarkRng.Value = "科目名称" And MarkCols(2) > 0 Then
                For Each Rng_One In MarkRng.Resize(CountRows("科目余额表", NumToABC(MarkCols(3))), 1)
                    For Each Rng_OneKM In Sheets("KM科目表").Range("C2").Resize(CountRows("KM科目表", "C"), 1)
                        If Rng_One.Value = Rng_OneKM.Value Then
                            OneLevel = Len(Sheets("科目余额表").Cells(Rng_One.Row, NumToABC(MarkCols(2))).Value)
                            Exit For
                        End If
                    Next
                    If OneLevel > 0 Then Exit For
                Next
            End If
            
            
        End If
    Next NumX
    
    For NumX = 2 To UBound(arr3) '对关键列进行一次扫描，是否都存在，若不存在则提出警告
        If MarkCols(NumX) = 0 Then
            
            '==========2016.3.2年度型，累计借贷方以本期借贷方样式存在时的解决方案=================
            NumH = 0
            If Sheets("科目余额表").Range("A1") = "会计年度" Or (MarkCols(6) = 0 And MarkCols(7) = 0) And NumH = 0 Then
                Arr1 = Array("本期借方金额", "本期贷方金额", "借方发生", "贷方发生", "本期发生额借方", "本期发生额贷方", "累计借方发生", "累计贷方发生", "本期借方", "本期贷方")
                Arr2 = Array("借方累计", "贷方累计", "借方累计", "贷方累计", "借方累计", "贷方累计", "借方累计", "贷方累计", "借方累计", "贷方累计")
                For NumH = 1 To UBound(Arr1)   '替换为标准关键词
                    Set MarkRng = Sheets("科目余额表").UsedRange.Find(Arr1(NumH), LookAt:=xlWhole)
                    If Not MarkRng Is Nothing Then
                        Sheets("科目余额表").Cells(MarkRng.Row, MarkRng.Column) = Arr2(NumH)
                    End If
                Next
                CountPoint = CountPoint + 1
                If CountPoint > UBound(arr3) Then
                    GoTo RENEXT:
                Else
                    GoTo REMARK:
                End If
            End If
            NumH = 0
            '======================================以上============================================
            
RENEXT:
            MsgBox "未检测到科目余额表中的“" & arr3(NumX) & "”列，可能是未被收录的关键词汇，请检查标题列的内容。" & Chr(10) & "将属于“" & arr3(NumX) & "”列性质的标题名称修改为“" & arr3(NumX) & "”，以便系统能够识别！" & Chr(10) & "若可能，也可以将样本脱敏后发送至协会相关人员用于改进系统！", 48, "【系统提示】"
            
            '=====================20240806补入对无方向只有期初期末列情形的解决方案=========================
            If arr3(NumX) = "期初借方" Or arr3(NumX) = "期初贷方" Or arr3(NumX) = "期末借方" Or arr3(NumX) = "期末贷方" Then
                If MsgBox("检测到“" & arr3(NumX) & "”不存在，请确认一下：" & Chr(10) & "确定导入的科目余额表是以正负值表示借贷方的且也无方向列性质的，选是。" & Chr(10) & "该选择会执行将期初余额及期末余额进行分列填写的操作！请认真阅读提示！", vbYesNo + vbQuestion, "【系统提示】") = vbYes Then
                    Arr5 = Array("期初余额", "期末余额")
                    For NumT = 1 To UBound(Arr5)
                        Set MarkRng = Sheets("科目余额表").UsedRange.Find(Arr5(NumT), LookAt:=xlWhole)
                        If Not MarkRng Is Nothing Then
                            NoDir(NumT) = MarkRng.Column
                            Row_Nodir = MarkRng.Row
                        End If
                    Next NumT
                    If NoDir(1) > 0 And NoDir(2) > 0 Then
                        Col_NoDir = Sheets("科目余额表").UsedRange.Columns.Count + 1
                        Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count + 1) & "1") = "期初借方"
                        Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count + 1) & "1") = "期初贷方"
                        Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count + 1) & "1") = "期末借方"
                        Sheets("科目余额表").Range(NumToABC(Sheets("科目余额表").UsedRange.Columns.Count + 1) & "1") = "期末贷方"
                        For Each Rng_Nodir In Sheets("科目余额表").Range(Sheets("科目余额表").Cells(2, NoDir(1)), Sheets("科目余额表").Cells(CountRows("科目余额表", NumToABC(NoDir(1))), NoDir(1)))
                            If Rng_Nodir > 0 Then
                                Sheets("科目余额表").Cells(Rng_Nodir.Row, Col_NoDir).Value = Rng_Nodir.Value
                            ElseIf Rng_Nodir < 0 Then
                                Sheets("科目余额表").Cells(Rng_Nodir.Row, Col_NoDir + 1).Value = Abs(Rng_Nodir.Value)
                            End If
                        Next
                        For Each Rng_Nodir In Sheets("科目余额表").Range(Sheets("科目余额表").Cells(2, NoDir(2)), Sheets("科目余额表").Cells(CountRows("科目余额表", NumToABC(NoDir(2))), NoDir(2)))
                            If Rng_Nodir > 0 Then
                                Sheets("科目余额表").Cells(Rng_Nodir.Row, Col_NoDir + 2).Value = Rng_Nodir.Value
                            ElseIf Rng_Nodir < 0 Then
                                Sheets("科目余额表").Cells(Rng_Nodir.Row, Col_NoDir + 3).Value = Abs(Rng_Nodir.Value)
                            End If
                        Next
                        MsgBox "已针对仅有期初余额及期末余额，无注明方向的特种科目余额表数据进行拆分，请重新执行检测处理！", , "【系统提示】"
                    ElseIf NoDir(1) = 0 Then
                        MsgBox "未检测到科目余额表中的“期初余额”列，可能是未被收录的关键词汇，请检查标题列的内容。" & Chr(10) & "将属于“期初余额”列性质的标题名称修改为“期初余额”，以便系统能够识别！" & Chr(10) & "若可能，也可以将样本脱敏后发送至协会相关人员用于改进系统！", 48, "【系统提示】"
                    ElseIf NoDir(2) = 0 Then
                        MsgBox "未检测到科目余额表中的“期末余额”列，可能是未被收录的关键词汇，请检查标题列的内容。" & Chr(10) & "将属于“期末余额”列性质的标题名称修改为“期末余额”，以便系统能够识别！" & Chr(10) & "若可能，也可以将样本脱敏后发送至协会相关人员用于改进系统！", 48, "【系统提示】"
                    End If
                    
                End If
            End If
            '=====================以上===========================================================================
            
            Sheets("科目余额表").Activate
            Sheets("科目余额表").Range("1:1").Select
            Sheets("科目余额表").Range("1:1").Interior.Color = RGB(255, 255, 0)
            Exit Sub
        End If
    Next NumX
    
    
    If MarkCols(1) > 0 Then
        '那就是有期间的，要增加判断是不是1-12月，还是没有1月
        
        Set MarkRng = Sheets("科目余额表").Columns(MarkCols(1)).Find("12", LookAt:=xlWhole)
        If Not MarkRng Is Nothing Then
            Set MarkRng = Sheets("科目余额表").Columns(MarkCols(1)).Find("1", LookAt:=xlWhole)
            If Not MarkRng Is Nothing Then
                AcType = "标准分期型"
            Else
                AcType = "新设分期型"
            End If
        Else
            MsgBox "检测到该科目余额表是按期间列示，但未找到12月数据，请确认！目前仅支持完整会计期间的数据加工！", 48, "【系统提示】"
            Exit Sub
        End If
    Else
        '那就是没期间的
        AcType = "标准年度型"
    End If
    
    '2删除一些影响数据的行，如合计行 ‘代码冗长，待优化’
    
    
    For NumX = 2 To 3
        If Application.WorksheetFunction.CountIf(Sheets("科目余额表").Columns(MarkCols(NumX)), "*小计*") > 0 Or Application.WorksheetFunction.CountIf(Sheets("科目余额表").Columns(MarkCols(NumX)), "*合计*") > 0 Or Application.WorksheetFunction.CountIf(Sheets("科目余额表").Columns(MarkCols(NumX)), "*总计*") > 0 Then
            For NumS = 1 To Application.WorksheetFunction.CountIf(Sheets("科目余额表").Columns(MarkCols(NumX)), "*小计*")
                Sheets("科目余额表").Columns(MarkCols(NumX)).Find("*小计*", LookAt:=xlPart).EntireRow.Delete
            Next NumS
            For NumS = 1 To Application.WorksheetFunction.CountIf(Sheets("科目余额表").Columns(MarkCols(NumX)), "*合计*")
                Sheets("科目余额表").Columns(MarkCols(NumX)).Find("*合计*", LookAt:=xlPart).EntireRow.Delete
            Next NumS
            For NumS = 1 To Application.WorksheetFunction.CountIf(Sheets("科目余额表").Columns(MarkCols(NumX)), "*总计*")
                Sheets("科目余额表").Columns(MarkCols(NumX)).Find("*总计*", LookAt:=xlPart).EntireRow.Delete
            Next NumS
            For NumS = 1 To CountRows("科目余额表", NumToABC(MarkCols(NumX)))  '有空置的也删除清理，不然会影响下面的加工2020.5.16补丁
                If Len(Sheets("科目余额表").Range(NumToABC(MarkCols(NumX)) & NumS)) = 0 Then
                    Sheets("科目余额表").Range(NumToABC(MarkCols(NumX)) & NumS).EntireRow.Delete
                End If
            Next NumS
        End If
        
        
        '3在4运行前，存在一些导出的科目代码是带有维度信息，但代码单元格为空的——2023-9-21（此前代码是有第3步的？为何后来删除了？）
        '2024-8-14，改为HumHS,避免和其他在用参数冲突
        ArrAssist = Array("*核算*名*", "*核算*项*")
        NumHS = Sheets("科目余额表").Cells(1, Sheets("科目余额表").Columns.Count).End(xlToLeft).Column
        For Each MarkRng In Sheets("科目余额表").Range(Sheets("科目余额表").Cells(1, 1), Sheets("科目余额表").Cells(1, NumHS))
            
            For NumH = 1 To UBound(ArrAssist)
                If MarkRng.Value Like ArrAssist(NumH) Then
                    ColumnAssist = MarkRng.Column
                    Exit For
                End If
            Next
            If ColumnAssist > 0 Then Exit For
        Next
        
        lastRow = Sheets("科目余额表").Cells(Sheets("科目余额表").Rows.Count, MarkCols(2)).End(xlUp).Row
        Set MarkRng = Sheets("科目余额表").Range(Sheets("科目余额表").Cells(1, MarkCols(2)), Sheets("科目余额表").Cells(lastRow, MarkCols(2)))
        
        For Each rng In MarkRng
            If Len(Trim(rng.Value)) = 0 Then
                hasBlankCells = True
                rng.Value = rng.Offset(-1, 0).Value
                If Sheets("科目余额表").Cells(rng.Row, MarkCols(3)).Value = "" Then
                    Sheets("科目余额表").Cells(rng.Row, MarkCols(3)).Value = Sheets("科目余额表").Cells(rng.Row, ColumnAssist).Value
                End If
            End If
        Next rng
        
        '20240806由=0改成小于等于2，常规也不会超过3位代码；
        '2024-8-14后置到检测核算项目之后（原在前面）
        
        Column_Name = NumToABC(MarkCols(2)) '20240918减少重复调用，针对代码进行删除，此处NumX调整为值2；
        For NumS = 1 To CountRows("科目余额表", Column_Name) '有空置的也删除清理，不然会影响下面的加工2020.5.16补丁
            If Len(Sheets("科目余额表").Range(Column_Name & NumS)) <= OneLevel - 1 Then
                Sheets("科目余额表").Range(Column_Name & NumS).EntireRow.Delete
            End If
        Next NumS
        
    Next NumX
    
    
    
    
    '4对一些软件导出的科目代码，存在1一级科目与二级、三级相同的，进行加工处理
    If AcType = "标准年度型" Then  '经验看来，似乎只有该类型会存在来往账科目科目代码重复的情况
        
        ' 数组方式处理重复值
        Arr1 = Sheets("科目余额表").Range(Sheets("科目余额表").Cells(2, MarkCols(2)), Sheets("科目余额表").Cells(lastRow, MarkCols(2))).Value ' 将目标列的值读入Arr1数组
        
        ' 初始化辅助数组，用于记录后缀编号
        Dim SuffixArr() As String
        ReDim SuffixArr(1 To UBound(Arr1, 1)) ' 与Arr1保持相同大小
        
        ' 使用字典来查找并处理重复
        Dim dict As Object
        Set dict = CreateObject("Scripting.Dictionary")
        
        For NumX = 1 To UBound(Arr1, 1)
            If Not IsEmpty(Arr1(NumX, 1)) Then
                ' 判断是否已有该值
                If dict.exists(Arr1(NumX, 1)) Then
                    ' 如果已有该值，增加后缀并从.0001开始
                    dict(Arr1(NumX, 1)) = dict(Arr1(NumX, 1)) + 1
                    SuffixArr(NumX) = Arr1(NumX, 1) & "." & Format(dict(Arr1(NumX, 1)), "0000")
                Else
                    ' 如果没有，保留原值并在字典中记录出现次数
                    dict.Add Arr1(NumX, 1), 0
                    SuffixArr(NumX) = Arr1(NumX, 1) ' 不重复的值不加后缀
                End If
            End If
        Next NumX
        
        ' 将处理后的数据写回表格
        For NumX = 1 To UBound(SuffixArr)
            Sheets("科目余额表").Cells(NumX + 1, MarkCols(2)).Value = SuffixArr(NumX)
        Next NumX
        
        
    End If
    
    '5将数据转至月转年表，关键在于，表格类型，按类型处理
    
    Sheets("月转年表").Columns(1).NumberFormatLocal = "@" '确保代码列的格式为文本
    Sheets("月转年表").Columns("D:I").NumberFormatLocal = "_ * #,##0.00_ ;_ * -#,##0.00_ ;_ * ""-""??_ ;_ @_ "
    Select Case AcType
        Case Is = "标准年度型"
            Arr1 = Array(0, 1, 2, 4, 5, 6, 7, 8, 9) '由于原过渡表链接月转年表的公式，暂不修改公式，考虑到特殊情况下，无法自动化加工，此处也不修改为更自动化的模式。
            For NumX = 2 To 9
                Sheets("月转年表").Range(Sheets("月转年表").Cells(2, Arr1(NumX)), Sheets("月转年表").Cells(CountRows("科目余额表", NumToABC(MarkCols(NumX))), Arr1(NumX))) = Sheets("科目余额表").Range(Sheets("科目余额表").Cells(2, MarkCols(NumX)), Sheets("科目余额表").Cells(CountRows("科目余额表", NumToABC(MarkCols(NumX))), MarkCols(NumX))).Value
            Next NumX
            '——————————————————————————————————————————————
        Case Is = "标准分期型" '先接12月的（不含期初数），再接1月的（不含累计和期末数）
            Arr1 = Array(1, 2, 6, 7, 8, 9) '月转年表的逻辑顺序
            Arr2 = Array(2, 3, 6, 7, 8, 9) '代码记录的逻辑顺序
            Set MarkRng = Sheets("科目余额表").Columns(MarkCols(1)).Find("12", LookAt:=xlWhole)
            For NumX = 1 To UBound(Arr2)
                '20240321老代码对分期且数值列留空时，countrows段设置不合理，在计算范围时会有差异，导致月转年取数出错，统一为让其取期间列作为数据范围的判定；Numx改1
                Sheets("月转年表").Range(Sheets("月转年表").Cells(2, Arr1(NumX)), Sheets("月转年表").Cells(CountRows("科目余额表", NumToABC(MarkCols(1))) + 2 - MarkRng.Row, Arr1(NumX))) = Sheets("科目余额表").Range(Sheets("科目余额表").Cells(MarkRng.Row, MarkCols(Arr2(NumX))), Sheets("科目余额表").Cells(CountRows("科目余额表", NumToABC(MarkCols(1))), MarkCols(Arr2(NumX)))).Value
            Next NumX
            
            NumS = CountRows("月转年表", "A") + 1 '记录12月已录入数据的常量，以便1月接着
            Arr1 = Array(1, 2, 4, 5) '月转年表的逻辑顺序
            Arr2 = Array(2, 3, 4, 5) '代码记录的逻辑顺序
            Set MarkRng = Sheets("科目余额表").Columns(MarkCols(1)).Find("1", LookAt:=xlWhole, SearchDirection:=xlPrevious)
            For NumX = 1 To UBound(Arr2)
                Sheets("月转年表").Range(Sheets("月转年表").Cells(NumS, Arr1(NumX)), Sheets("月转年表").Cells(MarkRng.Row + NumS - 2, Arr1(NumX))) = Sheets("科目余额表").Range(Sheets("科目余额表").Cells(2, MarkCols(Arr2(NumX))), Sheets("科目余额表").Cells(MarkRng.Row, MarkCols(Arr2(NumX)))).Value
            Next NumX
            '——————————————————————————————————————————————
        Case Is = "新设分期型"
            Arr1 = Array(1, 2, 6, 7, 8, 9) '月转年表的逻辑顺序
            Arr2 = Array(2, 3, 6, 7, 8, 9) '代码记录的逻辑顺序
            Set MarkRng = Sheets("科目余额表").Columns(MarkCols(1)).Find("12", LookAt:=xlWhole)
            For NumX = 1 To UBound(Arr2)
                Sheets("月转年表").Range(Sheets("月转年表").Cells(2, Arr1(NumX)), Sheets("月转年表").Cells(CountRows("科目余额表", NumToABC(MarkCols(NumX))) - MarkRng.Row, Arr1(NumX))) = Sheets("科目余额表").Range(Sheets("科目余额表").Cells(MarkRng.Row, MarkCols(Arr2(NumX))), Sheets("科目余额表").Cells(CountRows("科目余额表", NumToABC(MarkCols(Arr2(NumX)))), MarkCols(Arr2(NumX)))).Value
            Next NumX
    End Select
    
    '6对一级科目存在非中文字符的进行剔除
    
    For Each MarkRng In Sheets("月转年表").Range("B2:B" & CountRows("月转年表", "B"))
        If Len(MarkRng.Offset(0, -1)) < 5 Then
            MarkRng = DeleteSpecial(MarkRng)
        End If
    Next
    
    
    '7提示是否删除全为0的科目
    Select Case MsgBox("系统将默认不保留全为0值的科目，确定吗？" & Chr(10) & "【是】删除所有0值科目！" & Chr(10) & "【否】保留！", vbQuestion + vbYesNo, "【系统询问】")
        Case Is = vbYes
            Sheets("月转年表").Range("J2").Formula = "=IF(COUNTIF(D2:I2,0)+COUNTIF(D2:I2," & Chr(34) & Chr(34) & ")=6, 0, 1)"
            Sheets("月转年表").Range("J2").AutoFill Destination:=Sheets("月转年表").Range("J2:J" & CountRows("月转年表", "A")), Type:=xlFillDefault
            Sheets("月转年表").Range("J2:J" & CountRows("月转年表", "A")) = Sheets("月转年表").Range("J2:J" & CountRows("月转年表", "A")).Value
            
            Set ZeroRng = Sheets("月转年表").Range("A1048576").EntireRow
            For Each MarkRng In Sheets("月转年表").Range("J2:J" & CountRows("月转年表", "A"))
                If MarkRng.Value = 0 Then
                    Set ZeroRng = Union(ZeroRng, MarkRng.EntireRow)
                End If
            Next
            ZeroRng.Delete
        Case Is = vbNo
            
    End Select
    
    
    
    
    
    '8生成一级科目表
    Sheets("月转年表").Range("K:K").NumberFormatLocal = "@" '确保代码列的格式为文本
    NumS = 1
    arr3 = NotRepeat("月转年表", "A2:A" & CountRows("月转年表", "A"))
    For NumX = 1 To UBound(arr3)
        If Len(WorksheetFunction.Clean(arr3(NumX))) < 5 Then  '天晓得还有肉眼看不到的非打印字符，CLEAN清除吧
            NumS = NumS + 1
            Sheets("月转年表").Range("K" & NumS) = arr3(NumX)
            Sheets("月转年表").Range("L" & NumS) = "=VLOOKUP(K" & NumS & ",A:B,2,0)"
        End If
    Next NumX
    Sheets("月转年表").Range("L2:L" & CountRows("月转年表", "L")) = Sheets("月转年表").Range("L2:L" & CountRows("月转年表", "L")).Value
    '9执行一次查错过渡
    
    Call CheckPlay
End Sub


Sub ClearAccount()
      Application.ScreenUpdating = False
    
    ' 清空“科目余额表”
    Sheets("科目余额表").Cells.Delete
    Sheets("科目余额表").Cells.NumberFormatLocal = "@"
    
    ' 设置“科目余额表”标题行
    With Sheets("科目余额表")
        .Range("A1").Value = "科目代码"
        .Range("B1").Value = "科目名称"
        .Range("C1").Value = "期初借方"
        .Range("D1").Value = "期初贷方"
        .Range("E1").Value = "本期借方"
        .Range("F1").Value = "本期贷方"
        .Range("G1").Value = "期末借方"
        .Range("H1").Value = "期末贷方"
    End With

    ' 清空“月转年表”
    If CountRows("月转年表", "A") <> 1 Then
        Sheets("月转年表").Range("A2:I" & CountRows("月转年表", "A")).Clear
        Sheets("月转年表").Range("J2:J" & CountRows("月转年表", "A")).ClearContents
        If CountRows("月转年表", "K") <> 1 Then
            Sheets("月转年表").Range("K2:L" & CountRows("月转年表", "K")).Clear
        End If
    End If

    ' 清空“KM过渡表”
    If Sheets("KM过渡表").AutoFilterMode = True Then
        Sheets("KM过渡表").AutoFilterMode = False
    End If
    If CountRows("KM过渡表", "C") <> 1 Then
        Sheets("KM过渡表").Range("A2:J" & CountRows("KM过渡表", "C")).Clear
    End If
    Sheets("KM过渡表").Range("F:I").ShrinkToFit = True
    Sheets("KM过渡表").Range("F:I").NumberFormat = "#,##0.00"

    MsgBox "初始化完成！", , "【系统提示】"

    Application.ScreenUpdating = True

End Sub

Sub CheckPlay()
Dim rng As Range
Dim arr

Application.ScreenUpdating = False

    If Sheets("KM过渡表").AutoFilterMode = True Then
        Sheets("KM过渡表").AutoFilterMode = False
    End If


    If CountRows("KM过渡表", "A") <> 1 Then
    Sheets("KM过渡表").Range("A2:J" & CountRows("KM过渡表", "A")).Clear
    End If

If CountRows("月转年表", "A") > 0 Then
Sheets("KM过渡表").Range("A2") = "=IF(LEN(D2)<5,IF(SUMIF(KM科目表!$C:$C,$E:$E,KM科目表!$A:$A)<>0,SUMIF(KM科目表!$C:$C,$E:$E,KM科目表!$A:$A)," & Chr(34) & "添加" & Chr(34) & ")," & Chr(34) & Chr(34) & ")"
Sheets("KM过渡表").Range("B2") = "=IF(A2=" & Chr(34) & Chr(34) & ",B1,VLOOKUP($A:$A,KM科目表!$A:C,2,FALSE))"
Sheets("KM过渡表").Range("C2") = "=IF(A2=" & Chr(34) & Chr(34) & ",C1,A2)"
'Sheets("KM过渡表").Range("D2") = "=月转年表!A2"
Sheets("KM过渡表").Range("E2") = "=VLOOKUP(D2,月转年表!A:B,2,0)"
Sheets("KM过渡表").Range("F2") = "=round(IF(B2=" & Chr(34) & "D" & Chr(34) & ",SUMIF(月转年表!$A:$A,$D:$D,月转年表!$D:$D)-SUMIF(月转年表!$A:$A,$D:$D,月转年表!$E:$E),IF(B2=" & Chr(34) & "C" & Chr(34) & ",(SUMIF(月转年表!$A:$A,$D:$D,月转年表!$E:$E)-SUMIF(月转年表!$A:$A,$D:$D,月转年表!$D:$D)))),2)"
Sheets("KM过渡表").Range("G2") = "=round(月转年表!F2,2)"
Sheets("KM过渡表").Range("H2") = "=round(月转年表!G2,2)"
Sheets("KM过渡表").Range("I2") = "=round(IF(B2=" & Chr(34) & "D" & Chr(34) & ",F2+G2-H2,IF(B2=" & Chr(34) & "C" & Chr(34) & ",F2-G2+H2,0)),2)"
Sheets("KM过渡表").Range("J2") = "=IF(LEN(D2)<LEN(D3)," & Chr(34) & "*" & Chr(34) & "," & Chr(34) & Chr(34) & ")"

arr = NotRepeat("月转年表", "A2:A" & CountRows("月转年表", "A"))
Sheets("KM过渡表").Range("D:D").NumberFormatLocal = "@" '防止过数因为小数型编码，变成小数型数值。
Sheets("KM过渡表").Range("D2:D" & (UBound(arr) + 1)) = WorksheetFunction.Transpose(arr)
Sheets("KM过渡表").Columns("D:D").TextToColumns Destination:=Range("D1"), DataType:=xlDelimited, FieldInfo:=Array(1, 2)
Sheets("月转年表").Columns("A:A").TextToColumns Destination:=Range("A1"), DataType:=xlDelimited, FieldInfo:=Array(1, 2)


Sheets("KM过渡表").Range("A2:C2").AutoFill Destination:=Sheets("KM过渡表").Range("A2:C" & (UBound(arr) + 1)), Type:=xlFillDefault
Sheets("KM过渡表").Range("E2:J2").AutoFill Destination:=Sheets("KM过渡表").Range("E2:J" & (UBound(arr) + 1)), Type:=xlFillDefault
End If


'======================================对1月存在但12月不存在的情况，造成的代码不连续给予排序==============================================
    ActiveWorkbook.Worksheets("KM过渡表").Range("A1:J" & CountRows("KM过渡表", "A")).AutoFilter
    ActiveWorkbook.Worksheets("KM过渡表").AutoFilter.Sort.SortFields.Clear
    ActiveWorkbook.Worksheets("KM过渡表").AutoFilter.Sort.SortFields.Add Key:=Range( _
        "D1:D" & CountRows("KM过渡表", "A")), SortOn:=xlSortOnValues, Order:=xlAscending, DataOption:= _
        xlSortNormal
    With ActiveWorkbook.Worksheets("KM过渡表").AutoFilter.Sort
        .Header = xlYes
        .MatchCase = False
        .Orientation = xlTopToBottom
        .SortMethod = xlPinYin
        .Apply
    End With
    ActiveWorkbook.Worksheets("KM过渡表").Range("A1:J" & CountRows("KM过渡表", "A")).AutoFilter
'================================================================================================================





    With Sheets("KM过渡表").Range("A2:J" & CountRows("KM过渡表", "A")).Interior
        .Pattern = xlNone
        .TintAndShade = 0
        .PatternTintAndShade = 0
    End With

On Error GoTo NOPROBLEM:
Set rng = Sheets("KM过渡表").UsedRange.SpecialCells(xlCellTypeFormulas, 16)
If Not rng Is Nothing Then
With Sheets("KM过渡表").UsedRange.SpecialCells(xlCellTypeFormulas, 16).Interior
        .Pattern = xlSolid
        .PatternColorIndex = xlAutomatic
        .Color = 65535
        .TintAndShade = 0
        .PatternTintAndShade = 0
    End With
Sheets("KM过渡表").Range("E" & rng.Row).Interior.Color = 255
MsgBox "存在乱码，已标注为关键错误并进行异常结果筛选！请在修改后再进行一次数据处理！" & Chr(10) & "修改建议：将标红的科目名称覆盖或插入行增加到“KM科目表”中属性最接近的对象上！" & Chr(10) & "如企业一级命名为“货币现金”,而在KM科目表中未收录该名称，则将KM科目表的“库存现金”或“现金”修改为“货币现金”；又或者增加一行，但注意保持其科目码、性质、底稿索引和同类项一致", 48, "【系统提示】"
Sheets("KM过渡表").Range("A:A").AutoFilter Field:=1, Criteria1:="添加"
Application.ScreenUpdating = True
Exit Sub
End If
NOPROBLEM:
MsgBox "不存在乱码，可以进行定表生成！", , "【系统提示】"
Application.ScreenUpdating = True
End Sub

Sub AccountMaking()
Dim rng As Range
Dim Urng As Range

On Error GoTo HANDING:

   Application.ScreenUpdating = False
If [A2] <> "" Then
Set rng = Sheets("KM过渡表").UsedRange.SpecialCells(xlCellTypeFormulas, 16)
   If Not rng Is Nothing Then
MsgBox "存在乱码，请在月转年表/KM科目表中进行修正！", 48, "【系统提示】"
Else
HANDING:
       Sheets("KM过渡表").Range("A2:J" & CountRows("KM过渡表", "C")) = Sheets("KM过渡表").Range("A2:J" & CountRows("KM过渡表", "C")).Value
       Set Urng = Sheets("KM过渡表").Range("J:J").Find(What:="*", LookAt:=xlWhole).EntireRow
       For Each rng In Sheets("KM过渡表").Range("J2:J" & CountRows("KM过渡表", "C"))
       If rng = "*" Then
       Set Urng = Union(Urng, rng.EntireRow)
       End If
       Next
Urng.Delete
Sheets("KM过渡表").Range("A2:B" & CountRows("KM过渡表", "B")).ClearContents
MsgBox "完成处理！", , "【系统提示】"

'可能因为存在排序问题，导致在主系统分配时，有差错，这里作调整
    ActiveWorkbook.Worksheets("KM过渡表").Range("C1:I" & CountRows("KM过渡表", "C")).AutoFilter
    ActiveWorkbook.Worksheets("KM过渡表").AutoFilter.Sort.SortFields.Clear
    ActiveWorkbook.Worksheets("KM过渡表").AutoFilter.Sort.SortFields.Add Key:=Range( _
        "C1:C" & CountRows("KM过渡表", "C")), SortOn:=xlSortOnValues, Order:=xlAscending, DataOption:= _
        xlSortNormal
    With ActiveWorkbook.Worksheets("KM过渡表").AutoFilter.Sort
        .Header = xlYes
        .MatchCase = False
        .Orientation = xlTopToBottom
        .SortMethod = xlPinYin
        .Apply
    End With
    ActiveWorkbook.Worksheets("KM过渡表").Range("C1:I" & CountRows("KM过渡表", "C")).AutoFilter




End If
End If
    Application.ScreenUpdating = True
End Sub



Sub FirstAccountCopy()
If CountRows("月转年表", "K") > 1 Then '需两者都经过加工才可以读取
Sheets("科目对照").Range("A3:B" & CountRows("月转年表", "K") + 1) = Sheets("月转年表").Range("K2:L" & CountRows("月转年表", "K")).Value
MsgBox "数据传递成功！", , "【系统提示】"
Else
MsgBox "科目余额表未加工！", 48, "【错误提示】"
End If
End Sub


Sub AccountCopy()

Dim ABC As Long  '用于判断工作薄数量
Dim BBC As Long  '用于记录正在打开的底稿数量
Dim Mark As Long '用于记录目标的税审系统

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
        If Workbooks(Mark).Sheets("KM").Visible = True Then
        Workbooks(Mark).Sheets("KM").Range("A2:G" & CountRows("KM过渡表", "C")) = ThisWorkbook.Sheets("KM过渡表").Range("C2:I" & CountRows("KM过渡表", "C")).Value
        MsgBox "数据传递完成！", , "【系统提示】"
        Else
        MsgBox "传递失败 & chr(10) & 您可能未登陆主系统！", , "【系统提示】"
        Exit Sub
        End If
    Else
    MsgBox "数据传递失败！" & Chr(10) & "可能的错误原因：" & Chr(10) & "1.未打开“企业所得税汇算清缴鉴证操作系统·主系统”文件（请文件名确认有双引号中的名称）；" & Chr(10) & "2.您的EXCEL文件之间是以单独进程运行的（请使用文件导入或手工粘贴！）", 48, "【系统提示】"
    Sheets("KM过渡表").Range("C2:I" & CountRows("KM过渡表", "C")).Copy
    MsgBox "传递失败" & Chr(10) & "已为您进行一次数据复制，您可以选择手工粘贴数据至主系统！", , "【系统提示】"
    Exit Sub
    End If



Case Is = vbNo
Sheets("KM过渡表").Range("C2:I" & CountRows("KM过渡表", "C")).Copy
MsgBox "数据复制完成，可使用粘贴！", , "【系统提示】"
End Select
End Sub




