Attribute VB_Name = "AAAA"

Sub adsfa()
Dim rng As Range

For Each rng In Range("H4:N97")
If rng <> "" Then
rng = "P" & rng.Value
End If
Next
End Sub


Sub asdfa()

Dim AAA As String

AAA = "+"

MsgBox 1 & AAA & 2
MsgBox

End Sub




