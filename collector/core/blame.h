/* Shared by blame.bpf.c and blame.c. */
#ifndef BLAME_H
#define BLAME_H
#define MAX_SLOTS 40	/* candidates a CPU's time can be charged to */
#define SLOT_OTHER 0	/* anything not listed: host processes, kernel threads */
#define SLOT_IDLE 1	/* the CPU was idle although the victim was runnable */
#define NTHR 5		/* wait-length thresholds, see thr_ns in blame.bpf.c */
struct charge { unsigned long long ns[NTHR]; };	/* time charged, waits longer than thr_ns[i] only */
struct totals { unsigned long long waits, migrated, wait_ns, lost; };
#endif
