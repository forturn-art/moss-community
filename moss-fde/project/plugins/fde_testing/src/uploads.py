"""Owner-bound temporary uploads; small frames, bounded disk and explicit cleanup."""
import base64
import hashlib
from pathlib import Path
import tempfile
import time
import uuid

MAX_FILE_BYTES = 120517260
CHUNK_BYTES = 256 * 1024
UPLOAD_TTL = 15 * 60
MAX_ACTIVE = 4
MATERIAL_EXTENSIONS = {'.pdf', '.docx', '.xlsx', '.xls', '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff', '.txt', '.md', '.csv', '.json'}


def filename(value):
    if not isinstance(value, str) or not value or len(value) > 160 or any(c in value for c in '/\\\x00'):
        raise ValueError('材料名称无效')
    return value


class Uploads:
    """Called under the plugin lock; paths never come from a request."""
    def __init__(self):
        self.root = tempfile.TemporaryDirectory(prefix='dsh-fde-uploads-')
        self.items = {}

    def close(self):
        self.items.clear()
        self.root.cleanup()

    def discard(self, key):
        item = self.items.pop(key, None)
        if item:
            item['path'].unlink(missing_ok=True)

    def expire(self):
        for key, item in list(self.items.items()):
            if time.monotonic() - item['at'] > UPLOAD_TTL:
                self.discard(key)

    def get(self, principal, key):
        self.expire()
        item = self.items.get(key) if isinstance(key, str) else None
        if not item or item['owner'] != (principal.tenant_id, principal.account_id):
            raise ValueError('上传不存在或已过期，请重新选择文件')
        return item

    def begin(self, principal, payload):
        self.expire()
        name = filename(payload.get('name'))
        size, purpose = payload.get('size'), payload.get('purpose')
        if type(size) is not int or not 0 < size <= MAX_FILE_BYTES:
            raise ValueError('单文件上限120.52MB（120517260字节），空文件不能上传')
        if purpose not in {'material', 'cases', 'regression_input', 'regression_baseline', 'fixture_input', 'fixture_reference'}:
            raise ValueError('上传用途无效')
        suffix = Path(name).suffix.lower()
        extensions = {'regression_input': {'.xlsx', '.xls'}, 'regression_baseline': {'.zip'}, 'cases': {'.xlsx'}, 'fixture_input': {'.pdf', '.png', '.jpg', '.jpeg', '.webp'}, 'fixture_reference': {'.pdf'}}.get(purpose, MATERIAL_EXTENSIONS)
        if suffix not in extensions:
            raise ValueError('材料支持PDF、DOCX、XLSX和文本；Excel案例导入请使用.xlsx格式')
        owner = (principal.tenant_id, principal.account_id)
        if any(item['owner'] == owner for item in self.items.values()) or len(self.items) >= MAX_ACTIVE:
            raise ValueError('已有文件正在上传，请取消或完成后重试')
        key = uuid.uuid4().hex
        path = Path(self.root.name) / key
        path.touch(mode=0o600, exist_ok=False)
        self.items[key] = dict(owner=owner, path=path, name=name, size=size, purpose=purpose,
                               offset=0, at=time.monotonic(), digest=hashlib.sha256())
        return {'upload_id': key, 'chunk_bytes': CHUNK_BYTES}

    def append(self, principal, payload):
        key = payload.get('upload_id')
        item = self.get(principal, key)
        encoded, offset = payload.get('base64'), payload.get('offset')
        if type(offset) is not int or offset != item['offset']:
            raise ValueError('上传分块顺序不一致，请重新选择文件')
        try:
            if not isinstance(encoded, str) or not 0 < len(encoded) <= 4 * ((CHUNK_BYTES + 2) // 3):
                raise ValueError()
            raw = base64.b64decode(encoded, validate=True)
            if not raw or len(raw) > CHUNK_BYTES or offset + len(raw) > item['size']:
                raise ValueError()
        except ValueError:
            self.discard(key)
            raise ValueError('上传分块无效或超过声明大小，已清理本次上传') from None
        with item['path'].open('ab') as stream:
            stream.write(raw)
        item['digest'].update(raw)
        item.update(offset=offset + len(raw), at=time.monotonic())
        return {'offset': item['offset']}

    def finish(self, principal, key, reader):
        item = self.get(principal, key)
        try:
            if item['offset'] != item['size'] or item['path'].stat().st_size != item['size']:
                raise ValueError('上传尚未完整接收，请重新选择文件')
            result = reader(item['name'], item['path'], item['purpose'])
            result.update(source_sha256=item['digest'].hexdigest(), source_bytes=item['size'])
            return result
        finally:
            self.discard(key)
