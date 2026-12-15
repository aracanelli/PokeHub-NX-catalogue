"""Reviewed patcher manifest adapters; URLs and source identities stay fail-closed."""
import html
import json
import re
from urllib.parse import urljoin, urlsplit

from ..http import HttpError


def creator_url(game, official, path):
    url = urljoin(official, path)
    hosts = {urlsplit(official).netloc.lower(), *game.get('download_hosts', [])}
    if urlsplit(url).scheme != 'https' or urlsplit(url).netloc.lower() not in hosts:
        raise HttpError('creator download left its curated host')
    return url


def source_matches(declared, base):
    return (declared.get('sha1') == base.get('sha1') and declared.get('crc32') == base.get('crc32')
            and declared.get('size') == base.get('size'))


def release(game, official, version, file, size, digest=None, target=None, date=None, notes=''):
    url=creator_url(game, official, file)
    asset={'name':urlsplit(url).path.rsplit('/',1)[-1], 'size':size, 'browser_download_url':url}
    if digest:
        if not re.fullmatch(r'[0-9a-f]{64}',digest):raise HttpError('invalid creator patch digest')
        asset['digest']='sha256:'+digest
    return {'tag_name':version, 'html_url':official, 'published_at':date, 'body':notes,
            'declared_output':target, 'assets':[asset]}


def manifest_releases(game, base, response, http):
    official=game['discovery_url']; kind=game['manifest_format']
    if kind=='quetzal':
        match=re.search(r'data-catalog="([^"]+)"',response.text())
        if not match:raise HttpError('Quetzal patch catalogue missing')
        doc=json.loads(html.unescape(match.group(1))); out=[]
        for version, entry in doc.items():
            builds=[b for b in entry['builds'] if b['id']==game['build']]
            if len(builds)!=1:raise HttpError('ambiguous Quetzal build')
            sources=[s for s in builds[0]['sources'] if s['crc'].lower()==base['crc32'] and s['sourceBytes']==base['size']
                     and s['sourceSha256']==game['source_sha256']]
            if len(sources)!=1:raise HttpError('Quetzal base fingerprint mismatch')
            src=sources[0]; lang=game['language']; patch=src['patchInfo'][lang]
            out.append(release(game,official,version,src['patchFiles'][lang],patch['bytes'],patch['sha256'],
                {'crc32':src['outputCrc'][lang].lower(),'sha256':patch['targetSha256']},entry.get('releaseDate')))
        return out
    doc=json.loads(response.body)
    if kind=='origin-heartgold':
        evidence=http.get(game['base_evidence_url'])
        declared=re.findall(game['source_crc32_pattern'],evidence.text(),re.I)
        if evidence.status!=200 or len(declared)!=1 or declared[0].lower()!=base['crc32']:
            raise HttpError('Origin HeartGold base evidence changed')
        if not doc.get('available'):raise HttpError('Origin HeartGold patch unavailable')
        return [release(game,official,doc['tag'],doc['file'],doc['size'],target={'sha1':doc['patched_sha1']})]
    if kind=='secava':
        projects=[p for p in doc['projects'] if p['id']==game['project']]
        if len(projects)!=1:raise HttpError('translator project missing or ambiguous')
        out=[]
        for item in projects[0]['releases']:
            if not re.fullmatch(game['release_id_pattern'],item['id']):continue
            if item['format'] not in ('bps','ups'):raise HttpError('unsupported translator patch format')
            bases=[{'size':b['size'],**b['hashes']} for b in item['bases']]
            if not any(source_matches(b,base) for b in bases):raise HttpError('translator base fingerprint mismatch')
            patch=item['patch']
            if patch.get('parts'):raise HttpError('multipart translator patch unsupported')
            if not patch['path'].startswith('patches/'+patch['sha256']+'.'):
                raise HttpError('translator path does not bind patch digest')
            output=item['output']
            out.append(release(game,official,item['version'],patch['path'],patch['size'],patch['sha256'],
                {'size':output['size'],**output['hashes']},item.get('publishedAt'),item.get('instructions','')))
        return out
    raise HttpError('unsupported creator manifest')
