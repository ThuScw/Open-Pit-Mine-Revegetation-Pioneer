import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

from engineering23 import handle_field_post, handle_get, handle_post
from engineering_attachments import MAX_ATTACHMENT_BYTES, register_external, verify_backup, verify_external
from server import App, Handler


ROOT = Path(__file__).resolve().parents[1]
PDF1 = b'%PDF-1.4\n% fixture version 1\n%%EOF\n'
PDF2 = b'%PDF-1.4\n% fixture version 2\n%%EOF\n'
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aUfoAAAAASUVORK5CYII=')


def upload_payload(contents=PDF1, name='竣工签认表 (一期).pdf', source_id='eia-2024'):
    return {'source_id': source_id, 'filename': name, 'data_base64': base64.b64encode(contents).decode('ascii'),
            'sha256': sha256(contents).hexdigest()}


def download_params(attachment):
    return dict(parse_qsl(urlsplit(attachment['download_url']).query))


class AttachmentEvidence(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)
        self.work = App(ROOT, self.folder / 'state')
        self.demo = App(ROOT, self.folder / 'state_demo')

    def test_same_name_versions_download_exact_bytes_and_export_metadata(self):
        base = {'id':'contract-1', 'title':'竣工签认表', 'issuer':'施工单位', 'kind':'signature', 'date':'2025-07-25',
                'locator':'竣工原始签认表', 'document_version':'2025年第一版', 'scope':'技术指标签认'}
        handle_post(self.work, 'sources', base)
        first_upload = upload_payload(PDF1, source_id=base['id'])
        first = handle_post(self.work, 'attachments', first_upload)['attachment']
        self.assertFalse(handle_post(self.work, 'attachments', first_upload)['added'])
        handle_post(self.work, 'sources', {**base, 'version':1, 'document_version':'2025年复核版'})
        second = handle_post(self.work, 'attachments', upload_payload(PDF2, name='竣工签认表 (一期).PDF', source_id=base['id']))['attachment']
        self.assertEqual(second['attachment_id'], first['attachment_id'])
        self.assertEqual((first['version'], second['version'], second['previous_version']), (1, 2, 1))
        self.assertEqual((first['source_version'], second['source_version']), (1, 2))
        self.assertEqual(first['document_version'], '2025年第一版')
        self.assertEqual((second['byte_size'], second['sha256']), (len(PDF2), sha256(PDF2).hexdigest()))
        self.assertEqual(handle_get(self.work, 'attachments/download', download_params(first)).content, PDF1)
        self.assertEqual(handle_get(self.work, 'attachments/download', download_params(second)).content, PDF2)
        data = handle_get(self.work, 'summary', {})
        self.assertEqual([row for row in data['attachments'] if row['delivery'] == 'workspace'], [second, first])
        self.assertEqual(next(row['attachments'] for row in data['sources'] if row['id'] == base['id']), [second, first])
        self.assertFalse(any('contents' in item or 'data_base64' in item for item in data['attachments']))

    def test_file_validation_and_cross_state_isolation(self):
        with self.assertRaisesRegex(ValueError, '单一文件名'):
            handle_post(self.work, 'attachments', upload_payload(name='../签认.pdf'))
        with self.assertRaisesRegex(ValueError, '与扩展名不符'):
            handle_post(self.work, 'attachments', upload_payload(name='照片.png'))
        with self.assertRaisesRegex(ValueError, '不一致'):
            handle_post(self.work, 'attachments', {**upload_payload(), 'sha256':'0'*64})
        with self.assertRaisesRegex(ValueError, '证据编号未找到'):
            handle_post(self.work, 'attachments', upload_payload(source_id='missing'))
        demo_file = handle_post(self.demo, 'attachments', upload_payload(PNG,'样方第一张.png'))['attachment']
        self.assertFalse(any(row['delivery'] == 'workspace' for row in handle_get(self.work, 'attachments', {})['attachments']))
        with self.assertRaisesRegex(ValueError, '版本未取得'):
            handle_get(self.work, 'attachments/download', download_params(demo_file))
        with self.assertRaisesRegex(ValueError, '工作区不一致'):
            handle_post(self.work, 'attachments', {**upload_payload(), 'mode':'demo'})
        document = b'{"type":"Point","coordinates":[123.86,41.83]}'
        local_file = handle_post(self.work, 'attachments', upload_payload(document,'样方坐标.geojson'))['attachment']
        self.assertEqual(handle_get(self.work, 'attachments/download', download_params(local_file)).content, document)
        self.assertEqual([row['filename'] for row in handle_get(self.demo, 'attachments', {})['attachments']
                          if row['delivery'] == 'workspace'], ['样方第一张.png'])

    def test_concurrent_same_name_upload_assigns_distinct_versions(self):
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda contents: handle_post(self.work, 'attachments', upload_payload(contents)), (PDF1, PDF2)))
        self.assertTrue(all(result['added'] for result in results))
        attachments = [result['attachment'] for result in results]
        self.assertEqual(len({record['attachment_id'] for record in attachments}), 1)
        self.assertEqual(sorted(record['version'] for record in attachments), [1,2])

    def test_backup_has_all_versions_and_flags_corrupt_storage_or_download(self):
        first = handle_post(self.work, 'attachments', upload_payload(PDF1))['attachment']
        handle_post(self.work, 'attachments', upload_payload(PDF2))
        bundle = handle_get(self.work, 'attachments/backup', {'source_id':first['source_id']})
        path = self.folder / 'original.zip'
        path.write_bytes(bundle.content)
        self.assertEqual(verify_backup(path), {'mode':'work','verified':3})
        evidence = self.folder / 'evidence.json'
        evidence.write_text(json.dumps(handle_get(self.work, 'summary', {})), encoding='utf-8')
        self.assertEqual(verify_backup(path, evidence), {'mode':'work','verified':3,'matched_evidence':True})
        changed = self.folder / 'changed.zip'
        with ZipFile(BytesIO(bundle.content)) as original, ZipFile(changed,'w') as output:
            manifest = json.loads(original.read('manifest.json'))
            key = next(row['archive_path'] for row in manifest['attachments'] if row['version'] == 1)
            for name in original.namelist():
                output.writestr(name, PDF2 if name == key else original.read(name))
        with self.assertRaisesRegex(ValueError, 'SHA-256 与清单不一致'):
            verify_backup(changed)
        with self.work.db() as db:
            db.execute('UPDATE engineering23_attachments SET contents=? WHERE attachment_id=? AND version=1',
                       (PDF2, first['attachment_id']))
        checks = handle_get(self.work, 'attachments/verify', {'source_id':first['source_id']})
        self.assertEqual((checks['count'], checks['verified']), (3, 2))
        with self.assertRaisesRegex(ValueError, 'SHA-256 不一致'):
            handle_get(self.work, 'attachments/download', download_params(first))
        with self.assertRaisesRegex(ValueError, '校验失败'):
            handle_get(self.work, 'attachments/backup', {})

    def test_public_sources_are_read_only_and_eia_has_real_bytes(self):
        metadata = handle_get(self.work, 'attachments', {})['attachments']
        original = next(row for row in metadata if row['source_id'] == 'eia-2024')
        self.assertEqual(original['delivery'], 'bundled')
        contents = handle_get(self.work, 'attachments/download', download_params(original)).content
        self.assertEqual(len(contents), 6066891)
        self.assertEqual(sha256(contents).hexdigest(), original['sha256'])
        hj = next(row for row in metadata if row['source_id'] == 'hj1272')
        self.assertEqual(hj['delivery'], 'external')
        self.assertIsNotNone(hj['sha256'])
        self.assertIsNone(hj['download_url'])
        with self.work.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM engineering23_attachments').fetchone()[0], 0)

    def test_large_external_file_can_move_and_be_verified_without_stored_bytes(self):
        image = self.folder / '无人机正射.tif'
        with image.open('wb') as output:
            output.write(b'II*\x00')
            output.seek(MAX_ATTACHMENT_BYTES)
            output.write(b'1')
        first = register_external(self.work, 'eia-2024', image)['attachment']
        self.assertEqual(first['delivery'], 'external_file')
        self.assertEqual(first['byte_size'], MAX_ATTACHMENT_BYTES + 1)
        self.assertIsNone(first['download_url'])
        self.assertNotIn('path', first)
        with self.work.db() as db:
            stored_size = db.execute('SELECT length(contents) FROM engineering23_attachments WHERE attachment_id=?',
                                     (first['attachment_id'],)).fetchone()[0]
        self.assertEqual(stored_size, 0)
        moved = image.with_name('迁移后正射.tif')
        image.rename(moved)
        arguments = (self.work, first['source_id'], first['attachment_id'], first['version'], moved)
        self.assertEqual(verify_external(*arguments)['status'], 'verified')
        with moved.open('ab') as output:
            output.write(b'2')
        with self.assertRaisesRegex(ValueError, '不一致'):
            verify_external(*arguments)

    def test_http_upload_requires_session_and_download_returns_binary(self):
        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            server.app = self.work
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f'http://127.0.0.1:{server.server_port}'
            try:
                path = url + '/api/pro/field/attachments'
                source = {'id':'test-field-evidence','title':'样方原件','issuer':'调查组','date':'2025-07-25',
                          'document_version':'初版','locator':'现场测量归档表','scope':'同一固定样方'}
                handle_field_post(self.work,'sources',source)
                contents = json.dumps(upload_payload(source_id=source['id']), ensure_ascii=False).encode('utf-8')
                with self.assertRaises(HTTPError) as no_token:
                    urlopen(Request(path, data=b''), timeout=5)
                self.assertEqual(no_token.exception.code, 403)
                with urlopen(Request(path, data=contents, headers={'X-Ecology-Token':self.work.token}), timeout=5) as response:
                    stored = json.load(response)['attachment']
                with urlopen(url + stored['download_url'], timeout=5) as response:
                    self.assertEqual(response.headers['Content-Type'], 'application/octet-stream')
                    self.assertEqual(response.read(), PDF1)
            finally:
                server.shutdown()
                thread.join()


if __name__ == '__main__':
    unittest.main()
