import pytest

from pokehub_catalogue.http import HttpError
from pokehub_catalogue.providers import Provider
from pokehub_catalogue.providers.manual import ManualProvider
from pokehub_catalogue.publish import ValidationError, build


class UnavailableDeveloper(Provider):
    id = "developer"
    network = True

    def fetch(self, ctx):
        raise HttpError("synthetic API unavailable")


def test_new_creator_failure_cannot_publish_a_release_less_game(tmp_path, data_dir):
    out = tmp_path / "dist"
    build(out=out, previous=None, provider_ids=["manual"], offline=True, data_dir=data_dir)
    manifest = out / "catalogue/v1/manifest.json"
    before = manifest.read_bytes()
    with pytest.raises(ValidationError, match="missing verified creator release"):
        build(out=out, previous=str(out), provider_ids=["manual", "developer"], data_dir=data_dir,
              providers={"manual": ManualProvider(), "developer": UnavailableDeveloper()})
    assert manifest.read_bytes() == before
