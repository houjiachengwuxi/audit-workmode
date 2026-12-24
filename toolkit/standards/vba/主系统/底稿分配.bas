Attribute VB_Name = "底稿分配"

Option Base 1

Option Explicit



' ========== 模块私有工作表校验函数（改名避免和其他模块重名冲突） ==========

Private Function SheetExists_FP(sheetName As String) As Boolean

    Dim ws As Object

    On Error Resume Next

    Set ws = ThisWorkbook.Sheets(sheetName)

    On Error GoTo 0

    SheetExists_FP = Not ws Is Nothing

End Function



Sub DateDistribute()

    Dim IMcount As Long

    Dim BMcount As Long

    Dim TargetRng As Range

    Dim TargetRow As Long

    Dim TargetName As Range

    Dim lastRow As Long

    Dim Tx As Long

    Dim Ty As Long

    Dim Tv As Integer

    Dim TargetSheet As Worksheet

    

    If Sheets("首页").Range("B2").Value = " " Then

            MsgBox "功能修订中，暂禁止重复分配！", , "【提示】"

            Exit Sub

    End If

    

    If Application.WorksheetFunction.Sum(Sheets("KM").Range("L:L")) = 0 Then

            MsgBox "对KM表的L列统计需分配结果为0，不执行分配，请检查确认！", , "【提示】"

            Sheets("KM").Activate

            Exit Sub

    End If

    

    Application.ScreenUpdating = False

    Application.Calculation = xlManual

    

    IMcount = Sheets("KM").[I65536].End(xlUp).Row '统计需要判断的科目数量

    lastRow = Sheets("KM").Cells(Sheets("KM").Rows.Count, "A").End(xlUp).Row

    Ty = 2

    

    For Each TargetName In Sheets("KM").Range("H2:H" & IMcount)

        If TargetName.Offset(0, 4).Value > 0 And InStr(TargetName.Value, "?") = 0 Then

            ' 改成调用本模块独有的校验函数，避免冲突

            If SheetExists_FP(TargetName.Value) Then

                If Sheets(TargetName.Value).Visible = 2 Then Sheets(TargetName.Value).Visible = True '不展示多余表格

                For Tv = 1 To 4

                    If SheetExists_FP(TargetName.Value & "-" & Tv) Then

                        Sheets(TargetName.Value & "-" & Tv).Visible = True

                    End If

                Next Tv

            End If

            Set TargetRng = Sheets(TargetName.Value).UsedRange.Find("审核标识", LookAt:=xlWhole, LookIn:=xlFormulas)

            Set TargetSheet = Sheets(TargetName.Value)

            If Not TargetRng Is Nothing Then

                TargetRow = TargetRng.Row '审核标识的位置

                If TargetRng.Offset(-2, 0).Value = "" Then

                    BMcount = TargetRng.Offset(-1, 0).End(xlUp).Row + 1

                    TargetRow = (TargetRow - 1) - BMcount

                    If TargetName.Offset(0, 4).Value - TargetRow > 0 Then

                        Call AddRowForAuditSheetNormolNoTip(TargetSheet, TargetName.Offset(0, 4).Value - TargetRow)

                    End If

                ElseIf TargetRng.Offset(-2, 0) <> "" Then

                    Call AddRowForAuditSheetNormolNoTip(TargetSheet, TargetName.Offset(0, 4).Value)

                    BMcount = TargetRng.Offset(-1, 0).End(xlUp).Row + 1

                End If

                

                For Tx = Ty To lastRow

                    If Sheets("KM").Cells(Tx, 1).Value = TargetName.Offset(0, 2).Value Then

                        If Mid(TargetName.Value, 1, 1) <> "D" Then

                            Sheets(TargetName.Value).Range("B" & BMcount).Resize(TargetName.Offset(0, 4).Value, 5).Value = Sheets("KM").Cells(Tx, 3).Resize(TargetName.Offset(0, 4).Value, 5).Value

                        Else

                            Sheets(TargetName.Value).Range("A" & BMcount).Resize(TargetName.Offset(0, 4).Value, 1).Value = Sheets("KM").Cells(Tx, 3).Resize(TargetName.Offset(0, 4).Value, 1).Value

                            If TargetName.Offset(0, 3).Value = "D" Then

                                Sheets(TargetName.Value).Range("B" & BMcount).Resize(TargetName.Offset(0, 4).Value, 1).Value = Sheets("KM").Cells(Tx, 5).Resize(TargetName.Offset(0, 4).Value, 1).Value

                            Else

                                Sheets(TargetName.Value).Range("B" & BMcount).Resize(TargetName.Offset(0, 4).Value, 1).Value = Sheets("KM").Cells(Tx, 6).Resize(TargetName.Offset(0, 4).Value, 1).Value

                            End If

                        End If

                        Tx = Ty

                        Exit For

                    End If

                Next Tx

            End If

        End If

    Next

    

    Application.ScreenUpdating = True

    Application.Calculation = xlAutomatic

    Sheets("首页").Range("B2") = " "

    MsgBox "已完成分配！", , "【提示】"

End Sub





Sub AddRowForAuditSheetNormolNoTip(ws As Worksheet, AddRow As Long)

    Dim Trange As Range

    Dim InputValue As Variant

    Dim InsertRange As Range

    Dim StartCell As Range

    Dim lastRow As Long

    

    Set Trange = ws.Cells.Find(What:="审核标识", LookIn:=xlValues, LookAt:=xlPart, MatchCase:=False).Offset(-1, 0)

    If Not Trange Is Nothing Then

        InputValue = AddRow

        If IsNumeric(InputValue) And InputValue > 0 Then

            Set InsertRange = Trange.Resize(InputValue).EntireRow

            InsertRange.Insert Shift:=xlUp

            If Mid(ws.Name, 1, 1) <> "D" Then

                Set StartCell = ws.Range("I8")

                lastRow = Trange.Row + InputValue

                Trange.Offset(0, 1).formula = "=round(sum(C8:C" & Trange.Row - 1 & "),2)"

                Trange.Offset(0, 1).AutoFill Destination:=Trange.Offset(0, 1).Resize(1, 7)

                StartCell.AutoFill Destination:=StartCell.Resize(lastRow - StartCell.Row - InputValue), Type:=xlFillDefault

                If InStr(1, "A6A8A9B6B7B11", ws.Name) > 0 Then

                    Trange.Offset(0, 9).formula = "=round(sum(K8:K" & Trange.Row - 1 & "),2)"

                    Trange.Offset(0, 9).AutoFill Destination:=Trange.Offset(0, 9).Resize(1, 6)

                    StartCell.Offset(0, 7).AutoFill Destination:=StartCell.Offset(0, 7).Resize(lastRow - StartCell.Row - InputValue), Type:=xlFillDefault

                End If

            Else

                Set StartCell = ws.Range("E8")

                lastRow = Trange.Row + InputValue

                Trange.Offset(0, 1).formula = "=round(sum(B8:B" & Trange.Row - 1 & "),2)"

                Trange.Offset(0, 1).AutoFill Destination:=Trange.Offset(0, 1).Resize(1, 4)

                StartCell.AutoFill Destination:=StartCell.Resize(lastRow - StartCell.Row - InputValue), Type:=xlFillDefault

            End If

        End If

    End If

End Sub
