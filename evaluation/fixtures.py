"""Load optional sample requests using the public ingestion contract."""

from pathlib import Path

from pagerzero.dataset import Submission


def load_fixtures(directory: Path) -> dict[str, Submission]:
    """Validate requests independently from evaluation labels."""
    fixtures = {}
    for path in sorted(directory.glob("*.json")):
        fixture = Submission.model_validate_json(path.read_bytes())
        if fixture.service != path.stem or not fixture.telemetry:
            raise ValueError(f"Invalid service or empty snapshot in {path.name}")
        fixtures[fixture.service] = fixture
    return fixtures


samples = load_fixtures(Path(__file__).resolve().parents[1] / "fixtures" / "synthetic")
