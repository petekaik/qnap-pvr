# Benchmarks: video on a Celeron J1900 NAS

Hardware: QNAP TS-X51, Intel Celeron J1900 (Bay Trail, 4 cores), 8 GB RAM, QTS kernel
5.10.60-qnap. ffmpeg is `jellyfin-ffmpeg` inside the Jellyfin container. The NAS is a live
machine that also runs home automation, cameras and the PVR, so these are field measurements,
not lab ones. Speeds are multiples of realtime. Picture quality was compared once, on
29 November ([below](#29-november-with-the-fix-loaded)).

Clips: **A** is a 1080p progressive H.264 MP4 at 25 fps. **B** is a 1080i (top field first)
H.264 DVB recording at 25 fps, 30 s starting at 300 s.

## Commands

`$F` is `/usr/lib/jellyfin-ffmpeg/ffmpeg -hide_banner -nostdin`.
`$HW` is `-hwaccel vaapi -hwaccel_device /dev/dri/renderD128 -hwaccel_output_format vaapi`.

```sh
# hw-encode
$F $HW -t 20 -i A -vf scale_vaapi=format=nv12 -c:v h264_vaapi -b:v 6M -c:a aac -f null -
# sw-encode
$F -t 10 -i A -c:v libx264 -preset veryfast -f null -
# sw-decode
$F -ss 300 -t 30 -i B -an -sn -f null -
# hw-decode
$F -ss 300 -t 30 $HW -i B -an -sn -f null -
# sw-full (software decode, deinterlace, encode)
$F -ss 300 -t 30 -i B -an -sn -vf yadif -c:v libx264 -preset veryfast -crf 20 -f null -
```

## Results

| Date | Test | Result | Notes |
|---|---|---|---|
| 2026-11-13 | hw-encode | **1.83×** | ffmpeg version not recorded |
| 2026-11-13 | sw-encode | **0.43×** | ffmpeg version not recorded; before the CPU priority change below |
| 2026-11-27 | sw-decode | **4.7×** | ffmpeg 8.1.3, `nice 19` |
| 2026-11-27 | hw-decode | **7.1×** | ffmpeg 8.1.3, `nice 19` |
| 2026-11-27 | full hardware path | **kernel oops** | see below |
| 2026-11-29 | sw-decode | **4.3× and 5.1×** | two runs, ffmpeg 8.1.3, `nice 19` |
| 2026-11-29 | sw-encode, three runs back to back | **0.11×**, then **0.45×** and **0.48×** | ffmpeg 8.1.3, command unchanged |
| 2026-11-29 | sw-encode | **0.056×** | ffmpeg 8.1.3, `nice 19` |
| 2026-11-29 | sw-encode, first 4 s, no audio | **0.24×**, and **0.11×** with `nice 19` | ffmpeg 8.1.3 |
| 2026-11-29 | sw-full | **about 0.086×**, did not finish | stopped by a 300 s time limit after 25.6 s of video |
| 2026-11-29 | full hardware path, fix loaded | **1.90×**, **1.91×**, **1.94×** | three runs, completed; [details below](#29-november-with-the-fix-loaded) |

### Software encoding varies from run to run

On 22 November the NAS was reconfigured to give home automation CPU priority; the media
containers now have the lowest CPU share. On 29 November the unchanged sw-encode command, run
three times back to back, gave 0.11×, 0.45× and 0.48×. The last two are close to the 0.43× of
13 November, so the lower priority does not by itself stop software encoding from reaching that
speed. The other runs that day, at `nice 19` or on a shorter clip, gave between 0.056× and
0.24×, as did the first of the three. During the day's runs the load average was between about
2 and 11 on four cores, and swap was in use. **Why some runs are so much slower has not been
established**: priority, other load, memory pressure and a cold start were not separated from
each other. Treat any single encode figure from this machine with caution.

## 29 November, with the fix loaded

After the [kernel fix](#cause-and-fix) was loaded, the hardware paths were measured again on
clip B, 30 s, unless noted. Runs used a throwaway container from the same Jellyfin image (same
ffmpeg 8.1.3), with Jellyfin's 2 GB memory cap, 2 CPUs and `nice 19`. Unlike Jellyfin it had
the default CPU share, which favours the software rows. The NAS had just rebooted; load average
was 8 to 40 from its own start-up work, not from these runs. "Full" means VA-API decode,
`deinterlace_vaapi` and `h264_vaapi` encode, written to an MP4.

| Test | Result | Output |
|---|---|---|
| hw-decode, two runs | **17.4×**, **19.5×** | |
| sw-decode, two runs | **3.4×**, **2.9×** | |
| full, `-qp 20` (the crash command), three runs | **1.90×**, **1.91×**, **1.94×** | 5.0 Mbps, no kernel messages |
| full, `-qp 24` | **1.97×** | 3.0 Mbps |
| full, `-qp 24`, scaled to 720p | **2.38×** | 1.7 Mbps |
| full, `-b:v 8M -maxrate 10M` | **1.51×** | 7.8 Mbps |
| full, field rate (50 fps out) | **0.78×** | too slow for live use |
| hw decode and deinterlace, libx264 veryfast | **0.61×** | |
| sw-full | **0.49×** | completed |
| hw-encode, two runs | **2.18×**, **2.22×** | |
| sw-encode, two runs | **0.36×**, **0.33×** | |

In the Jellyfin container itself (lowest CPU share), the full path at `-b:v 8M -maxrate 10M`
to a null output ran at **1.90×** and **1.78×**. **Two streams at once ran at 1.00× and 1.02×
each**: the GPU tops out at about twice realtime in total, so one TV is comfortable and two are
at the limit. The crash command was also run once inside Jellyfin just after the reboot, at load
31: **0.77×**, completed.

### Picture quality

10 s of clip B, deinterlaced with `yadif` into a lossless FFV1 reference, then encoded by each
encoder and scored against it with ffmpeg's `ssim` filter (1 is identical):

| Encoder | Setting | Bitrate | SSIM |
|---|---|---|---|
| h264_vaapi | `-qp 18` | 6.9 Mbps | 0.9962 |
| h264_vaapi | `-qp 22` | 4.3 Mbps | 0.9944 |
| h264_vaapi | `-qp 26` | 2.5 Mbps | 0.9912 |
| libx264 veryfast | `-crf 18` | 2.8 Mbps | 0.9956 |
| libx264 veryfast | `-crf 22` | 1.6 Mbps | 0.9931 |
| libx264 veryfast | `-crf 26` | 1.0 Mbps | 0.9894 |

At equal SSIM the hardware encoder needs about **1.9 times the bitrate** of libx264 veryfast
(interpolated between rows), while running 4 to 6 times faster. That suits live streaming on
the home network, where bitrate is cheap. It does not suit the archive, which stays on software
encoding. One clip and one metric: treat it as an indication, not a ranking.

## Full hardware path: kernel crash

2026-11-27, clip B:

```sh
$F -ss 300 -t 30 $HW -i B -an -sn -vf deinterlace_vaapi -c:v h264_vaapi -qp 20 out.mp4
```

The first run crashed the `i915` graphics driver:

```text
stack segment: 0000 [#1] SMP PTI
RIP: 0010:kfree+0x4a/0x3b0
Call Trace:
 eb_relocate_parse_slow+0x292/0x5a0
 i915_gem_do_execbuffer+0x150d/0x1eb0
 i915_gem_execbuffer2_ioctl+0xd5/0x1d0
```

ffmpeg hung for about 28 hours until it was killed. It was not retried, so it is not known
whether it reproduces or which step triggers it. The pipeline is **not enabled**.

### Cause and fix

*Added 2026-11-29. The paragraph above is kept as it was written on 27 November.*

The crash is a known `i915` bug, fixed upstream by
[`ebe162db`](https://git.kernel.org/torvalds/c/ebe162db655881a38de43301151ff7ac940602b5)
and in Linux 5.10.273. When an execbuffer takes its slow relocation path, the cleanup loop
frees each copied relocation array, counting to `eb->buffer_count`. On this GPU the command
parser has already appended two buffers by then, so the loop frees two uninitialised pointers.
QTS runs 5.10.60 with `i915` built into the kernel, so the driver cannot be swapped.

The fix is a small kernel module,
[`i915-ebfix`](https://github.com/petekaik/qnap-driver-builder/pull/1), built and loaded at
boot by `qnap-driver-builder`. It hooks the two places that set the loop's bound and lowers it
to the count userspace passed in, which is the upstream fix's effect. It checks the machine
code first and refuses to load on any other kernel build.

Evidence, 29 November:

- A test program forces the slow path on purpose. With the module loaded, 40,200 submissions
  reached the cleanup 137 times, the module corrected all 137, and the kernel logged nothing.
  The same program was not run without the module: that path is what crashed the NAS.
- Real ffmpeg runs never reached the slow path, including under container memory caps down to
  100 MB. Reading the source, reaching it probably needs GPU buffers to move under memory
  pressure across the whole machine, which a container cap does not cause; on 27 November
  3.8 GB of swap was in use. That reading has not been tested.
- The boot loader, run by hand after unloading the module, loads it again
  (`i915_ebfix: active`), and the reloaded module passed the test program too. It has not yet
  been through a reboot.

**Hardware transcoding in Jellyfin was re-enabled on 29 November.** After a QTS update the
module will refuse to load until it is rebuilt for the new kernel; until then, set Jellyfin's
hardware acceleration back to none.

## TV playback observation

2026-11-13: while a TV played a recording, the NAS's software transcode ran at about
**2.5 frames per second**, with 25 needed. This is an observation made at the time; the server
log was not kept, so it cannot be checked again.
