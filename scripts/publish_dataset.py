"""Upload a dataset folder to Hugging Face, download it again and check the copy.

Usage: HF_TOKEN=... uv run --group publish python scripts/publish_dataset.py <folder> <tag>
"""

import sys
import tempfile
from pathlib import Path

from huggingface_hub import (
    HfApi,
    snapshot_download,  # pyright: ignore[reportUnknownVariableType]
)

from ctm.validate import validate

NAME = "ci-time-machine"


def main(folder: Path, tag: str) -> None:
    api = HfApi()
    user = str(api.whoami()["name"])  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    repo = f"{user}/{NAME}"
    api.create_repo(repo, repo_type="dataset", exist_ok=True)
    api.upload_folder(
        repo_id=repo, folder_path=folder, repo_type="dataset", commit_message=f"Publish {tag}"
    )
    # A tag without a GitHub release is left over from a publish that failed half way.
    if tag in [t.name for t in api.list_repo_refs(repo, repo_type="dataset").tags]:
        api.delete_tag(repo, tag=tag, repo_type="dataset")
    api.create_tag(repo, tag=tag, repo_type="dataset")

    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(snapshot_download(repo, repo_type="dataset", revision=tag, local_dir=tmp))
        problems = validate(copy)
        if (copy / "manifest.json").read_bytes() != (folder / "manifest.json").read_bytes():
            problems.append("the tag holds another dataset")
    if problems:
        sys.exit("\n".join(problems))
    print(f"https://huggingface.co/datasets/{repo}/tree/{tag}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
