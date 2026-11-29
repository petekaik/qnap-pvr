#!/bin/sh
# Build i915_ebfix.ko on the NAS in the qnap-driver-builder image (QNAP GPL 5.2.3 source).
# Run from the directory holding this file. Compiles only; loads nothing.
set -e
docker run --rm --user root --network none --cpu-shares 128 --cpus 2 --memory 2g \
  -v "$PWD:/out" --entrypoint bash qnap-dvb-builder:latest -c '
  set -e; cd /build/src/GPL_QTS
  cp kernel_cfg/TS-X51/linux-5.10-x86_64.config src/linux-5.10/.config
  cd src/linux-5.10
  make ARCH=x86_64 olddefconfig >/dev/null
  make ARCH=x86_64 -j2 prepare modules_prepare >/dev/null
  mkdir /tmp/m && cp /out/i915_ebfix.c /out/Kbuild /tmp/m/
  make ARCH=x86_64 M=/tmp/m modules
  cp /tmp/m/i915_ebfix.ko /out/'
