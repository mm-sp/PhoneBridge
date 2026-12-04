#!/bin/bash
# The guest half of the bind-mount release check: run as root INSIDE a throwaway Linux virtual machine, from an unpacked
# copy of the repository. It mounts only under /srv/pbtest and records evidence.txt. It refuses to run on real hardware.
#   sudo tools/test_bindmount_vm.sh [evidence-file]
# It does not automate the upload rows (a file placed or renamed into Incoming/mnt): check those by hand, and destroy
# the machine afterwards. Passing here is not the whole gate.
set -u
[ "$(id -u)" = 0 ] || { echo "run as root inside the throwaway VM" >&2; exit 2; }
systemd-detect-virt --quiet --vm && ! systemd-detect-virt --quiet --container ||
    { echo "refusing: this is not a virtual machine" >&2; exit 2; }
[ ! -e /srv/pbtest ] || { echo "refusing: /srv/pbtest already exists; use a fresh machine" >&2; exit 2; }
repo=$(cd "$(dirname "$0")/.." && pwd)
out=$(readlink -f "${1:-evidence.txt}")
id pbtest >/dev/null 2>&1 || useradd -m pbtest || exit 2

cleanup() { umount /srv/pbtest/share/Outgoing/mnt /srv/pbtest/share/Incoming/mnt 2>/dev/null; }
trap cleanup EXIT

run() {
    date -u
    uname -r
    cat /etc/os-release
    python3 --version
    systemd-detect-virt
    (cd "$repo" && { git rev-parse HEAD 2>/dev/null || echo "no git: record the tarball's SHA-256 by hand"; })
    sha256sum "$repo/linux/phonebridge/shared_files.py" "$repo/linux/tests/test_shared_files.py"

    mkdir -p /srv/pbtest/share/{Outgoing/mnt,Incoming/mnt,Temporary} /srv/pbtest/secret || return 1
    echo OUTSIDE-SECRET > /srv/pbtest/secret/outside.txt
    echo permitted > /srv/pbtest/share/Outgoing/ok.txt
    cp -r "$repo/linux" /srv/pbtest/code
    chown -R pbtest:pbtest /srv/pbtest
    chmod -R go-w /srv/pbtest
    sha256sum /srv/pbtest/secret/outside.txt > /srv/pbtest/before.sha
    mount --bind /srv/pbtest/secret /srv/pbtest/share/Outgoing/mnt || return 1
    mount --bind /srv/pbtest/secret /srv/pbtest/share/Incoming/mnt || return 1
    findmnt -T /srv/pbtest -o TARGET,FSTYPE,OPTIONS
    findmnt -R /srv/pbtest/share -o TARGET,SOURCE
    echo "st_dev share=$(stat -c %d /srv/pbtest/share) secret=$(stat -c %d /srv/pbtest/secret)"
    cat /srv/pbtest/share/Outgoing/mnt/outside.txt

    su pbtest -c 'cd /srv/pbtest/code && PYTHONDONTWRITEBYTECODE=1 python3 tests/test_shared_files.py --bindmount /srv/pbtest/share'
    result=$?

    sha256sum -c /srv/pbtest/before.sha || result=1
    [ "$(ls -A /srv/pbtest/secret)" = outside.txt ] || result=1
    [ -z "$(find /srv/pbtest/secret -type f -newer /srv/pbtest/before.sha)" ] || result=1
    echo "automated rows: $([ $result = 0 ] && echo PASS || echo FAIL); upload rows: not automated"
    return $result
}

run 2>&1 | tee "$out"
exit "${PIPESTATUS[0]}"
