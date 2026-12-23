from pathlib import Path

import pytest
from sample_history import Sample, make_sample


@pytest.fixture(scope="session")
def shared_sample(tmp_path_factory: pytest.TempPathFactory) -> Sample:
    return make_sample(tmp_path_factory.mktemp("sample"))


@pytest.fixture
def sample(shared_sample: Sample, tmp_path: Path) -> Sample:
    """The sample history; a test can change its rows without touching other tests."""
    return shared_sample.copy(tmp_path)
