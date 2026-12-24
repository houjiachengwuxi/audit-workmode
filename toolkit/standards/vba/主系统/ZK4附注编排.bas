Attribute VB_Name = "ZK4附注编排"
' ============================================================
' ZK4 行高排版模块（含中文注释，GBK/ANSI(936) 编码）
' 功能：
'   1. 逐行扫描 ZK4，按 C 列字节数加横向合并列数，
'      计算行数与行高，把字节数写 Y 列、行数写 W 列。
'   2. 新增“预设行高”机制：若 Z 列为大于 0 的数字，
'      最终行高优先采用 Z 列的值；否则采用计算得到的高度。
'   3. 计算完成后，在 ZK4 上自动运行 AutoFindAndAdjustRowHeight，
'      由它读取 X 列的“行高”值，正式把行高落地到表格。
' 表头约定（重要）：
'   X1 = 单行基准行高（如 16），仅作单位，不要写“行高”二字；
'   X2 = “行高”二字标记，供 AutoFindAndAdjustRowHeight 定位列，
'        本模块会在运行该宏【之前】自动把 X2 设为“行高”。
'   Z 列 = “预设行高”（手动优先高度）：为大于 0 的数字时，
'          最终行高用 Z；为空或为 0 时，用计算得到的高度。
'          Z 列不会被循环清空，可随时手填。
'   X 列 = 最终生效高度（预设优先，否则计算值），供 AutoFind 读取。
'   数据从第 2 行开始（第 1 行 X1 为单位，第 2 行 X2 为“行高”标记）。
' 编码要求：务必保存为 GBK/ANSI(936)，否则中文 Excel/WPS 导入乱码。
' ============================================================

Option Explicit

' ------------------------------------------------------------
' 计算字符串字节数（与中文系统下工作表 LENB 一致）
' 说明：
'   VBA 自带 LenB 按 UTF-16，每个字符算 2 字节（中英文都 2），
'   与工作表 LENB（中文 2、英数 1）不同。
'   Application.WorksheetFunction.LenB 不存在，调用会报 438，
'   因此改用 StrConv 转系统 ANSI（中文即 GBK）后取字节数。
' ------------------------------------------------------------
Private Function GetLenB(ByVal s As String) As Long
    On Error GoTo ErrHandler
    If Len(s) = 0 Then
        GetLenB = 0
    Else
        ' StrConv(s, vbFromUnicode) 按系统代码页转为字节数组
        ' 中文系统下即 GBK，汉字 2 字节、英数 1 字节
        GetLenB = UBound(StrConv(s, vbFromUnicode)) + 1
    End If
    Exit Function
ErrHandler:
    ' 个别无法映射到 GBK 的字符，降级用 VBA 的 LenB 估算
    GetLenB = LenB(s)
End Function

' ------------------------------------------------------------
' 主过程：ZK4 行高排版（含 Z 列预设优先），并串联 AutoFindAndAdjustRowHeight
' ------------------------------------------------------------
Sub ZK4_LayoutRowHeight()
    Dim ws As Worksheet
    Dim lastRow As Long, r As Long, startRow As Long
    Dim cCell As Range, ma As Range
    Dim nCols As Long, nRows As Long
    Dim divisor As Double
    Dim cBytes As Double, lines As Double, unitH As Double
    Dim computedH As Double, zVal As Double, rowH As Double
    Dim applyHeight As Boolean
    Dim markCell As Range

    ' 定位 ZK4 工作表，找不到则提示退出
    On Error Resume Next
    Set ws = ThisWorkbook.Worksheets("ZK4")
    On Error GoTo 0
    If ws Is Nothing Then
        MsgBox "未找到工作表 ZK4！", vbExclamation, "提示"
        Exit Sub
    End If

    startRow = 2          ' 数据从第 2 行起（第 1 行 X1 为单行基准行高，不覆盖）
    applyHeight = True    ' True = 主过程也设置行高；False = 只算数字不应用

    ' 读取 X1 的单行基准行高；空白或非数字时默认 16
    unitH = Val(CStr(ws.Range("X1").Value))
    If unitH <= 0 Then unitH = 16

    Application.ScreenUpdating = False

    ' 找到 C 列最后一个有内容的行号
    On Error Resume Next
    lastRow = ws.Cells(ws.Rows.Count, "C").End(xlUp).Row
    On Error GoTo 0
    If lastRow < startRow Then lastRow = startRow

    ' 逐行处理
    For r = startRow To lastRow
        ' 规则（1）：该行被隐藏，则不做任何操作，不调整行高也不记录
        If ws.Rows(r).Hidden Then GoTo NextRow

        Set cCell = ws.Cells(r, "C")

        ' 规则（3）：C 列无内容，清空 Y/W/X，无需填写（Z 预设不作用于空行）
        If Trim(CStr(cCell.Value)) = "" Then
            ws.Cells(r, "Y").Value = ""
            ws.Cells(r, "W").Value = ""
            ws.Cells(r, "X").Value = ""
            GoTo NextRow
        End If

        ' 用工作表 LENB 等价方式计算 C 列字节数，写入 Y 列
        cBytes = GetLenB(CStr(cCell.Value))
        ws.Cells(r, "Y").Value = cBytes

        ' 判断以 C 列为起点的横向合并占了几列
        If cCell.MergeCells Then
            Set ma = cCell.MergeArea
            nCols = ma.Columns.Count   ' 横向合并列数，决定每行容纳字数
            nRows = ma.Rows.Count      ' 纵向合并行数
        Else
            nCols = 1
            nRows = 1
        End If

        ' 根据合并列数选择对应除数
        Select Case nCols
            Case 1:  divisor = 21   ' C 列未合并
            Case 3:  divisor = 36   ' C、D、E 合并
            Case 5:  divisor = 51   ' C、D、E、F、G 合并
            Case 7:  divisor = 65   ' C 至 I 合并
            Case 9:  divisor = 80   ' C 至 K 合并
            Case 11: divisor = 94   ' C 至 M 合并
            Case Else: divisor = 0  ' 其他列数合并不计算，留待人工复核
        End Select

        ' 计算高度：行数 = 向上取整(字节数 / 除数)，再乘单位高
        computedH = 0
        If divisor > 0 Then
            lines = Application.WorksheetFunction.RoundUp(cBytes / divisor, 0)
            ws.Cells(r, "W").Value = lines
            computedH = lines * unitH
        End If

        ' ---- 预设行高（Z 列）优先 ----
        ' 读 Z 列：若为大于 0 的数字，则最终行高用它；
        ' 否则（空、0 或负数）用计算得到的高度 computedH。
        zVal = Val(CStr(ws.Cells(r, "Z").Value))
        If zVal > 0 Then
            rowH = zVal
        Else
            rowH = computedH
        End If

        ' 只有最终高度大于 0 时，才写入 X 并应用
        If rowH > 0 Then
            ' X 列写入最终生效高度（预设优先，否则计算值），
            ' 供随后 AutoFindAndAdjustRowHeight 读取并落地。
            ws.Cells(r, "X").Value = rowH
            ' 应用行高（纵向合并行由合并区自身控制高度，跳过以免报错）
            If applyHeight And nRows = 1 Then
                ws.Rows(r).RowHeight = rowH
            End If
        End If

NextRow:
    Next r

    ' ---- 串联前：先把 X2 强制设为“行高” ----
    ' 前面循环在 C 列空时会清空 X 列、或把 X2 写成数字，
    ' 会导致“行高”标记丢失。这里在运行 AutoFindAndAdjustRowHeight
    ' 之前强制把 X2 写为“行高”，保证标记一定存在、一定能被定位到。
    ws.Range("X2").Value = "行高"

    ' 查找当前表中内容为“行高”的单元格来定位列
    Set markCell = ws.Cells.Find(What:="行高", LookIn:=xlValues, LookAt:=xlWhole)
    If markCell Is Nothing Then
        ' 极其兜底：理论上上面已写入 X2，此处不应再触发
        MsgBox "提示：ZK4 的 X 列仍未找到“行高”，AutoFindAndAdjustRowHeight 未运行。", vbExclamation, "ZK4"
    ElseIf markCell.Column <> 24 Then
        ' 找到的“行高”不在 X 列（24 即 X 列），为避免作用到错误列而中止
        MsgBox "提示：找到的“行高”不在 X 列（位于第 " & markCell.Column & " 列），已中止运行 AutoFindAndAdjustRowHeight。请把“行高”写在 X 列。", vbExclamation, "ZK4"
    Else
        ' 先激活 ZK4，再运行（AutoFindAndAdjustRowHeight 针对活动表）
        ws.Activate
        On Error Resume Next
        Application.Run "AutoFindAndAdjustRowHeight"
        If Err.Number <> 0 Then
            MsgBox "AutoFindAndAdjustRowHeight 运行出错：" & Err.Description, vbExclamation, "ZK4"
        End If
        On Error GoTo 0
    End If

    Application.ScreenUpdating = True
    MsgBox "ZK4 行高排版完成！已处理第 " & startRow & " 行至第 " & lastRow & " 行。", vbInformation, "ZK4"
End Sub
