// SPDX-License-Identifier: MIT
// Socket polling without ss: one long-running process that reads TCP_INFO for every established
// TCP socket in each pod's network namespace through netlink sock_diag, the interface ss itself
// uses, without forking ss or nsenter on every poll.
//
// At start it enters each given pid's network namespace once, opens a NETLINK_SOCK_DIAG socket
// there (a netlink socket stays bound to the namespace it was created in), and returns. Every
// INTERVAL seconds it dumps IPv4 and IPv6 established sockets per namespace and prints one line:
//   {"t": <unix s>, "pods": {"<pid>": [n_sockets, mean_rtt_ms, max_rtt_ms,
//                                      n_100, mean_100, max_100, n_200, ..., n_1000, mean_1000, max_1000], ...}}
// RTT is tcpi_rtt (smoothed RTT, us) / 1000: the first number of ss's "rtt:a/b" field.
// The first three numbers cover every established socket (Block P). Block Q (results-aws-active/PREREG.md)
// adds one triple per activity window A in ACTIVE_MS: the same over only the sockets that received a
// segment in the last A ms, min(tcpi_last_data_recv, tcpi_last_ack_recv) < A. The eBPF probe
// (tcp_probe, on every received segment) sees exactly those sockets; an idle socket keeps reporting the
// RTT it had when it last carried traffic.
// Usage: sockdiag <interval_s> <duration_s, 0 = until killed> <pid> [<pid> ...]
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/inet_diag.h>
#include <linux/netlink.h>
#include <linux/rtnetlink.h>
#include <linux/sock_diag.h>
#include <linux/tcp.h>
#include <netinet/in.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define TCP_ESTABLISHED_STATE 1

static volatile sig_atomic_t stop;
static void on_signal(int sig) { (void)sig; stop = 1; }

struct stats { long n; double sum_ms, max_ms; };
static const unsigned ACTIVE_MS[] = {100, 200, 500, 1000};
#define N_ACTIVE (sizeof(ACTIVE_MS) / sizeof(ACTIVE_MS[0]))

static void add(struct stats *st, double ms)
{
	st->n++;
	st->sum_ms += ms;
	if (ms > st->max_ms)
		st->max_ms = ms;
}

static int open_in_netns(int pid)
{
	char path[64];
	snprintf(path, sizeof(path), "/proc/%d/ns/net", pid);
	int target = open(path, O_RDONLY | O_CLOEXEC);
	if (target < 0)
		return -1;
	int self = open("/proc/self/ns/net", O_RDONLY | O_CLOEXEC);
	int sk = -1;
	if (self >= 0 && setns(target, CLONE_NEWNET) == 0) {
		sk = socket(AF_NETLINK, SOCK_DGRAM | SOCK_CLOEXEC, NETLINK_SOCK_DIAG);
		if (setns(self, CLONE_NEWNET) != 0) {
			perror("setns back");
			exit(1);
		}
	}
	close(target);
	if (self >= 0)
		close(self);
	return sk;
}

static void dump_family(int sk, int family, struct stats *st, struct stats *act)
{
	struct {
		struct nlmsghdr nlh;
		struct inet_diag_req_v2 req;
	} msg = {
		.nlh = { .nlmsg_len = sizeof(msg), .nlmsg_type = SOCK_DIAG_BY_FAMILY,
			 .nlmsg_flags = NLM_F_REQUEST | NLM_F_DUMP },
		.req = { .sdiag_family = family, .sdiag_protocol = IPPROTO_TCP,
			 .idiag_ext = 1 << (INET_DIAG_INFO - 1),
			 .idiag_states = 1 << TCP_ESTABLISHED_STATE },
	};
	struct sockaddr_nl nl = { .nl_family = AF_NETLINK };
	if (sendto(sk, &msg, sizeof(msg), 0, (struct sockaddr *)&nl, sizeof(nl)) < 0)
		return;
	static char buf[65536];
	for (;;) {
		ssize_t len = recv(sk, buf, sizeof(buf), 0);
		if (len <= 0)
			return;
		for (struct nlmsghdr *h = (struct nlmsghdr *)buf; NLMSG_OK(h, len); h = NLMSG_NEXT(h, len)) {
			if (h->nlmsg_type == NLMSG_DONE || h->nlmsg_type == NLMSG_ERROR)
				return;
			struct inet_diag_msg *d = NLMSG_DATA(h);
			int alen = h->nlmsg_len - NLMSG_LENGTH(sizeof(*d));
			for (struct rtattr *a = (struct rtattr *)(d + 1); RTA_OK(a, alen); a = RTA_NEXT(a, alen)) {
				if (a->rta_type != INET_DIAG_INFO)
					continue;
				struct tcp_info *ti = RTA_DATA(a);
				double ms = ti->tcpi_rtt / 1000.0;
				add(st, ms);
				unsigned age = ti->tcpi_last_data_recv < ti->tcpi_last_ack_recv ?
					       ti->tcpi_last_data_recv : ti->tcpi_last_ack_recv;
				for (unsigned k = 0; k < N_ACTIVE; k++)
					if (age < ACTIVE_MS[k])
						add(&act[k], ms);
			}
		}
	}
}

int main(int argc, char **argv)
{
	if (argc < 4) {
		fprintf(stderr, "usage: %s <interval_s> <duration_s> <pid>...\n", argv[0]);
		return 2;
	}
	double interval = atof(argv[1]), duration = atof(argv[2]);
	int n = argc - 3;
	int *pids = calloc(n, sizeof(int)), *socks = calloc(n, sizeof(int));
	for (int i = 0; i < n; i++) {
		pids[i] = atoi(argv[i + 3]);
		socks[i] = open_in_netns(pids[i]);
		if (socks[i] < 0)
			fprintf(stderr, "pid %d: cannot open sock_diag in its netns: %s\n", pids[i], strerror(errno));
	}
	signal(SIGINT, on_signal);
	signal(SIGTERM, on_signal);
	setvbuf(stdout, NULL, _IOLBF, 0);
	printf("{\"ready\":true}\n");

	struct timespec start, next;
	clock_gettime(CLOCK_MONOTONIC, &start);
	next = start;
	long step_ns = (long)(interval * 1e9);
	while (!stop) {
		struct timespec now;
		clock_gettime(CLOCK_REALTIME, &now);
		printf("{\"t\":%.3f,\"pods\":{", now.tv_sec + now.tv_nsec / 1e9);
		int first = 1;
		for (int i = 0; i < n; i++) {
			if (socks[i] < 0)
				continue;
			struct stats st = {0}, act[N_ACTIVE] = {{0}};
			dump_family(socks[i], AF_INET, &st, act);
			dump_family(socks[i], AF_INET6, &st, act);
			printf("%s\"%d\":[%ld,%.3f,%.3f", first ? "" : ",", pids[i], st.n,
			       st.n ? st.sum_ms / st.n : 0.0, st.max_ms);
			for (unsigned k = 0; k < N_ACTIVE; k++)
				printf(",%ld,%.3f,%.3f", act[k].n, act[k].n ? act[k].sum_ms / act[k].n : 0.0, act[k].max_ms);
			printf("]");
			first = 0;
		}
		printf("}}\n");
		next.tv_nsec += step_ns % 1000000000L;
		next.tv_sec += step_ns / 1000000000L + next.tv_nsec / 1000000000L;
		next.tv_nsec %= 1000000000L;
		if (duration > 0 && (next.tv_sec - start.tv_sec) + (next.tv_nsec - start.tv_nsec) / 1e9 > duration)
			break;
		clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
	}
	return 0;
}
