# Daily job scrape + archive the HTML report (Windows).
#
# This is the cross-platform counterpart to run_daily.sh. Run it manually:
#   powershell -ExecutionPolicy Bypass -File "run_daily.ps1"
# or wire it into Task Scheduler (see the README "Scheduling" section).
#
# Each run is saved into its own dated folder under $OutDir:
#   $OutDir\YYYY-MM-DD\JobReport_YYYY-MM-DD.html  (+ .json, + run.log)
# and a top-level latest.html always points at the most recent run.
#
# Adjust $Python and $OutDir below for your machine.

$ErrorActionPreference = "Continue"

$Python = "python"                                  # or a full path / venv python.exe
$Repo   = $PSScriptRoot                             # this script sits at the repo root
$OutDir = Join-Path $env:USERPROFILE "job-scraper-reports"
$Stamp  = Get-Date -Format "yyyy-MM-dd"
$RunDir = Join-Path $OutDir $Stamp                  # per-day folder

New-Item -ItemType Directory -Force -Path $RunDir | Out-Null
$Log = Join-Path $RunDir "run.log"
"==== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') starting ====" | Out-File -FilePath $Log -Append -Encoding utf8

Set-Location $Repo
& $Python -m job_scraper *>> $Log

# The app writes a dated report per run under output\reports\; grab the newest.
$srcHtml = Get-ChildItem (Join-Path $Repo "output\reports") -Filter "report_*.html" -ErrorAction SilentlyContinue |
           Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
$srcJson = Get-ChildItem (Join-Path $Repo "output") -Filter "last_run_*.json" -ErrorAction SilentlyContinue |
           Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName

if ($srcHtml -and (Test-Path $srcHtml)) {
    Copy-Item $srcHtml (Join-Path $RunDir "JobReport_$Stamp.html") -Force
    Copy-Item $srcHtml (Join-Path $OutDir "latest.html") -Force      # top-level shortcut
    "saved $Stamp\JobReport_$Stamp.html" | Out-File -FilePath $Log -Append -Encoding utf8
} else {
    "WARNING: no report_*.html found - scrape may have failed (see above)" | Out-File -FilePath $Log -Append -Encoding utf8
}
if ($srcJson -and (Test-Path $srcJson)) { Copy-Item $srcJson (Join-Path $RunDir "JobReport_$Stamp.json") -Force }

"==== done ====" | Out-File -FilePath $Log -Append -Encoding utf8
