Attribute VB_Name = "THEDOOR"
Attribute VB_Base = "0{1C08F6D4-D5FF-4994-B2EA-172A21C6627C}{DBEBF896-9DAB-43DC-AD45-457FB9300BA0}"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Attribute VB_PredeclaredId = True
Attribute VB_Exposed = False
Attribute VB_TemplateDerived = False
Attribute VB_Customizable = False


Option Base 1
Dim Get_Controls As New Collection
Public SmallWin As Boolean '用来缩放
Public NowPath As String '解决当前目录问题
Dim SheetOrder() As Worksheet

#If VBA7 Then
    Private Declare PtrSafe Function GetSystemMetrics Lib "user32" (ByVal nIndex As Long) As Long
    Const SM_CXSCREEN = 0   'Width of screen
    Const SM_CYSCREEN = 1   'Height of screen
    
    '用来打开文件
    Private Declare PtrSafe Function ShellExecute Lib "shell32.dll" Alias "ShellExecuteA" _
        (ByVal hwnd As Long, ByVal lpOperation As String, ByVal lpFile As String, _
        ByVal lpParameters As String, ByVal lpDirectory As String, ByVal nShowCmd As Long) As Long
    
    
#Else
    Private Declare Function GetSystemMetrics Lib "user32" (ByVal nIndex As Long) As Long
    Const SM_CXSCREEN = 0   'Width of screen
    Const SM_CYSCREEN = 1   'Height of screen
    
    '用来打开文件
    Private Declare Function ShellExecute Lib "shell32.dll" Alias "ShellExecuteA" _
        (ByVal hwnd As Long, ByVal lpOperation As String, ByVal lpFile As String, _
        ByVal lpParameters As String, ByVal lpDirectory As String, ByVal nShowCmd As Long) As Long
#End If

Private Sub CommandButton1_Click()
    Sheets("账号管理").Range("G5") = ActiveSheet.Name
    On Error GoTo CP:
    If TextBox2.Value <> "" Then
        Sheets(TextBox2.Value).Activate
    End If
CP:
End Sub


Private Sub CommandButton180_Click()
    Dim ws As Worksheet
    Dim ws2 As Worksheet
    Dim wb As Workbook
    Dim filepath As String
    Dim Filename As String
    Dim sha As Worksheet
    Dim AdjustName As String
    Dim AdjustVersion As Long
    Dim TargetShName As String '确定表号
    Dim TargetSelect As String '确定被查单元格的值
    Dim TargetStandarCore As String '通过表号确定标准代码
    Dim TargetOldCore As String '通过标准代码锁定KM的四位代码
    Dim lastRow As Long
    Dim DataArrayA As Variant
    Dim DataArrayB As Variant
    Dim matchIndex As Variant
    Dim Ti As Long
    Set ws = ThisWorkbook.Sheets("账号管理")
    filepath = ws.Range("G12").Value
    Filename = Mid(filepath, InStrRev(filepath, "\") + 1)
    If filepath = "" Then
        Call BindingFsys
    Else
        If Dir(filepath) <> "" Then
            TargetSelect = Selection.Value
            If IsWorkbookOpen(filepath) Then
                Set wb = Workbooks(Filename)
            Else
                Set wb = Workbooks.Open(filepath)
            End If
            
        '补全抽凭模块基础信息
        If wb.Sheets("凭证抽查").Range("K8").Value = "ABC" And ThisWorkbook.Sheets("首页").Range("F7").Value <> "深圳市XXX有限公司" Then
            With wb.Sheets("凭证抽查")
                .Range("K8").Value = ThisWorkbook.Sheets("首页").Range("F7").Value
                .Range("K9").Value = Year(ThisWorkbook.Sheets("首页").Range("H9").Value)
                .Range("K10").Value = ThisWorkbook.Sheets("首页").Range("F13").Value
                .Range("K11").Value = ThisWorkbook.Sheets("首页").Range("H13").Value
                .Range("K12").Value = ThisWorkbook.Sheets("首页").Range("F15").Value
                .Range("K13").Value = ThisWorkbook.Sheets("首页").Range("H15").Value
                .Range("K14").Value = ThisWorkbook.Sheets("首页").Range("F11").Value
            End With
        End If
            
 
        '————————————————
        Application.Run "'" & wb.Name & "'!" & "CommandButton2_play"
        If TargetSelect = "" Then
            MsgBox "请选择一个有内容的单元格，建议为项目列中的科目名称！", , "【提示】"
            Exit Sub
        End If
 
        '————————————————
        If InStr("ABCD", Mid(ThisWorkbook.ActiveSheet.Name, 1, 1)) > 0 Then
            TargetShName = ThisWorkbook.ActiveSheet.Name
        Else
            MsgBox "仅针对A/B/C/D审定类表单的项目单元格值进行关联查阅！", , "【提示】"
            Exit Sub
        End If
 
        '————————————————
        Set ws2 = ThisWorkbook.Sheets("KM")
        lastRow = ws2.Cells(ws2.Rows.Count, "H").End(xlUp).Row
        DataArrayA = ws2.Range("H1:H" & lastRow).Value
        matchIndex = Application.match(TargetShName, DataArrayA, 0)
        If Not IsError(matchIndex) Then
            TargetStandarCore = ws2.Cells(matchIndex, "H").Offset(0, 2).Value
        Else
            MsgBox "未在KM中找到该表单名字，可能KM中的内容受损，或其他异常！" & Chr(13) & "尝试在辅助系统中的序时账定表为您筛选“" & TargetSelect & "”这个科目名称！", , "【提示】"
            Call ApplyFilterB(wb, TargetSelect)
            Exit Sub
        End If
 
        '————————————————
        lastRow = ws2.Cells(ws2.Rows.Count, "A").End(xlUp).Row
        If lastRow = 1 Then
            MsgBox "该查阅功能比较支持有完整加工分配流程的底稿！在KM中发现无分配数据！" & Chr(13) & "尝试在辅助系统中的序时账定表为您筛选“" & TargetSelect & "”这个科目名称！", , "【提示】"
            Call ApplyFilterB(wb, TargetSelect)
            Exit Sub
        End If
        DataArrayB = ws2.Range("A1:A" & lastRow).Value
        For Ti = LBound(DataArrayB) To UBound(DataArrayB)
            If DataArrayB(Ti, 1) = TargetStandarCore Then
                If ws2.Cells(Ti, "A").Offset(0, 2).Value = TargetSelect Then
                    TargetOldCore = Mid(ws2.Cells(Ti, "B").Value, 1, 4)
                    Exit For
                End If
            End If
        Next Ti
        If TargetOldCore = "" Then
            MsgBox "并未在KM中找到所需匹配标准代码为：" & TargetStandarCore & "，" & "名称为：“" & TargetSelect & "”的项目内容；" & Chr(13) & "您所选择的项目单元格可能是经修改或自定义的内容，并非分配形成的！" & Chr(13) & "尝试在辅助系统中的序时账定表为您筛选“" & TargetSelect & "”这个科目名称！", , "【提示】"
            Call ApplyFilterB(wb, TargetSelect)
            Exit Sub
        End If
 
        '————————————————
            For Each sha In wb.Worksheets
                If sha.Name = "主页" Then
                    AdjustName = sha.Range("B5").Value
                    AdjustVersion = Val(Right(sha.Range("C22"), 8))
                End If
            Next
            If AdjustName = "辅助系统介绍及应用" And AdjustVersion >= 20240315 Then
                Application.Run "'" & wb.Name & "'!" & "CommandButton2_play"
                Call ApplyFilterA(wb, TargetOldCore, TargetSelect)
            Else
                MsgBox "该文件未被识别为辅助系统文件！或辅助系统的版本早于20240315！", , "【提示】"
            End If
        Else
            MsgBox "原绑定对象路径“" & filepath & "”未找到或已改名，需重新绑定！"
        End If
    End If
End Sub

Private Sub CommandButton181_Click()
    Dim ws As Worksheet
    Dim Filename As String
    Dim filepath As String
    Dim PdfPath As String
    
    Set ws = ThisWorkbook.Sheets("账号管理")
    filepath = ws.Range("G12").Value
    Filename = Mid(filepath, InStrRev(filepath, "\") + 1)
    
    
    
    
    If filepath = "" Then
        Call BindingFsys
    Else
        
        If InStr("ABCD", Mid(ThisWorkbook.ActiveSheet.Name, 1, 1)) > 0 Then
            TargetShName = ThisWorkbook.ActiveSheet.Name
        Else
            MsgBox "仅针对A/B/C/D审定类表单的项目单元格值进行关联查阅！", , "【提示】"
            Exit Sub
        End If
        
        
        PdfPath = Left(filepath, InStrRev(filepath, "\") - 1) & "\04【凭证扫描件】\"
        If Dir(filepath) <> "" Then
            If Dir(PdfPath) <> "" Then
                UserForm6.Show 0
            Else
                MsgBox "未发现路径“" & PdfPath & "”指定文件夹，该功能是对已按辅助系统的辅助模块和抽凭模块开展业务的后续支持！"
            End If
        Else
            MsgBox "原绑定对象路径“" & filepath & "”未找到或已改名，需重新绑定！"
        End If
    End If
End Sub


Private Sub CommandButton182_Click()
    Call BindingFsys
End Sub

Private Sub CommandButton44_Click()
    If SmallWin = False Then
        Me.Height = 40
        SmallWin = True
    End If
End Sub

Private Sub CommandButton45_Click()
    On Error GoTo CP:
    If TextBox3.Value <> "" Then
        ThisWorkbook.Activate
        Sheets(TextBox3.Value).Activate
    End If
CP:
End Sub

Private Sub CommandButton46_Click()
    Dim Tscount() As String
    Dim Tx As Integer
    Dim Ty As Integer
    Dim sha As Worksheet
    
    Tx = 0
    Ty = 0
    For Each sha In Worksheets
        If sha.Visible = xlSheetVisible Then
            Tx = Tx + 1
            ReDim Preserve Tscount(1 To Tx)
            Tscount(Tx) = sha.Name
            If sha.Name = ActiveSheet.Name Then
                Ty = Tx
            End If
        End If
    Next
    
    Ty = Ty - 10
    If Ty < 0 Then
        Sheets(Tscount(1)).Activate
    Else
        Sheets(Tscount(Ty)).Activate
    End If
    
    
End Sub

Private Sub CommandButton47_Click()
    
    Dim Tscount() As String
    Dim Tx As Integer
    Dim Ty As Integer
    Dim sha As Worksheet
    
    Tx = 0
    Ty = 0
    For Each sha In Worksheets
        If sha.Visible = xlSheetVisible Then
            Tx = Tx + 1
            ReDim Preserve Tscount(1 To Tx)
            Tscount(Tx) = sha.Name
            If sha.Name = ActiveSheet.Name Then
                Ty = Tx
            End If
        End If
    Next
    
    Ty = Ty + 10
    If Ty > Tx Then
        ThisWorkbook.Activate
        Sheets(Tscount(Tx)).Activate
    Else
        ThisWorkbook.Activate
        Sheets(Tscount(Ty)).Activate
    End If
    
End Sub











Private Sub Label1_Page1_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)
    If MultiPage1.Value <> 0 Then MultiPage1.Value = 0
    If SmallWin = True Then
        Me.Height = 322.5
        SmallWin = False
    End If
End Sub
Private Sub Label2_Page2_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)
    If MultiPage1.Value <> 1 Then MultiPage1.Value = 1
    If SmallWin = True Then
        Me.Height = 322.5
        SmallWin = False
    End If
End Sub
Private Sub Label3_Page3_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)
    If MultiPage1.Value <> 2 Then MultiPage1.Value = 2
    If SmallWin = True Then
        Me.Height = 322.5
        SmallWin = False
    End If
End Sub
Private Sub Label4_Page4_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)
    If MultiPage1.Value <> 3 Then MultiPage1.Value = 3
    If SmallWin = True Then
        Me.Height = 322.5
        SmallWin = False
    End If
End Sub
Private Sub Label5_Page5_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)
    If MultiPage1.Value <> 4 Then MultiPage1.Value = 4
    If SmallWin = True Then
        Me.Height = 322.5
        SmallWin = False
    End If
End Sub


Private Sub MultiPage1_Change()
    If MultiPage1.Value = 4 Then
        ' 清空ListBox1
        ListBox1.Clear
        
        ' 获取当前工作簿所在目录的路径
        Dim folderPath As String
        folderPath = ThisWorkbook.Path
        NowPath = ThisWorkbook.Path
        
        ' 使用FileSystemObject列出目录中的文件和子文件夹
        Dim FSO As Object
        Set FSO = CreateObject("Scripting.FileSystemObject")
        
        Dim Folder As Object
        Set Folder = FSO.GetFolder(folderPath)
        
        ' 遍历文件夹中的子文件夹
        Dim subfolder As Object
        For Each subfolder In Folder.Subfolders
            ' 检查子文件夹是否为隐藏的
            If (subfolder.Attributes And 2) = 0 Then ' 2 表示隐藏文件夹
                ListBox1.AddItem "■" & subfolder.Name
            End If
        Next subfolder
        
        ' 遍历文件夹中的文件
        Dim File As Object
        For Each File In Folder.Files
            ' 检查文件是否为隐藏的
            If (File.Attributes And 2) = 0 Then ' 2 表示隐藏文件
                ListBox1.AddItem "●" & File.Name
            End If
        Next File
        
        ' 释放对象
        Set FSO = Nothing
        Set Folder = Nothing
        Set subfolder = Nothing
        Set File = Nothing
    Else
        ' 清空ListBox1
        ListBox1.Clear
    End If
End Sub


Private Sub ListBox1_DblClick(ByVal Cancel As MSForms.ReturnBoolean)
    ' 处理双击ListBox1中的项
    HandleSelectedItem
End Sub
Private Sub ListBox1_KeyDown(ByVal KeyCode As MSForms.ReturnInteger, ByVal Shift As Integer)
    ' 处理回车键按下事件
    If KeyCode = 13 Then
        HandleSelectedItem
    End If
End Sub

Private Sub HandleSelectedItem()
    ' 处理双击ListBox1中的项
    Dim selectedItem As String
    selectedItem = ListBox1.Value
    
    If Left(selectedItem, 1) = "●" Then
        ' 如果双击的是文件，则打开文件
        Dim filepath As String
        filepath = NowPath & "\" & Mid(selectedItem, 2, 99)
        
        ' 使用ShellExecute函数打开文件
        ShellExecute 0, "open", filepath, vbNullString, vbNullString, vbNormalFocus
    ElseIf Left(selectedItem, 1) = "■" Then
        ' 如果双击的是文件夹，则展开文件夹
        Dim folderPath As String
        folderPath = NowPath & "\" & Mid(selectedItem, 2, 99)
        NowPath = folderPath
        
        ' 刷新ListBox1
        RefreshListBox folderPath
    ElseIf Left(selectedItem, 1) = "▲" Then
        Dim lastIndex As Integer
        lastIndex = InStrRev(NowPath, "\")
        If lastIndex > 0 Then
            NowPath = Left(NowPath, lastIndex - 1)
            RefreshListBox NowPath
        End If
        
    End If
End Sub

' 刷新ListBox1的内容
Private Sub RefreshListBox(ByVal folderPath As String)
    ListBox1.Clear
    
    ' 添加返回上级目录的项
    If ThisWorkbook.Path <> NowPath Then
        ListBox1.AddItem "▲返回上级目录"
    End If
    
    ' 使用FileSystemObject列出目录中的文件和子文件夹
    Dim FSO As Object
    Set FSO = CreateObject("Scripting.FileSystemObject")
    
    Dim Folder As Object
    Set Folder = FSO.GetFolder(folderPath)
    
    ' 遍历文件夹中的子文件夹
    Dim subfolder As Object
    For Each subfolder In Folder.Subfolders
        If (subfolder.Attributes And 2) = 0 Then ' 2 表示隐藏文件夹
            ListBox1.AddItem "■" & subfolder.Name
        End If
    Next subfolder
    
    ' 遍历文件夹中的文件
    Dim File As Object
    For Each File In Folder.Files
        If (File.Attributes And 2) = 0 Then ' 2 表示隐藏文件
            ListBox1.AddItem "●" & File.Name
        End If
    Next File
    
    ' 释放对象
    Set FSO = Nothing
    Set Folder = Nothing
    Set subfolder = Nothing
    Set File = Nothing
End Sub




Private Sub ToggleButton1_Click()
    Dim ws As Worksheet
    Dim cellValue As String
    Dim lastRow As Long
    Dim DataArray() As Variant
    Dim DataArrayA() As String
    Dim i As Long
    Dim j As Long
    
    ' 获取当前激活的工作表
    Set ws = Sheets("账号管理")
    
    ' 获取P列的最后一行
    lastRow = ws.Cells(ws.Rows.Count, "P").End(xlUp).Row
    
    ' 将P2至P列最后一行的数据存入数组
    DataArray = ws.Range("P2:P" & lastRow).Value
    
    ' 遍历数组
    For i = 1 To UBound(DataArray)
        Erase DataArrayA
        If InStr(DataArray(i, 1), "|") > 0 Then
            DataArrayA = Split(DataArray(i, 1), "|")
        Else
            ReDim DataArrayA(1 To 1)
            DataArrayA(1) = DataArray(i, 1)
        End If
        
        For j = LBound(DataArrayA) To UBound(DataArrayA)
            cellValue = DataArrayA(j)
            
            ' 检查是否与当前激活的工作表同名
            If cellValue = ActiveSheet.Name Then
                UserForm4.Show 0
                ToggleButton1.BackColor = RGB(0, 255, 0)
                Exit Sub ' 如果找到匹配，退出循环
            End If
        Next j
    Next i
    ToggleButton1.Value = 0
End Sub

Private Sub TZ_Click()
    Sheets("账号管理").Range("G5") = ActiveSheet.Name
    On Error GoTo CP:
    If TextBox1.Value <> "" Then
        ThisWorkbook.Activate
        Sheets(TextBox1.Value).Activate
    End If
CP:
End Sub

Sub Get_System_Metrics(ByRef XVal As Long, ByRef YVal As Long)
    YVal = GetSystemMetrics(SM_CYSCREEN)
    XVal = GetSystemMetrics(SM_CXSCREEN)
    
End Sub



Private Sub UserForm_Initialize()
    
    Dim XVal As Long
    Dim YVal As Long
    
    SmallWin = False
    Get_System_Metrics XVal, YVal
    With Me
        .StartUpPosition = 0
        .Left = (ActiveWindow.Width - .Width) * 95 / 100
        .Top = (ActiveWindow.Height / 2 + .Top / 2) * 8 / 10
    End With
    
    
    Dim My_Control As Button_Class
    Dim T_Control As Control
    Dim T_x As Integer
    T_x = 1
    For Each T_Control In Me.Controls  '//遍历控件
        If TypeName(T_Control) = "CommandButton" Then '//如果是按钮
            'T_Control.Caption = "按钮" & x   '//设置显示文本
            If Mid(T_Control.Caption, 1, 1) <> "·" Then
                T_x = T_x + 1
                
                Set My_Control = New Button_Class   '//声明类模块，见：类模块
                Set My_Control.Cmd = T_Control    '//将类模块内的事件赋予此控件
                Get_Controls.Add My_Control   '//将此控件添加到对象集合
            End If
        End If
    Next
    
    '记录全工作簿变量
    Erase SheetOrder
    Dim ws As Worksheet
    Dim i As Integer
    Dim p As Integer
    i = 0
    p = 0
    ReDim SheetOrder(1 To ThisWorkbook.Sheets.Count)
    For Each ws In ThisWorkbook.Sheets
        If ws.Visible = xlSheetVisible Then
            i = i + 1
            Set SheetOrder(i) = ws
            If ws.Name = ActiveSheet.Name Then p = i
        End If
    Next ws
    ScrollBar1.Max = i
    ScrollBar1.Value = p
    
    '初始化政策按钮的颜色
    Dim lastRow As Long
    lastRow = Sheets("账号管理").Cells(Sheets("账号管理").Rows.Count, "P").End(xlUp).Row
    If Application.WorksheetFunction.CountIf(Sheets("账号管理").Range("P2:P" & lastRow), "*" & ActiveSheet.Name & "*") > 0 Then
        Me.ToggleButton1.BackColor = RGB(0, 255, 0)
    Else
        Me.ToggleButton1.BackColor = RGB(255, 0, 0)
    End If
    
    '初始化按钮的注释
    
Dim T_i As Integer
Dim T_j As Integer
Dim T_Str As String
Dim T_t As Long

' 遍历 MultiPage 的页面
For T_i = 0 To MultiPage1.Pages.Count - 1
    ' 在每个页面上遍历控件
    For T_j = 0 To MultiPage1.Pages(T_i).Controls.Count - 1
        ' 检查是否是 CommandButton 控件
        If TypeName(MultiPage1.Pages(T_i).Controls(T_j)) = "CommandButton" Then
            ' 处理 CommandButton，可以在这里执行你想要的操作
            T_Str = MultiPage1.Pages(T_i).Controls(T_j).Caption
            For T_t = 3 To Sheets("账号管理").Range("I65536").End(xlUp).Row
                If T_Str = Sheets("账号管理").Cells(T_t, "I").Value Then
                    MultiPage1.Pages(T_i).Controls(T_j).ControlTipText = Sheets("账号管理").Cells(T_t, "J").Value
                    Exit For
                End If
            Next T_t
            
        End If
    Next T_j
Next T_i
    
    
End Sub

Private Sub UserForm_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)
    If SmallWin = True Then
        Me.Height = 322.5
        SmallWin = False
    End If
End Sub



Private Sub ScrollBar1_Scroll() '拖动过程生效
    Dim targetIndex As Integer
    
    ' 获取目标工作表的索引，基于滚动条的值
    targetIndex = Round(ScrollBar1.Value)
    'MsgBox ScrollBar1.Max
    
    ' 检查索引是否有效
    If targetIndex >= 1 And targetIndex <= UBound(SheetOrder) Then
        ' 激活目标工作表
        SheetOrder(targetIndex).Activate
    End If
End Sub

Private Sub ScrollBar1_Change() '点击拖拉到位才生效
    Dim targetIndex As Integer
    
    ' 获取目标工作表的索引，基于滚动条的值
    targetIndex = Round(ScrollBar1.Value)
    'MsgBox ScrollBar1.Max
    
    ' 检查索引是否有效
    If targetIndex >= 1 And targetIndex <= UBound(SheetOrder) Then
        ' 激活目标工作表
        SheetOrder(targetIndex).Activate
    End If
End Sub

