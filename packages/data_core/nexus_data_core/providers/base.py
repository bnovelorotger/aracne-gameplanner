from abc import ABC, abstractmethod

from nexus_data_core.validation.schemas import FixtureDataset


class DataProvider(ABC):
    name: str
    data_origin: str

    @abstractmethod
    async def fetch_dataset(self) -> FixtureDataset:
        """Return provider data adapted to the internal canonical contract."""
