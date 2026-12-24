# dump_query.ps1 - Read-only dumper for Jet4-family accounting databases
# (.eadt / .ecpa / .mdb) via ACE OLEDB 12.0. Emits one JSON object per line
# (JSONL, UTF-8 without BOM) per table so the Python loader can reuse the
# compact-dataset parsing path.
#
# PROJECT RULE: this file must stay ASCII-ONLY. The vendor default database
# password contains CJK characters and is therefore assembled from code points:
# "eCPA" + U+5BA1 U+8BA1 U+8F6F U+4EF6 + "123456".
#
# Usage:
#   dump_query.ps1 -DbPath <file> -OutDir <dir> -Tables <t1,t2,...> [password opts]
#     [-Columns <"T1:c1,c2;T2:c1,c2">]
#   dump_query.ps1 -DbPath <file> -ListTables [password opts]
# Password options (mutually exclusive; if neither is given the vendor default
# is used):
#   -UseEmptyPassword   connect with an empty database password (.ecpa case)
#   -PasswordB64 <b64>  UTF-8 password encoded as base64 (keeps the command
#                       line ASCII-safe for CJK passwords)
# Columns (optional, performance): per-table projection "TABLE:c1,c2;TABLE2:c3".
#   Only the named columns are SELECTed, which cuts payload and PowerShell-side
#   serialization work substantially (measured: the wide PZFL table dominates
#   the .ecpa dump). If a requested projection cannot be resolved, the script
#   falls back to SELECT * for that table and prints COLPROJ-FALLBACK to stderr
#   (never silently drops data).
# Exit codes: 0 = success, 1 = failure (details on stderr).

param(
  [Parameter(Mandatory = $true)][string]$DbPath,
  [string]$OutDir = "",
  [string]$Tables = "",
  [string]$Columns = "",
  [string]$PasswordB64 = "",
  [switch]$UseEmptyPassword,
  [switch]$ListTables
)

$ErrorActionPreference = "Stop"
# Make redirected stdout UTF-8 so Python can decode table names safely.
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

# Vendor default database password (public default shipped with the software):
# "eCPA" + <4 CJK chars> + "123456", built from code points to stay ASCII-only.
$vendorDefaultPassword = "eCPA" + [string][char]0x5BA1 + [string][char]0x8BA1 +
  [string][char]0x8F6F + [string][char]0x4EF6 + "123456"

if ($UseEmptyPassword) {
  $dbPassword = ""
} elseif (-not [string]::IsNullOrEmpty($PasswordB64)) {
  $dbPassword = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String($PasswordB64))
} else {
  $dbPassword = $vendorDefaultPassword
}

# Matches the characters that require JSON escaping: C0 controls, quote, backslash.
$escapeRegex = [regex]'[\x00-\x1F"\\]'

function Escape-JsonString {
  param([string]$Text)
  if ([string]::IsNullOrEmpty($Text)) { return "" }
  # FAST PATH: the overwhelming majority of cells (CJK text, numbers stored as
  # text, dates) contain nothing to escape. One regex test is orders of magnitude
  # cheaper than walking every character in PowerShell, and the dumper is the
  # hot loop of large dumps (PZFL alone has >250k cells in the sample account).
  if (-not $escapeRegex.IsMatch($Text)) { return $Text }
  $sb = New-Object System.Text.StringBuilder
  foreach ($ch in $Text.ToCharArray()) {
    $code = [int]$ch
    if ($code -eq 34) { [void]$sb.Append('\"') }        # double quote
    elseif ($code -eq 92) { [void]$sb.Append('\\') }    # backslash
    elseif ($code -eq 8) { [void]$sb.Append('\b') }
    elseif ($code -eq 12) { [void]$sb.Append('\f') }
    elseif ($code -eq 10) { [void]$sb.Append('\n') }
    elseif ($code -eq 13) { [void]$sb.Append('\r') }
    elseif ($code -eq 9) { [void]$sb.Append('\t') }
    elseif ($code -lt 32) { [void]$sb.Append('\u' + $code.ToString('x4')) }
    else { [void]$sb.Append($ch) }
  }
  $sb.ToString()
}

function Convert-ValueToJson {
  param($Value)
  if ($null -eq $Value) { return "null" }
  if ($Value -is [System.DBNull]) { return "null" }
  if ($Value -is [bool]) { if ($Value) { return "true" } else { return "false" } }
  if ($Value -is [datetime]) {
    # eCPA JSON convention "/Date(<ms>)/" (a JSON string): ms is the UTC epoch
    # of the wall-clock time stored in Jet. China Standard Time is UTC+8 with
    # no DST, so subtract a fixed 28800000 ms. (Never call ToUniversalTime
    # here: OleDb returns DateTimeKind.Unspecified wall-clock values.)
    $ms = [long](($Value - [datetime]'1970-01-01T00:00:00').TotalMilliseconds) - 28800000L
    return '"/Date(' + $ms.ToString([System.Globalization.CultureInfo]::InvariantCulture) + ')/"'
  }
  if ($Value -is [double] -or $Value -is [single]) {
    return $Value.ToString('R', [System.Globalization.CultureInfo]::InvariantCulture)
  }
  if ($Value -is [sbyte] -or $Value -is [byte] -or $Value -is [int16] -or $Value -is [uint16] -or
      $Value -is [int] -or $Value -is [uint32] -or $Value -is [long] -or $Value -is [uint64] -or
      $Value -is [decimal]) {
    return $Value.ToString([System.Globalization.CultureInfo]::InvariantCulture)
  }
  return '"' + (Escape-JsonString ([string]$Value)) + '"'
}

# PROJECT RULE: Mode=Read is mandatory -- Jet/ACE defaults to READ-WRITE and
# rewrites pages on open/close (measured 2026-11-20: 42,260 bytes rewritten
# in a 6.6 MB .ecpa source ledger); Mode=Read keeps the source byte-identical.
$connStr = "Provider=Microsoft.ACE.OLEDB.12.0;Data Source=" + $DbPath +
  ";Mode=Read;Persist Security Info=false;Jet OLEDB:Database Password=" + $dbPassword + ";"
$conn = New-Object System.Data.OleDb.OleDbConnection($connStr)
try { $conn.Open() } catch {
  [Console]::Error.WriteLine("OPEN-FAIL: " + $_.Exception.Message)
  exit 1
}

try {
  if ($ListTables) {
    $schema = $conn.GetSchema("Tables")
    foreach ($r in $schema.Rows) {
      if ([string]$r["TABLE_TYPE"] -eq "TABLE") { Write-Output ([string]$r["TABLE_NAME"]) }
    }
    exit 0
  }

  if ([string]::IsNullOrEmpty($OutDir) -or [string]::IsNullOrEmpty($Tables)) {
    [Console]::Error.WriteLine("USAGE-FAIL: OutDir and Tables are required in dump mode")
    exit 1
  }
  New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
  $tableList = $Tables.Split(',') | Where-Object { $_ -ne "" } | ForEach-Object { $_.Trim() }
  # Parse per-table column projections "T1:c1,c2;T2:c3" into a hashtable.
  $projByTable = @{}
  foreach ($group in ($Columns.Split(';') | Where-Object { $_ -ne "" })) {
    $sep = $group.IndexOf(':')
    if ($sep -lt 1) { continue }
    $tname = $group.Substring(0, $sep).Trim()
    $colList = $group.Substring($sep + 1).Split(',') |
      Where-Object { $_ -ne "" } | ForEach-Object { $_.Trim() }
    if ($tname -and $colList.Count -gt 0) { $projByTable[$tname] = $colList }
  }
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  foreach ($t in $tableList) {
    $cmd = $conn.CreateCommand()
    $adapter = New-Object System.Data.OleDb.OleDbDataAdapter($cmd)
    $dt = New-Object System.Data.DataTable
    $projected = $false
    $cols = $projByTable[$t]
    if ($cols) {
      # Column names come from a fixed ASCII whitelist supplied by the caller;
      # each is []-quoted so reserved words / spaces cannot break the statement.
      $quoted = ($cols | ForEach-Object { "[" + $_ + "]" }) -join ","
      $cmd.CommandText = "SELECT " + $quoted + " FROM [" + $t + "]"
      try {
        [void]$adapter.Fill($dt)
        $projected = $true
      } catch {
        # A projection that cannot be resolved must NOT lose data: fall back to
        # SELECT * and report it on stderr so the caller can see the slowdown.
        $dt = New-Object System.Data.DataTable
        [Console]::Error.WriteLine("COLPROJ-FALLBACK " + $t + ": " + $_.Exception.Message)
      }
    }
    if (-not $projected) {
      $cmd.CommandText = "SELECT * FROM [" + $t + "]"
      [void]$adapter.Fill($dt)
    }
    # Precompute JSON key prefixes once per table (was rebuilt for every cell),
    # and read each row via ItemArray (one call per row instead of one per cell).
    $columnCount = $dt.Columns.Count
    $keyPrefixes = New-Object string[] $columnCount
    for ($i = 0; $i -lt $columnCount; $i++) {
      $keyPrefixes[$i] = '"' + (Escape-JsonString $dt.Columns[$i].ColumnName) + '":'
    }
    $outPath = Join-Path $OutDir ($t + ".jsonl")
    $sw = New-Object System.IO.StreamWriter($outPath, $false, $utf8NoBom)
    try {
      foreach ($row in $dt.Rows) {
        $values = $row.ItemArray
        $sb = New-Object System.Text.StringBuilder
        for ($i = 0; $i -lt $values.Length; $i++) {
          if ($i -gt 0) { [void]$sb.Append(',') }
          [void]$sb.Append($keyPrefixes[$i])
          [void]$sb.Append((Convert-ValueToJson $values[$i]))
        }
        $sw.WriteLine('{' + $sb.ToString() + '}')
      }
    } finally { $sw.Close() }
    $colNames = (0..($columnCount - 1) | ForEach-Object { $dt.Columns[$_].ColumnName }) -join ","
    Write-Output ("DUMPED " + $t + " rows=" + $dt.Rows.Count + " cols=" + $colNames)
  }
} catch {
  [Console]::Error.WriteLine("DUMP-FAIL: " + $_.Exception.Message)
  exit 1
} finally {
  $conn.Close()
}
exit 0
