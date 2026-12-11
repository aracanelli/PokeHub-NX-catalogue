import hashlib
import json

import pytest

from conftest import make_http
from pokehub_catalogue.http import HttpError
from pokehub_catalogue.providers import FetchContext
from pokehub_catalogue.providers.developer import DeveloperProvider
from pokehub_catalogue.verify import vcdiff_target_size


def fixture():
    patch = b'\xd6\xc3\xc4\0\0' + bytes([0, 9, 3, 0, 3, 1, 0]) + b'abc\x04'
    sha = hashlib.sha256(patch).hexdigest()
    base = {'id': 'base', 'sha1': 'a' * 40}
    manifest_url = 'https://raw.githubusercontent.com/creator/test/main/release.json'
    game = {'id': 'test', 'title': 'Test', 'repository': 'creator/test', 'base_rom': 'base',
            'base_game': 'pokemon-heartgold', 'platform': 'nds', 'asset_pattern': r'test\.xdelta',
            'release_manifest_url': manifest_url, 'manifest_variant': 'Native',
            'manifest_source_sha1': 'a' * 40, 'manifest_source_sha256': 'b' * 64}
    url = 'https://github.com/creator/test/releases/download/v2.0/test.xdelta'
    release = {'tag_name': 'v2.0', 'html_url': 'https://github.com/creator/test/releases/tag/v2.0',
               'assets': [{'name': 'test.xdelta', 'size': len(patch), 'browser_download_url': url,
                           'digest': 'sha256:' + sha}]}
    manifest = {'version': 'v2.0', 'tag': 'v2.0', 'sourceRomSha256': 'b' * 64, 'decodedRomBytes': 3,
                'patches': {'Native': {'path': 'patches/test.xdelta', 'sha256': sha,
                                      'decodedRomSha256': hashlib.sha256(b'abc').hexdigest()}}}
    routes = {'https://api.github.com/repos/creator/test/releases?per_page=10': (200, json.dumps([release])),
              manifest_url: (200, json.dumps(manifest)), url: (200, patch)}
    return game, base, manifest, routes, patch


def test_creator_manifest_binds_xdelta_release_base_and_output():
    game, base, _, routes, _ = fixture()
    raw = DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)
    install = raw.data['versions'][0]['variants'][0]['install']
    assert install['output_sha256'] == hashlib.sha256(b'abc').hexdigest()
    assert install['output_size'] == 3
    assert install['steps'][0]['format'] == 'xdelta'
    assert raw.data['runtime']['recommended'] == 'retroarch:melonds'


@pytest.mark.parametrize('problem', ['tag', 'version', 'base', 'filename', 'patch_hash', 'output_hash', 'size'])
def test_creator_manifest_mismatch_never_publishes_install(problem):
    game, base, manifest, routes, _ = fixture()
    output = manifest['patches']['Native']
    if problem == 'tag': manifest['tag'] = 'v1.0'
    if problem == 'version': manifest['version'] = 'v1.0'
    if problem == 'base': manifest['sourceRomSha256'] = 'c' * 64
    if problem == 'filename': output['path'] = 'another.xdelta'
    if problem == 'patch_hash': output['sha256'] = '0' * 64
    if problem == 'output_hash': output['decodedRomSha256'] = 'invalid'
    if problem == 'size': manifest['decodedRomBytes'] = 4
    routes[game['release_manifest_url']] = (200, json.dumps(manifest))
    with pytest.raises(HttpError):
        DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)


def test_vcdiff_framing_rejects_compression_truncation_and_window_overflow():
    *_, patch = fixture()
    assert vcdiff_target_size(patch) == 3
    for invalid in [patch[:-1], patch[:5], b'\xd6\xc3\xc4\0\2',
                    patch[:7] + bytes([0xa0, 0x80, 0x80, 1]) + patch[8:],
                    patch[:8] + b'\1' + patch[9:], patch[:6] + b'\x08' + patch[7:]]:
        with pytest.raises(ValueError):
            vcdiff_target_size(invalid)
