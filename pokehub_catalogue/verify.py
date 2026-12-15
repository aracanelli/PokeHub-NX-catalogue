"""`verify`: download each https patch URL (streamed, <= 64 MB), record sha256/size and, for UPS/BPS, compare the
patch footer's source CRC32 (last 12 bytes: src crc, dst crc, patch crc, little-endian) with the declared base ROM."""
from __future__ import annotations

import hashlib
import json
import lzma
import struct
import tempfile
import urllib.request
import zipfile
import zlib
from pathlib import Path

from . import USER_AGENT
from .http import Http, HttpError
from .log import log

CAP = 64 * 1024 * 1024
PATCH_EXT = (".ups", ".bps", ".ips", ".xdelta", ".ppf")


def ips_target_size(data: bytes, source_size: int | None = None) -> int | None:
    """Validate IPS record framing; source/output checksums are not part of IPS."""
    if not data.startswith(b"PATCH"):
        raise ValueError("not an IPS patch")
    pos, highest = 5, source_size or 0
    while data[pos:pos + 3] != b"EOF":
        if pos + 5 > len(data):
            raise ValueError("truncated IPS record")
        offset = int.from_bytes(data[pos:pos + 3], "big")
        count = int.from_bytes(data[pos + 3:pos + 5], "big")
        pos += 5
        if count:
            pos += count
        else:
            if pos + 3 > len(data):
                raise ValueError("truncated IPS RLE")
            count = int.from_bytes(data[pos:pos + 2], "big")
            pos += 3
            if not count:
                raise ValueError("empty IPS RLE")
        if pos > len(data):
            raise ValueError("truncated IPS payload")
        highest = max(highest, offset + count)
    trailing = data[pos + 3:]
    if len(trailing) not in (0, 3):
        raise ValueError("invalid IPS trailing data")
    return int.from_bytes(trailing, "big") if trailing else highest if source_size else None


def vcdiff_target_size(data: bytes, *, allow_lzma: bool = False) -> int:
    """Check VCDIFF framing against the core's supported windows; no ROM decoding."""
    pos = 4
    def byte():
        nonlocal pos
        if pos >= len(data):
            raise ValueError("truncated VCDIFF")
        value = data[pos]
        pos += 1
        return value
    def integer():
        value = 0
        for _ in range(10):
            b = byte()
            value = (value << 7) | (b & 127)
            if value > (1 << 64) - 1:
                break
            if not b & 128:
                return value
        raise ValueError("oversized VCDIFF integer")
    if data[:4] != b"\xd6\xc3\xc4\x00":
        raise ValueError("not VCDIFF version 0")
    header = byte()
    if header & ~5:
        raise ValueError("unsupported VCDIFF compression or code table")
    compressor = byte() if header & 1 else 0
    if header & 4:
        length = integer()
        pos += length
    total = 0
    decoders = [None, None, None]
    while pos < len(data):
        window = byte()
        if window & ~7 or window & 3 == 3:
            raise ValueError("invalid VCDIFF window")
        if window & 3:
            length, start = integer(), integer()
            if length > CAP or (window & 2 and start + length > total):
                raise ValueError("unsupported VCDIFF source window")
        delta_length = integer()
        delta_start = pos
        target_length = integer()
        compressed = byte()
        if target_length > CAP or compressed & ~7 or (compressed and (not allow_lzma or compressor != 2)):
            raise ValueError("unsupported VCDIFF target window or compression")
        lengths = [integer(), integer(), integer()]
        pos += 4 if window & 4 else 0
        for kind, length in enumerate(lengths):
            end = pos + length
            if end > len(data) or length > CAP:
                raise ValueError("invalid VCDIFF section size")
            if compressed & (1 << kind):
                expanded = integer()
                if not 0 < expanded <= CAP or pos > end:
                    raise ValueError("invalid VCDIFF expanded section size")
                if decoders[kind] is None:
                    decoders[kind] = lzma.LZMADecompressor(memlimit=CAP)
                try:
                    decoded = decoders[kind].decompress(data[pos:end], max_length=expanded + 1)
                except (lzma.LZMAError, EOFError) as ex:
                    raise ValueError("invalid VCDIFF LZMA section") from ex
                if len(decoded) != expanded or decoders[kind].unused_data:
                    raise ValueError("VCDIFF LZMA section size mismatch")
            pos = end
        if pos > len(data) or pos - delta_start != delta_length:
            raise ValueError("invalid VCDIFF delta lengths")
        total += target_length
    if pos != len(data) or not total:
        raise ValueError("empty or truncated VCDIFF")
    return total


def stream_download(url: str, dest: Path, cap: int = CAP, timeout: float = 30, opener=urllib.request.urlopen):
    """Stream to `dest`, aborting beyond `cap` bytes. Returns (sha256, size)."""
    if not url.startswith("https://"):
        raise HttpError(f"only https URLs: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    h, size = hashlib.sha256(), 0
    with opener(req, timeout=timeout) as r, open(dest, "wb") as f:
        declared = r.headers.get("Content-Length")
        if declared and int(declared) > cap:
            raise HttpError(f"{url}: Content-Length {declared} exceeds cap {cap}")
        while chunk := r.read(1 << 16):
            size += len(chunk)
            if size > cap:
                raise HttpError(f"{url}: exceeded cap {cap} bytes")
            h.update(chunk)
            f.write(chunk)
    return h.hexdigest(), size


def patch_footer(data: bytes) -> dict:
    """UPS/BPS footer. Returns format, src/dst/patch crc (hex) and whether the patch's own crc matches."""
    fmt = {b"UPS1": "ups", b"BPS1": "bps"}.get(data[:4])
    if fmt is None or len(data) < 16:
        return {"format": None}
    src, dst, pcrc = struct.unpack("<III", data[-12:])
    pos = 4
    def number():
        nonlocal pos
        value, shift = 0, 1
        for _ in range(10):
            if pos >= len(data) - 12:
                raise ValueError("truncated patch sizes")
            byte = data[pos]
            pos += 1
            value += (byte & 127) * shift
            if byte & 128:
                return value
            shift <<= 7
            value += shift
        raise ValueError("oversized patch sizes")
    source_size, target_size = number(), number()
    return {"format": fmt, "src_crc32": f"{src:08x}", "dst_crc32": f"{dst:08x}", "patch_crc32": f"{pcrc:08x}",
            "source_size": source_size, "target_size": target_size,
            "patch_crc_ok": zlib.crc32(data[:-4]) & 0xFFFFFFFF == pcrc}


def analyze(path: Path, archive_member: str | None) -> dict:
    """Locate the patch inside `path` (zip or raw) and read its footer."""
    out: dict = {}
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            names = [i for i in z.infolist() if i.filename.lower().endswith(PATCH_EXT) and not i.is_dir()]
            if archive_member:
                names = [i for i in z.infolist() if i.filename == archive_member]
            if len(names) != 1:
                return {"error": f"expected exactly one patch member, found {[i.filename for i in names]}"}
            if names[0].file_size > CAP:
                return {"error": "patch member too large"}
            out["archive_member"] = names[0].filename
            data = z.read(names[0])
    else:
        data = path.read_bytes()
    out.update(patch_footer(data))
    return out


def verify_game(game: dict, base_roms: list[dict], http: Http, workdir: Path, downloader=stream_download) -> list[dict]:
    """Returns one report per patch step; mutates `game` (sha256/size/archive_member/verified/notes) when a
    step's source CRC32 matches a declared base ROM. Never marks verified on mismatch."""
    crcs = {r["id"]: r.get("crc32") for r in base_roms}
    reports = []
    for ver in game.get("versions", []):
        ok_all, evidence = True, []
        for var in ver.get("variants", []):
            inst = var.get("install", {})
            if inst.get("type") != "patch":
                ok_all = False
                continue
            for step in inst["steps"]:
                rep = {"game": game["id"], "version": ver["version"], "url": step["url"]}
                reports.append(rep)
                try:
                    if not http.can_fetch(step["url"]):
                        raise HttpError("robots.txt disallows")
                    dest = workdir / "patch.bin"
                    rep["sha256"], rep["size"] = downloader(step["url"], dest)
                    rep.update(analyze(dest, step.get("archive_member")))
                except Exception as e:
                    rep["error"] = f"{type(e).__name__}: {e}"
                    ok_all = False
                    continue
                declared = {crcs.get(b) for b in inst["base_roms"]} - {None}
                rep["declared_base_crc32"] = sorted(declared)
                rep["base_match"] = rep.get("src_crc32") in declared
                rep["matched_base"] = [b for b in inst["base_roms"] if crcs.get(b) == rep.get("src_crc32")]
                if rep["base_match"] and rep.get("patch_crc_ok"):
                    step["sha256"], step["size"] = rep["sha256"], rep["size"]
                    if rep.get("archive_member"):
                        step["archive_member"] = rep["archive_member"]
                    if len(inst["steps"]) == 1:
                        inst["output_crc32"] = rep["dst_crc32"]
                        inst["output_size"] = rep["target_size"]
                    evidence.append(f"{rep['format'].upper()} footer source CRC32 {rep['src_crc32']} == declared base ROM "
                                    f"{rep['matched_base'][0]}; patch CRC32 ok; sha256 {rep['sha256'][:12]}..., {rep['size']} bytes")
                else:
                    ok_all = False
        if ok_all and evidence:
            ver["verified"] = True
            ver["notes"] = ((ver.get("notes") or "").split(" Verified: ", 1)[0] + " Verified: " + "; ".join(evidence) + ".").strip()
    return reports


def run(data_dir: Path, game_ids: list[str] | None, write: bool, http: Http | None = None) -> list[dict]:
    http = http or Http()
    base_path = data_dir / "base_roms.json"
    base_doc = json.loads(base_path.read_text(encoding="utf-8"))
    reports = []
    for path in sorted((data_dir / "games").glob("*.json")):
        game = json.loads(path.read_text(encoding="utf-8"))
        if game_ids and game["id"] not in game_ids:
            continue
        if not any(i.get("install", {}).get("type") == "patch" for v in game["versions"] for i in v["variants"]):
            continue
        with tempfile.TemporaryDirectory() as td:
            rs = verify_game(game, base_doc["roms"], http, Path(td))
        reports += rs
        log("verify", game=game["id"], reports=rs)
        if write and any(r.get("base_match") for r in rs):
            path.write_text(json.dumps(game, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            for r in rs:
                for b in r.get("matched_base", []):
                    for rom in base_doc["roms"]:
                        if rom["id"] == b:
                            rom["crc32_source"] = (f"Confirmed: source CRC32 in the footer of {game['title']} {r['version']}'s "
                                                   f"official {r['format'].upper()} patch ({r['url']}); previously Hackdex table only")
            base_path.write_text(json.dumps(base_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return reports
