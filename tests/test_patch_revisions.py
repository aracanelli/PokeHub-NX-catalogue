import hashlib
import json
import struct
import zlib

from conftest import make_http
from test_developer import setup
from pokehub_catalogue.providers import FetchContext
from pokehub_catalogue.providers.developer import DeveloperProvider
from pokehub_catalogue.versioning import update_available


def test_mutable_unnumbered_release_tracks_patch_changes_and_preserves_identification(tmp_path):
    game,base,release,routes=setup(tmp_path)
    game.update(version_pattern=r'(release)',version_source='patch-sha256')
    api='https://api.github.com/repos/creator/test/releases?per_page=10'
    old_url=release['assets'][0]['browser_download_url']
    url=old_url.replace('v2.0','release')
    routes[url]=routes[old_url]
    release.update(tag_name='release',html_url=release['html_url'].replace('v2.0','release'))
    asset=release['assets'][0]; asset['browser_download_url']=url
    routes[api]=(200,json.dumps([release]))
    first=DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)
    first_version=first.data['versions'][0]
    assert first_version['version']=='patch-sha256-'+hashlib.sha256(routes[url][1]).hexdigest()
    assert first_version['channel']=='stable'
    assert 'checksum-based patch revision' in first_version['notes']
    previous={'test':{**first.data,'provenance':{'versions':'developer'},
                      'sources':[{'provider':'developer','external_id':'test'}]}}
    unchanged_http=make_http(routes)
    unchanged=DeveloperProvider().fetch_game(FetchContext(http=unchanged_http,previous=previous),game,base)
    assert len(unchanged.data['versions'])==1
    assert update_available(unchanged.data['versions'],first_version['version']) is False
    assert not any('/releases/download/' in u for u,_ in unchanged_http.net.calls)
    # Same release tag and URL, genuinely different synthetic patch and target fingerprint.
    body=bytearray(routes[url][1]); body[-8:-4]=struct.pack('<I',0xaabbccdd)
    body[-4:]=struct.pack('<I',zlib.crc32(body[:-4]))
    routes[url]=(200,bytes(body))
    del asset['digest']  # A creator need not publish a digest: bytes are rehashed on every refresh.
    routes[api]=(200,json.dumps([release]))
    fresh=DeveloperProvider().fetch_game(FetchContext(http=make_http(routes),previous=previous),game,base)
    versions=fresh.data['versions']
    assert len(versions)==2 and versions[0]['version']!=first_version['version']
    assert versions[1]['variants']==first_version['variants']
    assert versions[0]['variants'][0]['install']['output_crc32']=='aabbccdd'
    assert update_available(versions,first_version['version']) is True
    assert update_available(versions,versions[0]['version']) is False
