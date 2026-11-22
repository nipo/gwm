from .git import GwmError
from .integrate import Integration
from .repo import SharedRepo


class Changes:
    """
    Changes found in checkouts of a shared repository since the common
    ancestor of their HEADs.

    Checkouts sharing a HEAD form a column.  A change is a set of
    commits deemed equivalent: same patch-id, or same author, author
    date and message (as kept by rebases and cherry-picks).  Rows are
    ordered so that each column keeps its own order, which makes them
    a valid cherry-pick sequence on top of the base.
    """

    def __init__(self, repo, columns):
        self.git = repo.git
        self.columns = columns
        self.base = self.merge_base([h for h, _ in columns])
        self.commits = {h: self.rev_list(h) for h, _ in columns}
        self.info = self.describe()
        self.change = self.equivalences()
        self.columns.sort(key=lambda c: (-len(self.commits[c[0]]),
                                         c[1][0]))
        self.rows = self.order()

    def merge_base(self, heads):
        if len(heads) == 1:
            return heads[0]
        base = self.git.value("merge-base", "--octopus", *heads)
        if base is None:
            raise GwmError("checkouts have no common ancestor")
        return base

    def rev_list(self, head):
        return self.git.run("rev-list", "--reverse", "--topo-order",
                            "--no-merges", head, f"^{self.base}").split()

    def describe(self):
        """
        Map of commit to (authorship key, subject).
        """
        heads = [h for h, _ in self.columns]
        out = self.git.run(
            "log", "--no-merges", "--date=raw",
            "--format=%H%x00%an <%ae> %ad%x00%s%x00%B%x1e",
            *heads, f"^{self.base}")
        result = {}
        for record in out.split("\x1e"):
            fields = record.strip("\n").split("\0", 3)
            if len(fields) == 4:
                commit, ident, subject, body = fields
                result[commit] = (f"{ident}\0{body}", subject)
        return result

    def equivalences(self):
        """
        Map of commit to the representative commit of its change.
        """
        parent = {c: c for c in self.info}

        def find(c):
            while parent[c] != c:
                parent[c] = parent[parent[c]]
                c = parent[c]
            return c

        def group(keys):
            first = {}
            for commit, key in keys:
                if key in first:
                    parent[find(commit)] = find(first[key])
                else:
                    first[key] = commit

        group((c, info[0]) for c, info in self.info.items())
        if self.info:
            heads = [h for h, _ in self.columns]
            diff = self.git.run(
                "log", "-p", "--no-merges", "--no-color", "--no-ext-diff",
                "--no-textconv", "--format=commit %H", *heads,
                f"^{self.base}")
            out = self.git.run("patch-id", "--stable", input=diff)
            pairs = [l.split(" ") for l in out.splitlines()]
            group((c, pid) for pid, c in pairs if c in parent)
        return {c: find(c) for c in parent}

    def order(self):
        """
        Changes as (commit shown, set of column indices having it).
        """
        rows = []
        index = {}
        for column, (head, _) in enumerate(self.columns):
            cursor = -1
            for commit in self.commits[head]:
                change = self.change[commit]
                if change in index:
                    cursor = rows.index(index[change])
                    index[change][1].add(column)
                    continue
                row = [commit, {column}]
                index[change] = row
                rows.insert(cursor + 1, row)
                cursor += 1
        return rows


class ChangesInspector:
    """
    Shows, for each shared repository whose checkouts disagree, the
    changes since the common ancestor of their HEADs and the checkouts
    having each of them.
    """

    COLORS = (31, 32, 33, 34, 35, 36)

    def __init__(self, workspace, limit=100, color=False):
        self.ws = workspace
        self.limit = limit
        self.color = color

    def paint(self, column, text):
        if not self.color:
            return text
        code = self.COLORS[column % len(self.COLORS)]
        return f"\x1b[{code}m{text}\x1b[0m"

    def run(self, names=()):
        failed = []
        for mapping in self.ws.mappings(names):
            repo = SharedRepo(mapping.path)
            if not repo.exists():
                if names:
                    self.ws.reporter.line(
                        f"{mapping.name}: missing "
                        f"{self.ws.reporter.short(mapping.path)}")
                continue
            try:
                self.inspect(mapping.name, repo)
            except GwmError as e:
                self.ws.reporter.line(f"{mapping.name}: error: {e}")
                failed.append(mapping.name)
        if failed:
            raise GwmError(f"failed: {', '.join(failed)}")

    def columns(self, repo):
        scratch = Integration.worktree_path(repo)
        by_head = {}
        for c in repo.checkouts():
            if c.head and c.exists() and c.path != scratch:
                by_head.setdefault(c.head, []).append(
                    self.ws.reporter.short(c.path))
        return list(by_head.items())

    def size(self, repo, heads):
        if len(heads) < 2:
            return 0
        base = repo.git.value("merge-base", "--octopus", *heads)
        if base is None:
            return None
        return len(repo.git.run("rev-list", "--no-merges", *heads,
                                f"^{base}").split())

    def trim(self, repo, columns):
        """
        Ignores checkouts behind others (their HEAD contained in the
        HEAD of a kept checkout), as long as this lowers the number of
        commits since the common ancestor and it is over the limit.
        Checkouts with changes of their own are never ignored.

        Returns (kept columns, [(ignored column, commits behind)]).
        """
        dropped = []
        current = self.size(repo, [h for h, _ in columns])
        while self.limit and len(columns) > 1 and (
                current is None or current > self.limit):
            best = None
            for column in columns:
                rest = [h for h, _ in columns if h != column[0]]
                if repo.git.run("rev-list", "--count", column[0],
                                *[f"^{h}" for h in rest]).strip() != "0":
                    continue
                size = self.size(repo, rest)
                if best is None or size < best[1]:
                    best = (column, size)
            if best is None or (current is not None and best[1] >= current):
                break
            columns = [c for c in columns if c is not best[0]]
            behind = len(repo.git.run("rev-list", "--no-merges",
                                      *[h for h, _ in columns],
                                      f"^{best[0][0]}").split())
            dropped.append((best[0], behind))
            current = best[1]
        if current is None:
            raise GwmError("checkouts have no common ancestor")
        if self.limit and current > self.limit:
            raise GwmError(f"{current} commits since the common ancestor, "
                           f"more than {self.limit} (see --limit)")
        return columns, dropped

    def subject(self, repo, commit):
        return repo.git.run("log", "-1", "--format=%s", commit).strip()

    def inspect(self, name, repo):
        report = self.ws.reporter
        columns = self.columns(repo)
        if not columns:
            return
        columns, dropped = self.trim(repo, columns)
        if len(columns) == 1:
            head = columns[0][0]
            report.line(f"{name} at {head[:8]} {self.subject(repo, head)}")
            self.ignored(dropped)
            return
        changes = Changes(repo, columns)
        report.line(f"{name} over {changes.base[:8]} "
                    f"{self.subject(repo, changes.base)}")
        self.ignored(dropped)
        count = len(changes.columns)
        width = 2 * count
        for i, (_, paths) in enumerate(changes.columns):
            bars = "".join(self.paint(j, "| ") for j in range(i))
            mark = self.paint(i, "+")
            pad = " " * (width - 2 * i - 1)
            report.line(f"  {bars}{mark}{pad}"
                        f"{self.paint(i, ', '.join(paths))}")
        report.line("  " + " ".join(self.paint(j, "|")
                                    for j in range(count)))
        for commit, present in changes.rows:
            stars = "".join(self.paint(j, "* ") if j in present else "  "
                            for j in range(count))
            report.line(f"  {stars} {commit[:8]} "
                        f"{changes.info[commit][1]}")

    def ignored(self, dropped):
        for (_, paths), behind in dropped:
            self.ws.reporter.line(f"  ignored ({behind} commits behind): "
                                  f"{', '.join(paths)}")
