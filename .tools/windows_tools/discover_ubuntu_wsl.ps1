[CmdletBinding()]
param(
    [string]$PreferredDistribution = 'Ubuntu-24.04',
    # Empty means "use DL4ME_WSL_DISTRO if set". Windows_launch.bat passes the
    # user's choice through that environment variable so cmd.exe never has to
    # quote it.
    [string]$ExplicitDistribution = '',
    [int]$TimeoutSeconds = 30
)

$ErrorActionPreference = 'Stop'

# Exit-code contract used by Windows_launch.bat (see Invoke-DL4MeUbuntuDiscovery):
#   0  = supported Ubuntu found; its exact registered name is the only stdout line
#   2  = no Ubuntu installed (every distribution was checked): offer installation
#   3  = no supported Ubuntu identified and some distribution could not be checked
#   4  = only Ubuntu versions older than 22.04 are installed
#   5  = the distribution chosen with --distro / DL4ME_WSL_DISTRO cannot be used
#   10 = WSL could not list its distributions
# Progress and diagnostics go to stderr so they stay visible on the console
# while the launcher captures stdout.

function Write-DiscoveryMessage {
    param([string]$Text)
    [Console]::Error.WriteLine("      $Text")
}

try {
    . "$PSScriptRoot\ubuntu_wsl_discovery.ps1"

    $explicit = $ExplicitDistribution
    if ([string]::IsNullOrWhiteSpace($explicit) -and -not [string]::IsNullOrWhiteSpace($env:DL4ME_WSL_DISTRO)) {
        $explicit = $env:DL4ME_WSL_DISTRO
    }

    $result = Invoke-DL4MeUbuntuDiscovery `
        -PreferredDistribution $PreferredDistribution `
        -ExplicitDistribution $explicit `
        -TimeoutMilliseconds ($TimeoutSeconds * 1000)

    foreach ($message in $result.Messages) {
        Write-DiscoveryMessage $message
    }

    if ($result.ExitCode -eq 0) {
        Write-DiscoveryMessage "Using $($result.Name): $($result.Reason)."
        Write-Output $result.Name
    } else {
        Write-DiscoveryMessage "Result: $($result.Reason)."
    }
    exit $result.ExitCode
} catch {
    [Console]::Error.WriteLine("      Ubuntu discovery failed unexpectedly: $($_.Exception.Message)")
    exit 10
}
