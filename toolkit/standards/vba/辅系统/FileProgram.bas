Attribute VB_Name = "FileProgram"
Sub ClearFile()
    Dim ws As Worksheet
    Set ws = ActiveSheet
    Application.ScreenUpdating = False
    If ws.Name = "批量重命名" Then
        ws.Range("A2:C65536").ClearContents
    ElseIf ws.Name = "批量移动文件" Then
        ws.Range("A2:E65536").ClearContents
        ws.Range("H15:J16").ClearContents
    End If
    Application.ScreenUpdating = True
    MsgBox "初始化完成！", , "【系统提示】"
End Sub

Sub SpecialGetPath()

    UserForm3.Show

End Sub



Sub FileGetPath()
    Dim selectedFiles As Variant
    Dim ws As Worksheet
    Dim i As Integer
    Dim lastRow As Long
    Dim fd As FileDialog
    Dim ParentPath As String
    Dim FileName As String
    Dim resultArray() As String
    ' 设置工作表
    Set ws = ThisWorkbook.ActiveSheet
    ' 获取最后一个非空单元格所在的行
    lastRow = ws.Cells(ws.Rows.Count, 1).End(xlUp).Row
    ' 创建文件对话框对象
    Set fd = Application.FileDialog(msoFileDialogFilePicker)
    ' 设置初始路径为当前工作簿所在的路径
    fd.InitialFileName = Application.ThisWorkbook.path
    ' 允许选择多个文件
    fd.AllowMultiSelect = True
    ' 显示文件对话框
    If fd.Show = -1 Then
        ' 用户选择了文件
        ParentPath = Left(fd.SelectedItems(1), InStrRev(fd.SelectedItems(1), "\"))
        ws.Cells(15, 8).Value = ParentPath
        ' 预先定义数组大小
        ReDim resultArray(1 To fd.SelectedItems.Count)
        For i = 1 To fd.SelectedItems.Count
            If ws.Name = "批量重命名" Then
                resultArray(i) = fd.SelectedItems(i)
            ElseIf ws.Name = "批量移动文件" Then
                FileName = Mid(fd.SelectedItems(i), InStrRev(fd.SelectedItems(i), "\") + 1)
                resultArray(i) = FileName
            End If
        Next i
        ' 禁用屏幕更新和自动计算
        Application.ScreenUpdating = False
        Application.Calculation = xlCalculationManual
        ' 将结果数组一次性写入工作表
        ws.Cells(lastRow + 1, 1).Resize(UBound(resultArray), 1).Value = Application.Transpose(resultArray)
        ' 重新启用屏幕更新和自动计算
        Application.ScreenUpdating = True
        Application.Calculation = xlCalculationAutomatic
    End If
Cleanup:
    ' 释放文件对话框对象
    Set fd = Nothing
End Sub
 
'将指定文件夹的中的文件导入，而非文件夹
Sub FolderGetPath()
    Dim selectedFolder As Variant
    Dim ws As Worksheet
    Dim i As Integer
    Dim lastRow As Long
    Dim fs As Object
    Dim Folder As Object
    Dim File As Object
    ' 设置工作表
    Set ws = ThisWorkbook.Sheets("批量重命名") ' 将"Sheet1"替换为你的工作表名称
    ' 获取最后一个非空单元格所在的行
    lastRow = ws.Cells(ws.Rows.Count, 1).End(xlUp).Row
    ' 创建文件夹对话框对象
    Set selectedFolder = Application.FileDialog(msoFileDialogFolderPicker)
    ' 设置初始路径为当前工作簿所在的路径
    selectedFolder.InitialFileName = Application.ThisWorkbook.path
    ' 显示文件夹对话框
    If selectedFolder.Show = -1 Then
        ' 用户选择了文件夹
        Set fs = CreateObject("Scripting.FileSystemObject")
        Set Folder = fs.GetFolder(selectedFolder.SelectedItems(1))
        ' 遍历文件夹中的文件并将它们的路径填充到A列
        For Each File In Folder.Files
            ' 检查文件是否为隐藏文件
            If Not File.Attributes And 2 Then
                i = i + 1
                ws.Cells(lastRow + i, 1).Value = File.path
            End If
        Next File
        ' 释放对象
        Set fs = Nothing
        Set Folder = Nothing
        Set File = Nothing
    Else
    End If
End Sub

Sub FilesRename()
    Dim lastRow As Long
    Dim i As Long
    Dim PathType As String
    Dim NewPath As String
    Dim FSO As Object
    On Error Resume Next
    Set FSO = CreateObject("Scripting.FileSystemObject")
    ' 获取最后一行
    lastRow = Cells(Rows.Count, 1).End(xlUp).Row
    ' 循环处理每一行
    For i = 2 To lastRow
        Dim OldFilePath As String
        Dim NewFilePath As String
        Dim FileExtension As String
        ' 获取旧文件路径
        OldFilePath = Cells(i, 1).Value
        '防止重复重名导致原路径不存在
        If FSO.FolderExists(OldFilePath) Then
            FileType = "Folder"
        ElseIf IsFileExist(OldFilePath) Then
            FileType = "File"
        Else
            FileType = "异常路径！"
        End If
        If FileType = "File" Then
            ' 提取文件扩展名
            FileExtension = Right(OldFilePath, Len(OldFilePath) - InStrRev(OldFilePath, "."))
            ' 如果B列的值包含扩展名（不区分大小写），则使用B列的值作为新文件名
            If StrComp(FileExtension, Right(Cells(i, 2).Value, Len(FileExtension)), vbTextCompare) = 0 Then
                NewFilePath = Left(OldFilePath, InStrRev(OldFilePath, "\")) & Cells(i, 2).Value
            Else
                ' 如果B列的值不包含扩展名，则附加文件扩展名到B列的值
                NewFilePath = Left(OldFilePath, InStrRev(OldFilePath, "\")) & Cells(i, 2).Value & "." & FileExtension
            End If
 
            ' 检查文件是否存在
            If Dir(OldFilePath) <> "" Then
                ' 如果文件存在，则重命名
                Name OldFilePath As NewFilePath
                If Err.Number = 0 Then
                    Cells(i, 3).Value = "已重命名文件！"
                    ' 检查新文件是否存在且大小为0KB，如果是，则在C列录入“0KB”
                    If Dir(NewFilePath) <> "" And FileLen(NewFilePath) < 5 Then
                        Cells(i, 3).Value = "已重命名文件！但0KB？"
                    End If
                Else
                    Cells(i, 3).Value = "命名失败！" & Err.Description & "！"
                    Err.Clear
                End If
            Else
                ' 文件不存在，显示警告
                Cells(i, 3).Value = "异常！"
            End If
        ElseIf FileType = "Folder" Then
            NewPath = FSO.GetParentFolderName(OldFilePath) & "\" & Cells(i, 2).Value
            ' 判断旧文件夹是否存在
            If FSO.FolderExists(OldFilePath) Then
                ' 重命名文件夹
                Name OldFilePath As NewPath
                If Err.Number = 0 Then
                    Cells(i, 3).Value = "已重名文件夹！"
                Else
                    Cells(i, 3).Value = "命名失败！" & Err.Description & "！"
                    Err.Clear
                End If
            Else
                ' 如果旧文件夹不存在，给出提示或处理逻辑
                Cells(i, 3).Value = "文件夹异常！"
            End If
        Else
            Cells(i, 3).Value = "路径指定的目标不存在！"
        End If
    Next i
    Set FSO = Nothing
End Sub

Sub FolderGetPaths()
    Dim selectedFolder As FileDialog
    Dim ws As Worksheet
    Dim i As Integer
    Dim lastRow As Long
    Dim fs As Object
    Dim Folder As Object
    Dim SubFolder As Object
    Dim ParentPath As String '用来做操作文件的
    Dim FolderName As String '用来做操作文件的
    ' 设置工作表
    Set ws = ThisWorkbook.ActiveSheet ' 将"批量重命名"替换为你的工作表名称
    ' 获取最后一个非空单元格所在的行
    lastRow = ws.Cells(ws.Rows.Count, 1).End(xlUp).Row
    ' 创建文件夹对话框对象
    Set selectedFolder = Application.FileDialog(msoFileDialogFolderPicker)
    ' 设置初始路径为当前工作簿所在的路径
    selectedFolder.InitialFileName = Application.ThisWorkbook.path
    ' 显示文件夹对话框
    If selectedFolder.Show = -1 Then
        ' 用户选择了文件夹
        Set fs = CreateObject("Scripting.FileSystemObject")
        Set Folder = fs.GetFolder(selectedFolder.SelectedItems(1))
        ' 遍历文件夹中的子文件夹并将它们的路径填充到A列
        For Each SubFolder In Folder.SubFolders
            If ParentPath = "" And ws.Name = "批量移动文件" Then
                ParentPath = Left(SubFolder.path, InStrRev(SubFolder.path, "\"))
                ws.Cells(15, 8).Value = ParentPath
            End If
            i = i + 1
            If ws.Name = "批量重命名" Then
                ws.Cells(lastRow + i, 1).Value = SubFolder.path
            ElseIf ws.Name = "批量移动文件" Then
                FolderName = Mid(SubFolder.path, InStrRev(SubFolder.path, "\") + 1)
                ws.Cells(lastRow + i, 1).Value = FolderName
            End If
        Next SubFolder
        ' 释放对象
        Set fs = Nothing
        Set Folder = Nothing
        Set SubFolder = Nothing
    Else
        ' 用户取消选择，可以添加相应的处理代码
    End If
End Sub

Sub FolderGetPaths_ForC()
    Dim selectedFolder As FileDialog
    Dim ws As Worksheet
    Dim i As Integer
    Dim lastRow As Long
    Dim fs As Object
    Dim Folder As Object
    Dim SubFolder As Object
    Dim ParentPath As String '用来做操作文件的
    Dim FolderName As String '用来做操作文件的
    ' 设置工作表
    Set ws = ThisWorkbook.ActiveSheet ' 将"批量重命名"替换为你的工作表名称
    ' 获取最后一个非空单元格所在的行
    lastRow = ws.Cells(ws.Rows.Count, 3).End(xlUp).Row
    ' 创建文件夹对话框对象
    Set selectedFolder = Application.FileDialog(msoFileDialogFolderPicker)
    ' 设置初始路径为当前工作簿所在的路径
    selectedFolder.InitialFileName = Application.ThisWorkbook.path
    ' 显示文件夹对话框
    If selectedFolder.Show = -1 Then
        ' 用户选择了文件夹
        Set fs = CreateObject("Scripting.FileSystemObject")
        Set Folder = fs.GetFolder(selectedFolder.SelectedItems(1))
        ' 遍历文件夹中的子文件夹并将它们的路径填充到A列
        For Each SubFolder In Folder.SubFolders
            If ParentPath = "" And ws.Name = "批量移动文件" Then
                ParentPath = Left(SubFolder.path, InStrRev(SubFolder.path, "\"))
                ws.Cells(16, 8).Value = ParentPath
            End If
            i = i + 1
            If ws.Name = "批量重命名" Then
                ws.Cells(lastRow + i, 3).Value = SubFolder.path
            ElseIf ws.Name = "批量移动文件" Then
                FolderName = Mid(SubFolder.path, InStrRev(SubFolder.path, "\") + 1)
                ws.Cells(lastRow + i, 3).Value = FolderName
            End If
        Next SubFolder
        If Folder.SubFolders.Count = 0 Then
            ws.Cells(16, 8).Value = Folder & "\"
        End If
 
        ' 释放对象
        Set fs = Nothing
        Set Folder = Nothing
        Set SubFolder = Nothing
    Else
        ' 用户取消选择，可以添加相应的处理代码
    End If
End Sub

Sub FoldersCreateByUser()
    Dim ws As Worksheet
    Dim lastRow As Long
    Dim i As Long
    Dim FolderPath As String
    Dim Folders() As String
    Dim Folder As Variant
    ' 提示用户选择文件夹路径
    With Application.FileDialog(msoFileDialogFolderPicker)
        If .Show = -1 Then
            FolderPath = .SelectedItems(1)
        Else
            MsgBox "用户取消操作。", vbExclamation, "【提示】"
            Exit Sub
        End If
    End With
 
    ' 设置要操作的工作表
    Set ws = ThisWorkbook.Sheets("批量重命名")
    ' 获取A列的最后一个非空单元格的行号
    lastRow = ws.Cells(ws.Rows.Count, "A").End(xlUp).Row
    ' 循环遍历A列的值，并创建文件夹
    For i = 2 To lastRow
        Dim FolderName As String
        FolderName = ws.Cells(i, 1).Value ' 获取A列的值
        If FolderName <> "" Then
            ' 拼接文件夹路径
            Dim FullPath As String
            FullPath = FolderPath
            Folders = Split(FolderName, "\")
            For Each Folder In Folders
                FullPath = FullPath & "\" & Folder
                If Len(Dir(FullPath, vbDirectory)) = 0 Then
                    MkDir FullPath
                    Cells(i, 3) = "已创建！"
                Else
                    Cells(i, 3) = "文件夹已存在！"
                End If
            Next Folder
            ' 检查文件夹是否存在，如果不存在则创建
        End If
    Next i
End Sub

Function IsFileExist(filePath As String) As Boolean
    Dim fileCheck As String
    fileCheck = Dir(filePath)
    If fileCheck <> "" Then
        ' 文件存在
        IsFileExist = True
    Else
        ' 文件不存在
        IsFileExist = False
    End If
End Function

Sub FileAndFolderObjectMove()
    Dim ws As Worksheet
    Dim Tx As Long
    Dim lastRow As Long
    Dim SourcePath As String
    Dim DestinationPath As String
    Set ws = ActiveSheet
    Dim response As VbMsgBoxResult
    Dim GetName As String
    
    
    If ws.Range("H15").Value = "" Then
        response = MsgBox("H15单元格为空，属于未经导入情形，请确定A列被操作对象是否为完整路径？", vbYesNo + vbQuestion, "【询问】")
        If response = vbNo Then
            Exit Sub
        End If
    End If
    
    
    If MsgBox("执行批量移动文件操作，请确保文件未被打开或其他调用的编辑状态！" & vbCrLf & vbCrLf & "确认继续吗？", vbQuestion + vbYesNo, "【提示】") = vbYes Then
        lastRow = ws.Cells(ws.Rows.Count, 1).End(xlUp).Row
        ws.Range("E2:E" & lastRow).ClearContents
        
        For Tx = 2 To lastRow
            If ws.Cells(Tx, 1).Value <> "" Then
                If ws.Cells(Tx, 3) <> "" Or ws.Range("H16") & ws.Cells(Tx, 3).Value <> "" Then
                    DestinationPath = ws.Range("H16") & ws.Cells(Tx, 3).Value & "\"
                    
                    If response = vbYes Then
                        SourcePath = ws.Cells(Tx, 1)
                        GetName = Mid(SourcePath, InStrRev(SourcePath, "\") + 1)
                    Else
                        SourcePath = ws.Range("H15") & ws.Cells(Tx, 1)
                    End If
                    
                    If Len(Dir(DestinationPath, vbDirectory)) = 0 Then
                        If ws.Range("H12") = True Then
                            'MkDir DestinationPath
                            CreateNestedFolders (DestinationPath)
                            ws.Cells(Tx, 5) = "创建并转移！"
                        Else
                            ws.Cells(Tx, 5) = "目标文件夹不存在，中止！"
                        End If
                    End If
                    If ws.Range("I9").Value = 1 And ws.Cells(Tx, 5) <> "目标文件夹不存在，中止！" Then
                        If IsFolderPath(SourcePath) Then
                            ws.Cells(Tx, 5) = "OK！"
                            If response = vbYes Then
                            Call CopyPasteFolder(SourcePath, DestinationPath & GetName, ws.Cells(Tx, 5))
                            Else
                            Call CopyPasteFolder(SourcePath, DestinationPath & ws.Cells(Tx, 1), ws.Cells(Tx, 5))
                            End If
                        ElseIf IsFilePath(SourcePath) Then
                            ws.Cells(Tx, 5) = "OK！"
                            If response = vbYes Then
                            Call CopyPasteFile(SourcePath, DestinationPath & GetName, ws.Cells(Tx, 5))
                            Else
                            Call CopyPasteFile(SourcePath, DestinationPath & ws.Cells(Tx, 1), ws.Cells(Tx, 5))
                            End If
                        Else
                            ws.Cells(Tx, 5).Value = "异常！被操作对象无法辨识！"
                        End If
                    ElseIf ws.Range("I9").Value = 2 And ws.Cells(Tx, 5) <> "目标文件夹不存在，中止！" Then
                        If IsFilePath(SourcePath) Then
                            ws.Cells(Tx, 5) = "OK！"
                            If response = vbYes Then
                            Call CutMoveFile(SourcePath, DestinationPath & GetName, ws.Cells(Tx, 5))
                            Else
                            Call CutMoveFile(SourcePath, DestinationPath & ws.Cells(Tx, 1), ws.Cells(Tx, 5))
                            End If
                        ElseIf IsFolderPath(SourcePath) Then
                            ws.Cells(Tx, 5) = "OK！"
                            If response = vbYes Then
                            Call CutMoveFolder(SourcePath, DestinationPath & GetName, ws.Cells(Tx, 5))
                            Else
                            Call CutMoveFolder(SourcePath, DestinationPath & ws.Cells(Tx, 1), ws.Cells(Tx, 5))
                            End If
                        Else
                            ws.Cells(Tx, 5).Value = "异常！被操作对象无法辨识！"
                        End If
                    End If
                Else
                    ws.Cells(Tx, 5).Value = "异常！目标文件夹为空！"
                End If
            Else
                ws.Cells(Tx, 5).Value = "异常！操作对象为空！"
            End If
        Next Tx
    End If
End Sub
 
'——————————————移动类操作动作————————————————
Sub CopyPasteFile(SourcePath As String, DestinationPath As String, TargetRng As Range)
    On Error Resume Next
    FileCopy SourcePath, DestinationPath
    If Err.Number <> 0 Then
        TargetRng.Value = "执行失败！" & Err.Description & "！"
    End If
End Sub

Sub CopyPasteFolder(SourcePath As String, DestinationPath As String, TargetRng As Range)
    On Error Resume Next
    Dim FSO As Object
    Set FSO = CreateObject("Scripting.FileSystemObject")
    FSO.CopyFolder SourcePath, DestinationPath
    If Err.Number <> 0 Then
        TargetRng.Value = "执行失败！" & Err.Description & "！"
    End If
End Sub

Sub CutMoveFile(SourcePath As String, DestinationPath As String, TargetRng As Range)
    On Error Resume Next
    Name SourcePath As DestinationPath
    If Err.Number <> 0 Then
        TargetRng.Value = "执行失败！" & Err.Description & "！"
    End If
End Sub

Sub CutMoveFolder(SourcePath As String, DestinationPath As String, TargetRng As Range)
    On Error Resume Next
    Dim FSO As Object
    Set FSO = CreateObject("Scripting.FileSystemObject")
    FSO.MoveFolder SourcePath, DestinationPath
    If Err.Number <> 0 Then
        TargetRng.Value = "执行失败！" & Err.Description & "！"
    End If
End Sub

Function IsFilePath(path As String) As Boolean
    Set FSO = CreateObject("Scripting.FileSystemObject")
    isfile = FSO.FileExists(path)
    If isfile Then
        IsFilePath = True
    Else
        IsFilePath = False
    End If
    Set FSO = Nothing
End Function

Function IsFolderPath(path As String) As Boolean
    Set FSO = CreateObject("Scripting.FileSystemObject")
    isfile = FSO.FileExists(path)
    If isfile Then
        IsFolderPath = False
    Else
        IsFolderPath = True
    End If
    Set FSO = Nothing
End Function

Sub CreateNestedFolders(DestinationPath As String)
    Dim FSO As Object
    Dim ParentFolder As String
    Set FSO = CreateObject("Scripting.FileSystemObject")
    ' 如果目标文件夹不存在，递归创建父文件夹
    If Not FSO.FolderExists(DestinationPath) Then
        ' 找到目标文件夹的父文件夹
        ParentFolder = FSO.GetParentFolderName(DestinationPath)
        ' 如果父文件夹不存在，先创建父文件夹
        If Not FSO.FolderExists(ParentFolder) Then
            CreateNestedFolders ParentFolder
        End If
 
        ' 创建当前文件夹
        FSO.CreateFolder DestinationPath
    End If
End Sub

