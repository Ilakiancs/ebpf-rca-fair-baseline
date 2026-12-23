// SPDX-License-Identifier: GPL-2.0
// Loads blame.bpf.o and prints one JSON line per INTERVAL with running totals since the start (us):
//   {"t": <unix s>, "waits": [count, migrated, total_us, lost],
//    "blame": {"<slot>": [all, >0.5 ms, >1 ms, >2 ms, >4 ms], ...}, "cost": [cpu_ms, bpf_ms]}
// cpu_ms is this process's CPU time, bpf_ms the run time of its programs (needs
// kernel.bpf_stats_enabled=1; 0 otherwise). The first line, {"ready": true}, follows the attach.
// Usage: blame <interval_s> <victim slot> <cgroup id>:<slot> ...
//   Slots 0 (other) and 1 (idle) are reserved; list every cgroup of a pod, containers included.
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>

#include <bpf/bpf.h>
#include <bpf/libbpf.h>

#include "blame.h"
#include "blame.skel.h"

static volatile sig_atomic_t stop;
static void on_signal(int sig) { (void)sig; stop = 1; }

int main(int argc, char **argv)
{
	if (argc < 4) {
		fprintf(stderr, "usage: blame <interval_s> <victim slot> <cgroup id>:<slot> ...\n");
		return 2;
	}
	double interval = atof(argv[1]);
	int victim = atoi(argv[2]), ncpu = libbpf_num_possible_cpus();
	if (interval <= 0 || victim < 2 || victim >= MAX_SLOTS || ncpu <= 0) {
		fprintf(stderr, "bad interval, victim slot or CPU count\n");
		return 2;
	}
	struct blame_bpf *skel = blame_bpf__open();
	if (!skel)
		return 1;
	skel->rodata->victim_slot = victim;
	if (blame_bpf__load(skel)) {
		fprintf(stderr, "load failed\n");
		return 1;
	}
	for (int i = 3; i < argc; i++) {
		unsigned long long cg;
		unsigned int slot;
		if (sscanf(argv[i], "%llu:%u", &cg, &slot) != 2 || slot < 2 || slot >= MAX_SLOTS) {
			fprintf(stderr, "bad slot argument %s\n", argv[i]);
			return 2;
		}
		__u64 key = cg;
		__u32 val = slot;
		if (bpf_map_update_elem(bpf_map__fd(skel->maps.slots), &key, &val, BPF_ANY)) {
			fprintf(stderr, "cannot add cgroup %llu\n", cg);
			return 1;
		}
	}
	if (blame_bpf__attach(skel)) {
		fprintf(stderr, "attach failed\n");
		return 1;
	}
	signal(SIGINT, on_signal);
	signal(SIGTERM, on_signal);
	setvbuf(stdout, NULL, _IOLBF, 0);
	printf("{\"ready\":true}\n");

	struct charge *b = calloc(ncpu, sizeof(*b));
	struct totals *tv = calloc(ncpu, sizeof(*tv));
	struct timespec next, now;
	clock_gettime(CLOCK_MONOTONIC, &next);
	long step = (long)(interval * 1e9);
	while (!stop) {
		next.tv_nsec += step % 1000000000L;
		next.tv_sec += step / 1000000000L + next.tv_nsec / 1000000000L;
		next.tv_nsec %= 1000000000L;
		clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
		clock_gettime(CLOCK_REALTIME, &now);	// a last line is printed on SIGTERM too
		struct totals t = {0};
		__u32 key = 0;
		if (!bpf_map_lookup_elem(bpf_map__fd(skel->maps.total), &key, tv))
			for (int c = 0; c < ncpu; c++) {
				t.waits += tv[c].waits;
				t.migrated += tv[c].migrated;
				t.wait_ns += tv[c].wait_ns;
				t.lost += tv[c].lost;
			}
		printf("{\"t\":%.3f,\"waits\":[%llu,%llu,%llu,%llu],\"blame\":{", now.tv_sec + now.tv_nsec / 1e9,
		       t.waits, t.migrated, t.wait_ns / 1000, t.lost);
		int first = 1;
		for (__u32 s = 0; s < MAX_SLOTS; s++) {
			if (bpf_map_lookup_elem(bpf_map__fd(skel->maps.blame), &s, b))
				continue;
			unsigned long long sum[NTHR] = {0};
			for (int c = 0; c < ncpu; c++)
				for (int j = 0; j < NTHR; j++)
					sum[j] += b[c].ns[j];
			if (!sum[0])
				continue;
			printf("%s\"%u\":[", first ? "" : ",", s);
			first = 0;
			for (int j = 0; j < NTHR; j++)
				printf("%s%llu", j ? "," : "", sum[j] / 1000);
			printf("]");
		}
		__u64 run_ns = 0;
		struct bpf_program *p;
		bpf_object__for_each_program(p, skel->obj) {
			struct bpf_prog_info info = {0};
			__u32 len = sizeof(info);
			if (!bpf_obj_get_info_by_fd(bpf_program__fd(p), &info, &len))
				run_ns += info.run_time_ns;
		}
		struct rusage ru;
		getrusage(RUSAGE_SELF, &ru);
		printf("},\"cost\":[%.1f,%.1f]}\n",
		       ru.ru_utime.tv_sec * 1e3 + ru.ru_utime.tv_usec / 1e3 + ru.ru_stime.tv_sec * 1e3 +
			       ru.ru_stime.tv_usec / 1e3, run_ns / 1e6);
	}
	blame_bpf__destroy(skel);
	return 0;
}
