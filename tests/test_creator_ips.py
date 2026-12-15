import json

import pytest

from conftest import make_http
from test_developer import setup
from pokehub_catalogue.http import HttpError
from pokehub_catalogue.providers import FetchContext
from pokehub_catalogue.providers.developer import DeveloperProvider
from pokehub_catalogue.verify import ips_target_size


def test_ips_requires_a_creator_declared_exact_base_and_records_no_fake_output_checksum(tmp_path):
    import hashlib
    game, base, release, routes = setup(tmp_path)
    game.update(format='ips', source_sha1_pattern=r'SHA1 should be ([a-f0-9]{40})', asset_pattern=r'test\.ips')
    base['sha1'] = 'a' * 40
    release['body'] = 'Use a clean Red. The SHA1 should be ' + base['sha1']
    patch = b'PATCH\0\0\0\0\3abcEOF'
    asset = release['assets'][0]
    asset.update(name='test.ips', size=len(patch), digest='sha256:' + hashlib.sha256(patch).hexdigest(),
                 browser_download_url=asset['browser_download_url'].replace('.bps', '.ips'))
    routes[asset['browser_download_url']] = (200, patch)
    api='https://api.github.com/repos/creator/test/releases?per_page=10'
    routes[api] = (200, json.dumps([release]))
    raw = DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)
    install=raw.data['versions'][0]['variants'][0]['install']
    assert install['steps'][0]['format']=='ips'
    assert install['output_size']==16
    assert 'output_crc32' not in install and 'output_sha256' not in install
    release['body'] = release['body'].replace('a' * 40, 'b' * 40)
    routes[api] = (200, json.dumps([release]))
    with pytest.raises(HttpError):
        DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)


def test_ips_framing_rejects_truncated_payloads_and_preserves_unknown_base_size():
    patch=b'PATCH\0\0\0\0\3abcEOF'
    assert ips_target_size(patch) is None
    assert ips_target_size(patch, 10)==10
    assert ips_target_size(patch + b'\0\0\2', 10)==2
    for invalid in [b'PATCH', patch[:-1], patch + b'x', b'PATCH\0\0\0\0\0\0\0\0EOF']:
        with pytest.raises(ValueError):
            ips_target_size(invalid)


@pytest.mark.parametrize('separate_evidence_url',[False,True])
def test_ips_source_hash_can_come_from_immutable_creator_tag_file(tmp_path,separate_evidence_url):
    import hashlib
    game,base,release,routes=setup(tmp_path)
    game.update(format='ips',source_sha1_path='roms.sha1',source_sha1_pattern=r'^([a-f0-9]{40}) \*source\.gbc$',asset_pattern=r'test\.ips')
    evidence_url='https://raw.githubusercontent.com/creator/test/v2.0/roms.sha1'
    if separate_evidence_url:
        game.pop('source_sha1_path')
        evidence_url='https://raw.githubusercontent.com/creator/bases/main/roms.sha1'
        game['source_evidence_url']=evidence_url
    base['sha1']='a'*40
    patch=b'PATCHEOF'
    asset=release['assets'][0]
    asset.update(name='test.ips',size=len(patch),digest='sha256:'+hashlib.sha256(patch).hexdigest(),
                 browser_download_url=asset['browser_download_url'].replace('.bps','.ips'))
    routes.update({asset['browser_download_url']:(200,patch),
        'https://api.github.com/repos/creator/test/releases?per_page=10':(200,json.dumps([release])),
        evidence_url:(200,base['sha1']+' *source.gbc\n')})
    assert DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base).data['versions'][0]['verified']
    routes[evidence_url]=(200,'b'*40+' *source.gbc\n')
    with pytest.raises(HttpError):
        DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)
