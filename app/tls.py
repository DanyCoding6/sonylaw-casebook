"""Secure (HTTPS) connection inside the office.

On first start the main PC makes its own small certificate authority and a
certificate for itself. The app installer on each other PC trusts that
authority, so traffic between PCs is encrypted and nobody else's
certificate is trusted for it."""
import datetime
import ipaddress
import os
import socket

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def _local_names():
    host = socket.gethostname()
    names = {host, host.lower(), "localhost"}
    try:
        fqdn = socket.getfqdn()
        if fqdn:
            names.add(fqdn)
    except Exception:
        pass
    ips = {"127.0.0.1"}
    try:
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    try:  # the address used to reach the network
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return names, ips


def ensure(cert_dir: str):
    os.makedirs(cert_dir, exist_ok=True)
    ca_crt, ca_key = os.path.join(cert_dir, "casebook-ca.crt"), os.path.join(cert_dir, "casebook-ca.key")
    srv_crt, srv_key = os.path.join(cert_dir, "server.crt"), os.path.join(cert_dir, "server.key")
    now = datetime.datetime.now(datetime.timezone.utc)

    if not os.path.exists(ca_crt):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Casebook Sony Law office CA")])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=3650))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
                .sign(key, hashes.SHA256()))
        open(ca_key, "wb").write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))
        open(ca_crt, "wb").write(cert.public_bytes(serialization.Encoding.PEM))
        if os.path.exists(srv_crt):
            os.remove(srv_crt)

    names, ips = _local_names()
    if os.path.exists(srv_crt):
        cur = x509.load_pem_x509_certificate(open(srv_crt, "rb").read())
        san = cur.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        have = set(san.get_values_for_type(x509.DNSName)) | {str(i) for i in san.get_values_for_type(x509.IPAddress)}
        if names | ips <= have and cur.not_valid_after_utc > now + datetime.timedelta(days=30):
            return srv_crt, srv_key, ca_crt

    ca_key_obj = serialization.load_pem_private_key(open(ca_key, "rb").read(), None)
    ca_cert = x509.load_pem_x509_certificate(open(ca_crt, "rb").read())
    key = ec.generate_private_key(ec.SECP256R1())
    sans = [x509.DNSName(n) for n in sorted(names)] + [x509.IPAddress(ipaddress.ip_address(i)) for i in sorted(ips)]
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, socket.gethostname())]))
            .issuer_name(ca_cert.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=397))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(ca_key_obj, hashes.SHA256()))
    open(srv_key, "wb").write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                serialization.NoEncryption()))
    open(srv_crt, "wb").write(cert.public_bytes(serialization.Encoding.PEM))
    return srv_crt, srv_key, ca_crt
