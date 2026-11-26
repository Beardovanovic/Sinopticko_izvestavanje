# Testovi alata za otkrivanje veze sa BIRPIS-om (Windows PowerShell 5.1, bez Pester-a).
# Pokretanje: powershell -NoProfile -ExecutionPolicy Bypass -File tools\birpis-otkrivanje\testovi.ps1
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'BirpisOtkrivanje.psm1') -Force -DisableNameChecking

$script:n = 0
$script:pad = 0
function Check { param([bool]$Ok, [string]$Opis)
    $script:n++
    if ($Ok) { Write-Host "  ok   $Opis" } else { $script:pad++; Write-Host "  PAD  $Opis" -ForegroundColor Red }
}

# ---------- podaci ----------
$oru = @(
    'MSH|^~\&|LIS|BOLNICA|BIRPIS|SRC|20261126100000||ORU^R01^ORU_R01|MSG0001|P|2.5|||||8859/2',
    'PID|1||1234567^^^BOLNICA^MR||Petrovic^Marko||19900101|M|||Ulica 5^^Novi Sad||0641234567|||||||0101990710123',
    'PV1|1|I|HIR^12^3',
    'ORC|RE|ORD123^LIS|PH456^PAT||CM',
    'OBR|1|ORD123^LIS|PH456^PAT|88305^Patohistologija^L|||20261126',
    'NTE|1||Napomena za Jovanku',
    'OBX|1|TX|DG^Dijagnoza^L||Pacijentkinja Jovanka ima karcinom||||||F',
    'OBX|2|CWE|ICDO^Morfologija^L||8500/3^Duktalni karcinom^ICDO3||||||F',
    'OBX|3|ED|PDF^Izvestaj^L||^AP^PDF^Base64^JVBERi0xLjQKJcfsj6IKNSAwIG9iago8PC9MZW5ndGg||||||F'
) -join "`r"
$ack = @(
    'MSH|^~\&|BIRPIS|SRC|LIS|BOLNICA|20261126100001||ACK^R01^ACK|ACK0001|P|2.5',
    'MSA|AA|MSG0001'
) -join "`r"
$tajno = @('Petrovic', 'Marko', '1234567', '0101990710123', 'Jovanka', 'Jovanku', 'JVBERi0xLjQK', '19900101', '0641234567', 'Ulica', 'ORD123', 'PH456')

function Test-NoSecrets { param([string]$Text, [string]$Opis)
    $nadjeno = @($tajno | Where-Object { $Text.IndexOf($_, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    Check ($nadjeno.Count -eq 0) "$Opis ne sadrži podatke o pacijentu $(if ($nadjeno.Count) { '(nađeno: ' + ($nadjeno -join ', ') + ')' })"
}

Write-Host 'Oblik vrednosti'
Check ((Get-ValueShape '0101990710123') -eq '<9:13>') 'JMBG -> <9:13>'
Check ((Get-ValueShape 'Petrović') -eq '<A:8>') 'ime -> <A:8>'
Check ((Get-ValueShape 'AB12') -eq '<X:4>') 'mešovito -> <X:4>'
Check ((Get-FieldShape 'Petrovic^Marko' ([char[]]@('~', '^', '&'))) -eq '<A:8>^<A:5>') 'separatori ostaju'

Write-Host 'Rastavljanje i maskiranje'
$m = ConvertFrom-Hl7Message $oru
Check ($null -ne $m) 'poruka je prepoznata'
Check ($m.Type -eq 'ORU^R01' -and $m.Structure -eq 'ORU_R01' -and $m.Version -eq '2.5') 'MSH-9 i MSH-12'
Check ($m.Segments.Count -eq 9) 'broj segmenata'
Check ($m.Terminator -eq 'CR') 'kraj segmenta CR'
$mask = Protect-Hl7Message $m
Test-NoSecrets $mask 'maskirana poruka'
Check ($mask.Contains('MSH|^~\&|LIS|BOLNICA|BIRPIS|SRC|')) 'MSH aplikacije i ustanove ostaju'
Check ($mask.Contains('ORU^R01^ORU_R01')) 'vrsta poruke ostaje'
Check ($mask.Contains('<9:7>^^^BOLNICA^MR')) 'PID-3: ko izdaje broj i vrsta broja ostaju, broj se maskira'
Check ($mask.Contains('8500/3^Duktalni karcinom^ICDO3')) 'kodirana OBX vrednost ostaje'
Check ($mask.Contains('^AP^PDF^Base64^<X:')) 'ED: vrsta podatka ostaje, sadržaj PDF-a se maskira'
Check ($mask.Contains('88305^Patohistologija^L')) 'OBR-4 ostaje'
Check ($mask.Contains('PV1|<9:1>|I|')) 'PV1-2 klasa pacijenta ostaje'
Check ($mask.Contains('<X:6>^LIS')) 'OBR-2: broj maskiran, aplikacija ostaje'

Write-Host 'Izdvajanje poruka'
$log = "2026-11-26 10:00:00 INFO primljeno`r`n" + ($oru -replace "`r", "`r`n") + "`r`n2026-11-26 10:00:01 INFO poslato`r`n" + ($ack -replace "`r", "`r`n") + "`r`nkraj"
$msgs = Split-Hl7Text $log
Check ($msgs.Count -eq 2) "log sa dve poruke ($($msgs.Count))"
Check ((ConvertFrom-Hl7Message $msgs[0]).Segments.Count -eq 9) 'prva poruka iz loga ima sve segmente'
$log2 = '10:00 RX: ' + ($oru -replace "`r", '\r')
$m2 = Split-Hl7Text $log2
Check ($m2.Count -eq 1 -and (ConvertFrom-Hl7Message $m2[0]).Segments.Count -eq 9) 'log sa \r kao tekstom'

$u8 = New-Object System.Text.UTF8Encoding($false)
function Get-Mllp { param([string]$t) return [byte[]](@([byte]0x0B) + $u8.GetBytes($t) + @([byte]0x1C, [byte]0x0D)) }
$mllp = [byte[]]((Get-Mllp $oru) + (Get-Mllp $ack))
$fr = Find-MllpFrames $mllp
Check ($fr.Count -eq 2) 'dva MLLP okvira'
$r = Get-Hl7FromBytes $mllp
Check ($r.Messages.Count -eq 2 -and $r.MllpEndCR -eq 2) 'poruke iz MLLP okvira'
$cp = [System.Text.Encoding]::GetEncoding(1250).GetBytes('MSH|^~\&|A|B|C|D|20260101||ADT^A01|1|P|2.3' + "`r" + 'PID|1||1||Šećerović^Đorđe')
$d = Get-TextFromBytes $cp
Check ($d.Encoding -like 'Windows-1250*' -and $d.Text.Contains('Šećerović')) 'Windows-1250 se prepoznaje'

Write-Host 'Snimak (pcap i pcapng)'
function BE16 { param([int]$v) return [byte[]]@([byte](($v -shr 8) -band 0xFF), [byte]($v -band 0xFF)) }
function BE32 { param([long]$v) return [byte[]]@([byte](($v -shr 24) -band 0xFF), [byte](($v -shr 16) -band 0xFF), [byte](($v -shr 8) -band 0xFF), [byte]($v -band 0xFF)) }
function LE32 { param([long]$v) return [byte[]]@([byte]($v -band 0xFF), [byte](($v -shr 8) -band 0xFF), [byte](($v -shr 16) -band 0xFF), [byte](($v -shr 24) -band 0xFF)) }
function LE16 { param([int]$v) return [byte[]]@([byte]($v -band 0xFF), [byte](($v -shr 8) -band 0xFF)) }
function New-Packet { param([byte[]]$Src, [byte[]]$Dst, [int]$Sp, [int]$Dp, [long]$Seq, [byte[]]$Data)
    $tcp = [byte[]]((BE16 $Sp) + (BE16 $Dp) + (BE32 $Seq) + (BE32 0) + [byte[]]@(0x50, 0x18, 0xFF, 0xFF, 0, 0, 0, 0))
    $ipLen = 20 + $tcp.Length + $Data.Length
    $ip = [byte[]](@([byte]0x45, [byte]0) + (BE16 $ipLen) + [byte[]]@(0, 0, 0x40, 0, 64, 6, 0, 0) + $Src + $Dst)
    $eth = [byte[]](@([byte]0, 1, 2, 3, 4, 5, 0, 1, 2, 3, 4, 6) + [byte[]]@(0x08, 0x00))
    return [byte[]]($eth + $ip + $tcp + $Data)
}
$lis = [byte[]]@(10, 0, 0, 5); $his = [byte[]]@(10, 0, 0, 9)
$fm = Get-Mllp $oru
$half = [int]($fm.Length / 2)
$p1 = New-Packet $lis $his 50000 2575 1000 ([byte[]]$fm[0..($half - 1)])
$p2 = New-Packet $lis $his 50000 2575 (1000 + $half) ([byte[]]$fm[$half..($fm.Length - 1)])
$p3 = New-Packet $his $lis 2575 50000 7000 (Get-Mllp $ack)
$pk = @($p2, $p1, $p3)    # namerno van reda

$pcap = New-Object System.Collections.Generic.List[byte]
$pcap.AddRange([byte[]](@([byte]0xD4, 0xC3, 0xB2, 0xA1) + (LE16 2) + (LE16 4) + (LE32 0) + (LE32 0) + (LE32 65535) + (LE32 1)))
foreach ($p in $pk) { $pcap.AddRange([byte[]]((LE32 0) + (LE32 0) + (LE32 $p.Length) + (LE32 $p.Length))); $pcap.AddRange([byte[]]$p) }
$streams = Get-CaptureStreams $pcap.ToArray()
Check ($streams.Count -eq 2) "pcap: dva TCP toka ($($streams.Count))"
$st = New-AnalysisState
Add-CaptureContent $st $pcap.ToArray() 'test.pcap'
Check ($st.Messages -eq 2) "pcap: dve poruke posle slaganja segmenata ($($st.Messages))"
Check (@($st.Streams | Where-Object { $_.Tok -eq '10.0.0.5:50000 > 10.0.0.9:2575' }).Count -eq 1) 'pcap: tok LIS -> BIRPIS sa adresom i portom'

$ng = New-Object System.Collections.Generic.List[byte]
$ng.AddRange([byte[]](@([byte]0x0A, 0x0D, 0x0D, 0x0A) + (LE32 28) + [byte[]]@(0x4D, 0x3C, 0x2B, 0x1A, 1, 0, 0, 0, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF) + (LE32 28)))
$ng.AddRange([byte[]]((LE32 1) + (LE32 20) + (LE16 1) + (LE16 0) + (LE32 0) + (LE32 20)))
foreach ($p in $pk) {
    $popuna = (4 - ($p.Length % 4)) % 4
    $blen = 32 + $p.Length + $popuna
    $ng.AddRange([byte[]]((LE32 6) + (LE32 $blen) + (LE32 0) + (LE32 0) + (LE32 0) + (LE32 $p.Length) + (LE32 $p.Length)))
    $ng.AddRange([byte[]]$p)
    for ($i = 0; $i -lt $popuna; $i++) { $ng.Add(0) }
    $ng.AddRange([byte[]](LE32 $blen))
}
$st2 = New-AnalysisState
Add-CaptureContent $st2 $ng.ToArray() 'test.pcapng'
Check ($st2.Messages -eq 2) "pcapng: dve poruke ($($st2.Messages))"

Write-Host 'Podešavanja i lozinke'
$cs = Protect-SecretText 'Server=10.1.1.5;Port=2575;User Id=sa;Password=Tajna123;'
Check (-not $cs.Contains('Tajna123') -and $cs.Contains('10.1.1.5') -and -not $cs.Contains('=sa;')) "connection string ($cs)"
Check (-not (Protect-SecretText 'http://ana:lozinka1@10.0.0.9/ws').Contains('lozinka1')) 'URL sa lozinkom'
Check (-not (Protect-SecretText 'lis.exe -port 2575 -password Tajna9').Contains('Tajna9')) 'komandna linija'
Check (-not (Protect-SecretText 'Bearer abcdefghijklmnopqrstuvwxyz0123456789ABCD').Contains('abcdefghijklmnop')) 'dug token'

$ini = Find-ConfigEntries "[HL7]`r`nHost=10.0.0.5`r`nPort=2575`r`nPassword=abc`r`nColor=blue`r`n; Host=komentar" '.ini'
Check (@($ini | Where-Object { $_.Kljuc -eq 'Host' -and $_.Vrednost -eq '10.0.0.5' }).Count -eq 1) 'ini: Host'
Check (@($ini | Where-Object { $_.Kljuc -eq 'Port' -and $_.Vrednost -eq '2575' }).Count -eq 1) 'ini: Port'
Check (@($ini | Where-Object { $_.Kljuc -eq 'Password' -and $_.Vrednost -eq '<sakriveno>' }).Count -eq 1) 'ini: lozinka sakrivena'
Check (@($ini | Where-Object { $_.Kljuc -eq 'Color' }).Count -eq 0) 'ini: nebitan ključ izostavljen'
Check ($ini.Count -eq 3) 'ini: komentar preskočen'
$xml = Find-ConfigEntries ("<configuration><appSettings>`r`n<add key=""BirpisHost"" value=""10.0.0.7"" />`r`n<add key=""ApiToken"" value=""tajni"" />`r`n</appSettings>`r`n<connectionStrings><add name=""Baza"" connectionString=""Data Source=srv;User Id=lis;Password=Xy9;"" /></connectionStrings>`r`n<Port>2575</Port></configuration>") '.config'
Check (@($xml | Where-Object { $_.Kljuc -eq 'BirpisHost' -and $_.Vrednost -eq '10.0.0.7' }).Count -eq 1) 'xml: appSettings'
Check (@($xml | Where-Object { $_.Kljuc -eq 'ApiToken' -and $_.Vrednost -eq '<sakriveno>' }).Count -eq 1) 'xml: token sakriven'
Check (@($xml | Where-Object { $_.Kljuc -eq 'Port' -and $_.Vrednost -eq '2575' }).Count -eq 1) 'xml: element'
Check (-not (($xml | ForEach-Object { $_.Vrednost }) -join ' ').Contains('Xy9')) 'xml: lozinka iz connection string-a sakrivena'
$js = Find-ConfigEntries '{"hl7": {"host": "birpis.local", "port": 2575, "token": "xyz", "boja": "plava"}}' '.json'
Check (@($js | Where-Object { $_.Kljuc -eq 'host' -and $_.Vrednost -eq 'birpis.local' }).Count -eq 1) 'json: host'
Check (@($js | Where-Object { $_.Kljuc -eq 'token' -and $_.Vrednost -eq '<sakriveno>' }).Count -eq 1) 'json: token sakriven'
Check (@($js | Where-Object { $_.Kljuc -eq 'boja' }).Count -eq 0) 'json: nebitan ključ izostavljen'
Check ((Test-Keyword 'C:\Program Files\SRC\Birpis21\his.exe' @('BIRPIS21'))) 'ključna reč u putanji'
Check (-not (Test-Keyword 'English Publisher' @('LIS'))) 'ključna reč se poklapa samo kao cela reč'

Write-Host 'Završna zaštita'
$set = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
[void]$set.Add('Petrovic')
$rr = Remove-SensitiveTokens 'pacijent Petrovic, Petrovicka' $set
Check ($rr.Text -eq 'pacijent <uklonjeno>, Petrovicka' -and $rr.Removed -eq 1) 'cela reč se uklanja'

Write-Host 'Ceo tok (Pokreni.ps1, bez pitanja)'
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('birpis_test_' + [guid]::NewGuid().ToString('N'))
$in = Join-Path $tmp 'poruke'; $cfg = Join-Path $tmp 'podesavanja'; $out = Join-Path $tmp 'izvestaj'
[void](New-Item -ItemType Directory -Path $in, $cfg -Force)
[System.IO.File]::WriteAllText((Join-Path $in 'Petrovic_Marko.hl7'), ($oru + "`r`n`r`n" + $ack), $u8)
[System.IO.File]::WriteAllText((Join-Path $in 'interfejs.log'), $log, $u8)
[void](New-Item -ItemType Directory -Path (Join-Path $in 'ulaz') -Force)
[System.IO.File]::WriteAllBytes((Join-Path $in 'ulaz\mllp.bin'), $mllp)
[System.IO.File]::WriteAllBytes((Join-Path $in 'snimak.pcap'), $pcap.ToArray())
[System.IO.File]::WriteAllText((Join-Path $cfg 'lis.ini'), "[BIRPIS]`r`nHost=10.0.0.9`r`nPort=2575`r`nLozinka=TajnaLozinka77`r`nInputFolder=\\srv\hl7\in`r`nTestServer=10.0.0.99`r`n", $u8)
try {
    $ps = Join-Path $PSHOME 'powershell.exe'
    & $ps -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'Pokreni.ps1') -Deo 3 -PorukeFolderi $in -KonfigFolderi $cfg -Izlaz $out -BezPitanja -BezFolderaPrograma | Out-Host
    Check ($LASTEXITCODE -eq 0) "izlazni kod 0 ($LASTEXITCODE)"
    foreach ($f in 'izvestaj.txt', 'izvestaj.json', 'uzorci_maskirani.txt') {
        $p = Join-Path $out $f
        Check (Test-Path -LiteralPath $p) "$f postoji"
        if (Test-Path -LiteralPath $p) {
            $t = [System.IO.File]::ReadAllText($p)
            Test-NoSecrets $t $f
            Check (-not $t.Contains('TajnaLozinka77')) "$f nema lozinku iz podešavanja"
        }
    }
    $j = [System.IO.File]::ReadAllText((Join-Path $out 'izvestaj.json')) | ConvertFrom-Json
    Check ($j.deo2_poruke.vrste_poruka.'ORU^R01'.broj -eq 4) "JSON: 4 ORU^R01 poruke (fajl, log, MLLP, snimak) ($($j.deo2_poruke.vrste_poruka.'ORU^R01'.broj))"
    Check ($j.deo2_poruke.vrste_poruka.'ORU^R01'.polja.'PID-5.1'.maskirano -eq $true) 'JSON: PID-5 označeno kao maskirano'
    Check ($null -eq $j.deo2_poruke.vrste_poruka.'ORU^R01'.polja.'PID-5.1'.vrednosti) 'JSON: bez vrednosti za PID-5'
    Check ($j.deo2_poruke.vrste_poruka.'ORU^R01'.polja.'OBX-3.1'.vrednosti.ICDO -eq 4) 'JSON: kodovi OBX-3 su u izveštaju'
    Check (@($j.deo2_poruke.tcp_tokovi).Count -eq 2) 'JSON: tokovi iz snimka'
    $hostE = @($j.deo1_podesavanja.Podesavanja.Fajlovi | ForEach-Object { $_.Stavke } | Where-Object { $_.Kljuc -eq 'Host' })
    Check ($hostE.Count -eq 1 -and $hostE[0].Vrednost -eq '10.0.0.9') 'JSON: Host iz lis.ini'
    $txt = [System.IO.File]::ReadAllText((Join-Path $out 'izvestaj.txt'))
    Check ($j.deo2_poruke.podfolderi_poruka.ulaz -eq 2) "JSON: poruke po podfolderima ($($j.deo2_poruke.podfolderi_poruka.ulaz))"
    Check ($j.deo2_poruke.vrste_poruka.'ORU^R01'.velicina_znakova.max -gt 100) 'JSON: veličina poruke'
    foreach ($pn in 'Odbc', 'DeljeniFolderi', 'ZakazaniZadaci') { Check ($null -ne $j.deo1_podesavanja.PSObject.Properties[$pn]) "JSON: deo 1 ima $pn" }
    $inF = @($j.deo1_podesavanja.Podesavanja.Fajlovi | ForEach-Object { $_.Stavke } | Where-Object { $_.Kljuc -eq 'InputFolder' })
    Check ($inF.Count -eq 1 -and $inF[0].Vrednost -eq '\\srv\hl7\in') 'JSON: folder za fajlove iz podešavanja'
    Check ($txt.Contains('ODGOVORI NA PITANJA IZ PLANA')) 'izveštaj: odgovori na pitanja iz plana'
    Check ($txt.Contains('Deljeni folder / putanja u podešavanjima: lis.ini: InputFolder = \\srv\hl7\in')) 'izveštaj: deljeni folder'
    Check ($txt.Contains('Test okruženje: lis.ini: TestServer = 10.0.0.99')) 'izveštaj: test okruženje'
    Check ($txt -match 'PID-3\.4: popunjeno \d+ puta.*vrednosti: BOLNICA') 'izveštaj: ko izdaje broj pacijenta'
    Check ($txt.Contains('PDF u poruci (OBX tipa ED): da')) 'izveštaj: PDF u poruci'
    Check ($txt.Contains('MLLP okviri')) 'izveštaj: način prenosa'
    Check ($txt.Contains('ORU^R01') -and $txt.Contains('LIS @ BOLNICA  ->  BIRPIS @ SRC')) 'izveštaj: vrsta poruke i smer'
    Check ($txt.Contains('MSG0001') -eq $false) 'izveštaj: kontrolni broj poruke maskiran'

    & $ps -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'Pokreni.ps1') -Deo 2 -PorukeFolderi $in -Izlaz (Join-Path $in 'izv') -BezPitanja | Out-Null
    Check ($LASTEXITCODE -eq 2 -and -not (Test-Path -LiteralPath (Join-Path $in 'izv'))) 'izveštaj se ne piše u ulazni folder'
} finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($script:pad -gt 0) { Write-Host "$($script:pad) od $($script:n) provera nije prošlo." -ForegroundColor Red; exit 1 }
Write-Host "Sve provere su prošle ($($script:n))." -ForegroundColor Green
exit 0
