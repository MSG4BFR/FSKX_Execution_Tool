"""The JSON API for programs: list the local models, start a run. The run itself is stubbed (it needs Docker)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import server

MODEL_ID = '84a1aaa7-9ffa-4870-ac4f-c762a4ae73a9'
FILE = 'CFU data model__84a1aaa7.fskx'
INFO = {'scenarios': ['defaultSimulation'], 'fields': [{'id': 'T'}, {'id': 't'}]}


class JsonRunApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        models = Path(tmp.name)
        (models / FILE).write_bytes(b'PK')
        (models / 'own model.fskx').write_bytes(b'PK')
        for module, name, value in [(server.engine, 'MODELS_DIR', str(models)),
                                    (server.repo, 'MODELS_DIR', str(models))]:
            previous = getattr(module, name)
            setattr(module, name, value)
            self.addCleanup(setattr, module, name, previous)
        self.client = server.app.test_client()

    def post(self, body):
        return self.client.post('/api/v1/run', data=json.dumps(body), content_type='application/json')

    def test_models_list_the_files_with_their_id_prefix(self):
        data = self.client.get('/api/v1/models').get_json()
        self.assertEqual(data, [{'fskx': FILE, 'id8': '84a1aaa7'}, {'fskx': 'own model.fskx', 'id8': None}])

    def test_a_run_starts_for_a_rakip_model_id_with_only_the_given_values(self):
        with patch.object(server.engine, 'model_info', return_value=INFO), \
                patch.object(server.threading, 'Thread') as thread:
            r = self.post({'model_id': MODEL_ID, 'parameters': {'T': 8, 't': '24'}})
        self.assertEqual(r.status_code, 202)
        job_id = r.get_json()['job_id']
        self.assertEqual(server.JOBS[job_id]['fskx'], FILE)
        args = thread.call_args.kwargs['args']
        self.assertEqual(args[1:], (FILE, None, {'T': '8', 't': '24'}))  # values as text, like the form
        thread.return_value.start.assert_called_once()

    def test_a_file_name_works_too(self):
        with patch.object(server.engine, 'model_info', return_value=INFO), patch.object(server.threading, 'Thread'):
            self.assertEqual(self.post({'fskx': 'own model.fskx'}).status_code, 202)

    def test_unknown_model_is_404_and_bad_bodies_are_400(self):
        self.assertEqual(self.post({'model_id': '00000000-0000-0000-0000-000000000000'}).status_code, 404)
        self.assertEqual(self.post({'fskx': '../etc/passwd'}).status_code, 404)
        self.assertEqual(self.client.post('/api/v1/run', data='nope', content_type='application/json').status_code, 400)
        with patch.object(server.engine, 'model_info', return_value=INFO):
            self.assertEqual(self.post({'model_id': MODEL_ID, 'parameters': [1]}).status_code, 400)
            r = self.post({'model_id': MODEL_ID, 'parameters': {'nope': 1}})
        self.assertEqual(r.status_code, 400)
        self.assertIn('nope', r.get_json()['error'])


if __name__ == '__main__':
    unittest.main()
