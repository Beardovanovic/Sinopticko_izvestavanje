# BirpisOtkrivanje.psm1 - alat samo za čitanje: otkrivanje podešavanja postojećih veza (LIS, apoteka -> BIRPIS)
# i analiza strukture HL7 v2 poruka iz fajlova (folder poruka/logova ili pcap/pcapng snimak koji je napravio IT).
# Windows PowerShell 5.1, bez dodatnih modula. Ne menja ništa na računaru i ne otvara mrežne veze.
# Maskiranje podataka o pacijentu je uvek uključeno i ne može se isključiti.

# ======================================================================================
# 1. Maskiranje (oblik vrednosti umesto vrednosti)
# ======================================================================================

# Polja koja se prepisuju neizmenjena (kodovi, vrste poruka, aplikacije). Sve ostalo se zamenjuje oblikom.
$script:KeepFields = @{
    'MSH' = @(1, 2, 3, 4, 5, 6, 8, 9, 11, 12, 15, 16, 17, 18, 19, 20, 21)
    'MSA' = @(1)
    'ERR' = @(1, 2, 3, 4, 5)
    'EVN' = @(1, 4)
    'ORC' = @(1, 5, 6)
    'OBR' = @(4, 11, 15, 24, 25)
    'OBX' = @(1, 2, 3, 4, 6, 8, 11, 17)
    'SPM' = @(1, 4, 7, 8, 11)
    'DG1' = @(1, 2, 3, 6)
    'QPD' = @(1)
    'QAK' = @(2, 3)
    'RCP' = @(1, 2)
    'MFI' = @(1)
    'TXA' = @(2, 3, 17, 19)
    'PV1' = @(2)
}

# Komponente koje se zadržavaju unutar inače maskiranog polja (npr. ko izdaje broj i vrsta identifikatora).
$script:KeepComponents = @{
    'PID.3'  = @(4, 5)
    'PID.2'  = @(4, 5)
    'PV1.19' = @(4, 5)
    'ORC.2'  = @(2, 3, 4)
    'ORC.3'  = @(2, 3, 4)
    'ORC.4'  = @(2, 3, 4)
    'OBR.2'  = @(2, 3, 4)
    'OBR.3'  = @(2, 3, 4)
}

# Vrste OBX vrednosti koje su kodovi (zadržavaju se komponente 1-6; slobodan tekst iza njih se maskira).
$script:CodedTypes = @('CE', 'CWE', 'CNE', 'ID', 'IS')

# Polja čije sirove vrednosti služe samo za završnu proveru da ništa nije procurelo u izveštaj (ostaju u memoriji).
$script:SensitiveFields = @('PID.2', 'PID.3', 'PID.4', 'PID.5', 'PID.6', 'PID.9', 'PID.11', 'PID.13', 'PID.14',
                            'PID.19', 'PID.20', 'NK1.2', 'NK1.4', 'NK1.5', 'GT1.3', 'GT1.5', 'IN1.16', 'PV1.19',
                            'PD1.4', 'MRG.1', 'MRG.7')

function Get-ValueShape {
    <# Oblik jedne nedeljive vrednosti: <9:13> = 13 cifara, <A:24> = tekst od 24 znaka, <X:n> = mešovito. #>
    param([string]$Value)
    if ([string]::IsNullOrEmpty($Value)) { return '' }
    $n = $Value.Length
    if ($Value -match '^\d+$') { return "<9:$n>" }
    if ($Value -match '^[+-]?\d+([.,]\d+)?$') { return "<broj:$n>" }
    if ($Value -match '^[\p{L}\s.''\-]+$') { return "<A:$n>" }
    return "<X:$n>"
}

function Get-FieldShape {
    <# Oblik polja: separatori (~ ^ &) ostaju, svaka vrednost između njih postaje oblik. #>
    param([string]$Field, [char[]]$Delims)
    if ([string]::IsNullOrEmpty($Field)) { return '' }
    $sb = New-Object System.Text.StringBuilder
    $tok = New-Object System.Text.StringBuilder
    foreach ($ch in $Field.ToCharArray()) {
        if ($Delims -contains $ch) {
            [void]$sb.Append((Get-ValueShape $tok.ToString()))
            [void]$tok.Clear()
            [void]$sb.Append($ch)
        } else {
            [void]$tok.Append($ch)
        }
    }
    [void]$sb.Append((Get-ValueShape $tok.ToString()))
    return $sb.ToString()
}

function Get-KeepSpec {
    <# Šta se zadržava u polju: 'all', niz brojeva komponenti, ili $null (sve se maskira). #>
    param([string]$Segment, [int]$Index, [string[]]$Fields)
    if ($Segment -eq 'MSH' -and $Index -le 2) { return 'all' }
    $keep = $script:KeepFields[$Segment]
    if ($null -ne $keep -and ($keep -contains $Index)) { return 'all' }
    if ($Segment -eq 'OBX' -and $Index -eq 5) {
        $vt = ''
        if ($Fields.Length -gt 2 -and $null -ne $Fields[2]) { $vt = $Fields[2].Trim().ToUpper() }
        if ($script:CodedTypes -contains $vt) { return , @(1, 2, 3, 4, 5, 6) }
        if ($vt -eq 'ED' -or $vt -eq 'RP') { return , @(1, 2, 3, 4) }
        return $null
    }
    $ck = $script:KeepComponents["$Segment.$Index"]
    if ($null -ne $ck) { return , $ck }
    return $null
}

function Protect-Components {
    param([string]$Value, [int[]]$Keep, $Msg)
    if ([string]::IsNullOrEmpty($Value)) { return '' }
    $outReps = foreach ($r in $Value.Split($Msg.Rep)) {
        $comps = $r.Split($Msg.Comp)
        $oc = for ($c = 0; $c -lt $comps.Length; $c++) {
            if ($Keep -contains ($c + 1)) { $comps[$c] } else { Get-FieldShape $comps[$c] ([char[]]@($Msg.Sub)) }
        }
        (@($oc) -join [string]$Msg.Comp)
    }
    return (@($outReps) -join [string]$Msg.Rep)
}

function Protect-Hl7Field {
    param([string]$Segment, [int]$Index, [string[]]$Fields, $Msg)
    $v = $Fields[$Index]
    if ([string]::IsNullOrEmpty($v)) { return '' }
    $spec = Get-KeepSpec $Segment $Index $Fields
    if ($spec -is [string] -and $spec -eq 'all') { return $v }
    if ($null -ne $spec) { return (Protect-Components $v ([int[]]$spec) $Msg) }
    return (Get-FieldShape $v ([char[]]@($Msg.Rep, $Msg.Comp, $Msg.Sub)))
}

# ======================================================================================
# 2. Čitanje HL7 poruka
# ======================================================================================

function ConvertFrom-Hl7Message {
    <# Rastavlja jednu HL7 v2 poruku. Polje n segmenta je Fields[n] (i za MSH: Fields[1] = separator polja). #>
    param([string]$Text)
    if ([string]::IsNullOrEmpty($Text)) { return $null }
    $t = $Text.TrimStart([char]0x0B, [char]0xFEFF, ' ', "`t", "`r", "`n")
    if ($t.Length -lt 8 -or -not $t.StartsWith('MSH')) { return $null }
    $fs = $t[3]
    $term = 'CR'
    if ($t.Contains("`r`n")) { $term = 'CRLF' } elseif ($t.Contains("`r")) { $term = 'CR' } elseif ($t.Contains("`n")) { $term = 'LF' }
    $segTexts = @([regex]::Split($t, "\r\n|\r|\n") | Where-Object { $_.Trim().Length -gt 0 })
    $enc = ''
    $p0 = $segTexts[0].Split($fs)
    if ($p0.Length -gt 1) { $enc = $p0[1] }
    $msg = [pscustomobject]@{
        FieldSep = $fs
        Comp = $(if ($enc.Length -ge 1) { $enc[0] } else { [char]'^' })
        Rep  = $(if ($enc.Length -ge 2) { $enc[1] } else { [char]'~' })
        Esc  = $(if ($enc.Length -ge 3) { $enc[2] } else { [char]'\' })
        Sub  = $(if ($enc.Length -ge 4) { $enc[3] } else { [char]'&' })
        EncChars = $enc
        Terminator = $term
        Segments = (New-Object System.Collections.Generic.List[object])
        Type = ''
        Structure = ''
        Version = ''
        Charset = ''
        ControlId = ''
        Raw = $t
    }
    foreach ($s in $segTexts) {
        $s = $s.Trim([char]0x1C, [char]0x0B, "`r", "`n")
        if ($s.Length -lt 3) { continue }
        $parts = $s.Split($fs)
        $name = $parts[0].Trim()
        if ($name -cnotmatch '^[A-Z][A-Z0-9]{2}$') { continue }
        if ($name -eq 'MSH') {
            $f = New-Object string[] ($parts.Length + 1)
            $f[0] = 'MSH'; $f[1] = [string]$fs
            for ($i = 1; $i -lt $parts.Length; $i++) { $f[$i + 1] = $parts[$i] }
        } else {
            $f = [string[]]$parts
            $f[0] = $name
        }
        $msg.Segments.Add([pscustomobject]@{ Name = $name; Fields = $f })
    }
    if ($msg.Segments.Count -eq 0 -or $msg.Segments[0].Name -ne 'MSH') { return $null }
    $msh = $msg.Segments[0].Fields
    $t9 = Get-Hl7FieldValue $msh 9
    $c9 = $t9.Split($msg.Comp)
    $msg.Type = (@($c9[0], $(if ($c9.Length -gt 1) { $c9[1] } else { '' })) -join '^').TrimEnd('^')
    if ($c9.Length -gt 2) { $msg.Structure = $c9[2] }
    $msg.Version = (Get-Hl7FieldValue $msh 12).Split($msg.Comp)[0]
    $msg.Charset = Get-Hl7FieldValue $msh 18
    $msg.ControlId = Get-Hl7FieldValue $msh 10
    return $msg
}

function Get-Hl7FieldValue {
    param([string[]]$Fields, [int]$Index)
    if ($Index -lt $Fields.Length -and $null -ne $Fields[$Index]) { return $Fields[$Index] }
    return ''
}

function Protect-Hl7Message {
    <# Vraća maskiran tekst poruke (segmenti odvojeni novim redom). #>
    param($Msg)
    $fs = [string]$Msg.FieldSep
    $lines = foreach ($seg in $Msg.Segments) {
        $f = $seg.Fields
        $out = New-Object string[] $f.Length
        $out[0] = $f[0]
        for ($i = 1; $i -lt $f.Length; $i++) { $out[$i] = Protect-Hl7Field $seg.Name $i $f $Msg }
        if ($seg.Name -eq 'MSH') {
            if ($out.Length -gt 2) { 'MSH' + $fs + (($out[2..($out.Length - 1)]) -join $fs) } else { 'MSH' + $fs }
        } else {
            $out -join $fs
        }
    }
    return (@($lines) -join "`r`n")
}

function Get-TextFromBytes {
    <# Prepoznaje kodiranje: UTF-8 (sa/bez BOM), UTF-16, inače Windows-1250. #>
    param([byte[]]$Bytes, [int]$Offset = 0, [int]$Count = -1)
    if ($Count -lt 0) { $Count = $Bytes.Length - $Offset }
    if ($Count -le 0) { return [pscustomobject]@{ Text = ''; Encoding = 'prazno' } }
    if ($Count -ge 3 -and $Bytes[$Offset] -eq 0xEF -and $Bytes[$Offset + 1] -eq 0xBB -and $Bytes[$Offset + 2] -eq 0xBF) {
        return [pscustomobject]@{ Text = [System.Text.Encoding]::UTF8.GetString($Bytes, $Offset + 3, $Count - 3); Encoding = 'UTF-8 (BOM)' }
    }
    if ($Count -ge 2 -and $Bytes[$Offset] -eq 0xFF -and $Bytes[$Offset + 1] -eq 0xFE) {
        return [pscustomobject]@{ Text = [System.Text.Encoding]::Unicode.GetString($Bytes, $Offset + 2, $Count - 2); Encoding = 'UTF-16 LE' }
    }
    if ($Count -ge 2 -and $Bytes[$Offset] -eq 0xFE -and $Bytes[$Offset + 1] -eq 0xFF) {
        return [pscustomobject]@{ Text = [System.Text.Encoding]::BigEndianUnicode.GetString($Bytes, $Offset + 2, $Count - 2); Encoding = 'UTF-16 BE' }
    }
    $strict = New-Object System.Text.UTF8Encoding($false, $true)
    try {
        $t = $strict.GetString($Bytes, $Offset, $Count)
        if ($t -notmatch '[^\x00-\x7F]') { return [pscustomobject]@{ Text = $t; Encoding = 'ASCII' } }
        return [pscustomobject]@{ Text = $t; Encoding = 'UTF-8' }
    } catch {
        $t = [System.Text.Encoding]::GetEncoding(1250).GetString($Bytes, $Offset, $Count)
        return [pscustomobject]@{ Text = $t; Encoding = 'Windows-1250 (pretpostavka)' }
    }
}

function Find-MllpFrames {
    <# Pronalazi MLLP okvire <VT> poruka <FS><CR> u nizu bajtova. Vraća listu @{Offset; Length; EndCR}. #>
    param([byte[]]$Bytes)
    $frames = New-Object System.Collections.Generic.List[object]
    $pos = 0
    while ($pos -lt $Bytes.Length) {
        $s = [Array]::IndexOf($Bytes, [byte]0x0B, $pos)
        if ($s -lt 0) { break }
        $e = [Array]::IndexOf($Bytes, [byte]0x1C, $s + 1)
        if ($e -lt 0) { break }
        $next = [Array]::IndexOf($Bytes, [byte]0x0B, $s + 1)
        if ($next -ge 0 -and $next -lt $e) { $pos = $next; continue }   # početak bez kraja: preskoči
        $endCr = ($e + 1 -lt $Bytes.Length -and $Bytes[$e + 1] -eq 0x0D)
        $frames.Add([pscustomobject]@{ Offset = $s + 1; Length = $e - $s - 1; EndCR = $endCr })
        $pos = $e + 1
    }
    return , $frames
}

function Split-Hl7Text {
    <# Izdvaja HL7 poruke iz teksta (fajl poruka ili log u kome su poruke među drugim redovima). #>
    param([string]$Text)
    $result = New-Object System.Collections.Generic.List[string]
    if ([string]::IsNullOrEmpty($Text)) { return , $result }
    # logovi koji pišu kraj segmenta kao "\r" ili "<CR>"
    if ($Text -match '(\\r|<CR>|\[CR\]|<0x0D>)(EVN|PID|PV1|ORC|OBR|OBX|MSA|NTE|SPM|ERR|TXA|QRD|QAK)\W') {
        $Text = [regex]::Replace($Text, '\\r\\n|\\r|<CR><LF>|<CR>|\[CR\]|<0x0D>', "`n")
    }
    $mshRx = New-Object System.Text.RegularExpressions.Regex('MSH(?<fs>[^A-Za-z0-9\s])(?<enc>[^A-Za-z0-9\s]{3,5})\k<fs>')
    $cur = $null
    $fs = $null
    foreach ($line in [regex]::Split($Text, "\r\n|\r|\n")) {
        $m = $mshRx.Match($line)
        if ($m.Success) {
            if ($null -ne $cur) { $result.Add($cur.ToString()) }
            $cur = New-Object System.Text.StringBuilder
            [void]$cur.Append($line.Substring($m.Index).TrimEnd([char]0x1C))
            $fs = $m.Groups['fs'].Value
            continue
        }
        if ($null -eq $cur) { continue }
        $l = $line.Trim([char]0x0B, [char]0x1C)
        if ($l.Trim().Length -eq 0) { continue }
        if ($l.Length -ge 4 -and $l.Substring(0, 3) -cmatch '^[A-Z][A-Z0-9]{2}$' -and [string]$l[3] -eq $fs) {
            [void]$cur.Append("`r").Append($l)
        } else {
            $result.Add($cur.ToString()); $cur = $null
        }
    }
    if ($null -ne $cur) { $result.Add($cur.ToString()) }
    return , $result
}

function Get-Hl7FromBytes {
    <# Poruke iz sadržaja fajla ili TCP toka: prvo MLLP okviri, inače tekst. #>
    param([byte[]]$Bytes)
    $frames = Find-MllpFrames $Bytes
    $msgs = New-Object System.Collections.Generic.List[string]
    $encs = @{}
    $endCr = 0
    if ($frames.Count -gt 0) {
        foreach ($fr in $frames) {
            $d = Get-TextFromBytes $Bytes $fr.Offset $fr.Length
            $encs[$d.Encoding] = 1 + [int]$encs[$d.Encoding]
            if ($fr.EndCR) { $endCr++ }
            foreach ($m in (Split-Hl7Text $d.Text)) { $msgs.Add($m) }
        }
    } else {
        $d = Get-TextFromBytes $Bytes
        $encs[$d.Encoding] = 1
        foreach ($m in (Split-Hl7Text $d.Text)) { $msgs.Add($m) }
    }
    return [pscustomobject]@{ Messages = $msgs; MllpFrames = $frames.Count; MllpEndCR = $endCr; Encodings = $encs }
}

# ======================================================================================
# 3. Statistika strukture
# ======================================================================================

function Get-ValueClass {
    param([string]$v)
    if ($v -match '^\d{8}(\d{2}(\d{2}(\d{2}(\.\d{1,4})?)?)?)?([+-]\d{4})?$') { return 'datum/vreme ili 8+ cifara' }
    if ($v -match '^\d+$') { return 'cifre' }
    if ($v -match '^[+-]?\d+([.,]\d+)?$') { return 'broj' }
    if ($v -match '^<[^>]+>$') { return 'oznaka' }
    if ($v -match '^[\p{L}\s.''\-]+$') { return 'tekst' }
    return 'mešovito'
}

function New-AnalysisState {
    $s = [pscustomobject]@{
        Files = 0
        FilesWithHl7 = 0
        Subfolders = @{}
        Extensions = @{}
        FileEncodings = @{}
        MllpFiles = 0
        MllpFrames = 0
        MllpEndCR = 0
        Messages = 0
        Unparsed = 0
        Types = @{}
        Versions = @{}
        Charsets = @{}
        Terminators = @{}
        EncChars = @{}
        Routes = @{}
        AckCodes = @{}
        AckFor = @{}
        HL7Escapes = 0
        SerbianLetters = @{}
        Streams = (New-Object System.Collections.Generic.List[object])
        Errors = (New-Object System.Collections.Generic.List[string])
        Inputs = (New-Object System.Collections.Generic.List[string])
        ControlIds = (New-Object 'System.Collections.Generic.Dictionary[string,string]')
        PendingAcks = (New-Object System.Collections.Generic.List[object])
        Sensitive = (New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase))
    }
    return $s
}

function Add-Count { param([hashtable]$HT, [string]$Key, [int]$By = 1) if ([string]::IsNullOrEmpty($Key)) { $Key = '(prazno)' }; $HT[$Key] = $By + [int]$HT[$Key] }

function Add-SensitiveTokens {
    param($State, [string]$Value)
    if ([string]::IsNullOrEmpty($Value)) { return }
    foreach ($m in [regex]::Matches($Value, '[\p{L}\p{N}]+')) {
        $t = $m.Value
        if (($t -match '^\d+$' -and $t.Length -ge 6) -or ($t -notmatch '^\d+$' -and $t.Length -ge 3)) {
            if ($State.Sensitive.Count -lt 200000) { [void]$State.Sensitive.Add($t) }
        }
    }
}

function Add-MessageStats {
    param($State, $Msg)
    $State.Messages++
    $type = $Msg.Type
    if ([string]::IsNullOrEmpty($type)) { $type = '(bez MSH-9)' }
    if (-not $State.Types.ContainsKey($type)) {
        $State.Types[$type] = [pscustomobject]@{
            Count = 0; Structures = @{}; Segments = @{}; SegmentMessages = @{}; Fields = @{}; Samples = (New-Object System.Collections.Generic.List[string]); ObxTypes = @{}
            SizeMin = [int]::MaxValue; SizeMax = 0; SizeSum = 0L
        }
    }
    $TS = $State.Types[$type]
    $TS.Count++
    $len = $Msg.Raw.Length
    if ($len -lt $TS.SizeMin) { $TS.SizeMin = $len }
    if ($len -gt $TS.SizeMax) { $TS.SizeMax = $len }
    $TS.SizeSum += $len
    Add-Count $State.Versions $Msg.Version
    Add-Count $State.Charsets $(if ($Msg.Charset) { $Msg.Charset } else { '(prazno = ASCII po standardu)' })
    Add-Count $State.Terminators $Msg.Terminator
    Add-Count $State.EncChars ([string]$Msg.FieldSep + $Msg.EncChars)
    if ($Msg.Structure) { Add-Count $TS.Structures $Msg.Structure }

    $msh = $Msg.Segments[0].Fields
    $route = '{0} @ {1}  ->  {2} @ {3}' -f (Get-Hl7FieldValue $msh 3), (Get-Hl7FieldValue $msh 4), (Get-Hl7FieldValue $msh 5), (Get-Hl7FieldValue $msh 6)
    Add-Count $State.Routes "$type   $route"

    $esc = [regex]::Escape([string]$Msg.Esc)
    $State.HL7Escapes += [regex]::Matches($Msg.Raw, $esc + '[XCMZ][0-9A-Fa-f]*' + $esc).Count
    $sr = [regex]::Matches($Msg.Raw, '[čćšžđČĆŠŽĐ]').Count
    if ($sr -gt 0) { Add-Count $State.SerbianLetters 'poruke sa slovima č ć š ž đ' }

    # struktura: niz segmenata sa ponavljanjima
    $order = New-Object System.Collections.Generic.List[string]
    $seen = @{}
    foreach ($seg in $Msg.Segments) {
        if ($order.Count -gt 0 -and $order[$order.Count - 1].StartsWith($seg.Name)) {
            $last = $order[$order.Count - 1]
            if ($last -eq $seg.Name) { $order[$order.Count - 1] = "$($seg.Name)*" }
        } else {
            $order.Add($seg.Name)
        }
        Add-Count $TS.Segments $seg.Name
        if (-not $seen.ContainsKey($seg.Name)) { $seen[$seg.Name] = 1; Add-Count $TS.SegmentMessages $seg.Name }
        $f = $seg.Fields
        if ($seg.Name -eq 'OBX') { Add-Count $TS.ObxTypes (Get-Hl7FieldValue $f 2) }
        $start = 1
        if ($seg.Name -eq 'MSH') { $start = 3 }
        for ($i = $start; $i -lt $f.Length; $i++) {
            $v = $f[$i]
            if ([string]::IsNullOrEmpty($v)) { continue }
            $isSens = $script:SensitiveFields -contains "$($seg.Name).$i"
            $spec = Get-KeepSpec $seg.Name $i $f
            $reps = $v.Split($Msg.Rep)
            for ($r = 0; $r -lt $reps.Length; $r++) {
                $comps = $reps[$r].Split($Msg.Comp)
                for ($c = 0; $c -lt $comps.Length; $c++) {
                    $cv = $comps[$c]
                    if ([string]::IsNullOrEmpty($cv)) { continue }
                    $key = '{0}-{1}.{2}' -f $seg.Name, $i, ($c + 1)
                    if (-not $TS.Fields.ContainsKey($key)) {
                        $TS.Fields[$key] = [pscustomobject]@{ Count = 0; MinLen = [int]::MaxValue; MaxLen = 0; Classes = @{}; Values = $null; MaxReps = 1; Masked = $true }
                    }
                    $FST = $TS.Fields[$key]
                    $FST.Count++
                    if ($cv.Length -lt $FST.MinLen) { $FST.MinLen = $cv.Length }
                    if ($cv.Length -gt $FST.MaxLen) { $FST.MaxLen = $cv.Length }
                    if ($reps.Length -gt $FST.MaxReps) { $FST.MaxReps = $reps.Length }
                    Add-Count $FST.Classes (Get-ValueClass $cv)
                    $keepIt = ($spec -is [string] -and $spec -eq 'all') -or ($null -ne $spec -and -not ($spec -is [string]) -and (@($spec) -contains ($c + 1)))
                    if (-not $keepIt -and $isSens) { Add-SensitiveTokens $State $cv }
                    if ($keepIt) {
                        $FST.Masked = $false
                        if ($null -eq $FST.Values) { $FST.Values = @{} }
                        if ($FST.Values.ContainsKey($cv) -or $FST.Values.Count -lt 100) {
                            $sv = $cv; if ($sv.Length -gt 120) { $sv = $sv.Substring(0, 120) + '…' }
                            Add-Count $FST.Values $sv
                        }
                    }
                }
            }
        }
    }
    Add-Count $TS.Structures ('segmenti: ' + ($order -join ' '))

    # potvrde (ACK)
    $msaSeg = $Msg.Segments | Where-Object { $_.Name -eq 'MSA' } | Select-Object -First 1
    if ($null -ne $msaSeg) {
        $code = Get-Hl7FieldValue $msaSeg.Fields 1
        Add-Count $State.AckCodes ('{0}  (poruka {1}, šalje {2})' -f $code, $type, (Get-Hl7FieldValue $msh 3))
        $State.PendingAcks.Add([pscustomobject]@{ Ref = (Get-Hl7FieldValue $msaSeg.Fields 2); Code = $code })
    } elseif ($Msg.ControlId -and -not $State.ControlIds.ContainsKey($Msg.ControlId)) {
        $State.ControlIds[$Msg.ControlId] = $type
    }

    if ($TS.Samples.Count -lt 2) { $TS.Samples.Add((Protect-Hl7Message $Msg)) }
}

function Complete-AckPairs {
    param($State)
    foreach ($a in $State.PendingAcks) {
        $orig = '(nije pronađena u ulazu)'
        if ($a.Ref -and $State.ControlIds.ContainsKey($a.Ref)) { $orig = $State.ControlIds[$a.Ref] }
        Add-Count $State.AckFor ('{0}  potvrđeno sa {1}' -f $orig, $a.Code)
    }
    $State.PendingAcks.Clear()
}

function Add-Hl7Content {
    param($State, [byte[]]$Bytes)
    $r = Get-Hl7FromBytes $Bytes
    foreach ($k in $r.Encodings.Keys) { Add-Count $State.FileEncodings $k $r.Encodings[$k] }
    if ($r.MllpFrames -gt 0) { $State.MllpFiles++; $State.MllpFrames += $r.MllpFrames; $State.MllpEndCR += $r.MllpEndCR }
    $n = 0
    foreach ($t in $r.Messages) {
        $m = ConvertFrom-Hl7Message $t
        if ($null -eq $m) { $State.Unparsed++; continue }
        Add-MessageStats $State $m
        $n++
    }
    return $n
}

# ======================================================================================
# 4. pcap / pcapng snimci (samo čitanje fajla koji je napravio IT)
# ======================================================================================

function Read-U16 { param([byte[]]$b, [int]$o, [bool]$le) if ($le) { return [int]$b[$o] + 256 * [int]$b[$o + 1] } else { return 256 * [int]$b[$o] + [int]$b[$o + 1] } }
function Read-U32 {
    param([byte[]]$b, [int]$o, [bool]$le)
    if ($le) { return [long]$b[$o] + 256L * $b[$o + 1] + 65536L * $b[$o + 2] + 16777216L * $b[$o + 3] }
    return 16777216L * $b[$o] + 65536L * $b[$o + 1] + 256L * $b[$o + 2] + [long]$b[$o + 3]
}

function Get-CapturePackets {
    param([byte[]]$BY)
    $list = New-Object System.Collections.Generic.List[object]
    if ($BY.Length -lt 24) { throw 'Fajl je prekratak za pcap/pcapng.' }
    $m = '{0:X2}{1:X2}{2:X2}{3:X2}' -f $BY[0], $BY[1], $BY[2], $BY[3]
    if ($m -eq 'D4C3B2A1' -or $m -eq '4D3CB2A1' -or $m -eq 'A1B2C3D4' -or $m -eq 'A1B23C4D') {
        $le = ($m -eq 'D4C3B2A1' -or $m -eq '4D3CB2A1')
        $lt = [int](Read-U32 $BY 20 $le)
        $o = 24
        while ($o + 16 -le $BY.Length) {
            $incl = [int](Read-U32 $BY ($o + 8) $le)
            $d = $o + 16
            if ($incl -lt 0 -or $d + $incl -gt $BY.Length) { break }
            $list.Add([pscustomobject]@{ L = $lt; O = $d; N = $incl })
            $o = $d + $incl
        }
        return , $list
    }
    if ($m -eq '0A0D0D0A') {
        $o = 0; $le = $true
        $links = New-Object System.Collections.Generic.List[int]
        while ($o + 12 -le $BY.Length) {
            if ($BY[$o] -eq 0x0A -and $BY[$o + 1] -eq 0x0D -and $BY[$o + 2] -eq 0x0D -and $BY[$o + 3] -eq 0x0A) {
                $le = ($BY[$o + 8] -eq 0x4D)
                $links = New-Object System.Collections.Generic.List[int]
            }
            $type = Read-U32 $BY $o $le
            $blen = [int](Read-U32 $BY ($o + 4) $le)
            if ($blen -lt 12 -or $o + $blen -gt $BY.Length) { break }
            if ($type -eq 1) {
                $links.Add((Read-U16 $BY ($o + 8) $le))
            } elseif ($type -eq 6) {
                $iface = [int](Read-U32 $BY ($o + 8) $le)
                $cap = [int](Read-U32 $BY ($o + 20) $le)
                $lt = 1; if ($iface -lt $links.Count) { $lt = $links[$iface] }
                if ($o + 28 + $cap -le $o + $blen) { $list.Add([pscustomobject]@{ L = $lt; O = $o + 28; N = $cap }) }
            } elseif ($type -eq 3) {
                $orig = [int](Read-U32 $BY ($o + 8) $le)
                $cap = [Math]::Min($orig, $blen - 16)
                $lt = 1; if ($links.Count -gt 0) { $lt = $links[0] }
                $list.Add([pscustomobject]@{ L = $lt; O = $o + 12; N = $cap })
            }
            $o += $blen
        }
        return , $list
    }
    throw 'Nepoznat format snimka (očekuje se pcap ili pcapng; .etl iz pktmon prvo pretvoriti sa "pktmon etl2pcap").'
}

function Format-IPv6 { param([byte[]]$BY, [int]$o) return ((0..7 | ForEach-Object { '{0:x}' -f (Read-U16 $BY ($o + 2 * $_) $false) }) -join ':') }

function Get-TcpSegment {
    param([byte[]]$BY, $PK)
    $o = $PK.O; $end = $PK.O + $PK.N; $eth = 0
    switch ($PK.L) {
        1 {
            if ($PK.N -lt 14) { return $null }
            $eth = Read-U16 $BY ($o + 12) $false; $o += 14
            while (($eth -eq 0x8100 -or $eth -eq 0x88A8) -and $o + 4 -le $end) { $eth = Read-U16 $BY ($o + 2) $false; $o += 4 }
        }
        0 {
            $fam = [int]$BY[$o]; if ($fam -eq 0) { $fam = [int]$BY[$o + 3] }
            $o += 4
            if ($fam -eq 2) { $eth = 0x0800 } elseif (@(10, 24, 28, 30) -contains $fam) { $eth = 0x86DD }
        }
        113 { $eth = Read-U16 $BY ($o + 14) $false; $o += 16 }
        276 { $eth = Read-U16 $BY $o $false; $o += 20 }
        229 { $eth = 0x86DD }
        default {
            if (@(12, 14, 101, 228) -contains $PK.L) {
                if (($BY[$o] -shr 4) -eq 6) { $eth = 0x86DD } else { $eth = 0x0800 }
            } else { return $null }
        }
    }
    if ($eth -eq 0x0800) {
        if ($o + 20 -gt $end) { return $null }
        if ($BY[$o + 9] -ne 6) { return $null }
        $ihl = ($BY[$o] -band 0x0F) * 4
        $tot = Read-U16 $BY ($o + 2) $false
        $src = '{0}.{1}.{2}.{3}' -f $BY[$o + 12], $BY[$o + 13], $BY[$o + 14], $BY[$o + 15]
        $dst = '{0}.{1}.{2}.{3}' -f $BY[$o + 16], $BY[$o + 17], $BY[$o + 18], $BY[$o + 19]
        $ipEnd = $end
        if ($tot -gt 0) { $ipEnd = [Math]::Min($end, $o + $tot) }
        $t = $o + $ihl
    } elseif ($eth -eq 0x86DD) {
        if ($o + 40 -gt $end) { return $null }
        if ($BY[$o + 6] -ne 6) { return $null }
        $plen = Read-U16 $BY ($o + 4) $false
        $src = Format-IPv6 $BY ($o + 8)
        $dst = Format-IPv6 $BY ($o + 24)
        $t = $o + 40
        $ipEnd = $end
        if ($plen -gt 0) { $ipEnd = [Math]::Min($end, $t + $plen) }
    } else { return $null }
    if ($t + 20 -gt $ipEnd) { return $null }
    $doff = ($BY[$t + 12] -shr 4) * 4
    $po = $t + $doff
    $pn = $ipEnd - $po
    if ($pn -lt 0) { $pn = 0 }
    return [pscustomobject]@{
        Src = $src; Dst = $dst
        SrcPort = (Read-U16 $BY $t $false); DstPort = (Read-U16 $BY ($t + 2) $false)
        Seq = (Read-U32 $BY ($t + 4) $false); Flags = [int]$BY[$t + 13]
        O = $po; N = $pn
    }
}

function Get-CaptureStreams {
    <# TCP tokovi iz snimka, složeni po rednom broju (seq). #>
    param([byte[]]$BY)
    $packets = Get-CapturePackets $BY
    $flows = @{}
    $order = New-Object System.Collections.Generic.List[string]
    foreach ($p in $packets) {
        $s = Get-TcpSegment $BY $p
        if ($null -eq $s) { continue }
        $key = '{0}:{1} > {2}:{3}' -f $s.Src, $s.SrcPort, $s.Dst, $s.DstPort
        if (-not $flows.ContainsKey($key)) { $flows[$key] = New-Object System.Collections.Generic.List[object]; $order.Add($key) }
        $flows[$key].Add($s)
    }
    $streams = New-Object System.Collections.Generic.List[object]
    foreach ($key in $order) {
        $segs = $flows[$key]
        $first = $segs[0]
        $syn = @($segs | Where-Object { ($_.Flags -band 0x02) -ne 0 } | Select-Object -First 1)
        if ($syn.Count -gt 0) { $base = $syn[0].Seq + 1 } else { $base = ($segs | Measure-Object -Property Seq -Minimum).Minimum }
        $withRel = foreach ($s in $segs) {
            if ($s.N -le 0) { continue }
            $rel = $s.Seq - $base
            if ($rel -lt 0) { $rel += 4294967296L }
            if ($rel -gt 2147483648L) { continue }
            [pscustomobject]@{ Rel = [long]$rel; S = $s }
        }
        $ms = New-Object System.IO.MemoryStream
        $next = 0L; $gaps = 0
        foreach ($x in @($withRel | Where-Object { $null -ne $_ } | Sort-Object Rel)) {
            $n = $x.S.N
            if ($x.Rel + $n -le $next) { continue }
            $skip = 0
            if ($x.Rel -lt $next) { $skip = [int]($next - $x.Rel) } elseif ($x.Rel -gt $next -and $ms.Length -gt 0) { $gaps++ }
            $ms.Write($BY, [int]($x.S.O + $skip), [int]($n - $skip))
            $next = $x.Rel + $n
        }
        $streams.Add([pscustomobject]@{
            Key = $key; Src = $first.Src; SrcPort = $first.SrcPort; Dst = $first.Dst; DstPort = $first.DstPort
            Packets = $segs.Count; Bytes = $ms.ToArray(); Gaps = $gaps
        })
    }
    return , $streams
}

# ======================================================================================
# 5. Deo 2: analiza poruka iz foldera i snimaka
# ======================================================================================

function Invoke-MessageAnalysis {
    param([string[]]$Folders, [string[]]$Captures, [long]$MaxFileBytes = 50MB, [int]$MaxFiles = 20000)
    $st = New-AnalysisState
    foreach ($f in @($Folders | Where-Object { $_ })) {
        $st.Inputs.Add("folder: $f")
        if (Test-Path -LiteralPath $f -PathType Leaf) { $files = @(Get-Item -LiteralPath $f) }
        elseif (Test-Path -LiteralPath $f -PathType Container) {
            $files = @(Get-ChildItem -LiteralPath $f -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First $MaxFiles)
        } else { $st.Errors.Add("Ne postoji: $f"); continue }
        $root = ''
        try { $root = (Resolve-Path -LiteralPath $f).Path.TrimEnd('\', '/') } catch { }
        $i = 0
        foreach ($file in $files) {
            $i++
            if ($i % 200 -eq 0) { Write-Progress -Activity 'Analiza poruka' -Status "$i / $($files.Count)" -PercentComplete (100 * $i / [Math]::Max(1, $files.Count)) }
            $st.Files++
            $ext = $file.Extension.ToLower(); if (-not $ext) { $ext = '(bez nastavka)' }
            Add-Count $st.Extensions $ext
            if ($file.Length -gt $MaxFileBytes) { $st.Errors.Add("Preskočen prevelik fajl ($([Math]::Round($file.Length / 1MB)) MB), nastavak $ext"); continue }
            try { $bytes = [System.IO.File]::ReadAllBytes($file.FullName) } catch { $st.Errors.Add("Fajl nije mogao da se pročita (nastavak $ext): $($_.Exception.Message)"); continue }
            if ($bytes.Length -ge 4 -and (('{0:X2}{1:X2}{2:X2}{3:X2}' -f $bytes[0], $bytes[1], $bytes[2], $bytes[3]) -in @('D4C3B2A1', 'A1B2C3D4', '4D3CB2A1', 'A1B23C4D', '0A0D0D0A'))) {
                Add-CaptureContent $st $bytes ("snimak u folderu, nastavak $ext")
                continue
            }
            $n = Add-Hl7Content $st $bytes
            if ($n -gt 0) {
                $st.FilesWithHl7++
                $sub = '(glavni folder)'
                if ($root -and $file.DirectoryName.Length -gt $root.Length -and $file.DirectoryName.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) {
                    $sub = $file.DirectoryName.Substring($root.Length).TrimStart('\', '/').Split([char[]]@('\', '/'))[0]
                }
                Add-Count $st.Subfolders $sub $n
            }
        }
        Write-Progress -Activity 'Analiza poruka' -Completed
    }
    foreach ($c in @($Captures | Where-Object { $_ })) {
        $st.Inputs.Add("snimak: $c")
        if (-not (Test-Path -LiteralPath $c -PathType Leaf)) { $st.Errors.Add("Ne postoji: $c"); continue }
        try { $bytes = [System.IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $c).Path) } catch { $st.Errors.Add("Snimak nije mogao da se pročita: $($_.Exception.Message)"); continue }
        Add-CaptureContent $st $bytes (Split-Path -Leaf $c)
    }
    Complete-AckPairs $st
    return $st
}

function Add-CaptureContent {
    param($State, [byte[]]$Bytes, [string]$Label)
    try { $streams = Get-CaptureStreams $Bytes } catch { $State.Errors.Add("${Label}: $($_.Exception.Message)"); return }
    foreach ($s in $streams) {
        $types = @{}
        $before = $State.Messages
        $mllp = 0
        if ($s.Bytes.Length -gt 0) {
            $r = Get-Hl7FromBytes $s.Bytes
            $mllp = $r.MllpFrames
            if ($mllp -gt 0) { $State.MllpFrames += $mllp; $State.MllpEndCR += $r.MllpEndCR }
            foreach ($k in $r.Encodings.Keys) { Add-Count $State.FileEncodings $k $r.Encodings[$k] }
            foreach ($t in $r.Messages) {
                $m = ConvertFrom-Hl7Message $t
                if ($null -eq $m) { $State.Unparsed++; continue }
                Add-MessageStats $State $m
                Add-Count $types $m.Type
            }
        }
        $State.Streams.Add([pscustomobject]@{
            Snimak = $Label; Tok = $s.Key; Paketa = $s.Packets; Bajtova = $s.Bytes.Length; Praznina = $s.Gaps
            MllpOkvira = $mllp; Hl7Poruka = ($State.Messages - $before)
            VrstePoruka = (($types.Keys | Sort-Object | ForEach-Object { "$_ ($($types[$_]))" }) -join ', ')
        })
    }
}

# ======================================================================================
# 6. Deo 1: otkrivanje podešavanja (samo čitanje)
# ======================================================================================

$script:SecretKeyRx = '(?i)(pass|pwd|secret|token|api[_\-]?key|private[_\-]?key|^key$|[_\-.]key$|credential|lozink|sifr|šifr|salt|auth[_\-]?(code|key|token))'
$script:InterestingKeyRx = '(?i)(host|server|servis|port|hl7|mllp|endpoint|url|uri|adres|address|wsdl|connection|datasource|data source|remote|target|listen|socket|tcp|birpis|^ip$|^ip[_\-.]|[_\-.]ip$|ipaddr|facility|sending|receiving|application|aplikac|folder|dir|path|putanj|share|unc|inbox|outbox|ulaz|izlaz|export|import|drop|queue|poll|interval|test|prod|environment|okruz|odbc|dsn|database|catalog|^db|ack|timeout|retry|encoding|charset|codepage|hl7ver)'
$script:InterestingValueRx = '(?i)(\b\d{1,3}(\.\d{1,3}){3}(:\d{2,5})?\b|://|\bmllp\b|\bhl7\b|birpis|^\\\\[^\\]+\\)'

function Protect-SecretText {
    <# Sakriva lozinke, tokene i korisnička imena u tekstu (connection string, komandna linija, URL). #>
    param([string]$Text)
    if ([string]::IsNullOrEmpty($Text)) { return $Text }
    $t = $Text
    $t = [regex]::Replace($t, '(?i)\b(password|pwd|passwd|user\s*id|uid|username|user|korisnik|lozinka)\s*=\s*[^;"''<>]*', '$1=<sakriveno>')
    $t = [regex]::Replace($t, '(?i)(\w+://)[^/@\s:]+:[^/@\s]+@', '$1<sakriveno>@')
    $t = [regex]::Replace($t, '(?i)((?:^|\s)(?:-{1,2}|/)(?:password|passwd|pwd|pass|token|apikey|key|secret|user|username)(?:[=:]|\s+))("[^"]*"|\S+)', '$1<sakriveno>')
    $t = [regex]::Replace($t, '(?i)([?&](?:password|pwd|pass|token|apikey|api_key|key|secret|sig|signature|user)=)[^&\s"]+', '$1<sakriveno>')
    $t = [regex]::Replace($t, '[A-Za-z0-9+/_\-]{32,}={0,2}', '<sakriveno>')
    return $t
}

function Add-ConfigEntry {
    param($List, [string]$Key, [string]$Value, [int]$Line)
    if ($null -eq $Key) { return }
    $Key = $Key.Trim()
    if ($Key.Length -eq 0) { return }
    if ($null -eq $Value) { $Value = '' }
    $Value = $Value.Trim()
    $secret = $Key -match $script:SecretKeyRx
    if (-not ($secret -or ($Key -match $script:InterestingKeyRx) -or ($Value -match $script:InterestingValueRx))) { return }
    if ($secret) { $v = '<sakriveno>' } else { $v = Protect-SecretText $Value }
    if ($v.Length -gt 300) { $v = $v.Substring(0, 300) + '…' }
    $List.Add([pscustomobject]@{ Kljuc = $Key; Vrednost = $v; Red = $Line })
}

function Find-ConfigEntries {
    <# Ključevi i vrednosti iz ini/properties/xml/config/json teksta koji se tiču veza (host, port, HL7...). #>
    param([string]$Text, [string]$Ext)
    $res = New-Object System.Collections.Generic.List[object]
    if ([string]::IsNullOrEmpty($Text)) { return , $res }
    $Ext = ([string]$Ext).ToLower()
    $isXml = @('.xml', '.config') -contains $Ext -or $Text.TrimStart().StartsWith('<')
    $isJson = $Ext -eq '.json'
    $lines = [regex]::Split($Text, "\r\n|\r|\n")
    for ($i = 0; $i -lt $lines.Length; $i++) {
        $l = $lines[$i]
        if ($l.Length -gt 4000) { $l = $l.Substring(0, 4000) }
        $ln = $i + 1
        if ($isXml) {
            $done = @{}
            foreach ($m in [regex]::Matches($l, '<add\s+key\s*=\s*"([^"]*)"\s+value\s*=\s*"([^"]*)"', 'IgnoreCase')) { Add-ConfigEntry $res $m.Groups[1].Value $m.Groups[2].Value $ln; $done['add'] = 1 }
            foreach ($m in [regex]::Matches($l, '<add\s+name\s*=\s*"([^"]*)"[^>]*?connectionString\s*=\s*"([^"]*)"', 'IgnoreCase')) { Add-ConfigEntry $res ('connectionString ' + $m.Groups[1].Value) $m.Groups[2].Value $ln; $done['add'] = 1 }
            foreach ($m in [regex]::Matches($l, '<([A-Za-z_][\w.\-:]*)(?:\s[^>]*)?>([^<]{1,500})</\1>')) { Add-ConfigEntry $res $m.Groups[1].Value $m.Groups[2].Value $ln }
            if (-not $done.ContainsKey('add')) {
                foreach ($m in [regex]::Matches($l, '([A-Za-z_][\w.\-:]*)\s*=\s*"([^"]{0,500})"')) {
                    $k = $m.Groups[1].Value
                    if (@('key', 'value', 'name', 'xmlns', 'version', 'encoding', 'type', 'standalone') -notcontains $k.ToLower()) { Add-ConfigEntry $res $k $m.Groups[2].Value $ln }
                }
            }
        } elseif ($isJson) {
            foreach ($m in [regex]::Matches($l, '"([^"]{1,100})"\s*:\s*("((?:[^"\\]|\\.)*)"|-?\d+(?:\.\d+)?|true|false)')) {
                $v = $m.Groups[2].Value
                if ($m.Groups[3].Success) { $v = $m.Groups[3].Value }
                Add-ConfigEntry $res $m.Groups[1].Value $v $ln
            }
        } else {
            if ($l -match '^\s*[;#!]' -or $l -match '^\s*\[') { continue }
            $m = [regex]::Match($l, '^\s*([A-Za-z_][\w.\- ]{0,80}?)\s*[=:]\s*(.*?)\s*$')
            if ($m.Success) { Add-ConfigEntry $res $m.Groups[1].Value $m.Groups[2].Value $ln }
        }
    }
    return , $res
}

function Get-Keywords {
    param([string]$Path)
    $kw = @('BIRPIS', 'SRC', 'Infonet', 'HL7', 'MLLP', 'LIS')
    if ($Path -and (Test-Path -LiteralPath $Path)) {
        $kw = @(Get-Content -LiteralPath $Path -Encoding UTF8 | ForEach-Object { $_.Trim() } | Where-Object { $_ -and -not $_.StartsWith('#') })
    }
    return , $kw
}

function Test-Keyword {
    param([string]$Text, [string[]]$Keywords)
    if ([string]::IsNullOrEmpty($Text)) { return $false }
    foreach ($k in $Keywords) {
        if ([regex]::IsMatch($Text, '(?<![\p{L}\p{N}])' + [regex]::Escape($k) + '(?![\p{L}\p{N}])', 'IgnoreCase')) { return $true }
    }
    return $false
}

function Get-Prop { param($o, [string]$n) if ($null -eq $o) { return '' }; $p = $o.PSObject.Properties[$n]; if ($p -and $null -ne $p.Value) { return [string]$p.Value }; return '' }

function Get-ProcessTable {
    $t = @{}
    $list = $null
    try { $list = Get-CimInstance Win32_Process -ErrorAction Stop } catch { try { $list = Get-WmiObject Win32_Process -ErrorAction Stop } catch { } }
    foreach ($p in @($list)) { if ($null -ne $p) { $t[[int]$p.ProcessId] = $p } }
    return $t
}

function Get-NetstatConnections {
    $out = New-Object System.Collections.Generic.List[object]
    $lines = @()
    try { $lines = & netstat.exe -ano 2>$null } catch { return , $out }
    foreach ($l in $lines) {
        $p = @($l.Trim() -split '\s+')
        if ($p.Length -lt 4 -or $p[0] -ne 'TCP') { continue }
        $loc = $p[1]; $rem = $p[2]
        $state = ''; $procId = 0
        if ($p.Length -ge 5) { $state = $p[3]; $procId = [int]$p[4] } else { $procId = [int]$p[3] }
        $li = $loc.LastIndexOf(':'); $ri = $rem.LastIndexOf(':')
        $out.Add([pscustomobject]@{
            LocalAddress = $loc.Substring(0, $li).Trim('[', ']'); LocalPort = [int]$loc.Substring($li + 1)
            RemoteAddress = $rem.Substring(0, $ri).Trim('[', ']'); RemotePort = [int]($rem.Substring($ri + 1) -replace '\*', '0')
            State = $state; OwningProcess = $procId
        })
    }
    return , $out
}

function Get-ConnectionOverview {
    param([string[]]$Keywords, [hashtable]$Procs)
    $conns = $null
    $izvor = 'Get-NetTCPConnection'
    try { $conns = @(Get-NetTCPConnection -ErrorAction Stop) } catch { $conns = @(Get-NetstatConnections); $izvor = 'netstat -ano' }
    $listen = @{}
    foreach ($c in $conns) { if (@('Listen', 'LISTENING') -contains [string]$c.State) { $listen[[int]$c.LocalPort] = 1 } }
    $res = foreach ($c in $conns) {
        $st = [string]$c.State
        if (@('Listen', 'LISTENING', 'Established', 'ESTABLISHED', 'SynSent', 'SYN_SENT', 'CloseWait', 'CLOSE_WAIT') -notcontains $st) { continue }
        $pr = $Procs[[int]$c.OwningProcess]
        $name = Get-Prop $pr 'Name'
        $path = Get-Prop $pr 'ExecutablePath'
        $cmd = Protect-SecretText (Get-Prop $pr 'CommandLine')
        if ($cmd.Length -gt 300) { $cmd = $cmd.Substring(0, 300) + '…' }
        [pscustomobject]@{
            Stanje = $st
            LokalnaAdresa = [string]$c.LocalAddress; LokalniPort = [int]$c.LocalPort
            UdaljenaAdresa = [string]$c.RemoteAddress; UdaljeniPort = [int]$c.RemotePort
            PID = [int]$c.OwningProcess; Proces = $name; Putanja = $path; KomandnaLinija = $cmd
            KljucnaRec = ([int]$c.OwningProcess -ne $PID -and (Test-Keyword "$name $path $cmd" $Keywords))
            Hl7Port = (@(2575, 2576) -contains [int]$c.LocalPort -or @(2575, 2576) -contains [int]$c.RemotePort)
            Smer = $(if (@('Listen', 'LISTENING') -contains $st) { 'sluša' } elseif ($listen.ContainsKey([int]$c.LocalPort)) { 'dolazna (drugi računar se povezuje na ovaj)' } else { 'odlazna (ovaj računar otvara vezu)' })
        }
    }
    return [pscustomobject]@{ Izvor = $izvor; Veze = @($res | Sort-Object @{ e = { -not $_.KljucnaRec } }, Stanje, Proces, LokalniPort) }
}

function Get-MatchingServices {
    param([string[]]$Keywords)
    $svc = $null
    try { $svc = Get-CimInstance Win32_Service -ErrorAction Stop } catch { try { $svc = Get-WmiObject Win32_Service -ErrorAction Stop } catch { return @() } }
    $res = foreach ($s in @($svc)) {
        $txt = '{0} {1} {2} {3}' -f (Get-Prop $s 'Name'), (Get-Prop $s 'DisplayName'), (Get-Prop $s 'PathName'), (Get-Prop $s 'Description')
        if (-not (Test-Keyword $txt $Keywords)) { continue }
        [pscustomobject]@{
            Naziv = (Get-Prop $s 'Name'); Prikaz = (Get-Prop $s 'DisplayName'); Stanje = (Get-Prop $s 'State')
            Pokretanje = (Get-Prop $s 'StartMode'); Nalog = (Get-Prop $s 'StartName')
            Putanja = (Protect-SecretText (Get-Prop $s 'PathName')); PID = (Get-Prop $s 'ProcessId')
        }
    }
    return @($res)
}

function Get-MatchingPrograms {
    param([string[]]$Keywords)
    $keys = @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
              'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
              'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*')
    $items = @()
    foreach ($k in $keys) { $items += @(Get-ItemProperty -Path $k -ErrorAction SilentlyContinue) }
    $seen = @{}
    $res = foreach ($i in $items) {
        $dn = Get-Prop $i 'DisplayName'
        if (-not $dn) { continue }
        $pub = Get-Prop $i 'Publisher'; $loc = Get-Prop $i 'InstallLocation'
        if (-not (Test-Keyword "$dn $pub $loc" $Keywords)) { continue }
        $id = "$dn|$(Get-Prop $i 'DisplayVersion')"
        if ($seen.ContainsKey($id)) { continue }
        $seen[$id] = 1
        [pscustomobject]@{ Naziv = $dn; Izdavac = $pub; Verzija = (Get-Prop $i 'DisplayVersion'); Folder = $loc }
    }
    return @($res)
}

function Get-MatchingProcesses {
    param([string[]]$Keywords, [hashtable]$Procs)
    $res = foreach ($p in $Procs.Values) {
        if ([int](Get-Prop $p 'ProcessId') -eq $PID) { continue }
        $name = Get-Prop $p 'Name'; $path = Get-Prop $p 'ExecutablePath'
        $cmd = Protect-SecretText (Get-Prop $p 'CommandLine')
        if (-not (Test-Keyword "$name $path $cmd" $Keywords)) { continue }
        if ($cmd.Length -gt 300) { $cmd = $cmd.Substring(0, 300) + '…' }
        [pscustomobject]@{ PID = [int](Get-Prop $p 'ProcessId'); Proces = $name; Putanja = $path; KomandnaLinija = $cmd }
    }
    return @($res | Sort-Object Proces)
}

function Get-HostsEntries {
    $path = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts'
    if (-not $env:SystemRoot -or -not (Test-Path -LiteralPath $path)) { return @() }
    return @(Get-Content -LiteralPath $path -ErrorAction SilentlyContinue | ForEach-Object { $_.Trim() } | Where-Object { $_ -and -not $_.StartsWith('#') })
}

function Get-OdbcDsns {
    <# ODBC izvori podataka (veza preko baze); lozinke i korisnička imena sakriveni. #>
    $roots = @('HKLM:\SOFTWARE\ODBC\ODBC.INI', 'HKLM:\SOFTWARE\WOW6432Node\ODBC\ODBC.INI', 'HKCU:\Software\ODBC\ODBC.INI')
    $res = foreach ($r in $roots) {
        if (-not (Test-Path -LiteralPath $r)) { continue }
        foreach ($k in @(Get-ChildItem -LiteralPath $r -ErrorAction SilentlyContinue)) {
            if ($k.PSChildName -eq 'ODBC Data Sources') { continue }
            $props = Get-ItemProperty -LiteralPath $k.PSPath -ErrorAction SilentlyContinue
            if ($null -eq $props) { continue }
            $vals = [ordered]@{}
            foreach ($pp in @($props.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' })) {
                $v = [string]$pp.Value
                if ($pp.Name -match $script:SecretKeyRx -or $pp.Name -match '^(uid|user|username|login|lastuser)$') { $v = '<sakriveno>' } else { $v = Protect-SecretText $v }
                $vals[[string]$pp.Name] = $v
            }
            [pscustomobject]@{ Izvor = $r; Naziv = [string]$k.PSChildName; Vrednosti = $vals }
        }
    }
    return @($res)
}

function Get-ShareInfo {
    <# Mapirani diskovi i deljeni folderi (prenos preko deljenog foldera). #>
    $mapped = @(); $shares = @()
    try {
        $mapped = @(Get-SmbMapping -ErrorAction Stop | ForEach-Object { [pscustomobject]@{ Slovo = [string]$_.LocalPath; Putanja = [string]$_.RemotePath; Stanje = [string]$_.Status } })
    } catch {
        try { $mapped = @(Get-CimInstance Win32_MappedLogicalDisk -ErrorAction Stop | ForEach-Object { [pscustomobject]@{ Slovo = [string]$_.Name; Putanja = [string]$_.ProviderName; Stanje = '' } }) } catch { }
    }
    try {
        $shares = @(Get-SmbShare -ErrorAction Stop | Where-Object { $_.Name -notmatch '\$$' } | ForEach-Object { [pscustomobject]@{ Naziv = [string]$_.Name; Putanja = [string]$_.Path; Opis = [string]$_.Description } })
    } catch { }
    return [pscustomobject]@{ MapiraniDiskovi = $mapped; Deljeno = $shares }
}

function Get-NonSystemTasks {
    <# Zakazani zadaci van \Microsoft\ (često prenose fajlove sa porukama). #>
    param([string[]]$Keywords)
    $tasks = $null
    try { $tasks = @(Get-ScheduledTask -ErrorAction Stop) } catch { return @() }
    $res = foreach ($tk in $tasks) {
        if ([string]$tk.TaskPath -like '\Microsoft\*') { continue }
        $acts = @($tk.Actions | ForEach-Object { ('{0} {1}' -f (Get-Prop $_ 'Execute'), (Get-Prop $_ 'Arguments')).Trim() } | Where-Object { $_ })
        $acts = @($acts | ForEach-Object { $a = Protect-SecretText $_; if ($a.Length -gt 300) { $a.Substring(0, 300) + '…' } else { $a } })
        [pscustomobject]@{
            Naziv = [string]$tk.TaskName; Putanja = [string]$tk.TaskPath; Stanje = [string]$tk.State
            Nalog = (Get-Prop $tk.Principal 'UserId'); Akcije = $acts
            KljucnaRec = (Test-Keyword ("{0} {1} {2}" -f $tk.TaskName, $tk.TaskPath, ($acts -join ' ')) $Keywords)
        }
    }
    return @($res | Sort-Object @{ e = { -not $_.KljucnaRec } }, Naziv)
}

function Find-ConfigSettings {
    param([string[]]$Folders, [int]$MaxDepth = 6, [int]$MaxFilesPerFolder = 3000)
    $exts = @('.ini', '.xml', '.json', '.config', '.properties', '.conf', '.cfg', '.yaml', '.yml')
    $out = New-Object System.Collections.Generic.List[object]
    $notes = New-Object System.Collections.Generic.List[string]
    $doneFiles = @{}
    foreach ($f in @($Folders | Where-Object { $_ } | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $f -PathType Container)) { $notes.Add("Folder ne postoji ili nije dostupan: $f"); continue }
        $files = @(Get-ChildItem -LiteralPath $f -Recurse -Depth $MaxDepth -File -ErrorAction SilentlyContinue |
                   Where-Object { $exts -contains $_.Extension.ToLower() -and $_.Length -lt 5MB } | Select-Object -First $MaxFilesPerFolder)
        $notes.Add("Pregledano u ${f}: $($files.Count) fajlova podešavanja")
        foreach ($file in $files) {
            if ($doneFiles.ContainsKey($file.FullName)) { continue }
            $doneFiles[$file.FullName] = 1
            try { $bytes = [System.IO.File]::ReadAllBytes($file.FullName) } catch { $notes.Add("Nije pročitan: $($file.FullName)"); continue }
            $txt = (Get-TextFromBytes $bytes).Text
            $entries = Find-ConfigEntries $txt $file.Extension
            if ($entries.Count -gt 0) {
                $out.Add([pscustomobject]@{ Fajl = $file.FullName; Izmenjen = $file.LastWriteTime.ToString('yyyy-MM-dd'); Stavke = @($entries | Select-Object -First 200) })
            }
        }
    }
    return [pscustomobject]@{ Fajlovi = $out; Napomene = $notes }
}

function Invoke-SettingsDiscovery {
    param([string[]]$Keywords, [string[]]$Folders, [switch]$IncludeProgramFolders)
    $isWin = ($env:OS -eq 'Windows_NT')
    $procs = @{}
    if ($isWin) { $procs = Get-ProcessTable }
    $conn = [pscustomobject]@{ Izvor = 'nije Windows'; Veze = @() }
    $svc = @(); $prog = @(); $proc = @(); $hosts = @(); $odbc = @(); $tasks = @()
    $shares = [pscustomobject]@{ MapiraniDiskovi = @(); Deljeno = @() }
    if ($isWin) {
        Write-Host '  veze (portovi)...'
        $conn = Get-ConnectionOverview $Keywords $procs
        Write-Host '  servisi, programi, procesi...'
        $svc = @(Get-MatchingServices $Keywords)
        $prog = @(Get-MatchingPrograms $Keywords)
        $proc = @(Get-MatchingProcesses $Keywords $procs)
        $hosts = @(Get-HostsEntries)
        Write-Host '  ODBC, deljeni folderi, zakazani zadaci...'
        $odbc = @(Get-OdbcDsns)
        $shares = Get-ShareInfo
        $tasks = @(Get-NonSystemTasks $Keywords)
    }
    $all = New-Object System.Collections.Generic.List[string]
    foreach ($f in @($Folders | Where-Object { $_ })) { $all.Add($f) }
    if ($IncludeProgramFolders) {
        foreach ($p in $prog) { if ($p.Folder) { $all.Add($p.Folder.Trim('"')) } }
        foreach ($s in $svc) {
            $m = [regex]::Match($s.Putanja, '^\s*"?([^"]+?\.exe)', 'IgnoreCase')
            if ($m.Success) { $all.Add((Split-Path -Parent $m.Groups[1].Value)) }
        }
        foreach ($p in $proc) { if ($p.Putanja) { $all.Add((Split-Path -Parent $p.Putanja)) } }
    }
    $sysDirs = @($PSScriptRoot)
    if ($env:SystemRoot) { $sysDirs += $env:SystemRoot }
    $folders = @($all | Where-Object { $_ } | Where-Object { $d = $_; -not ($sysDirs | Where-Object { $d.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }) } | Select-Object -Unique)
    Write-Host '  fajlovi podešavanja...'
    $cfg = Find-ConfigSettings $folders
    return [pscustomobject]@{
        Racunar = [pscustomobject]@{ Windows = (Get-WindowsVersionText); PowerShell = $PSVersionTable.PSVersion.ToString(); Administrator = (Test-IsAdmin) }
        KljucneReci = $Keywords
        Veze = $conn
        Servisi = $svc
        Programi = $prog
        Procesi = $proc
        Hosts = $hosts
        Odbc = $odbc
        DeljeniFolderi = $shares
        ZakazaniZadaci = $tasks
        PregledaniFolderi = $folders
        Podesavanja = $cfg
    }
}

function Get-WindowsVersionText {
    try { $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop; return "$($os.Caption) $($os.Version)" } catch { return [string][Environment]::OSVersion }
}

function Test-IsAdmin {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch { return $false }
}

# ======================================================================================
# 7. Izveštaj
# ======================================================================================

function Format-Top { param([hashtable]$HT, [int]$N = 15)
    if ($null -eq $HT -or $HT.Count -eq 0) { return '' }
    $items = @($HT.GetEnumerator() | Sort-Object @{ e = { -$_.Value } }, Name | Select-Object -First $N)
    $s = ($items | ForEach-Object { "$($_.Name) ($($_.Value))" }) -join ', '
    if ($HT.Count -gt $N) { $s += ", … još $($HT.Count - $N)" }
    return $s
}

function ConvertTo-Plain {
    <# Hashtable/objekti u oblik pogodan za JSON (sortirani ključevi). #>
    param($o)
    if ($null -eq $o) { return $null }
    if ($o -is [hashtable]) {
        $r = [ordered]@{}
        foreach ($k in ($o.Keys | Sort-Object)) { $r[[string]$k] = ConvertTo-Plain $o[$k] }
        return $r
    }
    return $o
}

function Get-AnalysisJson {
    param($AN)
    $types = [ordered]@{}
    foreach ($t in ($AN.Types.Keys | Sort-Object)) {
        $TS = $AN.Types[$t]
        $fields = [ordered]@{}
        foreach ($k in ($TS.Fields.Keys | Sort-Object { $p = $_ -split '[-.]'; '{0}{1:D3}{2:D3}' -f $p[0], [int]$p[1], [int]$p[2] })) {
            $FST = $TS.Fields[$k]
            $fields[[string]$k] = [ordered]@{
                popunjeno = $FST.Count; duzina_min = $FST.MinLen; duzina_max = $FST.MaxLen; najvise_ponavljanja = $FST.MaxReps
                vrste_vrednosti = (ConvertTo-Plain $FST.Classes); maskirano = $FST.Masked; vrednosti = (ConvertTo-Plain $FST.Values)
            }
        }
        $types[[string]$t] = [ordered]@{
            broj = $TS.Count; strukture = (ConvertTo-Plain $TS.Structures); segmenti = (ConvertTo-Plain $TS.Segments)
            poruka_sa_segmentom = (ConvertTo-Plain $TS.SegmentMessages); obx_vrste_vrednosti = (ConvertTo-Plain $TS.ObxTypes)
            polja = $fields; uzorci_maskirani = $TS.Samples.ToArray()
            velicina_znakova = [ordered]@{ min = $TS.SizeMin; max = $TS.SizeMax; prosek = [int]($TS.SizeSum / [Math]::Max(1, $TS.Count)) }
        }
    }
    $r = [ordered]@{}
    $r['ulaz'] = $AN.Inputs.ToArray()
    $r['fajlova'] = $AN.Files
    $r['fajlova_sa_hl7'] = $AN.FilesWithHl7
    $r['podfolderi_poruka'] = (ConvertTo-Plain $AN.Subfolders)
    $r['nastavci'] = (ConvertTo-Plain $AN.Extensions)
    $r['kodiranje'] = (ConvertTo-Plain $AN.FileEncodings)
    $r['mllp_fajlova'] = $AN.MllpFiles
    $r['mllp_okvira'] = $AN.MllpFrames
    $r['mllp_kraj_sa_cr'] = $AN.MllpEndCR
    $r['poruka'] = $AN.Messages
    $r['neprepoznato'] = $AN.Unparsed
    $r['verzije'] = (ConvertTo-Plain $AN.Versions)
    $r['charset_msh18'] = (ConvertTo-Plain $AN.Charsets)
    $r['kraj_segmenta'] = (ConvertTo-Plain $AN.Terminators)
    $r['separatori'] = (ConvertTo-Plain $AN.EncChars)
    $r['hl7_escape_nizova'] = $AN.HL7Escapes
    $r['srpska_slova'] = (ConvertTo-Plain $AN.SerbianLetters)
    $r['smerovi'] = (ConvertTo-Plain $AN.Routes)
    $r['potvrde'] = (ConvertTo-Plain $AN.AckCodes)
    $r['potvrde_za'] = (ConvertTo-Plain $AN.AckFor)
    $r['tcp_tokovi'] = $AN.Streams.ToArray()
    $r['greske'] = $AN.Errors.ToArray()
    $r['vrste_poruka'] = $types
    return $r
}

function Get-FieldAcross {
    <# Spaja statistiku jednog polja (npr. PID-3.4) iz svih vrsta poruka. #>
    param($AN, [string]$Key)
    $r = [pscustomobject]@{ Count = 0; MinLen = [int]::MaxValue; MaxLen = 0; Classes = @{}; Values = @{}; Masked = $true }
    if ($null -eq $AN) { return $r }
    foreach ($TS in $AN.Types.Values) {
        $FD = $TS.Fields[$Key]
        if ($null -eq $FD) { continue }
        $r.Count += $FD.Count
        if ($FD.MinLen -lt $r.MinLen) { $r.MinLen = $FD.MinLen }
        if ($FD.MaxLen -gt $r.MaxLen) { $r.MaxLen = $FD.MaxLen }
        foreach ($e in $FD.Classes.GetEnumerator()) { Add-Count $r.Classes $e.Key $e.Value }
        if (-not $FD.Masked) { $r.Masked = $false }
        if ($null -ne $FD.Values) { foreach ($e in $FD.Values.GetEnumerator()) { Add-Count $r.Values $e.Key $e.Value } }
    }
    return $r
}

function Format-FieldShort {
    param($AN, [string]$Key)
    $x = Get-FieldAcross $AN $Key
    if ($x.Count -eq 0) { return "$Key nije popunjeno" }
    $s = '{0}: popunjeno {1} puta, dužina {2}-{3}, {4}' -f $Key, $x.Count, $x.MinLen, $x.MaxLen, (Format-Top $x.Classes 3)
    if (-not $x.Masked -and $x.Values.Count) { $s += '; vrednosti: ' + (Format-Top $x.Values 8) }
    return $s
}

function Get-PlanAnswers {
    param($DI, $AN)
    $o = New-Object System.Collections.Generic.List[string]
    $noMsg = ($null -eq $AN -or $AN.Messages -eq 0)
    $cfgEntries = @()
    if ($null -ne $DI) { $cfgEntries = @($DI.Podesavanja.Fajlovi | ForEach-Object { $fl = $_; $_.Stavke | ForEach-Object { [pscustomobject]@{ Fajl = (Split-Path -Leaf $fl.Fajl); Kljuc = $_.Kljuc; Vrednost = $_.Vrednost } } }) }
    function Pick { param([string]$KeyRx, [string]$ValRx, [int]$N = 6)
        $sel = @($cfgEntries | Where-Object { ($KeyRx -and $_.Kljuc -match $KeyRx) -or ($ValRx -and $_.Vrednost -match $ValRx) } | Select-Object -First $N)
        if ($sel.Count -eq 0) { return 'nije nađeno u podešavanjima' }
        return (($sel | ForEach-Object { '{0}: {1} = {2}' -f $_.Fajl, $_.Kljuc, $_.Vrednost }) -join ' | ')
    }
    $o.Add('Tehnička pitanja')
    if ($noMsg) {
        $o.Add('  HL7 verzija i vrste poruka: nema poruka u ulazu (deo 2 nije pokrenut ili folder nema HL7 poruka)')
    } else {
        $o.Add('  HL7 verzija (MSH-12): ' + (Format-Top $AN.Versions))
        $types = @{}; foreach ($k in $AN.Types.Keys) { $types[$k] = $AN.Types[$k].Count }
        $o.Add('  Vrste poruka: ' + (Format-Top $types 20))
        $o.Add('  Ko šalje kome (MSH-3 @ MSH-4 -> MSH-5 @ MSH-6): ' + (Format-Top $AN.Routes 6))
        $obx = @{}; $ed = 0
        foreach ($TS in $AN.Types.Values) { foreach ($e in $TS.ObxTypes.GetEnumerator()) { Add-Count $obx $e.Key $e.Value; if ($e.Key -eq 'ED') { $ed += $e.Value } } }
        $o.Add('  Kako izgleda rezultat (OBX-2 vrste vrednosti): ' + $(if ($obx.Count) { Format-Top $obx } else { 'nema OBX segmenata' }))
        $o.Add('  PDF u poruci (OBX tipa ED): ' + $(if ($ed -gt 0) { "da, $ed puta; " + (Format-FieldShort $AN 'OBX-5.2') + '; ' + (Format-FieldShort $AN 'OBX-5.3') } else { 'nije viđen' }))
        $o.Add('  Dokumenti (MDM): ' + $(if (@($AN.Types.Keys | Where-Object { $_ -like 'MDM*' }).Count) { 'da' } else { 'nisu viđeni' }))
    }
    $tr = New-Object System.Collections.Generic.List[string]
    if (-not $noMsg) {
        if ($AN.MllpFrames -gt 0) { $tr.Add("MLLP okviri ($($AN.MllpFrames))") }
        if ($AN.FilesWithHl7 -gt 0) { $tr.Add("poruke u fajlovima ($($AN.FilesWithHl7) fajlova; podfolderi: $(Format-Top $AN.Subfolders 6))") }
    }
    $o.Add('  Način prenosa (iz poruka): ' + $(if ($tr.Count) { $tr -join '; ' } else { 'nije utvrđeno' }))
    if ($null -ne $DI) {
        $o.Add('  Web servis / URL u podešavanjima: ' + (Pick '(?i)(url|uri|endpoint|wsdl)' '://'))
        $o.Add('  Deljeni folder / putanja u podešavanjima: ' + (Pick '(?i)(folder|dir|path|putanj|share|unc|inbox|outbox|ulaz|izlaz|export|import|drop)' '^\\\\'))
        $o.Add('  Baza (ODBC / connection string): ' + $(if (@($DI.Odbc).Count) { (@($DI.Odbc | ForEach-Object { $_.Naziv }) -join ', ') + '; ' } else { '' }) + (Pick '(?i)(connection|datasource|data source|odbc|dsn|database|catalog)' ''))
        $o.Add('  Mapirani diskovi: ' + $(if (@($DI.DeljeniFolderi.MapiraniDiskovi).Count) { (@($DI.DeljeniFolderi.MapiraniDiskovi | ForEach-Object { "$($_.Slovo) $($_.Putanja)" }) -join ', ') } else { 'nema' }))
        $hit = @($DI.Veze.Veze | Where-Object { $_.KljucnaRec -or $_.Hl7Port } | Select-Object -First 10)
        $o.Add('  Adresa i port, ko otvara vezu (deo 1): ' + $(if ($hit.Count) { (($hit | ForEach-Object { '{0}: {1}:{2} -> {3}:{4} {5}' -f $_.Proces, $_.LokalnaAdresa, $_.LokalniPort, $_.UdaljenaAdresa, $_.UdaljeniPort, $_.Smer }) -join ' | ') } else { 'nijedna veza procesa sa ključnom reči' }))
        $o.Add('  Host/port u podešavanjima: ' + (Pick '(?i)(host|server|port|address|adres|^ip|remote|target|listen)' '\b\d{1,3}(\.\d{1,3}){3}\b'))
        $o.Add('  Test okruženje: ' + (Pick '(?i)(test|environment|okruz)' '(?i)\btest'))
        $o.Add('  Potvrde, ponavljanje, vreme čekanja (podešavanja): ' + (Pick '(?i)(ack|retry|timeout|interval|poll)' ''))
        $o.Add('  Skup znakova (podešavanja): ' + (Pick '(?i)(encoding|charset|codepage)' ''))
    }
    if (-not $noMsg) {
        if ($AN.Streams.Count) { $o.Add('  Tokovi iz snimka: ' + (($AN.Streams | Select-Object -First 6 | ForEach-Object { "$($_.Tok) ($($_.Hl7Poruka) poruka)" }) -join ' | ')) }
        $o.Add('  Potvrde (ACK, MSA-1): ' + $(if ($AN.AckCodes.Count) { (Format-Top $AN.AckCodes 6) + '; ' + (Format-Top $AN.AckFor 6) } else { 'nema potvrda u ulazu' }))
        $o.Add('  Greške (ERR): ' + (Format-FieldShort $AN 'ERR-3.1'))
        $o.Add('  Skup znakova (MSH-18): ' + (Format-Top $AN.Charsets) + '; kodiranje fajlova: ' + (Format-Top $AN.FileEncodings) + '; srpska slova: ' + $(if ($AN.SerbianLetters.Count) { 'da' } else { 'nisu viđena' }))
        $o.Add('Identifikatori')
        $o.Add('  Pacijent, PID-3: ' + (Format-FieldShort $AN 'PID-3.1') + '; ko izdaje: ' + (Format-FieldShort $AN 'PID-3.4') + '; vrsta broja: ' + (Format-FieldShort $AN 'PID-3.5'))
        $o.Add('  Drugi brojevi pacijenta: ' + (Format-FieldShort $AN 'PID-2.1') + '; ' + (Format-FieldShort $AN 'PID-4.1') + '; ' + (Format-FieldShort $AN 'PID-19.1'))
        $o.Add('  Nalog/uput: ' + (Format-FieldShort $AN 'ORC-2.1') + '; aplikacija: ' + (Format-FieldShort $AN 'ORC-2.2') + '; ' + (Format-FieldShort $AN 'OBR-2.2') + '; izvršilac: ' + (Format-FieldShort $AN 'OBR-3.2'))
        $o.Add('  Broj izvršioca (mesto za PH broj, OBR-3.1): ' + (Format-FieldShort $AN 'OBR-3.1'))
        $o.Add('  Poseta/prijem: ' + (Format-FieldShort $AN 'PV1-19.1') + '; klasa pacijenta: ' + (Format-FieldShort $AN 'PV1-2.1'))
        $o.Add('Šifarnici')
        $o.Add('  Usluga (OBR-4): ' + (Format-FieldShort $AN 'OBR-4.1') + '; sistem: ' + (Format-FieldShort $AN 'OBR-4.3'))
        $o.Add('  Rezultat (OBX-3): ' + (Format-FieldShort $AN 'OBX-3.1') + '; sistem: ' + (Format-FieldShort $AN 'OBX-3.3'))
        $o.Add('  Status rezultata (OBX-11 / OBR-25): ' + (Format-FieldShort $AN 'OBX-11.1') + '; ' + (Format-FieldShort $AN 'OBR-25.1'))
    }
    $o.Add('Ne može se saznati skriptom: zvanična specifikacija, ko odobrava novu vezu, cena i ugovor sa SRC-om, kontakt za testiranje; pitati IT i SRC.')
    return , $o
}

function Get-SummaryText {
    param($DI, $AN)
    $sb = New-Object System.Text.StringBuilder
    function L { param([string]$s = '') [void]$sb.AppendLine($s) }
    L 'IZVEŠTAJ: otkrivanje veze sa BIRPIS-om (samo čitanje, podaci o pacijentima maskirani)'
    L ('Napravljen: {0}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm'))
    L 'Pre slanja van bolnice: pregledati ovaj fajl, izvestaj.json i uzorci_maskirani.txt.'
    L ''
    L '================ ODGOVORI NA PITANJA IZ PLANA (koliko se vidi iz ovog računara i poruka) ================'
    foreach ($line in (Get-PlanAnswers $DI $AN)) { L $line }
    L ''
    if ($null -ne $DI) {
        L '================ DEO 1: PODEŠAVANJA NA OVOM RAČUNARU ================'
        L ('Windows: {0}   PowerShell: {1}   administrator: {2}' -f $DI.Racunar.Windows, $DI.Racunar.PowerShell, $(if ($DI.Racunar.Administrator) { 'da' } else { 'ne (deo podataka o procesima može da nedostaje)' }))
        L ('Ključne reči: {0}' -f ($DI.KljucneReci -join ', '))
        L ''
        L "--- Veze i portovi koji se slušaju (izvor: $($DI.Veze.Izvor)) ---"
        $hit = @($DI.Veze.Veze | Where-Object { $_.KljucnaRec -or $_.Hl7Port })
        if ($hit.Count -eq 0) { L '  Nijedna veza ne pripada procesu sa ključnom reči (ceo spisak je u izvestaj.json).' }
        foreach ($v in $hit) {
            L ('  {0,-11} {1}:{2}  ->  {3}:{4}   {5} (PID {6}), {7}  {8}' -f $v.Stanje, $v.LokalnaAdresa, $v.LokalniPort, $v.UdaljenaAdresa, $v.UdaljeniPort, $v.Proces, $v.PID, $v.Smer, $v.Putanja)
        }
        L ('  Ukupno veza u spisku: {0}' -f @($DI.Veze.Veze).Count)
        L ''
        L '--- Servisi ---'
        if (@($DI.Servisi).Count -eq 0) { L '  (nijedan sa ključnom reči)' }
        foreach ($s in $DI.Servisi) { L ('  {0} [{1}] {2}, {3}, nalog {4}: {5}' -f $s.Prikaz, $s.Naziv, $s.Stanje, $s.Pokretanje, $s.Nalog, $s.Putanja) }
        L ''
        L '--- Instalirani programi ---'
        if (@($DI.Programi).Count -eq 0) { L '  (nijedan sa ključnom reči)' }
        foreach ($p in $DI.Programi) { L ('  {0} {1} ({2}) {3}' -f $p.Naziv, $p.Verzija, $p.Izdavac, $p.Folder) }
        L ''
        L '--- Procesi koji rade ---'
        if (@($DI.Procesi).Count -eq 0) { L '  (nijedan sa ključnom reči)' }
        foreach ($p in $DI.Procesi) { L ('  {0} (PID {1}) {2}' -f $p.Proces, $p.PID, $p.Putanja) }
        L ''
        L '--- hosts fajl ---'
        if (@($DI.Hosts).Count -eq 0) { L '  (prazan)' }
        foreach ($h in $DI.Hosts) { L "  $h" }
        L ''
        L '--- ODBC izvori podataka (veza preko baze; lozinke sakrivene) ---'
        if (@($DI.Odbc).Count -eq 0) { L '  (nema)' }
        foreach ($o in $DI.Odbc) { L ('  {0}: {1}' -f $o.Naziv, (($o.Vrednosti.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join '; ')) }
        L ''
        L '--- Mapirani diskovi i deljeni folderi ---'
        if (@($DI.DeljeniFolderi.MapiraniDiskovi).Count + @($DI.DeljeniFolderi.Deljeno).Count -eq 0) { L '  (nema)' }
        foreach ($m in $DI.DeljeniFolderi.MapiraniDiskovi) { L ('  mapiran disk {0} -> {1} {2}' -f $m.Slovo, $m.Putanja, $m.Stanje) }
        foreach ($m in $DI.DeljeniFolderi.Deljeno) { L ('  deli se: {0} = {1} {2}' -f $m.Naziv, $m.Putanja, $m.Opis) }
        L ''
        L '--- Zakazani zadaci (van \Microsoft\) ---'
        if (@($DI.ZakazaniZadaci).Count -eq 0) { L '  (nema)' }
        foreach ($z in $DI.ZakazaniZadaci) { L ('  {0}{1} [{2}] nalog {3}{4}: {5}' -f $z.Putanja, $z.Naziv, $z.Stanje, $z.Nalog, $(if ($z.KljucnaRec) { ', ključna reč' } else { '' }), ($z.Akcije -join ' | ')) }
        L ''
        L '--- Fajlovi podešavanja (lozinke i tokeni sakriveni) ---'
        foreach ($n in $DI.Podesavanja.Napomene) { L "  $n" }
        foreach ($f in $DI.Podesavanja.Fajlovi) {
            L ''
            L ('  {0}  (izmenjen {1})' -f $f.Fajl, $f.Izmenjen)
            foreach ($e in $f.Stavke) { L ('     red {0,-5} {1} = {2}' -f $e.Red, $e.Kljuc, $e.Vrednost) }
        }
        L ''
    }
    if ($null -ne $AN) {
        L '================ DEO 2: STRUKTURA HL7 PORUKA ================'
        foreach ($i in $AN.Inputs) { L "Ulaz: $i" }
        L ('Fajlova: {0}, sa HL7 porukama: {1}; nastavci: {2}' -f $AN.Files, $AN.FilesWithHl7, (Format-Top $AN.Extensions))
        if ($AN.Subfolders.Count) { L ('Poruke po podfolderima: {0}' -f (Format-Top $AN.Subfolders)) }
        L ('Kodiranje teksta: {0}' -f (Format-Top $AN.FileEncodings))
        L ('MLLP okvira: {0} (kraj <FS><CR>: {1})' -f $AN.MllpFrames, $AN.MllpEndCR)
        L ('Poruka: {0}, neprepoznatih delova: {1}' -f $AN.Messages, $AN.Unparsed)
        L ('HL7 verzije (MSH-12): {0}' -f (Format-Top $AN.Versions))
        L ('Skup znakova (MSH-18): {0}' -f (Format-Top $AN.Charsets))
        L ('Kraj segmenta: {0}; separatori: {1}; HL7 escape nizova (\X..\ i sl.): {2}' -f (Format-Top $AN.Terminators), (Format-Top $AN.EncChars), $AN.HL7Escapes)
        L ('Srpska slova: {0}' -f $(if ($AN.SerbianLetters.Count) { Format-Top $AN.SerbianLetters } else { 'nisu nađena' }))
        L ''
        L '--- Vrste poruka i smerovi (MSH-3 @ MSH-4 -> MSH-5 @ MSH-6) ---'
        foreach ($r in ($AN.Routes.GetEnumerator() | Sort-Object @{ e = { -$_.Value } })) { L ('  {0,6}  {1}' -f $r.Value, $r.Name) }
        L ''
        L '--- Potvrde (ACK, MSA-1) ---'
        if ($AN.AckCodes.Count -eq 0) { L '  (nema potvrda u ulazu)' }
        foreach ($r in $AN.AckCodes.GetEnumerator()) { L ('  {0,6}  {1}' -f $r.Value, $r.Name) }
        foreach ($r in $AN.AckFor.GetEnumerator()) { L ('  {0,6}  {1}' -f $r.Value, $r.Name) }
        if ($AN.Streams.Count -gt 0) {
            L ''
            L '--- TCP tokovi iz snimka ---'
            foreach ($s in $AN.Streams) { L ('  {0}: {1} paketa, {2} bajtova, MLLP okvira {3}, HL7 poruka {4} {5}{6}' -f $s.Tok, $s.Paketa, $s.Bajtova, $s.MllpOkvira, $s.Hl7Poruka, $s.VrstePoruka, $(if ($s.Praznina) { ", praznina u snimku: $($s.Praznina)" } else { '' })) }
        }
        foreach ($t in ($AN.Types.Keys | Sort-Object)) {
            $TS = $AN.Types[$t]
            L ''
            L "=== $t : $($TS.Count) poruka ==="
            L ('  Strukture: {0}' -f (Format-Top $TS.Structures 5))
            L ('  Veličina poruke (znakova): {0} do {1}, prosečno {2}' -f $TS.SizeMin, $TS.SizeMax, [int]($TS.SizeSum / [Math]::Max(1, $TS.Count)))
            L ('  Segmenti (ukupno): {0}' -f (Format-Top $TS.Segments 40))
            if ($TS.ObxTypes.Count) { L ('  OBX-2 vrste vrednosti: {0}' -f (Format-Top $TS.ObxTypes)) }
            L '  Polje          popunjeno       dužina   vrsta vrednosti                 vrednosti (samo kodovi; ostalo maskirano)'
            foreach ($k in ($TS.Fields.Keys | Sort-Object { $p = $_ -split '[-.]'; '{0}{1:D3}{2:D3}' -f $p[0], [int]$p[1], [int]$p[2] })) {
                $FST = $TS.Fields[$k]
                $seg = $k.Split('-')[0]
                $base = [int]$TS.SegmentMessages[$seg]
                $pct = ''
                if ($base -gt 0) { $pct = '{0}%' -f [Math]::Round(100 * [Math]::Min($FST.Count, $TS.Segments[$seg]) / [Math]::Max(1, $TS.Segments[$seg])) }
                $vals = '(maskirano)'
                if (-not $FST.Masked) { $vals = Format-Top $FST.Values 12 }
                L ('  {0,-14} {1,6} {2,-6} {3,3}-{4,-5} {5,-30} {6}' -f $k, $FST.Count, $pct, $FST.MinLen, $FST.MaxLen, (Format-Top $FST.Classes 3), $vals)
            }
        }
        if ($AN.Errors.Count) {
            L ''
            L '--- Napomene i greške ---'
            foreach ($e in $AN.Errors) { L "  $e" }
        }
    }
    return $sb.ToString()
}

function Remove-SensitiveTokens {
    <# Poslednja zaštita: reči iz imena i identifikatora pacijenata (zapamćene samo u memoriji) uklanjaju se iz izveštaja. #>
    param([string]$Text, $Set)
    if ($null -eq $Set -or $Set.Count -eq 0 -or [string]::IsNullOrEmpty($Text)) { return [pscustomobject]@{ Text = $Text; Removed = 0 } }
    $script:__set = $Set
    $script:__removed = 0
    $ev = [System.Text.RegularExpressions.MatchEvaluator] {
        param($m)
        if ($script:__set.Contains($m.Value)) { $script:__removed++; return '<uklonjeno>' }
        return $m.Value
    }
    $t = [regex]::Replace($Text, '[\p{L}\p{N}]+', $ev)
    $r = [pscustomobject]@{ Text = $t; Removed = $script:__removed }
    $script:__set = $null
    return $r
}

function Write-BirpisReport {
    param([string]$Folder, $Discovery, $Analysis)
    if (-not (Test-Path -LiteralPath $Folder)) { [void](New-Item -ItemType Directory -Path $Folder -Force) }
    $set = $null
    if ($null -ne $Analysis) { $set = $Analysis.Sensitive }
    $summary = Get-SummaryText $Discovery $Analysis
    $json = [ordered]@{
        format = 'sinoptik-birpis-otkrivanje/1'
        napravljen = (Get-Date -Format 's')
        deo1_podesavanja = $Discovery
        deo2_poruke = $(if ($null -ne $Analysis) { Get-AnalysisJson $Analysis } else { $null })
    }
    $jsonText = $json | ConvertTo-Json -Depth 12
    # Windows PowerShell 5.1 piše < > ' & kao \u003c ...; vraćamo ih radi čitljivosti (JSON ostaje ispravan)
    $jsonText = $jsonText.Replace('\u003c', '<').Replace('\u003e', '>').Replace('\u0027', "'").Replace('\u0026', '&')
    $samples = New-Object System.Text.StringBuilder
    if ($null -ne $Analysis) {
        [void]$samples.AppendLine('Maskirani uzorci poruka (najviše 2 po vrsti). <9:n> = n cifara, <A:n> = tekst od n znakova, <X:n> = mešovito, <broj:n> = broj.')
        foreach ($t in ($Analysis.Types.Keys | Sort-Object)) {
            foreach ($s in $Analysis.Types[$t].Samples) { [void]$samples.AppendLine(''); [void]$samples.AppendLine("--- $t ---"); [void]$samples.AppendLine($s) }
        }
    }
    $removed = 0
    $r1 = Remove-SensitiveTokens $summary $set; $removed += $r1.Removed
    $r2 = Remove-SensitiveTokens $jsonText $set; $removed += $r2.Removed
    $r3 = Remove-SensitiveTokens $samples.ToString() $set; $removed += $r3.Removed
    $sumText = $r1.Text
    if ($removed -gt 0) { $sumText = "UPOZORENJE: završna provera je uklonila $removed reči koje se poklapaju sa imenima ili identifikatorima pacijenata (označeno <uklonjeno>).`r`n`r`n" + $sumText }
    $utf8 = New-Object System.Text.UTF8Encoding($true)
    [System.IO.File]::WriteAllText((Join-Path $Folder 'izvestaj.txt'), $sumText, $utf8)
    [System.IO.File]::WriteAllText((Join-Path $Folder 'izvestaj.json'), $r2.Text, $utf8)
    if ($null -ne $Analysis) { [System.IO.File]::WriteAllText((Join-Path $Folder 'uzorci_maskirani.txt'), $r3.Text, $utf8) }
    return [pscustomobject]@{ Folder = $Folder; Removed = $removed }
}

Export-ModuleMember -Function *
