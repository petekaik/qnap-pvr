# J1900 / Bay Trail VA-API: what works, and whether the transcoder can use it

> **Do not enable this yet (2026-11-27).** The full GPU pipeline on a 1080i recording (VA-API
> decode, `deinterlace_vaapi`, `h264_vaapi`) crashed the kernel's `i915` driver on its first run.
> See [Benchmarks](#benchmarks). The diff below is a record of the design, not a recommendation.
>
> **Update (2026-11-29):** the crash is a known `i915` bug, and a runtime fix is loaded on the NAS.
> Jellyfin's own hardware transcoding was re-enabled; the transcoder change below was not made.
> See [the fix plan](J1900-GPU-FIX-PLAN.md) and [`benchmarks.md`](benchmarks.md).

**Yes — with limits.** The camera-streaming tuning did **not** find a working VA-API path; it only noted the iGPU as the only realistic route and left it untested. The working path was found later in the Jellyfin tuning on **2026-11-13**: the Bay Trail iGPU encodes H.264 through the legacy **i965** driver, measured at **1.83× realtime** on a 1080p sample versus **0.43×** for `libx264 -preset veryfast` (about 4× faster). A live check on **2026-11-27** confirmed `vainfo` exposes H.264 decode **and** encode (`VAEntrypointEncSlice`), MPEG-2 decode+encode, VC-1/JPEG decode and VideoProc; `iHD` cannot initialise on this part.

For the PVR it is a **fast, good-enough H.264 profile**, not a replacement for `preservation`. The Bay Trail Gen7 encoder is CQP/CBR-class, quality is below x264 at equal bitrate, it is 8-bit H.264 only (no HEVC), and it cannot produce true interlaced output — while the DVB source here is **1080i**, so it must deinterlace first. Keep `libx264 -preset slow -crf 15` for archival.

## What was found, where and when

| Status | Finding | Where / when |
|---|---|---|
| **Measured** | `h264_vaapi` 1.83×, `libx264 veryfast` 0.43×, Jellyfin default ~0.1× on 1080p. Throughput only; quality not compared. | Jellyfin bench, 2026-11-13 |
| **Configured** | `encoding.xml`: acceleration `none` → `vaapi`; `mpeg2video` added to HW decode; restarted and verified up. | Same session, 2026-11-13 |
| **Measured** | i965 lists H.264/MPEG-2 encode+decode, VC-1/JPEG decode, VideoProc; iHD fails. Jellyfin, Scrypted and ollama have `/dev/dri`; transcode does not. | Live NAS, 2026-11-27 |
| **Unverified** | i965 quality vs x264; `deinterlace_vaapi`/`scale_vaapi` here; B-frames; GPU contention with Jellyfin; Scrypted GPU use. | — |
| **Assumed** | Software 1080p30 x264 would take most of four cores per camera; VA-API was "the only realistic route", untested. MediaMTX stayed remux-only. | Camera docs, 2026-11-10/11; re-checked 2026-11-24 |
| **Wrong assumption** | `docs/PROFILES.md` says `h264_qsv` "would Just Work" with `/dev/dri`. QSV is unavailable; Bay Trail needs i965, not iHD. | This repo, current |

Web research agrees. Bay Trail/Valleyview is Gen7 (a "Gen7 Chop"), borrows the Ivy Bridge codec table, and is handled only by **i965**; iHD targets Gen8/Broadwell+. The driver advertises H.264 encoding and VPP deinterlacing (motion-adaptive and motion-compensated) but no interlaced/MBAFF encoding. Debian bullseye's `i965-va-driver` (2.4.1, main) is decode-only in practice; encoding needs **`i965-va-driver-shaders`** (2.4.1-1, **non-free**), or `h264_vaapi` aborts with the `mfc_context` assertion. bullseye's ffmpeg is **4.3.9** and has `h264_vaapi`, `-vaapi_device`, `-rc_mode` and `-qp`; use **CQP**, because VBR is reported unreliable on several i965 generations. VA-API needs more bitrate than x264 for equal quality.

## Wiring it into the transcoder (proposed diff — not applied)

### `compose.yml` — pass the render node

```diff
   transcode:
     environment:
       - TZ=${TZ}
       - TRANSCODE_CRON=${TRANSCODE_CRON}
+      - LIBVA_DRIVER_NAME=i965   # iHD cannot init on Bay Trail
+    devices:
+      - /dev/dri/renderD128:/dev/dri/renderD128
     volumes:
```

`network_mode: none` is unaffected: VA-API is a local device, not a socket. The render node is
enough headless; `card0` is not needed.

### `transcoder/Dockerfile` — driver + non-free encode shaders

```diff
 FROM pvr-base:latest
+
+RUN sed -i 's/ main$/ main non-free/' /etc/apt/sources.list && \
+    apt-get update && \
+    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
+        i965-va-driver-shaders libva-drm2 vainfo && \
+    rm -rf /var/lib/apt/lists/*
```

Putting this in `transcoder/` rather than `pvr-base/` keeps non-free blobs out of comskip.
`vainfo` lets the first run prove the driver works.

### `transcoder/scripts/config.yaml` — a VA-API profile

```yaml
  vaapi_fast:
    video:
      codec: h264_vaapi
      preset: ""          # empty values are skipped by the pool
      tune: ""
      crf: ""
      pix_fmt: ""
      vaapi_device: /dev/dri/renderD128
      input_extra: "-hwaccel vaapi -hwaccel_output_format vaapi"
      extra: "-vf deinterlace_vaapi=rate=frame,scale_vaapi=w=1280:h=720 -rc_mode CQP -qp 24"
    audio:
      codec: copy
    subtitle:
      codec: copy
      strategy: inline
    output_subdir: "_vaapi"
```

Omitting `scale`, `bitrate`, `channels` and `movflags` is deliberate: the pool's defaults cover
them. `deinterlace_vaapi` is required because `h264_vaapi` cannot encode interlaced frames; drop
it only for a known-progressive source. `-qp 24` is a starting point; 22–26 is the useful range.

### `transcoder/scripts/transcode-pool.sh` — three small changes

```diff
         profiles.${_pname}.video.scale='' \
+        profiles.${_pname}.video.vaapi_device='' \
+        profiles.${_pname}.video.input_extra='' \
         profiles.${_pname}.video.extra='' \
@@
     _add_arg "-filter_threads"
     _add_arg "$FILTER_THREADS"
+    if [ -n "$video_vaapi_device" ]; then
+        _add_arg "-vaapi_device"; _add_arg "$video_vaapi_device"
+    fi
+    for _tok in $video_input_extra; do _add_arg "$_tok"; done
     _add_arg "-i"
@@
-        _add_arg "-preset"; _add_arg "$video_preset"
+        if [ -n "$video_preset" ] && [ "$video_preset" != "null" ]; then
+            _add_arg "-preset"; _add_arg "$video_preset"
+        fi
@@
-        _add_arg "-crf"; _add_arg "$video_crf"
-        _add_arg "-pix_fmt"; _add_arg "$video_pix_fmt"
+        if [ -n "$video_crf" ] && [ "$video_crf" != "null" ]; then
+            _add_arg "-crf"; _add_arg "$video_crf"
+        fi
+        if [ -n "$video_pix_fmt" ] && [ "$video_pix_fmt" != "null" ]; then
+            _add_arg "-pix_fmt"; _add_arg "$video_pix_fmt"
+        fi
```

`-preset`, `-tune`, `-crf` and `-pix_fmt` are libx264 private/generic options that `h264_vaapi`
rejects or misinterprets; making them conditional is all that is needed. `-threads` stays;
VA-API ignores it. **Verify first:** `docker exec transcode vainfo --display drm --device
/dev/dri/renderD128` should show `VAEntrypointEncSlice` for H.264, and one manual run with
`-loglevel info` should report `h264_vaapi` and a speed line. Then run it on one interlaced
recording.

## Risks

- **Quality:** CQP-only in practice, no trusted VBR, i965 below x264 at equal bitrate. Expect larger files than CRF 18–23; do not make it the default.
- **Interlacing:** no true interlaced encode; the 1080i path depends on i965 `deinterlace_vaapi`, unverified here. Fallback: software decode + `yadif` + `hwupload` (costs CPU), or keep `preservation`.
- **GPU contention:** Jellyfin already uses the same node; one Bay Trail encode engine may serialise or fail under two sessions. Schedule the PVR job when Jellyfin is idle.
- **Non-free / EOL:** the shaders have no source; Bay Trail and i965 are legacy and iHD will never support them. `/dev/dri` adds GPU driver attack surface, though `network_mode: none` still holds. Verify again after base-image rebuilds.
- **HEVC and 10-bit:** unavailable on this generation; H.264 8-bit only.

## Benchmarks

2026-11-27, on the NAS: `jellyfin-ffmpeg` inside the Jellyfin container, `nice 19`, 30 s of a
1080i DVB recording from the 300 s mark, recordings read only.

| Test | Result |
|---|---|
| Software decode | 6.4 s, 4.7× realtime |
| VA-API decode | 4.2 s, 7.1× realtime |
| VA-API decode + `deinterlace_vaapi` + `h264_vaapi` (QP 20) | **Kernel oops**, ffmpeg hung |
| Quality (SSIM) and size comparisons | Not run; the benchmark was stopped |

The oops was a `stack segment` fault in `kfree`, called from `i915_gem_do_execbuffer` →
`eb_relocate_parse_slow` (QTS kernel 5.10.60-qnap), in the ffmpeg filter thread. The process sat
idle for about 28 hours until it was killed on 2026-11-29. It exited cleanly with no new kernel
messages, and no reboot was needed. The GPU has not been used or tested since, and a reboot is
the only way to be sure the kernel is clean after an oops.

What is **not** known: whether it reproduces, and which step triggers it. It was not retried,
because this host also runs production services. Jellyfin was set back to software transcoding.

Separate finding: `transcode-pool.sh`, the script the container actually runs, adds no
deinterlace filter. The default `preservation` profile therefore encodes interlaced sources
without deinterlacing them.

## Sources

- [i965 `i965_device_info.c`](https://github.com/intel/intel-vaapi-driver/blob/master/src/i965_device_info.c) — Bay Trail device info, Ivy Bridge codec table, encode/VPP flags.
- [intel-vaapi-driver NEWS](https://github.com/intel/intel-vaapi-driver/blob/master/NEWS) and [issue #480](https://github.com/intel/intel-vaapi-driver/issues/480) — encode history, VBR defects.
- [FFmpeg-user: Interlaced h264_vaapi (2021)](https://ffmpeg.org/pipermail/ffmpeg-user/2021-May/052909.html) — i965 stays progressive with `ildct/ilme`; default QP 20.
- [FFmpeg 4.3 VAAPI header](https://ffmpeg.org/doxygen/4.3/vaapi__encode_8h.html) — `rc_mode`, `qp`.
- [Debian bullseye `i965-va-driver-shaders`](https://packages.debian.org/bullseye/i965-va-driver-shaders) (2.4.1-1, non-free, AVC shaders), [`i965-va-driver`](https://aptpeek.dev/debian/bullseye/main/amd64/i965-va-driver/2.4.1+dfsg1-1) (main, no shaders), [`vainfo`](https://packages.debian.org/bullseye/vainfo), [`ffmpeg` 4.3.9](https://packages.debian.org/bullseye/ffmpeg).
- [FFmpeg VA-API guide](https://ffmpeg-cookbook.com/en/articles/hardware-encode-vaapi/) — i965 for Haswell/older, `-qp` vs bitrate, quality trade-off.
- [Jellyfin J1900 thread](https://forum.jellyfin.org/t-transcoding-on-a-celeron-j1900), [Intel GPU docs](https://jellyfin.org/docs/general/post-install/transcoding/hardware-acceleration/intel/), [i965 vs iHD deinterlacing](https://github.com/intel/media-driver/issues/804).
