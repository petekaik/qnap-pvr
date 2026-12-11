# Kernel oops, 2026-11-27 (dmesg excerpt, host names removed)

```text
QNAP TS-X51, Intel Celeron J1900 (Bay Trail), GPU 8086:0f31 rev 0e, QTS 5.2.9 build 20260514, kernel 5.10.60-qnap x86_64
cmdline (relevant): i915.disable_power_well=0   i915 params: enable_guc=0 mitigations=auto enable_hangcheck=Y enable_fbc=-1
[457893.314337] stack segment: 0000 [#1] SMP PTI
[457893.318697] CPU: 0 PID: 16697 Comm: vf#0:0 Tainted: P     U   C O      5.10.60-qnap #1
[457893.326685] Hardware name: To be filled by O.E.M. To be filled by O.E.M./Aptio CRB, BIOS QW37AR32 02/17/2015
[457893.336589] RIP: 0010:kfree+0x4a/0x3b0
[457893.340420] Code: 00 80 7f 77 00 00 48 0f 42 2d 32 a5 62 01 48 b8 00 00 00 00 00 ea ff ff 53 48 89 fb 4c 01 f5 48 c1 ed 0c 48 c1 e5 06 48 01 c5 <48> 8b 45 08 48 8d 50 ff a8 01 48 0f 45 ea 48 
[457893.359243] RSP: 0018:ffffc90004f7ba30 EFLAGS: 00010207
[457893.364546] RAX: ffffea0000000000 RBX: 63222c2200000004 RCX: 0000000003cffb93
[457893.371758] RDX: 00000000ffff8881 RSI: 0000000000000000 RDI: 63222c2200000004
[457893.378967] RBP: 018c748e88000000 R08: 0000000000000000 R09: ffffffff816ca600
[457893.386179] R10: ffff88812ab9eb00 R11: 0000000000000001 R12: 000000000000000b
[457893.393388] R13: 0000000000000268 R14: 63222c2280000004 R15: ffffc90004f7bb60
[457893.400601] FS:  00007fd9768b36c0(0000) GS:ffff888277c00000(0000) knlGS:0000000000000000
[457893.408764] CS:  0010 DS: 0000 ES: 0000 CR0: 0000000080050033
[457893.414587] CR2: 00007fd96c0ff990 CR3: 0000000139248000 CR4: 00000000001006f0
[457893.421799] Call Trace:
[457893.424337]  eb_relocate_parse_slow+0x292/0x5a0
[457893.428952]  i915_gem_do_execbuffer+0x150d/0x1eb0
[457893.433740]  ? __swap_entry_free+0xa6/0xe0
[457893.437921]  ? do_swap_page+0x4e2/0x7e0
[457893.441843]  ? handle_mm_fault+0x799/0xf00
[457893.446020]  ? exc_page_fault+0x171/0x420
[457893.450110]  ? asm_exc_page_fault+0x1e/0x30
[457893.454375]  i915_gem_execbuffer2_ioctl+0xd5/0x1d0
[457893.459249]  ? i915_gem_execbuffer_ioctl+0x2c0/0x2c0
[457893.464293]  drm_ioctl_kernel+0xa3/0xe0
[457893.468209]  drm_ioctl+0x21e/0x3d0
[457893.471693]  ? i915_gem_execbuffer_ioctl+0x2c0/0x2c0
[457893.476740]  ? exit_to_user_mode_prepare+0xf5/0x100
[457893.481700]  __x64_sys_ioctl+0x84/0xc0
[457893.485531]  do_syscall_64+0x2d/0x40
[457893.489189]  entry_SYSCALL_64_after_hwframe+0x44/0xa9
[457893.494319] RIP: 0033:0x7fd9842c765b
[457893.497975] Code: 00 48 89 44 24 18 31 c0 48 8d 44 24 60 c7 04 24 10 00 00 00 48 89 44 24 08 48 8d 44 24 20 48 89 44 24 10 b8 10 00 00 00 0f 05 <89> c2 3d 00 f0 ff ff 77 1c 48 8b 44 24 18 64 
[457893.516798] RSP: 002b:00007fd9768b12c0 EFLAGS: 00000246 ORIG_RAX: 0000000000000010
[457893.524442] RAX: ffffffffffffffda RBX: 00007fd974962500 RCX: 00007fd9842c765b
[457893.531654] RDX: 00007fd9768b1370 RSI: 00000000c0406469 RDI: 0000000000000004
[457893.538863] RBP: 00007fd9768b1370 R08: 0000000000000000 R09: 0000000000000000
[457893.546075] R10: 0000000000000098 R11: 0000000000000246 R12: 00000000c0406469
[457893.553285] R13: 0000000000000004 R14: 0000000000000000 R15: 0000000000000000
[457893.560495] Modules linked in: macvlan xt_ipvs ip_vs_rr ip_vs_ftp ip_vs xt_nat xt_addrtype kvm_intel kvm vhost_net tun tap vhost vhost_iotlb cp210x(O) ch341(O) ftdi_sio(O) em28xx_rc(O) em28xx
[457893.560603]  hal_netlink(O) hailo_pci(O) apex(C) gasket(C) r8152(O) usbnet mii igb e1000e mv14xx(O) mpt3sas(O) scsi_transport_sas raid_class scsi_transport_fc k10temp coretemp uas usb_storage
[457893.668757] ---[ end trace 9027b4d342c53605 ]---
```
