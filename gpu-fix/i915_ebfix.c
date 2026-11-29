// SPDX-License-Identifier: GPL-2.0
/*
 * Runtime fix for the i915 invalid free in eb_relocate_parse_slow() on one
 * specific kernel build: QNAP 5.10.60-qnap, QTS 5.2.9 build 20260514, x86_64.
 * Same effect as mainline ebe162db655881a38de43301151ff7ac940602b5: the cleanup
 * loop must stop at the number of exec entries userspace passed in, not at
 * buffer_count after the command parser has appended VMAs.
 *
 * The compiler emitted two copies of "mov eb->buffer_count,%ebx" (eb in %r15)
 * in front of that loop, at +0x24d and +0x42d. A kprobe on the instruction after
 * each one lowers %ebx to eb->args->buffer_count.
 * The module refuses to load if the surrounding bytes differ.
 */
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/kprobes.h>
#include <linux/string.h>
#include <uapi/drm/i915_drm.h>

#define ARGS_OFFSET  0x10	/* offsetof(struct i915_execbuffer, args) */

static const u8 before[] = { 0x41, 0x8b, 0x5f, 0x58 };	/* mov 0x58(%r15),%ebx */

static ulong hits, clamped;
module_param(hits, ulong, 0444);
module_param(clamped, ulong, 0444);

static int fix_pre(struct kprobe *p, struct pt_regs *regs)
{
	struct drm_i915_gem_execbuffer2 *args =
		*(struct drm_i915_gem_execbuffer2 **)(regs->r15 + ARGS_OFFSET);

	hits++;
	if (args->buffer_count < (u32)regs->bx) {
		regs->bx = args->buffer_count;
		clamped++;
	}
	return 0;
}

/* A post handler keeps the probe from being jump-optimised. */
static void fix_post(struct kprobe *p, struct pt_regs *regs, unsigned long flags)
{
}

#define PROBE(off) {						\
	.symbol_name = "eb_relocate_parse_slow",		\
	.offset = (off),					\
	.pre_handler = fix_pre,					\
	.post_handler = fix_post,				\
	.flags = KPROBE_FLAG_DISABLED,	/* text untouched until checked */ \
}

static struct kprobe kp[] = { PROBE(0x251), PROBE(0x431) };

/* The instruction each probe sits on. */
static const u8 at0[] = { 0x48, 0xc7, 0x44, 0x24, 0x30, 0x00, 0x00, 0x00, 0x00 };
static const u8 at1[] = { 0x85, 0xdb };			/* test %ebx,%ebx */

static void ebfix_remove(int n)
{
	while (n--)
		unregister_kprobe(&kp[n]);
}

static int check(int i, const u8 *at, size_t len)
{
	const u8 *addr = (const u8 *)kp[i].addr;

	return memcmp(addr - sizeof(before), before, sizeof(before)) ||
	       memcmp(addr, at, len);
}

static int __init ebfix_init(void)
{
	int i, err;

	for (i = 0; i < ARRAY_SIZE(kp); i++) {
		err = register_kprobe(&kp[i]);
		if (err)
			goto out;
	}
	if (check(0, at0, sizeof(at0)) || check(1, at1, sizeof(at1))) {
		pr_err("i915_ebfix: unexpected code, not this kernel build\n");
		err = -ENODEV;
		goto out;
	}
	for (i = 0; i < ARRAY_SIZE(kp); i++) {
		err = enable_kprobe(&kp[i]);
		if (err) {
			i = ARRAY_SIZE(kp);
			goto out;
		}
	}
	pr_info("i915_ebfix: active\n");
	return 0;
out:
	ebfix_remove(i);
	return err;
}

static void __exit ebfix_exit(void)
{
	ebfix_remove(ARRAY_SIZE(kp));
	pr_info("i915_ebfix: removed, hits=%lu clamped=%lu\n", hits, clamped);
}

module_init(ebfix_init);
module_exit(ebfix_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Clamp i915 execbuffer relocation cleanup (QNAP 5.10.60 build 20260514)");
