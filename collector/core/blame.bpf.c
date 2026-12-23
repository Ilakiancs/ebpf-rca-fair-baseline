// SPDX-License-Identifier: GPL-2.0
// Culprit attribution (results-aws-culprit/): who ran while the victim's threads waited for a CPU?
//
// Every CPU keeps a running total of the time each slot (a pod, or "other"/"idle") has run on it.
// When a victim thread starts waiting on a CPU, the totals of that CPU are saved; when it gets to run,
// the difference is what each slot ran in between. A thread that is moved to another CPU while it waits
// closes one stretch and opens the next, and the stretches are added up before the wait is judged by
// its full length. Stable tracepoints only.
//
// A wait also covers time in which the victim was throttled by its own quota: there is no stable
// tracepoint for that, so the analysis checks cpu.stat first.
#include "vmlinux.h"
#include <bpf/bpf_core_read.h>
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_tracing.h>
#include "blame.h"

#define TASK_REPORT 0x7f
#define MAX_CPUS 256

const volatile __u32 victim_slot = 0;
static const __u64 thr_ns[NTHR] = {0, 500000, 1000000, 2000000, 4000000};

struct cpu_state {
	__u64 ran[MAX_SLOTS];	// closed slices, ns
	__u64 since;		// start of the current slice
	__u32 slot;		// who is running
};

struct wait {
	__u64 start;		// when the thread became runnable
	__u64 mark[MAX_SLOTS];	// totals of `cpu` when this stretch began
	__u64 acc[MAX_SLOTS];	// earlier stretches, on other CPUs
	__u32 cpu;
	__u32 moved;
};

struct {
	__uint(type, BPF_MAP_TYPE_HASH);
	__uint(max_entries, 4096);
	__type(key, __u64);	// cgroup id
	__type(value, __u32);	// slot
} slots SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_ARRAY);
	__uint(max_entries, MAX_CPUS);
	__type(key, __u32);
	__type(value, struct cpu_state);
} cpus SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_HASH);
	__uint(max_entries, 4096);
	__type(key, __u32);	// victim thread id
	__type(value, struct wait);
} waits SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
	__uint(max_entries, 1);
	__type(key, __u32);
	__type(value, struct wait);
} scratch SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
	__uint(max_entries, MAX_SLOTS);
	__type(key, __u32);
	__type(value, struct charge);
} blame SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
	__uint(max_entries, 1);
	__type(key, __u32);
	__type(value, struct totals);
} total SEC(".maps");

static __always_inline __u32 slot_of(struct task_struct *p)
{
	if (!BPF_CORE_READ(p, pid))
		return SLOT_IDLE;
	__u64 cg = BPF_CORE_READ(p, cgroups, dfl_cgrp, kn, id);
	__u32 *s = bpf_map_lookup_elem(&slots, &cg);
	return s ? *s : SLOT_OTHER;
}

// Totals of a CPU now, including the unfinished slice. Read from other CPUs on remote wake-ups; the
// read is not atomic, so a slice that ends at that very moment can be missed or counted twice.
static __always_inline void read_cpu(__u32 cpu, __u64 now, __u64 *out)
{
	struct cpu_state *c = bpf_map_lookup_elem(&cpus, &cpu);
	if (!c)
		return;
	__u32 cur = c->slot;
	__u64 since = c->since;
	for (int i = 0; i < MAX_SLOTS; i++) {
		__u64 v = c->ran[i];
		if (i == cur && since && now > since)
			v += now - since;
		out[i] = v;
	}
}

static __always_inline void wait_begin(__u32 tid, __u32 cpu, __u64 now)
{
	__u32 zero = 0;
	struct wait *w = bpf_map_lookup_elem(&scratch, &zero);
	if (!w)
		return;
	w->start = now;
	w->cpu = cpu;
	w->moved = 0;
	for (int i = 0; i < MAX_SLOTS; i++)
		w->acc[i] = 0;
	read_cpu(cpu, now, w->mark);
	if (bpf_map_update_elem(&waits, &tid, w, BPF_ANY)) {
		struct totals *t = bpf_map_lookup_elem(&total, &zero);
		if (t)
			t->lost++;
	}
}

SEC("tp_btf/sched_wakeup")
int BPF_PROG(on_wakeup, struct task_struct *p)
{
	if (slot_of(p) != victim_slot)
		return 0;
	__u32 tid = BPF_CORE_READ(p, pid);
	// A wake-up of a thread that is already queued or running does not start a new wait.
	if (BPF_CORE_READ(p, on_cpu) || bpf_map_lookup_elem(&waits, &tid))
		return 0;
	wait_begin(tid, BPF_CORE_READ(p, thread_info.cpu), bpf_ktime_get_ns());
	return 0;
}

SEC("tp_btf/sched_wakeup_new")
int BPF_PROG(on_wakeup_new, struct task_struct *p)
{
	if (slot_of(p) == victim_slot)
		wait_begin(BPF_CORE_READ(p, pid), BPF_CORE_READ(p, thread_info.cpu), bpf_ktime_get_ns());
	return 0;
}

SEC("tp_btf/sched_migrate_task")
int BPF_PROG(on_migrate, struct task_struct *p, int dest)
{
	__u32 tid = BPF_CORE_READ(p, pid);
	struct wait *w = bpf_map_lookup_elem(&waits, &tid);
	__u32 zero = 0;
	if (!w)
		return 0;
	struct wait *s = bpf_map_lookup_elem(&scratch, &zero);
	if (!s)
		return 0;
	__u64 now = bpf_ktime_get_ns();
	read_cpu(w->cpu, now, s->mark);
	for (int i = 0; i < MAX_SLOTS; i++)
		if (s->mark[i] > w->mark[i])
			w->acc[i] += s->mark[i] - w->mark[i];
	w->cpu = dest;
	w->moved = 1;
	read_cpu(dest, now, w->mark);
	return 0;
}

SEC("tp_btf/sched_process_exit")
int BPF_PROG(on_exit, struct task_struct *p)
{
	__u32 tid = BPF_CORE_READ(p, pid);
	bpf_map_delete_elem(&waits, &tid);
	return 0;
}

SEC("tp_btf/sched_switch")
int BPF_PROG(on_switch, bool preempt, struct task_struct *prev, struct task_struct *next,
	     unsigned int prev_state)
{
	__u32 cpu = bpf_get_smp_processor_id(), zero = 0;
	__u64 now = bpf_ktime_get_ns();
	struct cpu_state *c = bpf_map_lookup_elem(&cpus, &cpu);
	if (!c)
		return 0;
	__u32 ps = slot_of(prev), ns = slot_of(next);
	if (c->since && ps < MAX_SLOTS)
		c->ran[ps] += now - c->since;
	c->since = now;
	c->slot = ns;

	if (ps == victim_slot) {
		int dead = BPF_CORE_READ(prev, exit_state);
		if (preempt || (((prev_state | dead) & TASK_REPORT) == 0))
			wait_begin(BPF_CORE_READ(prev, pid), cpu, now);
	}
	if (ns != victim_slot)
		return 0;

	__u32 tid = BPF_CORE_READ(next, pid);
	struct wait *w = bpf_map_lookup_elem(&waits, &tid);
	struct totals *t = bpf_map_lookup_elem(&total, &zero);
	if (!w || !t)
		return 0;
	__u64 len = now - w->start;
	bool same = w->cpu == cpu;
	t->waits++;
	t->wait_ns += len;
	t->migrated += w->moved;
	if (!same)
		t->lost++;	// a move without the tracepoint: this stretch cannot be charged
	for (__u32 i = 0; i < MAX_SLOTS; i++) {
		__u64 d = w->acc[i];
		if (same && c->ran[i] > w->mark[i])
			d += c->ran[i] - w->mark[i];
		if (!d)
			continue;
		__u32 k = i;
		struct charge *b = bpf_map_lookup_elem(&blame, &k);
		if (!b)
			continue;
		for (int j = 0; j < NTHR; j++)
			if (len > thr_ns[j])
				b->ns[j] += d;
	}
	bpf_map_delete_elem(&waits, &tid);
	return 0;
}

char LICENSE[] SEC("license") = "GPL";
