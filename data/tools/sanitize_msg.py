"""Remove personal details from Outlook .msg sample files, in place.

Outlook stores the real sender's name and address, tenant IDs and mail-server names inside
a .msg. This replaces them with synthetic text of EXACTLY the same length (the compound
file format requires equal sizes), then checks that nothing is left.

What to remove is worked out from each file, so no real value is stored in this script.

    python data/tools/sanitize_msg.py data/emails/*.msg            # sanitize in place
    python data/tools/sanitize_msg.py --check data/emails/*.msg    # only check

The check is generic: it flags any address not ending in ".test" and any Outlook server name.
It cannot prove a file is clean, so look at new samples before committing them.
"""

import argparse
import hashlib
import re
import sys
from email import message_from_string
from email.utils import getaddresses
from pathlib import Path

import extract_msg
import olefile

HEADERS_STREAM = "__substg1.0_007D"  # PR_TRANSPORT_MESSAGE_HEADERS (full internet headers)
GUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
HOST = r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.outlook\.com"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def fit(text: str, length: int) -> str:
    """Exactly `length` characters: cut, or pad with 'x'."""
    return (text + "x" * length)[:length]


def fake_local(length: int) -> str:
    return fit("ops.analyst.sample", length)


def fake_domain(length: int) -> str:
    suffix = ".example.test"
    return fit("mailbox", length - len(suffix)) + suffix if length > len(suffix) else None


def fake_host(length: int) -> str:
    suffix = ".example.test"
    if length > len(suffix):
        return fit("synthetic-host", length - len(suffix)) + suffix
    return "x" * length  # real names matched here are always longer; this only keeps the size


def fake_guid(guid: str) -> str:
    digest = hashlib.sha256(guid.lower().encode()).hexdigest()
    fake = f"{digest[:8]}-{digest[8:12]}-{digest[12:16]}-{digest[16:20]}-{digest[20:32]}"
    return fake.upper() if guid.isupper() else fake


def derive_targets(path: Path) -> dict[str, str]:
    """real text (lower case) -> synthetic text of the same length."""
    with extract_msg.Message(str(path)) as message:
        fields = [message.sender, message.to, message.cc, message.bcc]
    targets: dict[str, str] = {}

    def add(real: str, fake: str | None) -> None:
        if fake is not None and real and len(real) == len(fake):
            targets.setdefault(real.lower(), fake)

    people = getaddresses([f.replace(";", ",") for f in fields if f])
    for name, address in people:
        if "@" in address:
            local, domain = address.split("@", 1)
            add(address, fake_local(len(local)) + "@" + (fake_domain(len(domain)) or ""))
            add(domain, fake_domain(len(domain)))
            add(local, fake_local(len(local)))
            organisation = domain.split(".")[0]
            if len(organisation) >= 4:
                add(organisation, fit("synthetic-org", len(organisation)))
        if name:
            add(name, fit("Ops Analyst Sample Sender", len(name)))
            for token in re.split(r"[\s,.;]+", name):
                if len(token) >= 4:
                    add(token, fit("synthetic", len(token)))
    return targets


def _case_like(matched: str, fake: str) -> str:
    return fake.upper() if matched.isupper() else fake.lower() if matched.islower() else fake


class Rewriter:
    def __init__(self, targets: dict[str, str]):
        keys = sorted(targets, key=len, reverse=True)
        self.targets = targets
        self.ascii_re = re.compile("|".join([*map(re.escape, keys), HOST, GUID]), re.I)

        # The same patterns for text stored as UTF-16 (two bytes per character)
        label = rb"(?:[A-Za-z0-9\-]\x00)+"
        host16 = (
            label + rb"(?:\.\x00" + label + rb")*" + re.escape(".outlook.com".encode("utf-16-le"))
        )
        hex16 = lambda count: rb"(?:[0-9a-fA-F]\x00){%d}" % count  # noqa: E731
        dash16 = re.escape("-".encode("utf-16-le"))
        guid16 = dash16.join(hex16(count) for count in (8, 4, 4, 4, 12))
        literals = [re.escape(key.encode("utf-16-le")) for key in keys]
        self.wide_re = re.compile(b"|".join([*literals, host16, guid16]), re.I)

    def _fake(self, matched: str) -> str:
        lowered = matched.lower()
        if lowered in self.targets:
            return _case_like(matched, self.targets[lowered])
        if re.fullmatch(GUID, matched):
            return fake_guid(matched)
        return fake_host(len(matched))

    def ascii(self, data: bytes) -> bytes:
        text = data.decode("latin-1")
        return self.ascii_re.sub(lambda m: self._fake(m.group()), text).encode("latin-1")

    def wide(self, data: bytes) -> bytes:
        def replace(match: re.Match) -> bytes:
            return self._fake(match.group().decode("utf-16-le")).encode("utf-16-le")

        return self.wide_re.sub(replace, data)

    def __call__(self, data: bytes) -> bytes:
        if data.startswith(PNG_SIGNATURE):
            return data
        return self.wide(self.ascii(data))


def synthetic_headers(original: bytes, wide: bool, fake_from: str) -> bytes:
    """A minimal replacement for the real header block, padded to the same length."""
    text = original.decode("utf-16-le" if wide else "latin-1")
    terminator = text[len(text.rstrip("\x00")) :]
    parsed = message_from_string(text.rstrip("\x00"))
    subject = " ".join(str(parsed.get("Subject", "")).split())
    lines = [
        f"From: Ops Analyst Sample <{fake_from}>",
        f"To: Ops Analyst Sample <{fake_from}>",
        f"Subject: {subject}",
        f"Date: {parsed.get('Date', '')}",
        "Message-ID: <sample.sanitized@example.test>",
        "MIME-Version: 1.0",
        "X-Synthetic-Data: true",
    ]
    body = "\r\n".join(lines) + "\r\n"
    room = len(text) - len(terminator) - len(body)
    prefix, ending = "X-Padding: ", "\r\n"
    if room < len(prefix) + len(ending):
        raise ValueError("The original header block is too short to replace")
    body += prefix + "x" * (room - len(prefix) - len(ending)) + ending
    result = body + terminator
    assert len(result) == len(text)
    return result.encode("utf-16-le" if wide else "latin-1", errors="replace")


def streams(ole: olefile.OleFileIO):
    for entry in ole.listdir(streams=True, storages=False):
        yield "/".join(entry), entry[-1]


def sanitize(path: Path) -> list[str]:
    targets = derive_targets(path)
    if not targets:
        return [f"{path.name}: found no sender details to replace"]
    fake_from = next(
        (fake for real, fake in targets.items() if "@" in real), "ops.analyst@mailbox.example.test"
    )
    rewrite = Rewriter(targets)

    changed = 0
    with olefile.OleFileIO(str(path), write_mode=True) as ole:
        for name, last in streams(ole):
            data = ole.openstream(name).read()
            if last.startswith(HEADERS_STREAM):
                wide = last.upper().endswith("001F")
                new = synthetic_headers(data, wide=wide, fake_from=fake_from)
            else:
                new = rewrite(data)
            if new != data:
                assert len(new) == len(data)
                ole.write_stream(name, new)
                changed += 1
    print(f"{path.name}: rewrote {changed} stream(s)")

    # Also look for the exact real values found in this file (not just generic markers)
    return find_problems(path, extra=list(targets))


def find_problems(path: Path, extra: list[str] = ()) -> list[str]:
    """Generic detectors for leftover personal or infrastructure details."""
    problems: list[str] = []
    with olefile.OleFileIO(str(path)) as ole:
        for name, _ in streams(ole):
            data = ole.openstream(name).read()
            if data.startswith(PNG_SIGNATURE):
                continue
            views = [data.decode("latin-1")] + [
                data[offset:].decode("utf-16-le", errors="ignore") for offset in (0, 1)
            ]
            for view in views:
                for address in EMAIL.findall(view):
                    if not address.lower().endswith(".test"):
                        problems.append(f"{path.name}: non-synthetic address in {name}")
                lowered = view.lower()
                for marker in ("outlook.com", *extra):
                    if marker in lowered:
                        problems.append(f"{path.name}: leftover detail in {name}")
    return sorted(set(problems))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--check", action="store_true", help="only check, change nothing")
    args = parser.parse_args()

    failed = False
    for path in args.files:
        problems = find_problems(path) if args.check else sanitize(path)
        for problem in problems:
            print("PROBLEM:", problem)
        failed |= bool(problems)
        if not problems:
            print(f"{path.name}: clean")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
