"""Versioned original evidence with checksums and binary contents in the current state DB."""
import base64
import binascii
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePath
import re
import sqlite3
import unicodedata
from urllib.parse import urlencode
from uuid import uuid4
from zipfile import BadZipFile, ZIP_STORED, ZipFile


MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_BACKUP_BYTES = 128 * 1024 * 1024
PUBLIC_CATALOG = Path('data/engineering23/public_attachments.json')
PUBLIC_EIA = '抚顺矿坑生态修复工程-环境影响报告表.pdf'
METADATA = ('attachment_id', 'source_id', 'filename', 'version', 'source_version', 'document_version',
            'byte_size', 'sha256', 'uploaded_at', 'delivery')
FILE_TYPES = {
    '.pdf': 'application/pdf', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
    '.tif': 'image/tiff', '.tiff': 'image/tiff', '.webp': 'image/webp',
    '.geojson': 'application/geo+json', '.json': 'application/json', '.csv': 'text/csv', '.txt': 'text/plain',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
}


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS engineering23_attachments(
        attachment_id TEXT NOT NULL, source_id TEXT NOT NULL, filename TEXT NOT NULL, name_key TEXT NOT NULL,
        version INTEGER NOT NULL, source_version INTEGER NOT NULL, document_version TEXT NOT NULL,
        byte_size INTEGER NOT NULL, sha256 TEXT NOT NULL, uploaded_at TEXT NOT NULL, contents BLOB NOT NULL,
        delivery TEXT NOT NULL DEFAULT 'workspace',
        PRIMARY KEY(attachment_id, version), UNIQUE(source_id, name_key, version))''')
    if not any(col[1] == 'delivery' for col in db.execute('PRAGMA table_info(engineering23_attachments)')):
        try:
            db.execute("ALTER TABLE engineering23_attachments ADD COLUMN delivery TEXT NOT NULL DEFAULT 'workspace'")
        except sqlite3.OperationalError as exc:
            if 'duplicate column name' not in str(exc):
                raise


def filename_key(value):
    if not isinstance(value, str):
        raise ValueError('请选择证据原件并提供文件名')
    value = unicodedata.normalize('NFC', value)
    if not 1 <= len(value) <= 180 or value != value.strip(' .') or any(
        char in '/\\:<>"|?*' or unicodedata.category(char).startswith('C') for char in value
    ):
        raise ValueError('附件文件名须为安全的单一文件名，不含路径、控制字符或 Windows 保留符号')
    if re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])', value.split('.', 1)[0], re.I):
        raise ValueError('附件文件名不能使用 Windows 保留名称')
    suffix = PurePath(value).suffix.lower()
    if suffix not in FILE_TYPES:
        raise ValueError('附件支持 PDF、JPEG、PNG、TIFF、WebP、GeoJSON、JSON、CSV、TXT、DOCX 或 XLSX')
    return value, value.casefold(), suffix


def validate_contents(contents, suffix):
    magic = {'.pdf': (b'%PDF-',), '.png': (b'\x89PNG\r\n\x1a\n',), '.jpg': (b'\xff\xd8\xff',),
             '.jpeg': (b'\xff\xd8\xff',), '.tif': (b'II*\x00', b'MM\x00*', b'II+\x00', b'MM\x00+'),
             '.tiff': (b'II*\x00', b'MM\x00*', b'II+\x00', b'MM\x00+')}
    if suffix in magic and not contents.startswith(magic[suffix]):
        raise ValueError('附件文件内容与扩展名不符')
    if suffix == '.webp' and (contents[:4] != b'RIFF' or contents[8:12] != b'WEBP'):
        raise ValueError('附件文件内容与 WebP 扩展名不符')
    if suffix in ('.geojson', '.json'):
        try:
            data = json.loads(contents)
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise ValueError('附件 JSON 无法解析') from exc
        if suffix == '.geojson' and (not isinstance(data, dict) or data.get('type') not in (
            'FeatureCollection', 'Feature', 'Point', 'MultiPoint', 'LineString', 'MultiLineString', 'Polygon', 'MultiPolygon', 'GeometryCollection'
        )):
            raise ValueError('GeoJSON 附件须包含有效的要素或几何类型')
    if suffix in ('.txt', '.csv'):
        try:
            value = contents.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:
                value = contents.decode('gb18030')
            except UnicodeDecodeError as exc:
                raise ValueError('文本附件须为 UTF-8 或 GB18030') from exc
        if '\x00' in value:
            raise ValueError('文本附件包含空字符')
    if suffix in ('.docx', '.xlsx'):
        entry = 'word/document.xml' if suffix == '.docx' else 'xl/workbook.xml'
        try:
            with ZipFile(BytesIO(contents)) as archive:
                names = set(archive.namelist())
        except BadZipFile as exc:
            raise ValueError('Office 附件文件无法读取') from exc
        if not {entry, '[Content_Types].xml'} <= names:
            raise ValueError('附件文件内容与 Office 扩展名不符')


def decode_upload(body):
    filename, name_key, suffix = filename_key(body.get('filename'))
    encoded = body.get('data_base64')
    if not isinstance(encoded, str) or not encoded or len(encoded) > (MAX_ATTACHMENT_BYTES + 2) // 3 * 4:
        raise ValueError('附件内容须为非空 Base64，每个文件最多 10 MiB')
    try:
        contents = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError('附件内容的 Base64 编码无效') from exc
    if not 0 < len(contents) <= MAX_ATTACHMENT_BYTES:
        raise ValueError('附件文件最多 10 MiB')
    validate_contents(contents, suffix)
    digest = sha256(contents).hexdigest()
    supplied = body.get('sha256')
    if supplied is not None and (not isinstance(supplied, str) or supplied.lower() != digest):
        raise ValueError('附件内容与提交的 SHA-256 校验值不一致')
    return filename, name_key, contents, digest


def metadata(row):
    result = dict(zip(METADATA, row))
    key = {column: result[column] for column in ('source_id', 'attachment_id', 'version')}
    result['previous_version'] = max(0, result['version'] - 1) or None
    result['download_url'] = ('/api/pro/engineering/attachments/download?' + urlencode(key)
                              if result['delivery'] == 'workspace' else None)
    result['media_type'] = FILE_TYPES[PurePath(result['filename']).suffix.lower()]
    return result


def save_attachment(db, source, prepared, *, delivery='workspace', byte_size=None):
    filename, name_key, contents, digest = prepared
    initialize(db)
    latest = db.execute(f'''SELECT {','.join(METADATA)} FROM engineering23_attachments
                           WHERE source_id=? AND name_key=? ORDER BY version DESC LIMIT 1''',
                        (source['id'], name_key)).fetchone()
    prior = metadata(latest) if latest else None
    source_version = source.get('version', 0)
    document_version = source['document_version']
    if prior and (prior['sha256'], prior['source_version'], prior['document_version'], prior['delivery']) == (
            digest, source_version, document_version, delivery):
        return prior, False
    key = prior['attachment_id'] if prior else uuid4().hex
    version = prior['version'] + 1 if prior else 1
    values = (key, source['id'], filename, version, source_version, document_version,
              len(contents) if byte_size is None else byte_size, digest,
              datetime.now(timezone.utc).isoformat(timespec='seconds'), delivery)
    columns = (*METADATA, 'name_key', 'contents')
    db.execute(f'''INSERT INTO engineering23_attachments ({','.join(columns)})
                   VALUES({','.join('?' for _ in columns)})''', (*values, name_key, contents))
    return metadata(values), True


def select_attachments(db, params, include_contents=False):
    initialize(db)
    source_id, attachment_id, version = (params.get(key) for key in ('source_id', 'attachment_id', 'version'))
    if source_id is not None and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', source_id):
        raise ValueError('附件来源编号无效')
    if attachment_id is not None and (not source_id or not re.fullmatch(r'[a-f0-9]{32}', attachment_id)):
        raise ValueError('指定附件时须提供有效的来源与附件编号')
    if version is not None and (not attachment_id or not re.fullmatch(r'[1-9][0-9]{0,8}', str(version))):
        raise ValueError('指定附件版本时须提供有效的附件编号与版本号')
    where, values = [], []
    for key, value in (('source_id', source_id), ('attachment_id', attachment_id), ('version', version)):
        if value is not None:
            where.append(f'{key}=?')
            values.append(value)
    allowed = params.get('_source_ids')
    if allowed is not None:
        where.append(f"source_id IN ({','.join('?' for _ in allowed)})" if allowed else '0')
        values.extend(allowed)
    qualifier = ' WHERE ' + ' AND '.join(where) if where else ''
    projection = ','.join(METADATA) + (',contents' if include_contents else '')
    return db.execute(f'''SELECT {projection} FROM engineering23_attachments{qualifier}
                          ORDER BY source_id, name_key, version DESC''', values)


def public_attachments(app, params):
    catalog = json.loads((app.root / PUBLIC_CATALOG).read_text(encoding='utf-8'))
    allowed = params.get('_source_ids')
    return [item for item in catalog if (allowed is None or item['source_id'] in allowed) and
            all(not params.get(key) or str(item[key]) == str(params[key]) for key in ('source_id', 'attachment_id', 'version'))]


def list_attachments(app, db, params):
    return [metadata(row) for row in select_attachments(db, params)] + public_attachments(app, params)


def read_public_file(app, item):
    # The bundled original has a fixed path. Query parameters only select a catalog entry.
    if item['source_id'] != 'eia-2024' or item['delivery'] != 'bundled':
        return None
    installed = app.root / 'docs' / PUBLIC_EIA
    source = app.root.parent / '参考资料' / PUBLIC_EIA
    path = installed if installed.is_file() else source
    return path.read_bytes() if path.is_file() else None


def check_attachment(row):
    item = metadata(row)
    if item['delivery'] == 'external_file':
        return {**item, 'status': 'external_file', 'actual_byte_size': None, 'actual_sha256': None}
    return check_bytes(item, row[-1])


def check_bytes(item, contents):
    actual_size = len(contents)
    actual_digest = sha256(contents).hexdigest()
    return {**item, 'actual_byte_size': actual_size, 'actual_sha256': actual_digest,
            'status': 'verified' if (actual_size, actual_digest) == (item['byte_size'], item['sha256']) else 'checksum_mismatch'}


def check_public(app, item):
    contents = read_public_file(app, item)
    if contents is not None:
        return check_bytes(item, contents)
    status = 'missing_bundled_copy' if item['delivery'] == 'bundled' else 'external_reference'
    return {**item, 'status': status, 'actual_byte_size': None, 'actual_sha256': None}


def verified_document(app, action, params, mode):
    from assessment_report import ReportDocument

    with app.db() as db:
        if action == 'attachments/download':
            if not all(params.get(key) for key in ('source_id', 'attachment_id', 'version')):
                raise ValueError('下载须指定来源、附件和确切版本')
            row = select_attachments(db, params, include_contents=True).fetchone()
            if row is not None:
                item, contents = metadata(row), row[-1]
                if item['delivery'] != 'workspace':
                    raise ValueError('该附件为外部原件，请使用原始文件核验')
            else:
                records = public_attachments(app, params)
                item = records[0] if records else None
                contents = read_public_file(app, item) if item else None
            if contents is None:
                raise ValueError('指定来源的附件版本未取得')
            if check_bytes(item, contents)['status'] != 'verified':
                raise ValueError('附件存档内容与 SHA-256 不一致')
            return ReportDocument(contents, 'application/octet-stream')
        if action == 'attachments/verify':
            rows = [check_attachment(row) for row in select_attachments(db, params, include_contents=True)]
            rows.extend(check_public(app, item) for item in public_attachments(app, params))
            if params.get('attachment_id') and not rows:
                raise ValueError('指定来源的附件版本未取得')
            return {'mode': mode, 'attachments': rows, 'count': len(rows),
                    'verified': sum(row['status'] == 'verified' for row in rows)}
        return backup_document(app, db, params, mode, ReportDocument)


def backup_document(app, db, params, mode, document):
    buffer = BytesIO()
    entries = []
    references = []
    total_size = 0
    def available_entries():
        for row in select_attachments(db, params, include_contents=True):
            yield check_attachment(row), row[-1]
        for item in public_attachments(app, params):
            contents = read_public_file(app, item)
            yield check_bytes(item, contents) if contents is not None else check_public(app, item), contents

    with ZipFile(buffer, 'w', compression=ZIP_STORED) as archive:
        for item, contents in available_entries():
            if item['status'] in ('external_reference', 'external_file'):
                references.append(item)
                continue
            if item['status'] != 'verified':
                raise ValueError(f'附件 {item["filename"]} v{item["version"]} 校验失败')
            total_size += item['actual_byte_size']
            if total_size > MAX_BACKUP_BYTES:
                raise ValueError('备份内容超过 128 MiB，请按来源或附件版本下载')
            archive_path = f'files/{item["attachment_id"]}/v{item["version"]}/{item["filename"]}'
            entries.append({**item, 'archive_path': archive_path})
            archive.writestr(archive_path, contents)
        if not entries:
            raise ValueError('所选范围没有可备份的附件')
        archive.writestr('manifest.json', json.dumps({'schema_version': 1, 'mode': mode, 'checksum': 'SHA-256',
                                                      'attachments': entries, 'referenced_originals': references},
                                                      ensure_ascii=False, indent=2).encode('utf-8'))
    return document(buffer.getvalue(), 'application/octet-stream')


def verify_backup(path, evidence_path=None):
    """Verify downloaded bytes against the backup manifest without extracting files."""
    with ZipFile(path) as archive:
        names = archive.namelist()
        if 'manifest.json' not in names or len(names) != len(set(names)):
            raise ValueError('备份缺少清单或包含重复路径')
        if archive.getinfo('manifest.json').file_size > 4 * 1024 * 1024:
            raise ValueError('备份清单过大')
        manifest = json.loads(archive.read('manifest.json'))
        if (not isinstance(manifest, dict) or manifest.get('schema_version') != 1 or manifest.get('checksum') != 'SHA-256'
                or manifest.get('mode') not in ('work', 'demo') or not isinstance(manifest.get('attachments'), list)
                or not manifest['attachments']):
            raise ValueError('备份清单格式无效')
        verified = set()
        needed = {'archive_path', 'byte_size', 'sha256'}
        for entry in manifest['attachments']:
            if not isinstance(entry, dict) or not needed <= entry.keys():
                raise ValueError('备份清单缺少文件路径、字节数或哈希')
            name, count, expected = (entry[key] for key in ('archive_path', 'byte_size', 'sha256'))
            if not isinstance(name, str) or not name.startswith('files/') or name in verified or name not in names:
                raise ValueError('备份文件缺失或路径重复')
            if type(count) is not int or not 0 < count <= MAX_ATTACHMENT_BYTES or archive.getinfo(name).file_size != count:
                raise ValueError(f'{name} 的文件大小与清单不一致')
            if not isinstance(expected, str) or not re.fullmatch(r'[a-f0-9]{64}', expected):
                raise ValueError(f'{name} 的备份清单 SHA-256 无效')
            digest = sha256()
            with archive.open(name) as stream:
                while data := stream.read(1024 * 1024):
                    digest.update(data)
            if digest.hexdigest() != expected:
                raise ValueError(f'{name} 的文件 SHA-256 与清单不一致')
            verified.add(name)
        if verified | {'manifest.json'} != set(names):
            raise ValueError('备份含未列入清单的文件')
        if evidence_path is not None:
            evidence = json.loads(Path(evidence_path).read_text(encoding='utf-8-sig'))
            if not isinstance(evidence, dict) or evidence.get('mode') != manifest['mode']:
                raise ValueError('备份与证据清单的工作区模式不一致')
            identifiers = ('source_id', 'attachment_id', 'version')
            expected = {tuple(row[key] for key in identifiers): (row['filename'], row['byte_size'], row['sha256'])
                        for row in evidence.get('attachments', []) if isinstance(row, dict)
                        and all(key in row for key in (*identifiers, 'filename', 'byte_size', 'sha256'))}
            if not expected:
                raise ValueError('独立证据 JSON 中没有附件记录')
            for entry in manifest['attachments']:
                identity = tuple(entry.get(key) for key in identifiers)
                if expected.get(identity) != (entry.get('filename'), entry['byte_size'], entry['sha256']):
                    raise ValueError(f'{entry["archive_path"]} 与独立证据 JSON 不一致')
        return {'mode': manifest['mode'], 'verified': len(verified), **({'matched_evidence': True} if evidence_path is not None else {})}


def file_fingerprint(path, suffix=None):
    digest = sha256()
    size = 0
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            if not size and suffix in ('.pdf', '.png', '.jpg', '.jpeg', '.tif', '.tiff', '.webp'):
                validate_contents(chunk, suffix)
            digest.update(chunk)
            size += len(chunk)
    if size == 0:
        raise ValueError('原件为空文件')
    return size, digest.hexdigest()


def register_external(app, source_id, path, *, field_only=False):
    from engineering23 import base_data, get_data, mode, source

    def applicable_source(db):
        data = get_data(db, base_data(app))
        if not field_only:
            return source(data, source_id)
        evidence = source(data, source_id, ('field',))
        if evidence.get('version') is None:
            raise ValueError('请选择已在当前工作区登记的现场观测来源')
        return evidence

    if field_only:
        with app.db() as db:
            applicable_source(db)
    filename, name_key, suffix = filename_key(path.name)
    size, digest = file_fingerprint(path, suffix)
    with app.db() as db:
        db.execute('BEGIN IMMEDIATE')
        evidence = applicable_source(db)
        item, added = save_attachment(db, evidence, (filename, name_key, b'', digest),
                                      delivery='external_file', byte_size=size)
        if added:
            app.audit(db, 'engineering23_attachment', {'attachment': item, 'mode': mode(app)})
    return {'mode': mode(app), 'attachment': item, 'added': added}


def verify_external(app, source_id, attachment_id, version, path, *, assessment_only=False):
    if not attachment_id or not version:
        raise ValueError('核验外部文件须指定附件编号和版本')
    params = {'source_id': source_id, 'attachment_id': attachment_id, 'version': version}
    with app.db() as db:
        if assessment_only:
            from engineering23 import base_data, get_data
            from field_observation import visible_sources

            allowed = {row['id'] for row in visible_sources(get_data(db, base_data(app)))}
            if source_id not in allowed:
                raise ValueError('请选择现场观测来源或可查阅的公开资料来源')
            params['_source_ids'] = allowed
        items = list_attachments(app, db, params)
    if not items or not items[0]['sha256']:
        raise ValueError('找不到有指纹的来源附件版本')
    item = items[0]
    size, digest = file_fingerprint(path)
    if (size, digest) != (item['byte_size'], item['sha256']):
        raise ValueError('指定文件与归档字节数或 SHA-256 不一致')
    return {'attachment': item, 'status': 'verified', 'actual_byte_size': size, 'actual_sha256': digest}


if __name__ == '__main__':
    import argparse
    import sys

    parser = argparse.ArgumentParser(description='核验评估证据备份，或为现场观测原件登记、核对文件指纹')
    parser.add_argument('path', type=Path, help='明确指定的本地原件或备份 ZIP 路径')
    parser.add_argument('--evidence', help='另行保存的现场观测证据 JSON 路径')
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument('--register-source', help='为指定工作区已登记的现场观测来源保存原件指纹')
    operation.add_argument('--verify-source', help='核对现场或公开评估资料原件与已有校验值')
    parser.add_argument('--state', type=Path, help='正式或演示工作区的状态目录')
    parser.add_argument('--attachment-id', help='用于核验的附件编号')
    parser.add_argument('--version', type=int, help='用于核验的附件版本号')
    args = parser.parse_args()
    try:
        if args.register_source or args.verify_source:
            from server import App

            app = App(state=args.state)
            if args.register_source:
                result = register_external(app, args.register_source, args.path, field_only=True)
            else:
                result = verify_external(app, args.verify_source, args.attachment_id, args.version, args.path,
                                         assessment_only=True)
        else:
            result = verify_backup(args.path, args.evidence)
        sys.stdout.reconfigure(encoding='utf-8')
        print(json.dumps(result, ensure_ascii=False))
    except (BadZipFile, OSError, UnicodeError, ValueError, RuntimeError, TypeError) as failure:
        parser.exit(1, f'{failure}\n')
