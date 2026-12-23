/* Loaded before libc, this writes down each time a program tries to reach another machine, with the test that did.
 * It sees every client, the ones that never pass through Python's socket module too (primp, GDAL's curl). It blocks
 * nothing. A statically linked program escapes it, such as docker. scripts/offline.sh uses it (stage 390). */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static void note(const char *how, const char *where, int port) {
  const char *log = getenv("NET_ATTEMPTS"), *test = getenv("PYTEST_CURRENT_TEST");
  int before = errno, file = log ? open(log, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644) : -1;
  char line[2000];
  int n = snprintf(line, sizeof line, "%s %s:%d by %s\n", how, where, port, test ? test : program_invocation_short_name);
  if (file >= 0) {
    if (write(file, line, n < (int)sizeof line ? n : (int)sizeof line - 1) < 0) perror(log);
    close(file);
  }
  errno = before;
}

static void look(const char *how, const struct sockaddr *to) {
  const char *proxy = getenv("NET_PROXY_PORT"); /* a proxy on this machine leads to others */
  char where[INET6_ADDRSTRLEN] = "";
  int port, here;
  if (to && to->sa_family == AF_INET) {
    const struct sockaddr_in *v4 = (const struct sockaddr_in *)to;
    inet_ntop(AF_INET, &v4->sin_addr, where, sizeof where);
    port = ntohs(v4->sin_port);
    here = !strncmp(where, "127.", 4) || !strcmp(where, "0.0.0.0");
  } else if (to && to->sa_family == AF_INET6) {
    const struct sockaddr_in6 *v6 = (const struct sockaddr_in6 *)to;
    inet_ntop(AF_INET6, &v6->sin6_addr, where, sizeof where);
    port = ntohs(v6->sin6_port);
    here = !strcmp(where, "::1") || !strcmp(where, "::") || !strncmp(where, "::ffff:127.", 11);
  } else return;
  if (!here || (proxy && atoi(proxy) == port)) note(how, where, port);
}

int connect(int fd, const struct sockaddr *to, socklen_t size) {
  static int (*real)(int, const struct sockaddr *, socklen_t);
  if (!real) real = dlsym(RTLD_NEXT, "connect");
  look("connect to", to);
  return real(fd, to, size);
}

ssize_t sendto(int fd, const void *data, size_t n, int flags, const struct sockaddr *to, socklen_t size) {
  static ssize_t (*real)(int, const void *, size_t, int, const struct sockaddr *, socklen_t);
  if (!real) real = dlsym(RTLD_NEXT, "sendto");
  look("send to", to);
  return real(fd, data, n, flags, to, size);
}

int getaddrinfo(const char *name, const char *service, const struct addrinfo *hints, struct addrinfo **found) {
  static int (*real)(const char *, const char *, const struct addrinfo *, struct addrinfo **);
  unsigned char address[sizeof(struct in6_addr)];
  char own[256] = "";
  if (!real) real = dlsym(RTLD_NEXT, "getaddrinfo");
  gethostname(own, sizeof own - 1);
  /* An address, this machine's own name and a socket's path are looked up without a name server. */
  if (name && *name && *name != '/' && strcmp(name, "localhost") && strcmp(name, own) &&
      inet_pton(AF_INET, name, address) != 1 && inet_pton(AF_INET6, name, address) != 1)
    note("look up", name, service ? atoi(service) : 0);
  return real(name, service, hints, found);
}
