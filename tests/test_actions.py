"""Tests for the composite actions in .github/actions/."""

import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACTIONS = ROOT / ".github" / "actions"


def action_files():
    return sorted(ACTIONS.glob("*/action.yml"))


def find_bash():
    # On Windows, PATH finds WSL's System32\bash.exe first; the actions run under Git Bash.
    if sys.platform == "win32":
        git = shutil.which("git")
        if git:
            candidate = Path(git).resolve().parent.parent / "bin" / "bash.exe"
            if candidate.is_file():
                return str(candidate)
    return shutil.which("bash") or "bash"


def run_script(path, env):
    full = {**os.environ, **env}
    return subprocess.run(
        [find_bash(), str(path)], env=full, capture_output=True, text=True
    )


class ActionStructure(unittest.TestCase):
    def test_expected_actions_exist(self):
        found = {f.parent.name for f in action_files()}
        self.assertEqual(
            found,
            {"setup-cpp", "cmake-build", "setup-rust", "cargo-check", "cargo-build",
             "cargo-deps", "cargo-crap", "build-docs", "update-infra", "check-version",
             "cargo-release", "package-nfpm", "package-appimage", "package-flatpak",
             "package-macos", "package-windows", "release-manifest", "publish-release",
             "free-disk-space"},
        )

    def test_every_action_is_composite_and_documented(self):
        for f in action_files():
            text = f.read_text(encoding="utf-8")
            with self.subTest(action=f.parent.name):
                self.assertRegex(text, r"(?m)^name:\s*\S")
                self.assertRegex(text, r"(?m)^description:\s*\S")
                self.assertRegex(text, r"(?m)^\s+using:\s*composite\s*$")

    def test_every_run_step_names_a_shell(self):
        for f in action_files():
            text = f.read_text(encoding="utf-8")
            runs = len(re.findall(r"(?m)^\s*(?:- )?run:", text))
            shells = len(re.findall(r"(?m)^\s*(?:- )?shell:", text))
            with self.subTest(action=f.parent.name):
                self.assertEqual(runs, shells)

    def test_no_windows_only_shells(self):
        for f in action_files():
            text = f.read_text(encoding="utf-8")
            with self.subTest(action=f.parent.name):
                self.assertNotRegex(text, r"shell:\s*(pwsh|powershell|cmd)\b")

    def test_third_party_actions_are_version_pinned(self):
        for f in action_files():
            text = f.read_text(encoding="utf-8")
            for ref in re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)", text):
                with self.subTest(action=f.parent.name, uses=ref):
                    self.assertRegex(ref, r"@v\d")


class FreeDiskSpaceScript(unittest.TestCase):
    script = ACTIONS / "free-disk-space" / "free.sh"

    def run_free(self, **env):
        base = {"DRY_RUN": "1", "RUNNER_OS": "Linux",
                "RUNNER_ENVIRONMENT": "github-hosted",
                "DOTNET": "true", "ANDROID": "true", "HASKELL": "true"}
        return run_script(self.script, {**base, **env})

    def test_deletes_every_sdk_by_default(self):
        result = self.run_free()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "+ sudo rm -rf /usr/share/dotnet /usr/local/lib/android /opt/ghc /usr/local/.ghcup\n",
            result.stdout,
        )

    def test_a_disabled_sdk_is_kept(self):
        result = self.run_free(DOTNET="false")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("dotnet", result.stdout)
        self.assertIn("/usr/local/lib/android", result.stdout)

    def test_nothing_selected_deletes_nothing(self):
        result = self.run_free(DOTNET="false", ANDROID="false", HASKELL="false")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("rm -rf", result.stdout)

    def test_other_runners_are_left_alone(self):
        for env in ({"RUNNER_OS": "macOS"}, {"RUNNER_ENVIRONMENT": "self-hosted"}):
            with self.subTest(**env):
                result = self.run_free(**env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("::warning::", result.stdout)
                self.assertNotIn("rm -rf", result.stdout)


class SetupCppScript(unittest.TestCase):
    script = ACTIONS / "setup-cpp" / "install.sh"

    def run_install(self, **env):
        with tempfile.TemporaryDirectory() as d:
            gh_env = Path(d) / "env"
            gh_env.touch()
            base = {"DRY_RUN": "1", "GITHUB_ENV": str(gh_env), "VERSION": "",
                    "CMAKE_VERSION": ""}
            result = run_script(self.script, {**base, **env})
            return result, gh_env.read_text(encoding="utf-8")

    def test_linux_gcc_with_version_installs_and_exports(self):
        result, gh_env = self.run_install(RUNNER_OS="Linux", COMPILER="gcc",
                                          VERSION="13")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("apt-get install -y gcc-13 g++-13", result.stdout)
        self.assertIn("CC=gcc-13", gh_env)
        self.assertIn("CXX=g++-13", gh_env)

    def test_linux_clang_without_version_uses_unversioned_names(self):
        result, gh_env = self.run_install(RUNNER_OS="Linux", COMPILER="clang")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("apt-get install -y clang", result.stdout)
        self.assertIn("CC=clang\n", gh_env)
        self.assertIn("CXX=clang++\n", gh_env)

    def test_macos_appleclang_exports_clang(self):
        result, gh_env = self.run_install(RUNNER_OS="macOS",
                                          COMPILER="appleclang")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("apt-get", result.stdout)
        self.assertIn("CC=clang\n", gh_env)

    def test_windows_msvc_installs_nothing(self):
        result, gh_env = self.run_install(RUNNER_OS="Windows", COMPILER="msvc")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("apt-get", result.stdout)
        self.assertEqual(gh_env, "")

    def test_windows_clang_exports_the_preinstalled_llvm(self):
        result, gh_env = self.run_install(RUNNER_OS="Windows", COMPILER="clang")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("apt-get", result.stdout)
        self.assertIn("CC=clang\n", gh_env)
        self.assertIn("CXX=clang++\n", gh_env)
        self.assertNotIn("choco", result.stdout)

    def test_windows_clang_with_version_pins_llvm_with_chocolatey(self):
        result, gh_env = self.run_install(RUNNER_OS="Windows", COMPILER="clang",
                                          VERSION="22.1.8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("choco upgrade llvm --version 22.1.8 --allow-downgrade",
                      result.stdout)
        self.assertIn("CC=clang\n", gh_env)
        self.assertIn("CXX=clang++\n", gh_env)

    def run_with_fake_llvm(self, clang_version):
        # Stub choco (a no-op, like an unreachable feed) and clang on PATH, and run for real.
        with tempfile.TemporaryDirectory() as d:
            bin_dir = Path(d)
            log = bin_dir / "choco.log"
            stubs = {
                "choco": f'echo "$*" >>"{log.as_posix()}"\n',
                "clang": f'echo "clang version {clang_version}"\n',
            }
            for name, body in stubs.items():
                stub = bin_dir / name
                stub.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
                stub.chmod(0o755)
            result, gh_env = self.run_install(
                RUNNER_OS="Windows", COMPILER="clang", VERSION="22.1.8",
                DRY_RUN="0", RETRY_DELAY="0",
                PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
            calls = log.read_text(encoding="utf-8").splitlines()
            return result, gh_env, calls

    def test_windows_clang_accepts_the_requested_llvm(self):
        result, gh_env, calls = self.run_with_fake_llvm("22.1.8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 1)
        self.assertIn("CXX=clang++\n", gh_env)

    def test_windows_clang_fails_when_llvm_stays_at_the_old_version(self):
        result, gh_env, calls = self.run_with_fake_llvm("20.1.8")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(calls), 3)
        self.assertIn("LLVM 22.1.8 did not install", result.stdout + result.stderr)
        self.assertEqual(gh_env, "")

    def test_windows_clang_rejects_a_major_only_version(self):
        result, gh_env = self.run_install(RUNNER_OS="Windows", COMPILER="clang",
                                          VERSION="22")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("exact LLVM version", result.stdout + result.stderr)
        self.assertNotIn("choco upgrade", result.stdout)

    def test_unsupported_pair_fails_before_installing(self):
        result, gh_env = self.run_install(RUNNER_OS="macOS", COMPILER="gcc")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::error::", result.stdout + result.stderr)
        self.assertNotIn("apt-get", result.stdout)
        self.assertEqual(gh_env, "")

    def test_cmake_version_pins_pip_install(self):
        result, _ = self.run_install(RUNNER_OS="Linux", COMPILER="gcc",
                                     CMAKE_VERSION="3.31.6")
        self.assertIn("cmake==3.31.6", result.stdout)

    def test_no_cmake_version_leaves_cmake_alone(self):
        result, _ = self.run_install(RUNNER_OS="Linux", COMPILER="gcc")
        self.assertNotIn("cmake==", result.stdout)

    def test_vcpkg_off_by_default(self):
        result, gh_env = self.run_install(RUNNER_OS="Linux", COMPILER="gcc", VCPKG_ROOT="")
        self.assertNotIn("vcpkg", result.stdout)
        self.assertNotIn("VCPKG_ROOT", gh_env)

    def test_vcpkg_clones_and_bootstraps_into_runner_temp(self):
        result, gh_env = self.run_install(RUNNER_OS="Linux", COMPILER="gcc", VCPKG="true",
                                          VCPKG_ROOT="", RUNNER_TEMP="/runner/temp")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("git clone https://github.com/microsoft/vcpkg.git /runner/temp/vcpkg",
                      result.stdout)
        self.assertIn("/runner/temp/vcpkg/bootstrap-vcpkg.sh -disableMetrics", result.stdout)
        # On Windows, cygpath turns the path into C:/.../runner/temp/vcpkg.
        self.assertRegex(gh_env, r"VCPKG_ROOT=.*/runner/temp/vcpkg\n")

    def test_vcpkg_on_windows_bootstraps_with_the_batch_file(self):
        result, gh_env = self.run_install(RUNNER_OS="Windows", COMPILER="msvc", VCPKG="true",
                                          VCPKG_ROOT="", RUNNER_TEMP="/runner/temp")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cmd.exe //c", result.stdout)
        self.assertIn("bootstrap-vcpkg.bat -disableMetrics", result.stdout)
        self.assertNotIn("bootstrap-vcpkg.sh", result.stdout)
        self.assertIn("VCPKG_ROOT=", gh_env)

    def test_wild_linker_goes_on_path_with_an_ld_wild_link(self):
        with tempfile.TemporaryDirectory() as d:
            gh_path = Path(d) / "path"
            result, _ = self.run_install(RUNNER_OS="Linux", COMPILER="gcc", LINKER="wild",
                                         RUNNER_TEMP=d, GITHUB_PATH=str(gh_path))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("ld.wild", result.stdout)
            self.assertTrue(gh_path.read_text().strip().endswith("wild-bin"))

    def test_mold_linker_is_installed_on_linux(self):
        result, _ = self.run_install(RUNNER_OS="Linux", COMPILER="gcc", LINKER="mold")
        self.assertIn("apt-get install -y mold", result.stdout)

    def test_unknown_linker_is_rejected(self):
        result, _ = self.run_install(RUNNER_OS="Linux", COMPILER="gcc", LINKER="gold")
        self.assertNotEqual(result.returncode, 0)

    def test_vcpkg_keeps_an_existing_vcpkg_root(self):
        result, gh_env = self.run_install(RUNNER_OS="Linux", COMPILER="gcc", VCPKG="true",
                                          VCPKG_ROOT="/opt/vcpkg")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("git clone", result.stdout)
        self.assertRegex(gh_env, r"VCPKG_ROOT=.*/opt/vcpkg\n")


class SetupRustAction(unittest.TestCase):
    def test_kache_cache_is_keyed_per_job(self):
        text = (ACTIONS / "setup-rust" / "action.yml").read_text(encoding="utf-8")
        self.assertRegex(text, r"cache-key-prefix: kache-\$\{\{ github\.job \}\}")

    def test_save_cache_defaults_on_and_reaches_kache(self):
        text = (ACTIONS / "setup-rust" / "action.yml").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?ms)^  save-cache:\n.*?^    default: \"true\"$")
        self.assertIn("save-cache: ${{ inputs.save-cache }}", text)


class SetupRustScript(unittest.TestCase):
    script = ACTIONS / "setup-rust" / "install.sh"

    def run_install(self, **env):
        base = {"DRY_RUN": "1", "TOOLCHAIN": "stable", "COMPONENTS": "",
                "TARGETS": "", "RUNNER_OS": "Linux"}
        return run_script(self.script, {**base, **env})

    def test_no_targets_matches_the_previous_commands(self):
        r = self.run_install(COMPONENTS="rustfmt clippy")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("rustup toolchain install stable --profile minimal --no-self-update "
                      "--component rustfmt --component clippy", r.stdout)
        self.assertIn("rustup default stable", r.stdout)
        self.assertNotIn("--target", r.stdout)
        self.assertNotIn("apt-get", r.stdout)

    def test_targets_are_added_to_the_toolchain(self):
        r = self.run_install(TARGETS="x86_64-unknown-linux-musl wasm32-unknown-unknown")
        self.assertIn("--target x86_64-unknown-linux-musl --target wasm32-unknown-unknown",
                      r.stdout)

    def test_musl_target_on_linux_installs_musl_tools(self):
        r = self.run_install(TARGETS="aarch64-unknown-linux-musl")
        self.assertIn("apt-get install -y musl-tools", r.stdout)

    def test_musl_tools_are_linux_only(self):
        r = self.run_install(RUNNER_OS="macOS", TARGETS="x86_64-unknown-linux-musl")
        self.assertNotIn("apt-get", r.stdout)

    def run_linker(self, linker, **env):
        with tempfile.TemporaryDirectory() as d:
            gh_env = Path(d) / "env"
            r = self.run_install(LINKER=linker, GITHUB_ENV=str(gh_env), RUNNER_TEMP=d, **env)
            return r, gh_env.read_text() if gh_env.exists() else ""

    def test_default_linker_installs_nothing(self):
        r, gh_env = self.run_linker("default")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("mold", r.stdout)
        self.assertNotIn("wild", r.stdout)
        self.assertEqual(gh_env, "")

    def test_mold_is_installed_and_added_to_rustflags(self):
        r, gh_env = self.run_linker("mold")
        self.assertIn("apt-get install -y mold", r.stdout)
        self.assertIn("RUSTFLAGS=-C link-arg=-fuse-ld=mold\n", gh_env)

    def test_mold_keeps_existing_rustflags(self):
        r, gh_env = self.run_linker("mold", RUSTFLAGS="-D warnings")
        self.assertIn("RUSTFLAGS=-D warnings -C link-arg=-fuse-ld=mold\n", gh_env)

    def test_wild_is_downloaded_and_found_through_an_ld_symlink(self):
        r, gh_env = self.run_linker("wild")
        self.assertIn("wild-linker-0.11.0-", r.stdout)
        self.assertIn("ln -sf", r.stdout)
        self.assertRegex(gh_env, r"RUSTFLAGS=-C link-arg=-B.*/wild-bin\n")

    def test_linkers_warn_and_do_nothing_off_linux(self):
        r, gh_env = self.run_linker("mold", RUNNER_OS="macOS")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("::warning::", r.stdout)
        self.assertNotIn("apt-get", r.stdout)
        self.assertEqual(gh_env, "")

    def test_unknown_linker_is_rejected(self):
        r, _ = self.run_linker("gold")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("linker must be default, mold or wild", r.stdout + r.stderr)


@unittest.skipIf(sys.platform == "win32", "uses a fake gh on PATH")
@unittest.skipUnless(shutil.which("jq"), "jq is required")
class NotifyConsumersScript(unittest.TestCase):
    script = ROOT / ".github" / "scripts" / "notify-consumers.sh"

    def run_notify(self, listing, fail=""):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            calls = d / "calls"
            (d / "listing").write_text(listing)
            gh = d / "gh"
            gh.write_text(
                "#!/usr/bin/env bash\n"
                'case "$*" in\n'
                f'  *installation/repositories*) cat "{d}/listing" ;;\n'
                '  */topics*) echo \'["uses-infra"]\' ;;\n'
                f'  *dispatches*) echo "$*" >> "{calls}"\n'
                f'    if [ -n "{fail}" ]; then case "$*" in *"{fail}"*) exit 1 ;; esac; fi ;;\n'
                "esac\n")
            gh.chmod(0o755)
            env = {**os.environ, "PATH": f"{d}{os.pathsep}{os.environ['PATH']}",
                   "TAG": "v1.2.0"}
            result = subprocess.run([find_bash(), str(self.script)], env=env,
                                    capture_output=True, text=True)
            return result, calls.read_text() if calls.exists() else ""

    def test_only_topic_repos_are_dispatched_and_names_stay_out_of_the_log(self):
        result, calls = self.run_notify(
            'me/a\t["uses-infra","x"]\nme/b\t["other"]\nme/c\tnull\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("repos/me/a/dispatches", calls)
        self.assertIn("repos/me/c/dispatches", calls)  # topics fetched per repo
        self.assertNotIn("me/b", calls)
        self.assertIn("client_payload[tag]=v1.2.0", calls)
        self.assertIn("dispatched to 2 repos, 0 failed", result.stdout)
        self.assertNotIn("me/", result.stdout + result.stderr)

    def test_a_failed_dispatch_fails_the_job_without_naming_the_repo(self):
        result, _ = self.run_notify('me/a\t["uses-infra"]\nme/b\t["uses-infra"]\n',
                                    fail="me/b")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dispatched to 1 repos, 1 failed", result.stdout)
        self.assertNotIn("me/", result.stdout + result.stderr)


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def embd_file(remote, commit):
    return (f'[metadata]\nremote = "{remote}"\ncommit_hash = "{commit}"\n'
            'allow_untracked = false\n\n[files]\n')


@unittest.skipIf(sys.platform == "win32", "uses a fake embd/gh on PATH")
class UpdateInfraScript(unittest.TestCase):
    script = ACTIONS / "update-infra" / "update.sh"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        # A local "infra" remote with tags v1.0.0 and v2.0.0.
        self.remote = tmp / "infra.git"
        work = tmp / "infra-work"
        work.mkdir()
        git(work, "init", "-q", "-b", "main")
        self.commits = {}
        for tag in ("v1.0.0", "v2.0.0"):
            (work / "f").write_text(tag)
            git(work, "add", "f")
            git(work, "commit", "-q", "-m", tag)
            git(work, "tag", tag)
            self.commits[tag] = subprocess.run(
                ["git", "rev-parse", tag], cwd=work, capture_output=True, text=True,
                check=True).stdout.strip()
        git(tmp, "clone", "-q", "--bare", str(work), str(self.remote))
        # Fake tools: embd records its calls (or fails on demand); gh reports a latest release.
        self.bin = tmp / "bin"
        self.bin.mkdir()
        self.calls = tmp / "embd-calls"
        (self.bin / "embd").write_text(
            f'#!/usr/bin/env bash\necho "$@" >> "{self.calls}"\n'
            '[ -z "${FAKE_EMBD_FAIL:-}" ] || { echo "local modifications" >&2; exit 1; }\n')
        self.gh_calls = tmp / "gh-calls"
        (self.bin / "gh").write_text(
            f'#!/usr/bin/env bash\necho "$@" >> "{self.gh_calls}"\necho "${{FAKE_LATEST:-v1.0.0}}"\n')
        for f in self.bin.iterdir():
            f.chmod(0o755)
        # The consumer repo.
        self.repo = tmp / "consumer"
        (self.repo / "infra").mkdir(parents=True)
        (self.repo / "other").mkdir()
        (self.repo / ".github" / "workflows").mkdir(parents=True)
        self.old = self.commits["v1.0.0"]
        (self.repo / "infra" / ".embd").write_text(
            embd_file("git@github.com:ptsouchlos/infra.git", self.old))
        (self.repo / "other" / ".embd").write_text(
            embd_file("git@github.com:someone/else.git", "a" * 40))
        (self.repo / ".github" / "workflows" / "ci.yml").write_text(
            "steps:\n  - uses: ptsouchlos/infra/.github/actions/setup-rust@v1\n"
            "  - uses: actions/checkout@v1\n")
        self.out = tmp / "output"
        self.out.touch()

    def run_update(self, **env):
        base = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                "INFRA_URL": str(self.remote), "GITHUB_OUTPUT": str(self.out)}
        full = {**os.environ, **base, **env}
        return subprocess.run([find_bash(), str(self.script)], cwd=self.repo, env=full,
                              capture_output=True, text=True)

    def embd_calls(self):
        return self.calls.read_text() if self.calls.exists() else ""

    def workflow_path(self):
        return self.repo / ".github" / "workflows" / "ci.yml"

    def workflow(self):
        return self.workflow_path().read_text()

    def test_only_infra_embeds_are_updated(self):
        result = self.run_update(TAG="v1.0.0", FAKE_LATEST="v1.0.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.embd_calls(), "")  # already at v1.0.0
        result = self.run_update(TAG="v2.0.0")
        self.assertEqual(self.embd_calls().strip(), "update ./infra --rev v2.0.0")

    def test_https_remote_without_git_suffix_matches(self):
        (self.repo / "infra" / ".embd").write_text(
            embd_file("https://github.com/ptsouchlos/infra", self.old))
        self.run_update(TAG="v2.0.0")
        self.assertIn("./infra", self.embd_calls())

    def test_current_embed_changes_nothing(self):
        (self.repo / "infra" / ".embd").write_text(
            embd_file("git@github.com:ptsouchlos/infra.git", self.commits["v2.0.0"]))
        self.workflow_path().write_text(self.workflow().replace("@v1", "@v2"))
        result = self.run_update(TAG="v2.0.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.embd_calls(), "")
        self.assertIn("changed=false", self.out.read_text())

    def test_minor_release_keeps_workflow_refs(self):
        (self.repo / "infra" / ".embd").write_text(
            embd_file("git@github.com:ptsouchlos/infra.git", "b" * 40))
        self.run_update(TAG="v1.0.0")
        self.assertIn("setup-rust@v1\n", self.workflow())
        self.assertIn("changed=true", self.out.read_text())

    def test_major_release_rewrites_only_infra_action_refs(self):
        self.run_update(TAG="v2.0.0")
        text = self.workflow()
        self.assertIn("ptsouchlos/infra/.github/actions/setup-rust@v2", text)
        self.assertIn("actions/checkout@v1", text)

    def write_exact_pins(self, version):
        self.workflow_path().write_text(
            f"steps:\n  - uses: ptsouchlos/infra/.github/actions/setup-rust@{version}\n"
            f"  - uses: ptsouchlos/infra/.github/actions/cargo-release@{version}\n"
            "  - uses: actions/checkout@v1.2.3\n"
            f"jobs:\n  rust:\n    uses: ptsouchlos/infra/.github/workflows/rust-build.yml@{version}\n")

    def test_minor_release_moves_exact_pins_to_the_tag(self):
        self.write_exact_pins("v0.9.0")
        (self.repo / "infra" / ".embd").write_text(
            embd_file("git@github.com:ptsouchlos/infra.git", "b" * 40))
        self.run_update(TAG="v1.0.0")
        text = self.workflow()
        self.assertIn("setup-rust@v1.0.0\n", text)
        self.assertIn("cargo-release@v1.0.0\n", text)
        self.assertIn("rust-build.yml@v1.0.0\n", text)
        self.assertIn("actions/checkout@v1.2.3\n", text)

    def test_major_release_moves_exact_pins_to_the_tag(self):
        self.write_exact_pins("v1.0.0")
        self.run_update(TAG="v2.0.0")
        text = self.workflow()
        self.assertIn("setup-rust@v2.0.0\n", text)
        self.assertNotIn("@v2.0.0.0", text)
        self.assertIn("Major version change", self.out.read_text())

    def test_same_major_move_has_no_major_warning(self):
        self.write_exact_pins("v1.5.0")
        self.run_update(TAG="v1.0.0")
        self.assertIn("changed=true", self.out.read_text())
        self.assertNotIn("Major version change", self.out.read_text())

    def test_moved_refs_relock_the_lockfile(self):
        self.write_exact_pins("v0.9.0")
        (self.repo / ".github" / "workflows" / "actions.lock").write_text("version: 'v0.0.3'\n")
        self.run_update(TAG="v1.0.0")
        self.assertIn("actions-lock", self.gh_calls.read_text())

    def test_unmoved_refs_do_not_relock(self):
        self.write_exact_pins("v1.0.0")
        (self.repo / ".github" / "workflows" / "actions.lock").write_text("version: 'v0.0.3'\n")
        self.run_update(TAG="v1.0.0")
        calls = self.gh_calls.read_text() if self.gh_calls.exists() else ""
        self.assertNotIn("actions-lock", calls)

    def test_drift_fails_loudly_and_is_not_forced(self):
        result = self.run_update(TAG="v2.0.0", FAKE_EMBD_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("--force", self.embd_calls())

    def test_empty_tag_uses_the_latest_release(self):
        self.run_update(TAG="", FAKE_LATEST="v2.0.0")
        self.assertIn("--rev v2.0.0", self.embd_calls())

    def test_non_release_tag_is_rejected(self):
        result = self.run_update(TAG="main")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::error::", result.stdout + result.stderr)

    def test_dry_run_prints_instead_of_running_embd(self):
        result = self.run_update(TAG="v2.0.0", DRY_RUN="1")
        self.assertEqual(self.embd_calls(), "")
        self.assertIn("+ embd update ./infra --rev v2.0.0", result.stdout)


class UpdateInfraWorkflow(unittest.TestCase):
    path = ROOT / ".github" / "workflows" / "update-infra.yml"

    def test_is_a_reusable_workflow_that_wraps_the_action(self):
        text = self.path.read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^  workflow_call:")
        self.assertRegex(text, r"(?m)^      tag:")
        self.assertRegex(text, r"(?m)^      INFRA_BOT_PRIVATE_KEY:")
        self.assertIn("uses: $/.github/actions/update-infra\n", text)
        self.assertIn("tag: ${{ inputs.tag }}", text)

    def test_third_party_actions_are_version_pinned(self):
        text = self.path.read_text(encoding="utf-8")
        for ref in third_party_refs(text):
            with self.subTest(uses=ref):
                self.assertRegex(ref, r"@v\d")


def third_party_refs(text):
    """`uses:` refs other than `$/` same-commit references to this repo's own actions."""
    return [ref for ref in re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)", text)
            if not ref.startswith("$/")]


class AppTokenInputs(unittest.TestCase):
    # `create-github-app-token` deprecated `app-id`. The App ID variable stays as a fallback so
    # consumers that have not set the Client ID keep working.
    def test_workflows_pass_client_id(self):
        for name in ("release.yml", "update-infra.yml"):
            with self.subTest(workflow=name):
                text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
                self.assertNotRegex(text, r"(?m)^\s+app-id: \$\{\{ vars\.")
                self.assertIn(
                    "client-id: ${{ vars.INFRA_BOT_CLIENT_ID || vars.INFRA_BOT_APP_ID }}\n", text)


class ReusableWorkflowsUseSameCommitActions(unittest.TestCase):
    # A caller runs a reusable workflow under infra's lockfile, which pins a tag like `@v1` to one
    # commit, so `ptsouchlos/infra/.github/actions/<name>@v1` would keep running that commit's
    # action after `v1` moves. `$/` runs the action from the workflow's own commit.
    def test_no_reusable_workflow_references_infra_actions_by_tag(self):
        for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            if "workflow_call:" not in text:
                continue
            with self.subTest(workflow=path.name):
                self.assertNotRegex(
                    text, r"(?m)^\s*-?\s*uses:\s*ptsouchlos/infra/\.github/actions/")


def can_reach(host, port=443):
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False


HAVE_TOOLS = bool(shutil.which("cmake") and shutil.which("ninja")
                  and (shutil.which("clang++") or shutil.which("g++")))


@unittest.skipIf(sys.platform == "win32",
                 "needs the MSVC environment; the cpp CI jobs cover Windows")
@unittest.skipUnless(HAVE_TOOLS, "cmake, ninja and a C++ compiler are required")
class CmakeBuildScript(unittest.TestCase):
    script = ACTIONS / "cmake-build" / "run.sh"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def generate(self, kind, name="my project"):
        out = self.tmp / name
        subprocess.run(
            [sys.executable, str(ROOT / "tests" / "generate.py"), kind, str(out),
             "--infra", str(ROOT)],
            check=True, capture_output=True, text=True)
        return out

    def run_build(self, src, **env):
        base = {"SOURCE_DIR": str(src), "BUILD_DIR": str(src / "build dir")}
        return run_script(self.script, {**base, **env})

    def test_builds_a_project_in_a_directory_with_spaces(self):
        src = self.generate("cpp-basic")
        result = self.run_build(src)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for group in ("configure", "build", "test"):
            self.assertIn(f"::group::{group}", result.stdout)
        self.assertNotIn("::group::install", result.stdout)

    def test_configure_args_are_forwarded(self):
        src = self.generate("cpp-basic")
        result = self.run_build(src, CONFIGURE_ARGS="-DPT_PROBE=hello -DPT_OTHER=1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        cache = (src / "build dir" / "CMakeCache.txt").read_text(encoding="utf-8")
        self.assertIn("PT_PROBE:UNINITIALIZED=hello", cache)
        self.assertIn("PT_OTHER:UNINITIALIZED=1", cache)

    def test_run_tests_false_skips_ctest(self):
        src = self.generate("cpp-basic")
        result = self.run_build(src, RUN_TESTS="false")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("::group::test", result.stdout)

    def test_install_prefix_installs(self):
        src = self.generate("cpp-install")
        prefix = self.tmp / "prefix dir"
        result = self.run_build(src, INSTALL_PREFIX=str(prefix))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("::group::install", result.stdout)
        self.assertTrue(any(prefix.rglob("*-config.cmake")))

    def test_demo_projects_build_through_the_script(self):
        # The same kinds ci.yml feeds through the cmake-build action.
        env = {}
        if shutil.which("clang++"):  # gcc hosts may lack the sanitizer runtimes
            env = {"CC": "clang", "CXX": "clang++"}
        for kind in ("cpp-basic", "cpp-hardening", "cpp-sanitizers", "cpp-cpm"):
            with self.subTest(kind=kind):
                if kind == "cpp-cpm" and not can_reach("github.com"):
                    self.skipTest("no network")
                src = self.generate(kind, name=kind)
                result = self.run_build(src, **env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_install_then_consumer_build(self):
        src = self.generate("cpp-install")
        prefix = self.tmp / "prefix"
        result = self.run_build(src, INSTALL_PREFIX=str(prefix))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = run_script(self.script, {
            "SOURCE_DIR": str(src / "consumer"),
            "BUILD_DIR": str(src / "build" / "consumer"),
            "CONFIGURE_ARGS": f"-DCMAKE_PREFIX_PATH={prefix}",
        })
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_failing_configure_fails_the_script(self):
        result = self.run_build(self.tmp / "does-not-exist")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::group::configure", result.stdout)

    def test_failing_build_fails_the_script(self):
        src = self.generate("cpp-warnings-error")
        result = self.run_build(src)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::group::build", result.stdout)

    def test_preset_configures_through_the_preset(self):
        src = self.generate("cpp-basic")
        (src / "CMakePresets.json").write_text(
            '{"version": 6, "configurePresets": [{"name": "dev", "generator": '
            '"Ninja", "binaryDir": "${sourceDir}/preset-out", "cacheVariables": '
            '{"PT_FROM_PRESET": "yes"}}]}', encoding="utf-8")
        result = self.run_build(src, PRESET="dev", BUILD_DIR=str(src / "preset-out"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        cache = (src / "preset-out" / "CMakeCache.txt").read_text(encoding="utf-8")
        self.assertIn("PT_FROM_PRESET", cache)

    def test_preset_ignores_build_dir_and_installs_from_its_binary_dir(self):
        src = self.generate("cpp-install")
        (src / "CMakePresets.json").write_text(
            '{"version": 6, "configurePresets": [{"name": "dev", "generator": '
            '"Ninja", "binaryDir": "${sourceDir}/preset-out"}]}', encoding="utf-8")
        prefix = self.tmp / "prefix"
        result = self.run_build(src, PRESET="dev", BUILD_DIR=str(src / "elsewhere"),
                                INSTALL_PREFIX=str(prefix))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((src / "elsewhere").exists())
        self.assertTrue(any(prefix.rglob("*-config.cmake")))

    def test_build_and_test_presets_run_when_present(self):
        src = self.generate("cpp-basic")
        (src / "CMakePresets.json").write_text(
            '{"version": 6, "configurePresets": [{"name": "dev", "generator": "Ninja", '
            '"binaryDir": "${sourceDir}/preset-out"}], '
            '"buildPresets": [{"name": "dev", "configurePreset": "dev", "targets": ["core"]}], '
            '"testPresets": [{"name": "dev", "configurePreset": "dev", '
            '"filter": {"include": {"name": "no-such-test"}}}]}', encoding="utf-8")
        result = self.run_build(src, PRESET="dev")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # The build preset builds only `core`, and the test preset's filter matches no test.
        self.assertFalse(any((src / "preset-out").glob("app*")))
        self.assertIn("No tests were found", result.stdout + result.stderr)


@unittest.skipIf(sys.platform == "win32", "uses a fake cargo on PATH")
class CargoCheckScript(unittest.TestCase):
    script = ACTIONS / "cargo-check" / "run.sh"

    def run_check(self, fail="", **env):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            calls = d / "calls"
            cargo = d / "cargo"
            cargo.write_text(
                "#!/usr/bin/env bash\n"
                f'echo "$*" >> "{calls}"\n'
                f'if [ "$1" = "{fail}" ]; then exit 1; fi\n')
            cargo.chmod(0o755)
            env = {"PATH": f"{d}{os.pathsep}{os.environ['PATH']}", **env}
            result = run_script(self.script, env)
            lines = calls.read_text().splitlines() if calls.exists() else []
            return result, lines

    def test_defaults_match_the_previous_commands(self):
        result, calls = self.run_check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ["fmt --all --check",
                                 "clippy --all-targets -- -D warnings",
                                 "test"])

    def test_args_are_forwarded_to_clippy_and_test(self):
        result, calls = self.run_check(ARGS="--workspace --all-features")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ["fmt --all --check",
                                 "clippy --all-targets --workspace --all-features -- -D warnings",
                                 "test --workspace --all-features"])

    def test_steps_can_be_switched_off(self):
        _, calls = self.run_check(RUN_FMT="false", RUN_CLIPPY="false")
        self.assertEqual(calls, ["test"])

    def test_custom_clippy_args_follow_the_separator(self):
        _, calls = self.run_check(RUN_FMT="false", RUN_TESTS="false",
                                  CLIPPY_ARGS="-D warnings -W clippy::pedantic")
        self.assertEqual(calls, ["clippy --all-targets -- -D warnings -W clippy::pedantic"])

    def test_empty_clippy_args_stay_empty(self):
        # The action always sets CLIPPY_ARGS; clippy-args: "" must not fall back to -D warnings.
        _, calls = self.run_check(RUN_FMT="false", RUN_TESTS="false", CLIPPY_ARGS="")
        self.assertEqual(calls, ["clippy --all-targets --"])

    def test_failing_clippy_stops_before_test(self):
        result, calls = self.run_check(fail="clippy")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::group::clippy", result.stdout)
        self.assertNotIn("test", calls)


@unittest.skipUnless(shutil.which("cargo"), "cargo is required")
class CargoCheckRealScript(unittest.TestCase):
    script = ACTIONS / "cargo-check" / "run.sh"

    def test_rust_basic_passes_through_the_script(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "my project"
            subprocess.run(
                [sys.executable, str(ROOT / "tests" / "generate.py"), "rust-basic", str(out),
                 "--infra", str(ROOT)],
                check=True, capture_output=True, text=True)
            result = run_script(self.script, {"WORKING_DIRECTORY": str(out),
                                              "ARGS": "--workspace"})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for group in ("fmt", "clippy", "test"):
                self.assertIn(f"::group::{group}", result.stdout)


@unittest.skipIf(sys.platform == "win32", "uses a fake just on PATH")
class CargoBuildScript(unittest.TestCase):
    script = ACTIONS / "cargo-build" / "run.sh"

    def run_build(self, missing="", **env):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            calls = d / "calls"
            just = d / "just"
            just.write_text(
                "#!/usr/bin/env bash\n"
                'if [ "$1" = "--show" ]; then\n'
                f'  [ "$2" = "{missing}" ] && exit 1\n'
                "  exit 0\n"
                "fi\n"
                f'echo "$*${{CARGO_BIN:+ [CARGO_BIN=$CARGO_BIN]}}" >> "{calls}"\n')
            just.chmod(0o755)
            env = {"PATH": f"{d}{os.pathsep}{os.environ['PATH']}", **env}
            result = run_script(self.script, env)
            lines = calls.read_text().splitlines() if calls.exists() else []
            return result, lines

    def test_debug_builds_and_tests_by_default(self):
        result, calls = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ["build", "test"])

    def test_release_uses_the_release_recipe_and_tests_with_release(self):
        result, calls = self.run_build(BUILD_TYPE="release")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ["build-release", "test --release"])

    def test_args_go_to_the_build_and_the_test(self):
        _, calls = self.run_build(ARGS="--workspace --all-features")
        self.assertEqual(calls, ["build --workspace --all-features",
                                 "test --workspace --all-features"])

    def test_release_puts_its_flag_before_the_args(self):
        _, calls = self.run_build(BUILD_TYPE="release", ARGS="--workspace")
        self.assertEqual(calls, ["build-release --workspace", "test --release --workspace"])

    def test_tests_can_be_switched_off(self):
        _, calls = self.run_build(RUN_TESTS="false")
        self.assertEqual(calls, ["build"])

    def test_bin_reaches_the_recipes_as_cargo_bin(self):
        _, calls = self.run_build(BIN="my-tool")
        self.assertEqual(calls[0], "build [CARGO_BIN=my-tool]")

    def test_unknown_build_type_fails_before_running_anything(self):
        result, calls = self.run_build(BUILD_TYPE="profile")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("debug or release", result.stderr)
        self.assertEqual(calls, [])

    def test_missing_recipe_says_to_import_cargo_just(self):
        result, calls = self.run_build(missing="build-release", BUILD_TYPE="release")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cargo.just", result.stderr)
        self.assertEqual(calls, [])

    def test_nextest_runs_cargo_nextest_instead_of_just_test(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            calls = d / "calls"
            just = d / "just"
            just.write_text(
                "#!/usr/bin/env bash\n"
                '[ "$1" = "--show" ] && exit 0\n'
                f'echo "just $*" >> "{calls}"\n'
            )
            just.chmod(0o755)
            cargo = d / "cargo"
            cargo.write_text(f'#!/usr/bin/env bash\necho "cargo $*" >> "{calls}"\n')
            cargo.chmod(0o755)
            r = run_script(self.script, {
                "PATH": f"{d}{os.pathsep}{os.environ['PATH']}",
                "BUILD_TYPE": "release",
                "NEXTEST": "true",
                "ARGS": "--workspace",
            })
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(
                calls.read_text().splitlines(),
                ["just build-release --workspace", "cargo nextest run --release --workspace"],
            )

    def test_invalid_nextest_value_fails(self):
        result, calls = self.run_build(NEXTEST="yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("nextest must be true or false", result.stderr)
        self.assertEqual(calls, [])


@unittest.skipUnless(shutil.which("cargo") and shutil.which("just"), "cargo and just are required")
class CargoBuildRealScript(unittest.TestCase):
    script = ACTIONS / "cargo-build" / "run.sh"

    def test_rust_basic_builds_and_tests_in_both_build_types(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "my project"
            subprocess.run(
                [sys.executable, str(ROOT / "tests" / "generate.py"), "rust-basic", str(out),
                 "--infra", str(ROOT)],
                check=True, capture_output=True, text=True)
            for build_type in ("debug", "release"):
                with self.subTest(build_type=build_type):
                    result = run_script(self.script, {"WORKING_DIRECTORY": str(out),
                                                      "BUILD_TYPE": build_type})
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn(f"::group::build ({build_type})", result.stdout)
                    self.assertIn(f"::group::test ({build_type})", result.stdout)
            self.assertTrue((out / "target" / "release").is_dir())


class CargoDepsAction(unittest.TestCase):
    path = ACTIONS / "cargo-deps" / "action.yml"

    def setUp(self):
        self.text = self.path.read_text(encoding="utf-8")

    def test_each_check_has_its_own_switch(self):
        self.assertIn("if: inputs.deny == 'true'", self.text)
        self.assertIn("if: inputs.machete == 'true'", self.text)

    def test_advisories_are_off_by_default(self):
        self.assertRegex(self.text, r"(?ms)^  deny-checks:.*?default: licenses bans sources\n")
        self.assertNotRegex(self.text, r"default: .*advisories")

    def test_the_directory_reaches_both_tools(self):
        self.assertIn("manifest-path: ${{ inputs.working-directory }}/Cargo.toml", self.text)
        self.assertIn("args: ${{ inputs.machete-args }} ${{ inputs.working-directory }}", self.text)

    def test_says_it_needs_linux(self):
        self.assertIn("Linux runners only", self.text)


@unittest.skipUnless(shutil.which("just"), "just is required")
class DepsRecipes(unittest.TestCase):
    def dry_run(self, recipe, **env):
        with tempfile.TemporaryDirectory() as d:
            justfile = Path(d) / "justfile"
            justfile.write_text(f"import '{(ROOT / 'rust' / 'just' / 'deps.just').as_posix()}'\n")
            result = subprocess.run(
                ["just", "--justfile", str(justfile), "--dry-run", recipe],
                env={**os.environ, **env}, capture_output=True, text=True)
            return result

    def test_deny_checks_licenses_bans_and_sources_by_default(self):
        result = self.dry_run("deny")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cargo deny check licenses bans sources", result.stderr)

    def test_deny_checks_can_be_overridden(self):
        result = self.dry_run("deny", DENY_CHECKS="advisories")
        self.assertIn("cargo deny check advisories", result.stderr)

    def test_machete(self):
        self.assertIn("cargo machete", self.dry_run("machete").stderr)


class RustBuildWorkflow(unittest.TestCase):
    path = ROOT / ".github" / "workflows" / "rust-build.yml"

    def setUp(self):
        self.text = self.path.read_text(encoding="utf-8")

    def test_is_a_reusable_workflow_with_the_three_matrix_inputs(self):
        self.assertRegex(self.text, r"(?m)^  workflow_call:")
        for name in ("os", "toolchain", "build-type"):
            with self.subTest(input=name):
                self.assertRegex(self.text, rf"(?m)^      {name}:")
                self.assertIn(f"{name}: ${{{{ fromJSON(inputs.{name}) }}}}", self.text)

    def test_matrix_defaults_are_single_leg_json_arrays(self):
        self.assertIn("""default: '["ubuntu-latest"]'""", self.text)
        self.assertIn("""default: '["stable"]'""", self.text)
        self.assertIn("""default: '["debug"]'""", self.text)

    def test_one_failing_leg_does_not_cancel_the_rest(self):
        self.assertRegex(self.text, r"(?m)^      fail-fast: false")

    def test_only_prerelease_toolchains_may_fail(self):
        self.assertIn("inputs.allow-prerelease-failures", self.text)
        self.assertIn("matrix.toolchain == 'beta'", self.text)
        self.assertIn("startsWith(matrix.toolchain, 'nightly')", self.text)

    def test_lfs_input_defaults_off_and_reaches_the_checkout(self):
        self.assertRegex(self.text, r"(?ms)^      lfs:\n.*?default: false")
        checkout = self.text.index("actions/checkout@v")
        self.assertIn("lfs: ${{ inputs.lfs }}",
                      self.text[checkout:self.text.index("$/.github/actions/setup-rust")])

    def test_runs_setup_rust_with_just_then_cargo_build(self):
        setup = self.text.index("$/.github/actions/setup-rust")
        build = self.text.index("$/.github/actions/cargo-build")
        self.assertLess(setup, build)
        self.assertIn('just: "true"', self.text)
        self.assertIn("build-type: ${{ matrix.build-type }}", self.text)

    def test_third_party_actions_are_version_pinned(self):
        for ref in third_party_refs(self.text):
            with self.subTest(uses=ref):
                self.assertRegex(ref, r"@v\d")


class RustAdvisoriesWorkflow(unittest.TestCase):
    path = ROOT / ".github" / "workflows" / "rust-advisories.yml"

    def setUp(self):
        self.text = self.path.read_text(encoding="utf-8")

    def test_is_a_reusable_workflow(self):
        self.assertRegex(self.text, r"(?m)^  workflow_call:")
        for name in ("working-directory", "deny-args", "lfs"):
            with self.subTest(input=name):
                self.assertRegex(self.text, rf"(?m)^      {name}:")

    def test_runs_cargo_deps_with_advisories_only(self):
        self.assertIn("uses: $/.github/actions/cargo-deps\n", self.text)
        self.assertIn("deny-checks: advisories", self.text)
        self.assertIn('machete: "false"', self.text)

    def test_third_party_actions_are_version_pinned(self):
        for ref in third_party_refs(self.text):
            with self.subTest(uses=ref):
                self.assertRegex(ref, r"@v\d")


class CargoCrapAction(unittest.TestCase):
    path = ACTIONS / "cargo-crap" / "action.yml"

    def setUp(self):
        self.text = self.path.read_text(encoding="utf-8")

    def test_wraps_minikin_cargo_crap_and_forwards_inputs(self):
        self.assertRegex(self.text, r"uses:\s*minikin/cargo-crap@v\d")
        for name in (
            "working-directory", "args", "coverage-args", "lcov", "baseline",
            "base", "fail-regression", "fail-above", "comment", "comment-marker",
            "github-token",
        ):
            with self.subTest(input=name):
                self.assertRegex(self.text, rf"(?m)^  {name}:")
                self.assertIn(f"{name}: ${{{{ inputs.{name} }}}}", self.text)

    def test_matches_upstream_gating_and_comment_defaults(self):
        self.assertRegex(self.text, r'(?ms)^  fail-regression:.*?default: "true"\n')
        self.assertRegex(self.text, r'(?ms)^  fail-above:.*?default: "false"\n')
        self.assertRegex(self.text, r'(?ms)^  comment:.*?default: "true"\n')

    def test_exposes_outputs(self):
        for name in ("crappy", "regressed", "report"):
            with self.subTest(output=name):
                self.assertRegex(self.text, rf"(?m)^  {name}:")
                self.assertIn(f"steps.crap.outputs.{name}", self.text)


class RustCrapWorkflow(unittest.TestCase):
    path = ROOT / ".github" / "workflows" / "rust-crap.yml"

    def setUp(self):
        self.text = self.path.read_text(encoding="utf-8")

    def test_is_a_reusable_workflow_with_expected_inputs(self):
        self.assertRegex(self.text, r"(?m)^  workflow_call:")
        for name in (
            "os", "toolchain", "working-directory", "args", "coverage-args",
            "baseline", "fail-regression", "fail-above", "comment",
            "comment-marker", "lfs",
        ):
            with self.subTest(input=name):
                self.assertRegex(self.text, rf"(?m)^      {name}:")

    def test_requests_pull_requests_write_on_the_job(self):
        self.assertIn("pull-requests: write", self.text)

    def test_runs_setup_rust_then_cargo_crap(self):
        setup = self.text.index("$/.github/actions/setup-rust")
        crap = self.text.index("minikin/cargo-crap@v")
        self.assertLess(setup, crap)
        self.assertIn("components: llvm-tools-preview", self.text)
        self.assertIn("lfs: ${{ inputs.lfs }}", self.text)

    def test_third_party_actions_are_version_pinned(self):
        for ref in third_party_refs(self.text):
            with self.subTest(uses=ref):
                self.assertRegex(ref, r"@v\d")


@unittest.skipIf(sys.platform == "win32", "uses a fake cargo on PATH")
class CargoReleaseScript(unittest.TestCase):
    script = ACTIONS / "cargo-release" / "package.sh"
    linux = "x86_64-unknown-linux-musl"
    windows = "x86_64-pc-windows-msvc"

    def run_release(self, binary=True, crate="crate", target_dir=None, missing=(), **env):
        """Run package.sh against a fake cargo; returns (result, cargo calls, out dir).

        Fake binaries are created for every name in BINS (else BIN), except those in `missing`.
        """
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            calls = d / "calls"
            bindir = d / "bin"
            bindir.mkdir()
            cargo = bindir / "cargo"
            cargo.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{calls}"\n')
            cargo.chmod(0o755)
            target = env["TARGET"]
            crate_dir = d / crate
            release = Path(target_dir or crate_dir / "target") / target / "release"
            if binary:
                release.mkdir(parents=True)
                exe = ".exe" if "windows" in target else ""
                for name in env.get("BINS", env.get("BIN", "")).split():
                    if name not in missing:
                        (release / (name + exe)).write_text("binary")
            out = d / "dist"
            gh_output = d / "gh_output"
            gh_output.touch()
            full = {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
                    "WORKING_DIRECTORY": str(crate_dir), "OUT_DIR": str(out),
                    "GITHUB_OUTPUT": str(gh_output), "ARCHIVE": "auto", "NAME": "",
                    "CARGO_ARGS": "", "BIN": "", "BINS": "", **env}
            if target_dir:
                full["CARGO_TARGET_DIR"] = str(target_dir)
            crate_dir.mkdir(exist_ok=True)
            result = run_script(self.script, full)
            lines = calls.read_text().splitlines() if calls.exists() else []
            # Read everything the tests need before the temp dir goes away.
            self.out_files = sorted(p.name for p in out.glob("*")) if out.exists() else []
            self.gh_output = gh_output.read_text()
            self.stage_names = None
            for line in self.gh_output.splitlines():
                if line.startswith("bin-dir="):
                    self.stage_names = sorted(p.name for p in Path(line[8:]).iterdir())
            self.tar_names = None
            self.zip_names = None
            tar = out / f"tool-{target}.tar.gz"
            if tar.exists():
                with tarfile.open(tar) as t:
                    self.tar_names = t.getnames()
            self.checksum = None
            self.checksum_ok = None
            for sha in out.glob("*.sha256") if out.exists() else []:
                self.checksum = sha.read_text()
                tool = shutil.which("sha256sum")
                if tool:
                    self.checksum_ok = subprocess.run(
                        [tool, "-c", sha.name], cwd=out, capture_output=True).returncode == 0
            zipped = out / f"tool-{target}.zip"
            if zipped.exists():
                with zipfile.ZipFile(zipped) as z:
                    self.zip_names = z.namelist()
            return result, lines, out

    def test_build_command_and_default_tar_asset(self):
        r, calls, _ = self.run_release(TARGET=self.linux, BIN="tool")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(calls, [f"build --release --target {self.linux}"])
        self.assertIn(f"tool-{self.linux}.tar.gz", self.out_files)

    def test_tar_archive_holds_only_the_binary_at_the_root(self):
        self.run_release(TARGET=self.linux, BIN="tool")
        self.assertEqual(self.tar_names, ["tool"])

    def test_checksum_names_the_bare_file(self):
        self.run_release(TARGET=self.linux, BIN="tool")
        self.assertRegex(self.checksum, rf"^[0-9a-f]{{64}}  tool-{self.linux}\.tar\.gz\n$")
        if self.checksum_ok is not None:
            self.assertTrue(self.checksum_ok)

    def test_windows_target_packages_the_exe(self):
        name = f"tool-1.2.3-{self.windows}"
        r, _, _ = self.run_release(TARGET=self.windows, BIN="tool", ARCHIVE="none", NAME=name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"{name}.exe", self.out_files)
        self.assertIn(f"{name}.exe.sha256", self.out_files)

    @unittest.skipUnless(shutil.which("7z"), "7z is required")
    def test_zip_archive_holds_only_the_exe(self):
        r, _, _ = self.run_release(TARGET=self.windows, BIN="tool")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.zip_names, ["tool.exe"])

    def test_cargo_args_are_forwarded(self):
        _, calls, _ = self.run_release(TARGET=self.linux, BIN="tool",
                                       CARGO_ARGS="--locked --features=a,b")
        self.assertEqual(calls, [f"build --release --target {self.linux} --locked --features=a,b"])

    def test_cargo_target_dir_is_respected(self):
        with tempfile.TemporaryDirectory() as shared:
            r, _, _ = self.run_release(TARGET=self.linux, BIN="tool",
                                       target_dir=Path(shared) / "shared-target")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_working_directory_with_spaces(self):
        r, _, _ = self.run_release(TARGET=self.linux, BIN="tool", crate="my crate")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_missing_binary_fails_with_the_expected_path(self):
        r, _, _ = self.run_release(binary=False, TARGET=self.linux, BIN="tool")
        self.assertNotEqual(r.returncode, 0)
        out = r.stdout + r.stderr
        self.assertIn("::error::", out)
        self.assertIn(f"target/{self.linux}/release/tool", out)

    def test_outputs_are_written(self):
        self.run_release(TARGET=self.linux, BIN="tool")
        self.assertRegex(self.gh_output, r"(?m)^asset=.*\.tar\.gz$")
        self.assertRegex(self.gh_output, r"(?m)^checksum=.*\.tar\.gz\.sha256$")

    def test_bins_are_all_in_the_tar_archive(self):
        r, _, _ = self.run_release(TARGET=self.linux, BINS="tool toold toolctl")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(self.tar_names), ["tool", "toolctl", "toold"])

    def test_bins_default_name_uses_the_first_binary(self):
        self.run_release(TARGET=self.linux, BINS="tool toold")
        self.assertIn(f"tool-{self.linux}.tar.gz", self.out_files)

    @unittest.skipUnless(shutil.which("7z"), "7z is required")
    def test_bins_are_all_in_the_zip_archive(self):
        r, _, _ = self.run_release(TARGET=self.windows, BINS="tool toold")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(self.zip_names), ["tool.exe", "toold.exe"])

    def test_bins_take_precedence_over_bin(self):
        self.run_release(TARGET=self.linux, BIN="other", BINS="tool toold")
        self.assertEqual(sorted(self.tar_names), ["tool", "toold"])

    def test_bin_alone_still_works(self):
        r, _, _ = self.run_release(TARGET=self.linux, BIN="tool")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.tar_names, ["tool"])

    def test_neither_bin_nor_bins_fails(self):
        r, _, _ = self.run_release(TARGET=self.linux)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("::error::", r.stdout + r.stderr)

    def test_a_missing_binary_among_several_is_named(self):
        r, _, _ = self.run_release(TARGET=self.linux, BINS="tool toold", missing=("toold",))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"target/{self.linux}/release/toold", r.stdout + r.stderr)

    def test_archive_none_rejects_several_binaries(self):
        r, _, _ = self.run_release(TARGET=self.linux, BINS="tool toold", ARCHIVE="none")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("::error::", r.stdout + r.stderr)

    def test_staged_directory_holds_every_binary(self):
        self.run_release(TARGET=self.linux, BINS="tool toold toolctl")
        self.assertEqual(self.stage_names, ["tool", "toolctl", "toold"])

    def test_staged_directory_is_output_for_a_single_bin_too(self):
        self.run_release(TARGET=self.linux, BIN="tool")
        self.assertEqual(self.stage_names, ["tool"])

    def test_staged_directory_with_archive_none(self):
        self.run_release(TARGET=self.linux, BIN="tool", ARCHIVE="none")
        self.assertEqual(self.stage_names, ["tool"])


@unittest.skipUnless(shutil.which("cargo") and shutil.which("rustc"), "cargo is required")
class CargoReleaseRealScript(unittest.TestCase):
    script = ACTIONS / "cargo-release" / "package.sh"

    def test_builds_and_packages_rust_basic(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src = d / "my project"
            subprocess.run(
                [sys.executable, str(ROOT / "tests" / "generate.py"), "rust-basic", str(src),
                 "--infra", str(ROOT)],
                check=True, capture_output=True, text=True)
            name = re.search(r'(?m)^name\s*=\s*"([^"]+)"',
                             (src / "Cargo.toml").read_text()).group(1)
            host = re.search(r"(?m)^host:\s*(\S+)",
                             subprocess.run(["rustc", "-vV"], check=True, capture_output=True,
                                            text=True).stdout).group(1)
            out = d / "dist"
            gh_output = d / "gh_output"
            gh_output.touch()
            env = {"TARGET": host, "BIN": name, "WORKING_DIRECTORY": str(src),
                   "OUT_DIR": str(out), "GITHUB_OUTPUT": str(gh_output),
                   "CARGO_TARGET_DIR": str(d / "target")}
            result = run_script(self.script, env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            assets = [p.name for p in out.iterdir()]
            self.assertEqual(len(assets), 2, assets)
            self.assertTrue(any(a.endswith(".sha256") for a in assets), assets)


@unittest.skipIf(sys.platform == "win32", "uses a fake nfpm on PATH")
class PackageNfpmInstallScript(unittest.TestCase):
    script = ACTIONS / "package-nfpm" / "install.sh"

    def run_install(self, **env):
        return run_script(self.script, {"DRY_RUN": "1", "NFPM_VERSION": "2.48.0", **env})

    def test_x64_runner_fetches_the_x86_64_build_and_checksums(self):
        r = self.run_install(RUNNER_ARCH="X64")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v2.48.0/nfpm_2.48.0_Linux_x86_64.tar.gz", r.stdout)
        self.assertIn("v2.48.0/checksums.txt", r.stdout)

    def test_arm64_runner_fetches_the_arm64_build(self):
        r = self.run_install(RUNNER_ARCH="ARM64")
        self.assertIn("nfpm_2.48.0_Linux_arm64.tar.gz", r.stdout)

    def test_unknown_runner_architecture_fails(self):
        r = self.run_install(RUNNER_ARCH="PPC")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("::error::", r.stdout + r.stderr)


@unittest.skipIf(sys.platform == "win32", "uses a fake nfpm on PATH")
class PackageNfpmScript(unittest.TestCase):
    script = ACTIONS / "package-nfpm" / "package.sh"

    def run_package(self, config=True, **env):
        """Run package.sh against a fake nfpm; returns (result, nfpm calls)."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            calls = d / "calls"
            bindir = d / "fakebin"
            bindir.mkdir()
            nfpm = bindir / "nfpm"
            # Record the call and the exported variables, then write the --target file.
            nfpm.write_text(
                '#!/usr/bin/env bash\n'
                f'echo "$*" >> "{calls}"\n'
                f'echo "env $PKG_BIN_DIR $PKG_VERSION $PKG_ARCH" >> "{calls}"\n'
                'while [ $# -gt 0 ]; do\n'
                '  [ "$1" = --target ] && echo package > "$2"\n'
                '  shift\n'
                'done\n')
            nfpm.chmod(0o755)
            staged = d / "staged"
            staged.mkdir()
            cfg = d / "nfpm.yaml"
            if config:
                cfg.write_text("name: tool\n")
            gh_output = d / "gh_output"
            gh_output.touch()
            out = d / "dist"
            full = {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
                    "CONFIG": str(cfg), "BIN_DIR": str(staged), "VERSION": "1.2.3",
                    "ARCH": "x86_64", "NAME": "tool-1.2.3-linux-x86_64",
                    "OUT_DIR": str(out), "GITHUB_OUTPUT": str(gh_output), **env}
            result = run_script(self.script, full)
            # Not resolve(): on macOS the temp dir sits behind a /var -> /private/var symlink.
            self.staged = str(staged)
            self.out_files = sorted(p.name for p in out.glob("*")) if out.exists() else []
            self.gh_output = gh_output.read_text()
            self.checksum = None
            for sha in out.glob("*.deb.sha256") if out.exists() else []:
                self.checksum = sha.read_text()
            lines = calls.read_text().splitlines() if calls.exists() else []
            return result, lines

    def test_default_builds_deb_and_rpm_with_checksums(self):
        r, calls = self.run_package()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.out_files, [
            "tool-1.2.3-linux-x86_64.deb", "tool-1.2.3-linux-x86_64.deb.sha256",
            "tool-1.2.3-linux-x86_64.rpm", "tool-1.2.3-linux-x86_64.rpm.sha256"])
        self.assertEqual(sum(c.startswith("package ") for c in calls), 2)
        self.assertRegex(self.checksum, r"^[0-9a-f]{64}  tool-1\.2\.3-linux-x86_64\.deb\n$")

    def test_packager_flag_matches_each_format(self):
        _, calls = self.run_package(FORMATS="rpm")
        self.assertEqual(len([c for c in calls if c.startswith("package ")]), 1)
        self.assertIn("--packager rpm", calls[0])

    def test_config_variables_are_exported_with_go_arch_names(self):
        # calls holds one "package ..." line then one "env ..." line per format.
        _, calls = self.run_package(ARCH="aarch64", FORMATS="deb")
        self.assertEqual(calls[1], f"env {self.staged} 1.2.3 arm64")

    def test_x86_64_maps_to_amd64(self):
        _, calls = self.run_package()
        self.assertEqual(calls[1], f"env {self.staged} 1.2.3 amd64")

    def test_outputs_list_assets_and_checksums(self):
        self.run_package(FORMATS="deb")
        self.assertIn("tool-1.2.3-linux-x86_64.deb\n", self.gh_output)
        self.assertIn("tool-1.2.3-linux-x86_64.deb.sha256\n", self.gh_output)

    def test_unsupported_arch_fails(self):
        r, calls = self.run_package(ARCH="riscv64")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])

    def test_unsupported_format_fails_before_building(self):
        r, calls = self.run_package(FORMATS="deb apk")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("::error::", r.stdout + r.stderr)
        self.assertEqual(calls, [])

    def test_missing_config_fails(self):
        r, calls = self.run_package(config=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("::error::", r.stdout + r.stderr)
        self.assertEqual(calls, [])

    def test_gpg_key_writes_detached_asc_signatures(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = d / "fakebin"
            fake.mkdir()
            (fake / "nfpm").write_text("#!/usr/bin/env bash\necho pkg > \"$7\"\n")
            (fake / "nfpm").chmod(0o755)
            gpg = fake / "gpg"
            gpg.write_text(
                f'#!/usr/bin/env bash\necho "$*" >> "{d}/gpg"\n'
                'while [ $# -gt 0 ]; do [ "$1" = --output ] && echo sig > "$2"; shift; done\n')
            gpg.chmod(0o755)
            (d / "nfpm.yaml").write_text("name: tool\n")
            bins = d / "bins"
            bins.mkdir()
            (bins / "tool").write_text("bin")
            gh_output = d / "out"
            gh_output.touch()
            r = run_script(self.script, {
                "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                "CONFIG": str(d / "nfpm.yaml"), "BIN_DIR": str(bins), "VERSION": "1.2.3",
                "ARCH": "x86_64", "NAME": "tool-1.2.3-linux-x86_64", "FORMATS": "deb",
                "OUT_DIR": str(d / "dist"), "GPG_KEY": "FAKE-GPG-KEY",
                "GITHUB_OUTPUT": str(gh_output),
            })
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((d / "dist" / "tool-1.2.3-linux-x86_64.deb.asc").is_file())
            self.assertIn("tool-1.2.3-linux-x86_64.deb.asc", gh_output.read_text())


PNG_64 = (  # a valid 64x64 PNG header is all package.sh reads
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x40\x00\x00\x00\x40\x08\x02\x00\x00\x00")


@unittest.skipIf(sys.platform == "win32", "uses bash scripts")
class PackageAppimageInstallScript(unittest.TestCase):
    script = ACTIONS / "package-appimage" / "install.sh"

    def run_install(self, **env):
        return run_script(self.script, {"DRY_RUN": "1", "TOOL_VERSION": "1.9.1", **env})

    def test_x64_runner_fetches_the_x86_64_tool_with_its_checksum(self):
        r = self.run_install(RUNNER_ARCH="X64")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("1.9.1/appimagetool-x86_64.AppImage", r.stdout)
        self.assertIn("sha256 ed4ce84f", r.stdout)

    def test_arm64_runner_fetches_the_aarch64_tool(self):
        r = self.run_install(RUNNER_ARCH="ARM64")
        self.assertIn("1.9.1/appimagetool-aarch64.AppImage", r.stdout)
        self.assertIn("sha256 f0837e74", r.stdout)

    def test_other_version_needs_a_checksum(self):
        r = self.run_install(RUNNER_ARCH="X64", TOOL_VERSION="1.9.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("appimagetool-sha256", r.stdout + r.stderr)

    def test_other_version_with_a_checksum_is_accepted(self):
        r = self.run_install(RUNNER_ARCH="X64", TOOL_VERSION="1.9.0", TOOL_SHA256="ab" * 32)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("1.9.0/appimagetool-x86_64.AppImage", r.stdout)

    def test_unknown_runner_architecture_fails(self):
        r = self.run_install(RUNNER_ARCH="PPC")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("::error::", r.stdout + r.stderr)


@unittest.skipIf(sys.platform == "win32", "uses bash scripts")
class PackageAppimageScript(unittest.TestCase):
    script = ACTIONS / "package-appimage" / "package.sh"

    def run_package(self, desktop="[Desktop Entry]\nName=Tool\nExec=tool\nIcon=tool\n",
                    icon=PNG_64, **env):
        """Run package.sh against a fake appimagetool that snapshots the AppDir it is given.

        Sets self.tree (sorted relative file paths), self.files (path -> text), self.args
        (the appimagetool command line) and self.out_files.
        """
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = d / "fakebin"
            fake.mkdir()
            tool = fake / "appimagetool"
            tool.write_text(
                '#!/usr/bin/env bash\n'
                f'echo "$ARCH $*" > "{d}/args"\n'
                'args=("$@"); n=${#args[@]}\n'
                f'cp -a "${{args[$((n-2))]}}" "{d}/snapshot"\n'
                'echo image > "${args[$((n-1))]}"\n')
            tool.chmod(0o755)
            binaries = d / "bins"
            binaries.mkdir()
            (binaries / "tool").write_text("#!/bin/sh\n")
            (binaries / "toolctl").write_text("#!/bin/sh\n")
            (d / "tool.desktop").write_text(desktop)
            if icon is not None:
                (d / "icon.png").write_bytes(icon)
            gh_output = d / "gh_output"
            gh_output.touch()
            out = d / "dist"
            full = {"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                    "BIN_DIR": str(binaries), "EXE": "tool", "DESKTOP_FILE": str(d / "tool.desktop"),
                    "ICON": str(d / "icon.png"), "NAME": "tool-1.2.3-linux-x86_64",
                    "ARCH": "x86_64", "OUT_DIR": str(out), "GITHUB_OUTPUT": str(gh_output), **env}
            result = run_script(self.script, full)
            snap = d / "snapshot"
            self.tree = sorted(str(p.relative_to(snap)) for p in snap.rglob("*")
                               if p.is_file()) if snap.exists() else []
            self.files = {str(p.relative_to(snap)): p.read_text(errors="replace")
                          for p in snap.rglob("*") if p.is_file()} if snap.exists() else {}
            self.args = (d / "args").read_text().strip() if (d / "args").exists() else ""
            self.out_files = sorted(p.name for p in out.glob("*")) if out.exists() else []
            self.gh_output = gh_output.read_text()
            return result

    def test_builds_the_image_and_checksum(self):
        r = self.run_package()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.out_files, ["tool-1.2.3-linux-x86_64.AppImage",
                                          "tool-1.2.3-linux-x86_64.AppImage.sha256"])
        self.assertIn("asset=", self.gh_output)
        self.assertIn("checksum=", self.gh_output)

    def test_appdir_layout(self):
        self.run_package()
        for path in ("AppRun", ".DirIcon", "tool.png", "tool.desktop", "usr/bin/tool",
                     "usr/bin/toolctl", "usr/share/applications/tool.desktop",
                     "usr/share/icons/hicolor/64x64/apps/tool.png"):
            self.assertIn(path, self.tree)

    def test_default_apprun_starts_the_named_exe(self):
        self.run_package()
        self.assertIn('usr/bin/tool"', self.files["AppRun"])
        self.assertNotIn("@EXE@", self.files["AppRun"])

    def test_custom_apprun_is_copied_as_is(self):
        with tempfile.TemporaryDirectory() as d:
            custom = Path(d) / "AppRun"
            custom.write_text("#!/bin/sh\necho custom\n")
            self.run_package(APPRUN=str(custom))
        self.assertEqual(self.files["AppRun"], "#!/bin/sh\necho custom\n")

    def test_without_metainfo_skips_appstream_validation(self):
        self.run_package()
        self.assertIn("--no-appstream", self.args)

    def test_with_metainfo_it_is_packaged_and_validated(self):
        with tempfile.TemporaryDirectory() as d:
            meta = Path(d) / "io.example.Tool.metainfo.xml"
            meta.write_text("<component/>")
            self.run_package(METAINFO=str(meta))
        self.assertIn("usr/share/metainfo/io.example.Tool.metainfo.xml", self.tree)
        self.assertNotIn("--no-appstream", self.args)

    def test_arch_is_passed_to_appimagetool(self):
        self.run_package(ARCH="aarch64")
        self.assertTrue(self.args.startswith("aarch64 "), self.args)

    def test_pinned_runtime_is_passed_when_installed(self):
        self.run_package(APPIMAGE_RUNTIME_DIR="/pinned")
        self.assertIn("--runtime-file /pinned/runtime-x86_64", self.args)

    def test_exe_must_be_in_bin_dir(self):
        r = self.run_package(EXE="missing")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("::error::", r.stdout + r.stderr)
        self.assertEqual(self.args, "")

    def test_desktop_file_needs_an_icon_line(self):
        r = self.run_package(desktop="[Desktop Entry]\nName=Tool\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Icon=", r.stdout + r.stderr)

    def test_icon_must_be_a_png(self):
        r = self.run_package(icon=b"not a png at all, but long enough to read")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.args, "")

    def test_unsupported_arch_fails(self):
        r = self.run_package(ARCH="riscv64")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.args, "")

    def test_gpg_key_writes_detached_asc_signature(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = d / "fakebin"
            fake.mkdir()
            (fake / "appimagetool").write_text("#!/usr/bin/env bash\necho app > \"$3\"\n")
            (fake / "appimagetool").chmod(0o755)
            gpg = fake / "gpg"
            gpg.write_text(
                '#!/usr/bin/env bash\n'
                'while [ $# -gt 0 ]; do [ "$1" = --output ] && echo sig > "$2"; shift; done\n')
            gpg.chmod(0o755)
            (d / "demo.desktop").write_text("[Desktop Entry]\nName=Tool\nIcon=tool\n")
            (d / "icon.png").write_bytes(PNG_64)
            bins = d / "bins"
            bins.mkdir()
            (bins / "tool").write_text("#!/bin/sh\n")
            gh_output = d / "out"
            gh_output.touch()
            r = run_script(self.script, {
                "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                "BIN_DIR": str(bins), "EXE": "tool",
                "DESKTOP_FILE": str(d / "demo.desktop"), "ICON": str(d / "icon.png"),
                "ARCH": "x86_64", "NAME": "tool-1.2.3-linux-x86_64",
                "OUT_DIR": str(d / "dist"), "GPG_KEY": "FAKE-GPG-KEY",
                "GITHUB_OUTPUT": str(gh_output),
            })
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((d / "dist" / "tool-1.2.3-linux-x86_64.AppImage.asc").is_file())
            self.assertIn("signature=", gh_output.read_text())


@unittest.skipIf(sys.platform == "win32", "uses a POSIX shell")
class PackageAppimageAppRun(unittest.TestCase):
    template = ACTIONS / "package-appimage" / "AppRun"

    def run_apprun(self, args=(), argv0=None):
        with tempfile.TemporaryDirectory() as d:
            appdir = Path(d) / "app"
            (appdir / "usr" / "bin").mkdir(parents=True)
            for name in ("tool", "toolctl"):
                exe = appdir / "usr" / "bin" / name
                exe.write_text(f'#!/bin/sh\necho "{name} $*"\n')
                exe.chmod(0o755)
            apprun = appdir / "AppRun"
            apprun.write_text(self.template.read_text().replace("@EXE@", "tool"))
            apprun.chmod(0o755)
            env = {**os.environ}
            env.pop("ARGV0", None)
            if argv0:
                env["ARGV0"] = argv0
            return subprocess.run(["sh", str(apprun), *args], env=env,
                                  capture_output=True, text=True).stdout.strip()

    def test_starts_the_main_exe_by_default(self):
        self.assertEqual(self.run_apprun(["a", "b"]), "tool a b")

    def test_first_argument_naming_a_binary_starts_it(self):
        self.assertEqual(self.run_apprun(["toolctl", "x"]), "toolctl x")

    def test_invoked_name_selects_the_binary(self):
        self.assertEqual(self.run_apprun(["x"], argv0="/usr/local/bin/toolctl"), "toolctl x")

    def test_unrelated_invoked_name_falls_back_to_the_main_exe(self):
        self.assertEqual(self.run_apprun(["x"], argv0="tool-1.2.3-linux-x86_64.AppImage"),
                         "tool x")


@unittest.skipIf(sys.platform == "win32", "uses bash scripts")
class PackageFlatpakInstallScript(unittest.TestCase):
    script = ACTIONS / "package-flatpak" / "install.sh"

    def run_install(self, **env):
        return run_script(self.script, {"DRY_RUN": "1", **env})

    def test_installs_the_tools_and_adds_the_remote(self):
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("apt-get install -y flatpak flatpak-builder", r.stdout)
        self.assertIn("flatpak remote-add --user --if-not-exists flathub "
                      "https://dl.flathub.org/repo/flathub.flatpakrepo", r.stdout)

    def test_runtime_repo_override_is_used_for_the_remote(self):
        r = self.run_install(RUNTIME_REPO="https://example.org/r.flatpakrepo")
        self.assertIn("flathub https://example.org/r.flatpakrepo", r.stdout)

    def test_lifts_the_apparmor_userns_restriction(self):
        r = self.run_install()
        self.assertIn("sysctl -w kernel.apparmor_restrict_unprivileged_userns=0", r.stdout)


@unittest.skipIf(sys.platform == "win32", "uses fake tools on PATH")
class PackageFlatpakScript(unittest.TestCase):
    script = ACTIONS / "package-flatpak" / "package.sh"

    def run_package(self, manifest=True, **env):
        """Run package.sh against fake flatpak-builder and flatpak.

        Sets self.builder_args / self.bundle_args (the command lines), self.src_tree (sorted
        files in the directory flatpak-builder was given the manifest from) and self.out_files.
        """
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = d / "fakebin"
            fake.mkdir()
            builder = fake / "flatpak-builder"
            builder.write_text(
                '#!/usr/bin/env bash\n'
                f'echo "$*" > "{d}/builder_args"\n'
                'manifest="${!#}"\n'
                'src="$(dirname "$manifest")"\n'
                f'(cd "$src" && find . -type f | sort) > "{d}/src_tree"\n'
                f'cat "$manifest" > "{d}/manifest_seen"\n')
            builder.chmod(0o755)
            flatpak = fake / "flatpak"
            flatpak.write_text(
                '#!/usr/bin/env bash\n'
                f'echo "$*" > "{d}/bundle_args"\n'
                '# build-bundle ... <repo> <bundle> <app-id> <branch>\n'
                'args=("$@"); n=${#args[@]}\n'
                'echo bundle > "${args[$((n-3))]}"\n')
            flatpak.chmod(0o755)
            binaries = d / "bins"
            binaries.mkdir()
            (binaries / "tool").write_text("#!/bin/sh\n")
            pack = d / "packaging"
            pack.mkdir()
            (pack / "io.example.Tool.desktop").write_text("[Desktop Entry]\n")
            if manifest:
                (pack / "io.example.Tool.yml").write_text("app-id: io.example.Tool\n")
            gh_output = d / "gh_output"
            gh_output.touch()
            out = d / "dist"
            full = {"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                    "MANIFEST": str(pack / "io.example.Tool.yml"), "BIN_DIR": str(binaries),
                    "APP_ID": "io.example.Tool", "ARCH": "x86_64",
                    "NAME": "tool-1.2.3-linux-x86_64", "OUT_DIR": str(out),
                    "GITHUB_OUTPUT": str(gh_output), **env}
            result = run_script(self.script, full)

            def read(name):
                path = d / name
                return path.read_text().strip() if path.exists() else ""
            self.builder_args = read("builder_args")
            self.bundle_args = read("bundle_args")
            self.src_tree = read("src_tree").splitlines()
            self.manifest_seen = read("manifest_seen")
            self.out_files = sorted(p.name for p in out.glob("*")) if out.exists() else []
            self.gh_output = gh_output.read_text()
            return result

    def test_builds_the_bundle_and_checksum(self):
        r = self.run_package()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.out_files, ["tool-1.2.3-linux-x86_64.flatpak",
                                          "tool-1.2.3-linux-x86_64.flatpak.sha256"])
        self.assertIn("asset=", self.gh_output)
        self.assertIn("checksum=", self.gh_output)

    def test_manifest_dir_is_copied_with_the_binaries_at_bin(self):
        self.run_package()
        self.assertEqual(self.src_tree, ["./bin/tool", "./io.example.Tool.desktop",
                                         "./io.example.Tool.yml"])
        self.assertEqual(self.manifest_seen, "app-id: io.example.Tool")

    def test_builder_arguments(self):
        self.run_package(ARCH="aarch64", BRANCH="beta")
        for flag in ("--user", "--force-clean", "--disable-rofiles-fuse",
                     "--install-deps-from=flathub", "--arch=aarch64", "--default-branch=beta"):
            self.assertIn(flag, self.builder_args)
        # State stays out of the caller's checkout.
        self.assertRegex(self.builder_args, r"--state-dir=\S*/state")

    def test_bundle_arguments(self):
        self.run_package()
        self.assertIn("build-bundle", self.bundle_args)
        self.assertIn("--arch=x86_64", self.bundle_args)
        self.assertIn("--runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo",
                      self.bundle_args)
        self.assertTrue(self.bundle_args.endswith("io.example.Tool stable"), self.bundle_args)

    def test_a_stale_bin_next_to_the_manifest_does_not_leak_in(self):
        with tempfile.TemporaryDirectory() as d:
            # Same layout as the default run, but the manifest dir already has a bin/ of its own.
            pack = Path(d) / "packaging"
            (pack / "bin").mkdir(parents=True)
            (pack / "bin" / "stale").write_text("x")
            (pack / "m.yml").write_text("app-id: io.example.Tool\n")
            self.run_package(MANIFEST=str(pack / "m.yml"))
        self.assertIn("./bin/tool", self.src_tree)
        self.assertNotIn("./bin/stale", self.src_tree)

    def test_missing_manifest_fails_before_building(self):
        r = self.run_package(MANIFEST="/nonexistent/m.yml")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("::error::", r.stdout + r.stderr)
        self.assertEqual(self.builder_args, "")

    def test_missing_bin_dir_fails_before_building(self):
        r = self.run_package(BIN_DIR="/nonexistent/bins")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.builder_args, "")

    def test_unsupported_arch_fails(self):
        r = self.run_package(ARCH="riscv64")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.builder_args, "")


PNG_1024 = (  # only the IHDR is read: a 1024x1024 PNG header
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x04\x00\x00\x00\x04\x00\x08\x02\x00\x00\x00")

PLIST_TEMPLATE = """<plist><dict>
<key>CFBundleName</key><string>@APP_NAME@</string>
<key>CFBundleExecutable</key><string>@EXECUTABLE@</string>
<key>CFBundleIdentifier</key><string>@BUNDLE_ID@</string>
<key>CFBundleVersion</key><string>@VERSION@</string>
<key>CFBundleShortVersionString</key><string>@SHORT_VERSION@</string>
<key>CFBundleIconFile</key><string>@ICON_FILE@</string>
</dict></plist>
"""


@unittest.skipIf(sys.platform == "win32", "uses fake macOS tools on PATH")
class PackageMacosScript(unittest.TestCase):
    """package.sh against fake sips, iconutil, codesign and hdiutil.

    The real tools only exist on macOS; the package-macos CI job exercises them.
    """
    script = ACTIONS / "package-macos" / "package.sh"

    def run_package(self, plist=PLIST_TEMPLATE, icon=PNG_1024, **env):
        """Sets self.stage (relative paths in the dmg's source folder, symlinks marked with
        '@'), self.files (path -> text), self.codesign (one line per call), self.sips (pixel
        sizes) and self.out_files."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = d / "fakebin"
            fake.mkdir()

            def tool(name, body):
                path = fake / name
                path.write_text("#!/usr/bin/env bash\n" + body)
                path.chmod(0o755)
            tool("sips", f'echo "$2" >> "{d}/sips"\n'
                         'while [ $# -gt 0 ]; do [ "$1" = --out ] && echo icon > "$2"; shift; done\n')
            tool("iconutil", f'(cd "$3" && ls | sort) > "{d}/iconset"\necho icns > "$5"\n')
            tool("codesign", f'echo "$*" >> "{d}/codesign"\n')
            tool("lipo",
                 f'echo "$*" >> "{d}/lipo"\n'
                 'while [ $# -gt 0 ]; do [ "$1" = -output ] && out="$2"; shift; done\n'
                 'echo universal > "$out"\n')
            tool("ditto", f'echo "$*" >> "{d}/ditto"\n'
                          'args=("$@"); echo zip > "${args[$((${#args[@]}-1))]}"\n')
            tool("xcrun", f'echo "$*" >> "{d}/xcrun"\n')
            tool("hdiutil",
                 f'echo "$*" > "{d}/hdiutil"\n'
                 'args=("$@"); n=${#args[@]}\n'
                 'while [ $# -gt 0 ]; do [ "$1" = -srcfolder ] && src="$2"; shift; done\n'
                 f'cp -R "$src" "{d}/snapshot"\n'
                 'echo dmg > "${args[$((n-1))]}"\n')
            binaries = d / "bins"
            binaries.mkdir()
            (binaries / "tool").write_text("#!/bin/sh\n")
            (binaries / "toolctl").write_text("#!/bin/sh\n")
            (d / "Info.plist").write_text(plist)
            (d / "icon.png").write_bytes(icon)
            gh_output = d / "gh_output"
            gh_output.touch()
            out = d / "dist"
            full = {"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                    "BIN_DIR": str(binaries), "EXE": "tool", "APP_NAME": "Tool",
                    "BUNDLE_ID": "io.example.Tool", "VERSION": "1.2.3",
                    "INFO_PLIST": str(d / "Info.plist"), "ICON": str(d / "icon.png"),
                    "NAME": "tool-1.2.3-macos-aarch64", "OUT_DIR": str(out),
                    "GITHUB_OUTPUT": str(gh_output), **env}
            result = run_script(self.script, full)

            def read(name):
                path = d / name
                return path.read_text().strip().splitlines() if path.exists() else []
            snap = d / "snapshot"
            self.stage, self.files = [], {}
            if snap.exists():
                for p in sorted(snap.rglob("*")):
                    rel = str(p.relative_to(snap))
                    if p.is_symlink():
                        self.stage.append(rel + "@")
                    elif p.is_file():
                        self.stage.append(rel)
                        self.files[rel] = p.read_text(errors="replace")
            self.codesign = read("codesign")
            self.lipo = read("lipo")
            self.xcrun = read("xcrun")
            self.sips = read("sips")
            self.iconset = read("iconset")
            self.hdiutil = " ".join(read("hdiutil"))
            self.out_files = sorted(p.name for p in out.glob("*")) if out.exists() else []
            self.gh_output = gh_output.read_text()
            return result

    def test_builds_the_dmg_and_checksum(self):
        r = self.run_package()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.out_files, ["tool-1.2.3-macos-aarch64.dmg",
                                          "tool-1.2.3-macos-aarch64.dmg.sha256"])
        self.assertIn("asset=", self.gh_output)

    def test_bundle_layout_with_all_binaries_in_macos(self):
        self.run_package()
        for path in ("Tool.app/Contents/MacOS/tool", "Tool.app/Contents/MacOS/toolctl",
                     "Tool.app/Contents/Info.plist", "Tool.app/Contents/Resources/Tool.icns"):
            self.assertIn(path, self.stage)

    def test_dmg_holds_an_applications_shortcut(self):
        self.run_package()
        self.assertIn("Applications@", self.stage)
        self.assertIn("-volname Tool", self.hdiutil)
        self.assertIn("-format UDZO", self.hdiutil)

    def test_info_plist_placeholders_are_replaced(self):
        self.run_package()
        plist = self.files["Tool.app/Contents/Info.plist"]
        self.assertNotIn("@", plist)
        for fragment in ("<string>Tool</string>", "<string>tool</string>",
                         "<string>io.example.Tool</string>", "<string>1.2.3</string>"):
            self.assertIn(fragment, plist)

    def test_prerelease_is_dropped_from_the_short_version_only(self):
        self.run_package(VERSION="1.2.3-rc.1")
        plist = self.files["Tool.app/Contents/Info.plist"]
        self.assertIn("<key>CFBundleVersion</key><string>1.2.3-rc.1</string>", plist)
        self.assertIn("<key>CFBundleShortVersionString</key><string>1.2.3</string>", plist)

    def test_iconset_has_all_ten_sizes(self):
        self.run_package()
        self.assertEqual(len(self.iconset), 10)
        self.assertIn("icon_512x512@2x.png", self.iconset)
        self.assertEqual(sorted(set(self.sips), key=int), ["16", "32", "64", "128", "256", "512", "1024"])

    def test_signs_ad_hoc_by_default_binaries_first_then_the_bundle(self):
        self.run_package()
        self.assertEqual(len(self.codesign), 4)  # two binaries, the bundle, and the verify
        for line in self.codesign[:3]:
            self.assertTrue(line.startswith("--force --sign - "), line)
        self.assertTrue(self.codesign[2].endswith("Tool.app"), self.codesign[2])
        self.assertNotIn("--options runtime", " ".join(self.codesign))
        self.assertTrue(self.codesign[3].startswith("--verify"), self.codesign[3])

    def test_developer_id_turns_on_hardened_runtime_and_keeps_spaces_intact(self):
        self.run_package(SIGN_IDENTITY="Developer ID Application: Example (ABCDE12345)")
        for line in self.codesign[:3]:
            self.assertIn("--sign Developer ID Application: Example (ABCDE12345) "
                          "--options runtime --timestamp", line)

    def test_icon_must_be_at_least_1024(self):
        small = PNG_1024.replace(b"\x00\x00\x04\x00\x00\x00\x04\x00", b"\x00\x00\x02\x00\x00\x00\x02\x00")
        r = self.run_package(icon=small)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("1024", r.stdout + r.stderr)
        self.assertEqual(self.out_files, [])

    def test_icon_must_be_a_png(self):
        r = self.run_package(icon=b"not a png at all, but long enough to read")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("::error::", r.stdout + r.stderr)

    def test_exe_must_be_in_bin_dir(self):
        r = self.run_package(EXE="missing")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.codesign, [])

    def test_missing_plist_fails(self):
        r = self.run_package(INFO_PLIST="/nonexistent/Info.plist")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("info-plist", r.stdout + r.stderr)

    def test_merge_bin_dir_combines_binaries_with_lipo(self):
        with tempfile.TemporaryDirectory() as other:
            other = Path(other)
            (other / "tool").write_text("#!/bin/sh\n")
            (other / "toolctl").write_text("#!/bin/sh\n")
            r = self.run_package(MERGE_BIN_DIR=str(other))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.lipo), 2)
        self.assertTrue(any("-create" in line and "/tool " in line for line in self.lipo))
        self.assertTrue(any("-create" in line and "/toolctl " in line for line in self.lipo))

    def test_missing_merge_bin_dir_fails(self):
        r = self.run_package(MERGE_BIN_DIR="/nonexistent/merge-bins")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("merge-bin-dir", r.stdout + r.stderr)

    def test_missing_binary_in_merge_bin_dir_fails(self):
        with tempfile.TemporaryDirectory() as other:
            (Path(other) / "tool").write_text("#!/bin/sh\n")
            r = self.run_package(MERGE_BIN_DIR=other)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("toolctl", r.stdout + r.stderr)

    def test_notarize_requires_developer_id_identity(self):
        r = self.run_package(NOTARIZE="true", NOTARY_PROFILE="my-profile")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Developer ID", r.stdout + r.stderr)

    def test_notarize_with_profile_submits_staples_and_signs_dmg(self):
        r = self.run_package(SIGN_IDENTITY="Developer ID Application: Example",
                             NOTARIZE="true", NOTARY_PROFILE="my-profile")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(any("notarytool submit" in line and "--keychain-profile my-profile" in line
                            for line in self.xcrun))
        self.assertTrue(any("stapler staple" in line for line in self.xcrun))
        self.assertTrue(self.codesign[-1].endswith(".dmg"))

    def test_notarize_with_api_key_submits_and_staples(self):
        r = self.run_package(SIGN_IDENTITY="Developer ID Application: Example",
                             NOTARIZE="true", NOTARY_KEY_ID="KEY123",
                             NOTARY_ISSUER_ID="ISSUER456", NOTARY_KEY="PRIVATE KEY DATA")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(any("notarytool submit" in line and "--key-id KEY123" in line
                            and "--issuer ISSUER456" in line for line in self.xcrun))
        self.assertTrue(any("stapler staple" in line for line in self.xcrun))


class PackageWindowsInstallScript(unittest.TestCase):
    script = ACTIONS / "package-windows" / "install.sh"

    def test_dry_run_pins_the_wix_version(self):
        r = run_script(self.script, {"DRY_RUN": "1", "WIX_VERSION": "7.0.1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("dotnet tool install wix --version 7.0.1", r.stdout)

    def test_version_is_required(self):
        r = run_script(self.script, {"DRY_RUN": "1", "WIX_VERSION": ""})
        self.assertNotEqual(r.returncode, 0)


@unittest.skipIf(sys.platform == "win32", "uses a fake wix on PATH")
class PackageWindowsScript(unittest.TestCase):
    """package.sh against a fake wix; the package-windows CI job runs the real one."""
    script = ACTIONS / "package-windows" / "package.sh"

    def run_package(self, **env):
        """Sets self.wix (the arguments of the wix call), self.out_files and self.gh_output."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = d / "fakebin"
            fake.mkdir()
            wix = fake / "wix"
            wix.write_text(
                "#!/usr/bin/env bash\n"
                f'printf "%s\\n" "$@" > "{d}/wix"\n'
                'while [ $# -gt 0 ]; do [ "$1" = -o ] && echo msi > "$2"; shift; done\n')
            wix.chmod(0o755)
            binaries = d / "bins"
            binaries.mkdir()
            (binaries / "tool.exe").write_text("MZ")
            (d / "tool.wxs").write_text("<Wix/>")
            gh_output = d / "gh_output"
            gh_output.touch()
            out = d / "dist"
            full = {"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                    "BIN_DIR": str(binaries), "WXS": str(d / "tool.wxs"),
                    "NAME": "tool-1.2.3-windows-x86_64", "VERSION": "1.2.3",
                    "OUT_DIR": str(out), "GITHUB_OUTPUT": str(gh_output), **env}
            result = run_script(self.script, full)
            wix_args = d / "wix"
            self.wix = wix_args.read_text().splitlines() if wix_args.exists() else []
            self.out_files = sorted(p.name for p in out.glob("*")) if out.exists() else []
            self.gh_output = gh_output.read_text()
            self.bins = str(binaries)
            return result

    def test_builds_the_msi_and_checksum(self):
        r = self.run_package()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.out_files, ["tool-1.2.3-windows-x86_64.msi",
                                          "tool-1.2.3-windows-x86_64.msi.sha256"])
        self.assertIn("asset=", self.gh_output)
        self.assertIn("checksum=", self.gh_output)

    def test_passes_bindir_version_and_arch_to_wix(self):
        self.run_package()
        self.assertEqual(self.wix[0], "build")
        self.assertEqual(self.wix[self.wix.index("-arch") + 1], "x64")
        defines = [self.wix[i + 1] for i, a in enumerate(self.wix) if a == "-d"]
        self.assertIn("Version=1.2.3", defines)
        self.assertTrue(any(x.startswith("BinDir=") and x.endswith("bins") for x in defines), defines)
        self.assertTrue(self.wix[-1].endswith("tool.wxs"))

    def test_prerelease_and_build_suffixes_are_dropped_from_the_msi_version(self):
        for version in ("1.2.3-rc.1", "1.2.3+build.5", "1.2.3-rc.1+build.5"):
            with self.subTest(version=version):
                self.run_package(VERSION=version)
                self.assertIn("Version=1.2.3", self.wix)

    def test_extra_defines_are_passed_one_per_line(self):
        self.run_package(EXTRA_DEFINES="Manufacturer=Example Co\n\nUpgradeCode=abc-123\n")
        self.assertIn("Manufacturer=Example Co", self.wix)
        self.assertIn("UpgradeCode=abc-123", self.wix)

    def test_accept_eula_is_passed_to_wix_build(self):
        self.run_package(WIX_ACCEPT_EULA="wix7")
        self.assertEqual(self.wix[:3], ["build", "-acceptEula", "wix7"])

    def test_no_eula_switch_unless_asked_for(self):
        self.run_package()
        self.assertNotIn("-acceptEula", self.wix)

    def test_arm64_is_passed_through(self):
        self.run_package(ARCH="arm64")
        self.assertEqual(self.wix[self.wix.index("-arch") + 1], "arm64")

    def test_unknown_arch_fails_before_wix_runs(self):
        r = self.run_package(ARCH="ppc")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("::error::", r.stdout + r.stderr)
        self.assertEqual(self.wix, [])

    def test_non_numeric_version_fails(self):
        r = self.run_package(VERSION="latest")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.wix, [])

    def test_missing_wxs_fails(self):
        r = self.run_package(WXS="/nonexistent/tool.wxs")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("wxs", r.stdout + r.stderr)

    def test_missing_bin_dir_fails(self):
        r = self.run_package(BIN_DIR="/nonexistent/bins")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("bin-dir", r.stdout + r.stderr)

    def test_sign_cert_signs_exe_and_msi(self):
        import base64
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = d / "fakebin"
            fake.mkdir()
            (fake / "wix").write_text(
                f'#!/usr/bin/env bash\necho "$*" > "{d}/wix"\n'
                'while [ $# -gt 0 ]; do [ "$1" = -o ] && echo msi > "$2"; shift; done\n')
            (fake / "wix").chmod(0o755)
            (fake / "signtool").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{d}/signtool"\n')
            (fake / "signtool").chmod(0o755)
            bins = d / "bins"
            bins.mkdir()
            (bins / "tool.exe").write_text("mz")
            (d / "tool.wxs").write_text("<Wix/>")
            cert_b64 = base64.b64encode(b"FAKE-PFX").decode("ascii")
            r = run_script(self.script, {
                "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                "BIN_DIR": str(bins), "WXS": str(d / "tool.wxs"),
                "NAME": "tool-1.2.3-windows-x86_64", "VERSION": "1.2.3",
                "OUT_DIR": str(d / "dist"), "SIGN_CERT": cert_b64, "SIGN_PASSWORD": "secret",
            })
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            calls = (d / "signtool").read_text().splitlines()
            self.assertEqual(len(calls), 2)
            self.assertIn("tool.exe", calls[0])
            self.assertIn("tool-1.2.3-windows-x86_64.msi", calls[1])
            self.assertIn("/p secret", calls[0])


class ReleaseManifestScript(unittest.TestCase):
    script = ACTIONS / "release-manifest" / "manifest.py"

    def run_manifest(self, files, checksums=True, **env):
        """files: {relative path: bytes}. Sets self.manifest (parsed JSON or None) and
        self.out_files; returns the process result."""
        import hashlib
        import json
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            assets = d / "assets"
            for rel, data in files.items():
                path = assets / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                if checksums and not rel.endswith(".sha256"):
                    digest = hashlib.sha256(data).hexdigest()
                    path.with_name(path.name + ".sha256").write_text(f"{digest}  {path.name}\n")
            assets.mkdir(exist_ok=True)
            out = d / "dist"
            gh_output = d / "gh_output"
            gh_output.touch()
            full = {"ASSETS_DIR": str(assets), "NAME": "tool", "VERSION": "1.2.3",
                    "COMMIT": "abc123", "OUT_DIR": str(out), "GITHUB_OUTPUT": str(gh_output),
                    "CREATED": "2026-10-20T12:00:00Z", **env}
            result = subprocess.run([sys.executable, "-I", str(self.script)],
                                    env={**os.environ, **full}, capture_output=True, text=True)
            target = out / f"tool-{full['VERSION']}-manifest.json"
            self.manifest = json.loads(target.read_text()) if target.exists() else None
            self.out_files = sorted(p.name for p in out.glob("*")) if out.exists() else []
            self.gh_output = gh_output.read_text()
            self.tmp_assets = str(assets)
            return result

    FILES = {
        "linux-deb/tool-1.2.3-linux-x86_64.deb": b"deb",
        "linux-rpm/tool-1.2.3-linux-x86_64.rpm": b"rpm",
        "appimage/tool-1.2.3-linux-aarch64.AppImage": b"appimage",
        "flatpak/tool-1.2.3-linux-x86_64.flatpak": b"flatpak",
        "mac/tool-1.2.3-macos-aarch64.dmg": b"dmg",
        "win/tool-1.2.3-windows-x86_64.msi": b"msi!",
        "win-zip/tool-1.2.3-windows-x86_64.zip": b"zip",
        "tar/tool-1.2.3-linux-x86_64.tar.gz": b"targz",
    }

    def asset(self, name):
        return next(a for a in self.manifest["assets"] if a["file"] == name)

    def test_writes_the_manifest_header(self):
        r = self.run_manifest(self.FILES)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.out_files, ["tool-1.2.3-manifest.json"])
        m = self.manifest
        self.assertEqual((m["schema"], m["name"], m["version"], m["prerelease"]),
                         (1, "tool", "1.2.3", False))
        self.assertEqual((m["commit"], m["created"]), ("abc123", "2026-10-20T12:00:00Z"))
        self.assertIn("manifest=", self.gh_output)

    def test_describes_each_format(self):
        self.run_manifest(self.FILES)
        expected = {
            "tool-1.2.3-linux-x86_64.deb": ("linux", "x86_64", "deb", "installer"),
            "tool-1.2.3-linux-x86_64.rpm": ("linux", "x86_64", "rpm", "installer"),
            "tool-1.2.3-linux-aarch64.AppImage": ("linux", "aarch64", "appimage", "installer"),
            "tool-1.2.3-linux-x86_64.flatpak": ("linux", "x86_64", "flatpak", "installer"),
            "tool-1.2.3-macos-aarch64.dmg": ("macos", "aarch64", "dmg", "installer"),
            "tool-1.2.3-windows-x86_64.msi": ("windows", "x86_64", "msi", "installer"),
            "tool-1.2.3-windows-x86_64.zip": ("windows", "x86_64", "zip", "archive"),
            "tool-1.2.3-linux-x86_64.tar.gz": ("linux", "x86_64", "tar.gz", "archive"),
        }
        for file, fields in expected.items():
            with self.subTest(file=file):
                a = self.asset(file)
                self.assertEqual((a["os"], a["arch"], a["format"], a["kind"]), fields)

    def test_size_and_sha256_match_the_file(self):
        import hashlib
        self.run_manifest(self.FILES)
        a = self.asset("tool-1.2.3-windows-x86_64.msi")
        self.assertEqual(a["size"], 4)
        self.assertEqual(a["sha256"], hashlib.sha256(b"msi!").hexdigest())
        self.assertIs(a["signed"], False)

    def test_assets_are_sorted_and_checksum_files_are_not_assets(self):
        self.run_manifest(self.FILES)
        names = [a["file"] for a in self.manifest["assets"]]
        self.assertEqual(names, sorted(names))
        self.assertEqual(len(names), len(self.FILES))

    def test_a_prerelease_version_is_flagged_and_a_variant_is_accepted(self):
        r = self.run_manifest({"a/tool-1.2.3-rc.1-linux-x86_64-musl.tar.gz": b"x"},
                              VERSION="1.2.3-rc.1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIs(self.manifest["prerelease"], True)
        self.assertEqual(self.manifest["assets"][0]["arch"], "x86_64")

    def test_signed_flag_is_recorded(self):
        self.run_manifest(self.FILES, SIGNED="true")
        self.assertTrue(all(a["signed"] for a in self.manifest["assets"]))

    def test_missing_checksum_fails(self):
        r = self.run_manifest(self.FILES, checksums=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(".sha256", r.stdout + r.stderr)
        self.assertEqual(self.out_files, [])

    def test_checksum_mismatch_fails(self):
        files = dict(self.FILES)
        files["mac/tool-1.2.3-macos-aarch64.dmg.sha256"] = b"0" * 64 + b"  tool-1.2.3-macos-aarch64.dmg\n"
        r = self.run_manifest({**files})
        # the helper only writes checksums for non-.sha256 files, so the planted one stands
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not match", r.stdout + r.stderr)

    def test_misnamed_asset_fails(self):
        for name in ("tool-1.2.3-linux-amd64.deb", "other-1.2.3-linux-x86_64.deb",
                     "tool-1.2.3-beos-x86_64.deb", "tool-1.2.3-linux-x86_64"):
            with self.subTest(name=name):
                r = self.run_manifest({name: b"x"})
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("::error::", r.stdout + r.stderr)

    def test_duplicate_file_names_fail(self):
        r = self.run_manifest({"a/tool-1.2.3-linux-x86_64.deb": b"1",
                               "b/tool-1.2.3-linux-x86_64.deb": b"2"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("twice", r.stdout + r.stderr)

    def test_empty_assets_dir_fails(self):
        r = self.run_manifest({})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no assets", r.stdout + r.stderr)

    def test_a_previous_manifest_in_the_directory_is_ignored(self):
        files = {**self.FILES, "m/tool-1.2.3-manifest.json": b"{}"}
        r = self.run_manifest(files)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_signature_sidecars_and_signed_oses_mark_matching_assets_signed(self):
        files = {
            **self.FILES,
            "linux-deb/tool-1.2.3-linux-x86_64.deb.asc": b"-----BEGIN PGP SIGNATURE-----",
        }
        r = self.run_manifest(files, SIGNED_OSES="macos")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        by_file = {a["file"]: a for a in self.manifest["assets"]}
        self.assertTrue(by_file["tool-1.2.3-linux-x86_64.deb"]["signed"])
        self.assertTrue(by_file["tool-1.2.3-macos-aarch64.dmg"]["signed"])
        self.assertFalse(by_file["tool-1.2.3-windows-x86_64.msi"]["signed"])
        self.assertEqual(len(self.manifest["assets"]), len(self.FILES))


@unittest.skipIf(sys.platform == "win32", "uses a fake gh on PATH")
class PublishReleaseScript(unittest.TestCase):
    script = ACTIONS / "publish-release" / "publish.sh"

    FILES = {
        "deb/tool-1.2.3-linux-x86_64.deb": "deb",
        "deb/tool-1.2.3-linux-x86_64.deb.sha256": "h  tool-1.2.3-linux-x86_64.deb\n",
        "dmg/tool-1.2.3-macos-aarch64.dmg": "dmg",
        "dmg/tool-1.2.3-macos-aarch64.dmg.sha256": "h  tool-1.2.3-macos-aarch64.dmg\n",
    }

    def run_publish(self, files=None, manifest=True, exists=False, fail_on="", **env):
        """Run publish.sh against a fake gh; sets self.calls (one list of args per gh call)."""
        if files is None:
            files = self.FILES
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = d / "fakebin"
            fake.mkdir()
            calls = d / "calls"
            gh = fake / "gh"
            view_rc = 0 if exists else 1
            gh.write_text(
                "#!/usr/bin/env bash\n"
                f'if [ "$1 $2" = "release view" ]; then exit {view_rc}; fi\n'
                f'printf "%s\\t" "$@" >> "{calls}"; printf "\\n" >> "{calls}"\n'
                f'if [ -n "{fail_on}" ] && [ "$2" = "{fail_on}" ]; then exit 1; fi\n')
            gh.chmod(0o755)
            assets = d / "assets"
            assets.mkdir()
            for rel, text in files.items():
                path = assets / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            manifest_path = d / "dist" / "tool-1.2.3-manifest.json"
            if manifest:
                manifest_path.parent.mkdir(parents=True, exist_ok=True)
                manifest_path.write_text("{}\n")
            full = {"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                    "ASSETS_DIR": str(assets), "MANIFEST": str(manifest_path),
                    "TAG": "v1.2.3", **env}
            result = run_script(self.script, full)
            self.calls = [line.split("\t")[:-1]
                          for line in calls.read_text().splitlines()] if calls.exists() else []
            return result

    def test_creates_draft_uploads_assets_and_manifest_then_publishes(self):
        r = self.run_publish()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([c[:3] for c in self.calls], [
            ["release", "create", "v1.2.3"],
            ["release", "upload", "v1.2.3"],
            ["release", "edit", "v1.2.3"],
        ])
        create, upload, edit = self.calls
        self.assertIn("--draft", create)
        self.assertIn("--verify-tag", create)
        self.assertIn("--generate-notes", create)
        self.assertNotIn("--prerelease", create)
        self.assertEqual(upload[3], "--clobber")
        uploaded = [Path(p).name for p in upload[4:]]
        self.assertEqual(uploaded, [
            "tool-1.2.3-linux-x86_64.deb",
            "tool-1.2.3-linux-x86_64.deb.sha256",
            "tool-1.2.3-macos-aarch64.dmg",
            "tool-1.2.3-macos-aarch64.dmg.sha256",
            "tool-1.2.3-manifest.json",
        ])
        self.assertEqual(edit[3:], ["--draft=false"])

    def test_upload_failure_leaves_the_release_a_draft(self):
        r = self.run_publish(fail_on="upload")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual([c[1] for c in self.calls], ["create", "upload"])

    def test_existing_release_skips_create_and_uploads_with_clobber(self):
        r = self.run_publish(exists=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([c[1] for c in self.calls], ["upload", "edit"])

    def test_prerelease_auto_detects_hyphen_in_the_tag(self):
        self.run_publish(TAG="v1.2.3-rc.1")
        self.assertIn("--prerelease", self.calls[0])

    def test_prerelease_can_be_forced_on_or_off(self):
        self.run_publish(TAG="v1.2.3", PRERELEASE="true")
        self.assertIn("--prerelease", self.calls[0])
        self.run_publish(TAG="v1.2.3-rc.1", PRERELEASE="false")
        self.assertNotIn("--prerelease", self.calls[0])

    def test_draft_true_keeps_the_release_a_draft(self):
        r = self.run_publish(DRAFT="true")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([c[1] for c in self.calls], ["create", "upload"])

    def test_title_and_notes_reach_gh_release_create(self):
        self.run_publish(TITLE="Tool 1.2.3", NOTES="Unsigned macOS build.")
        create = self.calls[0]
        self.assertEqual(create[create.index("--title") + 1], "Tool 1.2.3")
        self.assertEqual(create[create.index("--notes") + 1], "Unsigned macOS build.")
        self.assertIn("--generate-notes", create)

    def test_generate_notes_false_without_notes_passes_empty_notes(self):
        self.run_publish(GENERATE_NOTES="false")
        create = self.calls[0]
        self.assertNotIn("--generate-notes", create)
        self.assertEqual(create[create.index("--notes") + 1], "")

    def test_manifest_inside_assets_dir_is_uploaded_once(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = d / "fakebin"
            fake.mkdir()
            calls = d / "calls"
            gh = fake / "gh"
            gh.write_text(
                "#!/usr/bin/env bash\n"
                'if [ "$1 $2" = "release view" ]; then exit 1; fi\n'
                f'printf "%s\\t" "$@" >> "{calls}"; printf "\\n" >> "{calls}"\n')
            gh.chmod(0o755)
            assets = d / "assets"
            assets.mkdir()
            (assets / "tool-1.2.3-linux-x86_64.deb").write_text("deb")
            manifest = assets / "tool-1.2.3-manifest.json"
            manifest.write_text("{}\n")
            r = run_script(self.script, {
                "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                "ASSETS_DIR": str(assets), "MANIFEST": str(manifest), "TAG": "v1.2.3",
            })
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            upload = calls.read_text().splitlines()[1].rstrip("\t").split("\t")
            uploaded = [Path(p).name for p in upload[4:]]
            self.assertEqual(uploaded, ["tool-1.2.3-linux-x86_64.deb", "tool-1.2.3-manifest.json"])

    def test_duplicate_file_names_fail_before_calling_gh(self):
        r = self.run_publish(files={
            "a/tool-1.2.3-linux-x86_64.deb": "1",
            "b/tool-1.2.3-linux-x86_64.deb": "2",
        })
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("duplicate", r.stdout + r.stderr)
        self.assertEqual(self.calls, [])

    def test_empty_assets_dir_fails_before_calling_gh(self):
        r = self.run_publish(files={})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no assets", r.stdout + r.stderr)
        self.assertEqual(self.calls, [])

    def test_missing_manifest_fails_before_calling_gh(self):
        r = self.run_publish(manifest=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("manifest", r.stdout + r.stderr)
        self.assertEqual(self.calls, [])

    def test_invalid_boolean_or_prerelease_input_fails(self):
        for env in ({"PRERELEASE": "maybe"}, {"DRAFT": "yes"}, {"GENERATE_NOTES": "no"}):
            with self.subTest(env=env):
                r = self.run_publish(**env)
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(self.calls, [])


class PublishReleaseAction(unittest.TestCase):
    path = ACTIONS / "publish-release" / "action.yml"

    def setUp(self):
        self.text = self.path.read_text(encoding="utf-8")

    def test_attest_input_defaults_off_and_guards_attestation_step(self):
        self.assertRegex(self.text, r"(?ms)^  attest:\n.*?default: \"false\"")
        self.assertIn("if: inputs.attest == 'true'", self.text)
        self.assertIn("actions/attest@v", self.text)


@unittest.skipIf(sys.platform == "win32", "uses a fake cargo on PATH")
class CheckVersionScript(unittest.TestCase):
    script = ACTIONS / "check-version" / "check.sh"

    def run_check(self, packages, **env):
        import json as _json
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = d / "fakebin"
            fake.mkdir()
            payload = _json.dumps({"packages": packages})
            (fake / "cargo").write_text(
                f"#!/usr/bin/env bash\ncat <<'JSON'\n{payload}\nJSON\n"
            )
            (fake / "cargo").chmod(0o755)
            manifest = d / "Cargo.toml"
            manifest.write_text("[package]\nname = 'app'\n")
            gh_output = d / "out"
            gh_output.touch()
            full_env = {
                "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                "MANIFEST_PATH": str(manifest),
                "GITHUB_OUTPUT": str(gh_output),
                **env,
            }
            r = run_script(self.script, full_env)
            self.gh_output = gh_output.read_text(encoding="utf-8")
            return r

    def test_matching_tag_outputs_version_and_tag(self):
        r = self.run_check(
            [{"name": "app", "version": "1.2.3"}, {"name": "cli", "version": "1.2.3"}],
            TAG="v1.2.3",
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("version=1.2.3\n", self.gh_output)
        self.assertIn("tag=v1.2.3\n", self.gh_output)

    def test_empty_tag_allowed_by_default_and_fails_when_required(self):
        r = self.run_check([{"name": "app", "version": "1.2.3"}], TAG="")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("version=1.2.3\n", self.gh_output)

        r = self.run_check(
            [{"name": "app", "version": "1.2.3"}], TAG="", REQUIRE_TAG="true"
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("tag is required", r.stdout + r.stderr)

    def test_mismatched_tag_fails(self):
        r = self.run_check([{"name": "app", "version": "1.2.3"}], TAG="v1.2.4")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not match", r.stdout + r.stderr)

    def test_disagreeing_versions_fail_unless_filtered_by_packages(self):
        pkgs = [{"name": "app", "version": "1.2.3"}, {"name": "tool", "version": "0.1.0"}]
        r = self.run_check(pkgs, TAG="v1.2.3")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("disagree", r.stdout + r.stderr)

        r = self.run_check(pkgs, PACKAGES="app", TAG="v1.2.3")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("version=1.2.3\n", self.gh_output)


if __name__ == "__main__":
    unittest.main()
