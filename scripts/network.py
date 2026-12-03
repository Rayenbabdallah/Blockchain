"""Operate the isolated, two-organization Fabric classroom network."""

import argparse
import gzip
import hashlib
import io
import json
import os
import re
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
ORGS = {"org1": ("Org1MSP", 7051), "org2": ("Org2MSP", 9051)}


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


def channel(name):
    if re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,30}", name) is None:
        raise ValueError("use a short, lower-case channel name")
    block = ARTIFACTS / f"{name}.block"
    source = NETWORK / "configtx" / "configtx.yaml"
    config = source.read_text(encoding="utf-8")
    for org, (msp, port) in ORGS.items():
        marker = f"        Rule: \"OR('{msp}.peer')\""
        anchor = f"\n    AnchorPeers:\n      - Host: peer0.{org}.example.com\n        Port: {port}"
        config = config.replace(marker, marker + anchor)
    config_directory = NETWORK / "custody-configtx"
    config_directory.mkdir(exist_ok=True)
    config_path = config_directory / "configtx.yaml"
    config_path.write_text(config, encoding="utf-8")
    env = dict(os.environ, FABRIC_CFG_PATH=str(config_directory))
    if not block.exists():
        fabric("configtxgen", "-profile", "ChannelUsingRaft", "-outputBlock", block, "-channelID", name, env=env)
    else:
        inspected = json.loads(fabric("configtxgen", "-inspectBlock", block, env=env, capture=True))
        header = inspected["data"]["data"][0]["payload"]["header"]["channel_header"]
        if header["channel_id"] != name or int(inspected["header"]["number"]) != 0:
            raise RuntimeError("the existing block does not match the requested channel genesis")
    tls = orderer_tls()
    orderer_admin = ("-o", "localhost:7053", "--ca-file", tls / "ca.crt",
                     "--client-cert", tls / "server.crt", "--client-key", tls / "server.key")
    for attempt in range(5):
        try:
            result = fabric("osnadmin", "channel", "list", *orderer_admin, capture=True)
            joined = json.loads(result[result.index("{"):])["channels"]
            if name not in {item["name"] for item in joined or []}:
                fabric("osnadmin", "channel", "join", "--channelID", name, "--config-block", block, *orderer_admin)
            break
        except RuntimeError:
            if attempt == 4:
                raise
            time.sleep(2)
    for org in ORGS:
        listing = peer(org, "channel", "list", capture=True)
        if name not in {line.strip() for line in listing.splitlines()}:
            peer(org, "channel", "join", "-b", f"/demo-artifacts/{block.name}")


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


def deploy(name, version, source_ref):
    if re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,30}", name) is None:
        raise ValueError("use a short, lower-case channel name")
    service = f"block-custody-cc-{name}"
    label = f"evidence_{name}_{version}"
    image = f"block-custody/chaincode:{name}"
    build = RUNTIME / service
    build.mkdir(exist_ok=True)
    source = ROOT
    if source_ref:
        if source_ref not in {"pre-audit", "post-audit"}:
            raise ValueError("use the pre-audit or post-audit source tag")
        archive = build / "source.zip"
        run("git", "-c", f"safe.directory={ROOT.as_posix()}", "archive", "--format=zip", "-o",
            archive, source_ref, "chaincode", "client")
        source = Path(tempfile.mkdtemp(prefix="source-", dir=build))
        with zipfile.ZipFile(archive) as snapshot:
            snapshot.extractall(source)
    env = dict(go_env(), GOOS="linux", GOARCH="amd64", CGO_ENABLED="0")
    run("go", "build", "-buildvcs=false", "-trimpath", "-o", build / "chaincode", ".", cwd=source / "chaincode", env=env)
    (build / "Dockerfile").write_text(
        "FROM scratch\nCOPY --chmod=0555 chaincode /chaincode\nUSER 65532:65532\nENTRYPOINT [\"/chaincode\"]\n",
        encoding="utf-8",
    )
    pack = ARTIFACTS / f"{label}.tar.gz"
    connection = {"address": f"{service}:9999", "dial_timeout": "10s", "tls_required": False}
    pack.write_bytes(tgz({
        "metadata.json": json.dumps({"type": "ccaas", "label": label}).encode(),
        "code.tar.gz": tgz({"connection.json": json.dumps(connection).encode()}),
    }))
    peer_package = f"/demo-artifacts/{pack.name}"
    package_id = peer("org1", "lifecycle", "chaincode", "calculatepackageid", peer_package, capture=True)
    names = run(*DOCKER, "container", "ls", "-a", "--format", "{{.Names}}", capture=True)
    if service in names.splitlines():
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
        if not existing["State"]["Running"]:
            run(*DOCKER, "start", service)
    else:
        run(*DOCKER, "build", "--tag", image, build)
        run(*DOCKER, "run", "-d", "--name", service, "--network", "block_custody",
            "--label", "block.custody=demo", "-e", f"CHAINCODE_ID={package_id}", image)
    for org in ORGS:
        installed = json.loads(peer(org, "lifecycle", "chaincode", "queryinstalled", "--output", "json", capture=True))
        if package_id not in {item["package_id"] for item in installed.get("installed_chaincodes") or []}:
            peer(org, "lifecycle", "chaincode", "install", peer_package)

    orderer = ("-o", "orderer.example.com:7050", "--tls", "--cafile", "/demo-artifacts/orderer-ca.crt")
    definition = ("--channelID", name, "--name", "evidence", "--version", version, "--sequence", "1")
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
                     "--package-id", package_id)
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
    parser.add_argument("action", choices=("prepare", "up", "channel", "deploy", "status"))
    parser.add_argument("--channel", default="custody")
    parser.add_argument("--version", default="1.0")
    parser.add_argument("--ref", choices=("pre-audit", "post-audit"))
    args = parser.parse_args()
    if args.action == "prepare":
        prepare()
    elif args.action == "up":
        up()
    elif args.action == "channel":
        channel(args.channel)
    elif args.action == "deploy":
        deploy(args.channel, args.version, args.ref)
    else:
        run(*COMPOSE, "ps")


if __name__ == "__main__":
    main()
