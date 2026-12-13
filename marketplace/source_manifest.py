"""Check or refresh the explicitly reviewed release-file list."""
import argparse
import hashlib
from pathlib import Path

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
group = parser.add_mutually_exclusive_group(required=True)
group.add_argument('--check', action='store_true')
group.add_argument('--refresh', action='store_true')
args = parser.parse_args()
manifest = root / 'SOURCE-FILES.sha256'
lines = []
for line in manifest.read_text().splitlines():
    _, name = line.split('  ', 1)
    path = root / name
    if path.resolve() != path or not path.is_relative_to(root) or path == root:
        raise SystemExit('Invalid source path')
    lines.append(hashlib.sha256(path.read_bytes()).hexdigest() + '  ' + name)
result = '\n'.join(lines) + '\n'
if args.refresh:
    manifest.write_text(result)
elif result != manifest.read_text():
    raise SystemExit('Release source differs from its manifest')
print(f'{len(lines)} source files verified')
