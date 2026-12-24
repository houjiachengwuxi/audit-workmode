Attribute VB_Name = "UserForm1"
Attribute VB_Base = "0{3C5FF6BE-2A38-4313-AA8A-5941C62344B1}{87605831-71F8-4D04-8FD6-50C9752FDBC3}"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Attribute VB_PredeclaredId = True
Attribute VB_Exposed = False
Attribute VB_TemplateDerived = False
Attribute VB_Customizable = False
Option Base 1

#If VBA7 Then
Private Declare PtrSafe Function GetSystemMetrics Lib "user32" (ByVal nIndex As Long) As Long
Const SM_CXSCREEN = 1   'Width of screen
Const SM_CYSCREEN = 0   'Height of screen
#Else
Private Declare Function GetSystemMetrics Lib "user32" (ByVal nIndex As Long) As Long
Const SM_CXSCREEN = 1   'Width of screen
Const SM_CYSCREEN = 0   'Height of screen
#End If





Sub Get_System_Metrics(ByRef XVal As Long, ByRef YVal As Long)
YVal = GetSystemMetrics(SM_CYSCREEN)
XVal = GetSystemMetrics(SM_CXSCREEN)

End Sub




Private Sub UserForm_Initialize()

Dim XVal As Long
Dim YVal As Long
Dim OKx As Long
Dim OKy As Long

Get_System_Metrics XVal, YVal
    If Sheets("主页").Range("D19") Then '存在一些系统无法显示的，这里采用可选择的模式。
    OKx = 0
    OKy = 0
    Else
    OKx = (ActiveWindow.Width - Me.Width) * 95 / 100
    OKy = (ActiveWindow.Height / 2 + Me.Top / 2) * 6 / 10
    End If

With Me
.StartUpPosition = 0
.Left = OKx
.Top = OKy
End With

End Sub

Private Sub CommandButton1_Click() '主页的按钮
ThisWorkbook.Activate
Dim Sha As Worksheet
Application.ScreenUpdating = False
Application.DisplayAlerts = False
For Each Sha In Worksheets
If Sha.Name <> "主页" And Sha.Visible = True Then
Sha.Visible = 2
End If
Next
Application.ScreenUpdating = True
Application.DisplayAlerts = True
End Sub

Private Sub CommandButton2_Click() '序时账相关的按钮
    Call CommandButton2_play
End Sub

Private Sub CommandButton3_Click() '科目余额表的相关按钮
ThisWorkbook.Activate
Dim Sha As Worksheet
Application.ScreenUpdating = False
Application.DisplayAlerts = False
For Each Sha In Worksheets
If Sha.Name <> "主页" And Sha.Visible = True Then
Sha.Visible = 2
End If
Next
Sheets("KM科目表").Visible = True
Sheets("KM过渡表").Visible = True
Sheets("月转年表").Visible = True
Sheets("科目余额表").Visible = True
Sheets("KM过渡表").Activate
Application.ScreenUpdating = True
Application.DisplayAlerts = True
End Sub

Private Sub CommandButton4_Click() '资产负债表相关按钮
ThisWorkbook.Activate
Dim Sha As Worksheet
Application.ScreenUpdating = False
Application.DisplayAlerts = False
For Each Sha In Worksheets
If Sha.Name <> "主页" And Sha.Visible = True Then
Sha.Visible = 2
End If
Next
Sheets("资产负债表").Visible = True
Sheets("利润表").Visible = True
Sheets("试算平衡表").Visible = True
Sheets("试算平衡表").Activate
Application.ScreenUpdating = True
Application.DisplayAlerts = True
End Sub

Private Sub CommandButton5_Click() '凭证抽查相关按钮
ThisWorkbook.Activate
Dim Sha As Worksheet
Application.ScreenUpdating = False
Application.DisplayAlerts = False
For Each Sha In Worksheets
If Sha.Name <> "主页" And Sha.Visible = True Then
Sha.Visible = 2
End If
Next
Sheets("凭证抽查").Visible = True
Sheets("科目对照").Visible = True
Sheets("抽查汇总").Visible = True
Sheets("凭证抽查").Activate
 

For Each Sha In Worksheets '另外将数字表全显示出来
If Val(Sha.Name) <> 0 And Sha.Visible = 2 Then
Sha.Visible = True
End If
Next

Application.ScreenUpdating = True
Application.DisplayAlerts = True
End Sub

Private Sub CommandButton6_Click() '折旧摊销相关按钮
ThisWorkbook.Activate
Dim Sha As Worksheet
Application.ScreenUpdating = False
Application.DisplayAlerts = False
For Each Sha In Worksheets
If Sha.Name <> "主页" And Sha.Visible = True Then
Sha.Visible = 2
End If
Next
Sheets("固定资产").Visible = True
Sheets("无形资产").Visible = True
Sheets("长期待摊").Visible = True
Sheets("固定资产").Activate
Application.ScreenUpdating = True
Application.DisplayAlerts = True
End Sub

'Private Sub CommandButton7_Click() '函证生成器相关按钮
'ThisWorkbook.Activate
'Dim sha As Worksheet
'Application.ScreenUpdating = False
'Application.DisplayAlerts = False
'For Each sha In Worksheets
'If sha.Name <> "主页" And sha.Visible = True Then
'sha.Visible = 2
'End If
'Next
'Sheets("函证生成").Visible = True
'Sheets("函证生成").Activate
'Application.ScreenUpdating = True
'Application.DisplayAlerts = True
'End Sub



Private Sub CommandButton7_Click()
ThisWorkbook.Activate
Dim Sha As Worksheet
Application.ScreenUpdating = False
Application.DisplayAlerts = False
For Each Sha In Worksheets
If Sha.Name <> "主页" And Sha.Visible = True Then
Sha.Visible = 2
End If
Next
Sheets("批量重命名").Visible = True
Sheets("文档整理规范").Visible = True
Sheets("批量移动文件").Visible = True
Sheets("文档整理规范").Activate
Application.ScreenUpdating = True
Application.DisplayAlerts = True
End Sub
