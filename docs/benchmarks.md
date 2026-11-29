# Benchmarks: video on a Celeron J1900 NAS

Hardware: QNAP TS-X51, Intel Celeron J1900 (Bay Trail, 4 cores), 8 GB RAM, QTS kernel
5.10.60-qnap. ffmpeg is `jellyfin-ffmpeg` inside the Jellyfin container. The NAS is a live
machine that also runs home automation, cameras and the PVR, so these are field measurements,
not lab ones. Speeds are multiples of realtime. Picture quality was not compared.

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

Hardware results were not re-measured on 29 November, because of the crash below.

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

## TV playback observation

2026-11-13: while a TV played a recording, the NAS's software transcode ran at about
**2.5 frames per second**, with 25 needed. This is an observation made at the time; the server
log was not kept, so it cannot be checked again.
