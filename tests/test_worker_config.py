"""Offline tests for main/Worker model settings and portable deployment files."""
import dataclasses
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PORTABLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PORTABLE))
from brain import config  # noqa: E402


MAIN = {
    'OPENAI_BASE_URL': 'http://gateway.test:8000/v1',
    'OPENAI_MODEL': 'main-model',
    'OPENAI_API_KEY': 'main-secret-key',
    'MODEL_TIMEOUT': '90',
}


def load(dotenv='', environ=None):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / '.env').write_text(dotenv, encoding='utf-8')
        environment = dict(environ or {})
        with patch.dict(os.environ, environment, clear=True):
            result = config.load(root)
        return result


class WorkerDataclassTests(unittest.TestCase):
    def test_field_order_and_secret_repr(self):
        self.assertEqual(
            [field.name for field in dataclasses.fields(config.Worker)],
            ['id', 'name', 'description', 'model', 'base_url', 'api_key', 'timeout'],
        )
        field = next(f for f in dataclasses.fields(config.Worker) if f.name == 'api_key')
        self.assertFalse(field.repr)
        secret = 'worker-secret-not-in-repr'
        worker = config.Worker(
            'review', 'Reviewer', 'Independent review', 'review-model',
            'http://review.test/v1', secret, 30,
        )
        self.assertEqual(worker.api_key, secret)
        self.assertNotIn(secret, repr(worker))
        self.assertEqual(config.Config(data=Path('data')).workers, ())


class WorkerLoadingTests(unittest.TestCase):
    def test_empty_workers_by_default_and_original_main_fields(self):
        cfg = load('', MAIN)
        self.assertEqual(cfg.workers, ())
        self.assertIsInstance(cfg.workers, tuple)
        self.assertEqual((cfg.base_url, cfg.model, cfg.api_key, cfg.timeout),
                         ('http://gateway.test:8000/v1', 'main-model', 'main-secret-key', 90))
        self.assertNotIn('main-secret-key', repr(cfg))

        no_key = dict(MAIN)
        no_key.pop('OPENAI_API_KEY')
        no_key['WORKER_REVIEW_MODEL'] = 'review-model'
        cfg = load('', no_key)
        self.assertEqual(cfg.api_key, '')
        self.assertEqual(cfg.workers[0].api_key, '')

    def test_auto_detects_only_nonempty_valid_ids_in_stable_sorted_order(self):
        longest_ok = 'A' + 'B' * 23
        too_long = 'A' + 'B' * 24
        dotenv = '\n'.join([
            'WORKER_Z9_MODEL=z-model',
            'WORKER_ALPHA_MODEL=alpha-model',
            'WORKER_A_MODEL=a-model',
            'WORKER_C2_MODEL=code-model',
            'WORKER_REVIEW_MODEL=from-file',
            'WORKER_REVIEW_NAME=From File',
            'WORKER_REVIEW_DESCRIPTION="Independent review"',
            'WORKER_%s_MODEL=longest-valid' % longest_ok,
            'WORKER_AUTO_MODEL=ignored-auto',
            'WORKER_NONE_MODEL=ignored-none',
            'WORKER_ALL_MODEL=ignored-all',
            'WORKER_CHIEF_MODEL=ignored-chief',
            'WORKER_1BAD_MODEL=ignored-digit',
            'WORKER_two_MODEL=ignored-lower',
            'WORKER_ABC-D_MODEL=ignored-hyphen',
            'WORKER_%s_MODEL=ignored-too-long' % too_long,
            'WORKER__MODEL=ignored-empty-id',
            'WORKER_EMPTY_MODEL=',
            'WORKER_GHOST_NAME=ignored-without-model',
            'WORKER_GHOST_BASE_URL=ftp://invalid',
            'WORKER_GHOST_TIMEOUT=not-an-int',
            'WORKER_CODE_MODEL=from-file-code',
        ]) + '\n'
        env = dict(MAIN)
        env.update({
            'WORKER_REVIEW_MODEL': 'from-environment',
            'WORKER_REVIEW_NAME': 'From Environment',
            'WORKER_BLANK_MODEL': '   ',
        })
        cfg = load(dotenv, env)
        expected = sorted(['z9', 'alpha', 'a', 'c2', 'review', longest_ok.lower(), 'code'])
        self.assertEqual([worker.id for worker in cfg.workers], expected)
        self.assertTrue(all(isinstance(worker, config.Worker) for worker in cfg.workers))
        review = next(worker for worker in cfg.workers if worker.id == 'review')
        self.assertEqual(review.model, 'from-environment')
        self.assertEqual(review.name, 'From Environment')
        self.assertEqual(review.description, 'Independent review')
        self.assertEqual(review.api_key, MAIN['OPENAI_API_KEY'])
        self.assertEqual(review.base_url, MAIN['OPENAI_BASE_URL'])
        self.assertEqual(review.timeout, 90)
        self.assertEqual(cfg.workers[-1].id, 'z9')
        self.assertNotIn('auto', [w.id for w in cfg.workers])
        self.assertNotIn('ghost', [w.id for w in cfg.workers])

    def test_optional_name_description_timeout_and_blank_values(self):
        env = dict(MAIN)
        env.update({
            'MODEL_TIMEOUT': '120',
            'WORKER_REVIEW_MODEL': 'review-model',
            'WORKER_REVIEW_NAME': 'Review Worker',
            'WORKER_REVIEW_DESCRIPTION': 'Checks evidence and numbers',
            'WORKER_REVIEW_TIMEOUT': '5',
            'WORKER_CODE_MODEL': 'code-model',
            'WORKER_CODE_NAME': '',
            'WORKER_CODE_DESCRIPTION': '',
            'WORKER_CODE_TIMEOUT': '',
        })
        cfg = load('', env)
        by_id = {worker.id: worker for worker in cfg.workers}
        self.assertEqual([worker.id for worker in cfg.workers], ['code', 'review'])
        review, code = by_id['review'], by_id['code']
        self.assertEqual((review.id, review.name, review.description, review.model, review.timeout),
                         ('review', 'Review Worker', 'Checks evidence and numbers', 'review-model', 5))
        self.assertEqual((code.id, code.name, code.description, code.model, code.timeout),
                         ('code', 'code', '', 'code-model', 120))

    def test_same_gateway_reuses_main_key_and_address(self):
        env = dict(MAIN)
        env.update({
            'WORKER_REVIEW_MODEL': 'review-model',
            'WORKER_CODE_MODEL': 'code-model',
            'WORKER_CODE_BASE_URL': 'HTTP://GATEWAY.TEST:8000/v1/',
        })
        cfg = load('', env)
        by_id = {worker.id: worker for worker in cfg.workers}
        review, code = by_id['review'], by_id['code']
        self.assertEqual(review.base_url, MAIN['OPENAI_BASE_URL'])
        self.assertEqual(review.api_key, MAIN['OPENAI_API_KEY'])
        self.assertEqual(code.base_url, 'HTTP://GATEWAY.TEST:8000/v1/')
        self.assertEqual(code.api_key, MAIN['OPENAI_API_KEY'])

    def test_explicit_empty_key_is_preserved_even_on_main_gateway(self):
        env = dict(MAIN)
        env.update({
            'WORKER_REVIEW_MODEL': 'review-model',
            'WORKER_REVIEW_API_KEY': '',
            'WORKER_CODE_MODEL': 'code-model',
            'WORKER_CODE_BASE_URL': MAIN['OPENAI_BASE_URL'] + '/',
            'WORKER_CODE_API_KEY': '',
        })
        cfg = load('', env)
        self.assertEqual([(w.id, w.api_key) for w in cfg.workers], [('code', ''), ('review', '')])

        dotenv = '\n'.join([
            'WORKER_REVIEW_MODEL=review-model',
            'WORKER_REVIEW_API_KEY=',
        ]) + '\n'
        cfg = load(dotenv, MAIN)
        self.assertEqual(cfg.workers[0].api_key, '')

    def test_changed_address_never_inherits_main_key(self):
        env = dict(MAIN)
        env.update({
            'WORKER_REVIEW_MODEL': 'review-model',
            'WORKER_REVIEW_BASE_URL': 'https://other.test/v1',
            'WORKER_CODE_MODEL': 'code-model',
            'WORKER_CODE_BASE_URL': 'http://gateway.test:8000/v2',
            'WORKER_CHECK_MODEL': 'check-model',
            'WORKER_CHECK_BASE_URL': 'http://gateway.test:9000/v1',
        })
        cfg = load('', env)
        self.assertEqual([(w.id, w.api_key) for w in cfg.workers],
                         [('check', ''), ('code', ''), ('review', '')])
        self.assertEqual(next(w for w in cfg.workers if w.id == 'review').base_url,
                         'https://other.test/v1')

    def test_changed_address_uses_only_its_own_explicit_key_or_empty(self):
        env = dict(MAIN)
        env.update({
            'WORKER_REVIEW_MODEL': 'review-model',
            'WORKER_REVIEW_BASE_URL': 'https://other.test/v1',
            'WORKER_REVIEW_API_KEY': 'review-own-key',
            'WORKER_CODE_MODEL': 'code-model',
            'WORKER_CODE_BASE_URL': 'https://code.test/v1',
            'WORKER_CODE_API_KEY': '',
        })
        cfg = load('', env)
        code, review = cfg.workers
        self.assertEqual((code.api_key, review.api_key), ('', 'review-own-key'))
        self.assertNotEqual(review.api_key, MAIN['OPENAI_API_KEY'])

    def test_repr_hides_worker_and_main_secrets(self):
        worker_secret = 'worker-secret-not-in-config-repr'
        env = dict(MAIN, WORKER_REVIEW_MODEL='review-model', WORKER_REVIEW_API_KEY=worker_secret)
        cfg = load('', env)
        rendered = repr(cfg)
        self.assertEqual(cfg.workers[0].api_key, worker_secret)
        self.assertNotIn(worker_secret, rendered)
        self.assertNotIn(MAIN['OPENAI_API_KEY'], rendered)


class ValidationTests(unittest.TestCase):
    def test_main_model_and_main_address_are_required(self):
        for missing in ('OPENAI_BASE_URL', 'OPENAI_MODEL'):
            with self.subTest(missing=missing):
                env = dict(MAIN)
                env.pop(missing)
                with self.assertRaises(ValueError):
                    load('', env)
        with self.assertRaises(ValueError):
            load('', {
                'WORKER_REVIEW_MODEL': 'review-model',
                'OPENAI_API_KEY': 'do-not-leak',
            })

    def test_timeout_ranges_for_main_and_workers(self):
        for value in (1, 600):
            env = dict(MAIN, MODEL_TIMEOUT=str(value))
            cfg = load('', env)
            self.assertEqual(cfg.timeout, value)
            self.assertEqual(cfg.workers, ())
            env = dict(MAIN, MODEL_TIMEOUT=str(value), WORKER_REVIEW_MODEL='m')
            cfg = load('', env)
            self.assertEqual(cfg.workers[0].timeout, value)
        for value in ('0', '601', '-1', 'abc', '1.5'):
            with self.subTest(main_timeout=value):
                with self.assertRaises(ValueError):
                    load('', dict(MAIN, MODEL_TIMEOUT=value))
            with self.subTest(worker_timeout=value):
                env = dict(MAIN, WORKER_REVIEW_MODEL='m', WORKER_REVIEW_TIMEOUT=value)
                with self.assertRaises(ValueError):
                    load('', env)

        for value in (1, 600):
            env = dict(MAIN, WORKER_REVIEW_MODEL='m', WORKER_REVIEW_TIMEOUT=str(value))
            self.assertEqual(load('', env).workers[0].timeout, value)

    def test_worker_id_validation_rejects_uppercase_reserved_and_duplicates(self):
        def checked(worker_id):
            base = config.Config(
                data=Path('data'),
                base_url='http://gateway.test/v1',
                model='main',
                workers=(config.Worker(id=worker_id, model='m', base_url='http://gateway.test/v1'),),
            )
            return base.validate()

        self.assertEqual(checked('a').workers[0].id, 'a')
        self.assertEqual(checked('a' + '1' * 23).workers[0].id, 'a' + '1' * 23)
        for bad in ('', 'A', '1a', 'a-b', 'a_b', 'a' * 25, 'auto', 'none', 'all', 'chief'):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    checked(bad)
        duplicate = config.Config(
            data=Path('data'),
            base_url='http://gateway.test/v1',
            model='main',
            workers=(
                config.Worker(id='review', model='m', base_url='http://gateway.test/v1'),
                config.Worker(id='review', model='m', base_url='http://gateway.test/v1'),
            ),
        )
        with self.assertRaises(ValueError):
            duplicate.validate()

    def test_worker_validation_requires_model_and_valid_timeout_type_and_value(self):
        def checked(**overrides):
            values = dict(id='review', model='m', base_url='http://gateway.test/v1', timeout=30)
            values.update(overrides)
            return config.Config(
                data=Path('data'),
                base_url='http://gateway.test/v1',
                model='main',
                workers=(config.Worker(**values),),
            ).validate()

        self.assertEqual(checked().workers[0].timeout, 30)
        for overrides in (
            {'model': ''}, {'model': '   '}, {'base_url': ''},
            {'timeout': 0}, {'timeout': 601}, {'timeout': True}, {'timeout': '30'},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    checked(**overrides)

    def test_addresses_are_validated_and_errors_never_echo_credentials(self):
        main_secret = 'MAIN_PASSWORD_SENTINEL_123'
        worker_secret = 'WORKER_TOKEN_SENTINEL_456'
        cases = [
            (dict(MAIN, OPENAI_BASE_URL='http://user:%s@gateway.test/v1' % main_secret), False),
            (dict(MAIN, OPENAI_BASE_URL='http://gateway.test/v1?api_key=%s' % main_secret), False),
            (dict(MAIN, OPENAI_BASE_URL='ftp://gateway.test/v1'), False),
            (dict(MAIN, OPENAI_BASE_URL='gateway.test/v1'), False),
            (dict(MAIN, WORKER_REVIEW_MODEL='m',
                  WORKER_REVIEW_BASE_URL='https://user:%s@other.test/v1' % worker_secret), True),
            (dict(MAIN, WORKER_REVIEW_MODEL='m',
                  WORKER_REVIEW_BASE_URL='https://other.test/v1?token=%s' % worker_secret), True),
            (dict(MAIN, WORKER_REVIEW_MODEL='m',
                  WORKER_REVIEW_BASE_URL='file:///tmp/%s' % worker_secret), True),
        ]
        for env, _ in cases:
            with self.subTest(env_keys=sorted(env)):
                with self.assertRaises(ValueError) as caught:
                    load('', env)
                message = str(caught.exception)
                self.assertNotIn(main_secret, message)
                self.assertNotIn(worker_secret, message)
                self.assertNotIn('gateway.test', message)
                self.assertNotIn('other.test', message)
                self.assertNotIn('user:', message)
                self.assertTrue(message)


class DeploymentFileTests(unittest.TestCase):
    def test_env_example_documents_main_and_worker_contract(self):
        text = (PORTABLE / '.env.example').read_text(encoding='utf-8')
        for name in (
            'OPENAI_BASE_URL=', 'OPENAI_MODEL=', 'OPENAI_API_KEY=', 'MODEL_TIMEOUT=',
            'WORKER_REVIEW_MODEL=', 'WORKER_CODE_MODEL=',
            'WORKER_REVIEW_NAME=', 'WORKER_REVIEW_DESCRIPTION=',
            'WORKER_REVIEW_BASE_URL=', 'WORKER_REVIEW_API_KEY=', 'WORKER_REVIEW_TIMEOUT=',
        ):
            self.assertIn(name, text)
        for reserved in ('AUTO', 'NONE', 'ALL', 'CHIEF'):
            self.assertIn(reserved, text)
        self.assertIn('never inherits OPENAI_API_KEY', text)
        self.assertIn('explicitly empty', text)

    def test_compose_passes_env_file_and_overrides_container_runtime_settings(self):
        text = (PORTABLE / 'compose.yaml').read_text(encoding='utf-8')
        self.assertIn('env_file:\n      - .env', text)
        for line in ('APP_HOST: 0.0.0.0', 'APP_PORT: 8787', 'DATA_DIR: /app/data'):
            self.assertIn(line, text)
        self.assertIn('APP_TOKEN: ${APP_TOKEN:?Set APP_TOKEN in .env before using Compose}', text)
        self.assertIn('"${APP_HOST:-127.0.0.1}:${APP_PORT:-8787}:8787"', text)
        self.assertIn('brain-data:/app/data', text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
