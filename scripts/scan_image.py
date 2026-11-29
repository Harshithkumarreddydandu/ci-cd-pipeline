"""Use the same digest-pinned Trivy scanner locally and in GitHub Actions."""
import argparse
import json
from pathlib import Path
import subprocess

# Official Trivy 0.76.2 multi-platform image; review release/advisories when updating.
SCANNER='aquasec/trivy@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb'
parser=argparse.ArgumentParser()
parser.add_argument('image')
parser.add_argument('--service',required=True,choices=['gateway','catalog','orders','worker'])
args=parser.parse_args()
Path('artifacts').mkdir(exist_ok=True)
command=['docker','run','--rm','-v','/var/run/docker.sock:/var/run/docker.sock',
         '-v','orbit-trivy-cache:/root/.cache/trivy',SCANNER,'image','--timeout','10m','--scanners','vuln']
with Path(f'artifacts/sbom-{args.service}.json').open('w') as output:
    subprocess.run(command+['--format','cyclonedx',args.image],stdout=output,check=True)
report=Path(f'artifacts/trivy-{args.service}.json')
with report.open('w') as output:
    scan=subprocess.run(command+['--severity','HIGH,CRITICAL','--exit-code','1','--format','json',args.image],stdout=output)
if scan.returncode:
    print('Image security gate failed. Inspect '+str(report))
else:
    print('Image security gate passed. SBOM and vulnerability report are in artifacts/.')
raise SystemExit(scan.returncode)
