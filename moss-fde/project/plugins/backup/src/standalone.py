"""Local destination boundary for the independent backup plugin."""
from pathlib import Path

from .service import BackupService


class StandaloneBackupService(BackupService):
    def __init__(self, root, *args, **kwargs):
        self.vault = Path(root).resolve().parents[1] / 'backup-vault'
        if self.vault.is_symlink():
            raise ValueError('备份目录不能是符号链接')
        super().__init__(root, *args, **kwargs)

    def _check_destination(self, data):
        if data.get('kind') != 'local' or data.get('mount_root'):
            raise ValueError('当前只接通本实例的备份目录')
        raw = data.get('root')
        if not isinstance(raw,str) or not raw:
            raise ValueError('请选择独立备份目录')
        path = Path(raw)
        if (not path.is_absolute() or path == self.vault or not path.is_relative_to(self.vault)
                or path.resolve() != path or any(p.is_symlink() for p in (path,*path.parents))):
            raise ValueError('只允许使用本实例备份目录下的子目录')
        return data

    def objects(self, p):
        return [o for o in super().objects(p) if o['target_id'] in self.providers]

    def save_destination(self, p, data):
        return super().save_destination(p, self._check_destination(data))

    def probe_destination(self, p, data):
        return super().probe_destination(p, self._check_destination(data))

    def save_policy(self, p, data):
        if type(data.get('timeout_seconds', 300)) is not int or not 1 <= data.get('timeout_seconds', 300) <= 300:
            raise ValueError('手动执行限时为 1 至 300 秒')
        return super().save_policy(p, {'timeout_seconds':300, **data})

    def storage(self, p, id, revision=None):
        dest = (self.catalog.get('destination_revision', id + ':' + str(revision), p)
                if revision is not None else self.destination(p, id))
        self._check_destination(dest)
        return super().storage(p, id, revision)
