"""Native folder-drop forwarding tests without an operating system window."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock

from src import desktop


class NativeFolderDropTests(unittest.TestCase):
    def test_forwards_one_real_directory_as_data(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / 'Clustriva é'
            folder.mkdir()
            window = Mock()
            url = 'http://127.0.0.1:48392/'
            window.get_current_url.return_value = url
            desktop.forward_folder_drop(window, url, {
                'timeStamp': 20.25,
                'dataTransfer': {'files': [{'pywebviewFullPath': str(folder)}]}
            })
            args = window.evaluate_js.call_args.args
            self.assertIn(json.dumps(str(folder)), args[0])
            self.assertIn('timeStamp:20.25', args[0])

    def test_foreign_page_never_receives_local_path(self):
        window = Mock()
        window.get_current_url.return_value = 'https://example.com/'
        desktop.forward_folder_drop(window, 'http://127.0.0.1:48392/', {})
        window.evaluate_js.assert_not_called()

    def test_invalid_or_multiple_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            file = folder / 'document.pdf'
            file.touch()
            url = 'http://127.0.0.1:48392/'
            window = Mock()
            window.get_current_url.return_value = url
            for paths in [[file], [folder, folder], ['relative'], []]:
                with self.subTest(paths=paths):
                    desktop.forward_folder_drop(window, url, {
                        'timeStamp': 20.25,
                        'dataTransfer': {'files': [{'pywebviewFullPath': str(path)} for path in paths]}
                    })
                    self.assertIn('folder:null', window.evaluate_js.call_args.args[0])


class BindFolderDropTests(unittest.TestCase):
    def test_drop_is_listened_for_on_the_whole_page(self):
        window = MagicMock()
        url = 'http://127.0.0.1:48392/'
        window.get_current_url.return_value = url
        desktop.bind_folder_drop(window, url)
        window.dom.get_element.assert_called_once_with('body')
