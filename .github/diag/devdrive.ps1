# Temporary CI diagnosis: make a virtual disk (VHDX) at $args[0], mount it as $args[1]: (Dev Drive if possible).
param([string]$Vhd, [string]$Letter)
$dp = @"
create vdisk file="$Vhd" maximum=20480 type=expandable
select vdisk file="$Vhd"
attach vdisk
create partition primary
assign letter=$Letter
"@
$dp | Set-Content -Encoding ascii "$env:RUNNER_TEMP\dp-$Letter.txt"
diskpart /s "$env:RUNNER_TEMP\dp-$Letter.txt" | Out-Host
try {
  Format-Volume -DriveLetter $Letter -DevDrive -Confirm:$false -Force -ErrorAction Stop | Out-Host
  Write-Host "${Letter}: Dev Drive"
} catch {
  Write-Host "Dev Drive failed: $_"
  try { Format-Volume -DriveLetter $Letter -FileSystem ReFS -Confirm:$false -Force -ErrorAction Stop | Out-Host; Write-Host "${Letter}: ReFS" }
  catch { Format-Volume -DriveLetter $Letter -FileSystem NTFS -Confirm:$false -Force | Out-Host; Write-Host "${Letter}: NTFS" }
}
fsutil devdrv query "${Letter}:" | Out-Host
New-Item -ItemType Directory -Force "${Letter}:\tmp" | Out-Null
