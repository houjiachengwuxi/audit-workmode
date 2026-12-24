Attribute VB_Name = "Confirmation"
Option Base 1
Option Explicit

Sub Confirmation_Show()
Attribute Confirmation_Show.VB_ProcData.VB_Invoke_Func = "Q\n14"

ThisWorkbook.Activate
Dim Sha As Worksheet
Application.ScreenUpdating = False
Application.DisplayAlerts = False
For Each Sha In Worksheets
If Sha.Name <> "主页" And Sha.Visible = True Then
Sha.Visible = 2
End If
Next
Sheets("函证生成").Visible = True
Sheets("函证生成").Activate
Application.ScreenUpdating = True
Application.DisplayAlerts = True

End Sub


Sub ConfirmationMaking()
Dim rng As Range

If CountRows("函证生成", "B") > 1 Then
    For Each rng In Sheets("函证生成").Range("B2:B" & CountRows("函证生成", "B"))
        Select Case rng.Value
        Case Is = "银行函证"
            If Sheets("银行函证").Visible = 2 Then
            Sheets("银行函证").Visible = True
            End If
            Sheets("银行函证").Copy after:=Sheets(Worksheets.Count)
            Sheets("银行函证 (2)").Name = "银" & rng.Row - 1
            Sheets("银" & rng.Row - 1).Range("B4") = rng.Offset(0, 1).Value & "（以下简称“贵行”，即“函证收件人”）"
            Sheets("银" & rng.Row - 1).Range("K4") = rng.Offset(0, -1).Value
            Sheets("银" & rng.Row - 1).Range("A105") = rng.Offset(0, 2).Value & "（预留签章）"

        Case Is = "往来函证"
            If Sheets("往来函证").Visible = 2 Then
            Sheets("往来函证").Visible = True
            End If
            Sheets("往来函证").Copy after:=Sheets(Worksheets.Count)
            Sheets("往来函证 (2)").Name = "往" & rng.Row - 1
            Sheets("往" & rng.Row - 1).Range("B4") = rng.Offset(0, 1).Value
            Sheets("往" & rng.Row - 1).Range("F4") = rng.Offset(0, -1).Value

        End Select
    Next
            Sheets("银行函证").Visible = 2
            Sheets("往来函证").Visible = 2
MsgBox "函证已完成生成！", , "【系统提示】"
Else
MsgBox "未检测到数据！", 48, "【系统提示】"
End If

End Sub

Sub AddButton()
Dim ButtonX As Long

ButtonX = ActiveSheet.Shapes(Application.Caller).TopLeftCell.Row

'Select Case Mid(ActiveSheet.Range("A" & ButtonX).Value, InStr(1, ActiveSheet.Range("A" & ButtonX).Value, ".") + 1, 99)


ActiveSheet.Rows(ButtonX + 2).Insert Shift:=xlDown
ActiveSheet.Range("A" & ButtonX + 3 & ":L" & ButtonX + 3).Copy
ActiveSheet.Range("A" & ButtonX + 2 & ":L" & ButtonX + 2).PasteSpecial Paste:=xlPasteFormats
ActiveSheet.Range("A" & ButtonX + 2 & ":L" & ButtonX + 2).PasteSpecial Paste:=xlPasteFormulas
ActiveSheet.Range("A" & ButtonX + 2 & ":L" & ButtonX + 2).EntireRow.AutoFit
If ActiveSheet.Range("A1") = "银行询证函" Then
ActiveSheet.Range("A" & ButtonX + 2 & ":L" & ButtonX + 2).ClearContents
ElseIf ActiveSheet.Range("A1") = "往来账项询证函" Then
ActiveSheet.Range("A" & ButtonX + 2 & ":F" & ButtonX + 2).ClearContents
End If
Application.CutCopyMode = False
ActiveSheet.Range("A" & ButtonX + 2).Select

End Sub

Sub HideBankSheet()
Dim rng As Range
Dim Urng As Range
Dim Keyword As String

If ActiveSheet.Range("A1") = "银行询证函" Then
Keyword = "L"
ElseIf ActiveSheet.Range("A1") = "往来账项询证函" Then
Keyword = "H"
End If

Set Urng = ActiveSheet.Rows(CountRows(ActiveSheet.Name, Keyword) + 1).EntireRow
For Each rng In ActiveSheet.Range(Keyword & "1:" & Keyword & CountRows(ActiveSheet.Name, Keyword))
    If rng.Value = "" Then
    Set Urng = Union(Urng, rng.EntireRow)
    End If
Next
Urng.EntireRow.Hidden = True
End Sub

Sub VisibleBankSheet()
Dim Keyword As String

If ActiveSheet.Range("A1") = "银行询证函" Then
Keyword = "L"
ElseIf ActiveSheet.Range("A1") = "往来账项询证函" Then
Keyword = "H"
End If

ActiveSheet.Rows("1:" & CountRows(ActiveSheet.Name, Keyword)).EntireRow.Hidden = False
End Sub

Sub ClearConfirmation()
Sheets("函证生成").Range("A2:F1048576").ClearContents
Sheets("银行函证").Visible = 2
Sheets("往来函证").Visible = 2
Call DeleteConfirmationSheets
End Sub

Sub DeleteConfirmationSheets() '该程序为子程序，用于删除执行后生成的函证表
Dim Sha As Worksheet
Application.ScreenUpdating = False
Application.DisplayAlerts = False
For Each Sha In Worksheets
If Val(Mid(Sha.Name, 2, 99)) <> 0 Then
    If Left(Sha.Name, 1) = "银" Or Left(Sha.Name, 1) = "往" Then
    Sha.Delete
    End If
End If
Next
Sheets("函证生成").Range("A2:F1048576").ClearContents
Application.ScreenUpdating = True
Application.DisplayAlerts = True
End Sub


Sub ConfirmationPrint()
Dim Sha As Worksheet
Dim PrintArray()
Dim ShCount As Long
ShCount = 1
ReDim Preserve PrintArray(1 To ShCount)
PrintArray(1) = "函证生成"


For Each Sha In Worksheets
    If Sha.Name <> "银行函证" And Sha.Name <> "往来函证" Then
        If Left(Sha.Name, 1) = "银" Or Left(Sha.Name, 1) = "往" Then
            ShCount = ShCount + 1
            ReDim Preserve PrintArray(1 To ShCount)
            PrintArray(ShCount) = Sha.Name
        End If
    End If
Sheets(PrintArray()).Select
Next
MsgBox "请选择合适的打印机进行打印！", , "【系统提示】"
If Application.Dialogs(xlDialogPrint).Show = False Then
Sheets("函证生成").Activate
End If
End Sub



Sub GetConfirmation()
Dim Rx As Integer
Dim Rarr()
Dim Sha As Worksheet
Dim ADstring As String
Dim CDstring As String
Dim BDstring As String

Dim BJrng As Range
Dim BJadd As String
Dim BJNUM As Integer

Application.ScreenUpdating = False
    ADstring = Application.ThisWorkbook.path
    CDstring = "【函证】" & Sheets("函证生成").Range("I3") & "(" & Replace(Replace(Now, ":", ""), "/", "") & ").xlsx"
    BDstring = ADstring & "\" & CDstring

If MsgBox("是否需要独立生成一份函证文件？" & Chr(10) & "点击确定后,需等待数秒！", vbQuestion + vbYesNo, "【系统】") = vbYes Then
Rx = 1
ReDim Preserve Rarr(1 To Rx)
Rarr(1) = "函证生成"
For Each Sha In Worksheets
If Sha.Name <> "银行函证" And Sha.Name <> "往来函证" Then
    If Left(Sha.Name, 1) = "银" Or Left(Sha.Name, 1) = "往" Then
    Rx = Rx + 1
    ReDim Preserve Rarr(Rx)
    Rarr(Rx) = Sha.Name
    End If
End If
Next

ThisWorkbook.Sheets(Rarr()).Select
ThisWorkbook.Unprotect
ThisWorkbook.Sheets(Rarr()).Copy
    Sheets(Rarr()).Select
    Cells.Copy
    Cells.PasteSpecial Paste:=xlPasteValues, operation:=xlNone, skipblanks:=False, Transpose:=False
    Columns("G:Z").Delete
    ChDir ADstring
    ActiveWorkbook.SaveAs FileName:=BDstring, FileFormat:=xlOpenXMLWorkbook, CreateBackup:=False
Else
Application.ScreenUpdating = True
Exit Sub
End If


MsgBox "已将文件生成至辅助系统所在目录下！", , "【系统】"
Workbooks(CDstring).Save
Workbooks(CDstring).Close
End Sub

