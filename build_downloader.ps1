param(
  [Parameter(Mandatory=$true)][string]$Version,
  [Parameter(Mandatory=$true)][string]$SetupPath,
  [string]$OutPath = "",
  [string]$Csc = ""
)
$ErrorActionPreference = 'Stop'
if ($Version -notmatch '^[0-9A-Za-z._-]+$') { throw "bad version: $Version" }
$srcRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$setup = (Resolve-Path -LiteralPath $SetupPath).Path
$setupInfo = Get-Item -LiteralPath $setup
$size = [long]$setupInfo.Length
$sha = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
if ([string]::IsNullOrWhiteSpace($OutPath)) { $OutPath = Join-Path $srcRoot "site\download\StardewModManager-Downloader-$Version.exe" }
$outDir = Split-Path -Parent $OutPath
if (-not (Test-Path -LiteralPath $outDir)) { New-Item -ItemType Directory -Path $outDir -Force | Out-Null }
if ([string]::IsNullOrWhiteSpace($Csc)) {
  $Csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
  if (-not (Test-Path -LiteralPath $Csc)) { $Csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
}
if (-not (Test-Path -LiteralPath $Csc)) { throw "csc.exe not found: $Csc" }
$gh = "https://github.com/MYWsleep/Stardew-Mod-Manager/releases/download/v$Version/StardewModManager-$Version-setup.exe"
$surge = "https://stardew-mod-installer.surge.sh/download/StardewModManager-$Version-setup.exe"
$ver4 = "$Version.0"
if ($ver4 -notmatch '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$') { $ver4 = '1.0.0.0' }
$sb = New-Object System.Text.StringBuilder
[void]$sb.AppendLine('using System.Reflection;')
[void]$sb.AppendLine('[assembly: AssemblyTitle("Stardew Mod Manager Downloader")]')
[void]$sb.AppendLine('[assembly: AssemblyProduct("Stardew Mod Manager")]')
[void]$sb.AppendLine('[assembly: AssemblyDescription("Small downloader for Stardew Mod Manager setup; verifies SHA-256 before launch")]')
[void]$sb.AppendLine("[assembly: AssemblyVersion(`"$ver4`")]")
[void]$sb.AppendLine("[assembly: AssemblyFileVersion(`"$ver4`")]")
[void]$sb.AppendLine('namespace StardewModDownloader {')
[void]$sb.AppendLine('    internal static class BuildInfo {')
[void]$sb.AppendLine("        public const string Version = `"$Version`";")
[void]$sb.AppendLine("        public const long Size = ${size}L;")
[void]$sb.AppendLine("        public const string Sha256 = `"$sha`";")
[void]$sb.AppendLine('        public const string VersionUrl = "https://stardew-mod-installer.surge.sh/version.json";')
[void]$sb.AppendLine('        public static readonly string[] Urls = new string[] {')
[void]$sb.AppendLine("            `"$gh`",")
[void]$sb.AppendLine("            `"$surge`"")
[void]$sb.AppendLine('        };')
[void]$sb.AppendLine('    }')
[void]$sb.AppendLine('}')
$biPath = Join-Path $srcRoot 'downloader\BuildInfo.g.cs'
[IO.File]::WriteAllText($biPath, $sb.ToString(), (New-Object System.Text.UTF8Encoding($true)))
$cs = Join-Path $srcRoot 'downloader\Downloader.cs'
$icon = Join-Path $srcRoot 'icon.ico'
$outFull = [IO.Path]::GetFullPath($OutPath)
$cscArgs = @('-nologo','-target:winexe',"-out:$outFull","-win32icon:$icon",'-optimize+','-debug-','-r:System.dll','-r:System.Drawing.dll','-r:System.Windows.Forms.dll','-r:System.Core.dll', $cs, $biPath)
& $Csc @cscArgs
if ($LASTEXITCODE -ne 0) { throw "csc failed: $LASTEXITCODE" }
$oi = Get-Item -LiteralPath $outFull
Write-Output ("BUILT " + $oi.FullName)
Write-Output ("BYTES " + $oi.Length)
Write-Output ("SHA256 " + (Get-FileHash -LiteralPath $outFull -Algorithm SHA256).Hash.ToLowerInvariant())
Write-Output ("SETUP " + $setup + " size=" + $size + " sha256=" + $sha)
