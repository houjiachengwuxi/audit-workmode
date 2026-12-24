Attribute VB_Name = "Button_Class"
Attribute VB_Base = "0{FCFB3D2A-A0FA-1068-A738-08002B3371B5}"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Attribute VB_PredeclaredId = False
Attribute VB_Exposed = False
Attribute VB_TemplateDerived = False
Attribute VB_Customizable = False
Public WithEvents Cmd As MSForms.CommandButton  '//全局变量，指向：按钮控件
Attribute Cmd.VB_VarHelpID = -1

Private Sub cmd_Click()  '//自己设置按钮单击事件
    
    Dim sha As Object
    On Error Resume Next
    Set sha = ActiveWorkbook.Sheets(Cmd.Caption)
    If Err.Number = 0 Then
        ActiveWorkbook.Sheets(Cmd.Caption).Activate
    Else
        ThisWorkbook.Activate
        Sheets(Cmd.Caption).Activate
    End If
    
End Sub

