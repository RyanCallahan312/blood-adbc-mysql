// Ownership and versioning rules the Python driver manager can't exercise.
#include "adbc.h"
#include <dlfcn.h>
#include <errno.h>
#include <unistd.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define OK(x)                                                                                                                              \
    do {                                                                                                                                   \
        if (!(x)) {                                                                                                                        \
            printf("FAIL line %d: %s  [%s]\n", __LINE__, #x, e.message ? e.message : "");                                                  \
            return 1;                                                                                                                      \
        }                                                                                                                                  \
    } while (0)
typedef AdbcStatusCode (*Init)(int, void *, struct AdbcError *);
int main(int c, char **v) {
    void *h = dlopen(v[1], RTLD_NOW);
    Init init = (Init)dlsym(h, "AdbcDriverInit");
    const char *uri = v[2];
    struct AdbcError e;
    memset(&e, 0, sizeof e);
    uint64_t words[80];
    memset(words, 0xAB, sizeof words);
    OK(init(ADBC_VERSION_1_0_0, words, &e) == 0);
    for (int i = 29; i < 80; i++)
        OK(words[i] == 0xABABABABABABABABull);
    for (int i = 2; i < 29; i++)
        OK(words[i] != 0xABABABABABABABABull && words[i]);
    memset(words, 0xAB, sizeof words);
    OK(init(ADBC_VERSION_1_1_0, words, &e) == 0);
    for (int i = 2; i < 58; i++)
        OK(words[i] != 0xABABABABABABABABull && words[i]);
    for (int i = 58; i < 80; i++)
        OK(words[i] == 0xABABABABABABABABull);
    OK(init(1002000, words, &e) == ADBC_STATUS_NOT_IMPLEMENTED);
    OK(e.release);
    e.release(&e);
    OK(!e.release && !e.message);
    OK(init(1002000, words, NULL) == ADBC_STATUS_NOT_IMPLEMENTED);
    struct AdbcDriver d;
    memset(&d, 0, sizeof d);
    OK(init(ADBC_VERSION_1_1_0, &d, &e) == 0);
    // a 1.0.0-sized error: nothing past 32 bytes is written
    unsigned char small[64];
    memset(small, 0, 32);
    memset(small + 32, 0xCD, 32);
    struct AdbcError *s = (struct AdbcError *)small;
    struct AdbcDatabase db;
    memset(&db, 0, sizeof db);
    OK(d.DatabaseInit(&db, s) == ADBC_STATUS_INVALID_STATE);
    for (int i = 32; i < 64; i++)
        OK(small[i] == 0xCD);
    s->release(s);
    struct AdbcError x = ADBC_ERROR_INIT;
    x.private_data = (void *)7;
    OK(d.DatabaseInit(&db, &x) == ADBC_STATUS_INVALID_STATE);
    OK(x.private_data == 0);
    OK(d.ErrorGetDetailCount(&x) == 0);
    struct AdbcErrorDetail det = d.ErrorGetDetail(&x, 0);
    OK(!det.key && !det.value && !det.value_length);
    OK(d.DatabaseInit(&db, &x) == ADBC_STATUS_INVALID_STATE);
    x.release(&x); // reused without a release in between
    OK(d.DatabaseNew(&db, &e) == 0);
    OK(d.DatabaseSetOption(&db, "uri", uri, &e) == 0);
    OK(d.DatabaseSetOption(&db, NULL, NULL, &e) == ADBC_STATUS_INVALID_ARGUMENT);
    e.release(&e);
    OK(d.DatabaseInit(&db, &e) == 0);
    struct AdbcConnection k;
    memset(&k, 0, sizeof k);
    struct AdbcStatement st;
    memset(&st, 0, sizeof st);
    OK(d.ConnectionNew(&k, &e) == 0);
    OK(d.StatementNew(&k, &st, &e) == ADBC_STATUS_INVALID_STATE);
    e.release(&e);
    OK(d.ConnectionInit(&k, &db, &e) == 0);
    OK(d.ConnectionInit(&k, &db, &e) == ADBC_STATUS_INVALID_STATE);
    e.release(&e);
    OK(d.DatabaseRelease(&db, &e) == 0);
    OK(d.DatabaseRelease(&db, &e) == ADBC_STATUS_INVALID_STATE);
    e.release(&e);
    OK(d.StatementNew(&k, &st, &e) == 0);
    struct ArrowArrayStream r;
    int64_t n = 0;
    OK(d.StatementExecuteQuery(&st, &r, &n, &e) == ADBC_STATUS_INVALID_STATE);
    e.release(&e);
    const char *big = "with recursive s as (select 1 n union all select n+1 from s where n<30000) select /*+ "
                      "SET_VAR(cte_max_recursion_depth=1000000) */ n, concat('v',n) t from s";
    OK(d.StatementSetSqlQuery(&st, big, &e) == 0);
    OK(d.StatementExecuteQuery(&st, &r, &n, &e) == 0);
    OK(n == -1);
    struct ArrowSchema sc;
    OK(r.get_schema(&r, &sc) == 0);
    OK(sc.n_children == 2 && !strcmp(sc.format, "+s") && !strcmp(sc.children[0]->format, "l") && !strcmp(sc.children[1]->format, "u") &&
       !strcmp(sc.children[1]->name, "t"));
    // move a child out, release the parent, then use and release the child
    struct ArrowSchema mc = *sc.children[1];
    sc.children[1]->release = NULL;
    sc.release(&sc);
    OK(!sc.release);
    OK(!strcmp(mc.name, "t"));
    mc.release(&mc);
    OK(!mc.release);
    struct ArrowArray a, b;
    OK(r.get_next(&r, &a) == 0);
    OK(a.length == 10000 && a.n_children == 2);
    struct ArrowArray ma = *a.children[0];
    a.children[0]->release = NULL;
    a.release(&a);
    OK(!a.release);
    OK(((int64_t *)ma.buffers[1])[9999] == 10000);
    OK(r.get_next(&r, &b) == 0);
    // executing again ends the first stream with an error, not an end
    struct ArrowArrayStream r2;
    OK(d.StatementSetSqlQuery(&st, "select 1 union all select 2", &e) == 0);
    OK(d.StatementExecuteQuery(&st, &r2, NULL, &e) == 0);
    struct ArrowArray q;
    OK(r.get_next(&r, &q) != 0);
    OK(r.get_last_error(&r) && strstr(r.get_last_error(&r), "executed again"));
    AdbcStatusCode code = 0;
    const struct AdbcError *fe = d.ErrorFromArrayStream(&r, &code);
    OK(fe && code == ADBC_STATUS_INVALID_STATE);
    OK(r.get_next(&r, &q) != 0);
    code = 99;
    OK(d.ErrorFromArrayStream(&r2, &code) == NULL && code == 99);
    r.release(&r);
    OK(!r.release);
    // the connection goes before its stream and statement
    OK(d.ConnectionRelease(&k, &e) == 0);
    OK(!k.private_data);
    OK(r2.get_next(&r2, &q) != 0);
    r2.release(&r2);
    OK(!r2.release);
    OK(d.StatementExecuteQuery(&st, &r, &n, &e) == ADBC_STATUS_INVALID_STATE);
    e.release(&e);
    OK(d.StatementRelease(&st, &e) == 0);
    OK(d.StatementRelease(&st, &e) == ADBC_STATUS_INVALID_STATE);
    e.release(&e);
    // data outlives everything
    OK(((int64_t *)b.children[0]->buffers[1])[0] == 10001);
    b.release(&b);
    OK(((int64_t *)ma.buffers[1])[0] == 1);
    ma.release(&ma);
    // options
    memset(&db, 0, sizeof db);
    OK(d.DatabaseNew(&db, &e) == 0);
    OK(d.DatabaseSetOption(&db, "uri", uri, &e) == 0);
    OK(d.DatabaseSetOptionInt(&db, "adbc.mysql.batch_rows", 123, &e) == 0);
    OK(d.DatabaseInit(&db, &e) == 0);
    memset(&k, 0, sizeof k);
    OK(d.ConnectionNew(&k, &e) == 0);
    OK(d.ConnectionSetOption(&k, ADBC_CONNECTION_OPTION_AUTOCOMMIT, "false", &e) == 0);
    OK(d.ConnectionInit(&k, &db, &e) == 0);
    char buf[8];
    size_t len = 8;
    OK(d.ConnectionGetOption(&k, ADBC_CONNECTION_OPTION_AUTOCOMMIT, buf, &len, &e) == 0);
    OK(len == 6 && !strcmp(buf, "false"));
    len = 3;
    memset(buf, 'z', 8);
    OK(d.ConnectionGetOption(&k, ADBC_CONNECTION_OPTION_AUTOCOMMIT, buf, &len, &e) == 0);
    OK(len == 6 && buf[0] == 'z');
    len = 8;
    OK(d.ConnectionGetOption(&k, "nope", buf, &len, &e) == ADBC_STATUS_NOT_FOUND);
    e.release(&e);
    int64_t iv = 0;
    OK(d.ConnectionGetOptionInt(&k, "adbc.mysql.batch_rows", &iv, &e) == 0 && iv == 123);
    OK(d.ConnectionSetOption(&k, "adbc.mysql.nope", "1", &e) == ADBC_STATUS_NOT_IMPLEMENTED);
    e.release(&e);
    OK(d.ConnectionSetOption(&k, ADBC_CONNECTION_OPTION_ISOLATION_LEVEL, ADBC_OPTION_ISOLATION_LEVEL_SERIALIZABLE, &e) == 0);
    OK(d.ConnectionReadPartition(&k, NULL, 0, &r, &e) == ADBC_STATUS_NOT_IMPLEMENTED);
    e.release(&e);
    {
        uint32_t codes[3] = {ADBC_INFO_VENDOR_NAME, ADBC_INFO_DRIVER_ADBC_VERSION, 9999};
        struct ArrowArrayStream i;
        struct ArrowSchema is;
        struct ArrowArray ia;
        for (int all = 0; all < 2; all++) {
            OK(d.ConnectionGetInfo(&k, all ? NULL : codes, all ? 0 : 3, &i, &e) == 0);
            OK(!i.get_schema(&i, &is));
            struct ArrowSchema u = *is.children[1];
            is.children[1]->release = NULL;
            is.release(&is);
            OK(u.n_children == 6 && !strcmp(u.children[5]->format, "+m"));
            u.release(&u);
            OK(!i.get_next(&i, &ia));
            OK(ia.length == (all ? 5 : 2));
            struct ArrowArray v = *ia.children[1];
            ia.children[1]->release = NULL;
            ia.release(&ia);
            OK(!memcmp(v.children[0]->buffers[2], "MySQL", 5) && ((int64_t *)v.children[2]->buffers[1])[0] == ADBC_VERSION_1_1_0);
            v.release(&v);
            OK(!i.get_next(&i, &ia) && !ia.release);
            i.release(&i);
            OK(!i.release);
        }
        OK(d.ConnectionGetInfo(&k, NULL, 0, &i, &e) == 0);
        i.release(&i);
        double dv;
        OK(d.ConnectionGetOptionDouble(&k, "x", &dv, &e) == ADBC_STATUS_NOT_FOUND);
        e.release(&e);
    }
    {
        struct AdbcStatement cst;
        memset(&cst, 0, sizeof cst);
        struct AdbcConnection ck;
        memset(&ck, 0, sizeof ck);
        OK(!d.ConnectionNew(&ck, &e));
        OK(!d.ConnectionInit(&ck, &db, &e));
        OK(!d.StatementNew(&ck, &cst, &e));
        OK(d.StatementCancel(&cst, &e) == ADBC_STATUS_INVALID_STATE);
        e.release(&e);
        OK(!d.StatementSetSqlQuery(&cst, big, &e));
        OK(!d.StatementExecuteQuery(&cst, &r, NULL, &e));
        OK(!d.StatementCancel(&cst, &e));
        OK(r.get_next(&r, &q) == ECANCELED);
        r.release(&r);
        OK(!d.StatementRelease(&cst, &e));
        OK(!d.ConnectionRelease(&ck, &e));
    }
    // a stream abandoned after an error, and one never read
    memset(&st, 0, sizeof st);
    OK(d.StatementNew(&k, &st, &e) == 0);
    OK(d.StatementSetSqlQuery(&st, "select cast(18446744073709551615 as unsigned)", &e) == 0);
    OK(d.StatementExecuteQuery(&st, &r, NULL, &e) == 0);
    OK(r.get_next(&r, &q) != 0);
    OK(d.ErrorFromArrayStream(&r, &code) && code == ADBC_STATUS_INVALID_DATA);
    r.release(&r);
    OK(d.StatementRelease(&st, &e) == 0);
    OK(d.ConnectionRelease(&k, &e) == 0);
    memset(&k, 0, sizeof k);
    OK(d.ConnectionNew(&k, &e) == 0);
    OK(d.ConnectionInit(&k, &db, &e) == 0);
    memset(&st, 0, sizeof st);
    OK(d.StatementNew(&k, &st, &e) == 0);
    for (int i = 0; i < 200; i++) {
        OK(d.StatementSetSqlQuery(&st, i % 2 ? big : "select 1", &e) == 0);
        OK(d.StatementExecuteQuery(&st, &r, NULL, &e) == 0);
        if (i % 3) {
            OK(r.get_next(&r, &q) == 0);
            q.release(&q);
        }
        r.release(&r);
    }
    OK(d.StatementRelease(&st, &e) == 0);
    OK(d.ConnectionRelease(&k, &e) == 0);
    OK(d.DatabaseRelease(&db, &e) == 0);
    OK(d.release(&d, &e) == 0);
    printf("capi ok\n");
    if (c > 3) {
        fflush(stdout);
        char cmd[64];
        sprintf(cmd, "leaks %d 2>&1 | grep -E 'leaks for|ROOT' | head", getpid());
        system(cmd);
    }
    return 0;
}
