# ntp_offset_log.ps1 -- run in PowerShell on the NINA PC while you observe (untested)
# Appends one row per minute to C:\Users\CAS\moeller-code\timings\offet-logs\ntp_offsets.csv
# Columns: utc, remote, stratum, reach, delay_ms, offset_ms, jitter_ms
# offset_ms = time server (the Pi) minus this PC. Positive = PC is behind.
# A row with remote "none" means ntpd had no selected server at that moment.
$out = "C:\Users\CAS\moeller-code\timings\offet-logs\ntp_offsets.csv"
New-Item -ItemType Directory -Force -Path (Split-Path $out) | Out-Null
if (-not (Test-Path $out)) { "utc,remote,stratum,reach,delay_ms,offset_ms,jitter_ms" | Out-File $out -Encoding ascii }
while ($true) {
  $lines = & ntpq -pn 2>$null
  $sel = $lines | Where-Object { $_ -match '^\*' } | Select-Object -First 1
  $utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ")
  if ($sel) {
    $f = ($sel.Substring(1) -split '\s+') | Where-Object { $_ }
    "$utc,$($f[0]),$($f[2]),$($f[6]),$($f[7]),$($f[8]),$($f[9])" | Add-Content $out -Encoding ascii
  } else {
    "$utc,none,,,,," | Add-Content $out -Encoding ascii
  }
  Start-Sleep -Seconds 60
}
