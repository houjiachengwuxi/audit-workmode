Attribute VB_Name = "Depreciation"
Option Base 1
Option Explicit

Sub DepreciationTest()
Dim RngAdd
Dim Ax As Long
Dim Ztype As Integer
Dim InfoFormula As String


If MsgBox("请确保搜索、替换功能中的范围并非“工作簿”", vbQuestion + vbYesNo, "【系统】") = vbNo Then Exit Sub


Select Case ActiveSheet.Name

Case Is = "固定资产"
Ztype = 1
InfoFormula = "每月折旧"
Case Is = "无形资产"
Ztype = 0
InfoFormula = "每月摊销"
Case Is = "长期待摊"
Ztype = 0
InfoFormula = "每月摊销"
End Select

With Sheets(ActiveSheet.Name)
RngAdd = Array("H", "I", "J", "K", "L", "M", "O", "P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z", "AA", "AB", "AE", "AF", "AG")
If CountRows(ActiveSheet.Name, "C") > 7 Then

.Range("C8:D" & CountRows(ActiveSheet.Name, "C")).Replace What:=".", Replacement:="/", LookAt:=xlPart '如果是带点的格式，转换为标准格式
.Range("C8:D" & CountRows(ActiveSheet.Name, "C")).NumberFormatLocal = "yyyy/m/d" '转换为标准日期格式

.Range("H8") = "=ROUND(E8*G8,2)"
.Range("I8") = "=ROUND(IFERROR(IF(AND(MONTHA(C8,$C$3-" & Ztype & ")>0,MONTHA(C8,$C$3-" & Ztype & ")<IF($F$7=" & Chr(34) & "按年计算" & Chr(34) & ",F8*12,F8)),IF($J$7=" & Chr(34) & "每月折旧" & Chr(34) & ",J8*MONTHA(C8,$C$3-" & Ztype & "),J8*MONTHA(C8,$C$3-" & Ztype & ")),IF(MONTHA(C8,$C$3-" & Ztype & ")>=IF($F$7=" & Chr(34) & "按年计算" & Chr(34) & ",F8*12,F8),E8-H8,0)),0),2)"
.Range("J8") = "=IFERROR(ROUND(IF($J$7=" & Chr(34) & "每月折旧" & Chr(34) & ",(E8-H8)/IF($F$7=" & Chr(34) & "按年计算" & Chr(34) & ",F8*12,F8),(1-G8)/IF($F$7=" & Chr(34) & "按年计算" & Chr(34) & ",F8*12,F8)*E8),2)," & Chr(34) & "错误！" & Chr(34) & ")"
.Range("K8") = "=IF(MONTHA(C8,$C$4)=0,0,ROUND(IF(MONTHA(C8,$C$4)<IF($F$7=" & Chr(34) & "按年计算" & Chr(34) & ",F8*12,F8),(MONTHA((IF(VALUE(C8)>VALUE($C$3),C8,$C$3)),(IF(D8<>" & Chr(34) & "" & Chr(34) & ",D8,$C$4)))+(IF(YEAR(C8)<>YEAR($C$3),1,0)))*J8,IF(IF($F$7=" & Chr(34) & "按年计算" & Chr(34) & ",F8*12,F8)-MONTHA(C8,$C$3)>=0,E8-H8-I8,0)),2))"
.Range("L8") = "=I8+K8"
.Range("M8") = "=E8-L8"
.Range("O8") = "=M8-N8"
.Range("Q8") = "=IF($C8>=$C$3,IF(AND(MONTH($C8)<Q$7,Q$7<=MONTH(IF($D8<>" & Chr(34) & "" & Chr(34) & ",$D8,$C$4))),$J8,0),IF($K8>0,IF(MONTHA($C8,$C$4)<IF($F$7=" & Chr(34) & "按年计算" & Chr(34) & ",$F8*12,$F8),IF($D8<>" & Chr(34) & "" & Chr(34) & ",IF(MONTH($D8)>=Q$7,$J8,0),$J8),IF((12-(MONTHA($C8,$C$4)-IF($F$7=" & Chr(34) & "按年计算" & Chr(34) & ",$F8*12,$F8)))>Q$7,$J8,IF((12-(MONTHA($C8,$C$4)-IF($F$7=" & Chr(34) & "按年计算" & Chr(34) & ",$F8*12,$F8)))=Q$7,$K8-(Q$7-1)*$J8,0))),0))"
.Range("Q8").AutoFill Destination:=Range("Q8:AB8"), Type:=xlFillDefault
.Range("AE8") = "=COUNTIF(Q8:AB8," & Chr(34) & "<>0" & Chr(34) & ")"
.Range("AF8") = "=ROUND(E8*(1-G8)/(AD8*12)*AE8,2)"
.Range("AG8") = "=K8-AF8"

        If CountRows(ActiveSheet.Name, "C") > 8 Then
            For Ax = 1 To UBound(RngAdd)
            .Range(RngAdd(Ax) & "8").AutoFill Destination:=Range(RngAdd(Ax) & "8:" & RngAdd(Ax) & CountRows(ActiveSheet.Name, "C")), Type:=xlFillDefault
            Next Ax
        End If
Else
MsgBox "请填写相关数据！", , "【系统提示】"
End If

.Range("A8:M" & CountRows(ActiveSheet.Name, "C")) = .Range("A8:M" & CountRows(ActiveSheet.Name, "C")).Value
.Range("Q8:AB" & CountRows(ActiveSheet.Name, "C")) = .Range("Q8:AB" & CountRows(ActiveSheet.Name, "C")).Value
End With


End Sub

Sub DepreciationClear()
If CountRows(ActiveSheet.Name, "C") > 7 Then
Range("A8:AI" & CountRows(ActiveSheet.Name, "C")).ClearContents
MsgBox "初始化完成！", , "【系统提示】"
End If
End Sub

Sub DepreciationReport()
Dim Sha As Worksheet
Dim ADstring As String
Dim CDstring As String
Dim BDstring As String
Dim SP As Shape
Dim SheetName As String

Dim TargetWB As Workbook


Application.ScreenUpdating = False
    ADstring = Application.ThisWorkbook.path
    
    If Dir(ADstring & "\07【系统保存的其他文件】", vbDirectory) <> "" Then
        SheetName = "【测算】" & ActiveSheet.Range("D1").Value & "(" & Replace(Replace(Now, ":", ""), "/", "") & ").xlsx"
        CDstring = "07【系统保存的其他文件】\【测算】" & ActiveSheet.Range("D1").Value & "(" & Replace(Replace(Now, ":", ""), "/", "") & ").xlsx"
    Else
        CDstring = "【测算】" & ActiveSheet.Range("D1").Value & "(" & Replace(Replace(Now, ":", ""), "/", "") & ").xlsx"
    End If
    BDstring = ADstring & "\" & CDstring

If MsgBox("是否需要独立生成一份测算结果文件？" & Chr(10) & "点击确定后,需等待数秒！", vbQuestion + vbYesNo, "【系统】") = vbYes Then

ThisWorkbook.Sheets(ActiveSheet.Name).Select
ThisWorkbook.Unprotect
ThisWorkbook.Sheets(ActiveSheet.Name).Copy
    Sheets(ActiveSheet.Name).Select
    Cells.Copy
    Cells.PasteSpecial Paste:=xlPasteValues, operation:=xlNone, skipblanks:=False, Transpose:=False
    Set TargetWB = ActiveWorkbook
    TargetWB.Sheets(1).PageSetup.PrintArea = "$A$1:$AI$" & TargetWB.Sheets(1).Cells(1048576, "C").End(xlUp).Row
    
    If MsgBox("是否保留按月列示部分？", vbQuestion + vbYesNo, "【系统】") = vbNo Then Sheets(ActiveSheet.Name).Range("Q:AB").Delete
    ChDir ADstring
    ActiveWorkbook.SaveAs FileName:=BDstring, FileFormat:=xlOpenXMLWorkbook, CreateBackup:=False
    
    
For Each SP In TargetWB.ActiveSheet.Shapes
SP.Delete
Next

Else
Application.ScreenUpdating = True
Exit Sub
End If


MsgBox "已将文件生成至辅助系统所在目录下！", , "【系统】"
Workbooks(SheetName).Save
Workbooks(SheetName).Close
End Sub
