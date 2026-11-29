"""Capture the digest of the already-scanned image after registry publication."""
import json
import os
from pathlib import Path
import re
import subprocess

image = os.environ['IMAGE']
reference = subprocess.check_output(['docker','image','inspect','--format','{{index .RepoDigests 0}}',image],text=True).strip()
digest = reference.rsplit('@',1)[-1]
if not re.fullmatch(r'sha256:[0-9a-f]{64}',digest):
    raise ValueError('Registry publication did not yield a valid digest')
Path('artifacts').mkdir(exist_ok=True)
Path(f"artifacts/image-{os.environ['SERVICE']}.json").write_text(json.dumps({'service':os.environ['SERVICE'],'digest':digest,'source_commit':os.environ['GITHUB_SHA']})+'\n')
with open(os.environ['GITHUB_OUTPUT'],'a') as output:
    output.write('digest='+digest+'\n')
