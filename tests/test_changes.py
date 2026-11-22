import os

from .test_heads import Diverged


class ChangesTest(Diverged):
    """
    `a` at the base, `b` with "shared change" then "b change", `c` with
    "c change" then a copy of "shared change".
    """

    def setUp(self):
        super().setUp()
        self.a = self.lib_of("a")

    def short(self, repo, rev="HEAD"):
        return self.git(repo, "rev-parse", "--short=8", rev)

    def test_matrix(self):
        out = self.gwm(self.root, "changes", "lib")
        shared = self.short(self.b, "HEAD~1")
        self.assertEqual(out.splitlines(), [
            f"lib over {self.base[:8]} lib 0",
            "  +     b/deps/lib",
            "  | +   c/deps/lib",
            "  | | + a/deps/lib",
            "  | | |",
            f"    *    {self.short(self.c, 'HEAD~1')} c change",
            f"  * *    {shared} shared change",
            f"  *      {self.short(self.b)} b change",
        ])

    def test_rows_cherry_pick_on_base(self):
        out = self.gwm(self.root, "changes", "lib")
        commits = [l.strip(" *").split()[0] for l in out.splitlines()[5:]]
        work = self.path("check")
        self.git(self.root, "clone", "-q", "--shared", "--no-checkout",
                 self.store, work)
        self.git(work, "checkout", "-q", "--detach", self.base)
        self.git(work, "cherry-pick", *commits)
        for head in (self.b, self.c):
            out = self.git(work, "cherry", "HEAD",
                           self.git(head, "rev-parse", "HEAD"))
            self.assertNotIn("+", out)

    def test_agreeing(self):
        for path in (self.b, self.c):
            self.git(path, "checkout", "-q", "--detach", self.base)
        out = self.gwm(self.root, "changes", "lib")
        self.assertEqual(out, f"lib at {self.base[:8]} lib 0\n")

    def test_far_checkout_is_ignored(self):
        for i in range(5):
            self.commit(self.b, f"more{i}.txt", "x\n", f"more {i}")
        for path in (self.c, self.a):
            self.git(path, "checkout", "-q", "--detach",
                     self.git(self.b, "rev-parse", "HEAD~1"))
        self.git(self.a, "checkout", "-q", "--detach", self.base)
        out = self.gwm(self.root, "changes", "--limit", "3", "lib")
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("lib over "), out)
        self.assertEqual(lines[1], "  ignored (7 commits behind): a/deps/lib")
        self.assertEqual(len(lines), 2 + 3 + 1)
        out = self.gwm(self.root, "changes", "--limit", "0", "lib")
        self.assertNotIn("ignored", out)

    def test_diverged_checkout_is_not_ignored(self):
        out = self.gwm(self.root, "changes", "--limit", "2", "lib",
                       expect=1)
        self.assertIn("4 commits since the common ancestor", out)

    def test_over_limit_fails(self):
        out = self.gwm(self.root, "changes", "--limit", "1", "lib",
                       expect=1)
        self.assertIn("lib: error: ", out)
        self.assertIn("more than 1 (see --limit)", out)

    def test_color(self):
        out = self.gwm(self.root, "changes", "--color", "always", "lib")
        self.assertIn("\x1b[31m+\x1b[0m", out)
        self.assertIn("\x1b[32m* \x1b[0m", out)
        out = self.gwm(self.root, "changes", "lib")
        self.assertNotIn("\x1b[", out)

    def test_scratch_worktree_hidden(self):
        self.commit(self.c, "b.txt", "not b\n", "c version of b")
        self.gwm(self.root, "integrate", "lib", expect=1)
        out = self.gwm(self.root, "changes", "lib")
        self.assertNotIn("gwm-integrate", out)
        self.assertTrue(os.path.isdir(os.path.join(self.store,
                                                   "gwm-integrate")))
