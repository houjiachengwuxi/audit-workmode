Attribute VB_Name = "ThisWorkbook"
Attribute VB_Base = "0{00020819-0000-0000-C000-000000000046}"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Attribute VB_PredeclaredId = True
Attribute VB_Exposed = True
Attribute VB_TemplateDerived = False
Attribute VB_Customizable = True




Private Sub Workbook_Open()
Dim Sha As Worksheet
Dim BookName As String
Application.ScreenUpdating = False
Application.DisplayAlerts = False

BookName = ThisWorkbook.Name

If InStr(BookName, "@") > 0 Then
Sheets("主页").Range("C22").Value = "    辅助系统当前版本为" & Mid(BookName, InStr(BookName, "@") + 1, 8)
End If


For Each Sha In Worksheets
If Sha.Name <> "主页" And Sha.Visible = True Then
Sha.Visible = 2
End If
Next
Application.ScreenUpdating = True
Application.DisplayAlerts = True

Call TheMenu
End Sub



