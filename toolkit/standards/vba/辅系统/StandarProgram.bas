Attribute VB_Name = "StandarProgram"
Sub FoldersCreate()
    Dim ws As Worksheet
    Dim lastRow As Long
    Dim i As Long
    Dim FolderPath As String
    
    
    If MsgBox("您确定要辅助系统所在的目录下创建配套文件夹吗？", vbQuestion + vbYesNo, "【提示】确认操作") = vbYes Then
    
    ' 设置要操作的工作表
    Set ws = ThisWorkbook.Sheets("文档整理规范")
    
    ' 获取A列的最后一个非空单元格的行号
    lastRow = ws.Cells(ws.Rows.Count, "A").End(xlUp).Row
    
    ' 获取当前工作簿的目录路径
    FolderPath = ThisWorkbook.path
    
    ' 循环遍历A列的值，并创建文件夹
    For i = 2 To lastRow
        Dim FolderName As String
        FolderName = ws.Cells(i, 1).Value ' 获取A列的值
        If FolderName <> "" Then
            ' 拼接文件夹路径
            Dim FullPath As String
            FullPath = FolderPath & "\" & FolderName
            
            ' 检查文件夹是否存在，如果不存在则创建
            If Len(Dir(FullPath, vbDirectory)) = 0 Then
                MkDir FullPath
            End If
        End If
    Next i
    
    MsgBox "文件夹已创建！", , "【提示】"
    Else
        Exit Sub
    End If
    
End Sub


Sub ClassifyFiles()
    
    Dim SourceFolder As String
    Dim DestinationFolder As String
    Dim FileName As String
    Dim FileExtension As String
    Dim TargetFolderName As String
    Dim Keywords As Variant
    Dim Keyword As Variant
    Dim RngFolder As Range
    
    For Each RngFolder In Sheets("文档整理规范").Range("A2:A10")
        
        If RngFolder.Offset(0, 1).Value <> "" Then
            ' 设置源文件夹路径
            SourceFolder = ThisWorkbook.path
            
            ' 设置目标文件夹路径
            DestinationFolder = SourceFolder & "\" & RngFolder.Value & "\"
            
            ' 检查目标文件夹是否存在，如果不存在则创建
            If Dir(DestinationFolder, vbDirectory) = "" Then
                MkDir DestinationFolder
            End If
            
            ' 关键词数组
            Keywords = Split(RngFolder.Offset(0, 1), "|")
            
            ' 遍历源文件夹下的所有文件和文件夹
            FileName = Dir(SourceFolder & "\*.*", vbNormal)
            Do While FileName <> ""
                ' 排除当前文件夹"."和上级文件夹".."
                If FileName <> "." And FileName <> ".." Then
                    ' 检查文件名中是否包含指定关键词
                    For Each Keyword In Keywords
                        If InStr(1, FileName, Keyword) > 0 And InStr(1, FileName, "【主】") = 0 And InStr(1, FileName, "【辅】") = 0 And InStr(1, FileName, "【研】") = 0 Then
                            
                            ' 移动文件
                            Name SourceFolder & "\" & FileName As DestinationFolder & "\" & FileName
                            Exit For ' 一旦找到匹配的关键词，就退出循环
                        End If
                    Next Keyword
                End If
                ' 继续下一个文件或文件夹
                FileName = Dir
            Loop
        End If
    Next
    MsgBox "文件整理完成！", , "【提示】"
    
End Sub


