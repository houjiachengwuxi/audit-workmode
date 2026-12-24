Attribute VB_Name = "调整行高"
Option Explicit

Sub AutoFindAndAdjustRowHeight()
    Dim ws As Worksheet
    Dim targetCell As Range
    Dim targetCol As Long
    Dim lastRow As Long
    Dim checkCell As Range
    Dim rowHeightVal As Double
    Dim r As Long, c As Long
    Dim ur As Range
    Dim sVal As String, sTxt As String
    Dim markerText As String

    ' 标记文本为中文（行高）。行=U+884C，高=U+9AD8。
    ' 用 ChrW 拼出，可保证无论 .bas 文件以何种编码保存，运行时都能正确得到（行高），
    ' 避免因文件编码问题而找不到标记。
    markerText = ChrW(&H884C) & ChrW(&H9AD8)

    Set ws = ActiveSheet

    ' 第1层：在整个工作表中精确匹配（xlWhole 要求文本完全一致）
    Set targetCell = ws.Cells.Find(What:=markerText, After:=ws.Cells(1, 1), _
                                  LookIn:=xlValues, LookAt:=xlWhole, _
                                  SearchOrder:=xlByRows, MatchCase:=False)
    ' 第2层：部分匹配，捕捉首尾空格或不可见字符，例如（行高 ）后面多了一个空格
    If targetCell Is Nothing Then
        Set targetCell = ws.Cells.Find(What:=markerText, After:=ws.Cells(1, 1), _
                                      LookIn:=xlValues, LookAt:=xlPart, _
                                      SearchOrder:=xlByRows, MatchCase:=False)
    End If
    ' 第3层：兜底扫描 UsedRange，同时比对（去空格后的值）和（显示文本）
    ' 可解决：单元格用自定义格式让显示内容为（行高）、但真实存的是数字的情况
    If targetCell Is Nothing Then
        Set ur = ws.UsedRange
        For r = 1 To ur.Rows.Count
            For c = 1 To ur.Columns.Count
                On Error Resume Next
                sVal = Trim(CStr(ur.Cells(r, c).Value))
                sTxt = Trim(CStr(ur.Cells(r, c).Text))
                On Error GoTo 0
                If sVal = markerText Or sTxt = markerText Then
                    Set targetCell = ur.Cells(r, c)
                    Exit For
                End If
            Next c
            If Not targetCell Is Nothing Then Exit For
        Next r
    End If

    If targetCell Is Nothing Then
        MsgBox "在当前工作表[" & ws.Name & "]中未找到行高单元格，请确认后重试。" _
               & vbCrLf & "提示：检查是否带首尾空格、是否用了自定义格式显示，以及当前是否在该工作表。", _
               vbExclamation, "未找到目标"
        Exit Sub
    End If

    targetCol = targetCell.Column
    lastRow = ws.Cells(ws.Rows.Count, targetCol).End(xlUp).Row

    Application.ScreenUpdating = False
    For Each checkCell In ws.Range(ws.Cells(1, targetCol), ws.Cells(lastRow, targetCol))
        If Not ws.Rows(checkCell.Row).Hidden Then
            ' 跳过行高标记行本身（自定义格式场景下其真实值可能是数字）
            If checkCell.Row <> targetCell.Row Then
                If IsNumeric(checkCell.Value) And Not IsEmpty(checkCell.Value) Then
                    rowHeightVal = CDbl(checkCell.Value)
                    ' Excel 行高有效范围约为 0 到 409 磅
                    If rowHeightVal >= 0 And rowHeightVal <= 409 Then
                        ws.Rows(checkCell.Row).RowHeight = rowHeightVal
                    End If
                End If
            End If
        End If
    Next checkCell
    Application.ScreenUpdating = True

    MsgBox "已根据[" & targetCell.Address & "]列的数据完成行高调整！", vbInformation, "调整成功"
End Sub


