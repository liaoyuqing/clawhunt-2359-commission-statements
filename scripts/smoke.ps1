# End-to-end smoke test against a real uvicorn process on 127.0.0.1:8099.
# Usage (PowerShell 5.1):
#   $env:COMMISSION_DATABASE_URL = "<postgres url>"
#   powershell -ExecutionPolicy Bypass -File scripts\smoke.ps1
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo ".venv\Scripts\python.exe"
$port = 8099
$base = "http://127.0.0.1:$port"
$api = "$base/api/admin/commission"
$org = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
$actor = "11111111-1111-1111-1111-111111111111"
$mgr = "33333333-3333-3333-3333-333333333333"
$fin = "44444444-4444-4444-4444-444444444444"
$mh = @{ "X-Actor-Id" = $mgr; "X-Actor-Roles" = "commission_manager"; "X-Org-Id" = $org }
$fh = @{ "X-Actor-Id" = $fin; "X-Actor-Roles" = "finance"; "X-Org-Id" = $org }
$sh = @{ "X-Actor-Id" = $actor; "X-Actor-Roles" = "salesperson"; "X-Org-Id" = $org }

if (-not $env:COMMISSION_DATABASE_URL) { throw "COMMISSION_DATABASE_URL is not set" }
$env:COMMISSION_SCHEDULER_ENABLED = "false"

Write-Host "starting uvicorn on port $port"
$log = Join-Path $repo "docs\checks\uvicorn.log"
$proc = Start-Process -FilePath $python -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$port") -WorkingDirectory $repo -PassThru -RedirectStandardOutput $log -RedirectStandardError "$log.err" -WindowStyle Hidden
try {
    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $health = Invoke-RestMethod -Uri "$base/healthz" -Method Get -TimeoutSec 2
            $ready = $true
            break
        } catch { }
    }
    if (-not $ready) { throw "server did not become ready" }
    Write-Host ("healthz: " + ($health | ConvertTo-Json -Compress))

    $period = "2031-05"
    $body = @{ salesperson_id = $actor; period = $period; amount_cents = 250000; status = "effective" } | ConvertTo-Json
    $rec = Invoke-RestMethod -Uri "$api/records" -Method Post -Headers $mh -ContentType "application/json" -Body $body
    Write-Host ("record: id=" + $rec.id + " amount_cents=" + $rec.amount_cents + " status=" + $rec.status)

    $gen = Invoke-RestMethod -Uri "$api/statements/generate" -Method Post -Headers $mh -ContentType "application/json" -Body (@{ period = $period } | ConvertTo-Json)
    $st = $gen.created[0]
    Write-Host ("statement: id=" + $st.id + " total=" + $st.total_cents + " payable=" + $st.payable_cents + " carry_over=" + $st.carry_over_cents)

    $sent = Invoke-RestMethod -Uri "$api/statements/$($st.id)/send" -Method Post -Headers $mh -ContentType "application/json" -Body "{}"
    Write-Host ("send: status=" + $sent.status + " due_at=" + $sent.due_at)
    $conf = Invoke-RestMethod -Uri "$api/statements/$($st.id)/confirm" -Method Post -Headers $sh -ContentType "application/json" -Body "{}"
    Write-Host ("confirm: status=" + $conf.status)
    $appr = Invoke-RestMethod -Uri "$api/statements/$($st.id)/approve" -Method Post -Headers $mh -ContentType "application/json" -Body "{}"
    Write-Host ("approve: status=" + $appr.status)
    $lock = Invoke-RestMethod -Uri "$api/statements/$($st.id)/lock" -Method Post -Headers $fh -ContentType "application/json" -Body "{}"
    Write-Host ("lock: status=" + $lock.status)

    $detail = Invoke-RestMethod -Uri "$api/statements/$($st.id)" -Method Get -Headers $mh
    Write-Host ("detail: records=" + $detail.records.Count + " events=" + $detail.events.Count + " status=" + $detail.status)
    Write-Host ("events: " + (($detail.events | ForEach-Object { $_.action }) -join ","))

    $recalc = Invoke-RestMethod -Uri "$api/records/recalculate" -Method Post -Headers $mh -ContentType "application/json" -Body (@{ salesperson_id = $actor; period = $period; amount_cents = -1000 } | ConvertTo-Json)
    Write-Host ("recalculate locked " + $period + ": target=" + $recalc.target_period + " redirected=" + $recalc.redirected)
    Write-Host "SMOKE OK"
} finally {
    if ($proc -and -not $proc.HasExited) { Stop-Process -Id $proc.Id -Force }
    if (Test-Path "$log.err") { Write-Host "server stderr tail:"; Get-Content "$log.err" -Tail 5 }
}
