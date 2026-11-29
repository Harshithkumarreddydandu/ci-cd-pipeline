import tempfile
import json
import subprocess
import sys
import unittest
from pathlib import Path
import yaml
from scripts.update_images import update

class ImagePromotionTests(unittest.TestCase):
    def test_invalid_release_options_do_not_modify_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'kustomization.yaml'
            target.write_text(Path('deploy/overlays/staging/kustomization.yaml').read_text())
            before = target.read_text()
            record = Path(directory) / 'release.json'
            for options in (
                ['--tag', 'a' * 40, '--release-record', str(record)],
                ['--tag', 'a' * 40, '--digest-directory', directory],
                ['--digest-directory', directory, '--release-record', str(record)],
                ['--tag', 'a' * 40, '--source-commit', 'invalid'],
            ):
                result = subprocess.run(
                    [sys.executable, '-m', 'scripts.update_images', '--repository', 'example/orbit',
                     '--manifest', str(target), *options], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(target.read_text(), before)
                self.assertFalse(record.exists())

    def test_mixed_commit_artifacts_do_not_modify_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'kustomization.yaml'
            target.write_text(Path('deploy/overlays/staging/kustomization.yaml').read_text())
            before = target.read_text()
            for service in ('gateway', 'catalog', 'orders', 'worker'):
                (Path(directory) / f'image-{service}.json').write_text(json.dumps({
                    'service': service, 'digest': 'sha256:' + 'b' * 64,
                    'source_commit': ('c' if service == 'worker' else 'a') * 40}))
            result = subprocess.run(
                [sys.executable, '-m', 'scripts.update_images', '--repository', 'example/orbit',
                 '--manifest', str(target), '--digest-directory', directory, '--source-commit', 'a' * 40],
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn('Every image record must match', result.stderr)
            self.assertEqual(target.read_text(), before)

    def test_duplicate_service_is_rejected_without_changing_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'kustomization.yaml'
            config = yaml.safe_load(Path('deploy/overlays/production/kustomization.yaml').read_text())
            config['images'].append(dict(config['images'][0]))
            target.write_text(yaml.safe_dump(config))
            before = target.read_text()
            with self.assertRaisesRegex(ValueError, 'exactly the supported service images'):
                update(target, 'example/orbit', 'a' * 40)
            self.assertEqual(before, target.read_text())

    def test_updates_both_images_and_retains_manifests(self):
        source=Path('deploy/overlays/production/kustomization.yaml')
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'kustomization.yaml'
            target.write_text(source.read_text())
            before=yaml.safe_load(target.read_text())
            update(target,'example/orbit','a'*40)
            after=yaml.safe_load(target.read_text())
        self.assertEqual(before['resources'],after['resources'])
        self.assertEqual(before['patches'],after['patches'])
        self.assertEqual({i['newName'] for i in after['images']},
                         {'ghcr.io/example/orbit-gateway','ghcr.io/example/orbit-catalog','ghcr.io/example/orbit-orders','ghcr.io/example/orbit-worker'})
        self.assertTrue(all(i['newTag']=='a'*40 for i in after['images']))

    def test_rejects_untrusted_repository_or_mutable_tag(self):
        for repository,tag in [('OWNER/repo','a'*40),('example/orbit','latest')]:
            with self.assertRaises(ValueError):
                update(Path('/unused'),repository,tag)

    def test_promotes_all_digests_without_mutable_tags(self):
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'kustomization.yaml'
            target.write_text(Path('deploy/overlays/production/kustomization.yaml').read_text())
            digests={service:'sha256:'+'b'*64 for service in ('gateway','catalog','orders','worker')}
            update(target,'example/orbit',digests=digests)
            images=yaml.safe_load(target.read_text())['images']
            self.assertTrue(all('newTag' not in image and image['digest']=='sha256:'+'b'*64 for image in images))
            before=target.read_text()
            with self.assertRaises(ValueError):update(target,'example/orbit',digests={'gateway':'sha256:'+'b'*64})
            self.assertEqual(before,target.read_text())
