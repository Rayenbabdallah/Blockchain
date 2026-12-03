"""Operate the isolated, two-organization Fabric classroom network."""

import argparse
import gzip
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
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
    block = ARTIFACTS / f"{name}.block"
    if block.exists():
        raise RuntimeError(f"{block.name} already exists; choose a fresh channel name")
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
    fabric("configtxgen", "-profile", "ChannelUsingRaft", "-outputBlock", block, "-channelID", name, env=env)
    tls = orderer_tls()
    for attempt in range(5):
        try:
            fabric("osnadmin", "channel", "join", "--channelID", name, "--config-block", block,
                   "-o", "127.0.0.1:7053", "--ca-file", tls / "ca.crt",
                   "--client-cert", tls / "server.crt", "--client-key", tls / "server.key")
            break
        except RuntimeError:
            if attempt == 4:
                raise
            time.sleep(2)
    for org in ORGS:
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


def deploy(name, version):
    if re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,30}", name) is None:
        raise ValueError("use a short, lower-case channel name")
    service = f"block-custody-cc-{name}"
    label = f"evidence_{name}_{version}"
    image = f"block-custody/chaincode:{name}"
    build = RUNTIME / service
    build.mkdir(exist_ok=True)
    env = dict(go_env(), GOOS="linux", GOARCH="amd64", CGO_ENABLED="0")
    run("go", "build", "-trimpath", "-o", build / "chaincode", ".", cwd=ROOT / "chaincode", env=env)
    (build / "Dockerfile").write_text(
        "FROM scratch\nCOPY chaincode /chaincode\nUSER 65532:65532\nENTRYPOINT [\"/chaincode\"]\n",
        encoding="utf-8",
    )
    run(*DOCKER, "build", "--tag", image, build)
    pack = ARTIFACTS / f"{label}.tar.gz"
    connection = {"address": f"{service}:9999", "dial_timeout": "10s", "tls_required": False}
    pack.write_bytes(tgz({
        "metadata.json": json.dumps({"type": "ccaas", "label": label}).encode(),
        "code.tar.gz": tgz({"connection.json": json.dumps(connection).encode()}),
    }))
    peer_package = f"/demo-artifacts/{pack.name}"
    package_id = peer("org1", "lifecycle", "chaincode", "calculatepackageid", peer_package, capture=True)
    run(*DOCKER, "run", "-d", "--name", service, "--network", "block_custody",
        "--label", "block.custody=demo", "-e", f"CHAINCODE_ID={package_id}", image)
    for org in ORGS:
        peer(org, "lifecycle", "chaincode", "install", peer_package)

    orderer = ("-o", "orderer.example.com:7050", "--tls", "--cafile", "/demo-artifacts/orderer-ca.crt")
    definition = ("--channelID", name, "--name", "evidence", "--version", version, "--sequence", "1")
    for org in ORGS:
        peer(org, "lifecycle", "chaincode", "approveformyorg", *orderer, *definition,
             "--package-id", package_id)
    peers = tuple(
        arg for org, (_, port) in ORGS.items()
        for arg in ("--peerAddresses", f"peer0.{org}.example.com:{port}", "--tlsRootCertFiles",
                    f"/demo-artifacts/{org}-ca.crt")
    )
    peer("org1", "lifecycle", "chaincode", "commit", *orderer, *definition, *peers)
    peer("org1", "lifecycle", "chaincode", "querycommitted", "--channelID", name, "--name", "evidence")
    run("go", "build", "-trimpath", "-o", ROOT / "bin" / f"custody{EXE}", ".",
        cwd=ROOT / "client", env=go_env())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "up", "channel", "deploy", "status"))
    parser.add_argument("--channel", default="custody")
    parser.add_argument("--version", default="1.0")
    args = parser.parse_args()
    if args.action == "prepare":
        prepare()
    elif args.action == "up":
        up()
    elif args.action == "channel":
        channel(args.channel)
    elif args.action == "deploy":
        deploy(args.channel, args.version)
    else:
        run(*COMPOSE, "ps")


if __name__ == "__main__":
    main()
