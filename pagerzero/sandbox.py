"""Load synthetic snapshots independently of evaluation labels."""

from pathlib import Path

from pydantic import Field

from .telemetry import Evidence, Query, Snapshot, Source

__all__ = ["Fixture", "Query", "Source", "load_fixtures", "samples", "search"]


class Fixture(Snapshot):
    """Pair a synthetic alert with its observations."""

    description: str = Field(min_length=1)


def load_fixtures(directory: Path) -> dict[str, Fixture]:
    """Validate each fixture and reject ambiguous service identifiers."""
    fixtures = {}
    for path in sorted(directory.glob("*.json")):
        fixture = Fixture.model_validate_json(path.read_bytes())
        if fixture.service != path.stem or not fixture.sources:
            raise ValueError(f"Invalid service or empty snapshot in {path.name}")
        fixtures[fixture.service] = fixture
    return fixtures


samples = load_fixtures(Path(__file__).resolve().parents[1] / "fixtures" / "synthetic")


def search(service: str, query: Query) -> list[Evidence]:
    """Search a synthetic snapshot by service name."""
    return samples[service].search(query)
