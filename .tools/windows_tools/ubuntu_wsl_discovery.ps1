# Shared Ubuntu discovery for the Windows launcher. Dot-source this file:
#   . "$PSScriptRoot\ubuntu_wsl_discovery.ps1"
#
# A WSL distribution is identified by what it contains (/etc/os-release), not
# by the name it was registered under, so an Ubuntu imported as "LabUbuntu" is
# found and a Debian imported as "Ubuntu-24.04" is not. The exact registered
# name is always returned so later `wsl -d <name>` calls target the same
# distribution.
#
# Every call to wsl.exe goes through Invoke-DL4MeWsl, so tests can replace that
# one function and exercise the whole selection without a real WSL.

$script:DL4MeMinimumUbuntuVersion = [version]'22.04'
$script:DL4MeDockerDesktopDistributions = @('docker-desktop', 'docker-desktop-data')

# Distribution names are later passed to cmd.exe unquoted (`wsl -d %NAME%`), so
# only names made of these characters can be used safely.
function Test-DL4MeWslDistributionName {
    param([AllowNull()][string]$Name)

    if ([string]::IsNullOrEmpty($Name)) {
        return $false
    }
    return ($Name -cmatch '^[A-Za-z0-9._-]+$')
}

# Decode raw wsl.exe output. Depending on the Windows/WSL version and on
# WSL_UTF8, wsl.exe writes UTF-16LE (with or without a byte-order mark) or
# UTF-8.
function ConvertFrom-DL4MeWslOutputBytes {
    param([AllowNull()][byte[]]$Bytes)

    if ($null -eq $Bytes -or $Bytes.Length -eq 0) {
        return ''
    }

    if ($Bytes.Length -ge 2 -and $Bytes[0] -eq 0xFF -and $Bytes[1] -eq 0xFE) {
        return [System.Text.Encoding]::Unicode.GetString($Bytes, 2, $Bytes.Length - 2)
    }
    if ($Bytes.Length -ge 3 -and $Bytes[0] -eq 0xEF -and $Bytes[1] -eq 0xBB -and $Bytes[2] -eq 0xBF) {
        return [System.Text.Encoding]::UTF8.GetString($Bytes, 3, $Bytes.Length - 3)
    }

    # UTF-16LE without a byte-order mark: ASCII text has a NUL in (almost) every
    # odd byte position, which never happens in UTF-8 text.
    $pairs = [int][Math]::Floor($Bytes.Length / 2)
    $oddNuls = 0
    for ($i = 1; $i -lt $Bytes.Length; $i += 2) {
        if ($Bytes[$i] -eq 0) {
            $oddNuls++
        }
    }
    if ($pairs -gt 0 -and $oddNuls -ge [Math]::Ceiling($pairs * 0.6)) {
        return [System.Text.Encoding]::Unicode.GetString($Bytes)
    }

    return [System.Text.Encoding]::UTF8.GetString($Bytes)
}

function ConvertTo-DL4MeCleanLine {
    param([AllowNull()][string]$Line)

    if ($null -eq $Line) {
        return ''
    }
    # Stray NULs and byte-order marks survive some decoding paths and are
    # invisible, but make an otherwise correct name fail in wsl.exe.
    $clean = $Line.Replace([string][char]0, '').Replace([string][char]0xFEFF, '')
    return $clean.Trim()
}

# `wsl --list --quiet`: one registered name per line.
function ConvertFrom-DL4MeWslListText {
    param([AllowNull()][string]$Text)

    if ($null -eq $Text) {
        return @()
    }
    return @(
        $Text -split "`r?`n" |
            ForEach-Object { ConvertTo-DL4MeCleanLine -Line $_ } |
            Where-Object { $_ -ne '' }
    )
}

# `wsl --list --verbose`: "[*] NAME STATE VERSION". The header is localized, so
# lines are recognised by their last column being a WSL generation (1 or 2).
function ConvertFrom-DL4MeWslVerboseText {
    param([AllowNull()][string]$Text)

    $entries = @()
    if ($null -eq $Text) {
        return $entries
    }

    foreach ($rawLine in ($Text -split "`r?`n")) {
        $line = ConvertTo-DL4MeCleanLine -Line $rawLine
        if ($line -eq '') {
            continue
        }

        $isDefault = $false
        if ($line.StartsWith('*')) {
            $isDefault = $true
            $line = $line.Substring(1).Trim()
        }

        $parts = @($line -split '\s+' | Where-Object { $_ -ne '' })
        if ($parts.Count -lt 3) {
            continue
        }
        $generation = $parts[$parts.Count - 1]
        if ($generation -ne '1' -and $generation -ne '2') {
            continue
        }

        $entries += [pscustomobject]@{
            Name       = $parts[0]
            IsDefault  = $isDefault
            WslVersion = [int]$generation
        }
    }
    return $entries
}

function ConvertFrom-DL4MeOsReleaseText {
    param([AllowNull()][string]$Text)

    $values = @{}
    if ($null -eq $Text) {
        return $values
    }

    foreach ($rawLine in ($Text -split "`r?`n")) {
        $line = ConvertTo-DL4MeCleanLine -Line $rawLine
        if ($line -eq '' -or $line.StartsWith('#')) {
            continue
        }
        $match = [regex]::Match($line, '^([A-Za-z0-9_]+)=(.*)$')
        if (-not $match.Success) {
            continue
        }
        $value = $match.Groups[2].Value.Trim()
        if ($value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        $values[$match.Groups[1].Value.ToUpperInvariant()] = $value
    }
    return $values
}

# Run wsl.exe with a time limit and capture its raw output bytes. Arguments are
# fixed option names or names already checked by Test-DL4MeWslDistributionName,
# so none of them needs quoting.
function Invoke-DL4MeWsl {
    param(
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [int]$TimeoutMilliseconds = 30000
    )

    $stdoutPath = [System.IO.Path]::GetTempFileName()
    $stderrPath = [System.IO.Path]::GetTempFileName()
    try {
        $process = Start-Process -FilePath 'wsl.exe' `
            -ArgumentList ($Arguments -join ' ') `
            -NoNewWindow `
            -PassThru `
            -RedirectStandardOutput $stdoutPath `
            -RedirectStandardError $stderrPath
        # Cache the handle now; otherwise ExitCode can be empty after the wait.
        $null = $process.Handle

        if (-not $process.WaitForExit($TimeoutMilliseconds)) {
            try { $process.Kill() } catch {}
            return [pscustomobject]@{
                ExitCode    = $null
                TimedOut    = $true
                StdoutBytes = [byte[]]@()
                StderrText  = ''
            }
        }
        $process.WaitForExit()

        $stdoutBytes = [System.IO.File]::ReadAllBytes($stdoutPath)
        $stderrText = ConvertFrom-DL4MeWslOutputBytes -Bytes ([System.IO.File]::ReadAllBytes($stderrPath))
        return [pscustomobject]@{
            ExitCode    = $process.ExitCode
            TimedOut    = $false
            StdoutBytes = $stdoutBytes
            StderrText  = $stderrText.Trim()
        }
    } finally {
        Remove-Item -LiteralPath $stdoutPath, $stderrPath -Force -ErrorAction SilentlyContinue
    }
}

# Names registered for this Windows user, read from the registry. Used only to
# tell "WSL has no distributions" apart from "WSL could not be queried", because
# some WSL versions return a non-zero exit code from `--list` when the list is
# empty. Readable is $false when the registry cannot be read.
function Get-DL4MeRegisteredDistributionNames {
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss'
    try {
        $names = @()
        if (Test-Path -LiteralPath $key) {
            $names = @(
                Get-ChildItem -LiteralPath $key -ErrorAction Stop |
                    ForEach-Object { (Get-ItemProperty -LiteralPath $_.PSPath -ErrorAction Stop).DistributionName } |
                    Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
            )
        }
        return [pscustomobject]@{ Readable = $true; Names = $names }
    } catch {
        return [pscustomobject]@{ Readable = $false; Names = @() }
    }
}

function Get-DL4MeWslDistributionList {
    param([int]$TimeoutMilliseconds = 60000)

    $env:WSL_UTF8 = '1'
    $result = Invoke-DL4MeWsl -Arguments @('--list', '--quiet') -TimeoutMilliseconds $TimeoutMilliseconds

    $names = $null
    if (-not $result.TimedOut -and $result.ExitCode -eq 0) {
        $names = @(ConvertFrom-DL4MeWslListText -Text (ConvertFrom-DL4MeWslOutputBytes -Bytes $result.StdoutBytes))
    } else {
        $registered = Get-DL4MeRegisteredDistributionNames
        if ($registered.Readable -and @($registered.Names).Count -eq 0) {
            $names = @()
        }
    }

    if ($null -eq $names) {
        if ($result.TimedOut) {
            $reason = 'wsl --list did not answer in time'
        } else {
            $reason = "wsl --list failed with exit code $($result.ExitCode)"
            if ($result.StderrText) {
                $reason += ": $($result.StderrText)"
            }
        }
        return [pscustomobject]@{ Ok = $false; Names = @(); Default = $null; WslVersions = @{}; Error = $reason }
    }

    # Default distribution and WSL generations are helpful for choosing, but not
    # required: if `--list --verbose` fails, selection simply ignores them.
    $default = $null
    $wslVersions = @{}
    if ($names.Count -gt 0) {
        $verbose = Invoke-DL4MeWsl -Arguments @('--list', '--verbose') -TimeoutMilliseconds $TimeoutMilliseconds
        if (-not $verbose.TimedOut -and $verbose.ExitCode -eq 0) {
            foreach ($entry in (ConvertFrom-DL4MeWslVerboseText -Text (ConvertFrom-DL4MeWslOutputBytes -Bytes $verbose.StdoutBytes))) {
                $wslVersions[$entry.Name.ToLowerInvariant()] = $entry.WslVersion
                if ($entry.IsDefault) {
                    $default = $entry.Name
                }
            }
        }
    }

    return [pscustomobject]@{ Ok = $true; Names = $names; Default = $default; WslVersions = $wslVersions; Error = $null }
}

# Read /etc/os-release (or /usr/lib/os-release) as root without a login shell,
# which also skips Ubuntu's first-run user setup.
function Get-DL4MeOsRelease {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [int]$TimeoutMilliseconds = 30000
    )

    $lastReason = $null
    foreach ($path in @('/etc/os-release', '/usr/lib/os-release')) {
        $result = Invoke-DL4MeWsl -Arguments @('--distribution', $Name, '--user', 'root', '--cd', '/', '--exec', '/bin/cat', $path) -TimeoutMilliseconds $TimeoutMilliseconds
        if ($result.TimedOut) {
            return [pscustomobject]@{ Ok = $false; Values = @{}; Reason = "did not answer within $([int]($TimeoutMilliseconds / 1000)) s" }
        }
        if ($result.ExitCode -eq 0) {
            $values = ConvertFrom-DL4MeOsReleaseText -Text (ConvertFrom-DL4MeWslOutputBytes -Bytes $result.StdoutBytes)
            if ($values.ContainsKey('ID')) {
                return [pscustomobject]@{ Ok = $true; Values = $values; Reason = $null }
            }
            $lastReason = "$path has no ID entry"
            continue
        }
        $lastReason = "reading $path failed with exit code $($result.ExitCode)"
        if ($result.StderrText) {
            $lastReason += ": $($result.StderrText)"
        }
    }
    return [pscustomobject]@{ Ok = $false; Values = @{}; Reason = $lastReason }
}

# Classes: supported, ubuntu-unsupported-version, not-ubuntu.
function Get-DL4MeUbuntuClassification {
    param(
        [Parameter(Mandatory = $true)][hashtable]$OsRelease,
        [version]$MinimumVersion = $script:DL4MeMinimumUbuntuVersion
    )

    $id = ([string]$OsRelease['ID']).ToLowerInvariant()
    $description = [string]$OsRelease['PRETTY_NAME']
    if ([string]::IsNullOrWhiteSpace($description)) {
        $description = (([string]$OsRelease['NAME']) + ' ' + ([string]$OsRelease['VERSION_ID'])).Trim()
    }

    $parsedVersion = $null
    $versionText = [string]$OsRelease['VERSION_ID']
    $candidate = $null
    if ([version]::TryParse($versionText, [ref]$candidate)) {
        $parsedVersion = $candidate
    }

    # Derivatives such as Linux Mint or Pengwin report ID_LIKE=ubuntu but a
    # different ID; they are not selected.
    if ($id -ne 'ubuntu') {
        return [pscustomobject]@{ Class = 'not-ubuntu'; Description = $description; Version = $parsedVersion }
    }
    if ($null -eq $parsedVersion -or $parsedVersion -lt $MinimumVersion) {
        return [pscustomobject]@{ Class = 'ubuntu-unsupported-version'; Description = $description; Version = $parsedVersion }
    }
    return [pscustomobject]@{ Class = 'supported'; Description = $description; Version = $parsedVersion }
}

# Classes: supported, ubuntu-unsupported-version, not-ubuntu, docker-desktop,
# unusable-name, inspect-failed.
function Get-DL4MeDistributionInfo {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [int]$TimeoutMilliseconds = 30000,
        [version]$MinimumVersion = $script:DL4MeMinimumUbuntuVersion
    )

    $info = [pscustomobject]@{ Name = $Name; Class = $null; Detail = $null; Version = $null }

    if ($script:DL4MeDockerDesktopDistributions -contains $Name.ToLowerInvariant()) {
        $info.Class = 'docker-desktop'
        $info.Detail = 'Docker Desktop internal distribution (not checked)'
        return $info
    }
    if (-not (Test-DL4MeWslDistributionName -Name $Name)) {
        $info.Class = 'unusable-name'
        $info.Detail = 'its name has characters other than letters, digits, ".", "_" and "-", so it cannot be passed safely to WSL'
        return $info
    }

    $osRelease = Get-DL4MeOsRelease -Name $Name -TimeoutMilliseconds $TimeoutMilliseconds
    if (-not $osRelease.Ok) {
        $info.Class = 'inspect-failed'
        $info.Detail = "could not be checked: $($osRelease.Reason)"
        return $info
    }

    $classification = Get-DL4MeUbuntuClassification -OsRelease $osRelease.Values -MinimumVersion $MinimumVersion
    $info.Class = $classification.Class
    $info.Version = $classification.Version
    switch ($classification.Class) {
        'supported' { $info.Detail = "$($classification.Description) (supported)" }
        'ubuntu-unsupported-version' { $info.Detail = "$($classification.Description) (older than Ubuntu $MinimumVersion, not supported)" }
        default { $info.Detail = "$($classification.Description) (not Ubuntu)" }
    }
    return $info
}

# Choose the Ubuntu distribution to use. Exit codes (also used by
# discover_ubuntu_wsl.ps1 and Windows_launch.bat):
#   0  = supported Ubuntu found; Name is the exact registered name
#   2  = no Ubuntu installed, and every distribution was checked
#   3  = no supported Ubuntu identified, and at least one distribution could
#        not be checked; never install another Ubuntu in this case
#   4  = only Ubuntu versions older than the minimum are installed
#   5  = the distribution the user chose explicitly cannot be used
#   10 = WSL could not list its distributions
function Invoke-DL4MeUbuntuDiscovery {
    param(
        [string]$PreferredDistribution = 'Ubuntu-24.04',
        [AllowEmptyString()][string]$ExplicitDistribution = '',
        [int]$TimeoutMilliseconds = 30000,
        [version]$MinimumVersion = $script:DL4MeMinimumUbuntuVersion
    )

    $messages = New-Object System.Collections.Generic.List[string]
    $finish = {
        param($code, $name, $reason)
        return [pscustomobject]@{
            ExitCode = $code
            Name     = $name
            Reason   = $reason
            Messages = $messages.ToArray()
        }
    }

    $list = Get-DL4MeWslDistributionList
    if (-not $list.Ok) {
        $messages.Add("WSL could not list its distributions: $($list.Error)")
        return (& $finish 10 $null 'WSL could not list its distributions')
    }

    $names = @($list.Names)
    $inspected = [ordered]@{}
    $inspect = {
        param($registeredName)
        $key = $registeredName.ToLowerInvariant()
        if (-not $inspected.Contains($key)) {
            $info = Get-DL4MeDistributionInfo -Name $registeredName -TimeoutMilliseconds $TimeoutMilliseconds -MinimumVersion $MinimumVersion
            $inspected[$key] = $info
            $messages.Add("${registeredName}: $($info.Detail)")
        }
        return $inspected[$key]
    }
    $findRegistered = {
        param($wanted)
        return ($names | Where-Object { $_ -ieq $wanted } | Select-Object -First 1)
    }

    $explicit = ConvertTo-DL4MeCleanLine -Line $ExplicitDistribution
    if ($explicit -ne '') {
        if (-not (Test-DL4MeWslDistributionName -Name $explicit)) {
            $messages.Add("The chosen distribution name is not valid. Use only letters, digits, '.', '_' and '-'.")
            return (& $finish 5 $null 'the chosen distribution name is not valid')
        }
        $registered = & $findRegistered $explicit
        if (-not $registered) {
            if ($names.Count -gt 0) {
                $messages.Add("Registered WSL distributions: $($names -join ', ')")
            } else {
                $messages.Add('No WSL distributions are registered.')
            }
            return (& $finish 5 $null "the chosen distribution $explicit is not registered in WSL")
        }
        $info = & $inspect $registered
        if ($info.Class -eq 'supported') {
            return (& $finish 0 $registered 'chosen explicitly')
        }
        return (& $finish 5 $null "the chosen distribution $registered cannot be used: $($info.Detail)")
    }

    $preferred = & $findRegistered $PreferredDistribution
    if ($preferred) {
        $info = & $inspect $preferred
        if ($info.Class -eq 'supported') {
            return (& $finish 0 $preferred 'the recommended distribution')
        }
    }

    if ($list.Default) {
        $default = & $findRegistered $list.Default
        if ($default) {
            $info = & $inspect $default
            if ($info.Class -eq 'supported') {
                return (& $finish 0 $default 'your default WSL distribution')
            }
        }
    }

    foreach ($name in $names) {
        $null = & $inspect $name
    }

    $supported = @($inspected.Values | Where-Object { $_.Class -eq 'supported' })
    if ($supported.Count -gt 0) {
        $ranked = @(
            $supported | Sort-Object -Property `
                @{ Expression = { $_.Version }; Descending = $true },
                @{ Expression = {
                        $generation = $list.WslVersions[$_.Name.ToLowerInvariant()]
                        if ($generation -eq 2) { 0 } elseif ($generation -eq 1) { 1 } else { 2 }
                    }; Descending = $false },
                @{ Expression = { $_.Name.ToLowerInvariant() }; Descending = $false }
        )
        $chosen = $ranked[0].Name
        if ($ranked.Count -gt 1) {
            $others = @($ranked | Select-Object -Skip 1 | ForEach-Object { $_.Name })
            $messages.Add("Several supported Ubuntu distributions are installed; using $chosen (newest version). Others: $($others -join ', ').")
            $messages.Add('To use another one, run: Windows_launch.bat --distro <name>')
        }
        return (& $finish 0 $chosen 'the newest supported Ubuntu installed')
    }

    $blocked = @($inspected.Values | Where-Object { $_.Class -eq 'inspect-failed' -or $_.Class -eq 'unusable-name' })
    if ($blocked.Count -gt 0) {
        return (& $finish 3 $null 'some WSL distributions could not be checked')
    }
    $old = @($inspected.Values | Where-Object { $_.Class -eq 'ubuntu-unsupported-version' })
    if ($old.Count -gt 0) {
        return (& $finish 4 $null "only Ubuntu versions older than $MinimumVersion are installed")
    }
    return (& $finish 2 $null 'no Ubuntu distribution is installed')
}
