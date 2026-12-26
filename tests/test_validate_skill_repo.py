"""Offline regression tests using disposable repositories and the real Git CLI."""
import codecs
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "validate_skill_repo.py"
SPEC = importlib.util.spec_from_file_location("validator", SCRIPT)
validator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validator)
GIT = shutil.which("git")
WINDOWS = sys.platform == "win32"
CONFIG = ".skill-publisher.json"
TERMS_ENV = "SKILL_PUBLISHER_PRIVATE_TERMS"
KIND = "skill-publisher-private-v1"
TOKEN = "ghp_" + "a" * 24
EXAMPLE = "/Us" + "ers/" + "alice/"
KEY = "-" * 5 + "BEGIN PRIVATE KEY" + "-" * 5
LARGE = 2 * 1024 * 1024 + 1


def skill(name="sample", version=None):
    header = "---\nname: " + name + "\ndescription: Example\n"
    if version:
        header += "metadata:\n  version: " + version + "\n"
    return header + "---\n"


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
    return path


def fingerprint(files):
    payload = bytearray(b"skill-publisher-v1\0")
    for name, data in sorted(files.items(), key=lambda item: item[0].encode()):
        payload.extend(name.encode() + b"\0")
        payload.extend(hashlib.sha256(data).digest())
    return hashlib.sha256(payload).hexdigest()


def json_strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from json_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from json_strings(item)
    elif isinstance(value, str):
        yield value


def codes(report, group="errors"):
    return [row["code"] for row in report[group]]


class Sandbox(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="publisher-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.repo = self.base / "sample"
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items()
                    if not k.upper().startswith("GIT_") and k.upper() != TERMS_ENV}
        home = str(self.base)
        self.env.update(HOME=home, USERPROFILE=home, APPDATA=home, XDG_CONFIG_HOME=home,
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        self.entry = self.put("SKILL.md", skill())
        self.cli = [sys.executable, "-I", "-B", str(SCRIPT)]

    def git(self, *args, cwd=None):
        command = [GIT, "-c", "user.name=Test Author", "-c", "user.email=test@example.org",
                   "-c", "core.hooksPath=", "-c", "commit.gpgsign=false", *args]
        return subprocess.check_output(command, cwd=cwd or self.repo, env=self.env).strip()

    def commit(self):
        self.git("add", "-f", "-A")
        self.git("commit", "-qm", "snapshot")

    def put(self, name, content):
        return write(self.repo / name, content)

    def config(self, **fields):
        return self.put(CONFIG, json.dumps({"schemaVersion": 1, **fields}) + "\n")

    def terms(self, **fields):
        data = {"schemaVersion": 1, "kind": KIND, **fields}
        return write(self.base / "local.json", json.dumps(data))

    def invoke(self, expected, *args, root=None, github=False, private=False, human=False):
        command = self.cli.copy()
        if not human:
            command.append("--json")
        if not github:
            command.append("--skip-github")
        if not private and "--private-terms" not in args:
            command.append("--no-private-terms")
        if root is not None:
            command.append(str(root))
        result = subprocess.run([*command, *args], cwd=self.repo, env=self.env,
                                capture_output=True, timeout=90)
        self.output = result.stdout + result.stderr
        self.assertEqual(result.returncode, expected, self.output[:3000])
        self.assertEqual(result.stderr, b"")
        if human:
            return result.stdout.decode("utf-8")
        report = json.loads(result.stdout.decode("utf-8"))
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["exit_code"], expected)
        self.assertIs(report["ok"], expected == 0)
        self.assertEqual(bool(report["errors"]), expected != 0)
        return report

    def error(self, code, *args, expected=2, **kwargs):
        report = self.invoke(expected, *args, **kwargs)
        self.assertIn(code, codes(report), report)
        return report

    def symlink(self, link, target):
        try:
            link.symlink_to(target, target_is_directory=target.is_dir())
        except OSError as exc:
            if WINDOWS and exc.winerror == 1314:
                self.skipTest("Creating symlinks requires Windows developer mode or privilege")
            raise


class LayoutAndCli(Sandbox):
    def test_root_and_explicit_install_name(self):
        report = self.invoke(0)
        self.assertEqual(report["layout"], "single-root")
        self.assertEqual(report["packages"]["sample"]["subpath"], ".")
        self.put("SKILL.md", skill("other"))
        self.error("NAME_MISMATCH")
        self.config(packages=[dict(name="other", path=".")])
        report = self.invoke(0)
        self.assertEqual(report["layout"], "explicit")
        self.assertEqual(set(report["packages"]), {"other"})

    def test_empty_conflict_and_one_nested_skill(self):
        self.entry.unlink()
        self.error("INVALID_LAYOUT")
        self.put("skills/one/SKILL.md", skill("one"))
        report = self.invoke(0)
        self.assertEqual(report["layout"], "multi-skills")
        self.assertEqual(report["packages"]["one"]["subpath"], "skills/one")
        self.put("SKILL.md", skill())
        self.error("INVALID_LAYOUT")

    def test_explicit_packages_must_match_exactly(self):
        self.entry.unlink()
        item = dict(name="one", path="skills/one")
        self.put("skills/one/SKILL.md", skill("one"))
        self.config(packages=[item])
        self.invoke(0)
        for packages in ([item, item], [], [dict(name="two", path="skills/two")]):
            with self.subTest(packages=packages):
                self.config(packages=packages)
                self.error("INVALID_PACKAGES")
        for path in ("skills/two", "../one", "/one", "skills\\one"):
            with self.subTest(path=path):
                self.config(packages=[dict(name="one", path=path)])
                self.error("INVALID_REPO_CONFIG")

    def test_invalid_package_names(self):
        self.entry.unlink()
        for name in ("a" * 65, "Bad", "two--words", "a_b"):
            with self.subTest(name=name):
                entry = self.put("skills/" + name + "/SKILL.md", skill(name))
                self.error("INVALID_PACKAGE_NAME")
                entry.unlink()
        name = "a" * 64
        self.put("skills/" + name + "/SKILL.md", skill(name))
        self.invoke(0)

    def test_linked_worktree_name(self):
        self.commit()
        other = self.base / "different"
        self.git("worktree", "add", "-q", "--detach", other)
        report = self.invoke(0, "--release", root=other)
        self.assertEqual(set(report["packages"]), {"sample"})

    def test_invalid_arguments_and_roots(self):
        for args in [("--unknown",), ("--rel",), ("--github-repo", "bad/name/extra"),
                     ("--private-terms", "x", "--no-private-terms")]:
            with self.subTest(args=args):
                self.error("INVALID_ARGUMENTS", *args, expected=1)
        nested = self.repo / "nested"
        self.error("INVALID_ROOT", root=nested, expected=1)
        nested.mkdir()
        self.error("NOT_REPO_ROOT", root=nested, expected=1)

    def test_non_git_and_unborn(self):
        report = self.error("NO_HEAD", "--release")
        self.assertEqual(report["packages"]["sample"]["commit_tree"]["status"], "unknown")
        plain = self.base / "plain"
        write(plain / "SKILL.md", skill("plain"))
        report = self.invoke(0, root=plain)
        self.assertIn("NOT_GIT_REPO", codes(report, "warnings"))
        self.assertFalse(report["git"]["is_git_repo"])
        self.error("NOT_GIT_REPO", "--release", root=plain)

    def test_environment_failure_dominates_repo_failure(self):
        self.put("private-terms.json", "{}")
        report = self.error("INVALID_PRIVATE_TERMS", "--private-terms", self.base / "absent",
                            expected=1)
        self.assertIn("PRIVATE_FILE", codes(report))

    def test_dirty_and_both_whitespace_checks(self):
        self.commit()
        self.put("new", "text")
        report = self.invoke(0)
        self.assertIn("DIRTY_WORKING_TREE", codes(report, "warnings"))
        self.assertEqual(report["git"]["dirty_files"], [{"status": "??", "path": "new"}])
        self.error("DIRTY_WORKING_TREE", "--release")
        self.put("SKILL.md", skill() + "trailing \n")
        self.git("add", "SKILL.md")
        self.put("SKILL.md", skill() + "different \n")
        self.env.update(GIT_EXTERNAL_DIFF="missing-diff", GIT_ATTR_SOURCE="invalid-tree")
        report = self.error("WHITESPACE_ERROR")
        for key in ("diff_check", "cached_check"):
            self.assertEqual(report["git"][key], "fail")

    def test_raw_utf8_json(self):
        self.put("中文.txt", "文本")
        self.commit()
        self.env.update(PYTHONUTF8="0", PYTHONIOENCODING="ascii")
        report = self.invoke(0, "--release")
        self.assertIn("中文.txt".encode(), self.output)
        self.assertIn("中文.txt", report["packages"]["sample"]["file_hashes"])

    @unittest.skipUnless(WINDOWS, "Windows console")
    def test_windows_legacy_code_page(self):
        self.put("中文.txt", "文本")
        self.commit()
        self.env["PYTHONUTF8"] = "0"
        # Use a private console so changing its code page cannot affect the runner.
        program = (
            "import ctypes, runpy, sys\n"
            "kernel = ctypes.windll.kernel32\n"
            "assert kernel.SetConsoleOutputCP(437) and kernel.GetConsoleOutputCP() == 437\n"
            "sys.argv = sys.argv[1:]\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8=0", "-c", program, SCRIPT,
             "--json", "--release", "--skip-github", "--no-private-terms"],
            cwd=self.repo, env=self.env, capture_output=True, timeout=60,
            creationflags=subprocess.CREATE_NEW_CONSOLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("中文.txt".encode(), result.stdout)
        self.assertTrue(json.loads(result.stdout.decode("utf-8"))["ok"])


class Snapshot(Sandbox):
    def counted(self, release):
        # Observe real process creation including cat-file, without shell wrappers
        # that could reinterpret Git's regex arguments on Windows.
        flags = ["--skip-github", "--no-private-terms", "--json", str(self.repo)]
        if release:
            flags.append("--release")
        audit = validator.Audit(release)
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(subprocess, "Popen", wraps=subprocess.Popen) as launches, \
                mock.patch.object(audit, "load_repo_config", wraps=audit.load_repo_config) as load:
            audit.run(validator.arguments(flags))
        self.assertTrue(audit.report["ok"], audit.report)
        expected = ["rev-parse", "config", "status", "ls-files"]
        if release:
            expected.extend(["ls-tree", "cat-file"])
        expected.append("status")
        self.assertEqual(launches.call_count, len(expected))
        commands = [call.args[0] for call in launches.call_args_list]
        for command, subcommand in zip(commands, expected):
            # Git options precede the subcommand, including -c key=value pairs.
            actual = next(arg for arg in command[1:] if not arg.startswith("-") and "=" not in arg)
            self.assertEqual(actual, subcommand)
            self.assertTrue(os.path.samefile(command[0], GIT))
            self.assertIn("--no-optional-locks", command)
            self.assertNotIn("hash-object", command)
        if release and (self.repo / CONFIG).exists():
            load.assert_called_once_with(self.git("show", "HEAD:" + CONFIG) + b"\n")
        return audit.report

    def check_drift(self, path, code):
        self.commit()
        audit = validator.Audit(True)
        args = validator.arguments(["--release", "--skip-github", "--no-private-terms", str(self.repo)])

        inspect_files = audit.inspect_files

        def inspect_then_change():
            inspect_files()
            self.put(path, "changed after inventory")

        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(audit, "inspect_files", inspect_then_change):
            with self.assertRaises(validator.Stop):
                audit.run(args)
        self.assertEqual(audit.report["exit_code"], 1)
        self.assertEqual(codes(audit.report), [code])

    def test_git_drift(self):
        self.check_drift("new-untracked", "GIT_DRIFT")

    def test_file_drift(self):
        self.check_drift("SKILL.md", "FILE_DRIFT")

    def test_clean_budget_and_fingerprints(self):
        files = {"SKILL.md": self.entry.read_bytes(), "子/文": b"data", "a": b"\0blob"}
        for name, data in files.items():
            self.put(name, data)
        self.commit()
        precheck = self.counted(False)["packages"]["sample"]
        self.assertEqual(precheck["commit_tree"]["status"], "not_run")
        self.assertIsNone(precheck["commit_tree_package_sha"])
        self.assertEqual(precheck["package_sha"], fingerprint(files))
        self.counted(True)
        report = self.invoke(0, "--release")
        package = report["packages"]["sample"]
        self.assertEqual(package["commit_tree"]["status"], "match")
        self.assertEqual(package["package_sha"], fingerprint(files))
        self.assertEqual(package["commit_tree_package_sha"], fingerprint(files))
        self.assertEqual(package["file_hashes"], {
            name: hashlib.sha256(data).hexdigest() for name, data in files.items()
        })

    def test_crlf_budget_and_config_source(self):
        self.git("config", "core.autocrlf", "true")
        self.git("config", "core.safecrlf", "false")
        self.put(".gitattributes", "* text eol=lf\n*.txt text eol=crlf\n" + CONFIG + " text eol=crlf\n")
        config = self.config(packages=[dict(name="sample", path=".")])
        paths = [self.put(str(i) + ".txt", "first\nsecond\n") for i in range(30)] + [config]
        self.commit()
        blobs = {path.name: path.read_bytes() for path in self.repo.iterdir() if path.is_file()}
        for path in paths:
            path.unlink()
        self.git("checkout-index", "-a", "-f", "-u")
        for path in paths:
            self.assertEqual(path.read_bytes(), blobs[path.name].replace(b"\n", b"\r\n"))
        self.counted(True)
        report = self.invoke(0, "--release")
        self.assertTrue(report["config"]["repo_config_loaded"])
        self.assertFalse(report["git"]["dirty"])
        package = report["packages"]["sample"]
        tree = package["commit_tree"]
        self.assertEqual(tree["status"], "match")
        self.assertEqual(tree["counts"]["eol_normalized"], 31)
        self.assertEqual(set(tree["eol_normalized"]), {path.name for path in paths})
        self.assertEqual(codes(report, "warnings"), ["CHECKOUT_EOL_NORMALIZED"] * 31)
        self.assertEqual(package["commit_tree_package_sha"], fingerprint(blobs))
        disk = {name: (self.repo / name).read_bytes() for name in blobs}
        self.assertEqual(package["package_sha"], fingerprint(disk))
        self.assertNotEqual(package["package_sha"], package["commit_tree_package_sha"])
        for path in (paths[0], config):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                write(path, original.replace(b"1", b"2", 1) if path == config else b"F" + original[1:])
                report = self.error("COMMIT_TREE_MISMATCH", "--release")
                tree = report["packages"]["sample"]["commit_tree"]
                self.assertEqual(tree["status"], "mismatch")
                self.assertEqual(tree["counts"]["mismatched"], 1)
                self.assertEqual(tree["mismatched"], [path.name])
                self.assertEqual(report["config"]["repo_config_loaded"], path != config)
                write(path, original)
        config.unlink()
        report = self.error("COMMIT_TREE_MISMATCH", "--release")
        self.assertEqual(report["packages"]["sample"]["commit_tree"]["missing"], [CONFIG])

    def test_missing_and_new_package(self):
        self.entry.unlink()
        old = self.put("skills/old/SKILL.md", skill("old", "1"))
        self.commit()
        old.unlink()
        self.put("skills/new/SKILL.md", skill("new", "1"))
        packages = self.error("COMMIT_TREE_MISMATCH", "--release")["packages"]
        self.assertEqual(packages["old"]["commit_tree_package_sha"],
                         fingerprint({"SKILL.md": skill("old", "1").encode()}))
        self.assertEqual(packages["old"]["commit_tree"]["missing"], ["SKILL.md"])
        self.assertIsNone(packages["new"]["commit_tree_package_sha"])
        self.assertEqual(packages["new"]["commit_tree"]["extra"], ["SKILL.md"])

    @unittest.skipUnless(os.name == "posix", "POSIX executable bit")
    def test_worktree_mode_checks(self):
        self.git("config", "core.filemode", "true")
        self.entry.chmod(0o644)
        self.commit()
        self.entry.chmod(0o755)
        report = self.error("COMMIT_TREE_MISMATCH", "--release")
        package = report["packages"]["sample"]
        self.assertEqual(package["commit_tree"]["mode_changed"], ["SKILL.md"])
        self.assertEqual(package["package_sha"], package["commit_tree_package_sha"])
        self.git("config", "core.filemode", "false")
        self.invoke(0, "--release")
        self.git("config", "core.filemode", "true")
        self.commit()
        self.entry.chmod(0o644)
        report = self.error("COMMIT_TREE_MISMATCH", "--release")
        self.assertEqual(report["packages"]["sample"]["commit_tree"]["mode_changed"], ["SKILL.md"])

    def test_index_mode_always_checked(self):
        self.commit()
        self.git("config", "core.filemode", "false")
        self.git("update-index", "--chmod=+x", "SKILL.md")
        report = self.error("COMMIT_TREE_MISMATCH", "--release")
        self.assertEqual(report["packages"]["sample"]["commit_tree"]["mode_changed"], ["SKILL.md"])


class Isolation(Sandbox):
    def test_executable_search(self):
        name = "git.exe" if WINDOWS else "git"
        fake = self.put("bin/" + name, "fake")
        fake.chmod(0o755)
        self.put(name, "fake").chmod(0o755)
        unsafe = os.pathsep.join(["", ".", "bin", str(fake.parent), str(self.repo)])
        self.env["PATH"] = unsafe
        self.error("GIT_UNAVAILABLE", expected=1)
        with mock.patch.dict(os.environ, PATH=unsafe + os.pathsep + str(Path(GIT).parent)):
            resolved = validator.resolve_safe_executable("git", self.repo)
            self.assertTrue(os.path.samefile(resolved, GIT))

    def test_windows_executable_directory_precedence(self):
        first = self.base / "first"
        second = self.base / "second"
        command = write(first / "gh.cmd", "fake")
        command.chmod(0o755)
        write(second / "gh.exe", "fake").chmod(0o755)
        search = os.pathsep.join([str(first), str(second)])
        platform = SimpleNamespace(name="nt", environ={"PATH": search}, pathsep=os.pathsep,
                                   access=os.access, X_OK=os.X_OK)
        with mock.patch.object(validator, "os", platform):
            self.assertEqual(validator.resolve_safe_executable("gh", self.repo), str(command))
            executable = write(first / "gh.exe", "fake")
            executable.chmod(0o755)
            self.assertEqual(validator.resolve_safe_executable("gh", self.repo), str(executable))

    def test_executable_link_back_into_repository(self):
        name = "git.exe" if WINDOWS else "git"
        fake = self.put("bin/" + name, "fake")
        fake.chmod(0o755)
        self.symlink(self.base / name, fake)
        self.env["PATH"] = str(self.base)
        self.error("GIT_UNAVAILABLE", expected=1)

    def test_git_environment_is_filtered(self):
        self.commit()
        self.env.update(GIT_EXTERNAL_DIFF="bad", GIT_ATTR_SOURCE="missing",
                        GIT_DIR=str(self.base / "absent"), GIT_WORK_TREE=str(self.base))
        self.invoke(0, "--release")
        with mock.patch.dict(os.environ, self.env, clear=True):
            env = validator.Audit(False).env
        for key in ("GIT_EXTERNAL_DIFF", "GIT_ATTR_SOURCE", "GIT_DIR", "GIT_WORK_TREE"):
            self.assertNotIn(key, env)
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")

    def test_external_drivers_in_all_attribute_sources(self):
        self.commit()
        external = self.base / "attributes"
        self.git("config", "core.attributesfile", external.as_posix())
        for driver, setting in (("filter", "clean"), ("diff", "textconv")):
            self.git("config", driver + ".demo." + setting, "unavailable-command")
            for source in (self.repo / ".gitattributes", self.repo / ".git/info/attributes", external):
                write(source, "*.md " + driver + "=demo\n")
                for flags in ([], ["--release"]):
                    with self.subTest(source=source, driver=driver, flags=flags):
                        report = self.error("EXTERNAL_DRIVER", *flags, expected=1)
                        self.assertIsNone(report["git"]["head_sha"])
                source.unlink()

    def test_default_global_attributes(self):
        self.commit()
        self.git("config", "diff.demo.textconv", "unavailable-command")
        for folder in (self.base / "xdg", self.base / ".config"):
            if folder.name == "xdg":
                self.env["XDG_CONFIG_HOME"] = str(folder)
            else:
                del self.env["XDG_CONFIG_HOME"]
            source = write(folder / "git/attributes", "*.md diff=demo\n")
            for flags in ([], ["--release"]):
                with self.subTest(folder=folder, flags=flags):
                    self.error("EXTERNAL_DRIVER", *flags, expected=1)
            source.unlink()

    def test_attributes_missing_on_disk_still_in_index(self):
        self.put("sub/guide.md", "guide")
        for name in (".gitattributes", "sub/.gitattributes"):
            path = self.put(name, "# No driver in the committed tree\n")
            self.commit()
            write(path, "*.md filter=demo\n")
            self.git("add", name)
            path.unlink()
            self.git("config", "filter.demo.clean", "unavailable-command")
            for flags in ([], ["--release"]):
                with self.subTest(name=name, flags=flags):
                    self.error("EXTERNAL_DRIVER", *flags, expected=1)
            self.git("config", "--unset", "filter.demo.clean")

    def test_unsupported_git_option(self):
        if WINDOWS:
            write(self.base / "git.cmd", "@echo off\r\necho unknown option private-detail 1>&2\r\n"
                  "exit /b 129\r\n")
        else:
            write(self.base / "git", "#!/bin/sh\necho 'unknown option private-detail' >&2\n"
                  "exit 129\n").chmod(0o755)
        self.env["PATH"] = str(self.base)
        for flags in ([], ["--release"]):
            with self.subTest(flags=flags):
                report = self.error("GIT_UNAVAILABLE", *flags, expected=1)
                self.assertIn("Requires Git 2.18+", report["errors"][0]["message"])
                self.assertNotIn(b"private-detail", self.output)
                self.assertNotIn(b"unknown option", self.output)

    def test_committed_attributes_only(self):
        attributes = self.put(".gitattributes", "*.md filter=demo diff=demo\n")
        self.commit()
        attributes.unlink()
        self.git("add", "-u")
        for key in ("filter.demo.process", "diff.demo.command"):
            with self.subTest(key=key):
                self.git("config", key, "unavailable-command")
                self.error("EXTERNAL_DRIVER", "--release", expected=1)
                self.git("config", "--unset", key)

    def test_builtin_diff_and_inactive_filter(self):
        self.put(".gitattributes", "*.md diff=markdown\n")
        self.git("config", "filter.lfs.clean", "unavailable-command")
        self.commit()
        self.invoke(0)
        self.invoke(0, "--release")

    @unittest.skipUnless(os.name == "posix" and os.geteuid() != 0, "POSIX non-root")
    def test_unreadable_directory(self):
        folder = self.put("closed/data", "test").parent
        try:
            folder.chmod(0)
            self.error("VERIFICATION_FAILED", expected=1)
        finally:
            folder.chmod(0o700)


class Configuration(Sandbox):
    def test_public_schema(self):
        for key in ("literals", "patterns", "blocked_terms", "privatePatterns",
                    "contaminationPatterns", "denyPatterns", "secretPatterns", "githubRepo", "other"):
            with self.subTest(key=key):
                self.config(**{key: []})
                self.error("INVALID_REPO_CONFIG")
        for data in ('{"schemaVersion":1,"schemaVersion":1}', '{"schemaVersion":true}',
                     '{"schemaVersion":1,"ignorePaths":false}', "{}", "{"):
            with self.subTest(data=data):
                self.put(CONFIG, data)
                self.error("INVALID_REPO_CONFIG")

    def test_ignore_only_untracked_git_ignored_files(self):
        self.put(".gitignore", "build/\n")
        self.config(ignorePaths=["build", "visible"])
        self.commit()
        self.put("build/cache", TOKEN)
        package = self.invoke(0, "--release")["packages"]["sample"]
        self.assertNotIn("build/cache", package["file_hashes"])
        visible = self.put("visible", TOKEN)
        self.error("SENSITIVE_MATCH")
        visible.unlink()
        self.commit()
        report = self.error("SENSITIVE_MATCH", "--release")
        self.assertIn("build/cache", report["packages"]["sample"]["file_hashes"])

    def test_ignored_cache_entries(self):
        self.config(ignorePaths=["cache", "build"])
        self.put(".gitignore", ".venv/\nnode_modules/\ncache/\nbuild/\n")
        self.commit()
        if not WINDOWS:
            self.put("cache/bad?name", "cache")
        if hasattr(os, "mkfifo"):
            (self.repo / "build").mkdir()
            os.mkfifo(self.repo / "build/pipe")
        for name in (".venv/bin/python", "node_modules/.bin/cli", "cache/link", "build/link"):
            with self.subTest(link=name):
                link = self.repo / name
                link.parent.mkdir(parents=True, exist_ok=True)
                self.symlink(link, self.entry)
        for flags in ([], ["--release"]):
            report = self.invoke(0, *flags)
            self.assertEqual(set(report["packages"]["sample"]["file_hashes"]),
                             {CONFIG, ".gitignore", "SKILL.md"})

    def test_cache_tracking_and_dirty_tree(self):
        self.commit()
        self.put(".venv/cache", "cache")
        self.assertIn("DIRTY_WORKING_TREE", codes(self.invoke(0), "warnings"))
        self.error("DIRTY_WORKING_TREE", "--release")
        self.put(".gitignore", ".venv/\n")
        self.commit()
        for flags in ([], ["--release"]):
            self.error("IGNORED_FILE_TRACKED_IN_GIT", *flags)

    def test_ignored_private_hardlink(self):
        self.put(".gitignore", ".venv/\n")
        self.commit()
        source = self.terms()
        (self.repo / ".venv").mkdir()
        os.link(source, self.repo / ".venv/local")
        for flags in ([], ["--release"]):
            self.error("PRIVATE_TERMS_IN_REPO", *flags, "--private-terms", source)
            self.error("PRIVATE_FILE", *flags)

    def test_links_to_ignored_directories(self):
        self.config(ignorePaths=["ignored"])
        self.put(".gitignore", "__pycache__/\n.venv/\nignored/\n")
        self.put("README.md", "[cache](__pycache__)\n[a](.venv)\n[b](ignored)\n")
        self.commit()
        for folder in ("__pycache__", ".venv", "ignored"):
            self.put(folder + "/file", "cache")
        report = self.error("BROKEN_LINK")
        self.assertEqual([(r["code"], r["line"]) for r in report["errors"]],
                         [("BROKEN_LINK", n) for n in (1, 2, 3)])

    def test_tracked_child_keeps_ignored_parent_linkable(self):
        self.config(ignorePaths=["build"])
        self.put("build/keep.md", "guide")
        self.put("README.md", "[dir](build)")
        for pattern in ("build/\n", ""):
            self.put(".gitignore", pattern)
            self.commit()
            for flags in ([], ["--release"]):
                with self.subTest(pattern=pattern, flags=flags):
                    report = self.invoke(0, *flags)
                    self.assertIn("build/keep.md", report["packages"]["sample"]["file_hashes"])

    def test_private_sources(self):
        def source(expected, *args):
            config = self.invoke(0, *args, private=True)["config"]
            self.assertEqual(config["private_terms_source"], expected)
            self.assertEqual(config["private_terms_loaded"], expected not in ("absent", "disabled"))

        source("absent")
        default = self.base / "skill-publisher/private-terms.json"
        write(default, self.terms().read_bytes())
        source("default")
        write(default, "{")
        self.error("INVALID_PRIVATE_TERMS", private=True, expected=1)
        self.env[TERMS_ENV] = str(self.terms())
        source("env")
        self.env[TERMS_ENV] = str(self.base / "missing")
        source("cli", "--private-terms", self.terms())
        source("disabled", "--no-private-terms")

    def test_invalid_private_file(self):
        path = self.base / "unpublished-location"
        for content in (None, "{", '{"schemaVersion":1}', '{"schemaVersion":1,"kind":"wrong"}',
                        self.terms(patterns=["["]).read_bytes(),
                        self.terms(unknown=True).read_bytes(),
                        self.terms(schemaVersion=True).read_bytes(),
                        self.terms().read_bytes().replace(b"{", b'{"schemaVersion":1,')):
            with self.subTest(content=content):
                if content is not None:
                    write(path, content)
                self.error("INVALID_PRIVATE_TERMS", "--private-terms", path, expected=1)
                self.assertNotIn(path.name.encode(), self.output)

    def test_private_file_roots(self):
        self.commit()
        other = self.base / "linked"
        self.git("worktree", "add", "-q", "--detach", other)
        for root in (self.repo, self.repo / ".git", other):
            with self.subTest(root=root):
                path = write(root / "local", self.terms().read_bytes())
                self.error("PRIVATE_TERMS_IN_REPO", "--private-terms", path)
                path.unlink()

    def test_relative_private_terms_from_repository(self):
        self.commit()
        self.terms().rename(self.base / "private-terms.json")
        relative = "../private-terms.json"
        self.env[TERMS_ENV] = relative
        for flags in ([], ["--release"]):
            for source, args in (("cli", ["--private-terms", relative]), ("env", [])):
                with self.subTest(flags=flags, source=source):
                    config = self.invoke(0, *flags, *args, private=True)["config"]
                    self.assertTrue(config["private_terms_loaded"])
                    self.assertEqual(config["private_terms_source"], source)
        (self.repo / "subdir").mkdir()
        for path in (".", "subdir/../../private-terms.json"):
            for flags in ([], ["--release"]):
                self.error("PRIVATE_TERMS_IN_REPO", *flags, "--private-terms", path)

    def test_relative_private_symlinks(self):
        source = self.terms()
        self.put("file.json", source.read_bytes())
        self.commit()
        self.symlink(self.repo / "symlink-out", source)
        (self.base / "outside").mkdir()
        self.symlink(self.base / "outside/link-into-repo", self.repo)
        for path in ("./symlink-out", "../outside/link-into-repo/file.json"):
            for flags in ([], ["--release"]):
                self.error("PRIVATE_TERMS_IN_REPO", *flags, "--private-terms", path)

    def test_private_terms_case_aliases(self):
        alias = self.base / "SAMPLE"
        if not alias.exists() or not alias.samefile(self.repo):
            self.skipTest("Requires a case-insensitive volume")
        self.commit()
        extra = self.base / "extra"
        self.git("worktree", "add", "-q", "--detach", extra)
        data = self.terms().read_bytes()
        write(self.repo / ".git/terms.json", data)
        write(extra / "local.json", data)
        for path in ("../SAMPLE/.git/terms.json", "../EXTRA/local.json"):
            self.env[TERMS_ENV] = path
            for flags in ([], ["--release"]):
                for args in ([], ["--private-terms", path]):
                    with self.subTest(path=path, flags=flags, args=args):
                        report = self.error("PRIVATE_TERMS_IN_REPO", *flags, *args, private=True)
                        self.assertFalse(report["config"]["private_terms_loaded"])

    def test_private_symlink(self):
        target = self.put("inside", self.terms().read_bytes())
        link = self.base / "link"
        self.symlink(link, target)
        self.error("PRIVATE_TERMS_IN_REPO", "--private-terms", link)

    def test_private_hardlinks(self):
        source = self.terms()
        os.link(source, self.base / "backup")
        self.invoke(0, "--private-terms", source)
        os.link(source, self.repo / "copy")
        self.error("PRIVATE_TERMS_IN_REPO", "--private-terms", source)

    def test_unrelated_dotfiles_repository(self):
        dotfiles = self.base / "dotfiles"
        self.git("init", "-q", dotfiles)
        path = write(dotfiles / "local", self.terms().read_bytes())
        self.commit()
        report = self.invoke(0, "--private-terms", path)
        self.assertEqual(codes(report, "warnings"), ["PRIVATE_TERMS_IN_GIT"])

    def test_private_markers_even_under_ignore(self):
        self.config(ignorePaths=["build"])
        self.put(".gitignore", "build/\n")
        self.put("business.json", '{"literals":[],"patterns":[],"nested":{"kind":"' + KIND + '"}}')
        self.commit()
        self.invoke(0, "--release")
        for name, content in [
            ("private-terms.json", "{}"), (".skill-publisher-private.json", "{}"),
            ("local", json.dumps({"kind": KIND})),
            ("masked.json", '{"kind":"' + KIND + '","kind":"other"}'),
        ]:
            with self.subTest(name=name):
                path = self.put("build/" + name, content)
                for flags in ([], ["--release"]):
                    self.error("PRIVATE_FILE", *flags)
                path.unlink()

    def test_large_ignored_extensionless_files(self):
        self.config(ignorePaths=["build"])
        self.put(".gitignore", "build/\n")
        self.commit()
        marker = '{"kind":"' + KIND + '"}'
        duplicate = '{"kind":"' + KIND + '","kind":"other"}'
        padded = " " * validator.CHUNK + duplicate
        business = b'{"literals":[],"patterns":[]}'
        for name, data, private in [
            ("limit-plus-one", marker.encode().ljust(LARGE), True),
            ("utf8-bom", padded.encode("utf-8-sig").ljust(LARGE), True),
            ("utf16-le", codecs.BOM_UTF16_LE + (padded + " " * (LARGE // 2)).encode("utf-16-le"), True),
            ("utf16-be", codecs.BOM_UTF16_BE + (padded + " " * (LARGE // 2)).encode("utf-16-be"), True),
            ("binary", b"\0" * LARGE, False),
            ("business", business.ljust(LARGE), False),
        ]:
            path = self.put("build/local", data)
            if name == "binary":
                with path.open("rb") as stream:
                    self.assertFalse(validator.starts_json_object(stream))
                    self.assertEqual(stream.tell(), validator.CHUNK)
            for flags in ([], ["--release"]):
                with self.subTest(name=name, flags=flags):
                    if private:
                        self.error("PRIVATE_FILE", *flags)
                    else:
                        self.invoke(0, *flags)

    def test_large_bom_private_files_on_disk_and_in_commit(self):
        self.config(ignorePaths=["build"])
        self.put(".gitignore", "build/\n")
        padding = " \t" * validator.CHUNK
        contents = padding + json.dumps({"kind": KIND, "data": "x" * LARGE})
        files = {
            "local": codecs.BOM_UTF8 + contents.encode(),
            "little.bak": codecs.BOM_UTF16_LE + contents.encode("utf-16-le"),
            "big": codecs.BOM_UTF16_BE + contents.encode("utf-16-be"),
        }
        for name, data in files.items():
            self.put(name, data)
        self.commit()

        def check_private(names, *flags):
            report = self.error("PRIVATE_FILE", *flags)
            self.assertEqual({r["file"] for r in report["errors"] if r["code"] == "PRIVATE_FILE"},
                             set(names))

        for flags in ([], ["--release"]):
            check_private(files, *flags)
        for name in files:
            (self.repo / name).unlink()
        self.git("add", "-u")
        # Only release reads the committed tree after the working copies disappear.
        check_private(files, "--release")
        self.commit()
        for name, data in files.items():
            self.put("build/" + name, data)
        self.put("business", padding + json.dumps({"patterns": [], "data": "x" * LARGE}))
        self.put("nested.bak", padding + json.dumps({"nested": {"kind": KIND}, "data": "x" * LARGE}))
        self.git("add", "business", "nested.bak")
        self.git("commit", "-qm", "business data")
        for flags in ([], ["--release"]):
            check_private(["build/" + name for name in files], *flags)
        shutil.rmtree(self.repo / "build")
        for flags in ([], ["--release"]):
            self.invoke(0, *flags)

    def test_public_exceptions(self):
        path = self.put("example", EXAMPLE)
        entry = dict(file="example", match=EXAMPLE, reason="documentation")
        self.config(allowedMatches=[entry])
        self.commit()
        self.assertEqual(self.invoke(0, "--release")["warnings"], [])
        write(path, "removed")
        report = self.error("SENSITIVE_MATCH")
        self.assertIn("STALE_ALLOWED_MATCH", codes(report, "warnings"))
        self.config(allowedMatches=[dict(entry, match="unused")])
        self.assertIn("STALE_ALLOWED_MATCH", codes(self.invoke(0), "warnings"))
        raw = json.dumps({"schemaVersion": 1, "allowedMatches": [entry]})
        self.put(CONFIG, raw.replace("/", r"\u002f"))
        self.error("SENSITIVE_MATCH")

    def test_public_exceptions_cannot_cover_credentials_or_private_terms(self):
        terms = self.terms(literals=["unlisted"], patterns=["internal[0-9]"])
        for value in (TOKEN, KEY, "unlisted", "internal3"):
            with self.subTest(value=value):
                self.put("example", value)
                self.config(allowedMatches=[dict(file="example", match=value, reason="example")])
                report = self.error("INVALID_REPO_CONFIG", "--private-terms", terms)
                self.assertIn("SENSITIVE_MATCH", codes(report))

    def test_private_casefold_patterns_and_repo_scope(self):
        self.git("remote", "add", "origin", "git@github.com:owner/sample.git")
        self.put("note", "ß\nStraße\ncode-17\n")
        self.commit()
        fields = dict(literals=["STRASSE"], patterns=[r"code-\d+"])
        report = self.error("SENSITIVE_MATCH", "--release", "--private-terms", self.terms(**fields))
        self.assertEqual(report["config"]["private_pattern_count"], 2)
        self.assertEqual([(row["rule"], row["line"]) for row in report["errors"]],
                         [("PRIVATE_LITERAL", 2), ("PRIVATE_PATTERN", 3)])
        entries = [dict(file="note", match=value, repo="owner/sample") for value in ("Straße", "code-17")]
        terms = self.terms(**fields, allowedMatches=entries)
        self.invoke(0, "--release", "--private-terms", terms)
        self.git("remote", "set-url", "origin", "https://github.com/fork/sample")
        self.error("SENSITIVE_MATCH", "--release", "--private-terms", terms)


class PortablePaths(Sandbox):
    def test_reparse_tags(self):
        for tag, expected in ((0xA000000C, True), (0xA0000003, True), (0x9000001A, False)):
            info = SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=tag,
                                   st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            self.assertEqual(validator.linked(info), expected)

    @unittest.skipUnless(WINDOWS, "NTFS junction")
    def test_junction(self):
        target = self.base / "outside"
        target.mkdir()
        link = self.repo / "junction"
        subprocess.check_call(["cmd.exe", "/d", "/c", "mklink", "/J", link, target])
        try:
            self.error("SYMLINK")
        finally:
            link.rmdir()

    def test_file_and_root_document_symlinks(self):
        self.symlink(self.repo / "alias", self.entry)
        self.error("SYMLINK")
        (self.repo / "alias").unlink()
        self.entry.unlink()
        for name in ("one", "two"):
            self.put("skills/" + name + "/SKILL.md", skill(name, "1"))
        self.symlink(self.repo / "README.md", self.repo / "skills/one/SKILL.md")
        report = self.error("SYMLINK")
        self.assertEqual(report["errors"][0]["file"], "README.md")

    def test_invalid_components(self):
        for bad in ["CON", "NUL.txt", "COM1", "trailing.", "space ", "\udcff", "a\\b",
                    "a\x00b", "a\x1fb", "a\x7fb", *list('<>:"|?*')]:
            with self.subTest(bad=bad):
                self.assertFalse(validator.valid_path("dir/" + bad))
        self.assertTrue(validator.valid_path("dir/CONTEXT.md"))

    def test_case_and_normalization_collisions(self):
        self.commit()
        oid = self.git("rev-parse", "HEAD:SKILL.md").decode()
        self.git("config", "core.ignorecase", "false")
        self.git("config", "core.precomposeunicode", "false")
        for name in ("Note", "note", "é", "e\u0301"):
            self.git("update-index", "--add", "--cacheinfo", "100644", oid, name)
        report = self.error("PATH_COLLISION")
        self.assertEqual(codes(report).count("PATH_COLLISION"), 2)

    def test_tracked_cache_reported_once_across_index_and_tree(self):
        self.put(".DS_Store", "cache")
        self.commit()
        report = self.error("IGNORED_FILE_TRACKED_IN_GIT", "--release")
        self.assertEqual(codes(report), ["IGNORED_FILE_TRACKED_IN_GIT"])
        self.assertEqual(report["errors"][0]["file"], ".DS_Store")

    def test_tracked_cache(self):
        self.put(".DS_Store", "cache")
        self.put("__pycache__/file.pyc", "cache")
        self.commit()
        report = self.error("IGNORED_FILE_TRACKED_IN_GIT", "--release")
        self.assertEqual({row["file"] for row in report["errors"]}, {".DS_Store", "__pycache__/file.pyc"})

    @unittest.skipUnless(os.name == "posix", "POSIX byte path")
    def test_non_utf8_filename(self):
        try:
            with open(os.fsencode(self.repo) + b"/bad-\xff", "wb") as stream:
                stream.write(b"data")
        except OSError as exc:
            if sys.platform == "darwin" and exc.errno in (errno.EILSEQ, errno.EINVAL):
                self.skipTest("Filesystem rejects non-UTF-8 names")
            raise
        self.error("ILLEGAL_PATH")

    @unittest.skipUnless(os.name == "posix", "POSIX filenames")
    def test_illegal_disk_paths(self):
        for path in ("CON", "NUL", "COM1", "end.", "end ", "a\x01b", "a?b"):
            self.put(path, "data")
        report = self.error("ILLEGAL_PATH")
        self.assertEqual(codes(report).count("ILLEGAL_PATH"), 7)


class Yaml(Sandbox):
    def test_bom_crlf_quotes_and_policy(self):
        text = "---\r\nname: 'sample'\r\ndescription: 'it''s # valid'\r\n---"
        self.put("SKILL.md", codecs.BOM_UTF8 + text.encode())
        self.put("agents/openai.yaml", 'interface:\n  display_name: "say \\"hi\\" # here"\n'
                 "  short_description: 'a # b'\n  default_prompt: Use $sample\n"
                 "policy:\n  allow_implicit_invocation: false # manual only\n")
        self.commit()
        report = self.invoke(0, "--release")
        self.assertEqual(codes(report, "warnings"), ["UTF8_BOM"])
        values, skipped = validator.parse_yaml(
            ["name: 'it''s # valid'", 'description: "say \\"hi\\" # here"'], True)
        self.assertEqual(values, {"name": "it's # valid", "description": 'say "hi" # here'})
        self.assertFalse(skipped)

    def test_blocks_and_extensions(self):
        for marker in ("|", ">"):
            with self.subTest(marker=marker):
                self.put("SKILL.md", "---\nname: sample\ndescription: " + marker +
                         "\n  one\n  two\nextension:\n  - item\n---")
                report = self.invoke(0)
                self.assertIn("YAML_UNVERIFIED", codes(report, "warnings"))

    def test_invalid_required_fields(self):
        for value in ("|\n  ", ">", "example\ndescription: duplicate", "bad: mapping",
                      "'unclosed", "|\n\tbad", "false"):
            with self.subTest(value=value):
                self.put("SKILL.md", "---\nname: sample\ndescription: " + value + "\n---")
                report = self.invoke(2)
                self.assertTrue({"INVALID_YAML", "MISSING_YAML_KEY"}.intersection(codes(report)))
        for header in ("name: sample", "description: Example"):
            self.put("SKILL.md", "---\n" + header + "\n---")
            self.error("MISSING_YAML_KEY")

    def test_interface_requirements_and_prompt(self):
        fields = ["  display_name: Demo", "  short_description: Demo", "  default_prompt: $sample-extra"]
        for missing in fields:
            self.put("agents/openai.yaml", "interface:\n" + "\n".join(f for f in fields if f != missing))
            self.error("MISSING_YAML_KEY")
        self.put("agents/openai.yaml", "interface:\n" + "\n".join(fields))
        self.assertIn("PROMPT_SLUG", codes(self.invoke(0), "warnings"))

    def test_all_package_versions_blank(self):
        self.entry.unlink()
        for name in ("a", "b"):
            self.put("skills/" + name + "/SKILL.md", skill(name, '" "'))
        self.commit()
        for flags in ([], ["--release"]):
            report = self.error("MISSING_VERSION", *flags)
            self.assertEqual(codes(report), ["MISSING_VERSION"] * 2)

    def test_multi_versions(self):
        self.entry.unlink()
        self.put("skills/a/SKILL.md", skill("a", "1.0"))
        self.put("skills/b/SKILL.md", skill("b", "1.0"))
        packages = self.invoke(0)["packages"]
        self.assertEqual({k: v["version"] for k, v in packages.items()}, {"a": "1.0", "b": "1.0"})
        self.put("skills/b/SKILL.md", skill("b", "2.0"))
        self.error("VERSION_MISMATCH")
        self.put("skills/b/SKILL.md", skill("b"))
        self.error("MISSING_VERSION")


class Markdown(Sandbox):
    def test_exact_destination_lines(self):
        self.put("guide.md", "[one](a)\n[two]: b\n[three](\n c)\n[four]:\n d\n"
                 "plain ](missing)\n[more\ntext](e)\n")
        report = self.error("BROKEN_LINK")
        self.assertEqual([(r["file"], r["line"]) for r in report["errors"]],
                         [("guide.md", i) for i in (1, 2, 4, 6, 9)])

    def test_masked_code_and_fence_containers(self):
        tick = chr(96)
        link = "[x](missing)"
        lines = ["    " + link, "\t" + link, "<!--", link, "-->", tick + link + tick]
        expected = []
        for prefix in ("", "> ", "> > "):
            for fence in (tick * 3, "~~~"):
                lines.extend([prefix + fence + "md", prefix + link, prefix + fence, prefix + link])
                expected.append(len(lines))
                if prefix:
                    lines.extend([prefix + fence, prefix + link, link])
                    expected.append(len(lines))
        self.put("README.md", "\n".join(lines))
        report = self.error("BROKEN_LINK")
        self.assertEqual([row["line"] for row in report["errors"]], expected)

    def test_nested_and_continued_links(self):
        link = "[Guide](missing.md)"
        fence = chr(96) * 3
        cases = [
            ("1. Install\n    - " + link, 2),
            ("Paragraph\n    " + link, 2),
            (f"{fence}inline{fence} text\n{link}", 2),
            (f"- Step\n\n  {fence}md\n  > quote\n  {fence}\n\n{link}", 7),
            ("- Step\n\n  > Note\n\n    - " + link, 5),
            (f"- > {fence}md\n  > [example](fake.md)\n  > {fence}\n\n{link}", 5),
        ]
        for content, line in cases:
            with self.subTest(content=content):
                self.put("README.md", content)
                self.commit()
                for flags in ([], ["--release"]):
                    report = self.error("BROKEN_LINK", *flags)
                    self.assertEqual([(r["code"], r["file"], r["line"]) for r in report["errors"]],
                                     [("BROKEN_LINK", "README.md", line)])
                target = self.put("missing.md", "guide")
                self.commit()
                for flags in ([], ["--release"]):
                    self.invoke(0, *flags)
                target.unlink()

    def test_indented_code_after_breaks_and_inside_lists(self):
        code = "[example](fake.md)"
        tick = chr(96)
        blocks = ["    " + code, "- Step\n\n      " + code, "~~~\n" + code + "\n~~~",
                  tick + code + tick]
        for rule in ("***", "- - -", "___", "---"):
            for gap in ("\n", "\n\n"):
                blocks.append(rule + gap + "    " + code)
        self.put("README.md", "\n\n".join(blocks))
        self.commit()
        for flags in ([], ["--release"]):
            self.invoke(0, *flags)

    def test_percent_validation_only_in_local_path(self):
        self.put("README.md", "[here](#100%-ready)\n[web](https://example.com/100%done)\n"
                 "[query](SKILL.md?100%)")
        self.commit()
        for flags in ([], ["--release"]):
            self.invoke(0, *flags)
        self.put("README.md", "[encoded](C%3A/a.md)\n[drive](D:guide.md)\n[bad](bad%gg)")
        self.commit()
        for flags in ([], ["--release"]):
            report = self.error("INVALID_LINK", *flags)
            self.assertEqual([(r["code"], r["line"]) for r in report["errors"]],
                             [("INVALID_LINK", n) for n in (1, 2, 3)])

    def test_encoded_hash_once_and_anchor(self):
        self.put("README.md", "[notes](%23notes.md)\n[here](#anchor)\n[remote](https://example.org)")
        self.commit()
        self.error("BROKEN_LINK", "--release")
        self.put("#notes.md", "notes")
        self.commit()
        self.invoke(0, "--release")
        self.put("README.md", "[once](%2523notes.md)")
        self.error("BROKEN_LINK")
        self.put("%23notes.md", "notes")
        self.invoke(0)

    def test_invalid_links_and_external_path(self):
        targets = ["D:guide.md", "C%3A/a.md", r"\\host\doc", "//host/doc", "%ZZ", "%5C", "%00"]
        self.put("README.md", "\n".join("[x](" + value + ")" for value in targets))
        report = self.error("INVALID_LINK")
        self.assertEqual(codes(report), ["INVALID_LINK"] * len(targets))
        self.put("README.md", "[outside](../away)")
        self.assertIn("EXTERNAL_PATH", codes(self.invoke(0), "warnings"))
        self.put("README.md", "[case](skill.md)")
        self.error("BROKEN_LINK")

    def test_root_docs_and_uncommitted_target(self):
        self.entry.unlink()
        self.put("skills/a/SKILL.md", skill("a"))
        for name in ("README.md", "CHANGELOG.md", "skills/a/guide.md"):
            self.put(name, "[new](new)")
        self.commit()
        self.put("new", "here")
        self.put("skills/a/new", "here")
        self.invoke(0)
        report = self.error("BROKEN_LINK", "--release")
        self.assertEqual({row["file"] for row in report["errors"] if row["code"] == "BROKEN_LINK"},
                         {"README.md", "CHANGELOG.md", "skills/a/guide.md"})

    def test_non_blob_targets_in_index_and_commit(self):
        self.put("README.md", "[link](alias)\n[module](module)\n")
        self.commit()
        for mode, revision, name in (("120000", "HEAD:SKILL.md", "alias"), ("160000", "HEAD", "module")):
            oid = self.git("rev-parse", revision).decode()
            self.git("update-index", "--add", "--cacheinfo", mode, oid, name)
        self.error("UNSUPPORTED_MODE")
        self.git("commit", "-qm", "non-regular targets")
        report = self.error("UNSUPPORTED_MODE", "--release")
        self.assertEqual([row["line"] for row in report["errors"] if row["code"] == "BROKEN_LINK"], [1, 2])
        self.assertEqual(report["packages"]["sample"]["commit_tree"]["unsupported"], ["alias", "module"])


class SensitiveData(Sandbox):
    def test_default_rules(self):
        positives = [
            ("MACOS_HOME", EXAMPLE),
            ("LINUX_HOME", "/ho" + "me/" + "user/"),
            ("PRIVATE_KEY_HEADER", KEY),
            ("PRIVATE_KEY_HEADER", "-" * 5 + "BEGIN PGP PRIVATE KEY BLOCK" + "-" * 5),
            ("TOKEN_GITHUB", "github_pat_" + "a" * 24),
            ("TOKEN_SK", "sk-" + "b" * 20),
        ]
        for prefix in ("AK" + "IA", "AS" + "IA"):
            positives.append(("TOKEN_AWS", prefix + "A" * 16))
        for letter in "pousr":
            positives.append(("TOKEN_GITHUB", "gh" + letter + "_" + "a" * 20))
        for sep in ("\\", "\\\\", "/"):
            positives.append(("WINDOWS_HOME", sep.join(["C:", "users", "alice", ""])))
        self.put("examples", "\n".join(value for _, value in positives))
        self.commit()
        report = self.error("SENSITIVE_MATCH", "--release")
        expected = [(i, name) for i, (name, _) in enumerate(positives, 1)]
        self.assertEqual([(row["line"], row["rule"]) for row in report["errors"]], expected)
        for _, value in positives:
            self.assertNotIn(value, self.output.decode())
        safe = ["/Us" + "ers/<name>/", "/ho" + "me/<name>/", "C:" + "/Us" + "ers/<name>/",
                "-" * 5 + "BEGIN PUBLIC KEY" + "-" * 5, "ghp_" + "a" * 19,
                "sk-" + "a" * 19, "AK" + "IA" + "A" * 15, "ordinary@example.org"]
        self.put("examples", "\n".join(safe))
        self.commit()
        self.assertFalse(self.invoke(0, "--release")["errors"])

    def test_whole_repository_and_committed_content(self):
        self.entry.unlink()
        self.put("skills/one/SKILL.md", skill("one"))
        self.put("outside", TOKEN)
        fence = chr(96) * 3
        self.put("README.md", fence + "\n" + TOKEN + "\n" + fence + "\n<!-- " + TOKEN + " -->")
        self.commit()
        self.put("outside", "clean")
        report = self.error("SENSITIVE_MATCH", "--release")
        matches = [(row["file"], row["line"]) for row in report["errors"] if row["rule"]]
        self.assertEqual(matches, [("README.md", 2), ("README.md", 4), ("outside", 1)])

    def test_utf16_streaming_and_damage(self):
        for encoding, bom in (("utf-16-le", codecs.BOM_UTF16_LE), ("utf-16-be", codecs.BOM_UTF16_BE)):
            for size in (0, LARGE // 2):
                data = bom + ("x" * size + "\n" + TOKEN).encode(encoding)
                surrogate = (0xD800).to_bytes(2, "little" if encoding.endswith("le") else "big")
                for suffix in (b"", b"x", surrogate + b"xx"):
                    with self.subTest(encoding=encoding, size=size, suffix=suffix):
                        self.put("encoded", data + suffix)
                        self.commit()
                        report = self.error("SENSITIVE_MATCH", "--release")
                        self.assertEqual([(row["rule"], row["line"]) for row in report["errors"]],
                                         [("TOKEN_GITHUB", 2)])
                        self.assertEqual("NON_UTF8_TEXT" in codes(report, "warnings"), bool(suffix))

    def test_non_utf8_ascii_fallback(self):
        self.put("latin", b"caf\xe9")
        self.assertIn("NON_UTF8_TEXT", codes(self.invoke(0), "warnings"))
        self.put("latin", b"caf\xe9\n" + TOKEN.encode())
        report = self.error("SENSITIVE_MATCH")
        self.assertIn("NON_UTF8_TEXT", codes(report, "warnings"))

    def test_team_email_and_package_name_are_not_credentials(self):
        self.entry.unlink()
        name = "task-automation-guidelines"
        email = "helpdesk-customer-support-team@example.org"
        self.put("skills/" + name + "/SKILL.md", skill(name, email) + name + "\n" + email)
        self.commit()
        for flags in ([], ["--release"]):
            report = self.invoke(0, *flags)
            self.assertEqual(report["packages"][name]["version"], email)
            self.assertNotIn(b"<redacted", self.output)
            human = self.invoke(0, *flags, human=True)
            self.assertIn(name, human)
            self.assertIn(email, human)
            self.assertNotIn("<redacted", human)

    def test_word_internal_tokens_across_stream_boundaries(self):
        self.put("original", b"x" * (65536 - 8) + TOKEN.encode() + b"\n" + b"x" * LARGE)
        # Long suffixes keep a match alive when the next chunk rescans the overlap.
        data = bytearray()
        for prefix in ("sk-", "ghp_", "AK" + "IA"):
            for distance in (4096, 4097, 8):
                start = ((len(data) // 65536) + 2) * 65536 - distance
                data.extend(b"x" * (start - len(data)))
                data.extend(prefix.encode() + b"A" * 4200 + b"\n")
        self.put("overlap", data.ljust(LARGE, b"x"))
        self.commit()
        for flags in ([], ["--release"]):
            self.invoke(0, *flags)

    def test_token_delimiters_and_split_assignment(self):
        token = "sk-" + "a" * 20
        lines = [prefix + token for prefix in ("", " ", '"', ":", "=")]
        self.put("ordinary", "\n".join(lines))
        self.put("split", ("x" * (65536 - 3) + "=" + token + "\n").ljust(LARGE, "x"))
        self.commit()
        for flags in ([], ["--release"]):
            report = self.error("SENSITIVE_MATCH", *flags)
            expected = [("ordinary", line, "TOKEN_SK") for line in range(1, 6)]
            expected.append(("split", 1, "TOKEN_SK"))
            self.assertEqual([(r["file"], r["line"], r["rule"]) for r in report["errors"]], expected)

    def test_large_boundary_and_incomplete_custom_regex(self):
        data = b"x" * (65536 - 9) + b" " + TOKEN.encode() + b"\n" + b"x" * LARGE
        self.put("large", data)
        self.commit()
        report = self.error("SENSITIVE_MATCH", "--release")
        self.assertEqual([(r["line"], r["rule"]) for r in report["errors"]], [(1, "TOKEN_GITHUB")])
        terms = self.terms(patterns=["begin.*end"])
        report = self.error("INCOMPLETE_SCAN", "--release", "--private-terms", terms, expected=1)
        self.assertIn("SENSITIVE_MATCH", codes(report))


class Github(Sandbox):
    def setUp(self):
        super().setUp()
        self.commit()
        self.git("remote", "add", "origin", "https://github.com/owner/sample.git")
        self.log = self.base / "calls"
        self.env["CALL_LOG"] = str(self.log)
        self.env["GH_RESULT"] = json.dumps({"description": "Example", "repositoryTopics": [
            {"name": "tools"}, {"name": "demo"}]})
        program = (
            "import os, sys, json\n"
            "with open(os.environ['CALL_LOG'], 'a', encoding='utf-8') as log:\n"
            "    print(json.dumps(sys.argv[1:]), file=log)\n"
            "print(os.environ['GH_RESULT'])\n"
            "print('private-diagnostic', file=sys.stderr)\n"
            "sys.exit(int(os.environ.get('STUB_EXIT', '0')))\n"
        )
        write(self.base / "probe.py", program)
        self.env.update(STUB_PYTHON=sys.executable, STUB_SCRIPT=str(self.base / "probe.py"), STUB_EXIT="0")
        if WINDOWS:
            write(self.base / "gh.cmd", '@echo off\r\n"%STUB_PYTHON%" -I -B "%STUB_SCRIPT%" %*\r\n'
                  "exit /b %errorlevel%\r\n")
        else:
            write(self.base / "gh", '#!/bin/sh\nexec "$STUB_PYTHON" -I -B "$STUB_SCRIPT" "$@"\n').chmod(0o755)
        self.env["PATH"] = str(self.base)
        if WINDOWS:
            # Pin Git separately so PATH contains only our gh.cmd. A Git batch
            # wrapper would let cmd.exe reinterpret the config regex.
            launcher = write(self.base / "launch.py", """
import importlib.util
import sys

script, git = sys.argv[1:3]
spec = importlib.util.spec_from_file_location("validator", script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
resolve = module.resolve_safe_executable

def executable(name, root):
    return git if name == "git" else resolve(name, root)

module.resolve_safe_executable = executable
sys.exit(module.main(sys.argv[3:]))
""")
            self.cli = [sys.executable, "-I", "-B", launcher, SCRIPT, GIT]
        else:
            (self.base / "git").symlink_to(GIT)
        with mock.patch.dict(os.environ, self.env, clear=True):
            probe = validator.resolve_safe_executable("gh", self.repo)
            self.assertEqual(Path(probe).parent, self.base)

    def test_metadata_and_override(self):
        report = self.invoke(0, github=True)
        self.assertEqual(report["github"], dict(status="checked", repo="owner/sample",
                                                description="Example", topics=["demo", "tools"]))
        report = self.invoke(0, "--github-repo", "fork/project", github=True)
        self.assertEqual(report["github"]["repo"], "fork/project")
        calls = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(calls, [["repo", "view", "github.com/" + repo, "--json",
                                  "description,repositoryTopics"] for repo in ("owner/sample", "fork/project")])

    def test_skip_and_non_github(self):
        self.assertEqual(self.invoke(0, "--github-repo", "owner/sample")["github"]["status"], "skipped")
        self.git("remote", "set-url", "origin", "https://example.org/owner/sample")
        report = self.invoke(0, github=True)
        self.assertEqual(report["github"]["status"], "skipped")
        self.assertIn("GITHUB_SKIPPED", codes(report, "warnings"))
        self.assertFalse(self.log.exists())

    def test_skip_github_uses_local_origin_for_private_allowlist(self):
        self.put("note", "unpublished")
        self.commit()
        entry = dict(file="note", match="unpublished", repo="owner/sample")
        terms = self.terms(literals=["unpublished"], allowedMatches=[entry])
        for owner, expected in (("owner", 0), ("fork", 2)):
            self.git("remote", "set-url", "origin", f"https://github.com/{owner}/sample.git")
            for flags in ([], ["--release"]):
                with self.subTest(owner=owner, flags=flags):
                    report = self.invoke(expected, *flags, "--skip-github", "--private-terms",
                                         terms, github=True)
                    self.assertEqual(report["github"]["status"], "skipped")
                    self.assertIsNone(report["github"]["repo"])
                    self.assertFalse(self.log.exists())
                    if expected:
                        self.assertEqual(codes(report), ["SENSITIVE_MATCH"])
                        self.assertEqual(report["errors"][0]["file"], "note")

    def test_local_paths_in_metadata_and_diagnostics(self):
        for root, prefix, suffix in [
            ("Volumes", "DEST=", ""), ("srv", "build=", ""), ("mnt", "", ""),
            ("root", "[", "]"), ("C:", "build=", ""), ("D:", "[", "]"),
        ]:
            separator = "\\" if root == "C:" else "/"
            path = separator.join([root, "projects", "internal-guide"])
            if not root.endswith(":"):
                path = "/" + path
            value = prefix + path + suffix
            self.put("SKILL.md", skill(json.dumps(value), json.dumps(value)))
            self.env["GH_RESULT"] = json.dumps({"description": "Install " + value,
                                                "repositoryTopics": [{"name": "tools"}]})
            self.commit()
            for flags in ([], ["--release"]):
                with self.subTest(value=value, flags=flags):
                    report = self.error("NAME_MISMATCH", *flags, github=True)
                    self.assertEqual(codes(report), ["NAME_MISMATCH"])
                    self.assertEqual(report["github"]["status"], "checked")
                    self.assertTrue(report["github"]["description"].startswith("<redacted#"))
                    self.assertTrue(report["packages"]["sample"]["version"].startswith("<redacted#"))
                    self.assertIn("<redacted#", report["errors"][0]["message"])
                    for text in json_strings(report):
                        self.assertNotIn(path, text)
                        self.assertNotIn("internal-guide", text)
                    human = self.invoke(2, *flags, github=True, human=True)
                    self.assertNotIn("internal-guide", human)
                    self.assertIn("<redacted#", human)

    def test_public_urls_and_relative_paths_remain_visible(self):
        for value in ("https://host/" + "srv/projects", "docs/" + "srv/projects"):
            self.put("SKILL.md", skill(version=value))
            self.env["GH_RESULT"] = json.dumps({"description": value, "repositoryTopics": []})
            self.commit()
            for flags in ([], ["--release"]):
                report = self.invoke(0, *flags, github=True)
                self.assertEqual(report["github"]["description"], value)
                self.assertEqual(report["packages"]["sample"]["version"], value)
                self.assertIn(value, self.invoke(0, *flags, github=True, human=True))

    def test_anchored_private_pattern_reuses_alias_in_diagnostics(self):
        terms = self.terms(patterns=["^unpublished$"])
        self.put("SKILL.md", skill("unpublished", "unpublished"))
        self.put("README.md", "[guide](unpublished)")
        self.commit()
        alias = "<redacted#1>"
        for flags in ([], ["--release"]):
            args = [*flags, "--private-terms", terms]
            report = self.invoke(2, *args)
            self.assertNotIn(b"unpublished", self.output)
            self.assertEqual(report["packages"]["sample"]["version"], alias)
            self.assertEqual(codes(report), ["BROKEN_LINK", "NAME_MISMATCH"])
            human = self.invoke(2, *args, human=True)
            self.assertNotIn("unpublished", human)
            self.assertEqual(human.count(alias), 3)
            for row in report["errors"]:
                self.assertIn(alias, row["message"])
                self.assertIn(row["message"], human)

    def test_failed_probe(self):
        self.env["STUB_EXIT"] = "1"
        report = self.invoke(0, github=True)
        self.assertTrue(self.log.exists())
        self.assertEqual(report["github"]["status"], "unavailable")
        self.assertIn("GITHUB_UNAVAILABLE", codes(report, "warnings"))
        self.assertNotIn(b"private-diagnostic", self.output)

    def test_all_output_channels_and_distinct_aliases(self):
        secret = "unpublished"
        terms = self.terms(literals=[secret])
        self.git("checkout", "-qb", secret + "-branch")
        self.put("SKILL.md", skill(secret, secret + "-version") + "[x](" + secret + "-target)")
        self.config(packages=[dict(name=secret, path=".")])
        for suffix in ("-one", "-two"):
            self.put(secret + suffix, TOKEN)
        self.env["GH_RESULT"] = json.dumps({"description": secret, "repositoryTopics": [{"name": TOKEN}]})
        args = ("--private-terms", terms, "--github-repo", "owner/" + secret)
        for human in (False, True):
            report = self.invoke(2, *args, github=True, human=human)
            for value in (secret, TOKEN, "private-diagnostic", str(terms), str(self.repo)):
                self.assertNotIn(value.encode(), self.output)
            if human:
                self.assertIn("<redacted", report)
                continue
            for text in json_strings(report):
                self.assertNotIn(str(terms), text)
                self.assertNotIn(str(self.repo), text)
            self.assertEqual(report["github"]["status"], "checked")
            for field in ("description", "repo"):
                self.assertTrue(report["github"][field].startswith("<redacted"))
            self.assertTrue(report["github"]["topics"][0].startswith("<redacted"))
            self.assertTrue(report["git"]["branch"].startswith("<redacted"))
            name, package = next(iter(report["packages"].items()))
            self.assertTrue(name.startswith("<redacted"))
            self.assertTrue(package["version"].startswith("<redacted"))
            aliases = {path for path in package["file_hashes"] if path.startswith("<redacted-path")}
            self.assertEqual(len(aliases), 2)
            self.assertTrue(aliases <= {item["path"] for item in report["git"]["dirty_files"]})
            broken = next(row for row in report["errors"] if row["code"] == "BROKEN_LINK")
            self.assertTrue(broken["message"].startswith("<redacted"))


if __name__ == "__main__":
    unittest.main()
