Attribute VB_Name = "MakeFunction"
Option Explicit
Option Base 1

Public WinModel As String '这是一个模块级别的全局变量，用于导入模式的选择。
Function NumToABC(ByVal var As Long) As String
    Dim res As String
    Dim remainder As Long '余数
    Dim quotient As Long    '商
  
    remainder = var Mod 26
      
    If remainder = 0 Then
        var = var - 26
        remainder = 26
    End If
      
    quotient = var \ 26
      
    If quotient <> 0 Then
        res = NumToABC(quotient)
    End If
      
    NumToABC = res & Chr(remainder + 65 - 1)
End Function

Function CountRows(Rsheet As String, Rrng As String) '这是一个用来统计有值行数的自定义函数
CountRows = ThisWorkbook.Sheets(Rsheet).Range(Rrng & "1048576").End(xlUp).Row
End Function


Function HidePages(ParamArray N())
Dim Sha As Worksheets
Dim HideArr



For Each Sha In Worksheets
If Sha.Name <> "主页" And Sha.Visible = True Then
Sha.Visible = 2
End If
Next

For Each Sha In N
If Sha.Visible = 2 Then
Sha.Visible = True
End If

Next

End Function


Function DeleteSpecial(rng As Range)
Dim Reg As Object
Set Reg = CreateObject("VBScript.RegExp")

With Reg
.Global = True
.Pattern = "[^\u4E00-\u9FA5]"
DeleteSpecial = .Replace(rng.Value, "")
End With
End Function

Sub LoadingMain1() '进行激活导入，导入的主体程序1，窗体按钮进行调用
Dim ABC As Long '对激活工作簿进行统计
Dim BBC As Long '对同时打开多个工作表文件时，提供人性化的提示
Dim Mark As Long '记录最终符合条件的工作簿或工作表顺位
Dim ReqA As String, ReqB As String '判断的两个关键词
Dim ShName As String '指定的导入表格的名称
Dim Mrng As Range '用于判断导入序时账前的寻找科目代码列使用

Select Case WinModel
Case Is = "资产导入"
ReqA = "*资产*"
ReqB = "*负债*"
ShName = "资产负债表"

Case Is = "利润导入"
ReqA = "*利润*"
ReqB = "*损益*"
ShName = "利润表"

Case Is = "序时导入"
ReqA = "*序时*"
ReqB = "*凭证*"
ShName = "序时账或凭证账"

Case Is = "科目导入"
ReqA = "*科目*"
ReqB = "*余额*"
ShName = "科目余额表"

End Select



Application.ScreenUpdating = False
    
If Workbooks.Count > 1 Then '一级判断
    For ABC = 1 To Workbooks.Count
        If Workbooks(ABC).Name Like ReqA Or Workbooks(ABC).Name Like ReqB Then '判断是否存在符合资产负债表条件的工作簿，并统计其数量情况
            BBC = BBC + 1
            Mark = ABC
        End If
    Next ABC
        If BBC > 1 Then '同时打开多个符合条件的工作簿时的人性化处理
        
            For ABC = 1 To Workbooks.Count '再次重复循环，并提问用户，确定导入哪一个工作薄
            If Workbooks(ABC).Name Like ReqA Or Workbooks(ABC).Name Like ReqB Then
                If MsgBox("存在多个符合条件的工作簿，请确认是这个吗？" & Chr(10) & "工作簿名称：" & Workbooks(ABC).Name, vbQuestion + vbYesNo, "【系统询问】") = vbYes Then
                Mark = ABC
                Exit For
                Else
                Mark = 0 '如果用户在该环节都选取否，则重置顺位为0，那最终则不执行程序
                End If
            End If
            Next ABC
            
        ElseIf BBC = 0 Then '不存在符合条件的情况
        MsgBox "数据读取失败！" & Chr(10) & "可能的错误原因：" & Chr(10) & "1.未打开“" & ShName & "”文件；" & Chr(10) & "2.目标文件的名称中未包含“" & ReqA & "或" & ReqB & "”关键词。", 48, "【系统提示】"
        End If
         
ElseIf Workbooks.Count = 1 Then
MsgBox "数据读取失败！" & Chr(10) & "可能的错误原因：" & Chr(10) & "1.未打开" & ShName & "文件；" & Chr(10) & "2.您的EXCEL文件之间是以单独进程运行的（请使用文件导入或手工粘贴！）", 48, "【系统提示】"
Exit Sub
Application.ScreenUpdating = True
End If '一级判断结束

'========================================此时，上述关于工作簿的情况判断完毕，符合条件的工作薄将被MARK记录
If Mark = 0 Then '对于没有符合条件的，取消程序

MsgBox "您已经取消所有选择！", 48, "【系统提示】"
Exit Sub
Application.ScreenUpdating = True
Else '————————————————————此处按照确认的工作薄进行人性化判断，目标工作薄是否存在多个工作表使得无法识别
    
    If Workbooks(Mark).Sheets.Count = 1 Then '目标工作薄仅有一张工作表
    BBC = 1
    ElseIf Workbooks(Mark).Sheets.Count > 1 And Workbooks(Mark).Sheets.Count < 12 Then
        For ABC = 1 To Workbooks(Mark).Sheets.Count
            If Workbooks(Mark).Sheets(ABC).Name Like ReqA Or Workbooks(Mark).Sheets(ABC).Name Like ReqB Then '判断是否存在符合资产负债表条件的工作表
            BBC = ABC
            Else
            BBC = 1
            End If
        Next ABC
    ElseIf Workbooks(Mark).Sheets.Count >= 12 Then
    BBC = 12
    End If
'==========================================此时，重复使用BBC，对要进行复制的目标进行记录

    '2017.9.9插入一段代码，识别导入前的序时账的科目代码列，使得辅助系统对应列为文本属性，避免类型"xxxx.?0"的科目代码缺失最后一位
    If ShName = "序时账或凭证账" Then '由于这块以前写的代码是和其他导入整合通用的，仅针对导入为序时账时生效
    For Each Mrng In Workbooks(Mark).Sheets(BBC).Range("A1:Z4") '一般科目代码不会跑出这个范围，且注意，此处与文本导入方式，其对表格对象的命名是不一样的
        If Mrng.Value Like "科目*码" Then
        Sheets("序时账或凭证账").Range(Mid(Mrng.Address(0, 0), 1, 1) & ":" & Mid(Mrng.Address(0, 0), 1, 1)).NumberFormatLocal = "@"
        Exit For
        End If
    Next
    End If
    '代码结束

With Workbooks(Mark).Sheets(BBC).UsedRange
ThisWorkbook.Sheets(ShName).Cells.Resize(.Rows.Count, .Columns.Count) = .Value
MsgBox "导入成功！", , "【系统提示】"
End With

End If

Application.ScreenUpdating = True
End Sub



Sub LoadingMain2()
Dim Wb As Workbook  '目标工作簿
Dim temp As String '临时存储字符串
Dim WinFile As FileDialog '浏览文件的对话框
Dim Item As Variant '通过对话窗口选择的文件路径将被集合起来，该变量用于循环比较，其实模式只选取一个文件，那集合也就一个文件而已，忘记为啥要这些表述了
Dim Mark As Long '判断选定的工作簿是否存在多个工作表，用于确定最终选取的表格
Dim ReqA As String, ReqB As String '判断的两个关键词
Dim ShName As String '指定的导入表格的名称
Dim Mx As Long '替代一个不可用MARK标记的环节
Dim Mrng As Range '用于判断导入序时账前的寻找科目代码列使用

Application.ScreenUpdating = False

Select Case WinModel
Case Is = "资产导入"
ReqA = "*资产*"
ReqB = "*负债*"
ShName = "资产负债表"

Case Is = "利润导入"
ReqA = "*利润*"
ReqB = "*损益*"
ShName = "利润表"

Case Is = "序时导入"
ReqA = "*序时*"
ReqB = "*明细*"
ShName = "序时账或凭证账"

Case Is = "科目导入"
ReqA = "*科目*"
ReqB = "*余额*"
ShName = "科目余额表"

End Select

Set WinFile = Application.FileDialog(msoFileDialogFilePicker) '调用一个对话窗口，模式是允许用户选择一个文件
With WinFile
If Dir(ThisWorkbook.path & "\02【财务资料】", vbDirectory) <> "" Then
    .InitialFileName = Application.ThisWorkbook.path & "\02【财务资料】"
Else
    .InitialFileName = Application.ThisWorkbook.path
End If
.Show
For Each Item In .SelectedItems
    If Item <> "" Then
    temp = Item
    Set Wb = GetObject(temp)

        
            If Wb.Sheets.Count = 1 Then '目标工作薄仅有一张工作表
            Mark = 1
            ElseIf Wb.Sheets.Count > 1 And Wb.Sheets.Count < 12 Then
                For Mx = 1 To Wb.Sheets.Count
                    If Wb.Sheets(Mx).Name Like ReqA Or Wb.Sheets(Mx).Name Like ReqB Then '判断是否存在符合资产负债表条件的工作表
                    Mark = Mx
                    Exit For
                    Else
                    Mark = 1
                    End If
                Next Mx
            ElseIf Wb.Sheets.Count >= 12 Then
            Mark = 12
            End If
    
    '2017.9.9插入一段代码，识别导入前的序时账的科目代码列，使得辅助系统对应列为文本属性，避免类型"xxxx.?0"的科目代码缺失最后一位
    If ShName = "序时账或凭证账" Then '由于这块以前写的代码是和其他导入整合通用的，仅针对导入为序时账时生效
    For Each Mrng In Wb.Sheets(Mark).Range("A1:Z4") '一般科目代码不会跑出这个范围
        If Mrng.Value Like "科目*码" Then
        Sheets("序时账或凭证账").Range(Mid(Mrng.Address(0, 0), 1, 1) & ":" & Mid(Mrng.Address(0, 0), 1, 1)).NumberFormatLocal = "@"
        Exit For
        End If
    Next
    End If
    '代码结束
    
    With Wb.Sheets(Mark).UsedRange
    ThisWorkbook.Sheets(ShName).Cells.Resize(.Rows.Count, .Columns.Count) = .Value
    End With
    Wb.Close False
    Set Wb = Nothing
    Set WinFile = Nothing
    Application.ScreenUpdating = True
    MsgBox "导入成功！", , "【系统提示】"
    Exit Sub
    Else
    Wb.Close False
    Set Wb = Nothing
    Set WinFile = Nothing
    Application.ScreenUpdating = True
    MsgBox "导入取消！", , "【系统提示】"
    Exit Sub
    End If
Next
End With
Application.ScreenUpdating = True
End Sub




Function NotRepeat(Sha As String, Rstr As String)  '提取不重复值
Dim arr, Brr, Crr(), Dx&, Dic
Set Dic = CreateObject("Scripting.Dictionary")
arr = Sheets(Sha).Range(Rstr)
For Dx = 1 To UBound(arr)
    Dic(arr(Dx, 1)) = ""
Next
Brr = Application.Transpose(Dic.keys)
For Dx = 1 To Dic.Count
ReDim Preserve Crr(Dx)
Crr(Dx) = Brr(Dx, 1)
Next Dx


NotRepeat = Crr
End Function

Function MonthA(Ax As Variant, Bx As Variant)
Dim YearX As Integer
Dim MonthX As Integer
YearX = Year(Bx) - Year(Ax)
    If YearX >= 0 Then
    MonthX = YearX * 12 - (Month(Ax) - Month(Bx))
    MonthA = MonthX
    Else
    MonthA = 0
    End If
End Function

