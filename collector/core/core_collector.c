// SPDX-License-Identifier: GPL-2.0
// Loads probes.bpf.o (CO-RE, via the generated skeleton), and every INTERVAL seconds prints one
// JSON line with the per-cgroup run-queue and per-netns TCP aggregates, then resets them:
//   {"t": <unix s>, "runq": {"<cgroup id>": [sum_us, cnt, max_us, slow], ...},
//                   "tcp":  {"<netns inode>": [rtt_sum_us, rtt_cnt, rtt_max_us, rtx], ...}}
// With -x it also records, per cgroup, involuntary off-CPU time and memory reclaim time:
//                   "off":  {"<cgroup id>": [blocked_sum_us, blocked_cnt, blocked_max_us,
//                                            reclaim_sum_us, reclaim_cnt], ...}
// The first line, {"ready": true}, is printed once every program is attached.
// Usage: core_collector [-x] [interval_s=5]
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include <bpf/bpf.h>
#include <bpf/libbpf.h>

#include "probes.skel.h"

struct runq_agg { __u64 sum_us, cnt, max_us, slow; };
struct tcp_agg { __u64 rtt_sum_us, rtt_cnt, rtt_max_us, rtx; };
struct off_agg { __u64 blk_sum_us, blk_cnt, blk_max_us, rec_sum_us, rec_cnt; };

#define MAX_KEYS 16384

static volatile sig_atomic_t stop;
static void on_signal(int sig) { (void)sig; stop = 1; }

static int ncpu;

// Read every key of a per-CPU hash, combine CPUs (sum, except max), print, then delete the keys.
static void dump_runq(int fd)
{
	static __u64 keys[MAX_KEYS];
	struct runq_agg *vals = calloc(ncpu, sizeof(*vals));
	int n = 0;
	__u64 key, next;
	void *prev = NULL;
	while (n < MAX_KEYS && bpf_map_get_next_key(fd, prev, &next) == 0) {
		keys[n++] = next;
		key = next;
		prev = &key;
	}
	printf("\"runq\":{");
	for (int i = 0; i < n; i++) {
		if (bpf_map_lookup_elem(fd, &keys[i], vals))
			continue;
		struct runq_agg t = {0};
		for (int c = 0; c < ncpu; c++) {
			t.sum_us += vals[c].sum_us;
			t.cnt += vals[c].cnt;
			t.slow += vals[c].slow;
			if (vals[c].max_us > t.max_us)
				t.max_us = vals[c].max_us;
		}
		bpf_map_delete_elem(fd, &keys[i]);
		printf("%s\"%llu\":[%llu,%llu,%llu,%llu]", i ? "," : "", (unsigned long long)keys[i],
		       (unsigned long long)t.sum_us, (unsigned long long)t.cnt,
		       (unsigned long long)t.max_us, (unsigned long long)t.slow);
	}
	printf("}");
	free(vals);
}

static void dump_tcp(int fd)
{
	static __u32 keys[MAX_KEYS];
	struct tcp_agg *vals = calloc(ncpu, sizeof(*vals));
	int n = 0;
	__u32 key, next;
	void *prev = NULL;
	while (n < MAX_KEYS && bpf_map_get_next_key(fd, prev, &next) == 0) {
		keys[n++] = next;
		key = next;
		prev = &key;
	}
	printf("\"tcp\":{");
	for (int i = 0; i < n; i++) {
		if (bpf_map_lookup_elem(fd, &keys[i], vals))
			continue;
		struct tcp_agg t = {0};
		for (int c = 0; c < ncpu; c++) {
			t.rtt_sum_us += vals[c].rtt_sum_us;
			t.rtt_cnt += vals[c].rtt_cnt;
			t.rtx += vals[c].rtx;
			if (vals[c].rtt_max_us > t.rtt_max_us)
				t.rtt_max_us = vals[c].rtt_max_us;
		}
		bpf_map_delete_elem(fd, &keys[i]);
		printf("%s\"%u\":[%llu,%llu,%llu,%llu]", i ? "," : "", keys[i],
		       (unsigned long long)t.rtt_sum_us, (unsigned long long)t.rtt_cnt,
		       (unsigned long long)t.rtt_max_us, (unsigned long long)t.rtx);
	}
	printf("}");
	free(vals);
}

static void dump_off(int fd)
{
	static __u64 keys[MAX_KEYS];
	struct off_agg *vals = calloc(ncpu, sizeof(*vals));
	int n = 0;
	__u64 key, next;
	void *prev = NULL;
	while (n < MAX_KEYS && bpf_map_get_next_key(fd, prev, &next) == 0) {
		keys[n++] = next;
		key = next;
		prev = &key;
	}
	printf("\"off\":{");
	for (int i = 0; i < n; i++) {
		if (bpf_map_lookup_elem(fd, &keys[i], vals))
			continue;
		struct off_agg t = {0};
		for (int c = 0; c < ncpu; c++) {
			t.blk_sum_us += vals[c].blk_sum_us;
			t.blk_cnt += vals[c].blk_cnt;
			t.rec_sum_us += vals[c].rec_sum_us;
			t.rec_cnt += vals[c].rec_cnt;
			if (vals[c].blk_max_us > t.blk_max_us)
				t.blk_max_us = vals[c].blk_max_us;
		}
		bpf_map_delete_elem(fd, &keys[i]);
		printf("%s\"%llu\":[%llu,%llu,%llu,%llu,%llu]", i ? "," : "", (unsigned long long)keys[i],
		       (unsigned long long)t.blk_sum_us, (unsigned long long)t.blk_cnt,
		       (unsigned long long)t.blk_max_us, (unsigned long long)t.rec_sum_us,
		       (unsigned long long)t.rec_cnt);
	}
	printf("}");
	free(vals);
}

int main(int argc, char **argv)
{
	bool extended = false;
	if (argc > 1 && strcmp(argv[1], "-x") == 0) {
		extended = true;
		argc--;
		argv++;
	}
	double interval = argc > 1 ? atof(argv[1]) : 5.0;
	ncpu = libbpf_num_possible_cpus();
	if (ncpu <= 0) {
		fprintf(stderr, "cannot count CPUs\n");
		return 1;
	}
	struct probes_bpf *skel = probes_bpf__open();
	if (!skel) {
		fprintf(stderr, "open failed: %d\n", -errno);
		return 1;
	}
	skel->rodata->extended = extended;
	if (!extended) {
		bpf_program__set_autoload(skel->progs.on_memcg_reclaim_begin, false);
		bpf_program__set_autoload(skel->progs.on_memcg_reclaim_end, false);
		bpf_program__set_autoload(skel->progs.on_direct_reclaim_begin, false);
		bpf_program__set_autoload(skel->progs.on_direct_reclaim_end, false);
	}
	if (probes_bpf__load(skel)) {
		fprintf(stderr, "load failed: %d\n", -errno);
		probes_bpf__destroy(skel);
		return 1;
	}
	if (probes_bpf__attach(skel)) {
		fprintf(stderr, "attach failed: %d\n", -errno);
		probes_bpf__destroy(skel);
		return 1;
	}
	signal(SIGINT, on_signal);
	signal(SIGTERM, on_signal);
	setvbuf(stdout, NULL, _IOLBF, 0);
	printf("{\"ready\":true}\n");

	struct timespec next;
	clock_gettime(CLOCK_MONOTONIC, &next);
	long step_ns = (long)(interval * 1e9);
	while (!stop) {
		next.tv_nsec += step_ns % 1000000000L;
		next.tv_sec += step_ns / 1000000000L + next.tv_nsec / 1000000000L;
		next.tv_nsec %= 1000000000L;
		if (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL) && stop)
			break;
		struct timespec now;
		clock_gettime(CLOCK_REALTIME, &now);
		printf("{\"t\":%.3f,", now.tv_sec + now.tv_nsec / 1e9);
		dump_runq(bpf_map__fd(skel->maps.runq));
		printf(",");
		dump_tcp(bpf_map__fd(skel->maps.tcp));
		if (extended) {
			printf(",");
			dump_off(bpf_map__fd(skel->maps.off));
		}
		printf("}\n");
	}
	probes_bpf__destroy(skel);
	return 0;
}
