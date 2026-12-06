// SPDX-License-Identifier: GPL-2.0
// CO-RE version of kernel_probes.bt: the same events and the same arithmetic, but
//  - attached only to stable tracepoints (BTF-typed): sched_wakeup, sched_wakeup_new, sched_switch,
//    tcp_probe (fires at the start of tcp_rcv_established, where the kprobe was) and
//    tcp_retransmit_skb;
//  - aggregated in the kernel per cgroup (run-queue) and per network namespace (TCP), in per-CPU
//    maps, so user space reads a few dozen keys per tick instead of mapping every thread to a pod.
#include "vmlinux.h"
#include <bpf/bpf_core_read.h>
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_tracing.h>

#define TASK_REPORT 0x7f
#define SLOW_US 1000
// Task states counted as involuntary off-CPU time (include/linux/sched.h): uninterruptible (D),
// stopped, traced and frozen. TASK_NOLOAD marks idle waits (TASK_IDLE) and is excluded; ordinary
// interruptible sleep (waiting for a request) is not counted.
#define S_UNINTERRUPTIBLE 0x2
#define S_STOPPED 0x4
#define S_TRACED 0x8
#define S_NOLOAD 0x400
#define S_FROZEN 0x8000
#define S_BLOCKED (S_UNINTERRUPTIBLE | S_STOPPED | S_TRACED | S_FROZEN)

// Set by the loader (-x) before load: also record involuntary off-CPU time and memory reclaim.
const volatile bool extended = false;

struct runq_agg {
	__u64 sum_us;
	__u64 cnt;
	__u64 max_us;
	__u64 slow;
};

struct tcp_agg {
	__u64 rtt_sum_us;
	__u64 rtt_cnt;
	__u64 rtt_max_us;
	__u64 rtx;
};

struct off_agg {
	__u64 blk_sum_us;
	__u64 blk_cnt;
	__u64 blk_max_us;
	__u64 rec_sum_us;
	__u64 rec_cnt;
};

struct {
	__uint(type, BPF_MAP_TYPE_HASH);
	__uint(max_entries, 65536);
	__type(key, __u32);   // thread id
	__type(value, __u64); // time it became runnable (ns)
} qtime SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_HASH);
	__uint(max_entries, 65536);
	__type(key, __u32);   // thread id
	__type(value, __u64); // time it was switched out in a blocked state (ns)
} btime SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_HASH);
	__uint(max_entries, 65536);
	__type(key, __u32);   // thread id
	__type(value, __u64); // time it entered reclaim (ns)
} rtime SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_PERCPU_HASH);
	__uint(max_entries, 16384);
	__type(key, __u64); // cgroup id
	__type(value, struct off_agg);
} off SEC(".maps");

static __always_inline struct off_agg *off_slot(__u64 cg)
{
	struct off_agg *a = bpf_map_lookup_elem(&off, &cg);
	if (!a) {
		struct off_agg zero = {};
		bpf_map_update_elem(&off, &cg, &zero, BPF_NOEXIST);
		a = bpf_map_lookup_elem(&off, &cg);
	}
	return a;
}

// A blocked thread is being woken: charge the time since it blocked to its cgroup.
static __always_inline void end_blocked(struct task_struct *p, __u32 tid)
{
	__u64 *tsp = bpf_map_lookup_elem(&btime, &tid);
	if (!tsp)
		return;
	__u64 us = (bpf_ktime_get_ns() - *tsp) / 1000;
	bpf_map_delete_elem(&btime, &tid);
	struct off_agg *a = off_slot(BPF_CORE_READ(p, cgroups, dfl_cgrp, kn, id));
	if (!a)
		return;
	a->blk_sum_us += us;
	a->blk_cnt += 1;
	if (us > a->blk_max_us)
		a->blk_max_us = us;
}

struct {
	__uint(type, BPF_MAP_TYPE_PERCPU_HASH);
	__uint(max_entries, 16384);
	__type(key, __u64); // cgroup v2 id of the task (= inode of its cgroup directory)
	__type(value, struct runq_agg);
} runq SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_PERCPU_HASH);
	__uint(max_entries, 4096);
	__type(key, __u32); // network namespace inode
	__type(value, struct tcp_agg);
} tcp SEC(".maps");

static __always_inline void mark_runnable(__u32 tid)
{
	__u64 ts = bpf_ktime_get_ns();
	if (tid)
		bpf_map_update_elem(&qtime, &tid, &ts, BPF_ANY);
}

SEC("tp_btf/sched_wakeup")
int BPF_PROG(on_wakeup, struct task_struct *p)
{
	__u32 tid = BPF_CORE_READ(p, pid);
	mark_runnable(tid);
	if (extended)
		end_blocked(p, tid);
	return 0;
}

SEC("tp_btf/sched_wakeup_new")
int BPF_PROG(on_wakeup_new, struct task_struct *p)
{
	mark_runnable(BPF_CORE_READ(p, pid));
	return 0;
}

SEC("tp_btf/sched_switch")
int BPF_PROG(on_switch, bool preempt, struct task_struct *prev, struct task_struct *next,
	     unsigned int prev_state)
{
	// A task switched out while still runnable is re-queued: preempted, or in a state that the
	// tracepoint reports as running. This is the bpftrace script's test on args->prev_state.
	__u32 prev_pid = BPF_CORE_READ(prev, pid);
	int exit_state = BPF_CORE_READ(prev, exit_state);
	if (prev_pid && (preempt || (((prev_state | exit_state) & TASK_REPORT) == 0)))
		mark_runnable(prev_pid);
	else if (extended && prev_pid && !preempt && (prev_state & S_BLOCKED) && !(prev_state & S_NOLOAD)) {
		__u64 ts = bpf_ktime_get_ns();
		bpf_map_update_elem(&btime, &prev_pid, &ts, BPF_ANY);
	}

	__u32 tid = BPF_CORE_READ(next, pid);
	if (!tid)
		return 0;
	__u64 *tsp = bpf_map_lookup_elem(&qtime, &tid);
	if (!tsp)
		return 0;
	__u64 us = (bpf_ktime_get_ns() - *tsp) / 1000;
	bpf_map_delete_elem(&qtime, &tid);

	__u64 cg = BPF_CORE_READ(next, cgroups, dfl_cgrp, kn, id);
	struct runq_agg *a = bpf_map_lookup_elem(&runq, &cg);
	if (!a) {
		struct runq_agg zero = {};
		bpf_map_update_elem(&runq, &cg, &zero, BPF_NOEXIST);
		a = bpf_map_lookup_elem(&runq, &cg);
		if (!a)
			return 0;
	}
	a->sum_us += us; // per-CPU value: no atomics needed
	a->cnt += 1;
	if (us > a->max_us)
		a->max_us = us;
	if (us > SLOW_US)
		a->slow += 1;
	return 0;
}

static __always_inline struct tcp_agg *tcp_slot(const struct sock *sk)
{
	__u32 ns = BPF_CORE_READ(sk, __sk_common.skc_net.net, ns.inum);
	struct tcp_agg *a = bpf_map_lookup_elem(&tcp, &ns);
	if (!a) {
		struct tcp_agg zero = {};
		bpf_map_update_elem(&tcp, &ns, &zero, BPF_NOEXIST);
		a = bpf_map_lookup_elem(&tcp, &ns);
	}
	return a;
}

SEC("tp_btf/tcp_probe")
int BPF_PROG(on_tcp_probe, struct sock *sk, struct sk_buff *skb)
{
	struct tcp_agg *a = tcp_slot(sk);
	if (!a)
		return 0;
	__u64 srtt = BPF_CORE_READ((struct tcp_sock *)sk, srtt_us) >> 3;
	a->rtt_sum_us += srtt;
	a->rtt_cnt += 1;
	if (srtt > a->rtt_max_us)
		a->rtt_max_us = srtt;
	return 0;
}

SEC("tp_btf/tcp_retransmit_skb")
int BPF_PROG(on_retransmit, const struct sock *sk, const struct sk_buff *skb)
{
	struct tcp_agg *a = tcp_slot(sk);
	if (a)
		a->rtx += 1;
	return 0;
}

// Memory reclaim done by a task on behalf of its own cgroup (memory.high/max) or the whole node.
// Loaded only with -x.
static __always_inline int reclaim_begin(void)
{
	__u32 tid = (__u32)bpf_get_current_pid_tgid();
	__u64 ts = bpf_ktime_get_ns();
	bpf_map_update_elem(&rtime, &tid, &ts, BPF_ANY);
	return 0;
}

static __always_inline int reclaim_end(void)
{
	__u32 tid = (__u32)bpf_get_current_pid_tgid();
	__u64 *tsp = bpf_map_lookup_elem(&rtime, &tid);
	if (!tsp)
		return 0;
	__u64 us = (bpf_ktime_get_ns() - *tsp) / 1000;
	bpf_map_delete_elem(&rtime, &tid);
	struct off_agg *a = off_slot(bpf_get_current_cgroup_id());
	if (a) {
		a->rec_sum_us += us;
		a->rec_cnt += 1;
	}
	return 0;
}

SEC("tp_btf/mm_vmscan_memcg_reclaim_begin")
int BPF_PROG(on_memcg_reclaim_begin) { return reclaim_begin(); }

SEC("tp_btf/mm_vmscan_memcg_reclaim_end")
int BPF_PROG(on_memcg_reclaim_end) { return reclaim_end(); }

SEC("tp_btf/mm_vmscan_direct_reclaim_begin")
int BPF_PROG(on_direct_reclaim_begin) { return reclaim_begin(); }

SEC("tp_btf/mm_vmscan_direct_reclaim_end")
int BPF_PROG(on_direct_reclaim_end) { return reclaim_end(); }

char LICENSE[] SEC("license") = "GPL";
