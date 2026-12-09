"""Checks that an envelope handle source draws 16 uniform random bytes in one encoding."""

import base64
import re

HANDLE = re.compile(r"^[A-Za-z0-9_-]{22}$")


def assert_uniform_handles(handles, source):
    assert len(handles) >= 2000, source
    assert all(HANDLE.match(value) for value in handles), f"{source}: format"
    assert len(set(handles)) == len(handles), f"{source}: repeated handle"
    raw = [base64.urlsafe_b64decode(value + "==") for value in handles]
    assert {len(value) for value in raw} == {16}, f"{source}: not 16 bytes"
    # The positions a UUIDv4 fixes (version nibble, variant bits) must vary like any other
    # bits; a handle source that leaves them constant is distinguishable from the others.
    versions = {value[6] >> 4 for value in raw}
    variants = {value[8] >> 6 for value in raw}
    assert len(versions) == 16, f"{source}: version nibble only takes {sorted(versions)}"
    assert len(variants) == 4, f"{source}: variant bits only take {sorted(variants)}"
    uuid_shaped = sum(value[6] >> 4 == 4 and value[8] >> 6 == 2 for value in raw)
    # Uniform bytes match the UUIDv4 pattern 1 time in 64; allow generous slack.
    assert uuid_shaped < len(raw) / 16, f"{source}: {uuid_shaped} of {len(raw)} look like UUIDv4"
