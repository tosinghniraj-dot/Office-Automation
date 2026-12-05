"""
HTTPS on the office network.

    python serve.py --https     makes (or renews) the certificates and switches HTTPS on in config.env

Two certificates are made on the server PC, in certs/ (never committed, never shared):
  * office-ca.crt / office-ca.key — the office's own certificate authority (10 years). Each office PC and phone
    trusts it once (install office-ca.crt). It is NAME-CONSTRAINED: it can vouch only for this PC's name,
    "localhost" and private network addresses — never for a real website — so even if its key were stolen it could
    not be used to impersonate a bank or a government portal.
  * server.crt / server.key — this PC's certificate (2 years), for its name and current office IP addresses.
    Run --https again if the PC's IP address changes or the certificate nears expiry; the CA stays the same, so
    nothing needs reinstalling on the other PCs.
"""
import datetime
import ipaddress
import socket
from pathlib import Path

PRIVATE_NETS = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"]


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _write_key(path, key):
    from cryptography.hazmat.primitives import serialization

    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _load(cert_path, key_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    return (x509.load_pem_x509_certificate(cert_path.read_bytes()),
            serialization.load_pem_private_key(key_path.read_bytes(), password=None))


def hostnames():
    name = socket.gethostname()
    out = ["localhost", name]
    if "." not in name:
        out.append(f"{name}.local")
    return [n.lower() for n in dict.fromkeys(out)]


def permitted_networks(ips=()):
    """Private ranges, plus this PC's own address if the office uses a non-private range."""
    nets = [ipaddress.ip_network(n) for n in PRIVATE_NETS]
    for ip in ips:
        addr = ipaddress.ip_address(ip)
        if addr.version == 4 and not any(addr in n for n in nets):
            nets.append(ipaddress.ip_network(f"{ip}/32"))
    return nets


def make_ca(folder, firm_name="Office", ips=()):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{firm_name[:40]} office network CA"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, firm_name[:60])])
    permitted = [x509.DNSName(h) for h in hostnames()] + [x509.IPAddress(n) for n in permitted_networks(ips)]
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(_now() - datetime.timedelta(days=1))
            .not_valid_after(_now() + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                         content_commitment=False, key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    return cert, key


def make_server(ca_cert, ca_key, ips):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    names = hostnames()
    alt = [x509.DNSName(n) for n in names] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ["127.0.0.1", *ips]]
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[1])]))
            .issuer_name(ca_cert.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(_now() - datetime.timedelta(days=1))
            .not_valid_after(_now() + datetime.timedelta(days=730))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    return cert, key


def ensure_certificates(folder, ips, firm_name="Office"):
    """Make the CA once and a fresh server certificate. Returns (server_crt, server_key, ca_crt) paths."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    folder = Path(folder)
    folder.mkdir(exist_ok=True)
    ca_crt, ca_key = folder / "office-ca.crt", folder / "office-ca.key"
    if ca_crt.exists() and ca_key.exists():
        ca_cert, ca_k = _load(ca_crt, ca_key)
    else:
        ca_cert, ca_k = make_ca(folder, firm_name, ips)
        ca_crt.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
        _write_key(ca_key, ca_k)
    allowed = ca_cert.extensions.get_extension_for_class(x509.NameConstraints).value.permitted_subtrees
    nets = [g.value for g in allowed if isinstance(g, x509.IPAddress)]
    ips = [i for i in ips if i and any(ipaddress.ip_address(i) in n for n in nets)]  # outside the CA's limits: left out
    cert, key = make_server(ca_cert, ca_k, ips)
    (folder / "server.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM)
                                        + ca_cert.public_bytes(serialization.Encoding.PEM))
    _write_key(folder / "server.key", key)
    return folder / "server.crt", folder / "server.key", ca_crt


def fingerprint(cert_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes

    cert = x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
    return ":".join(f"{b:02X}" for b in cert.fingerprint(hashes.SHA256()))


def expires(cert_path):
    from cryptography import x509

    return x509.load_pem_x509_certificate(Path(cert_path).read_bytes()).not_valid_after_utc
