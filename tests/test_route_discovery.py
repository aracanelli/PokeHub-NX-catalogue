import hashlib
import io
import json
import zipfile

import pytest

from conftest import make_http
from test_developer import setup
from pokehub_catalogue.http import HttpError
from pokehub_catalogue.model import RawGame, canonical_base_game
from pokehub_catalogue.merge import merge
from pokehub_catalogue.providers import FetchContext
from pokehub_catalogue.providers.developer import DeveloperProvider


def test_repository_files_discover_version_and_validate_git_blob(tmp_path):
    game, base, release, routes = setup(tmp_path)
    patch = routes[release['assets'][0]['browser_download_url']][1]
    game.update(directory='patches', ref='master', file_pattern=r'test-v(?P<version>[0-9.]+)\.bps',
                asset_pattern=r'test-v[0-9.]+\.bps')
    url='https://raw.githubusercontent.com/creator/test/master/patches/test-v2.1.bps'
    entry={'type':'file','name':'test-v2.1.bps','size':len(patch),'download_url':url,
           'html_url':'https://github.com/creator/test/blob/master/patches/test-v2.1.bps',
           'sha':hashlib.sha1(b'blob '+str(len(patch)).encode()+b'\0'+patch).hexdigest()}
    api='https://api.github.com/repos/creator/test/contents/patches?ref=master'
    routes.update({api:(200,json.dumps([entry])),url:(200,patch)})
    raw=DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)
    assert raw.data['versions'][0]['version']=='2.1'
    assert raw.data['versions'][0]['variants'][0]['install']['output_crc32']=='abcdef01'
    entry['sha']='0'*40
    routes[api]=(200,json.dumps([entry]))
    with pytest.raises(HttpError,match='changed since'):
        DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)


def test_web_versions_select_corresponding_patch_member_from_shared_zip(tmp_path):
    game, base, release, routes = setup(tmp_path)
    patch = routes[release['assets'][0]['browser_download_url']][1]
    del game['repository']
    game.update(discovery_url='https://creator.example/patcher/', download_url='patches.zip',
                download_pattern=r'test-v(?P<version>[0-9.]+)\.bps', asset_pattern=r'patches\.zip',
                archive_member_template='test-v{version}.bps')
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as z:
        z.writestr('test-v2.0.bps',patch)
        z.writestr('test-v2.1.bps',patch)
    routes.update({'https://creator.example/patcher/':(200,'test-v2.0.bps test-v2.1.bps'),
                   'https://creator.example/patcher/patches.zip':(200,buf.getvalue())})
    raw=DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)
    version=raw.data['versions'][0]
    assert version['version']=='2.1'
    assert [v['version'] for v in raw.data['versions']]==['2.1','2.0']
    assert version['variants'][0]['install']['steps'][0]['archive_member']=='test-v2.1.bps'


def test_upstream_channel_keeps_beta_label_and_respects_prerelease_flag(tmp_path):
    game, base, release, routes=setup(tmp_path)
    game.update(version_pattern=r'(beta-[0-9]+)',channel_source='github')
    old=release['assets'][0]['browser_download_url']
    url=old.replace('v2.0','beta-33')
    routes[url]=routes[old]
    release.update(tag_name='beta-33',prerelease=False)
    release['assets'][0]['browser_download_url']=url
    api='https://api.github.com/repos/creator/test/releases?per_page=10'
    for prerelease in (False,True):
        release['prerelease']=prerelease
        routes[api]=(200,json.dumps([release]))
        version=DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base).data['versions'][0]
        assert version['version']=='beta-33'
        assert version['channel']==('prerelease' if prerelease else 'stable')


@pytest.mark.parametrize('alias,expected', [('emerald','pokemon-emerald'),('Pokemon HeartGold USA','pokemon-heartgold'),
    ('pokemon-firered-v1-0-squirrels-clean-rom-required-for-patching','pokemon-firered'),
    ('Pokemon Emerald Enhanced','pokemon-emerald-enhanced')])
def test_base_aliases_merge_only_reviewed_game_names(alias,expected):
    assert canonical_base_game(alias)==expected
    if expected=='pokemon-emerald-enhanced':return
    game=lambda base: {'title':'Same Hack','platform':'gba','base_game':base}
    raws=[RawGame('developer','official',None,game(expected)),RawGame('pokesmith','metadata',None,game(alias))]
    assert len(merge(raws))==1


def test_creator_cdn_requires_explicit_host_allowlist(tmp_path):
    game,base,release,routes=setup(tmp_path)
    patch=routes[release['assets'][0]['browser_download_url']][1]
    del game['repository']
    game.update(discovery_url='https://creator.example/',download_pattern=r'test-v(?P<version>[0-9.]+)',
                download_url='https://cdn.creator.example/test.bps')
    routes.update({'https://creator.example/':(200,'test-v2.0'),
                   game['download_url']:(200,patch)})
    with pytest.raises(HttpError,match='curated host'):
        DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)
    game['download_hosts']=['cdn.creator.example']
    assert DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base).data['versions'][0]['verified']


def test_nullable_sha1_requires_crc_and_exact_size():
    from pokehub_catalogue.publish import validate,ValidationError
    rom={'id':'derived-base','name':'Creator hack release','game':'hack','platform':'gba',
         'sha1':None,'crc32':'12345678','size':32,'verified':False}
    doc={'schema':1,'roms':[rom]}
    validate('base_roms',doc,'synthetic derived base')
    for field in ('crc32','size'):
        bad={'schema':1,'roms':[{**rom,field:None}]}
        with pytest.raises(ValidationError):
            validate('base_roms',bad,'invalid derived base')


def test_creator_json_manifest_binds_base_download_and_output_hashes(tmp_path):
    game,base,release,routes=setup(tmp_path)
    patch=routes[release['assets'][0]['browser_download_url']][1]
    base['sha1']='a'*40
    del game['repository']
    game.update(discovery_url='https://creator.example/latest.json',manifest_format='base-rom-patch',
                asset_pattern=r'test-v[0-9.]+\.bps',asset_template='test-v{version}.bps')
    doc={'version':'2.0','date':'2026-12-14','base':{'sha1':base['sha1'],'crc32':base['crc32'],'size':base['size']},
         'patch':{'file':'test-v2.0.bps','size':len(patch),'sha256':hashlib.sha256(patch).hexdigest()},
         'rom':{'crc32':'abcdef01','size':32,'sha1':'b'*40,'sha256':'c'*64}}
    routes['https://creator.example/test-v2.0.bps']=(200,patch)
    routes[game['discovery_url']]=(200,json.dumps(doc))
    raw=DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)
    install=raw.data['versions'][0]['variants'][0]['install']
    assert install['output_sha1']=='b'*40 and install['output_sha256']=='c'*64
    doc['rom']['crc32']='00000000'
    routes[game['discovery_url']]=(200,json.dumps(doc))
    with pytest.raises(HttpError,match='target disagrees'):
        DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)
    doc['version']='2.1'
    routes[game['discovery_url']]=(200,json.dumps(doc))
    with pytest.raises(HttpError,match='filename disagrees'):
        DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)


def test_reviewed_source_correction_does_not_rewrite_other_hacks_or_original_inputs():
    official=RawGame('developer','shin',None,{'title':'Shin Pokemon Red/Blue/Green','platform':'gbc','base_game':'pokemon-red'})
    metadata=RawGame('pokepatched','shin',None,{'title':'Shin Pokemon Red/Blue/Green','platform':'gbc','base_game':'pokemon-firered'})
    assert len(merge([official,metadata]))==2
    overrides={'source_fields':{'pokepatched:shin':{'base_game':'pokemon-red'}}}
    assert len(merge([official,metadata],overrides))==1
    assert metadata.data['base_game']=='pokemon-firered'
