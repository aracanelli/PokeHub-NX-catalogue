import json

from pokehub_catalogue.model import RawGame
from pokehub_catalogue.providers import Provider
from pokehub_catalogue.providers.manual import ManualProvider
from pokehub_catalogue.publish import build
from test_publish import load, synthetic_patch_game


def test_manual_seed_does_not_mask_a_new_discovered_patch(tmp_path,data_dir):
    routes=json.loads((data_dir/'developers.json').read_text())
    (data_dir/'developers.json').write_text(json.dumps([g for g in routes if g['id']=='radical-red']))
    game=synthetic_patch_game(data_dir)
    game['versions'][0].update(version='synthetic-next',verified=True)
    class Creator(Provider):
        id,reliability,network='developer',80,True
        def fetch(self,ctx):
            return [RawGame(self.id,'radical-red','https://patch.example/',game,pinned_id='radical-red')]
    out=tmp_path/'dist'
    build(out=out,previous=None,data_dir=data_dir,provider_ids=['manual','developer'],
          providers={'manual':ManualProvider(),'developer':Creator()})
    row=next(g for g in load(out,'index.json')['games'] if g['id']=='radical-red')
    assert row['latest']=='synthetic-next' and row['installable']
    assert load(out,'games/radical-red.json')['provenance']['versions']=='developer'
