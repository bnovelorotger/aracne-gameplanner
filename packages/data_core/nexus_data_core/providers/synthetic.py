import json
from pathlib import Path

from nexus_data_core.providers.base import DataProvider
from nexus_data_core.validation.schemas import FixtureDataset


class SyntheticProvider(DataProvider):
    name = "synthetic"
    data_origin = "synthetic"

    def __init__(self, fixture_path: Path | None = None) -> None:
        self.fixture_path = fixture_path or Path("data/fixtures/synthetic_matches.json")

    async def fetch_dataset(self) -> FixtureDataset:
        payload = json.loads(self.fixture_path.read_text(encoding="utf-8"))
        return FixtureDataset.model_validate(payload)
