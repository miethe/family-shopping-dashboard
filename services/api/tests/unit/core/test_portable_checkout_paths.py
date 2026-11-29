"""Keep operator docs independent of one workstation checkout path."""
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[5]
WORKSTATION_CHECKOUT = "/" + "Users/example" + "/dev/homelab/development/family-shopping-dashboard"


def test_tracked_docs_do_not_embed_workstation_checkout_path() -> None:
    tracked = __import__("subprocess").check_output(
        ["git", "ls-files", "--", "*.md"], cwd=REPO_ROOT, text=True
    ).splitlines()
    offenders = []
    for relative_path in tracked:
        path = REPO_ROOT / relative_path
        if path.exists() and WORKSTATION_CHECKOUT in path.read_text(errors="ignore"):
            offenders.append(relative_path)
    assert offenders == [], f"Workstation checkout paths found in tracked docs: {offenders}"
