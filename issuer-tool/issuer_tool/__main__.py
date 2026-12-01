"""Issuer tool for Campus Lab Access: create issuer keys and sign credentials locally."""

import argparse
import getpass
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from issuer_tool.chain import ChainCheckError, load_deployment
from issuer_tool.credentials import DAY, CredentialError, load_credential
from issuer_tool.files import FileProtectionError
from issuer_tool.issue import issue
from issuer_tool.issuers import BY_CREDENTIAL_TYPE, BY_PRIMARY_TYPE, ISSUERS
from issuer_tool.revoke import revoke
from issuer_tool.verify import verify_credential
from issuer_tool.keystore import MIN_PASSWORD_LENGTH, KeystoreError, create_keystore, keystore_path, write_addresses_file

TOOL_DIR = Path(__file__).resolve().parent.parent
KEYS_DIR = TOOL_DIR / "keys"
CREDENTIALS_DIR = TOOL_DIR / "credentials"
ADDRESSES_FILE = TOOL_DIR / "addresses.json"
DEPLOYMENT_FILE = TOOL_DIR.parent / "contracts" / "deployments" / "localhost.json"
DEFAULT_RPC = "http://127.0.0.1:8545"

KNOWN_ERRORS = (KeystoreError, CredentialError, ChainCheckError, FileProtectionError)


def _iso(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%d %H:%M UTC")


def cmd_init_keys(args) -> int:
    names = args.issuer or list(ISSUERS)
    for name in names:
        if keystore_path(KEYS_DIR, name).exists():
            if args.issuer:
                raise KeystoreError(f"refusing to overwrite the existing keystore for {name}")
            print(f"{name}: keystore already exists, left unchanged")
            continue
        label = ISSUERS[name].label
        password = getpass.getpass(f"new password for the {label} key (at least {MIN_PASSWORD_LENGTH} characters): ")
        if getpass.getpass(f"repeat the {label} password: ") != password:
            raise KeystoreError(f"passwords for {name} do not match, nothing was created")
        address = create_keystore(KEYS_DIR, name, password)
        print(f"{name}: created key {address}")
    write_addresses_file(KEYS_DIR, ADDRESSES_FILE)
    print(f"public addresses saved to {ADDRESSES_FILE.relative_to(TOOL_DIR.parent)}")
    return 0


def cmd_addresses(args) -> int:
    for name, entry in write_addresses_file(KEYS_DIR, ADDRESSES_FILE).items():
        print(f"{name:16} {entry['credentialType']:16} {entry['address']}")
    return 0


def cmd_issue(args) -> int:
    credential_type = args.type.replace("-", "_")
    issuer = BY_CREDENTIAL_TYPE[credential_type]
    fields = {
        "enrollment": {"department": args.department},
        "safety_training": {"trainingId": args.training},
        "lab_permission": {"labId": args.lab, "accessRole": args.role},
    }[credential_type]
    fields = {key: value for key, value in fields.items() if value is not None}
    now = int(time.time())
    valid_from = now + args.starts_in_days * DAY
    path, document = issue(
        keys_dir=KEYS_DIR,
        issuer_name=issuer.name,
        get_password=lambda: getpass.getpass(f"password for the {issuer.label} key: "),
        holder=args.holder,
        student_id=args.student_id,
        valid_from=valid_from,
        valid_until=valid_from + args.days * DAY,
        fields=fields,
        deployment=load_deployment(args.deployment),
        rpc_url=args.rpc,
        out_dir=CREDENTIALS_DIR,
        now=now,
    )
    print(f"issued {credential_type} credential {document['message']['credentialId']}")
    print(f"credential hash {document['credentialHash']}")
    print(f"saved {path.relative_to(TOOL_DIR.parent)}")
    return 0


def cmd_verify(args) -> int:
    document = load_credential(args.file)
    deployment = load_deployment(args.deployment)
    # a signature alone only proves who signed, the full check also asks the deployed contract
    issuer = verify_credential(document, deployment, args.rpc)
    message = document["message"]
    issuer_info = BY_PRIMARY_TYPE[document["primaryType"]]
    print(f"valid: {issuer_info.credential_type} credential from active issuer {issuer}, not revoked")
    print(f"valid {_iso(message['validFrom'])} to {_iso(message['validUntil'])} for this deployment on chain {deployment.chain_id}")
    return 0


def cmd_revoke(args) -> int:
    document = load_credential(args.file)
    label = BY_PRIMARY_TYPE.get(document.get("primaryType"))
    credential_type, revocation = revoke(
        keys_dir=KEYS_DIR,
        document=document,
        get_password=lambda: getpass.getpass(f"password for the {label.label if label else 'issuer'} key: "),
        deployment=load_deployment(args.deployment),
        rpc_url=args.rpc,
        wait=args.wait,
    )
    print(f"revoked {credential_type} credential {document['credentialHash']}")
    print(f"confirmed in block {revocation.block}, transaction {revocation.tx_hash}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m issuer_tool", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init-keys", help="create encrypted keys for the issuers that have none yet")
    p.add_argument("--issuer", action="append", choices=list(ISSUERS), help="only this issuer, may repeat")
    p.set_defaults(run=cmd_init_keys)

    p = sub.add_parser("addresses", help="show issuer addresses and refresh addresses.json")
    p.set_defaults(run=cmd_addresses)

    p = sub.add_parser("issue", help="sign a credential for a student wallet")
    p.add_argument("type", choices=["enrollment", "safety-training", "lab-permission"])
    p.add_argument("--holder", required=True, help="student wallet address")
    p.add_argument("--student-id", required=True, help="fictional id such as TEST-0001")
    p.add_argument("--days", type=int, required=True, help="how many days the credential is valid")
    p.add_argument("--starts-in-days", type=int, default=0)
    p.add_argument("--department", help="enrollment only")
    p.add_argument("--training", help="safety training only, for example general-lab-safety")
    p.add_argument("--lab", help="lab permission only, for example lab-101")
    p.add_argument("--role", help="lab permission only, for example student")
    p.add_argument("--rpc", default=DEFAULT_RPC)
    p.add_argument("--deployment", type=Path, default=DEPLOYMENT_FILE)
    p.set_defaults(run=cmd_issue)

    p = sub.add_parser("revoke", help="revoke a credential this machine's issuer signed, on chain")
    p.add_argument("file", type=Path)
    p.add_argument("--wait", type=float, default=30.0, help="seconds to wait for confirmation")
    p.add_argument("--rpc", default=DEFAULT_RPC)
    p.add_argument("--deployment", type=Path, default=DEPLOYMENT_FILE)
    p.set_defaults(run=cmd_revoke)

    p = sub.add_parser("verify", help="check a saved credential's signature, validity, issuer and revocation")
    p.add_argument("file", type=Path)
    p.add_argument("--rpc", default=DEFAULT_RPC)
    p.add_argument("--deployment", type=Path, default=DEPLOYMENT_FILE)
    p.set_defaults(run=cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except KNOWN_ERRORS as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
