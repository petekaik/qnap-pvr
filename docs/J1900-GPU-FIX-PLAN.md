# J1900 GPU kernel fix plan

**Status (2026-11-29, later):** the runtime fix is **loaded and proven**, deployed in the boot
path (not yet through a reboot), and Jellyfin hardware transcoding is **re-enabled**. The module
now lives in `qnap-driver-builder` as the `i915-ebfix` driver family
([PR #1](https://github.com/petekaik/qnap-driver-builder/pull/1)), which builds it, deploys it and
loads it from the boot script. Results are in [`docs/benchmarks.md`](benchmarks.md). Asking QNAP
to backport the upstream fix remains worthwhile, because a QTS update will make the module refuse
to load until it is rebuilt.

## QNAP source and running kernel

This replaces the earlier statements that no usable QNAP source was available.

- The `qnap-driver-builder` image already holds QNAP's GPL tree for QTS 5.2.3.20250218
  (published as split `QTS_Kernel_*` archives, which the builder downloads). No archive for
  5.2.9 was found.
- Its `i915_gem_execbuffer.c` is byte-identical to upstream v5.10.60
  (md5 `b728e61da2d968b30076cccd998d00ca`), so it contains the bug. Its TS-X51 config has
  `DRM_I915=y`, `KPROBES=y`, `KEXEC=y`, and neither `MODVERSIONS` nor `MODULE_SIG`.
- Stock and patched objects both compile with the QNAP toolchain; the source change is the two
  lines below.
- The function in the **running** kernel (read from `/proc/kcore`) closely matches the stock
  compile: 357 against 360 instructions, 19 differing mnemonic lines. It loads
  `eb->buffer_count` after the parser has run, at `+0x24d` and again at `+0x42d`, before one
  shared cleanup loop.
- The crash address `+0x292` is the return address of that loop's `kvfree()` call. At the crash
  `%r13` was `0x268`, 11 times the 56-byte entry size: the loop had reached index 10.
- The parser path on Gen7 appends two VMAs (shadow and secure batch), so the cleanup reads two
  entries past the ones userspace supplied.

## Runtime fix

`drivers/i915-ebfix/src/i915_ebfix.c` in `qnap-driver-builder` puts a kprobe after each of the
two loads and lowers the loop bound to `eb->args->buffer_count`, the number userspace passed in.
This matches the upstream fix. It checks the surrounding bytes before enabling either probe and
refuses any other kernel build. Module parameters `hits` and `clamped` count how often the
cleanup ran and how often it was corrected. Vermagic is `5.10.60-qnap SMP mod_unload`, the same
as the DVB modules.

What was done on 2026-11-29, in order:

1. Rebooted the NAS (it had run since the oops). Clean boot, no oops, all containers up.
2. `insmod`: `i915_ebfix: active` and nothing else in `dmesg`.
3. An Ollama review of the module claimed the first probe bounded the relocation loop and said
   not to load. Checked against the disassembly: that loop's bound is a separate load at
   `+0x1ea` into `%rax`; both probed loads lead only to the cleanup loop at `+0x25e`, and every
   exit from it returns. The finding was rejected. Its nit about non-atomic counters stands
   (they can undercount, not invent a clamp).
4. The 27 Nov command completed, but `hits` stayed 0: no real ffmpeg run reached the slow path,
   even under container memory caps down to 100 MB.
5. `test/ebfix-trigger.c` forces the path: its relocation page is zapped with `MADV_DONTNEED` by
   a second thread, so the atomic copy faults again after prefault and the kernel copies the
   relocations (`have_copy`), and the Gen7 command parser then appends its buffers.
   40,200 submissions, 137 cleanups, **137 clamped**, no kernel messages. Not run without the
   module, deliberately.
6. Built through the real builder: byte-identical (sha256 `5033a028…`). Deployed, then
   `rmmod` and `scripts/load-modules.sh` reloaded it, as at boot. Not yet through a reboot.
7. Jellyfin `HardwareAccelerationType` set back to `vaapi` (backup of the software config:
   `encoding.xml.bak-20261129-software`).

Rollback: set `HardwareAccelerationType` to `none` and restart Jellyfin; `rmmod i915_ebfix`.

## Evidence and confidence

Verified directly on **2026-11-29**:

- **NAS, read-only:** `5.10.60-qnap #1`, built 2026-05-14 with GCC 4.9.2; QTS 5.2.9 build 20260514. The supplied `nas-ro system` wrapper was used.
- **NAS, read-only:** i915 initialized and exposes its sysfs parameters, but appears in neither `lsmod` nor the module files found under `/lib/modules`; no `i915.ko` or useful `modinfo i915` output was found. This is strong operational evidence that i915 is **built into the kernel**, although `/proc/config.gz` is absent, so `CONFIG_DRM_I915=y` was not read directly. The TS-X51 config in QNAP's source confirms it (see above).
- **NAS, read-only:** about 8 GB RAM, 4,062,732 KiB swap in use, swappiness 25. `modules_disabled=0`; kernel taint is 5313. Module-signing and `MODVERSIONS` configuration remain unknown.
- **Userspace, read-only:** Debian 13 container, jellyfin-ffmpeg 8.1.3, libdrm 2.4.124. No container or FFmpeg setting was changed.
- **Source:** curl downloaded the exact upstream v5.10.60, v5.10.272 and v5.10.273 `i915_gem_execbuffer.c`, the two fix patches, libdrm 2.4.124 `intel_bufmgr_gem.c`, and the 5.10.273 ChangeLog. Files were read/diffed only, never executed or built.
- **Vendor pages:** the NAS reports model TS-251+. QNAP's [QTS 5.2.11.3683 build 20261114 release note](https://www.qnap.com/en-us/release-notes/qts/5.2.11.3683/20261114) lists the TS-251+; a text search of that page found no mention of i915 or a kernel fix. QNAP's [public GPL index](https://sourceforge.net/projects/qosgpl/files/QNAP%20NAS%20GPL%20Source/) shows QTS 5.2.3 as the newest 5.2.x source folder; no 5.2.9/20260514 or 5.2.11 source was listed when fetched.

Still unverified: QNAP's source for build 5.2.9 itself, and a reboot with the module in the boot path. The fix was shown to hold on a forced reproduction of the bug path (see Runtime fix); the natural trigger, memory pressure across the whole machine, was not recreated.

## Root cause

The exact [v5.10.60 source](https://github.com/gregkh/linux/blob/v5.10.60/drivers/gpu/drm/i915/gem/i915_gem_execbuffer.c) has this failure chain:

1. `eb_relocate_parse_slow()` prefaults relocations, then `eb_copy_relocations()` copies them into kernel allocations and sets `have_copy` (lines 1805–1884 and 1902–1963). The trace lists `do_swap_page` among its unreliable (`?`) frames, so a swapped-out relocation page is only a possible route into the slow path; it is not the memory-corruption cause.
2. `eb_parse()` can append one or two shadow/secure batch VMAs with `eb->vma[eb->buffer_count++]` (lines 2368 and 2377).
3. The exec allocation reserves extra parser slots but is not zeroed (lines 3384–3397). Only the original userspace entries are copied. Appending VMAs does not initialize the corresponding extra exec entries' `relocation_count` or `relocs_ptr`.
4. Cleanup reads the **increased** `eb->buffer_count` at line 2031. If an uninitialized extra entry has nonzero `relocation_count`, line 2043 calls `kvfree()` on its garbage `relocs_ptr`. `kvfree()` can reach `kfree()`, matching the trace and its non-pointer-like RDI.

This is an **invalid free past the initialized exec entries**, not evidence of a double free. On a copy error, `eb_copy_relocations()` frees earlier copies and `have_copy` remains false, so the outer cleanup does not free them again. After a successful copy, the outer loop is the only relocation-copy cleanup. Other `kvfree()` calls release the separate exec allocation.

### Verified fix

```diff
 static noinline int eb_relocate_parse_slow(...)
 {
+	const unsigned int count = eb->buffer_count;
 	bool have_copy = false;
 ...
 out:
 	if (have_copy) {
-		const unsigned int count = eb->buffer_count;
```

- Mainline [`ebe162db655881a38de43301151ff7ac940602b5`](https://github.com/torvalds/linux/commit/ebe162db655881a38de43301151ff7ac940602b5), **“drm/i915/gem: Prevent overstepping exec array boundary”**, cherry-picked from [`2a0158925fb943c7ba8f3216e2734952128defc9`](https://github.com/torvalds/linux/commit/2a0158925fb943c7ba8f3216e2734952128defc9). The stable backport names `ebe162db` as its upstream. Both commits are in mainline history.
- 5.10.y [`7bed07cb4daa610cd6d92d9e72a575275a99ed54`](https://github.com/gregkh/linux/commit/7bed07cb4daa610cd6d92d9e72a575275a99ed54), same title and change. Patch fetched and read.
- [Linux 5.10.273 ChangeLog](https://cdn.kernel.org/pub/linux/kernel/v5.x/ChangeLog-5.10.273), released 2026-10-30, contains the stable commit. Downloaded v5.10.272 is vulnerable; v5.10.273 differs from it by exactly this fix in this file. Thus 5.10.273 is the first containing 5.10.y tag, not merely a current branch observation.

**Verified link:** the upstream commit describes precisely this count/copy/parse/cleanup sequence, and the trace has the expected `eb_relocate_parse_slow → kfree` shape and garbage argument. **Hypothesis:** this exact defect caused the QTS oops. A matching oops on an unpatched lab kernel followed by clean patched-kernel tests would confirm it; absence of reproduction would not disprove it because the bad value comes from uninitialized memory.

## Patch routes and feasibility

| Route | Assessment |
|---|---|
| **Keep software transcoding / do nothing** | Lowest risk and the current recommendation. If the diagnosis is right, other GPU users on this kernel can reach the same cleanup path, so a run that succeeded does not show a workload is safe. Removing `/dev/dri` from workloads that do not need it prevents this ioctl path. It does not repair an already tainted kernel; schedule a normal reboot separately. |
| **QTS update** | QTS 5.2.11.3683 (build 20261114) lists the TS-251+ and was built after Linux 5.10.273 was released, but its release note does not show a newer kernel or this backport. A version remaining `5.10.60-qnap` would not prove either presence or absence of a backport. Obtain exact GPL source or written vendor confirmation before treating an update as the fix. Any firmware update and reboot needs owner approval. |
| **Runtime kprobe module** | Built, untested. No flash change, removable, gone after a reboot. See *Runtime fix* above. |
| **Ask QNAP to backport** | Best kernel route. Supply the trace plus the two commit links above and request the one-line stable fix in a supported TS-X51 firmware, with corresponding GPL source/config. This avoids maintaining a private kernel. |
| **Replace `i915.ko`** | **Not applicable:** i915 is operating as built-in code. Building another module cannot replace or unload the running built-in driver. The sibling `qnap-driver-builder` builds external modules with `make M=...`; it does not replace built-in code. Do not insmod a second i915. |
| **Build a full QTS kernel** | Possible from the 5.2.3 source, but that is older than the running 5.2.9 build, and QNAP's boot and recovery path is not established here. Not needed while the runtime fix is an option. |
| **Userspace/softpin** | No FFmpeg switch disables this kernel cleanup. libdrm 2.4.124 supports caller-selected softpin offsets and converts relocations to pinned targets, but its `do_exec2()` simply submits the caller's flags; FFmpeg/i965 cannot be safely switched to `I915_EXEC_NO_RELOC` without a correct all-objects pinning design. A custom driver stack is not a low-risk workaround. |
| **Avoid swap/memory pressure** | May reduce slow-path entry but cannot fix the cleanup. Do not `swapoff` on this host: about 4 GB is swapped out and RAM is already constrained. Even swappiness 0 is not a guarantee. Treat any such experiment as lab-only. |
| **Software `yadif` + `hwupload` + `h264_vaapi`** | Still submits GPU work and is not established to avoid parser/relocation slow paths. It is a performance experiment for a lab, not a kernel-safety workaround. Full software `yadif` + `libx264`, without `/dev/dri`, is the safe alternative. |
| **i915 parameters** | The live parameter list has no relocation/command-parser control. `reset`, `enable_hangcheck`, `disable_power_well`, `enable_guc`, and display options do not correct this cleanup; do not change them as a fix. |

For any future kernel where i915 really is modular, verify before even considering a module test:

```sh
uname -r
modinfo -F vermagic /path/to/i915.ko
cat /proc/sys/kernel/module_sig_enforce 2>/dev/null
cat /proc/sys/kernel/modules_disabled
grep -E 'CONFIG_(DRM_I915|MODVERSIONS|MODULE_SIG|MODULE_SIG_FORCE)' /boot/config-$(uname -r) 2>/dev/null
```

Vermagic must match the running release and configuration; signing enforcement is unknown until the first and last commands return data. The existing builder's boot `autorun.sh` restores external modules after QTS wipes `/lib/modules`, but it neither replaces a built-in driver nor persists a custom firmware kernel. Every QTS update requires revalidation and usually a rebuild.

## Executable plan, lowest risk first

### 1. Freeze exposure and preserve evidence

No GPU test. Keep the PVR and playback transcoding in software mode. **Owner approval:** any production container/configuration change or reboot.

Before any future reproduction, on that machine run:

```sh
: "${DATA:?set DATA to persistent storage}"
mkdir -p "$DATA/gpu-triage/pstore"
{
  date -u; uname -a; cat /proc/version /proc/cmdline
  free; cat /proc/swaps; cat /proc/sys/vm/swappiness
  cat /proc/sys/kernel/tainted
} > "$DATA/gpu-triage/system-before.txt"
dmesg > "$DATA/gpu-triage/dmesg-before.txt"
cp -a /sys/fs/pstore/. "$DATA/gpu-triage/pstore/" 2>/dev/null || true
```

Also record the exact FFmpeg command, input sample identity/duration, container image digest, package versions, other GPU users, and active recordings/home-automation load. Expected: saved system, memory, command-line, dmesg and any pstore evidence. **Gate:** stop if a new oops is already present or home automation/recording is not healthy. Rollback: none; this only writes diagnostic copies.

### 2. Test off production

Use a disposable TS-X51/Bay Trail machine, ideally with remote console and no important data. Boot stock upstream 5.10.60 for the vulnerable run and 5.10.273 for the fixed run, using the same FFmpeg/container and 1080i sample. Upstream-kernel success validates the diagnosis, not QTS compatibility.

```sh
uname -r                       # gate: exactly the intended test kernel
test -r "$INPUT"              # INPUT=read-only 1080i H.264 DVB sample
test ! -e ./gpu-test-output.mp4
timeout -k 10s 45s nice -n 19 /usr/lib/jellyfin-ffmpeg/ffmpeg \
  -hide_banner -nostdin -loglevel verbose \
  -hwaccel vaapi -hwaccel_device /dev/dri/renderD128 \
  -hwaccel_output_format vaapi -i "$INPUT" -t 10 \
  -map 0:v:0 -an -sn -dn -vf deinterlace_vaapi \
  -c:v h264_vaapi -qp 24 ./gpu-test-output.mp4
rc=$?
dmesg > ./dmesg-after.txt
printf 'ffmpeg rc=%s\n' "$rc"
```

Run once first. `timeout` exit 124/137 is a failure, not a pass. If an oops/hang occurs, stop testing that boot and reboot the lab machine. If vulnerable 5.10.60 reproduces the same `kfree`/`eb_relocate_parse_slow` trace, test 5.10.273; start with one run, then ten bounded runs only if clean. **Go:** identical vulnerable failure and ten clean fixed runs. **No-go/inconclusive:** no vulnerable reproduction, a different failure, or any fixed-kernel warning/oops. Rollback: boot the stock lab kernel and delete only generated test outputs after inspection.

### 3. Obtain a supported kernel fix

Request QNAP's exact 5.2.9/20260514 GPL source/config and backport status, and check the same for 5.2.11. **Gate for firmware:** official model-compatible image, verified backport/source or an independently accepted firmware-maintenance reason, configuration/data backup, and a scheduled window. **Owner approval:** firmware installation and reboot. Expected after reboot: healthy home automation/recording and `uname -r` recorded; a version string alone is not fix verification. Rollback: only a vendor-supported firmware recovery/rollback procedure confirmed before installation.

### 4. Custom kernel: not pursued

Superseded by the runtime fix. A full kernel would need the exact source or an accepted version gap, and a demonstrated recovery to stock firmware.

### 5. Production validation only after a verified fix

**Owner approval explicitly required:** running the GPU on production, stopping other GPU users, and any reboot. Choose a maintenance window with home automation given priority; keep all other GPU clients idle and use a read-only source recording. Save evidence as in step 1, run the bounded command from step 2 once, then save `dmesg-after.txt` and compare it with the saved pre-test log (the old oops remains in the ring buffer).

**Go:** FFmpeg exits 0 before timeout, output is valid, no new kernel warning/oops appears, and production services remain healthy. One pass permits only cautious continued use, not a proof of correctness. **No-go:** any hang, timeout, new i915 error, or service degradation; remove GPU access and return to software. **Rollback:** stop the test workload, disable `/dev/dri` for it, and perform the owner-approved reboot needed to return an oopsed/tainted kernel to a clean state.
