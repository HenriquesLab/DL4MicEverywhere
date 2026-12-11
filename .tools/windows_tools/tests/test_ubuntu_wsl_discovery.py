"""Ubuntu discovery for the Windows launcher.

The runtime tests run the real PowerShell module (ubuntu_wsl_discovery.ps1)
in Windows PowerShell with Invoke-DL4MeWsl replaced by a scripted fake, so no
WSL distribution is started. The cmd.exe tests run the launcher's own
discovery and argument-parsing blocks against a fake discovery helper. Both
need Windows and are skipped elsewhere; the static tests run everywhere.
"""

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
WINDOWS_TOOLS = REPO_ROOT / ".tools" / "windows_tools"
DISCOVERY_MODULE = WINDOWS_TOOLS / "ubuntu_wsl_discovery.ps1"
DISCOVERY_HELPER = WINDOWS_TOOLS / "discover_ubuntu_wsl.ps1"
INSTALL_HELPER = WINDOWS_TOOLS / "install_ubuntu_wsl.ps1"
WINDOWS_LAUNCH = REPO_ROOT / "Windows_launch.bat"

POWERSHELL = shutil.which("powershell.exe") if sys.platform == "win32" else None
CMD = shutil.which("cmd.exe") if sys.platform == "win32" else None

PROBE = "--distribution {name} --user root --cd / --exec /bin/cat {path}"

HARNESS = r"""
$ErrorActionPreference = 'Stop'
. $env:DL4ME_TEST_MODULE
$scenario = $env:DL4ME_TEST_SCENARIO | ConvertFrom-Json
$global:DL4MeTestCalls = New-Object System.Collections.Generic.List[string]

function Invoke-DL4MeWsl {
    param([string[]]$Arguments, [int]$TimeoutMilliseconds = 30000)
    $key = $Arguments -join ' '
    $global:DL4MeTestCalls.Add($key)
    $property = $scenario.responses.PSObject.Properties[$key]
    if ($null -eq $property) {
        return [pscustomobject]@{ ExitCode = -1; TimedOut = $false; StdoutBytes = [byte[]]@(); StderrText = 'There is no distribution with the supplied name.' }
    }
    $entry = $property.Value
    if ($entry.timeout) {
        return [pscustomobject]@{ ExitCode = $null; TimedOut = $true; StdoutBytes = [byte[]]@(); StderrText = '' }
    }
    return [pscustomobject]@{
        ExitCode    = [int]$entry.exit
        TimedOut    = $false
        StdoutBytes = [Convert]::FromBase64String([string]$entry.stdout)
        StderrText  = [string]$entry.stderr
    }
}

function Get-DL4MeRegisteredDistributionNames {
    if ($scenario.registry_unreadable) { return [pscustomobject]@{ Readable = $false; Names = @() } }
    $names = @()
    if ($null -ne $scenario.registry) { $names = @($scenario.registry) }
    return [pscustomobject]@{ Readable = $true; Names = $names }
}

switch ($scenario.mode) {
    'discover' {
        $result = Invoke-DL4MeUbuntuDiscovery -PreferredDistribution 'Ubuntu-24.04' -ExplicitDistribution ([string]$scenario.explicit) -TimeoutMilliseconds 1000
        $out = [ordered]@{
            ExitCode = $result.ExitCode
            Name     = $result.Name
            Reason   = $result.Reason
            Messages = @($result.Messages)
            Calls    = @($global:DL4MeTestCalls)
        }
    }
    'decode-list' {
        $bytes = [Convert]::FromBase64String([string]$scenario.bytes)
        $out = [ordered]@{ Names = @(ConvertFrom-DL4MeWslListText -Text (ConvertFrom-DL4MeWslOutputBytes -Bytes $bytes)) }
    }
    'decode-verbose' {
        $bytes = [Convert]::FromBase64String([string]$scenario.bytes)
        $entries = @(ConvertFrom-DL4MeWslVerboseText -Text (ConvertFrom-DL4MeWslOutputBytes -Bytes $bytes))
        $out = [ordered]@{ Entries = @($entries | ForEach-Object { [ordered]@{ Name = $_.Name; IsDefault = $_.IsDefault; WslVersion = $_.WslVersion } }) }
    }
}
[Console]::Out.Write(($out | ConvertTo-Json -Depth 6 -Compress))
"""


def utf16(text, bom=False):
    data = text.encode("utf-16-le")
    return b"\xff\xfe" + data if bom else data


def b64(data):
    return base64.b64encode(data).decode("ascii")


def os_release(os_id, version=None, pretty=None, id_like=None):
    lines = [f"ID={os_id}"]
    if version is not None:
        lines.append(f'VERSION_ID="{version}"')
    if id_like:
        lines.append(f"ID_LIKE={id_like}")
    lines.append(f'PRETTY_NAME="{pretty or (os_id + " " + (version or ""))}"')
    return "\n".join(lines) + "\n"


UBUNTU_2404 = os_release("ubuntu", "24.04", "Ubuntu 24.04.1 LTS", "debian")
UBUNTU_2204 = os_release("ubuntu", "22.04", "Ubuntu 22.04.5 LTS", "debian")
UBUNTU_2004 = os_release("ubuntu", "20.04", "Ubuntu 20.04.6 LTS", "debian")
DEBIAN_12 = os_release("debian", "12", "Debian GNU/Linux 12 (bookworm)")
MINT_21 = os_release("linuxmint", "21.3", "Linux Mint 21.3", "'ubuntu debian'")


class Scenario:
    """Scripted answers of the fake wsl.exe for one discovery run."""

    def __init__(self):
        self.names = []
        self.wsl_versions = {}
        self.default = None
        self.responses = {}
        self.explicit = ""
        self.list_entry = None
        self.verbose_entry = None
        self.registry = None
        self.registry_unreadable = False

    def distro(self, name, release=None, wsl=2, default=False, timeout=False, fail=False, usr_lib_only=False):
        self.names.append(name)
        self.wsl_versions[name] = wsl
        if default:
            self.default = name
        etc = PROBE.format(name=name, path="/etc/os-release")
        usr = PROBE.format(name=name, path="/usr/lib/os-release")
        if timeout:
            self.responses[etc] = {"timeout": True}
        elif fail:
            self.responses[etc] = {"exit": 1, "stdout": "", "stderr": "Catastrophic failure"}
            self.responses[usr] = {"exit": 1, "stdout": "", "stderr": "Catastrophic failure"}
        elif usr_lib_only:
            self.responses[etc] = {"exit": 1, "stdout": "", "stderr": "cat: /etc/os-release: No such file"}
            self.responses[usr] = {"exit": 0, "stdout": b64(release.encode("utf-8")), "stderr": ""}
        elif release is not None:
            self.responses[etc] = {"exit": 0, "stdout": b64(release.encode("utf-8")), "stderr": ""}
        return self

    def build(self, list_bytes=None):
        responses = dict(self.responses)
        if self.list_entry is not None:
            responses["--list --quiet"] = self.list_entry
        else:
            if list_bytes is None:
                list_bytes = utf16("".join(name + "\r\n" for name in self.names))
            responses["--list --quiet"] = {"exit": 0, "stdout": b64(list_bytes), "stderr": ""}
        if self.verbose_entry is not None:
            responses["--list --verbose"] = self.verbose_entry
        else:
            lines = ["  NAME            STATE           VERSION"]
            for name in self.names:
                marker = "*" if name == self.default else " "
                lines.append(f"{marker} {name:<15} Stopped         {self.wsl_versions[name]}")
            responses["--list --verbose"] = {"exit": 0, "stdout": b64(utf16("\r\n".join(lines) + "\r\n")), "stderr": ""}
        return {
            "mode": "discover",
            "explicit": self.explicit,
            "responses": responses,
            "registry": self.registry,
            "registry_unreadable": self.registry_unreadable,
        }


@unittest.skipUnless(POWERSHELL, "Windows PowerShell is only available on Windows")
class UbuntuDiscoveryRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.harness = Path(cls.tempdir.name) / "harness.ps1"
        cls.harness.write_text(HARNESS, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tempdir.cleanup()

    def run_harness(self, payload):
        env = dict(os.environ)
        env["DL4ME_TEST_MODULE"] = str(DISCOVERY_MODULE)
        env["DL4ME_TEST_SCENARIO"] = json.dumps(payload)
        completed = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(self.harness)],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def discover(self, scenario, list_bytes=None):
        return self.run_harness(scenario.build(list_bytes))

    def probed(self, result):
        return [call.split()[1] for call in result["Calls"] if call.startswith("--distribution ")]

    # Default and versioned registrations ---------------------------------

    def test_default_ubuntu_2404_is_chosen_after_starting_only_that_distribution(self):
        result = self.discover(Scenario().distro("Ubuntu-24.04", UBUNTU_2404).distro("LabUbuntu", UBUNTU_2204).distro("docker-desktop"))
        self.assertEqual(result["ExitCode"], 0)
        self.assertEqual(result["Name"], "Ubuntu-24.04")
        self.assertEqual(self.probed(result), ["Ubuntu-24.04"])

    def test_generic_and_versioned_ubuntu_names_still_work(self):
        for name, release in (("Ubuntu", UBUNTU_2404), ("Ubuntu-22.04", UBUNTU_2204)):
            with self.subTest(name=name):
                result = self.discover(Scenario().distro(name, release))
                self.assertEqual(result["ExitCode"], 0)
                self.assertEqual(result["Name"], name)

    # Custom registration names --------------------------------------------

    def test_custom_named_ubuntu_is_found_and_its_exact_name_is_returned(self):
        for name in ("LabUbuntu", "microscopy", "my.Lab_Ubuntu-2"):
            with self.subTest(name=name):
                result = self.discover(Scenario().distro("docker-desktop").distro(name, UBUNTU_2404))
                self.assertEqual(result["ExitCode"], 0)
                self.assertEqual(result["Name"], name)
                self.assertNotIn("docker-desktop", self.probed(result))

    def test_os_release_falls_back_to_usr_lib(self):
        result = self.discover(Scenario().distro("LabUbuntu", UBUNTU_2404, usr_lib_only=True))
        self.assertEqual(result["ExitCode"], 0)
        self.assertEqual(result["Name"], "LabUbuntu")

    # Non-Ubuntu distributions ---------------------------------------------

    def test_non_ubuntu_distributions_are_never_chosen(self):
        scenario = Scenario().distro("Debian", DEBIAN_12).distro("Mint", MINT_21).distro("docker-desktop").distro("docker-desktop-data")
        result = self.discover(scenario)
        self.assertEqual(result["ExitCode"], 2)
        self.assertIsNone(result["Name"])
        self.assertEqual(sorted(self.probed(result)), ["Debian", "Mint"])

    def test_debian_registered_as_ubuntu_2404_is_not_used(self):
        result = self.discover(Scenario().distro("Ubuntu-24.04", DEBIAN_12))
        self.assertEqual(result["ExitCode"], 2)
        self.assertTrue(any("Ubuntu-24.04: Debian" in message for message in result["Messages"]))

        result = self.discover(Scenario().distro("Ubuntu-24.04", DEBIAN_12).distro("LabUbuntu", UBUNTU_2204))
        self.assertEqual(result["ExitCode"], 0)
        self.assertEqual(result["Name"], "LabUbuntu")

    # Several Ubuntus: fixed order -----------------------------------------

    def test_preferred_name_wins_over_default_and_newer(self):
        scenario = Scenario().distro("LabUbuntu", UBUNTU_2404, default=True).distro("Ubuntu-24.04", UBUNTU_2204)
        result = self.discover(scenario)
        self.assertEqual(result["Name"], "Ubuntu-24.04")

    def test_default_distribution_wins_over_newer_one(self):
        scenario = Scenario().distro("Newer", UBUNTU_2404).distro("LabUbuntu", UBUNTU_2204, default=True)
        result = self.discover(scenario)
        self.assertEqual(result["Name"], "LabUbuntu")
        self.assertEqual(self.probed(result), ["LabUbuntu"])

    def test_newest_version_then_wsl2_then_name_regardless_of_list_order(self):
        distros = [
            ("Older", UBUNTU_2204, 2),
            ("Zeta", UBUNTU_2404, 2),
            ("Alpha", UBUNTU_2404, 2),
            ("Wsl1", UBUNTU_2404, 1),
        ]
        for ordering in (distros, list(reversed(distros))):
            scenario = Scenario()
            for name, release, wsl in ordering:
                scenario.distro(name, release, wsl=wsl)
            result = self.discover(scenario)
            self.assertEqual(result["ExitCode"], 0)
            self.assertEqual(result["Name"], "Alpha")
            self.assertTrue(any("--distro" in message for message in result["Messages"]))

    # Explicit choice --------------------------------------------------------

    def test_explicit_choice_wins_and_keeps_the_registered_spelling(self):
        scenario = Scenario().distro("Ubuntu-24.04", UBUNTU_2404).distro("LabUbuntu", UBUNTU_2204)
        scenario.explicit = "labubuntu"
        result = self.discover(scenario)
        self.assertEqual(result["ExitCode"], 0)
        self.assertEqual(result["Name"], "LabUbuntu")
        self.assertEqual(self.probed(result), ["LabUbuntu"])

    def test_unusable_explicit_choice_stops_without_fallback(self):
        cases = {
            "Missing": Scenario().distro("Ubuntu-24.04", UBUNTU_2404),
            "Debian": Scenario().distro("Ubuntu-24.04", UBUNTU_2404).distro("Debian", DEBIAN_12),
            "Old": Scenario().distro("Ubuntu-24.04", UBUNTU_2404).distro("Old", UBUNTU_2004),
            "bad name&x": Scenario().distro("Ubuntu-24.04", UBUNTU_2404),
        }
        for explicit, scenario in cases.items():
            with self.subTest(explicit=explicit):
                scenario.explicit = explicit
                result = self.discover(scenario)
                self.assertEqual(result["ExitCode"], 5)
                self.assertIsNone(result["Name"])
                self.assertNotIn("Ubuntu-24.04", self.probed(result))

    # Unicode / NUL-padded list output -------------------------------------

    def test_list_output_encodings_give_the_same_names(self):
        text = "Ubuntu-24.04\r\nLabUbuntu\r\n\r\n  docker-desktop  \r\n"
        variants = {
            "utf16": utf16(text),
            "utf16-bom": utf16(text, bom=True),
            "utf8": text.encode("utf-8"),
            "utf8-bom": b"\xef\xbb\xbf" + text.encode("utf-8"),
            "lf-only": utf16(text.replace("\r\n", "\n")),
            "stray-nul-and-bom": ("﻿Ubuntu-24.04\x00\r\nLabUbuntu\x00\r\ndocker-desktop\r\n").encode("utf-8"),
        }
        for label, data in variants.items():
            with self.subTest(encoding=label):
                result = self.run_harness({"mode": "decode-list", "bytes": b64(data)})
                self.assertEqual(result["Names"], ["Ubuntu-24.04", "LabUbuntu", "docker-desktop"])

    def test_verbose_output_gives_default_and_wsl_generation_whatever_the_header(self):
        text = "  NOMBRE      ESTADO      VERSIÓN\r\n* LabUbuntu   Running     2\r\n  Old         Stopped     1\r\n"
        for data in (utf16(text), text.encode("utf-8")):
            result = self.run_harness({"mode": "decode-verbose", "bytes": b64(data)})
            self.assertEqual(
                result["Entries"],
                [
                    {"Name": "LabUbuntu", "IsDefault": True, "WslVersion": 2},
                    {"Name": "Old", "IsDefault": False, "WslVersion": 1},
                ],
            )

    def test_custom_name_is_found_from_utf8_list_output(self):
        scenario = Scenario().distro("LabUbuntu", UBUNTU_2404)
        result = self.discover(scenario, list_bytes=b"\xef\xbb\xbfLabUbuntu\r\n")
        self.assertEqual(result["Name"], "LabUbuntu")

    # Inspection failures ----------------------------------------------------

    def test_inspection_failures_block_installation(self):
        scenario = Scenario().distro("Slow", timeout=True).distro("Broken", fail=True).distro("Debian", DEBIAN_12)
        result = self.discover(scenario)
        self.assertEqual(result["ExitCode"], 3)
        messages = "\n".join(result["Messages"])
        self.assertIn("Slow: could not be checked: did not answer within 1 s", messages)
        self.assertIn("Broken: could not be checked", messages)
        self.assertIn("Catastrophic failure", messages)

    def test_inspection_failure_does_not_hide_a_supported_ubuntu(self):
        scenario = Scenario().distro("Broken", fail=True).distro("LabUbuntu", UBUNTU_2404)
        result = self.discover(scenario)
        self.assertEqual(result["ExitCode"], 0)
        self.assertEqual(result["Name"], "LabUbuntu")
        self.assertTrue(any(message.startswith("Broken: could not be checked") for message in result["Messages"]))

    def test_unusable_name_is_never_started_and_blocks_installation(self):
        result = self.discover(Scenario().distro("my distro", UBUNTU_2404))
        self.assertEqual(result["ExitCode"], 3)
        self.assertEqual(self.probed(result), [])

    def test_only_old_ubuntu_reports_unsupported_version(self):
        result = self.discover(Scenario().distro("Ubuntu-20.04", UBUNTU_2004).distro("Debian", DEBIAN_12))
        self.assertEqual(result["ExitCode"], 4)

        result = self.discover(Scenario().distro("Ubuntu-20.04", UBUNTU_2004).distro("Broken", fail=True))
        self.assertEqual(result["ExitCode"], 3)

    # Listing failures -------------------------------------------------------

    def test_no_distributions_means_install(self):
        result = self.discover(Scenario())
        self.assertEqual(result["ExitCode"], 2)

    def test_failed_list_with_empty_registry_means_no_distributions(self):
        scenario = Scenario()
        scenario.list_entry = {"exit": -1, "stdout": "", "stderr": "Windows Subsystem for Linux has no installed distributions."}
        scenario.registry = []
        result = self.discover(scenario)
        self.assertEqual(result["ExitCode"], 2)

    def test_failed_list_with_registered_distributions_is_a_wsl_error(self):
        for registry, unreadable in ((["LabUbuntu"], False), (None, True)):
            with self.subTest(registry=registry, unreadable=unreadable):
                scenario = Scenario()
                scenario.list_entry = {"exit": 1, "stdout": "", "stderr": "The service did not respond."}
                scenario.registry = registry
                scenario.registry_unreadable = unreadable
                result = self.discover(scenario)
                self.assertEqual(result["ExitCode"], 10)
                self.assertIn("The service did not respond.", "\n".join(result["Messages"]))

        scenario = Scenario()
        scenario.list_entry = {"timeout": True}
        scenario.registry = ["LabUbuntu"]
        self.assertEqual(self.discover(scenario)["ExitCode"], 10)


def extract(text, start_marker, end_marker):
    """Slice from a line starting with start_marker to the first full line
    equal to end_marker after it (both markers include their trailing newline)."""
    start = text.index("\n" + start_marker) + 1
    end = text.index("\n" + end_marker, start) + 1 + len(end_marker)
    return text[start:end]


@unittest.skipUnless(CMD and POWERSHELL, "cmd.exe is only available on Windows")
class LauncherDispatchRuntimeTests(unittest.TestCase):
    """Run the launcher's own discovery blocks in cmd.exe with a fake helper."""

    LABELS = (
        "verify_ubuntu",
        "ubuntu_not_found",
        "ubuntu_inspection_failed",
        "ubuntu_version_unsupported",
        "ubuntu_explicit_unusable",
        "wsl_not_ready",
        "ubuntu_discovery_failed",
        "show_usage",
        "unknown_argument",
        "distro_argument_missing",
    )

    @classmethod
    def setUpClass(cls):
        launcher = WINDOWS_LAUNCH.read_bytes().decode("ascii").replace("\r\n", "\n")
        dispatch = extract(launcher, ":query_wsl_distributions\n", "goto :ubuntu_discovery_failed\n")
        subroutine = extract(launcher, ":discover_ubuntu\n", "exit /b %UBUNTU_DISCOVERY_EXIT%\n")
        arguments = extract(launcher, ":parse_arguments\n", ":arguments_parsed\n")

        cls.tempdir = tempfile.TemporaryDirectory()
        base = Path(cls.tempdir.name) / "base dir"
        tools = base / ".tools" / "windows_tools"
        tools.mkdir(parents=True)
        (tools / "discover_ubuntu_wsl.ps1").write_text(
            "param([string]$PreferredDistribution)\r\n"
            "[Console]::Error.WriteLine('      fake progress on stderr')\r\n"
            "if ($env:FAKE_NAME) { Write-Output $env:FAKE_NAME }\r\n"
            "exit [int]$env:FAKE_EXIT\r\n",
            encoding="utf-8",
        )
        stubs = "".join(f":{label}\necho RESULT {label} [%UBUNTU_DISTRO%]\nexit /b 0\n\n" for label in cls.LABELS)
        harness = (
            "@echo off\nsetlocal EnableExtensions\n"
            f'set "BASEDIR={base}"\n'
            'set "PREFERRED_UBUNTU_DISTRO=Ubuntu-24.04"\n'
            "if \"%~1\"==\"--args\" (shift & goto :parse_arguments)\n"
            f"{dispatch}\n"
            f"{arguments}"
            "echo RESULT parsed [%DL4ME_WSL_DISTRO%]\nexit /b 0\n\n"
            f"{stubs}"
            f"{subroutine}"
        )
        cls.harness = Path(cls.tempdir.name) / "harness.bat"
        cls.harness.write_bytes(harness.replace("\n", "\r\n").encode("ascii"))

    @classmethod
    def tearDownClass(cls):
        cls.tempdir.cleanup()

    def run_bat(self, *args, fake_exit=0, fake_name="", distro_env=None):
        env = dict(os.environ)
        env["FAKE_EXIT"] = str(fake_exit)
        env["FAKE_NAME"] = fake_name
        env.pop("DL4ME_WSL_DISTRO", None)
        if distro_env is not None:
            env["DL4ME_WSL_DISTRO"] = distro_env
        completed = subprocess.run(
            [CMD, "/d", "/c", str(self.harness), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
            check=False,
        )
        lines = [line for line in completed.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertEqual(len(lines), 1, completed.stdout + completed.stderr)
        return lines[0], completed

    def test_each_discovery_result_reaches_its_own_label(self):
        expected = {
            2: "RESULT ubuntu_not_found []",
            3: "RESULT ubuntu_inspection_failed []",
            4: "RESULT ubuntu_version_unsupported []",
            5: "RESULT ubuntu_explicit_unusable []",
            10: "RESULT wsl_not_ready []",
            1: "RESULT ubuntu_discovery_failed []",
            7: "RESULT ubuntu_discovery_failed []",
        }
        for code, line in expected.items():
            with self.subTest(code=code):
                self.assertEqual(self.run_bat(fake_exit=code)[0], line)

    def test_found_name_is_used_exactly_and_progress_stays_on_stderr(self):
        line, completed = self.run_bat(fake_exit=0, fake_name="LabUbuntu")
        self.assertEqual(line, "RESULT verify_ubuntu [LabUbuntu]")
        self.assertIn("fake progress on stderr", completed.stderr)

    def test_success_without_a_name_is_not_treated_as_found(self):
        self.assertEqual(self.run_bat(fake_exit=0)[0], "RESULT ubuntu_discovery_failed []")

    def test_distro_argument_and_environment_variable(self):
        self.assertEqual(self.run_bat("--args", "--distro", "LabUbuntu")[0], "RESULT parsed [LabUbuntu]")
        self.assertEqual(self.run_bat("--args", "/distro", "LabUbuntu")[0], "RESULT parsed [LabUbuntu]")
        self.assertEqual(self.run_bat("--args", distro_env="FromEnv")[0], "RESULT parsed [FromEnv]")
        self.assertEqual(self.run_bat("--args", "--distro", "LabUbuntu", distro_env="FromEnv")[0], "RESULT parsed [LabUbuntu]")
        self.assertEqual(self.run_bat("--args", "--distro")[0], "RESULT distro_argument_missing []")
        self.assertEqual(self.run_bat("--args", "--bogus")[0], "RESULT unknown_argument []")
        self.assertEqual(self.run_bat("--args", "--help")[0], "RESULT show_usage []")


class LauncherStaticTests(unittest.TestCase):
    def setUp(self):
        self.launcher = WINDOWS_LAUNCH.read_bytes().decode("ascii").replace("\r\n", "\n")
        self.install = INSTALL_HELPER.read_text(encoding="utf-8")
        self.helper = DISCOVERY_HELPER.read_text(encoding="utf-8")

    def test_discovery_exit_code_is_kept(self):
        block = extract(self.launcher, ":discover_ubuntu\n", "exit /b %UBUNTU_DISCOVERY_EXIT%\n")
        self.assertNotIn("for /f \"usebackq delims=\" %%D in (`", block)
        self.assertIn('> "%UBUNTU_DISCOVERY_OUTPUT%"', block)
        self.assertIn('set "UBUNTU_DISCOVERY_EXIT=%ERRORLEVEL%"', block)

    def test_only_no_ubuntu_or_old_ubuntu_reaches_the_installer(self):
        self.assertEqual(self.launcher.count("goto :ubuntu_not_found"), 1)
        self.assertIn('if "%UBUNTU_DISCOVERY_RESULT%"=="2" goto :ubuntu_not_found', self.launcher)
        self.assertEqual(self.launcher.count("goto :offer_ubuntu_install"), 1)
        unsupported = extract(self.launcher, ":ubuntu_version_unsupported\n", "goto :offer_ubuntu_install\n")
        self.assertIn("-UnsupportedUbuntuPresent", unsupported)
        self.assertEqual(self.launcher.count("install_ubuntu_wsl.ps1\" -Distribution"), 1)
        for label in (":ubuntu_inspection_failed\n", ":ubuntu_explicit_unusable\n", ":ubuntu_discovery_failed\n"):
            block = extract(self.launcher, label, "exit /b 1\n")
            self.assertNotIn("goto :", block)
            prose = block.replace("\necho ", " ").lower()
            self.assertTrue("nothing was installed" in prose or "nor installs ubuntu" in prose, prose)

    def test_old_list_precheck_no_longer_sends_errors_to_the_installer(self):
        block = extract(self.launcher, ":query_wsl_distributions\n", "goto :ubuntu_discovery_failed\n")
        self.assertNotIn("wsl.exe --list --quiet", block)
        self.assertIn('if "%UBUNTU_DISCOVERY_RESULT%"=="10" goto :wsl_not_ready', block)

    def test_distro_choice_reaches_helper_through_environment_only(self):
        self.assertLess(self.launcher.index(":parse_arguments\n"), self.launcher.index(" -File "))
        self.assertIn('set "DL4ME_WSL_DISTRO=%~2"', self.launcher)
        self.assertNotIn("-ExplicitDistribution", self.launcher)
        self.assertIn("$env:DL4ME_WSL_DISTRO", self.helper)

    def test_install_helper_checks_os_before_reporting_installed(self):
        start = self.install.index("if (Test-DistributionListed -Distro $Distribution) {")
        already = self.install[start:self.install.index("exit $existingResult", start)]
        self.assertIn("Test-InstalledDistributionIsSupportedUbuntu -Distro $Distribution", already)
        after = self.install[self.install.index("Ensuring $Distribution uses WSL 2"):]
        self.assertIn("Test-InstalledDistributionIsSupportedUbuntu -Distro $Distribution -TimeoutMilliseconds 120000", after)
        self.assertIn("#   16 = ", self.install)
        self.assertIn("#   17 = ", self.install)
        self.assertIn('"%UBUNTU_INSTALL_RESULT%"=="16" goto :ubuntu_name_taken', self.launcher)
        self.assertIn('"%UBUNTU_INSTALL_RESULT%"=="17" goto :ubuntu_install_unverified', self.launcher)

    def test_minimum_ubuntu_version_is_2204(self):
        module = DISCOVERY_MODULE.read_text(encoding="utf-8")
        self.assertIn("$script:DL4MeMinimumUbuntuVersion = [version]'22.04'", module)
        self.assertIn("if ($id -ne 'ubuntu')", module)


if __name__ == "__main__":
    unittest.main()
