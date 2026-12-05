"""Verify the extracted delivery against its original SHA-256 inventory."""
import csv
import hashlib
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    failed = 0
    count = 0
    with (root / '交接文件清单.csv').open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            name = row['包内相对路径']
            path = root / name
            count += 1
            try:
                if path.stat().st_size != int(row['字节数']):
                    raise ValueError('大小不一致')
                with path.open('rb') as f:
                    if hashlib.file_digest(f, 'sha256').hexdigest() != row['SHA-256']:
                        raise ValueError('SHA-256 不一致')
            except (OSError, ValueError) as e:
                failed += 1
                print(f'{name}  {e}')
    print(f'已核对 {count} 个文件，其中 {failed} 个缺失或变更。')
    return int(failed != 0)


if __name__ == '__main__':
    sys.exit(main())
