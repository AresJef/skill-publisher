#!/usr/bin/env python3
"""Read-only validation of a skill repository and its optional HEAD snapshot."""
from __future__ import annotations

import argparse
import codecs
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import stat
import subprocess
import sys
import unicodedata
import warnings
from urllib.parse import unquote

CONFIG = ".skill-publisher.json"
KIND = "skill-publisher-private-v1"
LIMIT = 2 * 1024 * 1024
CHUNK = 65536
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
REPO = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]*/[a-zA-Z0-9_][a-zA-Z0-9_.-]*")
MODES = {"100644", "100755"}
DIFFS = ("extra", "missing", "mismatched", "mode_changed", "unsupported", "eol_normalized")
GIT_FLAGS = ["--no-optional-locks", "--no-replace-objects", "--literal-pathspecs",
             "-c", "core.fsmonitor=false", "-c", "core.hooksPath=",
             "-c", "diff.external=", "-c", "core.quotepath=false"]
CONFIG_KEYS = r"^(remote\.origin\.url|core\.filemode|core\.attributesfile|(filter|diff)\..*\.(clean|smudge|process|command|textconv))$"
STATUS = ["status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all",
          "--no-renames", "--ignore-submodules=all"]
RULES = {
    "MACOS_HOME": r"/Users" r"/[^/<>\s\\]+/",
    "LINUX_HOME": r"/home" r"/[^/<>\s\\]+/",
    "WINDOWS_HOME": r"(?i)[a-z]:[\\/]{1,2}Users[\\/]{1,2}[^<>\\/\r\n]+[\\/]{1,2}",
    "PRIVATE_KEY_HEADER": r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----",
    "TOKEN_GITHUB": r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})",
    "TOKEN_SK": r"(?<![A-Za-z0-9_])sk-[A-Za-z0-9_-]{20,}",
    "TOKEN_AWS": r"(?<![A-Za-z0-9_])(?:AKIA|ASIA)[A-Z0-9]{16}",
}
DEFAULTS = [(name, re.compile(pattern)) for name, pattern in RULES.items()]
CREDENTIALS = set(RULES) - {"MACOS_HOME", "LINUX_HOME", "WINDOWS_HOME"}


class Stop(Exception):
    """A failure already recorded in the report."""


class CliArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("Invalid arguments")


def arguments(argv):
    parser = CliArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("repo_dir", nargs="?", default=".")
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--skip-github", action="store_true")
    parser.add_argument("--github-repo", metavar="OWNER/REPO")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--private-terms", metavar="PATH")
    group.add_argument("--no-private-terms", action="store_true")
    args = parser.parse_args(argv)
    if args.github_repo is not None and not REPO.fullmatch(args.github_repo):
        parser.error("Invalid repository")
    return args


def inside(path, root):
    return path == root or root in path.parents


def resolve_safe_executable(name, repo_dir):
    extensions = (".exe", ".cmd", ".bat") if os.name == "nt" else ("",)
    folders = []
    for item in os.environ.get("PATH", "").split(os.pathsep):
        if Path(item).is_absolute():
            folder = Path(item).resolve()
            if not inside(folder, repo_dir):
                folders.append(folder)
    for folder in folders:
        for extension in extensions:
            candidate = (folder / (name + extension)).resolve()
            if inside(candidate, repo_dir):
                continue
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def linked(info):
    return stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        and getattr(info, "st_reparse_tag", 0) in (0xA000000C, 0xA0000003))


def identity(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns


class JsonPrefix:
    """Recognize a leading object without retaining whitespace-only chunks."""

    def __init__(self):
        self.decoder = None
        self.bom = b""

    def feed(self, chunk):
        if self.decoder is None:
            utf16 = chunk.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
            encoding = "utf-16" if utf16 else "utf-8-sig"
            self.decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
        prefix = self.decoder.decode(chunk).lstrip(" \t\r\n")
        if prefix:
            return prefix.startswith("{")
        if chunk.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            self.bom = chunk[:2]
        return None


def starts_json_object(stream):
    probe = JsonPrefix()
    while chunk := stream.read(CHUNK):
        decision = probe.feed(chunk)
        if decision is not None:
            return decision
    return False


def read_disk(path, expected, *, json_only=False):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if identity(os.fstat(stream.fileno())) != expected:
            raise OSError("File replaced")
        if not json_only or starts_json_object(stream):
            if json_only:
                stream.seek(0)
            while data := stream.read(CHUNK):
                yield data
        if identity(os.fstat(stream.fileno())) != expected or identity(path.lstat()) != expected:
            raise OSError("File changed")


def read_blob(stream, size):
    while size:
        chunk = stream.read(min(CHUNK, size))
        if not chunk:
            raise OSError("Incomplete blob")
        size -= len(chunk)
        yield chunk
    if stream.read(1) != b"\n":
        raise OSError("Invalid batch delimiter")


def unique_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key")
    return result


def require(condition):
    if not condition:
        raise ValueError("Invalid configuration")


def parse_config(data, private=False):
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique_pairs)
    require(isinstance(obj, dict) and type(obj.get("schemaVersion")) is int
            and obj["schemaVersion"] == 1)
    allowed = {"schemaVersion", "allowedMatches"}
    allowed.update({"kind", "literals", "patterns"} if private else {"packages", "ignorePaths"})
    require(obj.keys() <= allowed)
    for key in allowed - {"schemaVersion", "kind"}:
        require(isinstance(obj.get(key, []), list))
    if private:
        require(obj.get("kind") == KIND)
        for value in obj.get("patterns", []) + obj.get("literals", []):
            require(isinstance(value, str) and value.strip())
            value.encode("utf-8")
    for entry in obj.get("packages", []):
        require(isinstance(entry, dict) and entry.keys() == {"name", "path"})
        name, path = entry["name"], entry["path"]
        require(isinstance(name, str) and SLUG.fullmatch(name) and len(name) <= 64)
        require(path in (".", "skills/" + name))
    for path in obj.get("ignorePaths", []):
        require(valid_path(path))
    for entry in obj.get("allowedMatches", []):
        require(isinstance(entry, dict))
        keys = {"file", "match", "reason"}
        if private:
            keys.add("repo")
            require("repo" in entry and isinstance(entry["repo"], str)
                    and (REPO.fullmatch(entry["repo"]) or SLUG.fullmatch(entry["repo"])))
        else:
            require("reason" in entry)
        require(entry.keys() <= keys and {"file", "match"} <= entry.keys())
        require(all(isinstance(v, str) and v.strip() for v in entry.values()))
        require(valid_path(entry["file"]) and not re.search(r"[\[\]]", entry["file"]))
        if not private:
            require(entry["file"] != CONFIG)
    return obj


def valid_path(path):
    if not isinstance(path, str) or re.search(r'[\x00-\x1f\x7f\\<>:"|?*\ud800-\udfff]', path):
        return False
    for part in path.split("/"):
        if not part or part.endswith((" ", ".")) or part.casefold() == ".git":
            return False
        if re.fullmatch(r"(?i)con|prn|aux|nul|(?:com|lpt)[1-9¹²³]", part.split(".")[0].rstrip()):
            return False
    return True


def ignored(path):
    parts = path.split("/")
    return (any(p in {"__pycache__", ".venv", "node_modules"} for p in parts)
            or parts[-1] in {".DS_Store", "Thumbs.db"} or path.endswith((".pyc", ".pyo")))


def fingerprint(files):
    digest = hashlib.sha256(b"skill-publisher-v1\0")
    for path, value in sorted(files.items()):
        digest.update(path.encode("utf-8") + b"\0" + bytes.fromhex(value))
    return digest.hexdigest()


def nfc(path):
    return unicodedata.normalize("NFC", path)


def paths_with_parents(paths):
    result = {"."}
    for path in paths:
        while path and path not in result:
            result.add(path)
            path = posixpath.dirname(path)
    return result


def propagate(error):
    raise error


class Audit:
    def __init__(self, release):
        self.release = release
        self.git = dict(is_git_repo=False, branch=None, head_sha=None, dirty=False,
                        dirty_files=[], diff_check="unknown", cached_check="unknown")
        self.config = dict(repo_config_loaded=False, private_terms_source="absent",
                           private_terms_loaded=False, private_pattern_count=0)
        self.github = dict(status="skipped", repo=None, description=None, topics=[])
        self.report = dict(schema_version=1, ok=True, mode="release" if release else "precheck",
                           exit_code=0, layout=None, config=self.config, git=self.git,
                           github=self.github, packages={}, errors=[], warnings=[])
        self.rules = DEFAULTS.copy()
        self.complete_private_scan = True
        self.literals = []
        self.private_allow = set()
        self.public_allow = set()
        self.active = set()
        self.files = {}
        self.physical = {}
        self.file_ids = set()
        self.protected_paths = set()
        self.inventory_errors = []
        self.directories = {"."}
        self.index = {}
        self.tree = {}
        self.disk_hash = {}
        self.checkout = None
        self.tree_hash = {}
        self.content = {}
        self.changes = {}
        self.origins = []
        self.filemode = True
        self.drivers = set()
        self.common = None
        self.repo_config = {}
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env.update(GIT_TERMINAL_PROMPT="0", GIT_PAGER="cat", GH_PROMPT_DISABLED="1",
                        NO_COLOR="1", LC_ALL="C", GIT_NO_LAZY_FETCH="1")

    def issue(self, code, message, file=None, line=None, rule=None, level=2, scope="repo"):
        target = "errors" if level else "warnings"
        self.report[target].append(dict(code=code, scope=scope, file=file, line=line,
                                        rule=rule, message=message))
        if level and self.report["exit_code"] != 1:
            self.report.update(ok=False, exit_code=level)

    def stop(self, code, message, level=1):
        self.issue(code, message, level=level)
        raise Stop

    def command(self, *args, accept=(0,)):
        result = subprocess.run(self.git_cmd + list(args), cwd=self.root, env=self.env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, shell=False, timeout=90)
        if accept is not None and result.returncode not in accept:
            self.stop("GIT_FAILED", "Unable to verify Git state.")
        return result

    def setup(self, args):
        self.root = Path(args.repo_dir).resolve()
        if not args.repo_dir or not self.root.is_dir():
            self.stop("INVALID_ROOT", "Expected a repository directory.")
        self.name = self.root.name
        executable = resolve_safe_executable("git", self.root)
        if not executable:
            self.stop("GIT_UNAVAILABLE", "Git is required for validation.")
        self.git_cmd = [executable] + GIT_FLAGS
        result = self.command("rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir",
                              accept=None)
        if result.returncode:
            if b"unknown option" in result.stderr.lower():
                self.stop("GIT_UNAVAILABLE", "Requires Git 2.18+.")
            if result.returncode != 128:
                self.stop("GIT_FAILED", "Cannot establish the Git working tree.")
            if b"not a git repository" not in result.stderr.lower() or os.path.lexists(self.root / ".git"):
                self.stop("GIT_FAILED", "Cannot establish the Git working tree.")
            self.issue("NOT_GIT_REPO", "No Git working tree found.", level=2 if self.release else 0)
            return
        top, gitdir, common = result.stdout.decode().splitlines()
        if not os.path.samefile(self.root, top):
            self.stop("NOT_REPO_ROOT", "Run against the repository root.")
        self.git["is_git_repo"] = True
        self.common = (self.root / common).resolve()
        if (self.root / gitdir).resolve() != self.common:
            self.name = self.common.parent.name
        raw = self.command("config", "--null", "--get-regexp", CONFIG_KEYS, accept=(0, 1))
        attributes_file = None
        for entry in raw.stdout.split(b"\0"):
            if not entry:
                continue
            key, _, value = entry.decode(errors="replace").partition("\n")
            if key == "remote.origin.url":
                self.origins.append(value)
            elif key == "core.attributesfile":
                attributes_file = value
            elif key == "core.filemode":
                self.filemode = value.lower() not in {"false", "off", "no", "0"}
            elif value:
                driver, name = key.split(".", 1)
                name = name.rsplit(".", 1)[0]
                self.drivers.add(driver + "=" + name)
                # Disable conversions even when attributes are only present in the index.
                if driver == "filter":
                    self.git_cmd.extend(["-c", key + "=", "-c", "filter." + name + ".required=false"])
        if self.drivers:
            if attributes_file:
                attrs = self.root / Path(attributes_file).expanduser()
            else:
                config_home = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
                attrs = Path(config_home) / "git" / "attributes"
            if attrs.is_file():
                self.check_attributes(attrs.read_bytes())
        if not args.skip_github:
            self.github["repo"] = args.github_repo or self.origin_repo()

    def origin_repo(self):
        if len(self.origins) == 1:
            match = re.fullmatch(r"(?:https?://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                                 r"(.+?)(?:\.git)?/?", self.origins[0])
            if match and REPO.fullmatch(match[1]):
                return match[1]
        return None

    def check_attributes(self, data):
        for line in data.decode(errors="replace").splitlines():
            if not line.lstrip().startswith("#") and self.drivers.intersection(line.split()[1:]):
                self.stop("EXTERNAL_DRIVER", "External Git attributes prevent read-only verification.")

    def inventory(self):
        seen = {}
        for folder, dirs, files in os.walk(self.root, followlinks=False, onerror=propagate):
            parent = Path(folder)
            for name in sorted(dirs + files):
                item = parent / name
                path = item.relative_to(self.root).as_posix()
                # Git precomposes names on macOS. Keep the original path for I/O.
                if sys.platform == "darwin":
                    path = nfc(path)
                if path == ".git":
                    if name in dirs:
                        dirs.remove(name)
                    continue
                info = item.lstat()
                if stat.S_ISREG(info.st_mode):
                    self.file_ids.add((info.st_dev, info.st_ino))
                key = nfc(path).casefold()
                if key in seen:
                    self.inventory_errors.append(("PATH_COLLISION", "Case or normalization collision.",
                                                  path, seen[key]))
                else:
                    seen[key] = path
                if not valid_path(path):
                    self.inventory_errors.append(("ILLEGAL_PATH", "Path is not portable.", path, None))
                if linked(info):
                    self.inventory_errors.append(("SYMLINK", "Links and junctions are unsupported.", path, None))
                elif stat.S_ISDIR(info.st_mode):
                    self.directories.add(path)
                    continue
                elif stat.S_ISREG(info.st_mode):
                    self.files[path] = identity(info)
                    self.physical[path] = item
                    if name == ".gitattributes" and self.drivers:
                        self.check_attributes(b"".join(read_disk(item, identity(info))))
                    if name.casefold() in {"private-terms.json", ".skill-publisher-private.json"}:
                        self.issue("PRIVATE_FILE", "Private configuration must remain outside the repository.", path)
                else:
                    self.inventory_errors.append(("SPECIAL_FILE", "Only regular files are supported.", path, None))
                if name in dirs:
                    dirs.remove(name)
        if self.common and self.drivers:
            attrs = self.common / "info" / "attributes"
            if attrs.is_file():
                self.check_attributes(attrs.read_bytes())

    def private_terms(self, args):
        try:
            self.load_private_terms(args)
        except (OSError, RuntimeError):
            self.stop("INVALID_PRIVATE_TERMS", "Cannot read private configuration.", level=1)

    def load_private_terms(self, args):
        if args.no_private_terms:
            self.config["private_terms_source"] = "disabled"
            return
        if args.private_terms is not None:
            if not args.private_terms:
                self.stop("INVALID_PRIVATE_TERMS", "Missing private configuration path.")
            source, path = "cli", Path(args.private_terms)
        elif "SKILL_PUBLISHER_PRIVATE_TERMS" in os.environ:
            if not os.environ["SKILL_PUBLISHER_PRIVATE_TERMS"]:
                self.stop("INVALID_PRIVATE_TERMS", "Missing private configuration path.")
            source, path = "env", Path(os.environ["SKILL_PUBLISHER_PRIVATE_TERMS"])
        else:
            source = "default"
            folder = Path.home() / ".config"
            if os.name == "nt":
                if os.environ.get("APPDATA"):
                    first = Path(os.environ["APPDATA"]) / "skill-publisher" / "private-terms.json"
                    try:
                        first.lstat()
                        folder = first.parent.parent
                    except FileNotFoundError:
                        pass
            elif os.environ.get("XDG_CONFIG_HOME"):
                folder = Path(os.environ["XDG_CONFIG_HOME"])
            path = folder / "skill-publisher" / "private-terms.json"
            try:
                path.lstat()
            except FileNotFoundError:
                return
        self.config["private_terms_source"] = source
        roots = {self.root}
        if self.common:
            roots.add(self.common)
            if self.common.name == ".git":
                roots.add(self.common.parent)
            for record in (self.common / "worktrees").glob("*/gitdir"):
                roots.add(Path(record.read_text(encoding="utf-8").rstrip("\n")).resolve().parent)
        expanded = path.expanduser()
        if expanded.is_absolute():
            absolute = Path(expanded.anchor)
            parts = expanded.parts[1:]
        else:
            absolute = Path.cwd().resolve()
            parts = expanded.parts
            while parts and parts[0] in {".", ".."}:
                if parts[0] == "..":
                    absolute = absolute.parent
                parts = parts[1:]
        candidates = []
        for part in parts:
            absolute /= part
            candidates.append(absolute)
        # resolve() need not restore the spelling stored on a case-insensitive volume.
        root_ids = set()
        for root in roots:
            if root.exists():
                root_ids.add(identity(root.stat())[:2])
        checked = set()
        for part in candidates or [absolute]:
            for candidate in (part, part.resolve()):
                protected = any(inside(candidate, root) for root in roots)
                for ancestor in (candidate, *candidate.parents):
                    if protected or ancestor in checked:
                        break
                    checked.add(ancestor)
                    if ancestor.exists() and identity(ancestor.stat())[:2] in root_ids:
                        protected = True
                if protected:
                    for target in (absolute, absolute.resolve()):
                        if inside(target, self.root):
                            self.protected_paths.add(target.relative_to(self.root).as_posix())
                        if target.exists():
                            file_id = identity(target.stat())[:2]
                            self.protected_paths.update(name for name, meta in self.files.items()
                                                        if meta[:2] == file_id)
                    self.stop("PRIVATE_TERMS_IN_REPO", "Private configuration is not isolated.", 2)
        path = absolute.resolve(strict=True)
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            self.stop("INVALID_PRIVATE_TERMS", "Expected an external regular file.")
        if info.st_nlink > 1:
            # Only inspect other worktrees and Git metadata for a real hard-link candidate.
            for root in roots - {self.root}:
                if not root.is_dir() or inside(root, self.root) and root != self.common:
                    continue
                for parent, folders, files in os.walk(root, followlinks=False, onerror=propagate):
                    folders[:] = [d for d in folders if d != ".git"
                                  and not linked((Path(parent) / d).lstat())]
                    for name in files:
                        other = (Path(parent) / name).lstat()
                        if (other.st_dev, other.st_ino) == (info.st_dev, info.st_ino):
                            self.stop("PRIVATE_TERMS_IN_REPO", "Private configuration is not isolated.", 2)
        if identity(info)[:2] in self.file_ids:
            self.stop("PRIVATE_TERMS_IN_REPO", "Private configuration is not isolated.", 2)
        if any((p / ".git").exists() for p in path.parents):
            self.issue("PRIVATE_TERMS_IN_GIT", "Move private configuration outside Git.", level=0)
        try:
            obj = parse_config(b"".join(read_disk(path, identity(info))), private=True)
            self.literals = [value.casefold() for value in obj.get("literals", [])]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", FutureWarning)
                for value in obj.get("patterns", []):
                    self.rules.append(("PRIVATE_PATTERN", re.compile(value)))
                    # General Python regexes can span an unbounded number of chunks.
                    if len(value) > 4096 or re.search(r"[+*{}()^$\\]", value):
                        self.complete_private_scan = False
            repo_slug = args.github_repo or self.origin_repo()
            for entry in obj.get("allowedMatches", []):
                expected = repo_slug if "/" in entry["repo"] else self.name
                if entry["repo"] == expected:
                    self.private_allow.add((entry["file"], entry["match"]))
        except (ValueError, re.error, OverflowError, RecursionError):
            self.stop("INVALID_PRIVATE_TERMS", "Cannot validate private configuration.")
        self.config.update(private_terms_loaded=True,
                           private_pattern_count=len(self.literals) + len(self.rules) - len(DEFAULTS))

    def snapshot(self):
        return self.command(*STATUS).stdout

    def git_state(self):
        self.before = self.snapshot()
        staged = unstaged = False
        for raw in self.before.split(b"\0"):
            if not raw:
                continue
            line = raw.decode(errors="surrogateescape")
            if line.startswith("# "):
                key, _, value = line[2:].partition(" ")
                if key == "branch.oid" and value != "(initial)":
                    self.git["head_sha"] = value
                if key == "branch.head" and value != "(detached)":
                    self.git["branch"] = value
                continue
            if line.startswith("? "):
                status, path = "??", line[2:]
            else:
                parts = line.split(" ", 10 if line.startswith("u ") else 8)
                status, path = parts[1], parts[-1]
                staged |= status[0] != "."
                unstaged |= status[1] != "."
            self.git["dirty_files"].append(dict(status=status, path=path))
        self.git["dirty_files"].sort(key=lambda entry: entry["path"])
        if self.git["dirty_files"]:
            self.git["dirty"] = True
            self.issue("DIRTY_WORKING_TREE", "Uncommitted changes present.", level=2 if self.release else 0)
        for key, needed, flags in [("diff_check", unstaged, []), ("cached_check", staged, ["--cached"])]:
            if not needed:
                self.git[key] = "skipped_clean"
            elif not self.release:
                result = self.command("diff", *flags, "--check", "--no-ext-diff", "--no-textconv",
                                      accept=(0, 1, 2, 3))
                self.git[key] = "fail" if result.returncode else "pass"
                if result.returncode:
                    self.issue("WHITESPACE_ERROR", "Git whitespace check failed.", scope=key)
        for raw in self.command("ls-files", "--stage", "--eol", "-z").stdout.split(b"\0"):
            if raw:
                header, eol, path = raw.decode(errors="surrogateescape").split("\t", 2)
                mode, oid, stage = header.split()
                self.index[path] = (mode, oid, stage, eol.split())
        if self.drivers:
            for path, (mode, oid, stage, _) in self.index.items():
                if (path not in self.files and posixpath.basename(path) == ".gitattributes"
                        and mode in MODES):
                    self.check_attributes(self.command("cat-file", "blob", oid).stdout)
        if self.release:
            head = self.git["head_sha"]
            if not head:
                self.issue("NO_HEAD", "No committed snapshot available.")
            else:
                records = self.command("ls-tree", "-r", "-z", "--full-tree", head).stdout
                for raw in records.split(b"\0"):
                    if raw:
                        header, path = raw.decode(errors="surrogateescape").split("\t", 1)
                        mode, kind, oid = header.split()
                        self.tree[path] = (mode, oid)
        reported = set()

        def violation(code, message, path):
            if (code, path) not in reported:
                reported.add((code, path))
                self.issue(code, message, path)

        for table in (self.index, self.tree):
            seen = set()
            for path, entry in table.items():
                if not valid_path(path):
                    violation("ILLEGAL_PATH", "Git path is not portable.", path)
                if ignored(path):
                    violation("IGNORED_FILE_TRACKED_IN_GIT", "Remove tracked cache files.", path)
                if entry[0] not in MODES:
                    violation("UNSUPPORTED_MODE", "Only regular Git blobs are supported.", path)
                key = nfc(path).casefold()
                if key in seen:
                    violation("PATH_COLLISION", "Git path collision.", path)
                seen.add(key)

    def matches(self, text, token_start=0):
        for name, regex in self.rules:
            start = token_start if name.startswith("TOKEN_") else 0
            for match in regex.finditer(text, start):
                yield name, match.start(), match.group()
        if self.literals:
            folded = text.casefold()
            offsets = None
            for term in self.literals:
                pos = folded.find(term)
                while pos >= 0:
                    if offsets is None:
                        offsets = [i for i, char in enumerate(text) for _ in char.casefold()]
                    start, end = offsets[pos], offsets[pos + len(term) - 1] + 1
                    yield "PRIVATE_LITERAL", start, text[start:end]
                    pos = folded.find(term, pos + 1)

    def scan(self, path, text, line=1, overlap=0, filename=False):
        # The extra character is lookbehind context, never a token start.
        token_start = 1 if overlap > 4096 else 0
        for rule, start, value in self.matches(text, token_start):
            if start + len(value) <= overlap:
                continue
            def covers(pair):
                file, literal = pair
                if filename or file != path or len(literal) < len(value):
                    return False
                left = max(0, start + len(value) - len(literal))
                return text.find(literal, left, start + len(literal)) >= 0
            if any(covers(pair) for pair in self.private_allow):
                continue
            if rule not in CREDENTIALS and not rule.startswith("PRIVATE_"):
                live = {pair for pair in self.public_allow if covers(pair)}
                if live:
                    self.active.update(live)
                    continue
            number = None if filename else line + text.count("\n", 0, start)
            self.issue("SENSITIVE_MATCH", "Sensitive material detected.", path, number, rule)

    def scan_config(self):
        # Only the exact match field of a live exception may contain a public example.
        raw = self.content[CONFIG].decode("utf-8-sig", errors="replace")
        if not self.config["repo_config_loaded"]:
            self.scan(CONFIG, raw)
            return
        def mask(match):
            literal = json.loads(match[1])
            if any(literal == value for _, value in self.active):
                return '""'
            return match[1]
        raw = re.sub(r'"match"\s*:\s*("(?:[^"\\]|\\.)*")', mask, raw)
        self.scan(CONFIG, raw)
        for entry in self.repo_config.get("allowedMatches", []):
            for key, value in entry.items():
                if key == "match" and (entry["file"], value) in self.active:
                    continue
                if value not in raw:
                    self.scan(CONFIG, value)

    def load_repo_config(self, data):
        try:
            obj = parse_config(data)
            for entry in obj.get("allowedMatches", []):
                value = entry["match"]
                for rule, _, _ in self.matches(value):
                    require(rule not in CREDENTIALS and not rule.startswith("PRIVATE_"))
                self.public_allow.add((entry["file"], value))
        except (ValueError, RecursionError):
            self.public_allow.clear()
            self.issue("INVALID_REPO_CONFIG", "Invalid or unsafe repository configuration.", CONFIG)
            return
        self.repo_config = obj
        self.config["repo_config_loaded"] = True

    def skip(self, path):
        if path in self.index or path in self.tree:
            return False
        if ignored(path):
            return True
        if (not self.git["is_git_repo"] or path in self.untracked
                or path in {CONFIG, "README.md", "CHANGELOG.md", "SKILL.md", "agents/openai.yaml"}
                or path.endswith(("/SKILL.md", "/agents/openai.yaml"))):
            return False
        return any(path == p or path.startswith(p + "/") for p in self.repo_config.get("ignorePaths", []))

    def check_kind(self, path, text):
        if not text.lstrip().startswith("{"):
            return
        try:
            # Preserve duplicate keys so a second kind cannot hide the private marker.
            pairs = json.loads(text, object_pairs_hook=list)
        except (ValueError, RecursionError):
            return
        if any(key == "kind" and value == KIND for key, value in pairs):
            self.issue("PRIVATE_FILE", "Private configuration found in repository.", path)

    def consume(self, path, chunks, size, publish, tree=False, *, inspect_json=False):
        digest = hashlib.sha256()
        # Verify CRLF byte for byte, including chunk boundaries and EOF.
        can_convert = tree and self.checkout is not None
        remaining = b""
        buffered = bytearray()
        decoder = None
        tail = ""
        line = 1
        invalid = False
        binary = False
        large = size > LIMIT
        attributes = tree and self.drivers and posixpath.basename(path) == ".gitattributes"
        inspect_json = inspect_json or path.lower().endswith(".json")
        retain = not large or attributes or (publish and path.lower().endswith((".md", "/openai.yaml")))
        probe = JsonPrefix() if not retain and not inspect_json else None
        for chunk in chunks:
            digest.update(chunk)
            if can_convert:
                expected = chunk.replace(b"\n", b"\r\n")
                while len(remaining) < len(expected):
                    block = next(self.checkout, None)
                    if block is None:
                        break
                    remaining += block
                can_convert = b"\r" not in chunk and b"\0" not in chunk and remaining.startswith(expected)
                remaining = remaining[len(expected):]
            # Structured parsers need their input after scanning. Other large files
            # retain only the rolling window, including potential extensionless JSON.
            if probe is not None:
                decision = probe.feed(chunk)
                if decision is not None:
                    inspect_json = decision
                    # CHUNK is even, so skipped UTF-16 whitespace ends on a code unit.
                    if inspect_json:
                        buffered.extend(probe.bom)
                    probe = None
            if retain or inspect_json:
                buffered.extend(chunk)
            if not publish or not large:
                continue
            if decoder is None:
                utf16 = chunk.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
                binary = not utf16 and b"\0" in chunk
                encoding = "utf-16" if utf16 else "utf-8-sig"
                decoder = codecs.getincrementaldecoder(encoding)(errors="surrogateescape" if not utf16 else "strict")
            if not binary:
                state = decoder.getstate()
                try:
                    text = decoder.decode(chunk)
                except UnicodeError:
                    decoder.setstate(state)
                    decoder.errors = "replace"
                    text = decoder.decode(chunk)
                    invalid = True
                invalid |= bool(re.search(r"[\udc80-\udcff]", text))
                window = tail + text
                self.scan(path, window, line, len(tail))
                tail = window[-4097:]
                line += window[:len(window) - len(tail)].count("\n")
        if large and publish and not binary:
            try:
                final = decoder.decode(b"", final=True)
            except UnicodeError:
                final = "\ufffd"
            if final:
                invalid = True
                self.scan(path, tail + final, line, len(tail))
            if not self.complete_private_scan or any(len(t) > 4096 for t in self.literals):
                self.issue("INCOMPLETE_SCAN", "Cannot guarantee streaming coverage for custom patterns.", path, level=1)
        data = bytes(buffered)
        if attributes:
            self.check_attributes(data)
        if data or not size:
            if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
                try:
                    text = data.decode("utf-16")
                except UnicodeError:
                    text = data.decode("utf-16", errors="replace")
                    invalid = True
            elif b"\0" in data and not inspect_json:
                text = None
            else:
                try:
                    text = data.decode("utf-8-sig")
                except UnicodeError:
                    text = data.decode("ascii", errors="replace")
                    invalid = True
            if text is not None:
                if not tree or path not in self.disk_hash or digest.hexdigest() != self.disk_hash[path]:
                    self.check_kind(path, text)
                if publish and not large and path != CONFIG:
                    self.scan(path, text)
            if publish and (path == CONFIG or path.lower().endswith((".md", "/openai.yaml"))):
                self.content[path] = data
        if publish and invalid:
            self.issue("NON_UTF8_TEXT", "Scanned non-UTF-8 text for ASCII indicators.", path, level=0)
        if can_convert:
            can_convert = not remaining and next(self.checkout, None) is None
        return digest.hexdigest(), can_convert

    def change(self, path, category):
        self.changes.setdefault(path, set()).add(category)
        if category == "eol_normalized":
            self.issue("CHECKOUT_EOL_NORMALIZED", "Checkout uses verified CRLF conversion.", path, level=0)
        else:
            self.issue("COMMIT_TREE_MISMATCH", ("Snapshot difference: {}", category), path)

    def compare(self, path, converted):
        mode, oid = self.tree[path]
        if path not in self.disk_hash:
            self.change(path, "missing")
            return
        index_mode, index_oid, stage, eol = self.index.get(path, (None, None, None, []))
        if index_mode != mode or (os.name == "posix" and self.filemode
                                  and bool(self.files[path][2] & stat.S_IXUSR) != (mode == "100755")):
            self.change(path, "mode_changed")
        if stage != "0" or index_oid != oid:
            self.change(path, "mismatched")
        elif self.disk_hash[path] != self.tree_hash[path]:
            if (eol[:2] == ["i/lf", "w/crlf"] and "attr/-text" not in eol
                    and converted):
                self.change(path, "eol_normalized")
            else:
                self.change(path, "mismatched")

    def process_path(self, path, batch):
        valid = valid_path(path)
        skip = self.skip(path)
        self.checkout = None
        if path in self.files:
            meta = self.files[path]
            json_only = skip and meta[3] > LIMIT and not path.lower().endswith(".json")
            chunks = read_disk(self.physical[path], meta, json_only=json_only)
            eol = self.index[path][3] if path in self.index else []
            if batch and eol[:2] == ["i/lf", "w/crlf"] and path in self.tree:
                if meta[3] <= LIMIT:
                    data = b"".join(chunks)
                    self.checkout = iter([data])
                    chunks = iter([data])
                else:
                    self.checkout = read_disk(self.physical[path], meta)
            digest, _ = self.consume(path, chunks, meta[3], not self.release and not skip,
                                     inspect_json=json_only)
            if valid and not skip:
                self.disk_hash[path] = digest
        if skip or not valid:
            return
        self.scan(path, path, filename=True)
        if not batch:
            if path == CONFIG and not self.release and path in self.content:
                self.load_repo_config(self.content[path])
            return
        if path not in self.tree:
            self.change(path, "extra")
            return
        mode, oid = self.tree[path]
        if posixpath.basename(path).casefold() in {"private-terms.json", ".skill-publisher-private.json"}:
            if path not in self.files:
                self.issue("PRIVATE_FILE", "Private configuration found in repository.", path)
        if mode not in MODES:
            self.change(path, "unsupported")
            return
        batch.stdin.write(oid.encode() + b"\n")
        batch.stdin.flush()
        header = batch.stdout.readline().split()
        if header[:2] != [oid.encode(), b"blob"] or len(header) != 3:
            self.stop("BLOB_UNAVAILABLE", "Cannot read committed blob.")
        size = int(header[2])
        digest, converted = self.consume(path, read_blob(batch.stdout, size), size, True, tree=True)
        self.tree_hash[path] = digest
        self.checkout = None
        self.compare(path, converted)
        if path == CONFIG and self.changes.get(path, set()) <= {"eol_normalized"}:
            self.load_repo_config(self.content[path])

    def inspect_files(self):
        self.untracked = {row["path"] for row in self.git["dirty_files"] if row["status"] == "??"}
        paths = sorted(self.files.keys() | self.tree.keys(), key=lambda p: (p != CONFIG, p))
        if self.release and self.git["head_sha"]:
            # Only the batch protocol uses a pipe. Never inherit interactive stdin.
            with subprocess.Popen(self.git_cmd + ["cat-file", "--batch"], cwd=self.root,
                                  env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, shell=False) as batch:
                try:
                    for path in paths:
                        self.process_path(path, batch)
                    batch.stdin.close()
                    if batch.wait(timeout=30):
                        self.stop("BLOB_UNAVAILABLE", "Cannot verify committed data.")
                finally:
                    if batch.poll() is None:
                        batch.kill()
        else:
            for path in paths:
                self.process_path(path, None)
        if CONFIG in self.content:
            self.scan_config()
        for path, _ in sorted(self.public_allow - self.active):
            self.issue("STALE_ALLOWED_MATCH", "Exception did not match its target.", path, level=0)

    def packages(self):
        disk = self.disk_hash
        baseline = self.tree_hash
        published = baseline if self.release else disk
        roots = set()
        for path in disk.keys() | baseline.keys():
            if path == "SKILL.md":
                roots.add(".")
            elif re.fullmatch(r"skills/[^/]+/SKILL\.md", path):
                roots.add(posixpath.dirname(path))
        explicit = self.repo_config.get("packages")
        names = {}
        if explicit is not None:
            self.report["layout"] = "explicit"
            names = {item["path"]: item["name"] for item in explicit}
            if len(names) != len(explicit) or names.keys() != roots:
                self.issue("INVALID_PACKAGES", "Configured packages must match discovered entries.")
        elif roots:
            self.report["layout"] = "single-root" if "." in roots else "multi-skills"
        if not roots or ("." in roots and len(roots) > 1):
            self.issue("INVALID_LAYOUT", "Expected one root skill or separate skills directories.")
        versions = set()
        markdown = {"README.md", "CHANGELOG.md"} & published.keys()
        for root in sorted(roots):
            name = names.get(root, self.name if root == "." else posixpath.basename(root))
            prefix = "" if root == "." else root + "/"
            entry = prefix + "SKILL.md"
            if not SLUG.fullmatch(name) or len(name) > 64 or name in self.report["packages"]:
                self.issue("INVALID_PACKAGE_NAME", "Expected a unique kebab-case package name.", entry)
            files = {p[len(prefix):]: value for p, value in disk.items() if p.startswith(prefix)}
            committed = {p[len(prefix):]: value for p, value in baseline.items() if p.startswith(prefix)}
            status = "not_run"
            if self.release:
                status = "match" if self.git["head_sha"] else "unknown"
            diff = {}
            counts = {}
            for category in DIFFS:
                items = sorted(p[len(prefix):] for p, changes in self.changes.items()
                               if p.startswith(prefix) and category in changes)
                counts[category] = len(items)
                if items:
                    diff[category] = items
                    if category != "eol_normalized":
                        status = "mismatch"
            version = None
            if entry in published:
                values = self.yaml(entry, True)
                if values.get("name") != name:
                    self.issue("NAME_MISMATCH", ("Expected {}, got {}", name, values.get("name", "(missing)")), entry)
                version = values.get("metadata.version") or values.get("version")
                if len(roots) > 1 and not (version or "").strip():
                    self.issue("MISSING_VERSION", "Multi-package skills require a version.", entry)
                versions.add(version)
                interface = prefix + "agents/openai.yaml"
                if interface in published:
                    prompt = self.yaml(interface, False).get("interface.default_prompt", "")
                    if prompt and not re.search(r"\$" + re.escape(name) + r"(?![a-z0-9-])", prompt):
                        self.issue("PROMPT_SLUG", "Default prompt should reference the package slug.", interface, level=0)
            markdown.update(p for p in published if p.startswith(prefix) and p.lower().endswith(".md"))
            self.report["packages"][name] = dict(
                subpath=root, version=version, package_sha=fingerprint(files),
                commit_tree_package_sha=fingerprint(committed) if entry in baseline else None,
                file_hashes=files, commit_tree=dict(status=status, counts=counts, **diff))
        if len(versions) > 1:
            self.issue("VERSION_MISMATCH", "Package versions must agree.")
        if self.release:
            targets = paths_with_parents(published)
        else:
            targets = {d for d in self.directories if not self.skip(d)} | paths_with_parents(disk)
        targets = {nfc(p) for p in targets}
        for path in sorted(markdown):
            self.markdown(path, targets)

    def yaml(self, path, front):
        data = self.content[path]
        if data.startswith(codecs.BOM_UTF8):
            self.issue("UTF8_BOM", "Remove the optional byte order mark.", path, level=0)
        try:
            lines = data.decode("utf-8-sig").replace("\r\n", "\n").split("\n")
            if front:
                require(lines[0].rstrip() == "---")
                end = next(i for i in range(1, len(lines)) if lines[i].rstrip() == "---")
                lines = lines[1:end]
            values, skipped = parse_yaml(lines, front)
            required = ("name", "description") if front else (
                "interface.display_name", "interface.short_description", "interface.default_prompt")
            for key in required:
                if not values.get(key, "").strip():
                    self.issue("MISSING_YAML_KEY", ("Missing required scalar {}", key), path)
            for number in skipped:
                self.issue("YAML_UNVERIFIED", "Skipped optional YAML extension.", path,
                           number + int(front), level=0)
            return values
        except (ValueError, StopIteration):
            self.issue("INVALID_YAML", "Invalid mapping, delimiter or required scalar.", path)
            return {}

    def markdown(self, path, targets):
        data = self.content[path]
        encoding = "utf-16" if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "utf-8-sig"
        for number, raw in markdown_links(data.decode(encoding, errors="replace")):
            raw = re.sub(r"\\([() ])", r"\1", raw)
            try:
                # Only literal delimiters have URL syntax. Decode the path once.
                local = re.split(r"[?#]", raw, maxsplit=1)[0]
                require(not re.match(r"^[a-zA-Z]:|^[\\/]{2}", local))
                require("\0" not in local and "\\" not in local)
                if raw.startswith("#") or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw):
                    continue
                require(not re.search(r"%(?![0-9a-fA-F]{2})", local))
                target = unquote(local, errors="strict")
                require(not re.match(r"^[a-zA-Z]:|^[\\/]{2}", target))
                require("\0" not in target and "\\" not in target)
            except ValueError:
                self.issue("INVALID_LINK", "Malformed or platform-specific link.", path, number)
                continue
            if not target:
                continue
            dest = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if dest == ".." or dest.startswith(("../", "/")):
                self.issue("EXTERNAL_PATH", "Relative link leaves the repository.", path, number, level=0)
            elif nfc(dest) not in targets:
                self.issue("BROKEN_LINK", ("Missing target or incorrect case: {}", target), path, number)

    def probe(self, args):
        if args.skip_github:
            return
        repo = args.github_repo or self.github["repo"]
        self.github["repo"] = repo
        if not repo:
            self.issue("GITHUB_SKIPPED", "No unambiguous GitHub repository.", level=0)
            return
        executable = resolve_safe_executable("gh", self.root)
        self.github["status"] = "unavailable"
        try:
            if not executable:
                raise OSError
            result = subprocess.run([executable, "repo", "view", "github.com/" + repo,
                                     "--json", "description,repositoryTopics"],
                                    env=self.env, cwd=self.root, shell=False, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12, check=True)
            obj = json.loads(result.stdout)
            description = obj.get("description")
            topics = [item["name"] for item in obj.get("repositoryTopics") or []]
            require(description is None or isinstance(description, str))
            require(all(isinstance(t, str) for t in topics))
            self.github.update(status="checked", description=description, topics=sorted(topics))
            if not description or not topics:
                self.issue("GITHUB_METADATA", "Description or topics missing.", level=0)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
            self.issue("GITHUB_UNAVAILABLE", "GitHub metadata unavailable.", level=0)

    def run(self, args):
        self.setup(args)
        self.inventory()
        if args.github_repo and not args.skip_github:
            self.github["repo"] = args.github_repo
        self.private_terms(args)
        if self.git["is_git_repo"]:
            self.git_state()
        self.inspect_files()
        for code, message, path, other in self.inventory_errors:
            if not self.skip(path):
                self.issue(code, message, path)
            elif other is not None and not self.skip(other):
                self.issue(code, message, other)
        self.packages()
        self.probe(args)
        for path, meta in self.files.items():
            if identity(self.physical[path].lstat()) != meta:
                self.stop("FILE_DRIFT", "File changed during validation.")
        if self.git["is_git_repo"] and self.before != self.snapshot():
            self.stop("GIT_DRIFT", "Git state changed during validation.")

    def clean_report(self):
        aliases = {}

        def safe(value, path=False):
            if not isinstance(value, str):
                return value
            if (value in self.protected_paths or next(self.matches(value), None) or re.search(r"://[^/\s]*@|[\ud800-\udfff]", value)
                    or (hasattr(self, "root") and str(self.root) in value)
                    or re.search(r"(?<![\w./\\~%+-])(?:/(?:tmp|private|var|opt|etc|Volumes|mnt|srv|media|root)/"
                                 r"|[A-Za-z]:[\\/])", value)):
                if value not in aliases:
                    label = "redacted-path" if path else "redacted"
                    aliases[value] = "<" + label + "#" + str(len(aliases) + 1) + ">"
                return aliases[value]
            return value

        for key in ("errors", "warnings"):
            rows = self.report[key]
            rows.sort(key=lambda row: (row["file"] or "", row["line"] or 0, row["code"], row["rule"] or ""))
            for row in rows:
                row["file"] = safe(row["file"], True)
                message = row["message"]
                if isinstance(message, tuple):
                    template, *values = message
                    message = template.format(*(safe(value) for value in values))
                    # Preserve whole-message redaction for patterns spanning the template.
                    original = template.format(*values)
                    redacted = safe(original)
                    if redacted != original:
                        message = redacted
                row["message"] = safe(message)
        self.git["branch"] = safe(self.git["branch"])
        for row in self.git["dirty_files"]:
            row["path"] = safe(row["path"], True)
        for key in ("description", "repo"):
            self.github[key] = safe(self.github[key])
        self.github["topics"] = [safe(topic) for topic in self.github["topics"]]
        packages = {}
        for name, package in self.report["packages"].items():
            package["subpath"] = safe(package["subpath"], True)
            package["version"] = safe(package["version"])
            package["file_hashes"] = {safe(p, True): h for p, h in sorted(package["file_hashes"].items())}
            diff = package["commit_tree"]
            for key in DIFFS:
                if key in diff:
                    diff[key] = [safe(path, True) for path in diff[key]]
            packages[safe(name)] = package
        self.report["packages"] = packages
        return self.report


def scalar(raw):
    if raw.startswith("'"):
        match = re.fullmatch(r"'((?:[^']|'')*)'(?:\s+#.*)?", raw)
        require(match)
        return match[1].replace("''", "'")
    if raw.startswith('"'):
        value, end = json.JSONDecoder().raw_decode(raw)
        require(re.fullmatch(r"(?:\s+#.*)?", raw[end:]))
        return value
    require(not re.search(r":(?:\s|$)", raw))
    require(not re.match(r"[-?:](?:\s|$)|[!&*%@{}\[\],>|]", raw))
    require(raw.lower() not in {"null", "~", "true", "false"})
    return raw


def parse_yaml(lines, front):
    values = {}
    seen = set()
    skipped = []
    parent = None
    child_indent = None
    critical = {"name", "description", "version", "metadata.version"} if front else {
        "interface.display_name", "interface.short_description", "interface.default_prompt"}
    container = "metadata" if front else "interface"
    for line in lines:
        require("\t" not in line[:len(line) - len(line.lstrip())])
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if not indent:
            parent = child_indent = None
        else:
            require(parent)
            if child_indent is None:
                child_indent = indent
            require(indent == child_indent)
        pair = re.fullmatch(r"([a-zA-Z_][\w.-]*):(?:\s+(.*))?", line.strip())
        if not pair:
            require(parent and parent != container)
            skipped.append(i)
            while i < len(lines) and (not lines[i].strip() or lines[i].startswith(" ")):
                i += 1
            continue
        key = pair[1]
        require("." not in key)
        full = parent + "." + key if parent else key
        require(full not in seen)
        seen.add(full)
        raw = (pair[2] or "").strip()
        if raw.startswith("#"):
            raw = ""
        elif not raw.startswith(("'", '"')):
            raw = re.split(r"\s+#", raw, maxsplit=1)[0].rstrip()
        if not raw:
            require(full not in critical)
            if not indent:
                parent = key
                continue
            skipped.append(i)
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
                i += 1
            continue
        if full == "metadata" and front and raw.startswith(("{", "[")):
            skipped.append(i)
            continue
        require(full != container)
        if re.fullmatch(r"[|>](?:[+-]?[1-9]?|[1-9][+-])(?:\s+#.*)?", raw):
            width = re.search(r"[1-9]", raw.split("#")[0])
            required = indent + int(width[0]) if width else None
            block = []
            while i < len(lines):
                item = lines[i]
                depth = len(item) - len(item.lstrip())
                if item.strip() and depth <= indent:
                    break
                if item.strip():
                    required = required or depth
                    require(depth >= required)
                block.append(item[required:] if required else "")
                i += 1
            values[full] = (" " if raw[0] == ">" else "\n").join(block).strip()
        elif full not in critical and raw.lower() in {"false", "true", "null", "~"}:
            continue
        elif full not in critical and re.match(r"[\[{!&*]|- ", raw):
            skipped.append(i)
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
                i += 1
        else:
            values[full] = scalar(raw)
            values[full].encode("utf-8")
    return values, skipped


def markdown_links(text):
    fence = None
    masked = []
    containers = []
    container_id = 0
    stack = []
    paragraph = False
    quote = re.compile(r" {0,3}> ?")
    item = re.compile(r" {0,3}(?:[-+*]|\d{1,9}[.)])(?: {1,4}(?! )| |$)")
    thematic = re.compile(r" {0,3}([*_-])(?: *\1){2,} *")
    for line in text.splitlines():
        line = line.expandtabs(4)
        # Consume only previously opened containers, in their original order.
        # A blank line may continue a list without its indentation.
        for depth, (kind, width) in enumerate(stack):
            if kind == "quote":
                prefix = quote.match(line)
                if prefix:
                    line = line[prefix.end():]
                    continue
            elif not line.strip() or line.startswith(" " * width):
                line = line[width:]
                continue
            del stack[depth:]
            container_id += 1
            fence = None
            paragraph = False
            break
        if fence:
            if fence.fullmatch(line):
                fence = None
            containers.append(container_id)
            masked.append("")
            continue
        # A thematic break takes precedence over a sequence of list markers.
        while not thematic.fullmatch(line):
            prefix = quote.match(line)
            if prefix:
                stack.append(("quote", 0))
            else:
                prefix = item.match(line)
                if not prefix:
                    break
                stack.append(("list", prefix.end()))
            container_id += 1
            line = line[prefix.end():]
            paragraph = False
        containers.append(container_id)
        if not line.strip() or thematic.fullmatch(line):
            paragraph = False
            masked.append("")
            continue
        opening = re.match(r"^ {0,3}(\x60{3,}|~{3,})", line)
        if opening and (opening[1][0] != "\x60" or "\x60" not in line[opening.end():]):
            paragraph = False
            marker = opening[1]
            fence = re.compile(r" {0,3}" + marker[0] + "{" + str(len(marker)) + r",}\s*")
            masked.append("")
        elif not paragraph and line.startswith("    "):
            masked.append("")
        else:
            paragraph = bool(line.strip()) and not re.match(r" {0,3}(?:#{1,6}(?: |$)|(?:=+|-+)\s*$)", line)
            masked.append(line)
    text = "\n".join(masked)
    text = re.sub(r"<!--.*?(?:-->|\Z)|(?<!\x60)(\x60+)(?!\x60).*?(?<!\x60)\1(?!\x60)",
                  lambda m: "\n" * m[0].count("\n") + " ", text, flags=re.S)
    lines = text.split("\n")
    brackets = 0
    for index, line in enumerate(lines):
        if not line.strip() or (index and containers[index] != containers[index - 1]):
            brackets = 0
        definition = re.match(r"^ {0,3}\[[^\]]+\]:", line)
        starts = [definition.end()] if definition else []
        for token in re.finditer(r"\\.|[\[\]]", line):
            if token[0] == "[":
                brackets += 1
            elif token[0] == "]" and brackets:
                brackets -= 1
                if line.startswith("(", token.end()):
                    starts.append(token.end() + 1)
        for start in starts:
            number = index + 1
            rest = line[start:].lstrip()
            if not rest and number < len(lines) and containers[index] == containers[number]:
                rest = lines[number].lstrip()
                number += 1
            if rest.startswith("<") and ">" in rest:
                yield number, rest[1:rest.index(">")]
                continue
            depth = 0
            escaped = False
            end = 0
            for char in rest:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == "(":
                    depth += 1
                elif char == ")" and depth:
                    depth -= 1
                elif char.isspace() or char == ")":
                    break
                end += 1
            if end:
                yield number, rest[:end]


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        if callable(getattr(stream, "reconfigure", None)):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError, TypeError):
                pass
    audit = Audit("--release" in argv)
    try:
        args = arguments(argv)
    except ValueError:
        audit.issue("INVALID_ARGUMENTS", "Invalid arguments. See --help.", level=1)
    else:
        try:
            audit.run(args)
        except Stop:
            pass
        except Exception:
            # Never expose OS paths, input fragments or subprocess diagnostics.
            # An incomplete audit cannot establish a passing result.
            audit.issue("VERIFICATION_FAILED", "Unable to complete read-only verification.", level=1)
    report = audit.clean_report()
    if "--json" in argv:
        output = json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n"
        if hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write(output.encode("utf-8", errors="replace"))
        else:
            sys.stdout.write(output)
    else:
        print(report["mode"], "PASS" if report["ok"] else "FAIL", report["git"]["head_sha"] or "")
        for name, package in report["packages"].items():
            print(name, package["version"] or "", package["package_sha"], package["commit_tree"]["status"])
        for item in report["git"]["dirty_files"]:
            print(item["status"], item["path"])
        for key, label in (("errors", "ERROR"), ("warnings", "WARN")):
            for row in report[key]:
                print(label, row["code"], row["file"] or "", row["line"] or "", row["rule"] or "", row["message"])
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
