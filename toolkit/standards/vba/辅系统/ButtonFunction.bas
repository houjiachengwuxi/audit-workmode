Attribute VB_Name = "ButtonFunction"
Sub CommandButton2_play()

ThisWorkbook.Activate
Dim Sha As Worksheet
Application.ScreenUpdating = False
Application.DisplayAlerts = False
For Each Sha In Worksheets
If Sha.Name <> "主页" And Sha.Visible = True Then
Sha.Visible = 2
End If
Next
Sheets("序时账或凭证账").Visible = True
Sheets("凭证查看器").Visible = True
Sheets("序时账定表").Visible = True
Sheets("汇总报表").Visible = True '新增测试功能，生成底稿所需要的工资、收入、成本三项分析汇总表格
Sheets("序时账定表").Activate
Application.ScreenUpdating = True
Application.DisplayAlerts = True


End Sub
