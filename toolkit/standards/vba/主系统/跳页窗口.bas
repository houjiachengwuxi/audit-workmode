Attribute VB_Name = "跳页窗口"
Sub PageChoseShow()
    
    THEDOOR.Show 0
    
    MsgBox "本窗口可以在点选空白单元格的情况下，使用Ctrl+E快速调用；" & Chr(13) & "当选择为非空单元格，且单元格名称为表名，Ctrl + E 跳页至指定表名；" & Chr(13) & "当选择为公式单元格，Ctrl + E 跳页至公式中指向的第一个表名。", , "【提示】"
    
End Sub
