// Unloads the driver while a thread that used it is still alive. That thread ends afterwards, and
// must not call into memory that is gone.
#include "adbc.h"
#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>

typedef AdbcStatusCode (*Init)(int, void *, struct AdbcError *);
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static int stage;
static Init init;

static void reach(int n) {
    pthread_mutex_lock(&lock);
    stage = n;
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&lock);
}

static void await(int n) {
    pthread_mutex_lock(&lock);
    while (stage < n)
        pthread_cond_wait(&changed, &lock);
    pthread_mutex_unlock(&lock);
}

static void *use(void *unused) {
    struct AdbcError e = ADBC_ERROR_INIT;
    struct AdbcDriver d;
    struct AdbcDatabase db;
    memset(&d, 0, sizeof d);
    memset(&db, 0, sizeof db);
    int bad = init(ADBC_VERSION_1_1_0, &d, &e) || d.DatabaseNew(&db, &e) || d.DatabaseSetOption(&db, "uri", "mysql://u@h", &e) ||
              d.DatabaseRelease(&db, &e);
    reach(1);
    await(2);
    return bad ? unused : NULL;
}

int main(int c, char **v) {
    if (c != 2) return 1;
    void *h = dlopen(v[1], RTLD_NOW);
    if (!h || !(init = (Init)dlsym(h, "AdbcDriverInit")))
        return puts("FAIL: the driver did not load"), 1;
    pthread_t t;
    void *failed = NULL;
    if (pthread_create(&t, NULL, use, &t)) return 1;
    await(1);
    if (dlclose(h))
        return puts("FAIL: dlclose"), 1;
    reach(2);
    if (pthread_join(t, &failed)) return 1;
    puts(failed ? "FAIL: a call failed" : "unload ok");
    return failed != NULL;
}
