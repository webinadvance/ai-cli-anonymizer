"""The number of the next release: python .github/next_version.py VERSION < tags and versions on PyPI, prints "0.3.0b8 v0.3.0-beta.8".

VERSION is the one in pyproject.toml. It names the series: 0.3.0b7 goes on with the first free 0.3.0 beta, 0.3.0 with the
first free 0.3.x. To begin another series, write its first version there."""
import re
import sys


def following(version, tags):
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:b(\d+))?", version)
    if not m:
        raise SystemExit(f"{version}: expected 1.2.3 or 1.2.3b4")
    major, minor, patch, beta = m.groups()
    front, last = (f"v{major}.{minor}.{patch}-beta.", beta) if beta else (f"v{major}.{minor}.", patch)
    # PyPI too: a version may be there without its tag, if the release on GitHub failed, and can't be used again.
    tags = [re.sub(r"^(\d+\.\d+\.\d+)(?:b(\d+))?$", lambda m: f"v{m[1]}" + (f"-beta.{m[2]}" if m[2] else ""), t) for t in tags]
    used = [int(t[len(front):]) for t in tags if t.startswith(front) and t[len(front):].isdigit()]
    n = max([int(last), *(u + 1 for u in used)])
    return (f"{major}.{minor}.{patch}b{n}" if beta else f"{major}.{minor}.{n}"), f"{front}{n}"


if __name__ == "__main__":
    print(*following(sys.argv[1], sys.stdin.read().split()))
