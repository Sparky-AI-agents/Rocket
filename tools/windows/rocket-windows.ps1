# Read-only diagnostics by default. No privilege, feature or policy changes.
[CmdletBinding()]
param(
    [switch]$RunTrustedFixture,
    [string]$Python
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    Write-Output '{"status":"unavailable","reason":"windows_required"}'
    exit 2
}

if ($RunTrustedFixture) {
    # No PATH lookup or arbitrary executable/arguments supplied by a manifest.
    if ($Python -notmatch '^[A-Za-z]:\\' -or
        [IO.Path]::GetFileName($Python) -ine 'python.exe' -or
        -not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        Write-Output '{"status":"refused","reason":"absolute_python_exe_required"}'
        exit 2
    }
    $fixture = Join-Path $PSScriptRoot 'smoke.py'
    & $Python -I -S -B $fixture --run-trusted-fixture
    exit $LASTEXITCODE
}

function Get-FeatureState([string]$Name) {
    try {
        $item = Get-WindowsOptionalFeature -Online -FeatureName $Name -ErrorAction Stop
        return [string]$item.State
    } catch {
        # Standard users and editions without this module can still test native apps.
        return 'unknown'
    }
}

$report = [ordered]@{
    status = 'diagnostics_only'
    windowsBuild = $null
    osEdition = $null
    osArchitecture = $null
    hostMemoryMiB = $null
    hypervisorPresent = $null
    processors = @()
    sandboxFeature = (Get-FeatureState 'Containers-DisposableClientVM')
    hyperVFeature = (Get-FeatureState 'Microsoft-Hyper-V')
    guestVerified = $false
    licenseChecked = $false
}
try {
    $system = Get-CimInstance -ClassName Win32_OperatingSystem -Property BuildNumber, Caption, OSArchitecture
    $report.windowsBuild = $system.BuildNumber
    $report.osEdition = $system.Caption
    $report.osArchitecture = $system.OSArchitecture
} catch { }
try {
    $machine = Get-CimInstance -ClassName Win32_ComputerSystem -Property TotalPhysicalMemory, HypervisorPresent
    if ($null -ne $machine.TotalPhysicalMemory) {
        $report.hostMemoryMiB = [math]::Floor($machine.TotalPhysicalMemory / 1MB)
    }
    $report.hypervisorPresent = $machine.HypervisorPresent
} catch { }
try {
    $properties = 'NumberOfCores', 'VirtualizationFirmwareEnabled', 'SecondLevelAddressTranslationExtensions'
    $report.processors = @(Get-CimInstance -ClassName Win32_Processor -Property $properties |
        Select-Object -Property $properties)
} catch { }
[pscustomobject]$report | ConvertTo-Json -Depth 4 -Compress
exit 0
