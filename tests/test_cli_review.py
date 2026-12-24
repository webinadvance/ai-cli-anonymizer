import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from zytto import agy, cli, proxy, scan, system
from zytto.engine import Engine


class ReviewTests(unittest.TestCase):
    def test_review_is_on_unless_refused(self):
        for name, adapter, cls in [('claude', proxy, 'Proxy'), ('agy', agy, 'AgyProxy')]:
            for flags in [[], ['--zytto-strict'], ['--no-review']]:
                with self.subTest(name=name, flags=flags), tempfile.TemporaryDirectory() as folder:
                    engine = Engine([], b'k' * 32)
                    with (patch.object(cli.sys, 'argv', ['zytto', name, *flags]),
                          patch.object(cli, 'STATE', Path(folder)),
                          patch.object(cli.shutil, 'which', return_value='/mock'),
                          patch.dict(cli.os.environ, {'ZYTTO_NO_UPDATE_CHECK': '1', 'DISPLAY': ':0', 'HOME': folder, 'USERPROFILE': folder}, clear=True),
                          patch.object(cli, 'load_engine', return_value=(engine, engine.key)),
                          patch.object(cli, 'say'), patch.object(system, 'managed_settings', return_value=[]), patch.object(system, 'window_problem', return_value=None), patch.object(scan, 'load', return_value={'hide': {}}),
                          patch.object(scan, 'asker') as review,
                          patch.object(adapter, cls, side_effect=StopIteration) as constructor):
                        with self.assertRaises(StopIteration):
                            cli.main()
                        if '--no-review' in flags:
                            review.assert_not_called()
                            self.assertIsNone(engine.ask)
                        else:
                            review.assert_called_once()
                            self.assertIs(engine.ask, review.return_value)
                        self.assertIsNone(constructor.call_args.kwargs['bodies'])
