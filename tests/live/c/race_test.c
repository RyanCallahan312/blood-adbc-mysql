// A nested struct parameter behind a guard page, and ConnectionRelease racing a stream's release.
#include "adbc.h"
#include <dlfcn.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#define OK(x)                                                                                                                              \
    do {                                                                                                                                   \
        if (!(x)) {                                                                                                                        \
            printf("FAIL %d %s [%s]\n", __LINE__, #x, e.message ? e.message : "");                                                         \
            return 1;                                                                                                                      \
        }                                                                                                                                  \
    } while (0)
static void sr(struct ArrowSchema *s) { s->release = NULL; }
static void ar(struct ArrowArray *a) { a->release = NULL; }
static struct AdbcDriver d;
static atomic_int go;

static int open_count(void) {
    int n = 0;
    for (int f = 3; f < 4096; f++)
        if (fcntl(f, F_GETFD) != -1)
            n++;
    return n;
}
static void *rel(void *p) {
    while (!go)
        ;
    struct ArrowArrayStream *r = p;
    r->release(r);
    return NULL;
}
int main(int c, char **v) {
    void *h = dlopen(v[1], RTLD_NOW);
    AdbcStatusCode (*init)(int, void *, struct AdbcError *) = dlsym(h, "AdbcDriverInit");
    struct AdbcError e;
    memset(&e, 0, sizeof e);
    OK(init(ADBC_VERSION_1_1_0, &d, &e) == 0);
    struct AdbcDatabase db = {0};
    OK(!d.DatabaseNew(&db, &e));
    OK(!d.DatabaseSetOption(&db, "uri", v[2], &e));
    OK(!d.DatabaseInit(&db, &e));
    {
        struct AdbcConnection k = {0};
        struct AdbcStatement s = {0};
        OK(!d.ConnectionNew(&k, &e));
        OK(!d.ConnectionInit(&k, &db, &e));
        OK(!d.StatementNew(&k, &s, &e));
        size_t pg = getpagesize();
        char *m = mmap(NULL, 2 * pg, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0);
        OK(!mprotect(m + pg, pg, PROT_NONE));
        const void **one = (const void **)(m + pg - 8);
        one[0] = NULL;
        const void *topb[1] = {NULL};
        struct ArrowSchema cs = {.format = "+s", .name = "x", .flags = 2, .release = sr}, *cp = &cs,
                           ts = {.format = "+s", .name = "", .n_children = 1, .children = &cp, .release = sr};
        struct ArrowArray ca = {.length = 1, .n_buffers = 1, .buffers = one, .release = ar}, *ap = &ca,
                          ta = {.length = 1, .n_buffers = 1, .buffers = topb, .n_children = 1, .children = &ap, .release = ar};
        OK(!d.StatementSetSqlQuery(&s, "select ?", &e));
        OK(d.StatementBind(&s, &ta, &ts, &e) == ADBC_STATUS_NOT_IMPLEMENTED);
        e.release(&e);
        OK(!ta.release && !ts.release);
        OK(!d.StatementRelease(&s, &e));
        OK(!d.ConnectionRelease(&k, &e));
    }
    int baseline = open_count();
    int n = atoi(v[3]);
    for (int i = 0; i < n; i++) {
        struct AdbcConnection k = {0};
        struct AdbcStatement s = {0};
        struct ArrowArrayStream r;
        OK(!d.ConnectionNew(&k, &e));
        OK(!d.ConnectionInit(&k, &db, &e));
        OK(!d.StatementNew(&k, &s, &e));
        OK(!d.StatementSetSqlQuery(&s, "select 1 union all select 2", &e));
        OK(!d.StatementExecuteQuery(&s, &r, NULL, &e));
        go = 0;
        pthread_t t;
        OK(!pthread_create(&t, NULL, rel, &r));
        go = 1;
        for (volatile int z = 0; z < (i % 50) * 200; z++)
            ;
        OK(!d.ConnectionRelease(&k, &e));
        OK(!k.private_data);
        OK(!pthread_join(t, NULL));
        OK(!d.StatementRelease(&s, &e));
    }
    OK(!d.DatabaseRelease(&db, &e));
    int remaining = open_count();
    printf("race: %d rounds, descriptors before %d, after %d\n", n, baseline, remaining);
    OK(remaining <= baseline);
    return 0;
}
