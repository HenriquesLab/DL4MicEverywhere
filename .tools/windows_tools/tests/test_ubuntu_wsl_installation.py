from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).resolve().parents[3]
WINDOWS_TOOLS = REPO_ROOT / ".tools" / "windows_tools"
WINDOWS_LAUNCH = REPO_ROOT / "Windows_launch.bat"
INSTALL_HELPER = REPO_ROOT / ".tools" / "windows_tools" / "install_ubuntu_wsl.ps1"
DISCOVERY_HELPER = REPO_ROOT / ".tools" / "windows_tools" / "discover_ubuntu_wsl.ps1"
DISCOVERY_MODULE = REPO_ROOT / ".tools" / "windows_tools" / "ubuntu_wsl_discovery.ps1"
READINESS_HELPER = REPO_ROOT / ".tools" / "windows_tools" / "wsl_readiness.ps1"
VERSION_HELPER = REPO_ROOT / ".tools" / "windows_tools" / "check_wsl_distribution_version.ps1"
CONVERSION_HELPER = REPO_ROOT / ".tools" / "windows_tools" / "convert_wsl_distribution_to_v2.ps1"
USER_DISCOVERY_HELPER = REPO_ROOT / ".tools" / "windows_tools" / "discover_ubuntu_user.ps1"
USER_CREATION_HELPER = REPO_ROOT / ".tools" / "windows_tools" / "create_ubuntu_user.ps1"
DOCKER_USER_ACCESS_HELPER = REPO_ROOT / ".tools" / "windows_tools" / "ensure_ubuntu_docker_user_access.ps1"
PRE_LAUNCH_TEST = REPO_ROOT / ".tools" / "bash_tools" / "pre_launch_test.sh"


class UbuntuWslInstallationTests(unittest.TestCase):
    def test_launcher_prefers_ubuntu_2404_and_invokes_helper(self):
        text = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        self.assertIn('PREFERRED_UBUNTU_DISTRO=Ubuntu-24.04', text)
        self.assertIn('install_ubuntu_wsl.ps1', text)
        self.assertIn(':discover_ubuntu', text)
        self.assertIn(':verify_ubuntu', text)
        self.assertLess(text.index(':check_wsl'), text.index(':check_docker'))

    def test_helper_uses_official_wsl_installation_flow(self):
        text = INSTALL_HELPER.read_text(encoding="utf-8")
        self.assertIn("Ubuntu-24.04", text)
        self.assertIn("& wsl.exe --list --online", text)
        self.assertIn("'--install', '--distribution'", text)
        self.assertIn("'--no-launch'", text)
        self.assertIn("'--web-download'", text)
        self.assertNotIn("Add-AppxPackage", text)
        self.assertNotIn("--set-default", text)

    def test_helper_requires_explicit_user_consent(self):
        text = INSTALL_HELPER.read_text(encoding="utf-8")
        self.assertIn("Show-UbuntuConsentDialog", text)
        self.assertIn("Install Ubuntu", text)
        self.assertIn("installation was cancelled by the user", text)

    def test_launcher_handles_helper_result_codes(self):
        text = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        for code in ("0", "2", "10", "11", "12", "13", "14", "15", "16", "17"):
            self.assertIn(f'"%UBUNTU_INSTALL_RESULT%"=="{code}"', text)

    def test_discovery_is_normalized_in_powershell(self):
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        helper = DISCOVERY_HELPER.read_text(encoding="utf-8")

        self.assertIn("discover_ubuntu_wsl.ps1", launcher)
        self.assertNotIn('findstr /i /x /c:"%PREFERRED_UBUNTU_DISTRO%"', launcher)
        self.assertNotIn('findstr /i /b /c:"Ubuntu"', launcher)
        shared = DISCOVERY_MODULE.read_text(encoding="utf-8")
        self.assertIn("ubuntu_wsl_discovery.ps1", helper)
        self.assertIn("Invoke-DL4MeUbuntuDiscovery", helper)
        self.assertIn("'--list', '--quiet'", shared)
        self.assertIn("Replace([string][char]0, '')", shared)
        self.assertIn("Replace([string][char]0xFEFF, '')", shared)
        self.assertIn("& $findRegistered $PreferredDistribution", shared)
        self.assertIn("$_ -ieq $wanted", shared)

    def test_fresh_install_uses_known_distribution_name_without_rediscovery(self):
        # The installer checks /etc/os-release of the name it registered (exit
        # 16/17 otherwise), so the launcher reuses that name without searching
        # the other distributions again.
        text = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        block = text[text.index("\n:ubuntu_install_completed\n"):text.index("\n:ubuntu_install_cancelled\n")]
        self.assertIn('set "UBUNTU_DISTRO=%PREFERRED_UBUNTU_DISTRO%"', block)
        self.assertNotIn("call :discover_ubuntu", block)

    def test_readiness_probe_uses_linux_root_and_preserves_diagnostics(self):
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        readiness = READINESS_HELPER.read_text(encoding="utf-8")

        self.assertIn("wsl_readiness.ps1", launcher)
        self.assertIn('type "%TEMP%\\dl4me_wsl_probe_stderr.txt"', launcher)
        self.assertIn("--user root --cd / --exec /bin/true", readiness)
        self.assertIn('1> $StdoutPath 2> $StderrPath', readiness)


    def test_wsl2_detection_uses_verbose_wsl_metadata_not_kernel_grep(self):
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        helper = VERSION_HELPER.read_text(encoding="utf-8")

        self.assertIn("check_wsl_distribution_version.ps1", launcher)
        self.assertNotIn("/proc/sys/kernel/osrelease", launcher)
        self.assertNotIn("microsoft-standard|WSL2", launcher)
        self.assertIn("--list --verbose", helper)
        self.assertIn("Replace([string][char]0, '')", helper)
        self.assertIn("$version -eq '2'", helper)
        self.assertIn("$version -eq '1'", helper)

    def test_fresh_install_explicitly_configures_ubuntu_as_wsl2(self):
        helper = INSTALL_HELPER.read_text(encoding="utf-8")
        self.assertIn("& wsl.exe --set-version $Distribution 2", helper)
        self.assertIn("exit 14", helper)

    def test_fresh_install_converts_only_when_not_already_wsl2(self):
        # Current WSL registers new distributions as WSL 2 already, and
        # `wsl --set-version` then fails with WSL_E_VM_MODE_INVALID_STATE.
        helper = INSTALL_HELPER.read_text(encoding="utf-8")
        guard = "if ((Get-WslDistributionGeneration -Distro $Distribution) -ne 0) {"
        self.assertIn(guard, helper)
        self.assertLess(helper.index(guard), helper.index("& wsl.exe --set-version $Distribution 2"))
        # Success is judged by querying WSL again, not by the exit code.
        after = helper[helper.index("& wsl.exe --set-version $Distribution 2"):]
        self.assertLess(after.index("Get-WslDistributionGeneration"), after.index("exit 14"))

    def test_conversion_rechecks_wsl_generation_after_set_version(self):
        helper = CONVERSION_HELPER.read_text(encoding="utf-8")
        after = helper[helper.index("& wsl.exe --set-version $Distribution 2"):]
        self.assertIn("Get-WslDistributionGeneration", after)
        self.assertIn('. "$PSScriptRoot\\wsl_common.ps1"', helper)

    def test_unregistered_distro_after_successful_install_requests_restart(self):
        helper = INSTALL_HELPER.read_text(encoding="utf-8")
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        not_listed = helper[helper.index("if (-not (Test-DistributionListed -Distro $Distribution)) {\n        # When"):]
        self.assertIn("Request-WindowsRestart", not_listed[:900])
        self.assertIn('. "$PSScriptRoot\\wsl_common.ps1"', helper)
        self.assertIn('"%UBUNTU_INSTALL_RESULT%"=="12" goto :ubuntu_restart_required', launcher)
        self.assertIn('"%UBUNTU_INSTALL_RESULT%"=="20" goto :wsl_restart_scheduled', launcher)
        self.assertNotIn("ubuntu_installed_not_found", launcher)

    def test_existing_wsl1_distro_can_be_converted_automatically(self):
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        helper = CONVERSION_HELPER.read_text(encoding="utf-8")

        self.assertIn(":ubuntu_convert_to_wsl2", launcher)
        self.assertIn("convert_wsl_distribution_to_v2.ps1", launcher)
        self.assertIn("& wsl.exe --set-version $Distribution 2", helper)
        self.assertIn("MessageBoxButtons]::YesNo", helper)

    def test_ubuntu_discovery_never_returns_names_needing_cmd_quotes(self):
        # Ubuntu is identified by /etc/os-release, not by a name pattern, and
        # only names that cmd.exe can pass unquoted are ever returned.
        helper = DISCOVERY_HELPER.read_text(encoding="utf-8")
        shared = DISCOVERY_MODULE.read_text(encoding="utf-8")
        self.assertNotIn("^Ubuntu(?:$|-[0-9].*)", helper + shared)
        self.assertIn("'^[A-Za-z0-9._-]+$'", shared)
        self.assertIn("/etc/os-release", shared)

    def test_launcher_does_not_wrap_normalized_distro_tokens_in_cmd_quotes(self):
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        self.assertNotIn('-Distro "%UBUNTU_DISTRO%"', launcher)
        self.assertNotIn('-Distribution "%UBUNTU_DISTRO%"', launcher)
        self.assertNotIn('-d "%UBUNTU_DISTRO%"', launcher)
        self.assertIn('-Distro %UBUNTU_DISTRO%', launcher)
        self.assertIn('-Distribution %UBUNTU_DISTRO%', launcher)
        self.assertIn('-d %UBUNTU_DISTRO%', launcher)


    def test_launcher_resolves_and_explicitly_uses_non_root_ubuntu_user(self):
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        helper = USER_DISCOVERY_HELPER.read_text(encoding="utf-8")

        self.assertIn('set "UBUNTU_USER="', launcher)
        self.assertIn("discover_ubuntu_user.ps1", launcher)
        self.assertIn("Ubuntu user: %UBUNTU_USER%", launcher)
        self.assertIn("wsl.exe -d %UBUNTU_DISTRO% -u root --cd / --exec /usr/bin/env docker info", launcher)
        self.assertIn("wsl.exe -d %UBUNTU_DISTRO% -u %UBUNTU_USER% --exec /usr/bin/env DL4ME_WINDOWS_WRAPPER=1", launcher)
        self.assertNotIn("wsl.exe -d %UBUNTU_DISTRO% -u %UBUNTU_USER% --exec /usr/bin/env docker info", launcher)
        self.assertNotIn("wsl.exe -d %UBUNTU_DISTRO% --exec /usr/bin/env docker info", launcher)
        self.assertNotIn("wsl.exe -d %UBUNTU_DISTRO% --exec /usr/bin/env DL4ME_WINDOWS_WRAPPER=1", launcher)

        self.assertIn("/etc/wsl.conf", helper)
        self.assertIn("/etc/passwd", helper)
        self.assertIn("--exec /usr/bin/id -u $Name", helper)
        self.assertIn("return ($uid -gt 0)", helper)
        self.assertNotIn("getent passwd 1000", helper)
        self.assertNotIn("$uid -eq 1000", helper)

    def test_docker_integration_probe_is_root_then_user_access_is_verified(self):
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")

        integration_start = launcher.index("\n:check_docker_integration\n")
        launch_start = launcher.index("\n:launch_application\n")
        integration_block = launcher[integration_start:launch_start]
        launch_block = launcher[launch_start:]

        self.assertIn("-u root --cd / --exec /usr/bin/env docker info", integration_block)
        self.assertIn("ensure_ubuntu_docker_user_access.ps1", integration_block)
        self.assertIn("-Distribution %UBUNTU_DISTRO% -User %UBUNTU_USER%", integration_block)
        self.assertIn('DOCKER_USER_ACCESS_RESULT=%ERRORLEVEL%', integration_block)
        self.assertIn("-u %UBUNTU_USER% --exec /usr/bin/env DL4ME_WINDOWS_WRAPPER=1", launch_block)

    def test_docker_user_access_helper_treats_native_permission_denied_as_exit_code(self):
        helper = DOCKER_USER_ACCESS_HELPER.read_text(encoding="utf-8")

        # The first docker-info probe is expected to fail for a user that lacks
        # socket access. Native stderr must not trip the script-wide
        # ErrorActionPreference=Stop before LASTEXITCODE can be classified.
        self.assertIn("$previousErrorActionPreference = $ErrorActionPreference", helper)
        self.assertGreaterEqual(helper.count("$ErrorActionPreference = 'Continue'"), 2)
        self.assertGreaterEqual(helper.count("$exitCode = $LASTEXITCODE"), 2)
        self.assertGreaterEqual(helper.count("$ErrorActionPreference = $previousErrorActionPreference"), 2)

    def test_docker_user_access_helper_repairs_only_standard_docker_group_case(self):
        helper = DOCKER_USER_ACCESS_HELPER.read_text(encoding="utf-8")

        self.assertIn("Test-DockerAccess -RunAs $User", helper)
        self.assertIn("Test-DockerAccess -RunAs 'root'", helper)
        self.assertIn("/var/run/docker.sock", helper)
        self.assertIn("$socketGroup -ne 'docker'", helper)
        self.assertIn("'/usr/sbin/usermod', '-aG', 'docker', $User", helper)
        self.assertIn("Show-DockerAccessConsentDialog", helper)
        self.assertIn("Grant Docker Access", helper)
        self.assertNotIn("chmod 666", helper)
        self.assertNotIn("usermod -aG root", helper)

    def test_windows_wrapped_linux_prelaunch_does_not_offer_to_restart_desktop(self):
        text = PRE_LAUNCH_TEST.read_text(encoding="utf-8")

        self.assertIn('DL4ME_WINDOWS_WRAPPER:-0', text)
        self.assertIn("not a stopped Docker daemon", text)
        wrapper_block = text[text.index('if [[ "${DL4ME_WINDOWS_WRAPPER:-0}"'):text.index('fi\n        /bin/bash "$BASEDIR/pre_build_launch/check_docker_daemon.sh"')]
        self.assertNotIn("docker_desktop_gui.tcl", wrapper_block)


    def test_user_discovery_prefers_wsl_conf_and_only_falls_back_unambiguously(self):
        helper = USER_DISCOVERY_HELPER.read_text(encoding="utf-8")

        self.assertIn("Get-ConfiguredDefaultUser", helper)
        self.assertIn("Get-RegularHomeUsers", helper)
        self.assertIn("-ieq 'user'", helper)
        self.assertIn("(?i:default)", helper)
        self.assertIn("$regularUsers.Count -eq 1", helper)
        self.assertIn("$uid -lt 1000 -or $uid -ge 65534", helper)
        self.assertIn("$linuxHomeDirectory.StartsWith('/home/')", helper)

    def test_user_discovery_distinguishes_uninitialized_from_ambiguous_state(self):
        helper = USER_DISCOVERY_HELPER.read_text(encoding="utf-8")

        self.assertIn("if ($regularUsers.Count -eq 0)", helper)
        self.assertIn("exit 2", helper)
        self.assertIn("exit 3", helper)
        self.assertLess(helper.index("if ($regularUsers.Count -eq 0)"), helper.index("exit 3"))

    def test_launcher_offers_guarded_user_creation_when_discovery_fails(self):
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")

        verify_block = launcher[
            launcher.index("rem Resolve the configured non-root Linux account explicitly."):
            launcher.index("rem =============================================================================\nrem 2. Docker Desktop discovery")
        ]
        self.assertIn('set "UBUNTU_USER_DISCOVERY_RESULT=%ERRORLEVEL%"', verify_block)
        self.assertIn('if not "%UBUNTU_USER_DISCOVERY_RESULT%"=="0" goto :ubuntu_user_setup_required', verify_block)

        recovery_start = launcher.index("\n:ubuntu_user_setup_required\n")
        recovery_end = launcher.index("\n:ubuntu_user_not_ready\n")
        recovery = launcher[recovery_start:recovery_end]
        self.assertIn("create_ubuntu_user.ps1", recovery)
        self.assertIn("-Distribution %UBUNTU_DISTRO%", recovery)
        self.assertIn("call :discover_ubuntu_user", recovery)
        self.assertIn("goto :ubuntu_user_setup_still_incomplete", recovery)
        self.assertIn('if "%UBUNTU_USER_SETUP_RESULT%"=="3" goto :ubuntu_user_not_ready', recovery)
        self.assertNotIn("run_ubuntu_oobe.ps1", recovery)

    def test_launcher_preserves_user_discovery_helper_exit_code(self):
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        start = launcher.index("\n:discover_ubuntu_user\n")
        end = launcher.index("\n:discover_docker\n")
        block = launcher[start:end]

        self.assertIn('> "%UBUNTU_USER_OUTPUT%"', block)
        self.assertIn('set "UBUNTU_USER_DISCOVERY_RESULT=%ERRORLEVEL%"', block)
        self.assertIn('exit /b %UBUNTU_USER_DISCOVERY_RESULT%', block)

    def test_install_helper_defers_user_creation_to_launcher(self):
        text = INSTALL_HELPER.read_text(encoding="utf-8")
        self.assertIn('. "$PSScriptRoot\\ubuntu_wsl_discovery.ps1"', text)
        self.assertNotIn("function Normalize-WslDistributionName", text)
        self.assertIn("create the normal Ubuntu user with your input", text)
        self.assertNotIn("/usr/sbin/useradd", text)
        self.assertNotIn("/usr/bin/passwd", text)

    def test_user_creation_helper_lets_user_choose_account_and_password_in_ubuntu(self):
        helper = USER_CREATION_HELPER.read_text(encoding="utf-8")

        self.assertIn("Read-Host", helper)
        self.assertIn("Ubuntu username", helper)
        self.assertIn("/usr/sbin/useradd -m -U -s /bin/bash", helper)
        self.assertIn("/usr/bin/passwd $user", helper)
        self.assertIn("/usr/sbin/usermod -aG sudo $user", helper)
        self.assertIn("/usr/bin/getent', 'group'", helper)
        self.assertIn("/usr/sbin/groupdel $User", helper)
        self.assertIn("Your password will be entered directly into Ubuntu", helper)
        self.assertNotIn("ConvertTo-SecureString", helper)
        self.assertNotIn("chpasswd", helper)

    def test_windows_helpers_do_not_assign_to_powershell_home_automatic_variable(self):
        # PowerShell variable names are case-insensitive. $HOME is a built-in
        # read-only automatic variable, so assignments such as `$home = ...`
        # fail at runtime even though the casing looks like a local variable.
        for helper_path in WINDOWS_TOOLS.glob("*.ps1"):
            helper = helper_path.read_text(encoding="utf-8")
            self.assertNotRegex(
                helper,
                r"(?im)^\s*\$home\s*=",
                msg=f"{helper_path.name} assigns to PowerShell's read-only $HOME variable",
            )

    def test_user_creation_helper_refuses_to_modify_existing_regular_user_state(self):
        helper = USER_CREATION_HELPER.read_text(encoding="utf-8")

        self.assertIn("Get-RegularHomeUsers", helper)
        self.assertIn("if ($existingUsers.Count -gt 0)", helper)
        self.assertIn("will not create another account automatically", helper)
        self.assertIn("exit 3", helper)

    def test_user_creation_helper_sets_default_user_and_validates_non_root_uid(self):
        helper = USER_CREATION_HELPER.read_text(encoding="utf-8")

        self.assertIn("Set-WslDefaultUser", helper)
        self.assertIn("[user]", helper)
        self.assertIn('default=$User', helper)
        self.assertIn("/usr/bin/tee /etc/wsl.conf", helper)
        self.assertIn("--terminate $Distribution", helper)
        self.assertIn("'/usr/bin/id', '-u'", helper)
        self.assertIn("$uid -le 0", helper)

    def test_windows_launcher_never_runs_application_as_root(self):
        launcher = WINDOWS_LAUNCH.read_text(encoding="utf-8")
        launch_start = launcher.index("\n:launch_application\n")
        launch_block = launcher[launch_start:]

        self.assertIn("-u %UBUNTU_USER% --exec /usr/bin/env DL4ME_WINDOWS_WRAPPER=1", launch_block)
        self.assertNotIn("-u root --exec /usr/bin/env DL4ME_WINDOWS_WRAPPER=1", launch_block)
        self.assertIn("it never runs the app", launcher)


if __name__ == "__main__":
    unittest.main()
