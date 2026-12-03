"""Test setup only: puts a phone's grants where the app keeps them (shared files on disk, the rest in memory)."""
from phonebridge import pairing


def put(device) -> None:
    key = (str(pairing.DEVICES_DIR), device.fingerprint)
    pairing._session_grants[key] = {c: t for c, t in device.pc_grants.items() if c in pairing.MAX_SESSION_SECONDS}
    device.save()
