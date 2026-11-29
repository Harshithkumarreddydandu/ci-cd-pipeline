"""Capture the digest for the exact repository of the already-scanned image."""
import json
import os
from pathlib import Path
import re
import subprocess


def published_digest(image):
    # A local image can have digests for several repositories; their order is arbitrary.
    repository = image.rsplit(':', 1)[0]
    references = json.loads(subprocess.check_output(
        ['docker', 'image', 'inspect', '--format', '{{json .RepoDigests}}', image], text=True))
    matches = set()
    for reference in references or []:
        name, separator, digest = reference.partition('@')
        if name == repository and separator and re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
            matches.add(digest)
    if len(matches) != 1:
        raise ValueError('Registry publication must yield exactly one digest for ' + repository)
    return matches.pop()


def main():
    image, service, commit = os.environ['IMAGE'], os.environ['SERVICE'], os.environ['GITHUB_SHA']
    if service not in {'gateway', 'catalog', 'orders', 'worker'}:
        raise ValueError('Unsupported service')
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Source commit must be a full Git commit SHA')
    if not re.fullmatch(r'ghcr\.io/[a-z0-9_.-]+/[a-z0-9_.-]+:' + commit, image):
        raise ValueError('Expected a GHCR image tagged with the source commit')
    digest = published_digest(image)
    Path('artifacts').mkdir(exist_ok=True)
    target = Path(f'artifacts/image-{service}.json')
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps({'service': service, 'digest': digest, 'source_commit': commit}) + '\n')
    temporary.replace(target)
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write('digest=' + digest + '\n')


if __name__ == '__main__':
    main()
