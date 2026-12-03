from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import socket

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import psutil


def private_address(requested: str | None) -> IPv4Address:
    lans = [IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    vpn = IPv4Network("100.64.0.0/10")
    interfaces = psutil.net_if_stats()
    candidates = []
    for name, addresses in psutil.net_if_addrs().items():
        if name not in interfaces or not interfaces[name].isup:
            continue
        for item in addresses:
            if item.family == socket.AF_INET:
                ip = IPv4Address(item.address)
                if any(ip in network for network in lans) or (requested and ip in vpn):
                    candidates.append(
                        (
                            not any(
                                s in name.lower() for s in ("wi-fi", "wifi", "wlan")
                            ),
                            name,
                            ip,
                        )
                    )
    for _, _, ip in sorted(candidates):
        if not requested or str(ip) == requested:
            return ip
    raise SystemExit(
        "Connect the PC to private Wi-Fi or specify an assigned private IPv4 address with --address."
    )


def create_certificate(directory: Path, ip: IPv4Address):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Project Invest phone viewer")]
    )
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=7))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip)]), False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = directory / "viewer.crt", directory / "viewer.key"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    with os.fdopen(
        os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as out:
        out.write(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
    return (
        cert_path,
        key_path,
        certificate.fingerprint(hashes.SHA256()).hex(":").upper(),
    )
