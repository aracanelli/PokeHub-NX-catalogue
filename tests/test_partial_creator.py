import json

from conftest import make_http
from test_developer import setup
from pokehub_catalogue.http import HttpError
from pokehub_catalogue.providers import FetchContext
from pokehub_catalogue.providers.developer import DeveloperProvider
from pokehub_catalogue.publish import build


def test_one_creator_outage_keeps_its_history_and_does_not_block_other_updates(tmp_path):
    game,base,_,routes=setup(tmp_path)
    raw=DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)),game,base)
    game['base_rom']='pokemon-emerald-usa'
    other={**game,'id':'another','title':'Another Hack'}
    data=tmp_path/'data'; data.mkdir()
    (data/'developers.json').write_text(json.dumps([game,other]))
    (data/'base_roms.json').write_text(json.dumps({'schema':1,'roms':[{
        'id':'pokemon-emerald-usa','game':'pokemon-emerald','name':'Synthetic base','platform':'gba',
        'sha1':'a'*40,'size':16,'crc32':'12345678','verified':False}]}))
    class Creator(DeveloperProvider):
        fail=False
        def fetch_game(self,ctx,cfg,base):
            if self.fail and cfg['id']=='test':raise HttpError('synthetic outage')
            result=super().fetch_game(ctx,cfg,base)
            if self.fail:
                result.data['versions'][0]['version']='2.1'
            return result
    provider=Creator()
    out=tmp_path/'dist'
    build(out=out,previous=None,data_dir=data,provider_ids=['developer'],http=make_http(routes),providers={'developer':provider})
    old_manifest=json.loads((out/'catalogue/v1/manifest.json').read_text())
    provider.fail=True
    build(out=out,previous=str(out),data_dir=data,provider_ids=['developer'],http=make_http(routes),providers={'developer':provider})
    manifest=json.loads((out/'catalogue/v1/manifest.json').read_text())
    status=next(p for p in manifest['providers'] if p['id']=='developer')
    assert status['status']=='partial' and status['failed_games']==['test']
    assert status['last_success']==old_manifest['providers'][0]['last_success']
    games={g['id']:g for g in json.loads((out/'catalogue/v1/index.json').read_text())['games']}
    assert games['test']['latest']=='2.0'
    assert games['another']['latest']=='2.1'
