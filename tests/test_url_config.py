import os
import unittest

from gwm.config import Config
from gwm.git import GwmError
from gwm.url import RepoUrl

from .fixture import GitTestCase


class RepoUrlTest(unittest.TestCase):
    def key(self, url, base="/base"):
        return RepoUrl.parse(url, base).key

    def test_remote_forms_are_equivalent(self):
        forms = [
            "git@github.com:nipo/nsl.git",
            "github.com:nipo/nsl",
            "ssh://git@github.com/nipo/nsl.git",
            "ssh://git@GitHub.com:22/nipo/nsl/",
            "https://github.com/nipo/nsl",
            "https://user@github.com/nipo/nsl.git",
            "git://github.com/nipo/nsl.git",
        ]
        for url in forms:
            self.assertEqual(self.key(url), "github.com/nipo/nsl", url)

    def test_path_case_is_kept(self):
        self.assertEqual(self.key("https://host/Org/Repo"), "host/Org/Repo")

    def test_local(self):
        base = os.path.realpath("/tmp")
        self.assertEqual(self.key("../x/repo.git", base),
                         "file:" + os.path.join(os.path.dirname(base),
                                                "x", "repo.git"))
        self.assertEqual(self.key("file:///srv/repo"), "file:/srv/repo")
        self.assertEqual(self.key("./a:b", base),
                         "file:" + os.path.join(base, "a:b"))


class ConfigTest(GitTestCase):
    def test_nearest_wins(self):
        self.write(self.path(".gwm"),
                   '[gwm "a"]\n\turl = https://h/a\n\tpath = outer-a\n'
                   '[gwm "b"]\n\turl = https://h/b\n\tpath = /abs/b\n')
        self.write(self.path("sub", "dir", ".gwm"),
                   '[gwm "a"]\n\turl = git@h:a.git\n\tpath = ../inner-a\n')
        self.write(self.path("xdg-config", "gwm", "config"),
                   '[gwm "c"]\n\turl = https://h/c\n\tpath = ~/c\n')
        config = Config()
        where = self.path("sub", "dir")
        a = config.lookup(RepoUrl.parse("ssh://h/a", "/"), where)
        self.assertEqual(a.path, self.path("sub", "inner-a"))
        b = config.lookup(RepoUrl.parse("https://h/b.git", "/"), where)
        self.assertEqual(b.path, os.path.realpath("/abs/b"))
        c = config.lookup(RepoUrl.parse("https://h/c", "/"), where)
        self.assertEqual(c.path, os.path.realpath(os.path.expanduser("~/c")))
        self.assertIsNone(
            config.lookup(RepoUrl.parse("https://h/d", "/"), where))
        outer = config.lookup(RepoUrl.parse("https://h/a", "/"), self.root)
        self.assertEqual(outer.path, self.path("outer-a"))

    def test_insteadof_applies(self):
        self.write(self.path(".gwm"),
                   '[gwm "a"]\n\turl = gh:nipo/a\n\tpath = a\n')
        self.git(self.root, "config", "--global",
                 "url.https://github.com/.insteadOf", "gh:")
        found = Config().lookup(
            RepoUrl.parse("git@github.com:nipo/a.git", "/"), self.root)
        self.assertEqual(found.path, self.path("a"))

    def test_duplicate_url_in_file(self):
        self.write(self.path(".gwm"),
                   '[gwm "a"]\n\turl = https://h/a\n\tpath = a\n'
                   '[gwm "b"]\n\turl = ssh://h/a\n\tpath = b\n')
        with self.assertRaises(GwmError):
            Config().chain(self.root)

    def test_missing_path(self):
        self.write(self.path(".gwm"), '[gwm "a"]\n\turl = https://h/a\n')
        with self.assertRaises(GwmError):
            Config().chain(self.root)

    def test_prefix(self):
        self.write(self.path(".gwm"),
                   '[gwm "m"]\n\tprefix = ssh://git@h:7722/grp\n'
                   '\tprefix = https://h/grp\n\tpath = mirror\n'
                   '[gwm "deep"]\n\tprefix = https://h/grp/sub\n'
                   '\tpath = /abs/deep\n'
                   '[gwm "a"]\n\turl = https://h/grp/a\n\tpath = /abs/a\n')
        config = Config()
        found = config.lookup(
            RepoUrl.parse("git@h:grp/lib/x.git", "/"), self.root)
        self.assertEqual(found.name, "m/lib/x")
        self.assertEqual(found.path, self.path("mirror", "lib", "x.git"))
        self.assertEqual(found.clone_url(), "ssh://git@h:7722/grp/lib/x")
        self.assertIn(RepoUrl("h/grp/lib/x"), found.urls)
        deep = config.lookup(RepoUrl.parse("https://h/grp/sub/y", "/"),
                             self.root)
        self.assertEqual(deep.path, os.path.realpath("/abs/deep/y.git"))
        exact = config.lookup(RepoUrl.parse("https://h/grp/a", "/"),
                              self.root)
        self.assertEqual(exact.name, "a")
        self.assertIsNone(
            config.lookup(RepoUrl.parse("https://h/grp", "/"), self.root))
        self.assertIsNone(
            config.lookup(RepoUrl.parse("https://h/grpx/z", "/"), self.root))

    def test_prefix_existing_and_named(self):
        self.write(self.path(".gwm"),
                   '[gwm "m"]\n\tprefix = https://h/grp\n\tpath = mirror\n')
        for rest in ("a", "lib/b"):
            os.makedirs(self.path("mirror", f"{rest}.git"))
            self.git(self.path("mirror", f"{rest}.git"), "init", "-q",
                     "--bare")
        os.makedirs(self.path("mirror", "not-a-repo"))
        config = Config()
        self.assertEqual(sorted(config.mappings(self.root)),
                         ["m/a", "m/lib/b"])
        self.assertEqual(config.named(self.root, "m/new/c").path,
                         self.path("mirror", "new", "c.git"))
        self.assertIsNone(config.named(self.root, "other/c"))

    def test_url_and_prefix_exclusive(self):
        self.write(self.path(".gwm"),
                   '[gwm "a"]\n\turl = https://h/a\n'
                   '\tprefix = https://h\n\tpath = a\n')
        with self.assertRaises(GwmError):
            Config().chain(self.root)
