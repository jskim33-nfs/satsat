"""마스터 키 관리 명령.

  python -m satsat.security.keycli init                 # 최초 1회: 키 생성 (이미 있으면 그대로)
  python -m satsat.security.keycli backup --out F:\\satsat-key.json   # 비밀번호로 암호화한 백업
  python -m satsat.security.keycli restore --file F:\\satsat-key.json # 새 PC·재설치 후 복원

백업 파일과 비밀번호는 PC 밖에 따로 보관한다.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from satsat.security.keys import (
    DEFAULT_CREDENTIAL_TARGET,
    KeyStoreError,
    WindowsCredentialKeyProvider,
    export_key_backup,
    import_key_backup,
)


def _ask_new_passphrase() -> str:
    first = getpass.getpass("백업 비밀번호(10자 이상): ")
    if first != getpass.getpass("한 번 더 입력: "):
        sys.exit("비밀번호가 서로 다릅니다.")
    return first


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="샅샅 마스터 키 관리")
    ap.add_argument("--target", default=DEFAULT_CREDENTIAL_TARGET)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    b = sub.add_parser("backup")
    b.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("restore")
    r.add_argument("--file", type=Path, required=True)
    r.add_argument("--force", action="store_true", help="기존 키를 덮어쓴다 (주의)")
    args = ap.parse_args(argv)

    if args.cmd == "init":
        existing = WindowsCredentialKeyProvider(args.target)._read()
        WindowsCredentialKeyProvider(args.target, create=True).master_key()
        print(
            "이미 키가 있습니다."
            if existing
            else "새 마스터 키를 만들었습니다. 바로 backup 하세요."
        )
    elif args.cmd == "backup":
        key = WindowsCredentialKeyProvider(args.target).master_key()
        export_key_backup(key, _ask_new_passphrase(), args.out)
        print(f"백업 완료: {args.out} — PC 밖에 보관하세요.")
    else:
        provider = WindowsCredentialKeyProvider(args.target)
        if provider._read() is not None and not args.force:
            sys.exit("이미 키가 있습니다. 덮어쓰려면 --force (기존 데이터는 못 열게 됩니다).")
        try:
            key = import_key_backup(args.file, getpass.getpass("백업 비밀번호: "))
        except KeyStoreError as e:
            sys.exit(str(e))
        provider.store(key)
        print("복원 완료.")


if __name__ == "__main__":
    main()
