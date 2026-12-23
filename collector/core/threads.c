// SPDX-License-Identifier: GPL-2.0
// What /proc and cgroupfs say about who shares the victim's CPUs, without eBPF (results-aws-culprit/).
//   threads <samples per s> <victim slot> <slot>:<pod cgroup dir> ...
// Reads, for every thread of every listed pod, its run time and number of slices
// (/proc/<tid>/schedstat) and the CPU it last ran on (/proc/<tid>/stat). Once a second it prints:
//   {"t": <unix s>, "cpu_ms": <own CPU time>, "vcpus": [CPUs the victim's threads used in this second],
//    "pods": {"<slot>": [usage_us, throttled_us, psi_some_us,     running totals from cgroupfs
//                        run_ms, slices, run_on_vcpus_ms, delay], ...}}   this second, from /proc
// delay = sum over threads of (run time on the victim's CPUs) x (mean slice length), ms^2: a task that
// runs in slices of length L delays a random arrival by usage x L / 2.
// The threads of each pod are listed again every second.
#define _GNU_SOURCE
#include <dirent.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

#define MAX_THREADS 8192
#define MAX_PODS 64
#define MAX_CPU 256

struct pod { int slot; char dir[PATH_MAX]; double run, vrun, delay; unsigned long slices; };
struct thr {
	int tid, pod, fd_stat, fd_sched, seen, cpu;
	unsigned long long run, slices;		// last reading
	double by_cpu[MAX_CPU];			// ms run in this second, by CPU last seen
	unsigned long n;			// slices in this second
};

static struct pod pods[MAX_PODS];
static struct thr *thr;
static int npods, nthr;
static volatile sig_atomic_t stop;
static void on_signal(int sig) { (void)sig; stop = 1; }

static int slurp(int fd, char *buf, size_t n)
{
	ssize_t r = pread(fd, buf, n - 1, 0);
	if (r <= 0)
		return -1;
	buf[r] = 0;
	return 0;
}

static int read_thr(struct thr *t, unsigned long long *run, unsigned long long *slices, int *cpu)
{
	char b[1024], *p;
	unsigned long long wait;
	if (slurp(t->fd_sched, b, sizeof(b)) || sscanf(b, "%llu %llu %llu", run, &wait, slices) != 3)
		return -1;
	if (slurp(t->fd_stat, b, sizeof(b)) || !(p = strrchr(b, ')')))
		return -1;
	p += 2;					// field 3; the CPU is field 39
	for (int f = 3; f < 39; f++) {
		p = strchr(p, ' ');
		if (!p)
			return -1;
		p++;
	}
	*cpu = atoi(p);
	return *cpu >= 0 && *cpu < MAX_CPU ? 0 : -1;
}

static void add_thread(int tid, int pod)
{
	for (int i = 0; i < nthr; i++)
		if (thr[i].tid == tid) {
			thr[i].seen = 1;
			return;
		}
	if (nthr == MAX_THREADS)
		return;
	struct thr *t = &thr[nthr];
	char p[64];
	memset(t, 0, sizeof(*t));
	t->tid = tid;
	t->pod = pod;
	t->seen = 1;
	snprintf(p, sizeof(p), "/proc/%d/stat", tid);
	t->fd_stat = open(p, O_RDONLY | O_CLOEXEC);
	snprintf(p, sizeof(p), "/proc/%d/schedstat", tid);
	t->fd_sched = open(p, O_RDONLY | O_CLOEXEC);
	if (t->fd_stat < 0 || t->fd_sched < 0 || read_thr(t, &t->run, &t->slices, &t->cpu)) {
		if (t->fd_stat >= 0)
			close(t->fd_stat);
		if (t->fd_sched >= 0)
			close(t->fd_sched);
		return;
	}
	nthr++;
}

static void walk(const char *dir, int pod)	// cgroup.threads of a cgroup and everything below it
{
	char p[PATH_MAX];
	int tid;
	snprintf(p, sizeof(p), "%.4000s/cgroup.threads", dir);
	FILE *f = fopen(p, "r");
	if (f) {
		while (fscanf(f, "%d", &tid) == 1)
			add_thread(tid, pod);
		fclose(f);
	}
	DIR *d = opendir(dir);
	struct dirent *e;
	while (d && (e = readdir(d)))
		if (e->d_type == DT_DIR && e->d_name[0] != '.') {
			snprintf(p, sizeof(p), "%.3800s/%.200s", dir, e->d_name);
			walk(p, pod);
		}
	if (d)
		closedir(d);
}

static void list_threads(void)
{
	for (int i = 0; i < nthr; i++)
		thr[i].seen = 0;
	for (int i = 0; i < npods; i++)
		walk(pods[i].dir, i);
	for (int i = 0; i < nthr;) {
		if (thr[i].seen) {
			i++;
			continue;
		}
		close(thr[i].fd_stat);
		close(thr[i].fd_sched);
		thr[i] = thr[--nthr];
	}
}

static unsigned long long cg_value(const char *dir, const char *file, const char *key)
{
	char p[PATH_MAX], b[1024];
	snprintf(p, sizeof(p), "%.4000s/%s", dir, file);
	int fd = open(p, O_RDONLY | O_CLOEXEC);
	unsigned long long v = 0;
	if (fd >= 0) {
		char *s;
		if (!slurp(fd, b, sizeof(b)) && (s = strstr(b, key)))
			v = strtoull(s + strlen(key), NULL, 10);
		close(fd);
	}
	return v;
}

int main(int argc, char **argv)
{
	if (argc < 4 || atoi(argv[1]) < 1) {
		fprintf(stderr, "usage: threads <samples per s> <victim slot> <slot>:<pod cgroup dir> ...\n");
		return 2;
	}
	int hz = atoi(argv[1]), vslot = atoi(argv[2]);
	for (int i = 3; i < argc && npods < MAX_PODS; i++, npods++)
		if (sscanf(argv[i], "%d:%4095s", &pods[npods].slot, pods[npods].dir) != 2) {
			fprintf(stderr, "bad pod argument %s\n", argv[i]);
			return 2;
		}
	struct rlimit rl = {2 * MAX_THREADS + 64, 2 * MAX_THREADS + 64};
	setrlimit(RLIMIT_NOFILE, &rl);
	thr = calloc(MAX_THREADS, sizeof(*thr));
	signal(SIGINT, on_signal);
	signal(SIGTERM, on_signal);
	setvbuf(stdout, NULL, _IOLBF, 0);
	list_threads();
	printf("{\"ready\":true,\"threads\":%d}\n", nthr);

	struct timespec next, now;
	clock_gettime(CLOCK_MONOTONIC, &next);
	while (!stop) {
		for (int i = 0; i < nthr; i++) {
			memset(thr[i].by_cpu, 0, sizeof(thr[i].by_cpu));
			thr[i].n = 0;
		}
		char vcpu[MAX_CPU] = {0};
		for (int s = 0; s < hz && !stop; s++) {
			next.tv_nsec += 1000000000L / hz;
			if (next.tv_nsec >= 1000000000L) {
				next.tv_nsec -= 1000000000L;
				next.tv_sec++;
			}
			clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
			for (int i = 0; i < nthr; i++) {
				unsigned long long run, slices;
				int cpu;
				if (read_thr(&thr[i], &run, &slices, &cpu))
					continue;
				if (run > thr[i].run) {
					thr[i].by_cpu[cpu] += (run - thr[i].run) / 1e6;
					if (pods[thr[i].pod].slot == vslot)
						vcpu[cpu] = 1;
				}
				thr[i].n += slices - thr[i].slices;
				thr[i].run = run;
				thr[i].slices = slices;
				thr[i].cpu = cpu;
			}
		}
		for (int i = 0; i < npods; i++)
			pods[i].run = pods[i].vrun = pods[i].delay = pods[i].slices = 0;
		for (int i = 0; i < nthr; i++) {
			struct pod *p = &pods[thr[i].pod];
			double run = 0, vrun = 0;
			for (int c = 0; c < MAX_CPU; c++) {
				run += thr[i].by_cpu[c];
				if (vcpu[c])
					vrun += thr[i].by_cpu[c];
			}
			p->run += run;
			p->vrun += vrun;
			p->slices += thr[i].n;
			p->delay += vrun * run / (thr[i].n ? thr[i].n : 1);
		}
		struct rusage ru;
		getrusage(RUSAGE_SELF, &ru);
		clock_gettime(CLOCK_REALTIME, &now);
		printf("{\"t\":%.3f,\"cpu_ms\":%.1f,\"vcpus\":[", now.tv_sec + now.tv_nsec / 1e9,
		       ru.ru_utime.tv_sec * 1e3 + ru.ru_utime.tv_usec / 1e3 + ru.ru_stime.tv_sec * 1e3 + ru.ru_stime.tv_usec / 1e3);
		for (int c = 0, first = 1; c < MAX_CPU; c++)
			if (vcpu[c]) {
				printf("%s%d", first ? "" : ",", c);
				first = 0;
			}
		printf("],\"pods\":{");
		for (int i = 0; i < npods; i++)
			printf("%s\"%d\":[%llu,%llu,%llu,%.3f,%lu,%.3f,%.3f]", i ? "," : "", pods[i].slot,
			       cg_value(pods[i].dir, "cpu.stat", "usage_usec "),
			       cg_value(pods[i].dir, "cpu.stat", "throttled_usec "),
			       cg_value(pods[i].dir, "cpu.pressure", "total="),
			       pods[i].run, pods[i].slices, pods[i].vrun, pods[i].delay);
		printf("}}\n");
		list_threads();
	}
	return 0;
}
