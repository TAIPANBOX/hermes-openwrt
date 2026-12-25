#!/bin/sh
# @codex 2026-09-19: actual packaged payload, real procd serialization and kernel OOM.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
if [ "${1:-}" = --selftest ]; then
    python3 - "$ROOT/scripts/test-runtime.py" <<'PY'
import ast, sys
methods = [n.name for n in ast.walk(ast.parse(open(sys.argv[1]).read()))
           if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')]
if not methods:
    sys.exit('measured nothing: no runtime tests')
for name in sorted(methods):
    print('check_' + name[5:])
PY
    exit
fi
ARCH=${ARCH:-aarch64_generic}
RELEASE=${RELEASE:-25.12.4}
LINE=${RELEASE%.*}
case "$ARCH" in x86_64) IMAGE="openwrt/rootfs:x86-64-$RELEASE";; *) IMAGE="openwrt/rootfs:$ARCH-$RELEASE";; esac
BUILD="$ROOT/build/$LINE/$ARCH"
[ -d "$BUILD/tree" ] || { echo 'measured nothing: no built payload' >&2; exit 1; }
# hermes-agent depends on openwrt-mcp (its owner profile pairs and configures it), so the
# container is handed that apk the way it is handed the Telegram add-on.
MCP=$("$ROOT/scripts/mcp-apk.sh" "$ARCH") || exit 1
# llm-gateway, the router's own gateway to the house's model servers: the real program, which the
# tests of hermes.main.llm_gateway put in place and take away again (scripts/build-llm-gateway.sh).
LLMGW="$ROOT/build/$LINE/$ARCH-llm-gateway"
[ -x "$LLMGW/llm-gateway" ] || {
    echo "measured nothing: no llm-gateway for $ARCH. Build it: ./scripts/build-llm-gateway.sh $ARCH" >&2; exit 1; }
# Convenience for iterating on one test at a time: any arguments name the tests to run
# (e.g. RuntimeTests.test_x), and the mutation tests are skipped. No arguments runs the
# full suite followed by teeth-runtime.py, as before.
RUNTIME_TESTS="$*"
# PART=j/N (run-parts.sh) runs one share of the suite: its tests on the clean product, the mutants
# whose named test is one of them, and the same tests again on the restored product.
PART_TESTS=""
if [ -n "${PART:-}" ]; then
    [ -z "$RUNTIME_TESTS" ] || { echo 'gate-runtime: PART and test names do not go together' >&2; exit 1; }
    names=$(python3 "$ROOT/scripts/runtime-parts.py" "$PART") || exit 1
    PART_TESTS=$(echo $names)
    echo "gate-runtime: part $PART, $(echo "$names" | wc -l | tr -d ' ') tests"
fi
# This privileged container has a PRIVATE cgroup namespace and no writable host
# mounts. Its root cgroup is the disposable container, never the host namespace.
docker run -v "$ROOT/scripts/apk-retry.sh:/apk-retry.sh:ro" ${APK_CACHE:+-v "$APK_CACHE:/apk-cache"} --rm -i --platform "linux/$ARCH" --privileged --cgroupns private --memory 1g \
    -e RUNTIME_TESTS="$RUNTIME_TESTS" -e PART_TESTS="$PART_TESTS" -e TEETH_ONLY="${TEETH_ONLY:-}" -e LLM_GATEWAY_DIR=/llm-gateway -v "$LLMGW:/llm-gateway:ro" \
    -v "$ROOT:/src:ro" -v "$BUILD:/build:ro" -v "$BUILD-telegram:/addon:ro" -v "$MCP:/openwrt-mcp.apk:ro" "$IMAGE" sh -s <<'CONTAINER'
. /apk-retry.sh  # apk retries a download the feed cut off; see the file
set -eu
mkdir -p /var/lock /var/run /var/state /etc/hermes-agent
# A booted router's /tmp is a world-writable tmpfs with the sticky bit; this image's is a
# plain directory only root can write in. hermes-env keeps each user's folder there.
chmod 1777 /tmp
apk update -q
apk add --allow-untrusted /build/hermes-agent-[0-9]*.apk /addon/hermes-agent-telegram-*.apk /openwrt-mcp.apk >/tmp/install.log 2>&1 || { cat /tmp/install.log; exit 1; }
# Package installation is complete; runtime proofs may reach loopback only.
ip link set eth0 down
# Move the harness out of the parent before enabling a domain controller.
mkdir /sys/fs/cgroup/harness
echo $$ > /sys/fs/cgroup/harness/cgroup.procs
# ujail, which the gateway starts in since 0.21.5-r15, connects to ubus before anything else; a router
# always has ubusd. Started here, inside the harness's cgroup, so the parent stays free of processes.
mkdir -p /var/run/ubus
ubusd >/tmp/ubusd.log 2>&1 &
i=0
until ubus list >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -lt 20 ] || { cat /tmp/ubusd.log; echo "ubusd did not start"; exit 1; }
    sleep 1
done
export PYTHONPATH=/usr/lib/hermes-agent/site-packages PYTHONDONTWRITEBYTECODE=1
# Assert tests use precisely the code installed from the archive.
mkdir /tmp/product
cp /usr/sbin/hermes-gateway /tmp/product/hermes-gateway
# As shipped: the file under /etc/config loses its comments at the first `uci commit`.
cp /etc/config/hermes /tmp/product/hermes-agent.config
cp /etc/init.d/hermes-agent /tmp/product/hermes-agent.init
cp /usr/libexec/hermes-set-toolsets /tmp/product/set-toolsets.py
cp /usr/libexec/hermes-memory /tmp/product/memory-limit.py
cp /usr/libexec/hermes-runtime-check /tmp/product/runtime-check.py
# What the owner profile added; the tests use the installed copies of these three, and the
# teeth mutate those, but they are kept here with the rest so the mutation harness finds them.
cp /usr/libexec/hermes-drop /tmp/product/hermes-drop
cp /usr/bin/hermes /tmp/product/hermes-launcher
# Only from r26 on; without it the thread-stack tests fail on their own, not the whole gate.
[ -e /usr/lib/hermes-agent/hermes-start ] && cp /usr/lib/hermes-agent/hermes-start /tmp/product/hermes-start || true
cp /usr/lib/hermes-agent/hermes-profile /tmp/product/hermes-profile
cp /usr/lib/hermes-agent/site-packages/openwrt_unlock.py /tmp/product/openwrt_unlock.py
cp /usr/lib/hermes-agent/gateway-boot/sitecustomize.py /tmp/product/gateway-boot-sitecustomize.py
# Only from r9 on; a missing helper fails its own test rather than the whole gate.
[ -e /usr/sbin/hermes-login ] && cp /usr/sbin/hermes-login /tmp/product/hermes-login || true
export PRODUCT_FILES=/tmp/product
if [ -n "${RUNTIME_TESTS:-}" ]; then
    python3 /src/scripts/test-runtime.py $RUNTIME_TESTS
elif [ -n "${PART_TESTS:-}" ]; then
    python3 /src/scripts/test-runtime.py $(printf 'RuntimeTests.%s ' $PART_TESTS)
    TEETH_TESTS="$PART_TESTS" python3 /src/scripts/teeth-runtime.py
else
    python3 /src/scripts/test-runtime.py
    python3 /src/scripts/teeth-runtime.py
fi
CONTAINER
