param(
    [Parameter(Mandatory=$true)][string]$RequestPath,
    [Parameter(Mandatory=$true)][string]$ResponsePath
)
$ErrorActionPreference = "Stop"
# ASCII-only. Update Scripts.Code (memo) with a parameterized command to avoid
# quoting/escaping corruption of large eVB source. Request JSON:
# { db, pwd_b64, name, code_file }
function Write-Resp($o) {
    $j = $o | ConvertTo-Json -Depth 6 -Compress
    [IO.File]::WriteAllText($ResponsePath, $j, (New-Object Text.UTF8Encoding($false)))
}
$resp = [ordered]@{ ok = $false; error = $null }
try {
    $req = Get-Content -LiteralPath $RequestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $db = [string]$req.db
    $pwd = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([string]$req.pwd_b64))
    $code = [IO.File]::ReadAllText([string]$req.code_file, [Text.Encoding]::UTF8)

    $cs = "Provider=Microsoft.Jet.OLEDB.4.0;Data Source=$db;Persist Security Info=false;Jet OLEDB:Database Password=$pwd;"
    $c = New-Object System.Data.OleDb.OleDbConnection($cs)
    $c.Open()
    $cmd = $c.CreateCommand()
    $cmd.CommandText = "UPDATE Scripts SET Code = ? WHERE [Name] = ?"
    $cmd.Parameters.Add((New-Object System.Data.OleDb.OleDbParameter("code",[System.Data.OleDb.OleDbType]::LongVarWChar, -1))) | Out-Null
    $cmd.Parameters.Add((New-Object System.Data.OleDb.OleDbParameter("name",[System.Data.OleDb.OleDbType]::VarWChar, 50))) | Out-Null
    $cmd.Parameters[0].Value = $code
    $cmd.Parameters[1].Value = [string]$req.name
    $n = $cmd.ExecuteNonQuery()
    $chk = $c.CreateCommand()
    $chk.CommandText = "SELECT LEN(Code) FROM Scripts WHERE [Name]='" + ([string]$req.name).Replace("'","''") + "'"
    $len = $chk.ExecuteScalar()
    $c.Close()
    $resp.ok = $true
    $resp.data = @{ affected = $n; code_len_db = $len; code_len_src = $code.Length }
}
catch {
    $resp.ok = $false
    $resp.error = $_.Exception.Message
}
Write-Resp $resp
