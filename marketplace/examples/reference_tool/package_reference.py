"""Build the five source members in the format accepted by the market and host."""
import gzip
import io
import tarfile
from pathlib import Path

root = Path(__file__).resolve().parent
names = ('DESIGN.md', 'LICENSE.txt', 'market_reference_tool/__init__.py', 'plugin.json', 'pyproject.toml')
archive = io.BytesIO()
with tarfile.open(fileobj=archive, mode='w', format=tarfile.USTAR_FORMAT) as tar:
    for name in names:
        path = root / name
        if path.resolve() != path or not path.is_file():
            raise SystemExit('Missing regular source file: ' + name)
        data = path.read_bytes()
        entry = tarfile.TarInfo(name)
        entry.size = len(data)
        entry.mode = 0o644
        tar.addfile(entry, io.BytesIO(data))
target = root.parent / 'reference-tool-1.0.1.tar.gz'
with target.open('wb') as destination:
    with gzip.GzipFile(filename='', mode='wb', fileobj=destination, mtime=0, compresslevel=9) as compressed:
        compressed.write(archive.getvalue())
print(target.name)
