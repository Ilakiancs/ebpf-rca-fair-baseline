// SPDX-License-Identifier: GPL-2.0
// Workload of the candidate pods in the culprit pilot (results-aws-culprit/). Idle until the control file
// asks for load, so every candidate looks the same before a run.
//   burn <control file>
// The control file holds one line: <threads> <on_us> <off_us> <start> <stop>   (start, stop: unix s)
// Between start and stop each thread uses on_us of CPU time, then sleeps off_us; off_us 0 never
// sleeps. The file is read ten times a second; it must be written at least that long before start.
// Removing or replacing the file stops the load.
#define _GNU_SOURCE
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

struct job { int n; long on_us, off_us; double start, stop; };
static volatile int cancel;

static double clk(clockid_t c)
{
	struct timespec t;
	clock_gettime(c, &t);
	return t.tv_sec + t.tv_nsec / 1e9;
}

static void nap(double s)
{
	if (s <= 0)
		return;
	struct timespec t = {(time_t)s, (long)((s - (time_t)s) * 1e9)};
	nanosleep(&t, NULL);
}

static int read_job(const char *path, struct job *j)
{
	FILE *f = fopen(path, "r");
	int ok = f && fscanf(f, "%d %ld %ld %lf %lf", &j->n, &j->on_us, &j->off_us, &j->start, &j->stop) == 5;
	if (f)
		fclose(f);
	return ok && j->n > 0 && j->n <= 64 && j->on_us > 0;
}

static void *worker(void *arg)
{
	struct job j = *(struct job *)arg;
	nap(j.start - clk(CLOCK_REALTIME));
	while (!cancel && clk(CLOCK_REALTIME) < j.stop) {
		double c0 = clk(CLOCK_THREAD_CPUTIME_ID);
		while ((clk(CLOCK_THREAD_CPUTIME_ID) - c0) * 1e6 < j.on_us)
			;
		nap(j.off_us / 1e6);
	}
	return NULL;
}

int main(int argc, char **argv)
{
	struct job j, k;
	double last = 0;
	pthread_t t[64];
	if (argc != 2)
		return 2;
	for (;; nap(0.1)) {
		if (!read_job(argv[1], &j) || j.start == last || clk(CLOCK_REALTIME) >= j.stop)
			continue;
		last = j.start;
		cancel = 0;
		for (int i = 0; i < j.n; i++)
			pthread_create(&t[i], NULL, worker, &j);
		while (clk(CLOCK_REALTIME) < j.stop && read_job(argv[1], &k) && k.start == j.start)
			nap(0.1);
		cancel = 1;
		for (int i = 0; i < j.n; i++)
			pthread_join(t[i], NULL);
	}
}
