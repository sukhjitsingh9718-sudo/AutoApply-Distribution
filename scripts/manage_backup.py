"""Create a Windows-protected profile archive or restore into a NEW directory."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    from config.settings import get_data_dir
    from core.backup import create_backup, restore_backup

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['create','restore'])
    parser.add_argument('archive', type=Path)
    parser.add_argument('--data-dir', type=Path)
    args = parser.parse_args()
    if args.operation == 'restore':
        if args.data_dir is None:
            parser.error('Restore requires --data-dir pointing to a new empty directory')
        result = restore_backup(args.archive, args.data_dir)
    else:
        result = create_backup(args.data_dir or get_data_dir(), args.archive)
    print('AUTOAPPLY_BACKUP_OK', result)


if __name__ == '__main__':
    main()
