import os

from .git import Git, GwmError
from .url import RepoUrl


class Mapping:
    """
    Association of repository URLs to a shared local repository.
    """

    def __init__(self, name, path, urls, source, raw_urls=None):
        self.name = name
        self.path = path
        self.urls = urls
        self.source = source
        self.raw_urls = raw_urls or [u.key for u in urls]

    def __repr__(self):
        return f"Mapping({self.name!r}, {self.path!r}, from {self.source})"

    def clone_url(self):
        """
        URL to clone the shared repository from: the first one, made
        absolute when it is a local path.
        """
        if self.urls[0].key.startswith("file:"):
            return self.urls[0].key[len("file:"):]
        return self.raw_urls[0]


class PrefixMapping:
    """
    Association of all repository URLs below URL prefixes to shared
    repositories below a directory: `<prefix>/<rest>` maps to
    `<path>/<rest>.git`, named `<name>/<rest>`.
    """

    def __init__(self, name, path, prefixes, raw_prefixes, source):
        self.name = name
        self.path = path
        self.prefixes = prefixes
        self.raw_prefixes = raw_prefixes
        self.source = source

    def rest(self, url):
        """
        Part of `url` below one of the prefixes, None when not below.
        """
        for prefix in self.prefixes:
            if url.key.startswith(prefix.key + "/"):
                return url.key[len(prefix.key) + 1:]
        return None

    def match_length(self, url):
        rest = self.rest(url)
        return -1 if rest is None else len(url.key) - len(rest)

    def mapping(self, rest):
        urls = [RepoUrl(f"{p.key}/{rest}") for p in self.prefixes]
        raw_urls = [f"{p.rstrip('/')}/{rest}" for p in self.raw_prefixes]
        return Mapping(f"{self.name}/{rest}",
                       os.path.join(self.path, f"{rest}.git"), urls,
                       self.source, raw_urls)

    def existing(self):
        """
        Mappings of the shared repositories existing below the
        directory.
        """
        result = []
        for directory, subdirs, _ in os.walk(self.path):
            subdirs.sort()
            for name in list(subdirs):
                path = os.path.join(directory, name)
                if not name.endswith(".git") or not os.path.isfile(
                        os.path.join(path, "HEAD")):
                    continue
                subdirs.remove(name)
                rest = os.path.relpath(path, self.path)[:-len(".git")]
                result.append(self.mapping(rest))
        return result


class ConfigFile:
    """
    A gwm configuration file, in git-config syntax:

        [gwm "nsl"]
            url = git@github.com:nipo/nsl.git
            url = https://github.com/nipo/nsl
            path = ~/projects/nsl

        [gwm "mirror"]
            prefix = ssh://git@host/group
            path = /var/cache/git/group

    A section with `url` maps these URLs to the shared repository at
    `path`.  A section with `prefix` maps every URL below the prefixes
    to a shared repository below `path` (see PrefixMapping).  Relative
    paths and URLs are resolved from the file's directory.
    """

    def __init__(self, path):
        self.path = path
        self.directory = os.path.dirname(path)
        self.mappings = {}
        self.prefix_mappings = []
        self.__load()

    def __load(self):
        out = Git(self.directory).run(
            "config", "--file", self.path, "--includes", "--null", "--list")
        entries = {}
        for item in out.split("\0"):
            if not item:
                continue
            key, _, value = item.partition("\n")
            section, _, rest = key.partition(".")
            if section != "gwm":
                continue
            subsection, dot, variable = rest.rpartition(".")
            if not dot:
                raise GwmError(f"{self.path}: unknown option gwm.{rest}")
            entry = entries.setdefault(
                subsection, {"url": [], "prefix": [], "path": []})
            if variable not in entry:
                raise GwmError(f"{self.path}: unknown option {key}")
            entry[variable].append(value)

        for name, entry in entries.items():
            if len(entry["path"]) != 1:
                raise GwmError(
                    f"{self.path}: gwm.{name} needs exactly one path")
            if bool(entry["url"]) == bool(entry["prefix"]):
                raise GwmError(
                    f"{self.path}: gwm.{name} needs either url or prefix")
            path = os.path.realpath(os.path.join(
                self.directory, os.path.expanduser(entry["path"][0])))
            if entry["prefix"]:
                prefixes = [RepoUrl.resolve(u, self.directory)
                            for u in entry["prefix"]]
                self.prefix_mappings.append(PrefixMapping(
                    name, path, prefixes, entry["prefix"], self.path))
                continue
            urls = [RepoUrl.resolve(u, self.directory) for u in entry["url"]]
            mapping = Mapping(name, path, urls, self.path, entry["url"])
            for url in urls:
                other = self.mappings.get(url)
                if other is not None and other is not mapping:
                    raise GwmError(
                        f"{self.path}: {url.key} is mapped by both "
                        f"gwm.{other.name} and gwm.{name}")
                self.mappings[url] = mapping

    def lookup(self, url):
        """
        Mapping of `url`: the section listing it, else the one with the
        longest prefix of it, else None.
        """
        mapping = self.mappings.get(url)
        if mapping is not None:
            return mapping
        best = max(self.prefix_mappings, key=lambda p: p.match_length(url),
                   default=None)
        if best is None or best.rest(url) is None:
            return None
        return best.mapping(best.rest(url))

    def named(self, name):
        """
        Mapping of a prefix section for a `<section>/<rest>` name, None
        when no such section exists.
        """
        for prefix in self.prefix_mappings:
            if name.startswith(prefix.name + "/"):
                rest = name[len(prefix.name) + 1:].strip("/")
                if rest:
                    return prefix.mapping(rest)
        return None

    def all_mappings(self):
        """
        Mappings of url sections, and of shared repositories existing
        below prefix sections.
        """
        result = list(dict.fromkeys(self.mappings.values()))
        for prefix in self.prefix_mappings:
            result += prefix.existing()
        return result


class Config:
    """
    Hierarchical configuration.  Files named `.gwm` are looked up from
    a directory up to the root, then the global file in
    `$XDG_CONFIG_HOME/gwm/config`.  For a given URL, the nearest file
    mapping it wins.
    """

    FILE_NAME = ".gwm"

    def __init__(self):
        self.files = {}

    @staticmethod
    def global_path():
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser(
            "~/.config")
        return os.path.join(base, "gwm", "config")

    def file(self, path):
        if path not in self.files:
            self.files[path] = ConfigFile(path)
        return self.files[path]

    def chain(self, directory):
        """
        Configuration files applying to `directory`, nearest first.
        """
        result = []
        directory = os.path.realpath(directory)
        while True:
            candidate = os.path.join(directory, self.FILE_NAME)
            if os.path.isfile(candidate):
                result.append(self.file(candidate))
            parent = os.path.dirname(directory)
            if parent == directory:
                break
            directory = parent
        global_path = self.global_path()
        if os.path.isfile(global_path):
            result.append(self.file(global_path))
        return result

    def lookup(self, url, directory):
        for f in self.chain(directory):
            mapping = f.lookup(url)
            if mapping is not None:
                return mapping
        return None

    def mappings(self, directory):
        """
        Mappings visible from `directory`, by name.  The nearest file
        defining a name wins.
        """
        result = {}
        for f in self.chain(directory):
            for mapping in f.all_mappings():
                result.setdefault(mapping.name, mapping)
        return result

    def named(self, directory, name):
        """
        Mapping named `name` visible from `directory`, including ones of
        prefix sections whose shared repository does not exist yet, or
        None.
        """
        mapping = self.mappings(directory).get(name)
        if mapping is not None:
            return mapping
        for f in self.chain(directory):
            mapping = f.named(name)
            if mapping is not None:
                return mapping
        return None
