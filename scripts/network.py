"""Operate the isolated, two-organization Fabric classroom network."""

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.request import urlretrieve

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".fabric"
SAMPLES_COMMIT = "5789681b4f4d24e58fa40f19a69f5496892374b6"
VERSION = "3.1.5"
NETWORK = RUNTIME / "fabric-samples-main" / "test-network"
TOOLS = RUNTIME / "tools"
BIN = TOOLS / "bin"
ARTIFACTS = RUNTIME / "channel-artifacts"
EXE = ".exe" if os.name == "nt" else ""
DOCKER = ["docker", "--context", "desktop-linux"] if os.name == "nt" else ["docker"]
COMPOSE = DOCKER + ["compose", "-p", "block-custody", "-f", str(NETWORK / "compose" / "custody.yaml")]
BFT_COMPOSE = NETWORK / "compose" / "custody-bft.yaml"
ORGS = {"org1": ("Org1MSP", 7051), "org2": ("Org2MSP", 9051)}
# SmartBFT ordering nodes: name, listen port and admin port. The first node also serves the
# pre-audit Raft channel. With four nodes the service tolerates one faulty node (3f+1, f=1).
ORDERERS = (("orderer", 7050, 7053), ("orderer2", 7052, 7055), ("orderer3", 7056, 7057), ("orderer4", 7058, 7059))
CA_IMAGE = "hyperledger/fabric-ca:1.5.15"
CA_HOME = RUNTIME / "ca"
IDENTITIES = RUNTIME / "identities"
# Fabric CA identities and the custody.role attribute embedded in each enrollment certificate.
# "unassigned" has no role and "impostor" holds a company role issued by the laboratory's CA;
# both exist only to show that the contract refuses them.
CA_USERS = {
    "org1": (("responder", "responder"), ("lead", "response-lead"), ("unassigned", None)),
    "org2": (("examiner", "lab-examiner"), ("impostor", "responder")),
}
# Name the endorsement policy instead of inheriting the channel's MAJORITY default, which would
# stop requiring the laboratory's peer as soon as a third organization joined the channel.
ENDORSEMENT_POLICY = "AND(" + ",".join(f"'{msp}.peer'" for msp, _ in ORGS.values()) + ")"


def git_top():
    """The repository root; the release tags keep chaincode/ and client/ at their top level."""
    found = subprocess.run(["git", "-c", f"safe.directory=*", "rev-parse", "--show-toplevel"], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.strip()
    return Path(found)


def run(*args, cwd=ROOT, env=None, capture=False):
    result = subprocess.run(
        [str(arg) for arg in args], cwd=cwd, env=env, text=True,
        capture_output=capture, check=False,
    )
    if result.returncode:
        if capture:
            print(result.stdout)
            print(result.stderr)
        raise RuntimeError(f"{Path(str(args[0])).name} exited with code {result.returncode}")
    return result.stdout.strip() if capture else None


def download(url, path):
    if path.exists() and path.stat().st_size:
        return
    partial = path.with_suffix(path.suffix + ".partial")
    print(f"Downloading {path.name}", flush=True)
    urlretrieve(url, partial)
    partial.replace(path)


def prepare():
    RUNTIME.mkdir(exist_ok=True)
    if not NETWORK.is_dir():
        archive = RUNTIME / "samples.zip"
        download(f"https://codeload.github.com/hyperledger/fabric-samples/zip/{SAMPLES_COMMIT}", archive)
        with zipfile.ZipFile(archive) as samples:
            assert samples.comment.decode("ascii") == SAMPLES_COMMIT
            top = samples.namelist()[0].rstrip("/")
            samples.extractall(RUNTIME)
        if top != NETWORK.parent.name:
            (RUNTIME / top).rename(NETWORK.parent)
    tools = ("cryptogen", "configtxgen", "osnadmin")
    if not all((BIN / f"{tool}{EXE}").is_file() for tool in tools):
        platform = "windows" if os.name == "nt" else "linux"
        archive = RUNTIME / f"fabric-{platform}-amd64.tar.gz"
        download(
            f"https://github.com/hyperledger/fabric/releases/download/v{VERSION}/"
            f"hyperledger-fabric-{platform}-amd64-{VERSION}.tar.gz",
            archive,
        )
        TOOLS.mkdir(exist_ok=True)
        BIN.mkdir(exist_ok=True)
        wanted = {f"bin/{tool}{EXE}" for tool in tools}
        with tarfile.open(archive, "r|gz") as release:
            for member in release:
                if member.name in wanted:
                    incoming = release.extractfile(member)
                    with incoming, (BIN / Path(member.name).name).open("wb") as output:
                        shutil.copyfileobj(incoming, output)
                    (BIN / Path(member.name).name).chmod(0o755)
                    wanted.remove(member.name)
                    if not wanted:
                        break
        if wanted:
            raise RuntimeError(f"Fabric tools missing from release archive: {sorted(wanted)}")


def fabric(name, *args, env=None, capture=False):
    return run(BIN / f"{name}{EXE}", *args, cwd=NETWORK, env=env, capture=capture)


def org_tls(org):
    return org_home(org) / "peers" / f"peer0.{org}.example.com" / "tls" / "ca.crt"


def org_home(org):
    return NETWORK / "organizations" / "peerOrganizations" / f"{org}.example.com"


def peer(org, *args, capture=False):
    return run(*DOCKER, "exec", "-e", "CORE_PEER_MSPCONFIGPATH=/demo-admin",
               "-e", "FABRIC_LOGGING_SPEC=WARNING",
               f"block-custody-peer0.{org}.example.com", "peer", *args, capture=capture)


def orderer_tls():
    return NETWORK / "organizations" / "ordererOrganizations" / "example.com" / "orderers" / "orderer.example.com" / "tls"


def up():
    prepare()
    config = NETWORK / "organizations" / "cryptogen"
    for org, target in (("org1", org_home("org1")), ("org2", org_home("org2")),
                        ("orderer", orderer_tls().parent)):
        if target.exists():
            continue
        original = config / f"crypto-config-{org}.yaml"
        if org == "org1":
            my_config = config / "custody-org1.yaml"
            data = original.read_text(encoding="utf-8")
            data, changed = re.subn(r"(Users:\s*\n\s*Count:) 1", r"\g<1> 2", data)
            if changed != 1:
                raise RuntimeError("expected one Org1 user count in the Fabric sample")
            my_config.write_text(data, encoding="utf-8")
            original = my_config
        fabric("cryptogen", "generate", f"--config={original}", f"--output={NETWORK / 'organizations'}")
    for config_file in (NETWORK / "organizations").glob("**/msp/config.yaml"):
        current = config_file.read_text(encoding="utf-8")
        portable = re.sub(r"(\sCertificate:\s+cacerts)\\", r"\1/", current)
        if portable != current:
            config_file.write_text(portable, encoding="utf-8")
    compose = NETWORK / "compose"
    config = (compose / "compose-test-net.yaml").read_text(encoding="utf-8")
    config = config.replace("name: fabric_test", "name: block_custody")
    config = re.sub(r"(container_name: )([^\n]+)", r"\g<1>block-custody-\2", config)
    config = re.sub(r"(image: hyperledger/fabric-\w+:)latest", rf"\g<1>{VERSION}", config)
    config = re.sub(r"(      - )(\d+:\d+)$", r"\g<1>127.0.0.1:\2", config, flags=re.MULTILINE)
    config = config.replace(
        "    working_dir: /root\n    command: peer",
        "      - ./docker/peercfg:/etc/hyperledger/peercfg:ro\n    working_dir: /root\n    command: peer",
    )
    ARTIFACTS.mkdir(exist_ok=True)
    shutil.copyfile(orderer_tls() / "ca.crt", ARTIFACTS / "orderer-ca.crt")
    for org in ORGS:
        host = f"peer0.{org}.example.com"
        marker = f"      - {host}:/var/hyperledger/production"
        admin = org_home(org) / "users" / f"Admin@{org}.example.com" / "msp"
        config = config.replace(
            marker,
            f'{marker}\n      - "{admin.as_posix()}:/demo-admin:ro"\n'
            f'      - "{ARTIFACTS.as_posix()}:/demo-artifacts:ro"',
        )
        shutil.copyfile(org_tls(org), ARTIFACTS / f"{org}-ca.crt")
    (compose / "custody.yaml").write_text(config, encoding="utf-8")
    run(*COMPOSE, "up", "-d")


def containers():
    names = run(*DOCKER, "container", "ls", "-a", "--format", "{{.Names}}\t{{.State}}", capture=True)
    return dict(line.split("\t", 1) for line in names.splitlines() if "\t" in line)


def orderers():
    """Add three ordering nodes beside the existing one so channels can use SmartBFT."""
    import yaml

    sample = yaml.safe_load((NETWORK / "compose" / "compose-bft-test-net.yaml").read_text(encoding="utf-8"))
    services, volumes = {}, {}
    for name, port, admin in ORDERERS[1:]:
        host = f"{name}.example.com"
        service = sample["services"][host]
        service["container_name"] = f"block-custody-{host}"
        service["image"] = f"hyperledger/fabric-orderer:{VERSION}"
        service["ports"] = [f"127.0.0.1:{port}:{port}", f"127.0.0.1:{admin}:{admin}"]
        services[host] = service
        volumes[host] = None
    override = {"volumes": volumes, "networks": {"test": {"name": "block_custody"}}, "services": services}
    BFT_COMPOSE.write_text(yaml.safe_dump(override, sort_keys=False), encoding="utf-8")
    run(*COMPOSE, "-f", BFT_COMPOSE, "up", "-d", *services)


def channel_config(consensus):
    """Write a configtx.yaml with anchor peers for the Raft or SmartBFT profile."""
    if consensus == "raft":
        source, directory, profile = NETWORK / "configtx" / "configtx.yaml", "custody-configtx", "ChannelUsingRaft"
    else:
        source, directory, profile = NETWORK / "bft-config" / "configtx.yaml", "custody-bft-configtx", "ChannelUsingBFT"
    config = source.read_text(encoding="utf-8")
    for org, (msp, port) in ORGS.items():
        marker = f"        Rule: \"OR('{msp}.peer')\""
        anchor = f"\n    AnchorPeers:\n      - Host: peer0.{org}.example.com\n        Port: {port}"
        config = config.replace(marker, marker + anchor)
    if consensus == "bft":
        # Match the Raft channel's 2 s batch window so the comparison measures consensus and
        # contract changes rather than a different block-cutting parameter.
        config, cut = re.subn(r"RequestBatchMaxInterval: \S+", "RequestBatchMaxInterval: 2s", config)
        config, forward = re.subn(r"RequestForwardTimeout: \S+", "RequestForwardTimeout: 5s", config)
        if cut != 1 or forward != 1:
            raise RuntimeError("unexpected SmartBFT options in the Fabric sample")
    config_directory = NETWORK / directory
    config_directory.mkdir(exist_ok=True)
    (config_directory / "configtx.yaml").write_text(config, encoding="utf-8")
    return config_directory, profile


def osnadmin(name, admin_port):
    tls = NETWORK / "organizations" / "ordererOrganizations" / "example.com" / "orderers" / f"{name}.example.com" / "tls"
    return ("-o", f"localhost:{admin_port}", "--ca-file", tls / "ca.crt",
            "--client-cert", tls / "server.crt", "--client-key", tls / "server.key")


def channel(name, consensus="raft"):
    if re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,30}", name) is None:
        raise ValueError("use a short, lower-case channel name")
    block = ARTIFACTS / f"{name}.block"
    config_directory, profile = channel_config(consensus)
    env = dict(os.environ, FABRIC_CFG_PATH=str(config_directory))
    if not block.exists():
        fabric("configtxgen", "-profile", profile, "-outputBlock", block, "-channelID", name, env=env)
    else:
        inspected = json.loads(fabric("configtxgen", "-inspectBlock", block, env=env, capture=True))
        header = inspected["data"]["data"][0]["payload"]["header"]["channel_header"]
        if header["channel_id"] != name or int(inspected["header"]["number"]) != 0:
            raise RuntimeError("the existing block does not match the requested channel genesis")
        kind = inspected["data"]["data"][0]["payload"]["data"]["config"]["channel_group"]["groups"]["Orderer"]["values"]["ConsensusType"]["value"]["type"]
        if kind.lower() != {"raft": "etcdraft", "bft": "bft"}[consensus]:
            raise RuntimeError(f"the existing block uses {kind} consensus")
    members = ORDERERS if consensus == "bft" else ORDERERS[:1]
    for orderer, _, admin_port in members:
        admin = osnadmin(orderer, admin_port)
        for attempt in range(5):
            try:
                result = fabric("osnadmin", "channel", "list", *admin, capture=True)
                joined = json.loads(result[result.index("{"):])["channels"]
                if name not in {item["name"] for item in joined or []}:
                    fabric("osnadmin", "channel", "join", "--channelID", name, "--config-block", block, *admin)
                break
            except RuntimeError:
                if attempt == 4:
                    raise
                time.sleep(2)
    for org in ORGS:
        listing = peer(org, "channel", "list", capture=True)
        if name not in {line.strip() for line in listing.splitlines()}:
            peer(org, "channel", "join", "-b", f"/demo-artifacts/{block.name}")


class DockerCA:
    """One organization's Fabric CA in a container on the network's Docker bridge."""

    def __init__(self, org, home, bootstrap):
        self.org, self.home, self.bootstrap = org, home, bootstrap
        self.service = f"block-custody-ca.{org}"
        self.server = "https://localhost:7054"
        self.registrar = "/etc/hyperledger/fabric-ca-server/registrar"

    def output(self, enrollment):
        return f"/identities/{enrollment}/msp"

    def start(self):
        state = containers().get(self.service)
        if state is None:
            root = org_home(self.org) / "ca"
            run(*DOCKER, "run", "-d", "--name", self.service, "--network", "block_custody",
                "--label", "block.custody=demo",
                "-v", f"{root.as_posix()}:/ca-root:ro",
                "-v", f"{self.home.as_posix()}:/etc/hyperledger/fabric-ca-server",
                "-v", f"{IDENTITIES.as_posix()}:/identities",
                "-e", f"FABRIC_CA_SERVER_CA_NAME=ca-{self.org}",
                "-e", f"FABRIC_CA_SERVER_CA_CERTFILE=/ca-root/ca.{self.org}.example.com-cert.pem",
                "-e", "FABRIC_CA_SERVER_CA_KEYFILE=/ca-root/priv_sk",
                "-e", "FABRIC_CA_SERVER_TLS_ENABLED=true",
                "-e", f"FABRIC_CA_SERVER_CSR_HOSTS=localhost,{self.service}",
                CA_IMAGE, "fabric-ca-server", "start", "-b",
                f"{self.bootstrap['user']}:{self.bootstrap['password']}")
        elif state != "running":
            run(*DOCKER, "start", self.service)

    def client(self, *args, capture=False):
        tls = "/etc/hyperledger/fabric-ca-server/tls-cert.pem"
        return run(*DOCKER, "exec", self.service, "fabric-ca-client", *args, "--tls.certfiles", tls, capture=capture)


def issue_enrollment(org, user, role):
    """Issue an enrollment certificate from the organization's CA key, as Fabric CA would.

    Used when the Fabric CA image is not available. The certificate carries the same attribute
    extension that fabric-ca-server writes (OID 1.2.3.4.5.6.7.8.1, a JSON object of attributes),
    so the contract reads custody.role through the standard cid library either way.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID, ObjectIdentifier
    import datetime

    root = org_home(org) / "ca"
    ca_cert_path = root / f"ca.{org}.example.com-cert.pem"
    issuer_cert = x509.load_pem_x509_certificate(ca_cert_path.read_bytes())
    issuer_key = serialization.load_pem_private_key((root / "priv_sk").read_bytes(), password=None)
    key = ec.generate_private_key(ec.SECP256R1())
    attributes = {"hf.Affiliation": "", "hf.EnrollmentID": user, "hf.Type": "client"}
    if role:
        attributes["custody.role"] = role
    now = datetime.datetime.now(datetime.timezone.utc)
    issuer_ski = issuer_cert.extensions.get_extension_for_class(x509.SubjectKeyIdentifier).value
    certificate = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "client"),
                                 x509.NameAttribute(NameOID.COMMON_NAME, user)]))
        .issuer_name(issuer_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                     crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(issuer_ski), critical=False)
        .add_extension(x509.UnrecognizedExtension(ObjectIdentifier("1.2.3.4.5.6.7.8.1"),
                                                  json.dumps({"attrs": attributes}, separators=(",", ":")).encode()),
                       critical=False)
        .sign(issuer_key, hashes.SHA256())
    )
    msp = IDENTITIES / f"{user}@{org}.example.com" / "msp"
    for folder in ("signcerts", "keystore", "cacerts"):
        (msp / folder).mkdir(parents=True, exist_ok=True)
    (msp / "signcerts" / "cert.pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    (msp / "keystore" / "priv_sk").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    shutil.copyfile(ca_cert_path, msp / "cacerts" / ca_cert_path.name)
    shutil.copyfile(org_home(org) / "msp" / "config.yaml", msp / "config.yaml")


def ca():
    """Run each organization's Fabric CA on its existing root and enroll the custody staff.

    The CA signs with the root already listed in the channel MSP, so its certificates are valid
    channel identities. Each person's role is an enrollment attribute (custody.role) embedded in
    the certificate, and each key store is written to its own directory under .fabric/identities.
    These local test credentials are for the synthetic classroom case only.
    """
    IDENTITIES.mkdir(parents=True, exist_ok=True)
    container = subprocess.run([*DOCKER, "image", "inspect", CA_IMAGE], capture_output=True).returncode == 0
    for org, users in CA_USERS.items():
        if not container:
            for user, role in users:
                if not (IDENTITIES / f"{user}@{org}.example.com" / "msp" / "signcerts").exists():
                    issue_enrollment(org, user, role)
                    print(f"Issued {user}@{org}.example.com" + (f" with custody.role={role}" if role else " without a custody role"))
            continue
        home = CA_HOME / org
        home.mkdir(parents=True, exist_ok=True)
        bootstrap_file = home / "bootstrap.json"
        if bootstrap_file.exists():
            bootstrap = json.loads(bootstrap_file.read_text(encoding="utf-8"))
        else:
            bootstrap = {"user": "admin", "password": secrets.token_urlsafe(18)}
            bootstrap_file.write_text(json.dumps(bootstrap), encoding="utf-8")
        authority = DockerCA(org, home, bootstrap)
        authority.start()
        _enroll(authority, org, users, bootstrap)


def _enroll(authority, org, users, bootstrap):
    server, caname, registrar = authority.server, f"ca-{org}", authority.registrar
    for attempt in range(30):
        try:
            authority.client("getcainfo", "-u", server, "--caname", caname, "-H", "/tmp/cainfo", capture=True)
            break
        except RuntimeError:
            if attempt == 29:
                raise
            time.sleep(1)
    address = server.removeprefix("https://")
    if not (authority.home / "registrar" / "msp" / "signcerts").exists():
        authority.client("enroll", "-u", f"https://{bootstrap['user']}:{bootstrap['password']}@{address}",
                         "--caname", caname, "-H", registrar)
    for user, role in users:
        enrollment = f"{user}@{org}.example.com"
        if (IDENTITIES / enrollment / "msp" / "signcerts").exists():
            continue
        password = secrets.token_urlsafe(18)
        attributes = ("--id.attrs", f"custody.role={role}:ecert") if role else ()
        # A rerun after a partial enrollment resets the secret instead of registering twice.
        if _registered(authority, user, caname, registrar):
            authority.client("identity", "modify", user, "--secret", password, "-u", server,
                             "--caname", caname, "-H", registrar)
        else:
            authority.client("register", "--id.name", user, "--id.secret", password, "--id.type", "client",
                             *attributes, "-u", server, "--caname", caname, "-H", registrar)
        authority.client("enroll", "-u", f"https://{user}:{password}@{address}", "--caname", caname,
                         "-M", authority.output(enrollment))
        print(f"Enrolled {enrollment}" + (f" with custody.role={role}" if role else " without a custody role"))


def _registered(authority, user, caname, registrar):
    try:
        authority.client("identity", "list", "--id", user, "-u", authority.server, "--caname", caname,
                         "-H", registrar, capture=True)
        return True
    except RuntimeError:
        return False


def tls_pair(org, common_name, *, server):
    """Issue a TLS key pair from the organization's TLS CA for the chaincode service or its peer client."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    import datetime

    tlsca = org_home(org) / "tlsca"
    issuer_cert = x509.load_pem_x509_certificate((tlsca / f"tlsca.{org}.example.com-cert.pem").read_bytes())
    issuer_key = serialization.load_pem_private_key((tlsca / "priv_sk").read_bytes(), password=None)
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    builder = (x509.CertificateBuilder()
               .subject_name(x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, f"{org}.example.com"),
                                        x509.NameAttribute(NameOID.COMMON_NAME, common_name)]))
               .issuer_name(issuer_cert.subject).public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=365))
               .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=False, content_commitment=False,
                                            data_encipherment=False, key_agreement=True, key_cert_sign=False,
                                            crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
               .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH if server
                                                     else ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False))
    if server:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(common_name)]), critical=False)
    cert = builder.sign(issuer_key, hashes.SHA256())
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
    return key_pem, cert.public_bytes(serialization.Encoding.PEM).decode(), issuer_cert.public_bytes(serialization.Encoding.PEM).decode()


def tgz(entries):
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as archive:
            for name, value in entries.items():
                info = tarfile.TarInfo(name)
                info.size = len(value)
                archive.addfile(info, io.BytesIO(value))
    return raw.getvalue()


def go_env():
    cache = ROOT / ".cache"
    return dict(os.environ, GOPATH=str(cache / "gopath"), GOMODCACHE=str(cache / "mod"),
                GOCACHE=str(cache / "build"), GOTELEMETRY="off")


def start_service(service, image, package_id, build, tls_dir=None):
    """Start a chaincode-as-a-service container, or confirm that the running one is this build."""
    state = containers().get(service)
    if state is not None:
        existing = json.loads(run(*DOCKER, "container", "inspect", service, capture=True))[0]
        if (existing["Config"]["Labels"].get("block.custody") != "demo"
                or f"CHAINCODE_ID={package_id}" not in existing["Config"]["Env"]
                or existing["Config"]["Entrypoint"] != ["/chaincode"]
                or existing["Config"]["User"] != "65532:65532"):
            raise RuntimeError("the channel already has a different chaincode service; use a fresh channel")
        with tempfile.NamedTemporaryFile(dir=build, prefix="running-chaincode-", delete=False) as copy:
            deployed = Path(copy.name)
        try:
            run(*DOCKER, "cp", f"{service}:/chaincode", deployed)
            with deployed.open("rb") as active, (build / "chaincode").open("rb") as candidate:
                if hashlib.file_digest(active, "sha256").digest() != hashlib.file_digest(candidate, "sha256").digest():
                    raise RuntimeError("the deployed chaincode binary differs; use a fresh channel")
        finally:
            deployed.unlink(missing_ok=True)
        if state != "running":
            run(*DOCKER, "start", service)
        return
    options = ["--network", "block_custody", "--label", "block.custody=demo", "-e", f"CHAINCODE_ID={package_id}"]
    if tls_dir is not None:
        options += ["-v", f"{tls_dir.as_posix()}:/tls:ro", "-e", "CHAINCODE_TLS_KEY=/tls/server.key",
                    "-e", "CHAINCODE_TLS_CERT=/tls/server.crt", "-e", "CHAINCODE_CLIENT_CA=/tls/client-ca.crt"]
    run(*DOCKER, "run", "-d", "--name", service, *options, image)


def deploy(name, version, source_ref):
    if re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,30}", name) is None:
        raise ValueError("use a short, lower-case channel name")
    image = f"block-custody/chaincode:{name}"
    build = RUNTIME / f"block-custody-cc-{name}"
    build.mkdir(exist_ok=True)
    source = ROOT
    if source_ref:
        if source_ref not in {"pre-audit", "post-audit"}:
            raise ValueError("use the pre-audit or post-audit source tag")
        archive = build / "source.zip"
        top = git_top()
        run("git", "-c", f"safe.directory={top.as_posix()}", "archive", "--format=zip", "-o",
            archive, source_ref, "chaincode", "client", cwd=top)
        source = Path(tempfile.mkdtemp(prefix="source-", dir=build))
        with zipfile.ZipFile(archive) as snapshot:
            snapshot.extractall(source)
    # The post-audit chaincode only serves mutually authenticated TLS; the pre-audit baseline
    # is deployed exactly as it was audited, as one plaintext service shared by both peers.
    secure = "CHAINCODE_TLS_KEY" in (source / "chaincode" / "main.go").read_text(encoding="utf-8")
    env = dict(go_env(), GOOS="linux", GOARCH="amd64", CGO_ENABLED="0")
    run("go", "build", "-buildvcs=false", "-trimpath", "-o", build / "chaincode", ".", cwd=source / "chaincode", env=env)
    (build / "Dockerfile").write_text(
        "FROM scratch\nCOPY --chmod=0555 chaincode /chaincode\nUSER 65532:65532\nENTRYPOINT [\"/chaincode\"]\n",
        encoding="utf-8",
    )
    run(*DOCKER, "build", "--quiet", "--tag", image, build)

    # Each organization runs its own chaincode service when TLS is on, so a peer only talks to
    # a service its own organization operates and authenticates.
    packages = {}
    for org in ORGS:
        service = f"block-custody-cc-{name}-{org}" if secure else f"block-custody-cc-{name}"
        label = f"evidence_{name}_{version}_{org}" if secure else f"evidence_{name}_{version}"
        connection = {"address": f"{service}:9999", "dial_timeout": "10s", "tls_required": False}
        tls_dir = None
        if secure:
            tls_dir = build / f"tls-{org}"
            tls_dir.mkdir(exist_ok=True)
            if not (tls_dir / "server.crt").exists():
                server_key, server_cert, ca_cert = tls_pair(org, service, server=True)
                client_key, client_cert, _ = tls_pair(org, f"peer0.{org}.example.com-chaincode-client", server=False)
                (tls_dir / "server.key").write_text(server_key, encoding="utf-8")
                (tls_dir / "server.crt").write_text(server_cert, encoding="utf-8")
                (tls_dir / "client-ca.crt").write_text(ca_cert, encoding="utf-8")
                (tls_dir / "connection.json").write_text(json.dumps({
                    "address": f"{service}:9999", "dial_timeout": "10s", "tls_required": True,
                    "client_auth_required": True, "client_key": client_key, "client_cert": client_cert,
                    "root_cert": ca_cert,
                }), encoding="utf-8")
            connection = json.loads((tls_dir / "connection.json").read_text(encoding="utf-8"))
        pack = ARTIFACTS / f"{label}.tar.gz"
        pack.write_bytes(tgz({
            "metadata.json": json.dumps({"type": "ccaas", "label": label}).encode(),
            "code.tar.gz": tgz({"connection.json": json.dumps(connection).encode()}),
        }))
        package_id = peer(org, "lifecycle", "chaincode", "calculatepackageid", f"/demo-artifacts/{pack.name}", capture=True)
        packages[org] = package_id
        if secure or org == next(iter(ORGS)):
            start_service(service, image, package_id, build, tls_dir)
        targets = (org,) if secure else tuple(ORGS)
        for target in targets:
            installed = json.loads(peer(target, "lifecycle", "chaincode", "queryinstalled", "--output", "json", capture=True))
            if package_id not in {item["package_id"] for item in installed.get("installed_chaincodes") or []}:
                peer(target, "lifecycle", "chaincode", "install", f"/demo-artifacts/{pack.name}")
        if not secure:
            packages = {target: package_id for target in ORGS}
            break

    orderer = ("-o", "orderer.example.com:7050", "--tls", "--cafile", "/demo-artifacts/orderer-ca.crt")
    definition = ("--channelID", name, "--name", "evidence", "--version", version, "--sequence", "1",
                  "--signature-policy", ENDORSEMENT_POLICY)
    committed = json.loads(peer("org1", "lifecycle", "chaincode", "querycommitted",
                                "--channelID", name, "--output", "json", capture=True))
    existing = next((item for item in (committed.get("chaincode_definitions") or [])
                     if item["name"] == "evidence"), None)
    if existing is not None:
        if existing["version"] != version or int(existing["sequence"]) != 1:
            raise RuntimeError("the channel already has a different chaincode definition")
    else:
        readiness = json.loads(peer("org1", "lifecycle", "chaincode", "checkcommitreadiness",
                                    *definition, "--output", "json", capture=True))
        for org, (msp, _) in ORGS.items():
            if not readiness["approvals"].get(msp, False):
                peer(org, "lifecycle", "chaincode", "approveformyorg", *orderer, *definition,
                     "--package-id", packages[org])
        peers = tuple(
            arg for org, (_, port) in ORGS.items()
            for arg in ("--peerAddresses", f"peer0.{org}.example.com:{port}", "--tlsRootCertFiles",
                        f"/demo-artifacts/{org}-ca.crt")
        )
        peer("org1", "lifecycle", "chaincode", "commit", *orderer, *definition, *peers)
    peer("org1", "lifecycle", "chaincode", "querycommitted", "--channelID", name, "--name", "evidence")
    run("go", "build", "-mod=mod", "-buildvcs=false", "-trimpath", "-o", ROOT / "bin" / f"custody-{name}{EXE}", ".",
        cwd=source / "client", env=go_env())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "up", "orderers", "ca", "channel", "deploy", "status"))
    parser.add_argument("--consensus", choices=("raft", "bft"), default="raft",
                        help="channel only: single-node Raft (pre-audit baseline) or four-node SmartBFT")
    parser.add_argument("--channel", default="custody")
    parser.add_argument("--version", default="1.0")
    parser.add_argument("--ref", choices=("pre-audit", "post-audit"))
    args = parser.parse_args()
    if args.action == "prepare":
        prepare()
    elif args.action == "up":
        up()
    elif args.action == "orderers":
        orderers()
    elif args.action == "ca":
        ca()
    elif args.action == "channel":
        channel(args.channel, args.consensus)
    elif args.action == "deploy":
        deploy(args.channel, args.version, args.ref)
    else:
        run(*COMPOSE, "ps")


if __name__ == "__main__":
    main()
