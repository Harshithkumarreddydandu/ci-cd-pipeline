import tempfile
import unittest
from pathlib import Path
import yaml
from scripts.update_images import update

class ImagePromotionTests(unittest.TestCase):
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
