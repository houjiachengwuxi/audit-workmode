Attribute VB_Name = "UserForm3"
Attribute VB_Base = "0{A0124AE0-968B-4D9B-98D3-8D6DB57CE3EA}{062B4095-2CAC-4859-BCEA-FE2B0D623C04}"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Attribute VB_PredeclaredId = True
Attribute VB_Exposed = False
Attribute VB_TemplateDerived = False
Attribute VB_Customizable = False
Private Sub CommandButton1_Click()

    ' 定义变量
    Dim FolderPath As String
    Dim FileArray() As String
    Dim FileCount As Long
    Dim ws As Worksheet
    Dim lastRow As Long
    
    
    ' 设置目标工作表
    Set ws = ThisWorkbook.Sheets("批量重命名")
    
    ' 使用文件夹浏览框让用户选择文件夹
    With Application.FileDialog(msoFileDialogFolderPicker)
        .Title = "请选择一个文件夹"
        If .Show = -1 Then
            FolderPath = .SelectedItems(1) & "\"
        Else
            MsgBox "未选择文件夹，操作取消。"
            Exit Sub
        End If
    End With
    
    ' 清空现有内容
    lastRow = ws.Cells(ws.Rows.Count, 1).End(xlUp).Row
    If lastRow > 1 Then
        ws.Range("A2:A" & lastRow).ClearContents
    End If
    
    ' 调用递归函数，获取所有文件路径
    FileCount = 0
    Call ListFilesInFolder(FolderPath, FileArray, FileCount)
    
    ' 将文件路径批量写入“批量重命名”工作表
    If FileCount > 0 Then
        ws.Range("A2").Resize(FileCount, 1).Value = Application.Transpose(FileArray)
    End If
    
    MsgBox "文件路径获取完成，共 " & FileCount & " 个文件。"
        Unload UserForm3

End Sub

Sub ListFilesInFolder(ByVal FolderPath As String, ByRef FileArray() As String, ByRef FileCount As Long)
    ' 定义文件系统对象
    Dim FSO As Object
    Dim Folder As Object
    Dim SubFolder As Object
    Dim File As Object
    
    ' 创建文件系统对象
    Set FSO = CreateObject("Scripting.FileSystemObject")
    Set Folder = FSO.GetFolder(FolderPath)
    
    ' 获取当前文件夹中的所有文件
    For Each File In Folder.Files
        If Not File.Attributes And 2 Then ' 2 表示隐藏属性
            FileCount = FileCount + 1
            ReDim Preserve FileArray(1 To FileCount)
            FileArray(FileCount) = File.path
        End If
    Next File
    
    ' 递归遍历子文件夹
    For Each SubFolder In Folder.SubFolders
        Call ListFilesInFolder(SubFolder.path, FileArray, FileCount)
    Next SubFolder
End Sub



Private Sub CommandButton2_Click()
    ' 定义变量
    Dim FolderPath As String
    Dim FolderArray() As String
    Dim FolderCount As Long
    Dim ws As Worksheet
    Dim lastRow As Long


    ' 设置目标工作表
    Set ws = ThisWorkbook.Sheets("批量重命名")

    ' 使用文件夹浏览框让用户选择文件夹
    With Application.FileDialog(msoFileDialogFolderPicker)
        .Title = "请选择一个文件夹"
        If .Show = -1 Then
            FolderPath = .SelectedItems(1) & "\"
        Else
            MsgBox "未选择文件夹，操作取消。"
            Exit Sub
        End If
    End With

    ' 清空现有内容
    lastRow = ws.Cells(ws.Rows.Count, 1).End(xlUp).Row
    If lastRow > 1 Then
        ws.Range("A2:A" & lastRow).ClearContents
    End If

    ' 调用递归函数，获取所有文件夹路径
    FolderCount = 0
    Call ListFoldersInFolder(FolderPath, FolderArray, FolderCount)

    ' 将文件夹路径批量写入“批量重命名”工作表
    If FolderCount > 0 Then
        ws.Range("A2").Resize(FolderCount, 1).Value = Application.Transpose(FolderArray)
    End If

    MsgBox "文件夹路径获取完成，共 " & FolderCount & " 个文件夹。"
        Unload UserForm3

End Sub

Sub ListFoldersInFolder(ByVal FolderPath As String, ByRef FolderArray() As String, ByRef FolderCount As Long)
    ' 定义文件系统对象
    Dim FSO As Object
    Dim Folder As Object
    Dim SubFolder As Object

    ' 创建文件系统对象
    Set FSO = CreateObject("Scripting.FileSystemObject")
    Set Folder = FSO.GetFolder(FolderPath)

    ' 获取当前文件夹的路径
    FolderCount = FolderCount + 1
    ReDim Preserve FolderArray(1 To FolderCount)
    FolderArray(FolderCount) = Folder.path

    ' 递归遍历子文件夹
    For Each SubFolder In Folder.SubFolders
        Call ListFoldersInFolder(SubFolder.path, FolderArray, FolderCount)
    Next SubFolder
End Sub



Private Sub CommandButton3_Click()
    ' 定义变量
    Dim FolderPath As String
    Dim ItemArray() As String
    Dim ItemCount As Long
    Dim ws As Worksheet
    Dim lastRow As Long


    ' 设置目标工作表
    Set ws = ThisWorkbook.Sheets("批量重命名")

    ' 使用文件夹浏览框让用户选择文件夹
    With Application.FileDialog(msoFileDialogFolderPicker)
        .Title = "请选择一个文件夹"
        If .Show = -1 Then
            FolderPath = .SelectedItems(1) & "\"
        Else
            MsgBox "未选择文件夹，操作取消。"
            Exit Sub
        End If
    End With

    ' 清空现有内容
    lastRow = ws.Cells(ws.Rows.Count, 1).End(xlUp).Row
    If lastRow > 1 Then
        ws.Range("A2:A" & lastRow).ClearContents
    End If

    ' 调用递归函数，获取所有文件夹和文件路径
    ItemCount = 0
    Call ListFoldersAndFilesInFolder(FolderPath, ItemArray, ItemCount)

    ' 将文件夹和文件路径批量写入“批量重命名”工作表
    If ItemCount > 0 Then
        ws.Range("A2").Resize(ItemCount, 1).Value = Application.Transpose(ItemArray)
    End If

    MsgBox "文件夹和文件路径获取完成，共 " & ItemCount & " 项。"
        Unload UserForm3

End Sub

Sub ListFoldersAndFilesInFolder(ByVal FolderPath As String, ByRef ItemArray() As String, ByRef ItemCount As Long)
    ' 定义文件系统对象
    Dim FSO As Object
    Dim Folder As Object
    Dim SubFolder As Object
    Dim File As Object
    
    ' 创建文件系统对象
    Set FSO = CreateObject("Scripting.FileSystemObject")
    Set Folder = FSO.GetFolder(FolderPath)
    
    ' 获取当前文件夹的路径
    ItemCount = ItemCount + 1
    ReDim Preserve ItemArray(1 To ItemCount)
    ItemArray(ItemCount) = Folder.path
    
    ' 获取当前文件夹中的所有文件
    For Each File In Folder.Files
        If Not File.Attributes And 2 Then ' 2 表示隐藏属性
            ItemCount = ItemCount + 1
            ReDim Preserve ItemArray(1 To ItemCount)
            ItemArray(ItemCount) = File.path
        End If
    Next File
    
    ' 递归遍历子文件夹
    For Each SubFolder In Folder.SubFolders
        Call ListFoldersAndFilesInFolder(SubFolder.path, ItemArray, ItemCount)
    Next SubFolder
End Sub

