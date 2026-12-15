import hashlib
import html
import json

import pytest

from conftest import make_http
from test_developer import setup
from pokehub_catalogue.http import HttpError
from pokehub_catalogue.providers import FetchContext
from pokehub_catalogue.providers.developer import DeveloperProvider


@pytest.mark.parametrize('kind',['quetzal','secava','origin-heartgold'])
def test_curated_feed_binds_build_base_patch_and_output(tmp_path,kind):
    game,base,release,routes=setup(tmp_path)
    data=routes[release['assets'][0]['browser_download_url']][1]
    del game['repository']; base['sha1']='a'*40
    official='https://creator.example/patch/latest.json'
    game.update(discovery_url=official,manifest_format=kind,asset_pattern=r'test\.bps')
    digest=hashlib.sha256(data).hexdigest(); path='test.bps'
    if kind=='quetzal':
        game.update(build='official',language='en',source_sha256='b'*64)
        source={'crc':base['crc32'],'sourceBytes':16,'sourceSha256':'b'*64,
                'patchFiles':{'en':'test.bps'},'patchInfo':{'en':{'bytes':len(data),'sha256':digest,'targetSha256':'c'*64}},
                'outputCrc':{'en':'abcdef01'}}
        doc={'2.0':{'builds':[{'id':'official','sources':[source]}]}}
        body='<main data-catalog="'+html.escape(json.dumps(doc),quote=True)+'">'
    elif kind=='secava':
        game.update(project='translation',release_id_pattern=r'translation-v[0-9]+',
                    asset_pattern=r'[a-f0-9]{64}\.bps',languages=['es'],variant_id='spanish',variant_label='Spanish translation')
        path='patches/'+digest+'.bps'
        source={'size':16,'hashes':{'sha1':base['sha1'],'crc32':base['crc32']}}
        doc={'projects':[{'id':'translation','releases':[{'id':'translation-v2','version':'v2.0','format':'bps','bases':[source],
             'patch':{'path':path,'sha256':digest,'size':len(data)},
             'output':{'size':32,'hashes':{'crc32':'abcdef01','sha1':'c'*40}}}]}]}
        body=json.dumps(doc)
    else:
        game.update(format='xdelta',asset_pattern=r'test\.xdelta',base_evidence_url='https://creator.example/base',
                    source_crc32_pattern=r'Base CRC: ([a-f0-9]{8})',channel='prerelease')
        delta=b'\x20\x00\x20\x02\x00'+b'X'*32+b'\x01\x20'
        data=b'\xd6\xc3\xc4\x00\x00\x00'+bytes([len(delta)])+delta
        path='test.xdelta'
        doc={'available':True,'tag':'v2.0','file':path,'size':len(data),'patched_sha1':'c'*40}
        body=json.dumps(doc)
        routes[game['base_evidence_url']]=(200,'Base CRC: '+base['crc32'])
    routes[official]=(200,body)
    routes['https://creator.example/patch/'+path]=(200,data)
    raw=DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)
    version=raw.data['versions'][0]; install=version['variants'][0]['install']
    assert version['version']=='2.0' and install['output_size']==32
    assert install['steps'][0]['sha256']==hashlib.sha256(data).hexdigest()
    if kind=='secava':
        assert raw.data['languages']==['es'] and version['variants'][0]['id']=='spanish'
    base['crc32']='00000000'
    with pytest.raises(HttpError,match='base'):
        DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)


def test_ips_exact_creator_revision_label_maps_only_to_reviewed_sha1(tmp_path):
    game,base,release,routes=setup(tmp_path)
    base['sha1']='a'*40
    game.update(format='ips',asset_pattern=r'test\.ips',source_label_pattern=r'^Base: Test USA revision 1\.1$',
                source_evidence_url='https://raw.githubusercontent.com/creator/test/main/README.md',source_label_sha1='a'*40)
    patch=b'PATCHEOF'
    asset=release['assets'][0]; asset.update(name='test.ips',size=len(patch),digest='sha256:'+hashlib.sha256(patch).hexdigest(),
                                         browser_download_url=asset['browser_download_url'].replace('test.bps','test.ips'))
    routes[asset['browser_download_url']]=(200,patch)
    routes[game['source_evidence_url']]=(200,'Base: Test USA revision 1.1')
    api='https://api.github.com/repos/creator/test/releases?per_page=10'
    routes[api]=(200,json.dumps([release]))
    assert DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base).data['versions'][0]['verified']
    routes[game['source_evidence_url']]=(200,'Base: Test USA revision 1.0')
    with pytest.raises(HttpError,match='base'):
        DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)
