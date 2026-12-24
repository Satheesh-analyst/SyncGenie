"""python dev/package.py  ->  dist/syncgenie-<version>.tar.gz, for benches without access to the git repository."""
import os, re, tarfile
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
version = re.search(r'"(.+?)"', open(f"{root}/syncgenie/__init__.py").read()).group(1)
keep = lambda t: None if "__pycache__" in t.name else t
with tarfile.open(f"{root}/dist/syncgenie-{version}.tar.gz", "w:gz") as tar:
    for name in ("pyproject.toml", "README.md", "docs", "license.txt", ".gitignore", "syncgenie"):
        tar.add(f"{root}/{name}", f"syncgenie/{name}", filter=keep)
