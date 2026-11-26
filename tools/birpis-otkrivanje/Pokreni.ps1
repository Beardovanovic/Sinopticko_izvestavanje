<#
.SYNOPSIS
  Otkrivanje veze sa BIRPIS-om: podešavanja na ovom računaru (deo 1) i struktura HL7 poruka iz fajlova (deo 2).
  Samo čita. Ne menja ništa i ne otvara mrežne veze. Podaci o pacijentima su uvek maskirani.

.EXAMPLE
  .\Pokreni.ps1
  .\Pokreni.ps1 -Deo 2 -PorukeFolderi 'D:\LIS\hl7log' -BezPitanja
  .\Pokreni.ps1 -Deo 3 -KonfigFolderi 'C:\Program Files\LIS' -PorukeFolderi 'D:\LIS\poruke' -Snimci 'C:\snimak\birpis.pcapng'
#>
param(
    [ValidateSet('1', '2', '3')][string]$Deo,
    [string[]]$KonfigFolderi,
    [string[]]$PorukeFolderi,
    [string[]]$Snimci,
    [string]$Izlaz,
    [string]$KljucneReci,
    [switch]$BezFolderaPrograma,
    [switch]$BezPitanja
)

$ErrorActionPreference = 'Continue'
Import-Module (Join-Path $PSScriptRoot 'BirpisOtkrivanje.psm1') -Force -DisableNameChecking

function Split-List { param([string]$s) return @($s -split ';' | ForEach-Object { $_.Trim().Trim('"') } | Where-Object { $_ }) }

Write-Host ''
Write-Host 'Sinoptik - otkrivanje veze sa BIRPIS-om (samo čitanje, podaci o pacijentima se maskiraju)' -ForegroundColor Cyan
Write-Host 'Pokretati samo uz odobrenje i znanje IT službe, na računaru koji je IT odredio.'
Write-Host ''

if (-not $Deo) {
    if ($BezPitanja) { $Deo = '3' } else {
        Write-Host '  1 - Podešavanja na ovom računaru (portovi, servisi, programi, fajlovi podešavanja)'
        Write-Host '  2 - Struktura HL7 poruka iz foldera poruka/logova (ili pcap snimka)'
        Write-Host '  3 - Oba'
        $Deo = (Read-Host 'Izbor [3]').Trim()
        if (@('1', '2', '3') -notcontains $Deo) { $Deo = '3' }
    }
}

if (-not $BezPitanja) {
    if (($Deo -eq '1' -or $Deo -eq '3') -and -not $KonfigFolderi) {
        $KonfigFolderi = Split-List (Read-Host 'Folderi sa podešavanjima LIS-a, apoteke ili interfejsa (odvojiti sa ;, Enter = samo folderi pronađenih programa)')
    }
    if (($Deo -eq '2' -or $Deo -eq '3') -and -not $PorukeFolderi -and -not $Snimci) {
        $PorukeFolderi = Split-List (Read-Host 'Folder sa HL7 porukama ili logovima interfejsa (odvojiti sa ;)')
        $Snimci = Split-List (Read-Host 'Snimak mrežnog saobraćaja .pcap/.pcapng koji je napravio IT (Enter = nema)')
    }
}

if (-not $KljucneReci) { $KljucneReci = Join-Path $PSScriptRoot 'kljucne_reci.txt' }
if (-not $Izlaz) { $Izlaz = Join-Path $PSScriptRoot ('izvestaj_' + (Get-Date -Format 'yyyyMMdd_HHmmss')) }
$izlazPun = [System.IO.Path]::GetFullPath($Izlaz)

# izveštaj se nikad ne piše u ulazni folder
foreach ($f in @($PorukeFolderi) + @($KonfigFolderi)) {
    if (-not $f) { continue }
    try { $fp = [System.IO.Path]::GetFullPath($f).TrimEnd('\', '/') } catch { continue }
    if ($izlazPun.StartsWith($fp + [System.IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase) -or $izlazPun -ieq $fp) {
        Write-Host "Folder za izveštaj ne sme biti unutar ulaznog foldera ($f). Izaberite drugi -Izlaz." -ForegroundColor Red
        exit 2
    }
}

$disc = $null
$anal = $null
if ($Deo -eq '1' -or $Deo -eq '3') {
    Write-Host 'Deo 1: podešavanja...'
    $kw = Get-Keywords $KljucneReci
    $disc = Invoke-SettingsDiscovery -Keywords $kw -Folders $KonfigFolderi -IncludeProgramFolders:(-not $BezFolderaPrograma)
}
if ($Deo -eq '2' -or $Deo -eq '3') {
    if (-not $PorukeFolderi -and -not $Snimci) {
        Write-Host 'Deo 2: nije zadat folder poruka ni snimak, preskačem.' -ForegroundColor Yellow
    } else {
        Write-Host 'Deo 2: analiza poruka...'
        $anal = Invoke-MessageAnalysis -Folders $PorukeFolderi -Captures $Snimci
        Write-Host ("  poruka: {0}, vrsta poruka: {1}" -f $anal.Messages, $anal.Types.Count)
    }
}

$r = Write-BirpisReport -Folder $izlazPun -Discovery $disc -Analysis $anal
Write-Host ''
Write-Host "Izveštaj je upisan u: $($r.Folder)" -ForegroundColor Green
Write-Host '  izvestaj.txt (pregled), izvestaj.json (za izradu veze u Sinoptiku), uzorci_maskirani.txt'
if ($r.Removed -gt 0) { Write-Host "  Završna provera je uklonila $($r.Removed) reči koje liče na podatke o pacijentu." -ForegroundColor Yellow }
Write-Host 'Pre nego što izveštaj napusti bolnicu, pregledajte ga zajedno sa IT službom.'
exit 0
