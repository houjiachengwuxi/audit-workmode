Attribute VB_Name = "打印助手分页模式"
' ============================================================
' 批量设置：全工作簿 -> 分页预览 + 零值不可见
' 功能：
'   遍历当前工作簿的每一个工作表，把视图切换为
'   “分页预览”（xlPageBreakPreview），并隐藏零值显示
'   （ActiveWindow.DisplayZeros = False）。
' 编码要求：务必保存为 GBK/ANSI(936)，否则中文 Excel/WPS
'           导入会出现乱码或编译失败。
' 说明：
'   分页预览 与 零值不可见 都属于“窗口(Window)”的属性，
'   不是工作表本身的属性，因此必须先激活该工作表，
'   再对 ActiveWindow 赋值才会生效。
' ============================================================

Option Explicit

' ------------------------------------------------------------
' 主过程：把全部工作表设为分页预览，并隐藏零值
' ------------------------------------------------------------
Sub SetAllSheetsPageBreakPreviewAndHideZeros()
    Dim ws As Worksheet          ' 循环用的工作表变量
    Dim origSheet As Worksheet   ' 用于记住用户原本的活动表

    ' 记住当前活动表，过程结束后恢复，避免打断用户位置
    On Error Resume Next
    Set origSheet = ActiveSheet
    On Error GoTo 0

    ' 关闭屏幕刷新，批量处理上百张表时明显提速、不闪烁
    Application.ScreenUpdating = False

    ' 遍历当前工作簿的每一个工作表
    For Each ws In ThisWorkbook.Worksheets
        ' 跳过“深度隐藏”的工作表：xlSheetVeryHidden 不能被激活，
        ' 强行 Activate 会报错，因此直接跳过
        If ws.Visible <> xlSheetVeryHidden Then
            On Error Resume Next
            ws.Activate                                ' 先激活，才能设置该窗口的视图
            ActiveWindow.View = xlPageBreakPreview     ' 设为分页预览
            ActiveWindow.DisplayZeros = False          ' 零值不可见
            On Error GoTo 0
        End If
    Next ws

    ' 恢复用户原本的活动表
    If Not origSheet Is Nothing Then
        On Error Resume Next
        origSheet.Activate
        On Error GoTo 0
    End If

    ' 恢复刷新并给出完成提示
    Application.ScreenUpdating = True
    MsgBox "已完成：全部工作表已设为分页预览，且零值不可见。", vbInformation, "完成"
End Sub
