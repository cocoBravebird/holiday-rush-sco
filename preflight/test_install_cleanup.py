"""Offline failure-path tests for the demo installer's Docker lifecycle."""

from contextlib import redirect_stderr
import io
import subprocess
import sys
import unittest
from unittest.mock import patch

import install_demo as installer


CONTAINER = 'a' * 64
OTHER_CONTAINER = 'b' * 64


class InstallerCleanupTests(unittest.TestCase):
    def run_install(self, docker, *, setup_error=None):
        args = ['install_demo.py', '--dataset', 'synthetic']
        with (patch.object(sys, 'argv', args),
              patch.object(installer, 'seed_commands', return_value=([], {})),
              patch.object(installer, 'docker', side_effect=docker),
              patch.object(installer, 'wait_for_iris', side_effect=setup_error)):
            installer.main()

    def test_port_collision_removes_the_created_container(self):
        existing = set()
        actions = []

        def docker(command, *args, **kwargs):
            actions.append((command, *args))
            if command == 'create':
                existing.add(CONTAINER)
                return CONTAINER + '\n'
            if command == 'start':
                raise subprocess.CalledProcessError(125, [command], stderr='bind: address already in use')
            if command == 'rm':
                existing.remove(args[-1])
                return ''
            self.fail(f'Unexpected Docker command: {command}')

        with self.assertRaisesRegex(SystemExit, 'address already in use'):
            self.run_install(docker)
        self.assertEqual([action[0] for action in actions], ['create', 'start', 'rm'])
        self.assertEqual(actions[-1], ('rm', '--force', '--volumes', CONTAINER))
        self.assertEqual(existing, set())

    def test_name_collision_never_cleans_up_by_name(self):
        label = None

        def docker(command, *args, **kwargs):
            nonlocal label
            if command == 'create':
                self.assertIn('holiday-rush-demo', args)
                label = next(arg for arg in args if arg.startswith('org.holiday-rush.install='))
                raise subprocess.CalledProcessError(125, [command], stderr='name is already in use')
            self.assertEqual((command, *args), ('ps', '-aq', '--no-trunc', '--filter', 'label=' + label))
            return ''

        with self.assertRaisesRegex(SystemExit, 'name is already in use'):
            self.run_install(docker)

    def test_cleanup_failure_keeps_original_error_and_prints_lookup(self):
        original = RuntimeError('synthetic fixture import error')
        stderr = io.StringIO()

        def docker(command, *args, **kwargs):
            if command == 'create':
                return CONTAINER
            if command == 'start':
                self.assertEqual(args, (CONTAINER,))
                return ''
            self.assertEqual((command, *args), ('rm', '--force', '--volumes', CONTAINER))
            raise subprocess.TimeoutExpired([command], 30)

        with redirect_stderr(stderr), self.assertRaises(RuntimeError) as caught:
            self.run_install(docker, setup_error=original)
        self.assertIs(caught.exception, original)
        self.assertRegex(stderr.getvalue(), r'--filter label=org\.holiday-rush\.install=[0-9a-f]{32}')

    def test_creation_timeout_finds_only_the_labeled_container(self):
        label = None
        cleanup = []
        original = subprocess.TimeoutExpired(['docker', 'create'], 60)

        def docker(command, *args, **kwargs):
            nonlocal label
            if command == 'create':
                label = next(arg for arg in args if arg.startswith('org.holiday-rush.install='))
                raise original
            if command == 'ps':
                self.assertEqual(args[-1], 'label=' + label)
                return CONTAINER + '\n'
            cleanup.append((command, *args))
            return ''

        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            self.run_install(docker)
        self.assertIs(caught.exception, original)
        self.assertEqual(cleanup, [('rm', '--force', '--volumes', CONTAINER)])

    def test_auto_removed_container_ignores_a_reused_name(self):
        stderr = io.StringIO()
        containers = {'holiday-rush-demo': OTHER_CONTAINER}

        def docker(command, *args, **kwargs):
            if command == 'create':
                return CONTAINER
            if command == 'start':
                return ''
            if command == 'rm' and args[-1] == 'holiday-rush-demo':
                containers.pop(args[-1])
                return ''
            self.assertEqual((command, *args), ('rm', '--force', '--volumes', CONTAINER))
            raise subprocess.CalledProcessError(1, [command], stderr='No such container: ' + CONTAINER)

        with redirect_stderr(stderr), self.assertRaisesRegex(RuntimeError, 'readiness failed'):
            self.run_install(docker, setup_error=RuntimeError('readiness failed'))
        self.assertEqual(stderr.getvalue(), '')
        self.assertEqual(containers['holiday-rush-demo'], OTHER_CONTAINER)

    def test_temporary_user_cleanup_keeps_original_kpi_error(self):
        original = RuntimeError('synthetic KPI registration error')
        stderr = io.StringIO()
        with (redirect_stderr(stderr),
              patch.object(installer, 'iris', side_effect=[None, None, RuntimeError('delete failed')]),
              patch.object(installer, 'docker', side_effect=original),
              self.assertRaises(RuntimeError) as caught):
            installer.install_native_kpis(CONTAINER, None)
        self.assertIs(caught.exception, original)
        self.assertIn('Temporary SCO setup user cleanup failed', stderr.getvalue())


if __name__ == '__main__':
    unittest.main()
