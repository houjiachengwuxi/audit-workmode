Attribute VB_Name = "WindowOfLoading"
Attribute VB_Base = "0{F3AA9F58-6DA1-4B0E-B11C-5D4B8584A328}{77C86251-3960-4AA9-9275-1AB7296ADF52}"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Attribute VB_PredeclaredId = True
Attribute VB_Exposed = False
Attribute VB_TemplateDerived = False
Attribute VB_Customizable = False
Private Sub CommandButton1_Click() '点选激活导入的情况
Unload WindowOfLoading
Call LoadingMain1
End Sub


Private Sub CommandButton2_Click() '点选文件导入的情况
Unload WindowOfLoading
Call LoadingMain2
End Sub

Private Sub CommandButton3_Click() '取消按钮

Unload WindowOfLoading

End Sub

