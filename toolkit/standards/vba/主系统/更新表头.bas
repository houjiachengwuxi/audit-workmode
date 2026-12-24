Attribute VB_Name = "更新表头"
Option Base 1

Sub RenewTitle()
    Dim sha As Worksheet
    Dim rng As Range
    Dim Rng2 As Range
    Dim TargetWorksheets As Variant
    Dim wsIndex As Integer
    
    Application.ScreenUpdating = False
    Application.Calculation = xlManual
    
    ' 获取所有工作表名称
    ReDim TargetWorksheets(1 To Worksheets.Count)
    wsIndex = 1
    For Each sha In Worksheets
        TargetWorksheets(wsIndex) = sha.Name
        wsIndex = wsIndex + 1
    Next sha
    
    For wsIndex = LBound(TargetWorksheets) To UBound(TargetWorksheets)
        Set sha = Worksheets(TargetWorksheets(wsIndex))
        
        ' 查找特定单元格
        Set rng = sha.Rows(1).Find("编  制：", LookAt:=xlWhole, LookIn:=xlFormulas)
        If Not rng Is Nothing Then
            ' 一次性设置多个单元格的值
            rng.Offset(0, 1).Value = Sheets("Z0").Range("A13").Value
            rng.Offset(1, 1).Value = Sheets("Z0").Range("B13").Value
            rng.Offset(2, 1).Value = Sheets("Z0").Range("C13").Value
            rng.Offset(3, 1).Value = Sheets("Z0").Range("D13").Value
            rng.Offset(4, 1).Value = sha.Name
            
            ' 设置字体样式
            With rng.Offset(0, 1).Font
                .Name = "宋体"
                .Size = 10
                .Bold = False
            End With
            
            With rng.Offset(1, 1).Font
                .Name = "Arial Narrow"
                .Size = 10
                .Bold = False
            End With
            
            With rng.Offset(2, 1).Font
                .Name = "宋体"
                .Size = 10
                .Bold = False
            End With
            
            With rng.Offset(3, 1).Font
                .Name = "Arial Narrow"
                .Size = 10
                .Bold = False
            End With
            
            With rng.Offset(4, 1).Font
                .Name = "Arial Black"
                .Size = 12
                .Bold = False
            End With
            
            ' 查找另一个特定单元格
            Set Rng2 = sha.Rows(3).Find("被审计单位：", LookAt:=xlPart)
            If Not Rng2 Is Nothing Then
                ' 一次性设置多个单元格的值
                With Rng2
                    .Value = "被审计单位：" & Sheets("Z0").Range("F9")
                    .Offset(1, 0).Value = "项    目：" & sha.Range("A6")
                    .Offset(2, 0).Value = "项目基准日：" & Sheets("Z0").Range("G11")
                End With
                
                ' 设置A5单元格样式
                With sha.Range("A5").Font
                    .Name = "Arial Narrow"
                    .Size = 10
                    .Bold = False
                End With
                
                
                ' 设置A1单元格样式
                With sha.Range("A1").Font
                    .Name = "方正姚体"
                    .Size = 12
                    .Bold = True
                End With
                sha.Range("A1").Value = Sheets("首页").Range("F11")
            Else
                ' 如果未找到"被审计单位：", 尝试查找"项目："并更新
                Set Rng2 = sha.Rows(3).Find("项目：", LookAt:=xlPart)
                If Not Rng2 Is Nothing Then
                    With Rng2
                        .Offset(1, 0).Value = "项    目：" & sha.Range("A6")
                        .Offset(2, 0).Value = "项目基准日：" & Sheets("Z0").Range("H13")
                    End With
                Else
                    Debug.Print "未找到'被审计单位：'或'项目：'在工作表: " & sha.Name
                End If
            End If
        Else
            Debug.Print "未找到'编  制：'在工作表: " & sha.Name
        End If
    Next wsIndex
    
    MsgBox "已更新基本信息！", , "【提示】"
    Application.ScreenUpdating = True
    Application.Calculation = xlCalculationAutomatic
End Sub

Sub RenewTitleClear()
    Dim sha As Worksheet
    Dim rng As Range
    Dim Rng2 As Range
    For Each sha In Worksheets
        Set rng = sha.Rows(1).Find("编  制：", LookAt:=xlWhole, LookIn:=xlFormulas)
        If Not rng Is Nothing Then
            rng.Offset(0, 1) = Sheets("首页").Range("F13")
            rng.Offset(1, 1) = " "
            rng.Offset(2, 1) = Sheets("首页").Range("F15")
            rng.Offset(3, 1) = " "
            rng.Offset(4, 1) = sha.Name
            Set Rng2 = sha.Rows(3).Find("被审计单位：", LookAt:=xlPart)
            If Not Rng2 Is Nothing Then
                Rng2 = "被审计单位：" & Sheets("首页").Range("F7")
                Rng2.Offset(1, 0) = "项    目：" & sha.Range("A6")
                Rng2.Offset(2, 0) = "项目基准日："
            End If
        End If
    Next
    MsgBox "已更新基本信息！", , "【提示】"
End Sub



