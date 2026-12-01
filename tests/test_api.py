import json
from pathlib import Path
from subprocess import CalledProcessError, CompletedProcess
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from src.core.server import create_server
from src.core.engine import Engine


class APITests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.home=Path(self.tmp.name)
        self.engine=Engine(self.home/'state')
        self.server=create_server(self.engine,port=0)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.base=f'http://127.0.0.1:{self.server.server_port}'
        self.src=self.home/'src';self.dst=self.home/'dst'
        self.src.mkdir();self.dst.mkdir()
        (self.src/'a.pdf').write_bytes(b'example')

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join(2)
        self.tmp.cleanup()

    def request(self,route,payload=None,token=True,headers=None):
        head={'X-Clustriva-Token':self.server.session_token} if token else {}
        if payload is not None:head['Content-Type']='application/json'
        head.update(headers or {})
        req=Request(self.base+route,data=json.dumps(payload).encode() if payload is not None else None,headers=head)
        with urlopen(req,timeout=10) as res:return res.status,res.read().decode(),dict(res.headers)

    def test_get_index_and_no_remote_cors(self):
        status,html,headers=self.request('/',token=False)
        self.assertEqual(status,200)
        self.assertIn('Clustriva',html)
        self.assertIn('window.__clustrivaLocalToken',html)
        self.assertNotIn('Access-Control-Allow-Origin',headers)

    def test_api_requires_session_token(self):
        with self.assertRaises(HTTPError) as cm:self.request('/api/status',token=False)
        self.assertEqual(cm.exception.code,403)

    def test_origin_guard_blocks_external_site(self):
        with self.assertRaises(HTTPError) as cm:self.request('/api/status',headers={'Origin':'https://attacker.example'})
        self.assertEqual(cm.exception.code,403)

    def test_detected_video_api_rejects_unprotected_request(self):
        with self.assertRaises(HTTPError) as cm:self.request('/api/video-detect',{'source':str(self.src)},token=False)
        self.assertEqual(cm.exception.code,403)

    def test_real_capabilities_and_rules_endpoint(self):
        _,raw,_=self.request('/api/status')
        info=json.loads(raw)
        self.assertTrue(info['capabilities']['organizer'])
        self.assertTrue(info['capabilities']['image_similarity_review'])
        self.assertTrue(info['capabilities']['video_merging'])
        self.assertFalse(info['capabilities']['picture_subject_ai'])
        _,raw,_=self.request('/api/rules')
        self.assertEqual(json.loads(raw)['rules'],[])

    def test_filesystem_root_and_invalid_configuration_rejected(self):
        with self.assertRaises(HTTPError) as cm:
            self.request('/api/scan',{'source':str(self.src),'destination':str(self.src/'child'),'options':{}})
        self.assertEqual(cm.exception.code,400)
        with self.assertRaises(HTTPError) as cm:
            self.request('/api/scan',{'source':str(self.src),'destination':str(self.dst),'options':{'orgShortSeconds':0}})
        self.assertEqual(cm.exception.code,400)

    def test_install_endpoint_requires_exact_confirmation_and_allowlist(self):
        with self.assertRaises(HTTPError) as cm:
            self.request('/api/install', {'tool':'pillow','confirmation':'no'})
        self.assertEqual(cm.exception.code,400)
        with self.assertRaises(HTTPError) as cm:
            self.request('/api/install', {'tool':'arbitrary-package','confirmation':'INSTALL arbitrary-package'})
        self.assertEqual(cm.exception.code,400)

    def test_folder_picker_endpoint_is_present(self):
        with patch('src.core.server.pick_folder',return_value=str(self.src)):
            _,raw,_=self.request('/api/pick-folder',{})
        self.assertEqual(json.loads(raw)['folder'],str(self.src))

    def test_macos_picker_uses_osascript_and_preserves_the_selected_path(self):
        downloads = self.home / 'Downloads'
        downloads.mkdir()
        folder = str(downloads / 'Photos été ') + '/'
        output = CompletedProcess([], 0, stdout=(folder + '\n').encode('utf-8'))
        with patch('src.core.server.sys.platform', 'darwin'), \
             patch('src.core.server.Path.home', return_value=self.home), \
             patch('src.core.server.process.run', return_value=output) as run:
            _, raw, _ = self.request('/api/pick-folder', {})
        self.assertEqual(json.loads(raw)['folder'], folder)
        (argv,), kwargs = run.call_args
        self.assertEqual(argv[:2], ['/usr/bin/osascript', '-e'])
        self.assertIn('choose folder', argv[2])
        self.assertIn('on error number -128', argv[2])
        self.assertEqual(argv[3:], [str(downloads)])
        self.assertEqual(kwargs, {'capture_output': True, 'check': True})

    def test_macos_picker_cancel_and_error_leave_the_server_running(self):
        cancelled = CompletedProcess([], 0, stdout=b'\n')
        failed = CalledProcessError(1, ['/usr/bin/osascript'])
        with patch('src.core.server.sys.platform', 'darwin'), \
             patch('src.core.server.Path.home', return_value=self.home), \
             patch('src.core.server.process.run', side_effect=[cancelled, failed]):
            _, raw, _ = self.request('/api/pick-folder', {})
            self.assertIsNone(json.loads(raw)['folder'])
            with self.assertRaises(HTTPError) as error:
                self.request('/api/pick-folder', {})
            self.assertEqual(error.exception.code, 400)
            self.assertIn('Native folder chooser unavailable', json.load(error.exception)['error'])
        status, _, _ = self.request('/api/status')
        self.assertEqual(status, 200)

    def test_scan_and_apply_flow_via_http(self):
        _,raw,_=self.request('/api/scan',{'source':str(self.src),'destination':str(self.dst),'options':{}})
        jid=json.loads(raw)['job']['id']
        import time
        for i in range(100):
            _,raw,_=self.request('/api/jobs/'+jid)
            job=json.loads(raw)['job']
            if job['status'] in ('completed','failed'):break
            time.sleep(.03)
        self.assertEqual(job['status'],'completed')
        _,raw,_=self.request('/api/plan?job='+jid)
        self.assertEqual(json.loads(raw)['total'],1)
        self.request('/api/authorize',{'job':jid,'confirmation':'AUTHORIZE '+jid})
        _,raw,_=self.request('/api/apply',{'job':jid,'confirmation':'APPLY '+jid})
        self.assertEqual(json.loads(raw)['result']['moved'],1)
        _,raw,_=self.request('/api/restore',{'job':jid,'confirmation':'RESTORE '+jid})
        self.assertEqual(json.loads(raw)['result']['restored'],1)


if __name__=='__main__':unittest.main()
