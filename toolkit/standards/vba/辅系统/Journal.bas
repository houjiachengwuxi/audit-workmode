Attribute VB_Name = "Journal"
Option Explicit
Option Base 1


Sub JournalLoading()
WinModel = "序时导入" '通过全局变量来记录按钮。
WindowOfLoading.Show
End Sub

Sub ClearJournal()
Application.ScreenUpdating = False

Sheets("序时账或凭证账").Cells.Clear
If CountRows("序时账定表", "A") > 1 Then
Sheets("序时账定表").Activate
Call CancelSort
Sheets("序时账定表").Range("A2:G" & CountRows("序时账定表", "A")).ClearContents
Sheets("序时账定表").Range("T:T").ClearContents
Sheets("凭证查看器").Activate
Call CancelSort
Sheets("凭证查看器").Range("A2:G" & CountRows("凭证查看器", "A")).ClearContents
End If
Sheets("序时账定表").Activate
Application.ScreenUpdating = True
MsgBox "初始化完成！", , "【系统提示】"

End Sub

Sub JournalCopy()
If CountRows("序时账定表", "A") > 1 Then  '判断是否已经有数
Sheets("凭证抽查").Range("A3:G" & CountRows("序时账定表", "A") + 1) = Sheets("序时账定表").Range("A2:G" & CountRows("序时账定表", "A")).Value
Sheets("凭证抽查").Columns("D:D").TextToColumns Destination:=Range("D1"), DataType:=xlDelimited, FieldInfo:=Array(1, 2)
MsgBox "数据传递成功，您可以在凭证抽查模块进行下一步处理！", , "【系统提示】"
Else
MsgBox "没发现可传递的数据！", 48, "【错误提示】"
End If
End Sub




' 主程序：双行表头序时账专用处理工具
Sub Journalhanding()

    Dim wsSource As Worksheet, wsTarget As Worksheet, wsViewer As Worksheet
    Dim lastRowSrc As Long, lastRowTgt As Long
    Dim targetYear As Integer
    Dim tCol As Long
    
    ' 列号变量 (不再使用数组，避免越界)
    Dim colDate As Long, colMonth As Long, colDay As Long
    Dim colVoucher As Long, colSummary As Long
    Dim colCode As Long, colName As Long
    Dim colDebit As Long, colCredit As Long
    
    ' 1. 初始化环境
    On Error GoTo ErrorHandler
    Application.ScreenUpdating = False
    Application.Calculation = xlCalculationManual
    Application.DisplayAlerts = False
    
    ' 检查工作表
    If Not CheckSheet("序时账或凭证账") Then GoTo ExitHandler
    If Not CheckSheet("序时账定表") Then GoTo ExitHandler
    If Not CheckSheet("凭证查看器") Then GoTo ExitHandler
    
    Set wsSource = ThisWorkbook.Sheets("序时账或凭证账")
    Set wsTarget = ThisWorkbook.Sheets("序时账定表")
    Set wsViewer = ThisWorkbook.Sheets("凭证查看器")
    
    ' 清空目标表
    wsTarget.Cells.Clear
    wsViewer.Cells.Clear
    
    ' ==========================================
    ' 2. 处理双行表头
    ' ==========================================
    targetYear = Year(Now) - 1 ' 默认去年
    
    ' 简单判断是否为双行格式
    If Not IsEmpty(wsSource.Range("A1")) And InStr(wsSource.Range("A1"), "年") > 0 Then
        If wsSource.Range("F2") = "代码" Then
            ' 开始拆解
            wsSource.Cells.UnMerge
            
            ' 提取年份
            On Error Resume Next
            targetYear = CInt(Left(wsSource.Range("A1"), 4))
            On Error GoTo ErrorHandler
            
            ' 插入新表头行
            wsSource.Rows("3:3").Insert
            wsSource.Range("A3:I3") = Array("月", "日", "凭证号数", "序号", "摘要", "科目代码", "科目名称", "借方金额", "贷方金额")
            
            ' 删除旧表头
            wsSource.Rows("1:2").Delete
        End If
    End If
    
    ' ==========================================
    ' 3. 数据清洗
    ' ==========================================
    wsSource.UsedRange.Replace " ", "", xlPart
    wsSource.UsedRange.Replace "　", "", xlPart
    
    ' ==========================================
    ' 4. 找列 (使用独立变量，绝对安全)
    ' ==========================================
    colDate = GetCol(wsSource, "日期")
    colMonth = GetCol(wsSource, "月")
    colDay = GetCol(wsSource, "日")
    colVoucher = GetCol(wsSource, "凭证号数", "凭证号")
    colSummary = GetCol(wsSource, "摘要")
    colCode = GetCol(wsSource, "科目代码")
    colName = GetCol(wsSource, "科目名称")
    colDebit = GetCol(wsSource, "借方", "借方金额")
    colCredit = GetCol(wsSource, "贷方", "贷方金额")
    
    ' 校验核心列
    If colCode = 0 Or colName = 0 Then
        MsgBox "找不到【科目代码】或【科目名称】，程序终止。", vbCritical
        GoTo ExitHandler
    End If
    
    ' 获取数据行数
    lastRowSrc = wsSource.Cells(wsSource.Rows.Count, colName).End(xlUp).Row
    If lastRowSrc < 2 Then
        MsgBox "没有数据可以处理。", vbExclamation
        GoTo ExitHandler
    End If
    
    ' ==========================================
    ' 5. 日期处理
    ' ==========================================
    If colDate = 0 Then
        If colMonth > 0 And colDay > 0 Then
            ' 合成日期
            colDate = wsSource.UsedRange.Columns.Count + 1
            wsSource.Cells(1, colDate) = "日期"
            
            Dim r As Long
            For r = 2 To lastRowSrc
                If IsNumeric(wsSource.Cells(r, colMonth)) And IsNumeric(wsSource.Cells(r, colDay)) Then
                    wsSource.Cells(r, colDate) = DateSerial(targetYear, wsSource.Cells(r, colMonth), wsSource.Cells(r, colDay))
                End If
            Next r
            
            wsSource.Columns(colDate).NumberFormatLocal = "yyyy/m/d"
        End If
    End If
    
    ' ==========================================
    ' 6. 填充空白 (简单的循环填充)
    ' ==========================================
    ' 填充日期
    If colDate > 0 Then
        For r = 3 To lastRowSrc
            If IsEmpty(wsSource.Cells(r, colDate)) Then
                wsSource.Cells(r, colDate) = wsSource.Cells(r - 1, colDate)
            End If
        Next r
    End If
    
    ' 填充凭证号
    If colVoucher > 0 Then
        For r = 3 To lastRowSrc
            If IsEmpty(wsSource.Cells(r, colVoucher)) Then
                wsSource.Cells(r, colVoucher) = wsSource.Cells(r - 1, colVoucher)
            End If
        Next r
    End If
    
    ' ==========================================
    ' 7. 输出数据 (一列一列复制，绝不越界)
    ' ==========================================
    
    ' 先写表头
    wsTarget.Range("A1:G1") = Array("日期", "凭证号数", "摘要", "科目代码", "科目名称", "借方金额", "贷方金额")
    
    tCol = 1 ' 目标表列计数器
    
    ' A列: 日期
    If colDate > 0 Then
        wsSource.Range(wsSource.Cells(2, colDate), wsSource.Cells(lastRowSrc, colDate)).Copy
        wsTarget.Cells(2, tCol).PasteSpecial xlPasteValues
    End If
    tCol = tCol + 1
    
    ' B列: 凭证号
    If colVoucher > 0 Then
        wsSource.Range(wsSource.Cells(2, colVoucher), wsSource.Cells(lastRowSrc, colVoucher)).Copy
        wsTarget.Cells(2, tCol).PasteSpecial xlPasteValues
    End If
    tCol = tCol + 1
    
    ' C列: 摘要
    If colSummary > 0 Then
        wsSource.Range(wsSource.Cells(2, colSummary), wsSource.Cells(lastRowSrc, colSummary)).Copy
        wsTarget.Cells(2, tCol).PasteSpecial xlPasteValues
    End If
    tCol = tCol + 1
    
    ' D列: 科目代码
    If colCode > 0 Then
        wsSource.Range(wsSource.Cells(2, colCode), wsSource.Cells(lastRowSrc, colCode)).Copy
        wsTarget.Cells(2, tCol).PasteSpecial xlPasteValues
    End If
    tCol = tCol + 1
    
    ' E列: 科目名称
    If colName > 0 Then
        wsSource.Range(wsSource.Cells(2, colName), wsSource.Cells(lastRowSrc, colName)).Copy
        wsTarget.Cells(2, tCol).PasteSpecial xlPasteValues
    End If
    tCol = tCol + 1
    
    ' F列: 借方
    If colDebit > 0 Then
        wsSource.Range(wsSource.Cells(2, colDebit), wsSource.Cells(lastRowSrc, colDebit)).Copy
        wsTarget.Cells(2, tCol).PasteSpecial xlPasteValues
    End If
    tCol = tCol + 1
    
    ' G列: 贷方
    If colCredit > 0 Then
        wsSource.Range(wsSource.Cells(2, colCredit), wsSource.Cells(lastRowSrc, colCredit)).Copy
        wsTarget.Cells(2, tCol).PasteSpecial xlPasteValues
    End If
    
    ' ==========================================
    ' 8. 收尾格式
    ' ==========================================
    lastRowTgt = wsTarget.Cells(wsTarget.Rows.Count, 5).End(xlUp).Row
    
    If lastRowTgt >= 2 Then
        wsTarget.Range("A2:A" & lastRowTgt).NumberFormatLocal = "yyyy/m/d"
        wsTarget.Range("B:B").NumberFormatLocal = "@"
        wsTarget.Range("D:D").NumberFormatLocal = "@"
        wsTarget.Range("F:G").NumberFormatLocal = "_ * #,##0.00_ ;_ * -#,##0.00_ ;_ * ""-""??_ ;_ @_ "
        
        ' 复制到查看器
        wsTarget.Range("A1:G" & lastRowTgt).Copy wsViewer.Range("A1")
    End If
    
    MsgBox "处理完成！", vbInformation

ExitHandler:
    Application.ScreenUpdating = True
    Application.Calculation = xlCalculationAutomatic
    Application.DisplayAlerts = True
    Exit Sub

ErrorHandler:
    MsgBox "发生错误：" & Err.Description & " (行号: " & Erl & ")", vbCritical, "提示"
    Resume ExitHandler
End Sub

' 辅助函数：找列
Function GetCol(ws As Worksheet, ParamArray keys() As Variant) As Long
    Dim rng As Range, k
    For Each k In keys
        Set rng = ws.Rows(1).Find(k, LookIn:=xlValues, LookAt:=xlWhole)
        If rng Is Nothing Then Set rng = ws.Rows(1).Find(k, LookIn:=xlValues, LookAt:=xlPart)
        If Not rng Is Nothing Then
            GetCol = rng.Column
            Exit Function
        End If
    Next
    GetCol = 0
End Function

' 辅助函数：检查表
Function CheckSheet(sName As String) As Boolean
    Dim ws As Worksheet
    On Error Resume Next
    Set ws = ThisWorkbook.Sheets(sName)
    On Error GoTo 0
    If ws Is Nothing Then
        MsgBox "缺少工作表：" & sName, vbCritical
        CheckSheet = False
    Else
        CheckSheet = True
    End If
End Function


    

Sub LookUpTools()

Dim Ccount As Long
Dim rng As Range
Dim Mark As String
Dim CTdaima As Long
Application.ScreenUpdating = False

Dim ws As Worksheet
Set ws = Sheets("凭证查看器")
Dim lastRow As Long

lastRow = CountRows("凭证查看器", "A")

Application.EnableEvents = False

If lastRow > 1 Then
    Mark = InputBox("请输入一个科目代码，系统将为您筛选所有相关完整分录！（较其他功能耗时长）" & Chr(10) & "可使用*作为通配符，查找某类科目凭证，如“1002*”", "【系统提示】")
    If Mark <> "" Then
        If WorksheetFunction.CountIf(ws.Range("D:D"), Mark) > 0 Then
            ws.AutoFilterMode = False
            lastRow = CountRows("凭证查看器", "A")
            Dim MarkInt As Integer
            MarkInt = InStr(Mark, "*")
            If MarkInt > 0 Then MarkInt = MarkInt - 1
            If MarkInt = 0 Then MarkInt = 99
'            Dim LastRow As Long
'            LastRow = LastRow
            Dim DataRange As Range
            Set DataRange = ws.Range("A2:D" & lastRow)
            Dim dataArr As Variant
            dataArr = DataRange.Value
            
            Dim i As Long
            Dim startRow As Long
            
            Dim cell As Range
            Dim upOffset As Long
            Dim downOffset As Long
            
            For i = LBound(dataArr, 1) To UBound(dataArr, 1)
                If dataArr(i, 4) = Mark Or Mid(dataArr(i, 4), 1, MarkInt) = Mid(Mark, 1, MarkInt) Then
                    startRow = i '
                    ws.Cells(startRow + 1, "K").Value = "T"

                    ' 检查向上偏移的行是否符合条件
                    upOffset = 1
                    Do While startRow - upOffset > 1 ' 避免检查到表头行
                        If dataArr(startRow - upOffset, 1) <> dataArr(startRow, 1) Or dataArr(startRow - upOffset, 2) <> dataArr(startRow, 2) Then
                            Exit Do
                        End If
                        ws.Cells(startRow + 1 - upOffset, "K").Value = "T"
                        upOffset = upOffset + 1
                    Loop
                    
                    ' 检查向下偏移的行是否符合条件
                    downOffset = 1
                    Do While startRow + downOffset <= UBound(dataArr, 1)
                        If dataArr(startRow + downOffset, 1) <> dataArr(startRow, 1) Or dataArr(startRow + downOffset, 2) <> dataArr(startRow, 2) Then
                            Exit Do
                        End If
                        ws.Cells(startRow + downOffset + 1, "K").Value = "T"
                        downOffset = downOffset + 1
                    Loop
                End If
            Next i
            
            ws.Range("$A$1:$K$" & lastRow).AutoFilter
            ws.Range("$A$1:$K$" & lastRow).AutoFilter Field:=11, Criteria1:="T"
            ws.Range("K:K").ClearContents
            ws.Range("A1").Select
            Application.ScreenUpdating = True
            Application.EnableEvents = True
            MsgBox "已完成特殊筛选！", , "【系统提示】"
            Exit Sub
        Else
            MsgBox "没发现该代码，请确认！", 48, "【系统提示】"
            Application.ScreenUpdating = True
            Application.EnableEvents = True
            Exit Sub
        End If
    Else
        MsgBox "代码输入不应为空！", 48, "【系统提示】"
        Application.ScreenUpdating = True
        Application.EnableEvents = True
        Exit Sub
    End If
Else
    MsgBox "当前无可处理的数据！", 48, "【系统提示】"
    Application.ScreenUpdating = True
    Application.EnableEvents = True
    Exit Sub
End If
End Sub


Sub CancelSort()
Sheets("凭证查看器").Activate
ActiveSheet.AutoFilterMode = False
Sheets("凭证查看器").Range("H:K").ClearContents
Sheets("凭证查看器").Range("A1").Select
End Sub


Sub CountSpecial()
    Dim CountA As Integer
    Dim MarkRange As Range
    Dim ws As Worksheet
    Dim lastRow As Long
    Dim monthsArray() As Variant
    Dim i As Long
    Dim tempArray() As Variant
    Dim j As Long

    CountA = CountRows("KM过渡表", "C")

    ' Set the worksheet
    Set ws = Sheets("序时账定表")
    lastRow = ws.Cells(ws.Rows.Count, "A").End(xlUp).Row

    ' Initialize the monthsArray to store month values
    ReDim monthsArray(1 To lastRow - 1) ' Store values starting from row 2

    ' Fill the monthsArray with month values from column A
    For i = 2 To lastRow
        monthsArray(i - 1) = Month(ws.Range("A" & i).Value)
    Next i

    ' Since Application.Transpose is limited, use a temporary 2D array for assignment
    ReDim tempArray(1 To lastRow - 1, 1 To 1) ' Temporary array to store values as 2D
    For j = 1 To lastRow - 1
        tempArray(j, 1) = monthsArray(j) ' Fill the temporary array
    Next j

    ' Assign the 2D array to the range
    ws.Range("T2").Resize(lastRow - 1, 1).Value = tempArray

    ' Loop through "KM过渡表" and perform actions based on values
    For Each MarkRange In Sheets("KM过渡表").Range("C2:C" & CountA)
        Select Case MarkRange
            Case Is = "2211"
                Sheets("汇总报表").Range("L" & CountRows("汇总报表", "L") + 1) = MarkRange.Offset(0, 1)
                Sheets("汇总报表").Range("M" & CountRows("汇总报表", "M") + 1) = MarkRange.Offset(0, 2)
            Case Is = "6001"
                Sheets("汇总报表").Range("N" & CountRows("汇总报表", "N") + 1) = MarkRange.Offset(0, 1)
                Sheets("汇总报表").Range("O" & CountRows("汇总报表", "O") + 1) = MarkRange.Offset(0, 2)
            Case Is = "6401"
                Sheets("汇总报表").Range("P" & CountRows("汇总报表", "P") + 1) = MarkRange.Offset(0, 1)
                Sheets("汇总报表").Range("Q" & CountRows("汇总报表", "Q") + 1) = MarkRange.Offset(0, 2)
        End Select
    Next
End Sub


Sub DateFormatChange()
    Dim ws As Worksheet
    Dim lastRow As Long
    Dim dateData As Variant
    Dim i As Long
    
    Set ws = ThisWorkbook.Sheets("序时账定表")
    lastRow = ws.Cells(ws.Rows.Count, "A").End(xlUp).Row
    dateData = ws.Range("A2:A" & lastRow).Value
    For i = 1 To UBound(dateData, 1)
        ' 检查单元格是否包含日期
        If InStr(dateData(i, 1), ".") > 0 Then
            ' 使用Replace函数将点号替换为斜杠
            dateData(i, 1) = Replace(dateData(i, 1), ".", "/")
        End If
    Next i
    
    ' 将修改后的数组写回工作表
    ws.Range("A2:A" & lastRow).Value = dateData
End Sub


Sub MonthAnalysisCopy()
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
    
    Select Case MsgBox("是否需要将数据传递至鉴证系统？" & Chr(10) & "【确定】数据将直接写入鉴证系统！" & Chr(10), vbQuestion + vbOKCancel, "【系统询问】")
        Case Is = vbOK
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
            '只有一个对象时，不用改动设定。
            Else
                MsgBox "数据传递失败！" & Chr(10) & "可能的错误原因：" & Chr(10) & "1.未打开“企业所得税汇算清缴鉴证操作系统·主系统”文件（请文件名确认有双引号中的名称）；" & Chr(10) & "2.您的EXCEL文件之间是以单独进程运行的（请使用文件导入或手工粘贴！）", 48, "【系统提示】"
                MsgBox "自动传递失败" & Chr(10) & "您可以选择手工粘贴数据至主系统！", , "【系统提示】"
                Exit Sub
            End If
    End Select
    
    
    If Workbooks(Mark).Sheets("B9-3").Visible = True Then
        Workbooks(Mark).Sheets("B9-3").Range("C9:F21").Value = ThisWorkbook.Sheets("汇总报表").Range("B4:E16").Value
        Workbooks(Mark).Sheets("D1-1").Range("C7:J19").Value = ThisWorkbook.Sheets("汇总报表").Range("C22:J34").Value
        Workbooks(Mark).Sheets("D2-1").Range("C7:J19").Value = ThisWorkbook.Sheets("汇总报表").Range("C40:J52").Value
        MsgBox "数据传递完成！", , "【系统提示】"
    Else
        MsgBox "传递失败 & chr(10) & 您可能未登陆主系统！", , "【系统提示】"
        Exit Sub
    End If
    
    
End Sub


Sub SummaryResult()
    Dim Trng As Range
    Dim lastRow As Long
    
    
    If Sheets("凭证查看器").AutoFilterMode = True Then
        Sheets("汇总报表").Range("S3:V1048576").ClearContents
        Sheets("汇总报表").Columns("W:Z").ClearContents
        lastRow = Sheets("凭证查看器").Range("D1048576").End(xlUp).Row
        If lastRow = 1 Then
            MsgBox "未见凭证查看器筛选结果，该功能仅对筛选结果进行汇总处理！", , "【提示】"
            Exit Sub
        End If
        Set Trng = Sheets("凭证查看器").Range("D2:E" & lastRow)
        Trng.SpecialCells(xlCellTypeVisible).Copy
        Sheets("汇总报表").Range("X1").PasteSpecial Paste:=xlPasteValues
        lastRow = Sheets("汇总报表").Range("X1048576").End(xlUp).Row
        Set Trng = Sheets("汇总报表").Range("X1:Y" & lastRow)
        Trng.RemoveDuplicates Columns:=VBA.Array(1, 2), Header:=xlNo
        lastRow = Sheets("汇总报表").Range("X1048576").End(xlUp).Row
        Set Trng = Sheets("汇总报表").Range("X1:Y" & lastRow)
        Trng.SpecialCells(xlCellTypeVisible).Copy
        Sheets("汇总报表").Range("S3").PasteSpecial Paste:=xlPasteValues
        Sheets("汇总报表").Columns("W:Z").ClearContents
        lastRow = Sheets("凭证查看器").Range("D1048576").End(xlUp).Row
        Set Trng = Sheets("凭证查看器").Range("D2:G" & lastRow)
        Trng.SpecialCells(xlCellTypeVisible).Copy
        Sheets("汇总报表").Range("W1").PasteSpecial Paste:=xlPasteValues
        
        Sheets("汇总报表").Range("U3").Formula = "=SUMIFS(Y:Y, W:W, S3, X:X, T3)"
        Sheets("汇总报表").Range("V3").Formula = "=SUMIFS(Z:Z, W:W, S3, X:X, T3)"
        lastRow = Sheets("汇总报表").Range("S1048576").End(xlUp).Row
        Sheets("汇总报表").Range("U3:V3").AutoFill Destination:=Sheets("汇总报表").Range("U3:V" & lastRow), Type:=xlFillDefault
        Sheets("汇总报表").Range("U3:V" & lastRow).Value = Sheets("汇总报表").Range("U3:V" & lastRow).Value
        
        Sheets("汇总报表").Columns("W:Z").ClearContents
        
        Sheets("汇总报表").Range("S2:V" & lastRow).AutoFilter
        Sheets("汇总报表").Range("S2:V" & lastRow).Sort key1:=Sheets("汇总报表").Range("S2"), Order1:=xlAscending, Header:=xlYes
        Sheets("汇总报表").AutoFilterMode = False
        
        Sheets("汇总报表").Activate
        Sheets("汇总报表").Range("S1").Activate
        
    Else
        
        MsgBox "未见凭证查看器筛选结果，该功能仅对筛选结果进行汇总处理！", , "【提示】"
        
    End If

End Sub
