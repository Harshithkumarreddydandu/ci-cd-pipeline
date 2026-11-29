"""Atomically promote a complete, validated set of scanned image references."""
import argparse
import json
from pathlib import Path
import re
import yaml

from app.config import SERVICES


def update(path, repository, tag=None, digests=None):
    if not re.fullmatch(r'[a-z0-9_.-]+/[a-z0-9_.-]+', repository):
        raise ValueError('Expected a lowercase owner/repository')
    if digests is not None:
        if set(digests) != SERVICES or any(not re.fullmatch(r'sha256:[0-9a-f]{64}', value) for value in digests.values()):
            raise ValueError('Supply a valid immutable digest for every service')
    elif not tag or not re.fullmatch(r'[0-9a-f]{40}', tag):
        raise ValueError('Image version must be a full Git commit SHA')
    config = yaml.safe_load(path.read_text())
    if len(config['images']) != len(SERVICES) or {image['name'] for image in config['images']} != {'orbit-' + s for s in SERVICES}:
        raise ValueError('Manifest must contain exactly the supported service images')
    for image in config['images']:
        service = image['name'].removeprefix('orbit-')
        image['newName'] = f'ghcr.io/{repository}-{service}'
        if digests is not None:
            image.pop('newTag', None)
            image['digest'] = digests[service]
        else:
            image.pop('digest', None)
            image['newTag'] = tag
    temporary = path.with_suffix('.tmp')
    temporary.write_text(yaml.safe_dump(config, sort_keys=False))
    temporary.replace(path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--repository', required=True)
    versions = parser.add_mutually_exclusive_group(required=True)
    versions.add_argument('--tag')
    versions.add_argument('--digest-directory', type=Path)
    parser.add_argument('--source-commit')
    parser.add_argument('--release-record', type=Path)
    parser.add_argument('--manifest', type=Path, default=Path('deploy/overlays/production/kustomization.yaml'))
    args = parser.parse_args()
    if args.release_record and not args.digest_directory:
        parser.error('--release-record requires --digest-directory')
    if args.source_commit and not re.fullmatch(r'[0-9a-f]{40}', args.source_commit):
        parser.error('--source-commit must be a full Git commit SHA')
    if args.release_record and not args.source_commit:
        parser.error('--release-record requires --source-commit')
    digests = None
    if args.digest_directory:
        records = [json.loads(p.read_text()) for p in args.digest_directory.glob('image-*.json')]
        if len(records) != len(SERVICES) or len({r['service'] for r in records}) != len(SERVICES):
            parser.error('Expected one digest record per service')
        digests = {r['service']: r['digest'] for r in records}
        if args.source_commit and any(r.get('source_commit') != args.source_commit for r in records):
            parser.error('Every image record must match the source commit')
    update(args.manifest, args.repository, args.tag, digests)

    if args.release_record:
        from scripts.promote import image_set
        args.release_record.parent.mkdir(parents=True,exist_ok=True)
        args.release_record.write_text(json.dumps({'source_commit':args.source_commit,'images':image_set(yaml.safe_load(args.manifest.read_text()))},indent=2)+'\n')
