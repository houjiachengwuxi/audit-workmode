param(
    [Parameter(Mandatory=$true)][string]$RequestPath,
    [Parameter(Mandatory=$true)][string]$ResponsePath
)
$ErrorActionPreference = "Stop"

# ============================================================
# eadt_bridge.ps1 - 32-bit Jet bridge for eCPA .eadt / .ecpa
#   Called by workbench/engine/eadt.py. Not for interactive use.
#   IMPORTANT: this file is ASCII-ONLY on purpose. PS 5.1 reads a
#   UTF-8 file without BOM as ANSI, which corrupts CJK text and can
#   break parsing. All CJK (passwords, values) travels via the JSON
#   request payload instead.
#   Request : { op, db, pwd_b64, provider, sql, statements, wid, cells, dest }
#   Response: { ok, op, data | rows, rowcount, error, elapsed_ms }
# ============================================================

function Write-Resp($obj) {
    $json = $obj | ConvertTo-Json -Depth 8 -Compress
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($ResponsePath, $json, $enc)
}

function Convert-Cell($v) {
    if ($v -is [System.DBNull]) { return $null }
    if ($v -is [byte[]]) {
        $n = [Math]::Min(32, $v.Length)
        $hex = ($v[0..($n-1)] | ForEach-Object { $_.ToString("x2") }) -join ''
        return "__BLOB__:$($v.Length):$hex"
    }
    if ($v -is [DateTime]) { return $v.ToString("yyyy-MM-ddTHH:mm:ss") }
    return $v
}

function Q([string]$s) {
    # SQL string literal: double single quotes
    return "'" + ($s -replace "'", "''") + "'"
}

$sw = [System.Diagnostics.Stopwatch]::StartNew()
$resp = [ordered]@{ ok = $false; op = $null; error = $null }

try {
    $req = Get-Content -LiteralPath $RequestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $op = [string]$req.op
    $db = [string]$req.db
    $resp.op = $op

    if (-not $op) { throw "missing op" }
    if (-not $db -or -not (Test-Path -LiteralPath $db)) { throw "db not found: $db" }

    $provider = "Microsoft.Jet.OLEDB.4.0"
    if ($req.provider) { $provider = [string]$req.provider }

    $pwd = ""
    if ($req.pwd_b64) { $pwd = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([string]$req.pwd_b64)) }

    if ($op -eq "backup") {
        $dst = [string]$req.dest
        if (-not $dst) { throw "missing dest" }
        Copy-Item -LiteralPath $db -Destination $dst -Force
        $resp.ok = $true
        $resp.data = @{ dest = $dst; bytes = (Get-Item -LiteralPath $dst).Length }
        Write-Resp $resp
        return
    }

    if ($op -eq "compact") {
        $dst = [string]$req.dest
        if (-not $dst) { throw "missing dest" }
        if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Force }
        $jro = New-Object -ComObject "JRO.JetEngine"
        $srcCs = "Provider=Microsoft.Jet.OLEDB.4.0;Data Source=$db;Jet OLEDB:Database Password=$pwd;"
        $dstCs = "Provider=Microsoft.Jet.OLEDB.4.0;Data Source=$dst;Jet OLEDB:Database Password=$pwd;"
        $jro.CompactDatabase($srcCs, $dstCs)
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($jro)
        $resp.ok = $true
        $resp.data = @{ dest = $dst; src_bytes = (Get-Item -LiteralPath $db).Length; dst_bytes = (Get-Item -LiteralPath $dst).Length }
        Write-Resp $resp
        return
    }

    $writable = ($req.writable -eq $true)
    $mode = "Mode=Read;"
    if ($writable) { $mode = "" }

    $cs = "Provider=$provider;Data Source=$db;Persist Security Info=false;$mode"
    if ($pwd) { $cs += "Jet OLEDB:Database Password=$pwd;" }

    $c = New-Object System.Data.OleDb.OleDbConnection($cs)
    $c.Open()

    if ($op -eq "schema") {
        $t = $c.GetSchema("Tables")
        $tables = @()
        foreach ($r in $t) { if ($r.TABLE_TYPE -eq "TABLE") { $tables += [string]$r.TABLE_NAME } }
        $detail = [ordered]@{}
        foreach ($name in $tables) {
            try {
                $cmd = $c.CreateCommand(); $cmd.CommandText = "SELECT TOP 1 * FROM [$name]"
                $rd = $cmd.ExecuteReader()
                $cols = @()
                for ($i = 0; $i -lt $rd.FieldCount; $i++) {
                    $cols += @{ name = $rd.GetName($i); type = $rd.GetFieldType($i).Name }
                }
                $rd.Close()
                $cmd2 = $c.CreateCommand(); $cmd2.CommandText = "SELECT COUNT(*) FROM [$name]"
                $detail[$name] = @{ columns = $cols; rows = [int]$cmd2.ExecuteScalar() }
            } catch {
                $detail[$name] = @{ error = $_.Exception.Message }
            }
        }
        $resp.ok = $true
        $resp.data = @{ tables = $tables; count = $tables.Count; detail = $detail }
    }
    elseif ($op -eq "query") {
        $cmd = $c.CreateCommand(); $cmd.CommandText = [string]$req.sql
        if ($req.timeout) { $cmd.CommandTimeout = [int]$req.timeout }
        $rd = $cmd.ExecuteReader()
        $rows = New-Object System.Collections.ArrayList
        $max = 100000
        if ($req.max_rows) { $max = [int]$req.max_rows }
        while ($rd.Read()) {
            if ($rows.Count -ge $max) { break }
            $o = [ordered]@{}
            for ($i = 0; $i -lt $rd.FieldCount; $i++) { $o[$rd.GetName($i)] = (Convert-Cell $rd.GetValue($i)) }
            [void]$rows.Add($o)
        }
        $rd.Close()
        $resp.ok = $true
        $resp.rows = $rows
        $resp.rowcount = $rows.Count
    }
    elseif ($op -eq "exec") {
        $stmts = @()
        if ($req.statements) { $stmts = @($req.statements) }
        elseif ($req.sql) { $stmts = @([string]$req.sql) }
        $total = 0
        $tx = $c.BeginTransaction()
        try {
            foreach ($s in $stmts) {
                $text = [string]$s
                if (-not $text.Trim()) { continue }
                $cmd = $c.CreateCommand()
                $cmd.Transaction = $tx
                $cmd.CommandText = $text
                if ($req.timeout) { $cmd.CommandTimeout = [int]$req.timeout }
                $total += $cmd.ExecuteNonQuery()
            }
            $tx.Commit()
        } catch {
            try { $tx.Rollback() } catch { }
            throw
        }
        $resp.ok = $true
        $resp.rowcount = $total
        $resp.data = @{ statements = $stmts.Count; affected = $total; committed = $true }
    }
    elseif ($op -eq "write_cells") {
        $wid = 0
        if ($req.wid) { $wid = [int]$req.wid }
        if ($wid -le 0) { throw "invalid wid" }
        $cells = @()
        if ($req.cells) { $cells = @($req.cells) }

        $tx = $c.BeginTransaction()
        $deleted = 0
        $ins = 0
        try {
            $d = $c.CreateCommand()
            $d.Transaction = $tx
            $d.CommandText = "DELETE FROM WorkPaperData WHERE WorkPaperID=" + $wid
            $deleted = $d.ExecuteNonQuery()

            foreach ($cell in $cells) {
                $row = [int]$cell.row
                $col = [int]$cell.col
                $val = ""
                if ($null -ne $cell.val) { $val = [string]$cell.val }
                $tag = ""
                if ($cell.tag) { $tag = [string]$cell.tag }
                $ext = ""
                if ($cell.ext) { $ext = [string]$cell.ext }

                $sql = "INSERT INTO WorkPaperData (WorkPaperID,Row,Col,vData,Tag,TextExt) VALUES (" +
                       $wid + "," + $row + "," + $col + "," + (Q $val) + "," + (Q $tag) + "," + (Q $ext) + ")"
                $i = $c.CreateCommand()
                $i.Transaction = $tx
                $i.CommandText = $sql
                $ins += $i.ExecuteNonQuery()
            }
            $tx.Commit()
        } catch {
            try { $tx.Rollback() } catch { }
            throw
        }
        $resp.ok = $true
        $resp.rowcount = $ins
        $resp.data = @{ wid = $wid; deleted = $deleted; inserted = $ins; committed = $true }
    }
    elseif ($op -eq "cell_state") {
        $wid = 0
        if ($req.wid) { $wid = [int]$req.wid }
        $cmd = $c.CreateCommand()
        $cmd.CommandText = "SELECT Row, Col, vData FROM WorkPaperData WHERE WorkPaperID=" + $wid + " ORDER BY Row, Col"
        $rd = $cmd.ExecuteReader()
        $rows = New-Object System.Collections.ArrayList
        while ($rd.Read()) {
            [void]$rows.Add(@{ row = [int]$rd[0]; col = [int]$rd[1]; val = [string]$rd[2] })
        }
        $rd.Close()
        $resp.ok = $true
        $resp.rows = $rows
        $resp.rowcount = $rows.Count
    }
    else {
        throw "unknown op: $op"
    }

    $c.Close()
}
catch {
    $resp.ok = $false
    $resp.error = $_.Exception.Message
}
finally {
    $sw.Stop()
    $resp.elapsed_ms = $sw.ElapsedMilliseconds
    Write-Resp $resp
}