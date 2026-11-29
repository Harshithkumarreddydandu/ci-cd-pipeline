import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts.record_image import main, published_digest


class PublishedDigestTests(unittest.TestCase):
    def test_record_and_workflow_output_use_selected_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            previous = Path.cwd()
            try:
                os.chdir(directory)
                output = Path(directory) / 'output'
                commit, digest = 'a' * 40, 'sha256:' + 'b' * 64
                with patch.dict(os.environ, {'IMAGE': 'ghcr.io/example/orbit-gateway:' + commit,
                                            'SERVICE': 'gateway', 'GITHUB_SHA': commit,
                                            'GITHUB_OUTPUT': str(output)}):
                    with patch('scripts.record_image.published_digest', return_value=digest):
                        main()
                self.assertEqual(json.loads(Path('artifacts/image-gateway.json').read_text()),
                                 {'service': 'gateway', 'digest': digest, 'source_commit': commit})
                self.assertEqual(output.read_text(), 'digest=' + digest + '\n')
                self.assertFalse(Path('artifacts/image-gateway.tmp').exists())
            finally:
                os.chdir(previous)

    def test_selects_exact_repository_instead_of_first_digest(self):
        digest = 'sha256:' + 'b' * 64
        references = ['ghcr.io/other/image@sha256:' + 'a' * 64,
                      'ghcr.io/example/orbit-gateway@' + digest]
        with patch('scripts.record_image.subprocess.check_output', return_value=json.dumps(references)):
            self.assertEqual(published_digest('ghcr.io/example/orbit-gateway:' + 'c' * 40), digest)

    def test_rejects_missing_malformed_or_ambiguous_digest(self):
        prefix = 'ghcr.io/example/orbit-gateway@'
        for references in (None, [], ['ghcr.io/other/image@sha256:' + 'a' * 64],
                           [prefix + 'invalid'], [prefix + 'sha256:' + 'a' * 64, prefix + 'sha256:' + 'b' * 64]):
            with self.subTest(references=references):
                with patch('scripts.record_image.subprocess.check_output', return_value=json.dumps(references)):
                    with self.assertRaises(ValueError):
                        published_digest('ghcr.io/example/orbit-gateway:' + 'c' * 40)
